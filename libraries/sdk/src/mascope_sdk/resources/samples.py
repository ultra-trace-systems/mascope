"""Samples resource for the Mascope SDK."""

import re
from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, Any

import pandas as pd
from loguru import logger

from .._concurrent import failure_record, mark_complete, progress_bar, run_concurrent
from .._resolve import _match_names, _pattern_text, resolve_id
from ..exceptions import MascopeAPIError, NotFoundError, OneByOneLimitError
from ._base import (
    BaseResource,
    Needs,
    _coerce_datetime_columns,
    _coerce_utc_columns,
    _lists_warnings,
    _log_api_message,
)
from .ms2 import Ms2Resource


if TYPE_CHECKING:
    from ..client import MascopeClient


#: What this version of the SDK can do about a warning on a time-ranged read
#: of peaks, said after it in the log. The server names the remedy in the
#: API's terms, as it cannot know which client reads it.
_COMPUTE_HINT = "SDK: samples.compute_peak_timeseries({sample_id!r}) computes them."

#: The SDK's own warning for an empty time-ranged read from a server that
#: does not list its warnings. Such a server answers a read that left out
#: every peak with no warning at all, so its empty answer cannot be told from
#: a range that holds no peaks - and "no warnings" must not be read as "whole".
_EMPTY_RANGE_UNEXPLAINED = (
    "No peaks came back for this time range, and this server does not say "
    "whether that is because their timeseries have not been computed yet "
    "(servers up to 1.10.1 leave the warning off an empty answer). Read the "
    "sample without a time range to see whether it has peaks."
)


#: The most peaks one request to compute time series names: the server's
#: bound (``MAX_PEAK_TIMESERIES_COMPUTE`` in the backend), which it set from
#: how long one pass over a sample file takes for that many peaks against
#: this SDK's read timeout. A longer list is refused, so the two move together.
_COMPUTE_CHUNK = 500


def _read_level(data: dict[str, Any]) -> dict[str, Any]:
    """Take out of a peak listing what is not a per-peak list.

    A peak listing's ``data`` holds one list per column, each as long as
    ``peak_id``, and a null for a column the read left out (``area`` without
    areas). Anything else is the server's word on the read as a whole, which
    a newer server may add to: in the frame it would either raise, being a
    list of another length, or repeat on every row. It goes to ``attrs``
    instead, under its own key.

    :param data: The listing's ``data``, taken from in place.
    :return: What was taken, by key.
    """
    peak_ids = data.get("peak_id")
    if not isinstance(peak_ids, list):
        return {}
    taken = {}
    for key, value in list(data.items()):
        if value is None or (isinstance(value, list) and len(value) == len(peak_ids)):
            continue
        taken[key] = data.pop(key)
        logger.debug(f"Peak listing: {key!r} is not per peak, kept in attrs")
    return taken


def score_matches(df: pd.DataFrame, client: "MascopeClient") -> pd.DataFrame:
    """Score a peak read's matches by ion and compound, and name mechanisms.

    The frame has one row per match, its fields in columns, as
    :meth:`SamplesResource.get_peaks` lays them out. Adds
    ``match_score_ion`` (an ion's isotope scores weighted by their relative
    abundance, summed) and ``match_score_compound`` (the best of a compound's
    ion scores), both per sample, and replaces ``ionization_mechanism_id``
    with the mechanism's name, ``ionization_mechanism``.

    :param df: The rows, with ``sample_item_id`` and the match columns.
    :param client: The client, to list the ionization mechanisms.
    :return: The scored frame, a new one.
    """
    # Ion-level match score: weighted sum of isotope scores
    # by relative abundance.
    has_match = df["match_score_isotope"].notna()
    if has_match.any():
        matched_rows = df.loc[has_match]
        weighted = (
            matched_rows["match_score_isotope"] * matched_rows["relative_abundance"]
        )
        ion_scores = (
            weighted.groupby(
                [matched_rows["sample_item_id"], matched_rows["target_ion_id"]],
                sort=False,
            )
            .sum()
            .rename("match_score_ion")
        )
        df = df.merge(
            ion_scores,
            left_on=["sample_item_id", "target_ion_id"],
            right_index=True,
            how="left",
        )

        # Compound-level match score: max of ion scores.
        compound_scores = (
            df.loc[has_match]
            .drop_duplicates(subset=["sample_item_id", "target_ion_id"])
            .groupby(["sample_item_id", "target_compound_id"], sort=False)[
                "match_score_ion"
            ]
            .max()
            .rename("match_score_compound")
        )
        df = df.merge(
            compound_scores,
            left_on=["sample_item_id", "target_compound_id"],
            right_index=True,
            how="left",
        )
    else:
        df["match_score_ion"] = None
        df["match_score_compound"] = None

    # Resolve ionization_mechanism_id to human-readable name
    mechanisms = client.ionization.list()
    if mechanisms is not None and not mechanisms.empty:
        id_to_name = dict(
            zip(
                mechanisms["ionization_mechanism_id"],
                mechanisms["ionization_mechanism"],
            )
        )
        df["ionization_mechanism"] = df["ionization_mechanism_id"].map(id_to_name)
        df = df.drop(columns=["ionization_mechanism_id"])
    return df


class SamplesResource(BaseResource):
    """Resource for sample operations.

    Provides methods to retrieve sample data, spectra, peaks, and timeseries.
    Samples represent individual measurement files within a sample batch.
    All methods return pandas DataFrames for easy data analysis.

    Example::

        from mascope_sdk import MascopeClient

        mascope = MascopeClient()

        # List samples by batch name
        samples = mascope.samples.list("My Batch")

        # Get spectrum data
        spectrum = mascope.samples.get_spectrum(sample_id="sample-456")

        # Get peak data with match information
        peaks = mascope.samples.get_peaks(sample_id="sample-456")
    """

    def ms2(self, sample_id: str) -> Ms2Resource:
        """Access MS2 analysis sub-resource for a specific sample.

        :param sample_id: The sample item ID.
        :type sample_id: str
        :return: Ms2Resource instance bound to the given sample.
        :rtype: Ms2Resource

        Example::

            ms2 = mascope.samples.ms2("sample-456")
            summary = ms2.get_summary()
        """
        return Ms2Resource(self._client, sample_id)

    def _get_all_batches(self, dataset: str | None = None) -> pd.DataFrame | None:
        """Collect all batches, optionally scoped to a dataset."""
        if dataset is not None:
            return self._client.batches.list(dataset)

        datasets = self._client.datasets.list()
        if datasets is None or datasets.empty:
            raise ValueError("No datasets found.")
        frames = []
        for _, ws in datasets.iterrows():
            ws_batches = self._client.batches.list(ws["dataset_id"])
            if ws_batches is not None and not ws_batches.empty:
                frames.append(ws_batches)
        return pd.concat(frames, ignore_index=True) if frames else None

    def _resolve_batch_id(
        self, batch: "str | re.Pattern", dataset: str | None = None
    ) -> str:
        """Resolve a batch name or ID to a single batch ID.

        Raises if zero or multiple batches match.
        """
        all_batches = self._get_all_batches(dataset)
        return resolve_id(
            batch,
            all_batches,
            id_column="sample_batch_id",
            name_column="sample_batch_name",
            entity_label="batch",
        )

    def _resolve_batch_ids(
        self, batches: "str | re.Pattern", dataset: str | None = None
    ) -> Sequence[str]:
        """Resolve a batch substring or compiled pattern to one or more batch IDs."""
        all_batches = self._get_all_batches(dataset)
        if all_batches is None or all_batches.empty:
            raise ValueError("No batches found.")

        # Exact ID match
        if (
            isinstance(batches, str)
            and batches in all_batches["sample_batch_id"].values
        ):
            return [batches]

        matches = all_batches[_match_names(all_batches["sample_batch_name"], batches)]
        if matches.empty:
            available = all_batches["sample_batch_name"].tolist()
            raise ValueError(
                f"No batch matching '{_pattern_text(batches)}'. "
                f"Available batches: {available}"
            )
        return matches["sample_batch_id"].tolist()

    def list(
        self,
        batch: "str | re.Pattern | None" = None,
        *,
        batches: "str | re.Pattern | None" = None,
        dataset: str | None = None,
        drop_columns: Sequence[str] | None = None,
    ) -> pd.DataFrame | None:
        """List samples from one or more batches.

        Provide exactly one of ``batch`` or ``batches``:

        - ``batch`` resolves to a single batch (raises if the pattern
          matches more than one).
        - ``batches`` resolves to all batches whose name matches the
          given pattern.

        A plain string matches case-insensitively as a **literal substring**
        (regex metacharacters carry no special meaning); pass a compiled
        ``re.Pattern`` to match with a regular expression
        (e.g. ``re.compile("2026-01|2026-02")``), with case-sensitivity
        controlled by its flags.

        :param batch: Batch name or literal substring (or batch ID), or a
                      compiled regex pattern. Must match exactly one batch.
        :type batch: str | re.Pattern, optional
        :param batches: Batch name literal substring or compiled regex pattern.
                        Returns samples from every matching batch.
        :type batches: str | re.Pattern, optional
        :param dataset: Optional dataset name or ID to narrow the search.
                          If not provided, searches across all datasets.
        :type dataset: str, optional
        :return: A DataFrame containing sample information, or None if no
                 samples found. When ``batches`` is used the result includes
                 a ``sample_batch_name`` column, ``attrs["complete"]`` is False
                 when the listing of some batch failed, and
                 ``attrs["failures"]`` names each such batch and its error
                 (an empty frame carries them when every listing failed).
                 Its ``tic`` column is each sample's mean total ion current
                 per MS1 scan, in the unit of its averaged spectrum: counts
                 for an Orbitrap, ions/s for a TOF.
        :param drop_columns: Optional list of columns to drop from the final DataFrame.
            If None, a default set of less relevant columns will be dropped.
        :type drop_columns: list[str], optional
        :rtype: pd.DataFrame | None
        :raises ValueError: If both or neither of ``batch``/``batches`` are
                            provided, or if ''batch'' matches multiple batches.
        :raises AuthenticationError: If authentication fails.
        :raises MascopeAPIError: If the API request fails.

        Example::

            # Single batch (raises if ambiguous)
            samples = mascope.samples.list(batch="Uronium March")

            # All matching batches
            samples = mascope.samples.list(batches="Uronium")

            # Narrow to a dataset
            samples = mascope.samples.list(batch="Uronium", dataset="KORBI2")
        """
        if (batch is None) == (batches is None):
            raise ValueError("Provide exactly one of 'batch' or 'batches'.")

        if drop_columns is None:
            drop_columns = [
                "instrument_function_id",
                "sample_file_id",
                "ionization_mode_id",
                "locked",
                "sample_item_utc_created",
                "sample_item_utc_modified",
                "match",
            ]

        if batch is not None:
            batch_id = self._resolve_batch_id(batch, dataset=dataset)
            return self._list_by_id(batch_id)

        # batches (plural) - collect samples from all matching batches
        assert batches is not None  # for type checker
        batch_ids = self._resolve_batch_ids(batches, dataset=dataset)
        all_batches_df = self._get_all_batches(dataset)

        # Build a batch_id -> batch_name lookup
        id_to_name: dict[str, str] = {}
        if all_batches_df is not None:
            for _, row in all_batches_df.iterrows():
                id_to_name[row["sample_batch_id"]] = row["sample_batch_name"]

        logger.info("Listing samples from {} batch(es)", len(batch_ids))

        def _fetch_batch_samples(bid: str) -> pd.DataFrame | None:
            samples = self._list_by_id(bid)
            if samples is None or samples.empty:
                return None
            df = samples.copy()
            df.insert(0, "sample_batch_name", id_to_name.get(bid, ""))
            return df

        frames, failures = run_concurrent(
            _fetch_batch_samples,
            [(bid,) for bid in batch_ids],
            max_workers=min(8, len(batch_ids)),
            desc="Listing samples",
            unit="batch",
        )
        failed = [
            failure_record(
                failure,
                sample_batch_id=failure.args[0],
                sample_batch_name=id_to_name.get(failure.args[0], ""),
            )
            for failure in failures
        ]

        if not frames:
            return mark_complete(None, failed)

        df = pd.concat(frames, ignore_index=True)
        if drop_columns is not None:
            df = df.drop(columns=drop_columns, errors="ignore")
        return mark_complete(df, failed)

    def _list_by_id(self, batch_id: str) -> pd.DataFrame | None:
        """List samples by batch ID (no name resolution)."""
        cache_key = f"samples:{batch_id}"
        if cache_key in self._client._cache:
            # A copy: a caller editing its listing must not edit the cache
            return self._client._cache[cache_key].copy()
        data = self._get("samples", params={"sample_batch_id": batch_id})
        if not data:
            return None
        df = _coerce_utc_columns(_coerce_datetime_columns(pd.DataFrame(data)))
        self._client._cache[cache_key] = df
        return df.copy()

    def get(self, sample_id: str) -> dict | None:
        """Get details of a specific sample.

        The details include ``line_width``, what width the sample's lines
        have, whether or not it has an assignment run:
        ``instrument_class`` (``orbi`` or ``tof``), ``reference_mz`` (200),
        and ``resolution`` and ``fwhm_ppm`` [ppm] there, from the instrument
        functions detection fitted to the file. The last two are None for a
        blank or a file never fitted.

        :param sample_id: The ID of the sample to retrieve.
        :type sample_id: str
        :return: A dictionary containing the sample details, or None if not found.
        :rtype: dict | None
        :raises AuthenticationError: If authentication fails.
        :raises NotFoundError: If the sample is not found.
        :raises MascopeAPIError: If the API request fails.

        Example::

            sample = mascope.samples.get(sample_id="sample-456")
            print(f"Sample: {sample['sample_item_name']}")
            print(f"Polarity: {sample.get('polarity')}")
        """
        return self._get(f"samples/{sample_id}")

    def get_peaks(
        self,
        sample_id: str,
        *,
        areas: bool = True,
        heights: bool = True,
        average: bool = True,
        matches: bool = True,
        t_min: float | None = None,
        t_max: float | None = None,
        mz_min: float | None = None,
        mz_max: float | None = None,
    ) -> pd.DataFrame | None:
        """Get peak data from a sample.

        Retrieves detected peaks with automatic polarity filtering based on
        sample metadata. Match data is automatically flattened into columns
        for easy analysis.

        :param sample_id: The ID of the sample to retrieve peaks from.
        :type sample_id: str
        :param areas: Include peak areas (integrated intensity). Defaults to True.
        :type areas: bool
        :param heights: Include peak heights (max intensity). Defaults to True.
        :type heights: bool
        :param average: Return averaged data across time. Defaults to True.
        :type average: bool
        :param matches: Include matched compounds/ions/isotopes. Defaults to True.
        :type matches: bool
        :param t_min: Minimum time in seconds. Uses sample start if not provided.
                      Giving either bound makes this a time-ranged read, which
                      can leave peaks out (see the note below).
        :type t_min: float, optional
        :param t_max: Maximum time in seconds. Uses sample end if not provided.
        :type t_max: float, optional
        :param mz_min: Minimum m/z value for filtering.
        :type mz_min: float, optional
        :param mz_max: Maximum m/z value for filtering.
        :type mz_max: float, optional
        :return: A DataFrame containing peak data. When a peak has
                 multiple isotope matches, it is expanded into one row
                 per match. Unmatched peaks have a single row with
                 ``NaN`` match columns.  Use ``target_ion_id`` /
                 ``target_compound_id`` for grouping to avoid
                 double-counting when different compounds share the
                 same formula.

                 Key columns:

                 - ``sample_item_id``: The sample ID
                 - ``peak_id``: Peak identifier (may repeat across
                   rows for multi-matched peaks)
                 - ``mz``, ``area``, ``height``
                 - ``signal_to_noise``: the peak's own noise estimate,
                   ``NaN`` throughout for a file that stores none - an
                   absent estimate, never a peak measured to be
                   noise-free. A TOF file's peaks detected before
                   Mascope measured the noise on the baseline (see the
                   changelog) carry an estimate that does not follow
                   the peak's height; detecting them again replaces it
                 - ``n_scans``, ``n_scans_total``: on an Orbitrap file,
                   how many of the scans averaged into the peak hold it,
                   and how many those are. A scan keeps a peak only where
                   it clears that scan's noise, so a dim line missing from
                   part of the scans reads diluted by the share it missed;
                   ``height * n_scans_total / n_scans`` is its mean over
                   the scans that hold it. ``None`` throughout for a file
                   that keeps no count: a TOF file, or one whose peaks
                   were detected before the count was kept; and over
                   ``t_min`` / ``t_max``, whose ``signal_to_noise`` is the
                   whole sample's
                 - ``match_score_isotope``, ``match_score_ion``,
                   ``match_score_compound``
                 - ``relative_abundance``
                 - ``target_isotope_id``, ``target_isotope_formula``
                 - ``target_ion_id``, ``target_ion_formula``
                 - ``target_compound_id``, ``target_compound_name``,
                   ``target_compound_formula``
                 - ``ionization_mechanism``
                 - ``target_collection_ids``,
                   ``target_collection_names``

                 ``target_collection_names`` is a list aligned
                 element-wise with ``target_collection_ids`` and is
                 display-only: names are not unique, so group by
                 ``target_collection_id``. Servers older than the
                 release that added the names send only the IDs, and
                 the column is then ``None`` throughout.

                 Returns None if no peaks are found.

                 ``df.attrs["warnings"]`` lists what the server warned about
                 this read, and is empty when it warned about nothing. Each
                 warning is also logged. A time-ranged read that every peak
                 was left out of is an empty frame carrying the warning,
                 not None.

                 ``df.attrs["segments"]`` describes the scan streams a
                 stitched sample's spectrum is made of, one entry each, and
                 the ``segment`` column names the one each peak came from:
                 nothing is rescaled where two streams meet, so a peak's
                 intensity reads against its own segment. It is None for a
                 sample that is not stitched, and from a server older than
                 1.12.0, which does not send it. Whatever else the server
                 sends beside the per-peak columns is kept in ``df.attrs``
                 under its own key rather than in the frame.
        :rtype: pd.DataFrame | None
        :raises AuthenticationError: If authentication fails.
        :raises NotFoundError: If the sample is not found.
        :raises MascopeAPIError: If the API request fails.

        .. note::

            A time-ranged read (``t_min`` / ``t_max``) is aggregated from each
            peak's per-scan time series, and **leaves out every peak whose time
            series the server has not computed yet** - typically the peaks no
            target matched. The frame then holds fewer peaks than the same read
            without a time range, with nothing in its rows to show it: check
            ``df.attrs["warnings"]``, and call :meth:`compute_peak_timeseries`
            to have the missing series computed before reading again.

            Servers up to 1.10.1 give no warning when *every* peak is left
            out. An empty time-ranged read from such a server cannot be told
            from a range that holds no peaks, so the SDK puts a warning of
            its own in ``df.attrs["warnings"]`` saying it may be either.

            ``pd.concat`` drops ``attrs`` that differ between its inputs, and
            two reads short by different numbers of peaks differ. Combine
            reads with ``MascopeClient.concat``, which keeps them.

        Example::

            # Get all peaks with match information
            peaks = mascope.samples.get_peaks(sample_id="sample-456")

            # Filter to only matched peaks
            matched = peaks[peaks["target_compound_formula"].notna()]

            # Get peaks in a specific m/z range
            peaks = mascope.samples.get_peaks(
                sample_id="sample-456",
                mz_min=100,
                mz_max=200,
            )

            # Average over a time range, and see whether peaks were left out
            peaks = mascope.samples.get_peaks("sample-456", t_min=30, t_max=120)
            if peaks.attrs["warnings"]:
                mascope.samples.compute_peak_timeseries("sample-456")
                peaks = mascope.samples.get_peaks("sample-456", t_min=30, t_max=120)
        """
        params: dict[str, Any] = {
            "areas": str(areas).lower(),
            "heights": str(heights).lower(),
            "average": str(average).lower(),
            "matches": str(matches).lower(),
        }
        if t_min is not None:
            params["t_min"] = t_min
        if t_max is not None:
            params["t_max"] = t_max
        if mz_min is not None:
            params["mz_min"] = mz_min
        if mz_max is not None:
            params["mz_max"] = mz_max

        ranged = t_min is not None or t_max is not None
        hint = _COMPUTE_HINT.format(sample_id=sample_id) if ranged else None

        body = self._get_envelope(f"samples/{sample_id}/peaks", params=params)
        warnings = _log_api_message(body, hint=hint)
        data = body.get("data")
        if not data:
            return None

        if (
            ranged
            and not warnings
            and not data.get("peak_id")
            and not _lists_warnings(body)
        ):
            # WARNING: an empty answer that may be a whole sample left out
            logger.warning(f"{_EMPTY_RANGE_UNEXPLAINED} {hint}")
            warnings = [_EMPTY_RANGE_UNEXPLAINED]

        # The frame is built from the per-peak lists alone. What the server
        # says of the read as a whole rides beside them in `data` - a stitched
        # sample's segments, one per scan stream - and a list of another
        # length in the frame raises.
        data = dict(data)
        segments = data.pop("segments", None)
        read_level = _read_level(data)

        # Convert to DataFrame
        df = pd.DataFrame(data)

        # Add sample context column at the beginning
        df.insert(0, "sample_item_id", sample_id)

        # Flatten match data if present
        # Each peak has a list of matches (can be empty or have multiple).
        # We explode into one row per match so all candidate attributions
        # are visible.  Peaks without matches keep a single row with NaN
        # match columns.
        if "match" in df.columns and matches:
            match_keys = [
                "match_score_isotope",
                "relative_abundance",
                "target_isotope_id",
                "target_isotope_formula",
                "target_ion_id",
                "target_ion_formula",
                "target_compound_id",
                "target_compound_name",
                "target_compound_formula",
                "ionization_mechanism_id",
                "target_collection_ids",
                # Older servers omit the names; `.get` below then leaves the
                # column None rather than dropping it, so the frame's schema
                # does not depend on the server version.
                "target_collection_names",
            ]

            # Replace empty lists with [None] so unmatched peaks survive
            # the explode as a single row with NaN match columns.
            df["match"] = df["match"].apply(
                lambda x: x if isinstance(x, list) and len(x) > 0 else [None]
            )
            df = df.explode("match", ignore_index=True)

            for key in match_keys:
                df[key] = df["match"].apply(
                    lambda x, k=key: x.get(k) if isinstance(x, dict) else None
                )
            df = df.drop(columns=["match"])

            df = score_matches(df, self._client)

        # Set last: the merges above build new frames. A time-ranged read is
        # short by every peak the server left out, and its rows cannot show
        # it - the warnings are how a script finds out.
        df.attrs.update(read_level)
        df.attrs["segments"] = segments
        df.attrs["warnings"] = warnings
        return df

    def get_peak_timeseries(
        self,
        sample_id: str,
        mz: float | None = None,
        *,
        peak_id: str | None = None,
        mz_tolerance_ppm: float = 1.0,
        t_min: float | None = None,
        t_max: float | None = None,
    ) -> pd.DataFrame | None:
        """Get timeseries data for a specific peak.

        The peak can be identified by either ``peak_id`` (exact) or ``mz``
        (nearest within tolerance). When ``peak_id`` is provided, ``mz`` and
        ``mz_tolerance_ppm`` are ignored.

        :param sample_id: The ID of the sample.
        :type sample_id: str
        :param mz: The m/z value of the peak. Required if ``peak_id`` is not provided.
        :type mz: float, optional
        :param peak_id: The unique peak identifier. If provided, ``mz`` is ignored.
        :type peak_id: str, optional
        :param mz_tolerance_ppm: m/z tolerance in ppm for peak matching
                                 (only used with ``mz``). Defaults to 1.0.
        :type mz_tolerance_ppm: float
        :param t_min: Minimum time in seconds. Uses sample start if not provided.
        :type t_min: float, optional
        :param t_max: Maximum time in seconds. Uses sample end if not provided.
        :type t_max: float, optional
        :return: A DataFrame containing timeseries data with columns:

                 - ``peak_id``: Peak identifier
                 - ``time``: Time in seconds
                 - ``height``: Intensity value at each time point
                 - ``mz``: Actual m/z of the matched peak

                 Returns None if no matching peak is found.
        :rtype: pd.DataFrame | None
        :raises ValueError: If neither ``peak_id`` nor ``mz`` is provided.
        :raises AuthenticationError: If authentication fails.
        :raises NotFoundError: If the sample or peak is not found.
        :raises MascopeAPIError: If the API request fails.

        Example::

            # By peak_id (exact)
            ts = mascope.samples.get_peak_timeseries(
                sample_id="sample-456",
                peak_id="abc123",
            )

            # By m/z (nearest match)
            ts = mascope.samples.get_peak_timeseries(
                sample_id="sample-456",
                mz=180.063,
                mz_tolerance_ppm=5.0,
            )
        """
        if peak_id is None and mz is None:
            raise ValueError("Either peak_id or mz must be provided")

        body: dict[str, Any] = {}
        if peak_id is not None:
            body["peak_id"] = peak_id
        else:
            body["peak_mz"] = mz
            body["peak_mz_tolerance_ppm"] = mz_tolerance_ppm
        if t_min is not None:
            body["t_min"] = t_min
        if t_max is not None:
            body["t_max"] = t_max

        data = self._post(f"samples/{sample_id}/peaks/timeseries", data=body)
        if not data:
            return None

        actual_peak_id = data.get("peak_id")
        actual_mz = data.get("mz")
        time_values = data.get("time", [])
        height_values = data.get("height", [])

        if not time_values:
            return None

        return pd.DataFrame(
            {
                "peak_id": actual_peak_id,
                "time": time_values,
                "height": height_values,
                "mz": actual_mz,
            }
        )

    def _peak_ids(
        self,
        sample_id: str,
        *,
        with_timeseries: bool,
        mz_min: float | None = None,
        mz_max: float | None = None,
    ) -> Sequence[str]:
        """The ids of a sample's peaks: all of them, or the ones with a time series.

        A time-ranged read lists exactly the peaks whose time series is
        computed, which is the only way the API says which those are. Asked
        from the start of the sample, with nothing aggregated, it is that list
        and nothing else.

        Read off the envelope rather than through :meth:`get_peaks`: the
        warning such a read carries is the one its caller is there to answer,
        not news to log again. It asks for heights, which it does not use,
        because the route refuses a read of neither areas nor heights.

        :param sample_id: The ID of the sample.
        :param with_timeseries: List only the peaks whose time series is
            computed.
        :param mz_min: Minimum m/z value for filtering.
        :param mz_max: Maximum m/z value for filtering.
        :return: The peak ids, in the order listed.
        """
        params: dict[str, Any] = {
            "areas": "false",
            "heights": "true",
            "average": "false",
            "matches": "false",
        }
        if with_timeseries:
            params["t_min"] = 0
        if mz_min is not None:
            params["mz_min"] = mz_min
        if mz_max is not None:
            params["mz_max"] = mz_max

        body = self._get_envelope(f"samples/{sample_id}/peaks", params=params)
        data = body.get("data") or {}
        return list(data.get("peak_id") or [])

    def compute_peak_timeseries(
        self,
        sample_id: str,
        peak_ids: Sequence[str] | None = None,
        *,
        mz_min: float | None = None,
        mz_max: float | None = None,
        max_one_by_one: int | None = None,
    ) -> int:
        """Have the server compute the time series of a sample's peaks.

        The server computes a peak's per-scan time series the first time
        something asks for it, and stores it. Matching asks for the peaks it
        matches, so the ones left without are mostly the unmatched peaks - and
        a time-ranged read (:meth:`get_peaks` with ``t_min`` / ``t_max``,
        ``load_peaks_by_stage``) leaves those out, with a warning.

        This asks for the time series of each peak that has none, so that a
        time-ranged read made afterwards includes it. Peaks that have one
        already are not asked for, which also makes it safe to call again
        after an interruption: it goes on where it stopped.

        The peaks are sent in chunks of up to 500, and the server computes
        each chunk in one pass over the sample's data file. A chunk computes
        whole or fails whole, so a failure is the chunk's, not known to be any
        one peak's: the log line names the chunk and how far it got.

        A server that predates that route is asked one peak per request
        instead, with one pass each, which is much slower on a sample with
        many peaks missing: give ``peak_ids``, or an m/z range, to compute only
        what the analysis needs. There a peak that fails every time stops it
        at the same place each time; pass ``peak_ids`` without that peak to
        compute the rest. ``max_one_by_one`` bounds that slow path alone: it
        has no effect on a server that computes the peaks in chunks.

        :param sample_id: The ID of the sample.
        :type sample_id: str
        :param peak_ids: The peaks to compute. Every peak of the sample (within
                         the m/z range, if one is given) when not provided.
        :type peak_ids: Sequence[str], optional
        :param mz_min: Compute only peaks at or above this m/z. Not valid with
                       ``peak_ids``.
        :type mz_min: float, optional
        :param mz_max: Compute only peaks at or below this m/z. Not valid with
                       ``peak_ids``.
        :type mz_max: float, optional
        :param max_one_by_one: The most peaks to compute one per request, on
                               a server without the chunked route. No limit
                               when not provided.
        :type max_one_by_one: int, optional
        :return: The number of time series computed: the peaks asked for that
                 had none. 0 when there was nothing to do.
        :rtype: int
        :raises ValueError: If both ``peak_ids`` and an m/z range are given.
        :raises OneByOneLimitError: If more peaks than ``max_one_by_one``
            would have to be computed one per request. None is computed.
        :raises AuthenticationError: If authentication fails.
        :raises NotFoundError: If the sample or one of the peaks is not found.
            The peaks that were found are computed first, from a server that
            computes them in chunks.
        :raises MascopeAPIError: If an API request fails. How far it got is
            logged first; calling it again goes on from there.

        Example::

            peaks = mascope.samples.get_peaks("sample-456", t_min=30, t_max=120)
            if peaks.attrs["warnings"]:
                mascope.samples.compute_peak_timeseries("sample-456")
                peaks = mascope.samples.get_peaks("sample-456", t_min=30, t_max=120)

            # Only the peaks an analysis of m/z 100-200 needs
            mascope.samples.compute_peak_timeseries(
                "sample-456", mz_min=100, mz_max=200
            )
        """
        if isinstance(peak_ids, str):
            peak_ids = [peak_ids]
        if peak_ids is not None and (mz_min is not None or mz_max is not None):
            raise ValueError("Give peak_ids or an m/z range, not both")

        if peak_ids is None:
            wanted = self._peak_ids(
                sample_id, with_timeseries=False, mz_min=mz_min, mz_max=mz_max
            )
        else:
            wanted = list(dict.fromkeys(peak_ids))
        if not wanted:
            return 0

        have = set(self._peak_ids(sample_id, with_timeseries=True))
        missing = [peak_id for peak_id in wanted if peak_id not in have]

        computed = 0
        with progress_bar(
            len(missing), desc="Computing timeseries", unit="peak"
        ) as pbar:
            done, not_found = self._compute_in_chunks(sample_id, missing, pbar)
            if done is None:
                # A server without the route: one peak per request
                if max_one_by_one is not None and len(missing) > max_one_by_one:
                    raise OneByOneLimitError(len(missing), max_one_by_one)
                done = self._compute_one_by_one(sample_id, missing, pbar)
            computed = done

        logger.info(
            "Computed the timeseries of {} peak(s); {} had one already",
            computed,
            len(wanted) - len(missing),
        )
        if not_found:
            shown = ", ".join(repr(peak_id) for peak_id in not_found[:10])
            more = f" and {len(not_found) - 10} more" if len(not_found) > 10 else ""
            raise NotFoundError(
                f"{len(not_found)} peak(s) not found in sample {sample_id!r}: "
                f"{shown}{more}. The timeseries of the other {computed} peak(s) "
                "asked for were computed."
            )
        return computed

    def _compute_in_chunks(
        self, sample_id: str, missing: Sequence[str], pbar: Any
    ) -> tuple[int | None, Sequence[str]]:
        """Compute time series a chunk of peaks per request.

        ``POST /api/samples/{id}/peaks/timeseries/compute`` computes the peaks
        it is sent in one pass over the sample's file, up to the server's
        bound, and answers with counts.

        :param sample_id: The ID of the sample.
        :param missing: The peaks without a time series, in order.
        :param pbar: The progress bar, advanced by each chunk.
        :return: The number computed and the ids the server found no peak
            under; (None, []) from a server that predates the route, which is
            then not asked again by this client.
        :raises MascopeAPIError: If a chunk fails. How far it got is logged
            first.
        """
        if not missing or not getattr(self._client, "_server_has_bulk_compute", True):
            return (None, []) if missing else (0, [])
        computed = 0
        not_found: list[str] = []
        for start in range(0, len(missing), _COMPUTE_CHUNK):
            chunk = missing[start : start + _COMPUTE_CHUNK]
            try:
                data = self._post(
                    f"samples/{sample_id}/peaks/timeseries/compute",
                    data={"peak_ids": chunk},
                )
            except NotFoundError:
                if start == 0:
                    # The sample was found a moment ago, when its peaks were
                    # listed: what is not found is the route. An older server,
                    # which will not grow it while this client talks to it.
                    self._client._server_has_bulk_compute = False
                    logger.debug(
                        "The server predates POST /api/samples/{id}/peaks/"
                        "timeseries/compute; computing one peak per request"
                    )
                    return None, []
                self._chunk_failed(chunk, computed, len(missing))
                raise
            except BaseException:
                self._chunk_failed(chunk, computed, len(missing))
                raise
            data = data or {}
            computed += int(data.get("computed", 0))
            not_found.extend(data.get("not_found") or [])
            pbar.update(len(chunk))
        return computed, not_found

    def _compute_one_by_one(
        self, sample_id: str, missing: Sequence[str], pbar: Any
    ) -> int:
        """Compute time series one peak per request, as a server without the
        chunked route has to be asked.

        :param sample_id: The ID of the sample.
        :param missing: The peaks without a time series, in order.
        :param pbar: The progress bar, advanced by each peak.
        :return: The number computed.
        :raises MascopeAPIError: If a request fails. How far it got is logged
            first.
        """
        computed = 0
        for peak_id in missing:
            try:
                self.get_peak_timeseries(sample_id, peak_id=peak_id)
            except BaseException:
                self._stopped_at(peak_id, computed, len(missing))
                raise
            computed += 1
            pbar.update(1)
        return computed

    @staticmethod
    def _chunk_failed(chunk: Sequence[str], computed: int, total: int) -> None:
        """Say where a chunked run of :meth:`compute_peak_timeseries` stopped.

        The server computes a chunk in one pass and fails it whole, so no peak
        of it is named as the cause: leaving its first peak out would only
        move the same failure to the next one.

        :param chunk: The peaks of the request that failed, in order.
        :param computed: How many time series were computed before it.
        :param total: How many were to be computed.
        """
        # WARNING: a long run that stops must say where, or the caller cannot
        # tell a finished sample from a tenth of one
        logger.warning(
            "A chunk of {} peak(s) from peak {!r} failed, with {} of {} "
            "timeseries computed. Call it again to go on: the ones computed "
            "are not asked for twice.",
            len(chunk),
            chunk[0],
            computed,
            total,
        )

    @staticmethod
    def _stopped_at(peak_id: str, computed: int, total: int) -> None:
        """Say where a run of :meth:`compute_peak_timeseries` stopped, on a
        server asked one peak per request.

        :param peak_id: The peak of the request that failed.
        :param computed: How many time series were computed before it.
        :param total: How many were to be computed.
        """
        # WARNING: a long run that stops must say where, or the caller cannot
        # tell a finished sample from a tenth of one
        logger.warning(
            "Stopped at peak {!r} with {} of {} timeseries computed. "
            "Call it again to go on: the ones computed are not "
            "asked for twice. If it stops at the same peak again, "
            "pass peak_ids without that one to compute the rest.",
            peak_id,
            computed,
            total,
        )

    def get_spectrum(
        self,
        sample_id: str,
        *,
        t_min: float | None = None,
        t_max: float | None = None,
        mz_min: float | None = None,
        mz_max: float | None = None,
    ) -> pd.DataFrame | None:
        """Get spectrum data from a sample.

        Retrieves the averaged mass spectrum with automatic polarity filtering.
        The spectrum represents intensities averaged across all matching scans
        in the specified time window.

        :param sample_id: The ID of the sample.
        :type sample_id: str
        :param t_min: Minimum time in seconds. Uses sample start if not provided.
        :type t_min: float, optional
        :param t_max: Maximum time in seconds. Uses sample end if not provided.
        :type t_max: float, optional
        :param mz_min: Minimum m/z value for filtering.
        :type mz_min: float, optional
        :param mz_max: Maximum m/z value for filtering.
        :type mz_max: float, optional
        :return: A DataFrame containing spectrum data with columns:

                 - ``mz``: m/z values
                 - ``intensity``: Intensity values

                 Returns None if no spectrum data is found.
        :rtype: pd.DataFrame | None
        :raises AuthenticationError: If authentication fails.
        :raises NotFoundError: If the sample is not found.
        :raises MascopeAPIError: If the API request fails.

        Example::

            # Get full spectrum
            spectrum = mascope.samples.get_spectrum(sample_id="sample-456")

            # Plot the spectrum
            import matplotlib.pyplot as plt
            plt.stem(spectrum["mz"], spectrum["intensity"])
            plt.xlabel("m/z")
            plt.ylabel("Intensity")
            plt.show()
        """
        params: dict[str, Any] = {}
        if t_min is not None:
            params["t_min"] = t_min
        if t_max is not None:
            params["t_max"] = t_max
        if mz_min is not None:
            params["mz_min"] = mz_min
        if mz_max is not None:
            params["mz_max"] = mz_max

        data = self._get(f"samples/{sample_id}/spectrum", params=params or None)
        if not data:
            return None

        return pd.DataFrame(
            {
                "mz": data.get("mz", []),
                "intensity": data.get("intensity", []),
            }
        )

    def get_spectra(
        self,
        sample_ids: Sequence[str],
        *,
        t_min: float | None = None,
        t_max: float | None = None,
        mz_min: float | None = None,
        mz_max: float | None = None,
    ) -> pd.DataFrame | None:
        """Get spectra for multiple samples.

        Retrieves averaged spectra for a list of samples with optional filtering.
        Useful for comparing spectra across multiple samples.

        :param sample_ids: List of sample IDs to retrieve spectra for.
        :type sample_ids: list[str]
        :param t_min: Minimum time in seconds.
        :type t_min: float, optional
        :param t_max: Maximum time in seconds.
        :type t_max: float, optional
        :param mz_min: Minimum m/z value for filtering.
        :type mz_min: float, optional
        :param mz_max: Maximum m/z value for filtering.
        :type mz_max: float, optional
        :return: A DataFrame containing spectra data with columns:

                 - ``sample_item_id``: The sample ID
                 - ``mz``: m/z values
                 - ``intensity``: Intensity values

                 Returns None if no data is found. A sample whose file's
                 peak data has to be rebuilt before its spectrum can be read
                 has no rows in the frame; the server names those files in a
                 warning, which is logged.
        :rtype: pd.DataFrame | None
        :raises AuthenticationError: If authentication fails.
        :raises MascopeAPIError: If the API request fails.

        Example::

            spectra = mascope.samples.get_spectra(
                sample_ids=["sample-1", "sample-2", "sample-3"]
            )
            # Group by sample
            for sample_id, group in spectra.groupby("sample_item_id"):
                print(f"Sample {sample_id}: {len(group)} points")
        """
        params: dict[str, Any] = {"sample_item_ids": sample_ids}
        if t_min is not None:
            params["t_min"] = t_min
        if t_max is not None:
            params["t_max"] = t_max
        if mz_min is not None:
            params["mz_min"] = mz_min
        if mz_max is not None:
            params["mz_max"] = mz_max

        data = self._get("samples/spectra", params=params)
        if not data:
            return None

        # Combine all spectra into one DataFrame with sample_item_id column
        frames = []
        for i, spectrum in enumerate(data):
            sample_id = sample_ids[i] if i < len(sample_ids) else None
            df = pd.DataFrame(
                {
                    "sample_item_id": sample_id,
                    "mz": spectrum.get("mz", []),
                    "intensity": spectrum.get("intensity", []),
                }
            )
            frames.append(df)

        if not frames:
            return None

        return pd.concat(frames, ignore_index=True)

    def get_centroids(
        self,
        sample_ids: Sequence[str],
        *,
        exclude: Iterable[str] | None = None,
        scans: str = "all",
    ) -> dict | None:
        """Get centroid data for multiple samples.

        Retrieves per-scan centroid data for the specified samples. Per
        sample, each key holds one entry per scan: ``scan`` (the scan
        number), ``timestamp`` [s], ``mz_calibration_factor``, and per
        centroid ``masses``, ``intensities``, ``resolutions``,
        ``signal_to_noise`` and ``flags``.

        ``scans`` chooses the scans. With ``"all"``, the default, they are
        every scan of the sample's polarity in its window, MS2 scans and
        every scan stream's included. Its peak list is read from fewer: the
        MS1 scans of its own stream, or of each stream that owns some m/z of
        a stitched sample, each stream's outlier first scan left out. With
        ``"sample"`` only those are returned, the very scans
        :meth:`get_axis_fingerprint` lists in ``item["scans"]``, and each
        sample's entry also holds ``scan_selection: "sample"``. A server
        older than ``scans`` ignores it and serves every scan: given
        ``"sample"``, an answer without that mark raises rather than hand
        back scans the peak list is not read from.

        ``masses`` are on the file's calibrated m/z axis: as the instrument
        recorded them, times the scan's ``mz_calibration_factor``. In a file
        calibrated stream by stream that is the factor of the scan's own
        stream, so a scan sits where its stream's peaks do. A scan of a
        stream the calibration does not name, an MS2 scan among them, is on
        the file's factor. The factor is None for a file never calibrated,
        whose masses are as recorded. A server older than the factor per
        scan serves no ``mz_calibration_factor``, and puts every scan on the
        file's factor.

        A centroid's flags are the sum of the instrument's marks on it:
        2 fragmented (a lobe of a split weak peak), 4 merged, 8 exception (a
        weak side-lobe peak), 16 reference (the lock-mass peak the scan was
        corrected with), 0 for an unflagged one. So ``flag & 16`` finds a
        scan's lock mass. A server older than the flags serves neither
        ``scan`` nor ``flags``, and ignores ``exclude``: given ``exclude``,
        an answer without ``flags`` raises rather than hand back the very
        centroids asked to be left out.

        :param sample_ids: List of sample IDs to retrieve centroids for.
        :type sample_ids: list[str]
        :param exclude: Leave out the centroids carrying any of these flags:
            ``"reference"``, ``"exception"``, ``"merged"``,
            ``"fragmented"``. Every stored centroid is returned when this is
            omitted.
        :type exclude: Iterable[str], optional
        :param scans: ``"all"`` (the default) for every scan of the sample's
            polarity in its window, ``"sample"`` for the scans its peak list
            is read from.
        :type scans: str, optional
        :return: A dictionary containing centroid data keyed by sample ID.
                 Returns None if no data is found.
        :rtype: dict | None
        :raises ValidationError: If ``exclude`` names something that is not
            a flag, or ``scans`` is neither ``"all"`` nor ``"sample"``.
        :raises AuthenticationError: If authentication fails.
        :raises MascopeAPIError: If the API request fails, ``exclude`` was
            given and the server predates centroid flags, or ``scans`` was
            ``"sample"`` and the server predates the selection.

        .. note::
            This method returns a dict rather than DataFrame due to the
            complex nested structure of per-scan centroid data.
        """
        params: dict[str, Any] = {"sample_item_ids": sample_ids}
        if exclude:
            names = [exclude] if isinstance(exclude, str) else list(exclude)
            params["exclude"] = ",".join(names)
        if scans != "all":
            params["scans"] = scans
        data = self._get("samples/centroids", params=params)
        if "exclude" in params and data:
            # A server older than the flags ignores the parameter it does not
            # know and serves every centroid; only the missing flags show it.
            if any("flags" not in entry for entry in data.values()):
                raise MascopeAPIError(
                    "The server predates centroid flags and ignored "
                    f"exclude={params['exclude']}: its answer still holds "
                    "the centroids asked to be left out. Upgrade the server."
                )
        if "scans" in params and data:
            # The same for the selection: an older server serves every scan,
            # and only the missing mark shows it.
            if any(
                entry.get("scan_selection") != params["scans"]
                for entry in data.values()
            ):
                raise MascopeAPIError(
                    "The server predates the scan selection and ignored "
                    f"scans={params['scans']}: its answer holds every scan of "
                    "each sample's window. Upgrade the server."
                )
        return data

    def get_axis_fingerprint(self, sample_id: str) -> dict:
        """Get the axis fingerprint of a sample's raw Orbitrap file, with
        what the sample reads of it.

        The document is the file's, as
        :meth:`~mascope_sdk.resources.sample_files.SampleFilesResource.get_axis_fingerprint`
        returns it. Where it describes the file's scans (``status`` ``ok`` or
        ``no_fingerprint``), it also holds an ``item`` block, and its
        ``modes`` start with the one the sample's scans belong to, then the
        other modes of its polarity and stream; ``dominant_mode`` stays the
        file's. ``item`` holds:

        - ``sample_item_id``, ``sample_file_id``, ``polarity``, and ``t0_s``
          and ``t1_s``, the sample's window [s];
        - ``stream_key``, the scan stream it reads, None for every MS1 scan
          of its polarity;
        - ``scans``, the scan numbers its peak list is built from;
        - ``mode_id``, the mode most of those scans belong to;
        - ``lock``, that mode's ``used_share``, ``used_count``,
          ``m_lock_eff`` and ``s_lock_eff_ppm`` over the sample's scans;
        - ``mz_calibration_factor``, the factor of the file's mass
          calibration for the sample's stream, and
          ``file_mz_calibration_factor``, the file's own, which a reading
          of the file as a whole goes by (:meth:`get_centroids` says which
          factor each scan is on). Both None for a file never calibrated.
          A stitched sample's
          ``mz_calibration_factor`` is the file's, while its peaks carry the
          factor of each stream that owns a run of it, which ``streams``
          lists;
        - ``streams``, the scan streams its peak list is read from, each
          with its ``stream_key``, its ``scans`` and its
          ``mz_calibration_factor``: the sample's own stream, or each stream
          that owns some m/z of a stitched sample. None for a sample over
          every MS1 scan of its polarity, whose peaks carry the file's
          factor. :meth:`get_peaks` names the stream of each peak of a
          stitched sample: its ``segment`` is the ``index`` of an entry of
          ``attrs["segments"]``, whose ``key`` is a ``stream_key`` here.

        :param sample_id: The ID of the sample.
        :type sample_id: str
        :return: The fingerprint document of the sample's file.
        :rtype: dict
        :raises NotFoundError: If the sample's file is not an Orbitrap file,
            or the server predates the route.
        :raises ValidationError: If the document describes the file's scans
            but the server no longer keeps the raw file they are read from.
        :raises AuthenticationError: If authentication fails, or the token's
            user may not read the sample.
        :raises MascopeAPIError: If the API request fails.

        Example::

            fingerprint = mascope.samples.get_axis_fingerprint("sample-456")
            item = fingerprint.get("item")
            if item and item["mode_id"]:
                print(item["mode_id"], item["lock"]["m_lock_eff"])
        """
        logger.debug("Fetching the axis fingerprint of sample {}", sample_id)
        return self._get(f"samples/{sample_id}/axis_fingerprint")

    def update(self, sample_id: str, sample_item: dict[str, Any]) -> dict[str, Any]:
        """Update a sample's fields: its name, type, attributes and the rest.

        The route takes the whole sample, not only what changes, so start
        from :meth:`get` and change what you mean to; fields the route does
        not take are ignored::

            sample = mascope.samples.get(sample_id)
            mascope.samples.update(sample_id, {**sample, "sample_item_name": "Blank 1"})

        An ingested sample's type is ``ACQUISITION``, which only the system
        sets, and the route refuses a sample that carries it: change
        ``sample_item_type`` to a user type in the same call.

        The batch cannot be changed here: send the sample's own
        ``sample_batch_id``, or the route refuses the call. Move a sample to
        another batch with :meth:`move`.

        :param sample_id: The sample.
        :type sample_id: str
        :param sample_item: The sample's fields, as :meth:`get` returns them.
        :type sample_item: dict[str, Any]
        :return: The updated sample.
        :rtype: dict[str, Any]
        :raises PermissionDeniedError: Without the editor role on the sample,
            or the owner role for a locked sample.
        :raises ValidationError: If a required field is missing, a type only
            the system sets is given, or ``sample_batch_id`` is not the
            sample's own batch.
        """
        return self._write(
            "PATCH",
            f"sample/items/{sample_id}",
            Needs(
                "update",
                "sample",
                sample_id,
                "editor on the sample (a locked sample: the owner role)",
            ),
            data={"sample_item": sample_item},
            # Sets the whole sample to what is sent.
            idempotent=True,
        )

    def move(self, sample_ids: Sequence[str], batch_id: str) -> dict[str, Any]:
        """Move samples into another batch.

        The move runs in the background on the server: the call returns when
        it has started. A locked sample cannot be moved.

        :param sample_ids: The samples.
        :type sample_ids: Sequence[str]
        :param batch_id: The batch to move them into.
        :type batch_id: str
        :return: The server's ``message`` and the task's ``process_id``.
        :rtype: dict[str, Any]
        :raises PermissionDeniedError: Without the editor role on the samples
            and on the destination batch.
        """
        return self._write(
            "POST",
            "sample/items/move",
            Needs(
                "move samples into",
                "batch",
                batch_id,
                "editor on the samples and on the batch",
            ),
            data={"sample_batch_id": batch_id, "sample_item_ids": list(sample_ids)},
        )

    def copy(self, sample_ids: Sequence[str], batch_id: str) -> dict[str, Any]:
        """Copy samples into a batch.

        The copy runs in the background on the server: the call returns when
        it has started, and the copies appear in :meth:`list` once done.

        :param sample_ids: The samples.
        :type sample_ids: Sequence[str]
        :param batch_id: The batch to copy them into.
        :type batch_id: str
        :return: The server's ``message`` and the task's ``process_id``.
        :rtype: dict[str, Any]
        :raises PermissionDeniedError: Without the guest role on the samples
            and the editor role on the destination batch.
        """
        return self._write(
            "POST",
            "sample/items/copy",
            Needs(
                "copy samples into",
                "batch",
                batch_id,
                "guest on the samples and editor on the batch",
            ),
            data={"sample_batch_id": batch_id, "sample_item_ids": list(sample_ids)},
        )
