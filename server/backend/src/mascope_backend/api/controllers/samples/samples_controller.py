import asyncio
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

import numpy as np
from fastapi import HTTPException
from sqlalchemy import Integer, and_, func, select

import mascope_backend.api.lib.intensity_units as m_units
import mascope_signal.compute as m_compute
from mascope_backend.api.controllers.calibration.lib.collection_version import (
    collection_stale,
    current_collection_versions,
    recorded_version,
)
from mascope_backend.api.controllers.sample.files.process.census import (
    holds_only_fragmentation_scans,
)
from mascope_backend.api.controllers.samples.lib.samples_fetch import fetch_sample
from mascope_backend.api.controllers.samples.lib.samples_segments import (
    read_sample_segments,
    with_stream_rows,
)
from mascope_backend.api.lib.api_features import api_controller
from mascope_backend.api.lib.datetimes import as_utc
from mascope_backend.api.lib.exceptions.api_exceptions import (
    ApiException,
    NotFoundException,
)
from mascope_backend.api.lib.sorting import order_by_column
from mascope_backend.api.lib.stale_peak_store import is_stale_peak_store
from mascope_backend.api.models.samples.sample_pydantic_model import SampleSortColumn
from mascope_backend.api.models.target.collections.config import (
    target_collection_config,
)
from mascope_backend.api.new.axis_fingerprint import service as m_fingerprint
from mascope_backend.api.new.instrument_configs.lib import file_line_width
from mascope_backend.api.new.metadata.acquisition_service import effective_by_file
from mascope_backend.api.new.ms2.inventory import ms2_group_count, sample_ms2_groups
from mascope_backend.db import (
    MatchCollection,
    MatchSample,
    SampleFile,
    TargetCollection,
    async_session,
)
from mascope_backend.db.views import Sample
from mascope_backend.json_safe import non_finite_to_none
from mascope_backend.runtime import runtime
from mascope_file.io import load_coord, load_peak_data
from mascope_file.name import get_instrument_type, get_sample_file_type
from mascope_signal.peak import get_peaks
from mascope_thermo.thermo import NoScansFoundError


# How many samples a refusal names before it counts the rest.
_MAX_NAMED_SAMPLES = 10

#: The scans ``get_samples_centroids`` serves of a sample: ``all`` of its
#: polarity in its window, or the ``sample``'s own, its peak list's.
CentroidScans = Literal["all", "sample"]


def _nearest_listed_mz(filename: str, peak_mz: float) -> float:
    """The m/z, among the peaks the file lists, nearest to an asked one.

    What a client asks by m/z is answered from the peaks the sample lists -
    the composite's, for a file detected per stream - and not from every
    row the store holds, where a reading the composite leaves out can be the
    nearer. The timeseries loader answers any stored row by its label, so
    the label is what it is handed.

    :param filename: Sample file filename
    :type filename: str
    :param peak_mz: The m/z asked for
    :type peak_mz: float
    :return: The nearest listed m/z, or the asked one where nothing is listed
    :rtype: float
    """
    listed = load_peak_data(filename).mz.values
    if listed.size == 0:
        return peak_mz
    return float(listed[np.abs(listed - peak_mz).argmin()])


#: The quality keys a sample list leaves out of a calibration record: the
#: lines of a TOF fit (:func:`_listed_mz_calibration`).
_LISTED_WITHOUT = frozenset({"points", "missing"})


def _listed_mz_calibration(record: dict | None) -> dict | None:
    """A sample's calibration record as a sample list carries it.

    A TOF fit's quality block lists every calibrant line the fit chose from
    (``quality.points``) and every line it is held to that it did not get
    (``quality.missing``), which no list reads: the sample's badge reads the
    counts, the errors and the ``span``, and the calibration dialog reads the
    points and the missing lines of the fit it previews, from
    ``GET /calibration/mz_calibration``. The list leaves both out, so a
    batch's list does not carry the lines of every sample in it. The stored
    record is not changed.

    :param record: ``sample_file.mz_calibration``, or None
    :type record: dict | None
    :return: The record without ``quality.points`` and ``quality.missing``,
        the record itself where it has neither
    :rtype: dict | None
    """
    quality = record.get("quality") if isinstance(record, dict) else None
    if not isinstance(quality, dict) or not _LISTED_WITHOUT & quality.keys():
        return record
    return {
        **record,
        "quality": {
            key: value for key, value in quality.items() if key not in _LISTED_WITHOUT
        },
    }


def _alarming_subquery():
    """Whether each sample has an alarm: one row per sample_item_id.

    A sample has one when a collection of an alarming type (SCREENING) matched
    it at the alarm's category or above. Its chip shows the compound that
    stands for it, which ranks such a match first (``set_alarm_mode`` in
    match_aggregate.py), so the mark sits on the compound that raised it and
    never on a finding of another collection.

    :return: Subquery of sample_item_id and alarming (1 or 0).
    """
    config = target_collection_config
    return (
        select(
            MatchCollection.sample_item_id,
            func.max(
                and_(
                    TargetCollection.target_collection_type.in_(
                        config.APP_ALARMING_COLLECTION_TYPES
                    ),
                    MatchCollection.match_category >= config.ALARM_MIN_MATCH_CATEGORY,
                ).cast(Integer)
            ).label("alarming"),
        )
        .join(
            TargetCollection,
            TargetCollection.target_collection_id
            == MatchCollection.target_collection_id,
        )
        .group_by(MatchCollection.sample_item_id)
        .subquery()
    )


@api_controller()
async def get_samples(
    sample_item_id: str | None = None,
    sample_file_id: str | None = None,
    sample_batch_id: str | None = None,
    filename: str | None = None,
    instrument: str | None = None,
    sample_item_type: list[str] | None = None,
    datetime_min: datetime | None = None,
    datetime_max: datetime | None = None,
    polarity: list[str] | None = None,
    match_category_min: int | None = None,
    sort: str = "datetime_utc",
    order: str = "asc",
) -> dict:
    """
    Retrieves samples with nested match data and alarming status.

    Includes match information if available, including the alarming flag:
    whether a screening collection matched the sample (``_alarming_subquery``).

    :param sample_item_id: Filter by sample item ID, defaults to None
    :type sample_item_id: str | None
    :param sample_file_id: Filter by sample file ID, defaults to None
    :type sample_file_id: str | None
    :param sample_batch_id: Filter by sample batch ID, defaults to None
    :type sample_batch_id: str | None
    :param filename: Filter by filename, defaults to None
    :type filename: str | None
    :param instrument: Filter by instrument name, defaults to None
    :type instrument: str | None
    :param sample_item_type: Filter by sample item types, defaults to None
    :type sample_item_type: list[str] | None
    :param datetime_min: Keep samples acquired at or after this time (inclusive;
        a value with no offset is read as UTC), defaults to None
    :type datetime_min: datetime | None
    :param datetime_max: Keep samples acquired at or before this time (inclusive;
        a value with no offset is read as UTC), defaults to None
    :type datetime_max: datetime | None
    :param polarity: Filter by ion polarity modes, defaults to None
    :type polarity: list[str] | None
    :param match_category_min: Filter by minimum match category, defaults to None
    :type match_category_min: int | None
    :param sort: Column name to sort results by, defaults to "datetime_utc"
    :type sort: str
    :param order: Sorting order ("asc" or "desc"), defaults to "asc"
    :type order: str
    :return: Dictionary with status, message, results count, and sample data
        with nested match information, and each sample's ``ms2_group_count``:
        how many MS2 groups the group inventory lists for it, 0 for a sample
        with none. A sample's ``mz_calibration`` leaves out a TOF fit's
        ``quality.points`` and ``quality.missing``
        (:func:`_listed_mz_calibration`), and its
        ``mz_calibration_collection_stale`` says whether that fit was made on
        another version of the calibration collection than its mode offers a
        fit now: None for a record that names no version
        (``calibration/lib/collection_version.py``). Its
        ``acquisition_metadata`` is the effective acquisition metadata of
        its file, read through live: registry field key -> value, ``{}``
        for a file with none
        (:func:`~mascope_backend.api.new.metadata.acquisition_service.effective_values`)
    :rtype: dict
    """
    async with async_session() as session:
        alarming_subq = _alarming_subquery()

        # Main query
        stmt = (
            select(
                Sample,
                MatchSample,
                alarming_subq.c.alarming,
                ms2_group_count(Sample),
            )
            .outerjoin(MatchSample, Sample.sample_item_id == MatchSample.sample_item_id)
            .outerjoin(
                alarming_subq, Sample.sample_item_id == alarming_subq.c.sample_item_id
            )
        )

        if sample_item_id:
            stmt = stmt.filter(Sample.sample_item_id == sample_item_id)

        if sample_file_id:
            stmt = stmt.filter(Sample.sample_file_id == sample_file_id)

        if sample_batch_id:
            stmt = stmt.filter(Sample.sample_batch_id == sample_batch_id)

        if filename:
            stmt = stmt.filter(Sample.filename == filename)

        if instrument:
            stmt = stmt.filter(Sample.instrument == instrument)

        if sample_item_type:
            stmt = stmt.filter(Sample.sample_item_type.in_(sample_item_type))

        if datetime_min:
            stmt = stmt.where(Sample.datetime_utc >= as_utc(datetime_min))
        if datetime_max:
            stmt = stmt.where(Sample.datetime_utc <= as_utc(datetime_max))

        if polarity is not None:
            stmt = stmt.filter(Sample.polarity.in_(polarity))

        if match_category_min is not None:
            stmt = stmt.filter(MatchSample.match_category >= match_category_min)

        # Apply sorting
        stmt = stmt.order_by(order_by_column(Sample, sort, order, SampleSortColumn))

        result = await session.execute(stmt)
        rows = result.all()

        data = []
        for row in rows:
            sample_data = {
                column.name: getattr(row.Sample, column.name)
                for column in Sample.__table__.columns
            }
            sample_data["mz_calibration"] = _listed_mz_calibration(
                sample_data["mz_calibration"]
            )

            if row.MatchSample:
                match_data = {
                    column.name: getattr(row.MatchSample, column.name)
                    for column in MatchSample.__table__.columns
                }
                # Add alarming as extra field (not part of MatchSample model)
                match_data["alarming"] = (
                    bool(row.alarming) if row.alarming is not None else False
                )
            else:
                match_data = {
                    "match_sample_id": None,
                    "sample_item_id": row.Sample.sample_item_id,
                    "match_score": None,
                    "match_category": None,
                    "sample_peak_intensity_sum": None,
                    "match_sample_utc_created": None,
                    "match_sample_utc_modified": None,
                    "alarming": False,
                }

            sample_data["match"] = match_data
            sample_data["ms2_group_count"] = row.ms2_group_count
            # The unit of each intensity the sample's values are read in, so a
            # client labels what it draws of the sample without a rule of its
            # own: the match's intensity sum above is in "intensity".
            sample_data["intensity_units"] = m_units.intensity_units(
                row.Sample.instrument_type
            )
            data.append(sample_data)

        await mark_collection_stale(session, data)
        # The acquisition metadata each sample reads through from its file,
        # live, in whichever batch it is (decision 9 of
        # docs/dev/sample_filters_and_metadata.md).
        effective = await effective_by_file(
            session, [sample["sample_file_id"] for sample in data]
        )
        for sample in data:
            sample["acquisition_metadata"] = effective.get(sample["sample_file_id"], {})

        return {
            "status": "success",
            "message": f"{len(data)} samples retrieved successfully",
            "results": len(data),
            "data": data,
        }


async def mark_collection_stale(session, samples: list[dict]) -> None:
    """Set ``mz_calibration_collection_stale`` on each sample dict in place.

    Whether each TOF fit was made on its mode's calibration collection as it
    stands now (:func:`collection_stale`), the collection read once per mode.
    ``None`` for a sample whose record names no collection version.

    :param session: An open database session.
    :param samples: Sample dicts carrying ``ionization_mode_id`` and
        ``mz_calibration``.
    """
    modes = {
        sample["ionization_mode_id"]
        for sample in samples
        if sample["ionization_mode_id"]
        and recorded_version(sample["mz_calibration"]) is not None
    }
    versions = await current_collection_versions(session, modes) if modes else {}
    for sample in samples:
        mode_id = sample["ionization_mode_id"]
        sample["mz_calibration_collection_stale"] = (
            collection_stale(sample["mz_calibration"], versions[mode_id])
            if mode_id in versions
            else None
        )


async def sample_line_width(sample: Sample) -> dict:
    """The instrument class of a sample's file and the width of its lines.

    What a client comparing itself to the sample would otherwise measure from
    the raw profile: the class the assignment engine reads the file as, and
    the line width detection fitted, at a reference m/z
    (:func:`~mascope_backend.api.new.instrument_configs.lib.file_line_width`).
    Answered whether or not the sample has an assignment run.

    The class is the engine's rule (:func:`mascope_file.name.get_instrument_type`:
    the data file, the props, the instrument's name), and where none of those
    says, the class the file's row recorded at ingest.

    :param sample: The sample view row.
    :return: ``instrument_class`` (``orbi`` or ``tof``), ``reference_mz``,
        ``resolution`` and ``fwhm_ppm``.
    """
    try:
        instrument_class = await asyncio.to_thread(get_instrument_type, sample.filename)
    except ValueError:
        async with async_session() as session:
            instrument_class = await session.scalar(
                select(SampleFile.instrument_type).where(
                    SampleFile.sample_file_id == sample.sample_file_id
                )
            )
    width = await file_line_width(sample.filename, polarity=sample.polarity)
    return {"instrument_class": instrument_class, **width}


@api_controller()
async def get_sample(
    sample_item_id: str,
) -> dict:
    """
    Retrieves detailed information for a specific sample with nested match data and alarming status.

    :param sample_item_id: Unique identifier for the sample.
    :type sample_item_id: str
    :return: A dictionary containing detailed sample information, match data (if available), and match collection types (if available),
        and ``ms2_groups``: the MS2 groups the group inventory lists for the
        sample, as the batch's groups route gives them
        (:func:`mascope_backend.api.new.ms2.inventory.group_record`), and
        ``mz_calibration_collection_stale`` as the sample list gives it
        (:func:`mark_collection_stale`).
    :rtype: dict
    :raises NotFoundException: If the sample with the specified item ID is not found.
    """
    async with async_session() as session:
        # Verify sample exists
        if not (sample := await session.get(Sample, sample_item_id)):
            raise NotFoundException(f"Sample with ID '{sample_item_id}' not found")

        alarming_subq = _alarming_subquery()

        stmt = (
            select(
                Sample,
                MatchSample,
                alarming_subq.c.alarming,
            )
            .outerjoin(MatchSample, Sample.sample_item_id == MatchSample.sample_item_id)
            .outerjoin(
                alarming_subq, Sample.sample_item_id == alarming_subq.c.sample_item_id
            )
            .where(Sample.sample_item_id == sample_item_id)
        )

        result = await session.execute(stmt)

    row = result.first()

    sample_data = {
        column.name: getattr(row.Sample, column.name)
        for column in Sample.__table__.columns
    }
    if row.MatchSample:
        match_data = {
            column.name: getattr(row.MatchSample, column.name)
            for column in MatchSample.__table__.columns
        }
        # Convert aggregated 1/0 to boolean
        match_data["alarming"] = (
            bool(row.alarming) if row.alarming is not None else False
        )
    else:
        match_data = {
            "match_sample_id": None,
            "sample_item_id": row.Sample.sample_item_id,
            "match_score": None,
            "match_category": None,
            "sample_peak_intensity_sum": None,
            "match_sample_utc_created": None,
            "match_sample_utc_modified": None,
            "alarming": False,
        }

    sample_data["match"] = match_data
    sample_data["intensity_units"] = m_units.intensity_units(row.Sample.instrument_type)
    async with async_session() as session:
        await mark_collection_stale(session, [sample_data])
    sample_data["ms2_groups"] = await sample_ms2_groups(row.Sample)
    sample_data["line_width"] = await sample_line_width(row.Sample)

    return {
        "status": "success",
        "message": f"Sample '{sample.sample_item_name}' retrieved successfully",
        "data": sample_data,
    }


@api_controller()
async def get_sample_peaks(
    sample_item_id: str,
    areas: bool = True,
    heights: bool = True,
    average: bool = True,
    t_min: float | None = None,
    t_max: float | None = None,
    mz_min: float | None = None,
    mz_max: float | None = None,
    matches: bool = False,
) -> dict:
    """
    Retrieve peak data from a sample with automatic polarity filtering.

    Extracts peak areas and/or heights for a sample, automatically filtered
    by the sample's polarity. Supports optional time and m/z range filtering.

    When ``t_min`` or ``t_max`` is provided, peak intensities are aggregated
    from the per-scan timeseries data instead of pre-computed sums.  Peaks
    whose timeseries have not been computed are excluded, and a warning says
    so: in the response's ``warnings`` list, and folded into its message for
    a client that reads only that.

    :param sample_item_id: Unique identifier for the sample
    :type sample_item_id: str
    :param areas: If True, include peak areas in the response
    :type areas: bool
    :param heights: If True, include peak heights in the response
    :type heights: bool
    :param average: If True, return averaged peak data; if False, return summed peak data
    :type average: bool
    :param t_min: Minimum time limit in seconds, defaults to sample's t0 if not provided
    :type t_min: float | None
    :param t_max: Maximum time limit in seconds, defaults to sample's t1 if not provided
    :type t_max: float | None
    :param mz_min: Start of the optional m/z range, defaults to None
    :type mz_min: float | None
    :param mz_max: End of the optional m/z range, defaults to None
    :type mz_max: float | None
    :param matches: If True, include match data in the response
    :type matches: bool

    :raises ValueError: If time limits are invalid or m/z range is invalid
    :raises NotFoundException: If sample or sample file is not found or hasn't been processed

    :return: Dictionary containing filtered peak data with m/z values and areas/heights
    :rtype: dict
    """
    from mascope_backend.api.controllers.samples.lib.samples_matches import (
        query_peak_matches,
    )
    from mascope_backend.api.controllers.samples.lib.samples_peaks import extract_peaks

    sample = await fetch_sample(sample_item_id)

    peak_data = await asyncio.to_thread(
        extract_peaks,
        filename=sample.filename,
        polarity=sample.polarity,  # type: ignore[attr-defined]
        sample_t0=sample.t0,  # type: ignore[attr-defined]
        sample_t1=sample.t1,  # type: ignore[attr-defined]
        areas=areas,
        heights=heights,
        average=average,
        t_min=t_min,
        t_max=t_max,
        mz_min=mz_min,
        mz_max=mz_max,
    )
    # Where the sample's spectrum is stitched from several scan streams, the
    # stream each peak came from: nothing is rescaled where two streams meet,
    # so a peak's intensity reads against its own segment. None otherwise,
    # for the peaks and for the segments alike.
    segments = await _segments_of(sample)

    # Carried by either answer. With every peak left out of a time-ranged read
    # the answer is empty, and "no peaks found" on its own reads as a sample
    # that has none.
    #
    # Twice over: as a list beside the data, which a client reads as it is,
    # and folded into the message, which is all an older client reads. The
    # message quotes the sample's name, so a client that has to find the
    # warnings in it can be misled by a sample named for the marker; the list
    # is there so that none has to.
    warnings = list(peak_data.warnings)
    warning_text = "".join(f" Warning: {warning}" for warning in warnings)

    if peak_data.count == 0:
        return {
            "message": (
                f"No peaks found in sample '{sample.sample_item_name}' "
                f"with polarity '{sample.polarity}'.{warning_text}"
            ),
            "results": 0,
            "warnings": warnings,
            "data": {
                "peak_id": [],
                "mz": [],
                "area": [] if areas else None,
                "height": [] if heights else None,
                "sparsity": [],
                "signal_to_noise": [],
                "n_scans": [],
                "n_scans_total": [],
                "match": [] if matches else None,
                "segment": [] if segments else None,
                "segments": segments.described if segments else None,
            },
        }

    # --- Build response data ---
    response_data: dict = {
        "peak_id": peak_data.peak_ids,
        "mz": peak_data.mz_values,
        "sparsity": peak_data.sparsity,
        # None for a file that stores no noise estimate, never a zero: an
        # engine reading this endpoint scores an absent isotopologue against
        # the noise where there is one and against abundance alone where there
        # is not, and a zero would say "measured, and noise-free". The same
        # for one peak with no estimate, which the store holds as NaN: a TOF
        # peak with no baseline left around it, or a flat one. The route sends
        # it as None itself: the response's fallback render would log every
        # such answer as a route that left a value undecided.
        "signal_to_noise": non_finite_to_none(peak_data.signal_to_noise),
        # How many of the scans averaged into each peak hold it, and how many
        # those are, on an Orbitrap file: a dim line missing from part of the
        # scans reads diluted by the share it missed, and an engine reading
        # this endpoint can read it over its present scans instead. None for
        # a file that keeps no count (a TOF file, or one detected before the
        # count was kept), never a zero, which would say "in no scan".
        "n_scans": peak_data.n_scans,
        "n_scans_total": peak_data.n_scans_total,
        "segment": peak_data.streams if segments else None,
        "segments": segments.described if segments else None,
    }
    if areas:
        response_data["area"] = peak_data.areas
    if heights:
        response_data["height"] = peak_data.heights

    if matches:
        response_data["match"] = await query_peak_matches(
            sample.sample_item_id,
            sample.instrument,
            peak_data.peak_ids,
            instrument_type=sample.instrument_type,
        )
    else:
        response_data["match"] = None

    # --- Build response message ---
    message = (
        f"Successfully loaded {peak_data.count} peaks from sample "
        f"'{sample.sample_item_name}' with polarity '{sample.polarity}'"
        f"{warning_text}"
    )

    return {
        "message": message,
        "results": peak_data.count,
        "warnings": warnings,
        "data": response_data,
    }


@api_controller()
async def get_sample_peak_timeseries(
    sample_item_id: str,
    peak_id: str | None = None,
    peak_mz: float | None = None,
    peak_mz_tolerance_ppm: float | None = None,
    t_min: float | None = None,
    t_max: float | None = None,
) -> dict:
    """
    Get timeseries of a given peak in a specified sample.

    The peak can be identified by either ``peak_id`` (exact) or ``peak_mz``
    (nearest within tolerance). When ``peak_id`` is provided, its m/z is
    resolved from the sample's peak data and ``peak_mz`` / tolerance are ignored.

    Returns the timeseries of the peak, filtered by the sample's polarity
    and time range.

    :param sample_item_id: Sample item ID
    :type sample_item_id: str
    :param peak_id: Unique peak identifier; if provided, peak_mz is ignored
    :type peak_id: str | None
    :param peak_mz: m/z of the peak to get timeseries for
    :type peak_mz: float | None
    :param peak_mz_tolerance_ppm: Tolerance for m/z difference (only used with peak_mz)
    :type peak_mz_tolerance_ppm: float | None
    :param t_min: Minimum time limit in seconds
    :type t_min: float | None
    :param t_max: Maximum time limit in seconds
    :type t_max: float | None
    :raises ValueError: If neither peak_id nor peak_mz is provided
    :raises NotFoundException: If sample, sample file, or peak_id is not found
    :return: Dictionary with keys:
        "peak_id": peak ID (if resolved),
        "mz": m/z of the peak in sample (None if no peak within tolerance),
        "height": peak height at time points (empty if no peak within tolerance),
        "time": time coordinates (empty if no peak within tolerance)
    :rtype: dict
    """
    # Step 1: Get sample data and extract required fields
    sample = await fetch_sample(sample_item_id)

    # Step 1b: Resolve peak_id to m/z if provided
    resolved_peak_id = None
    if peak_id is not None:
        filename = sample.filename

        def _load_peak_coords():
            mz_values = load_coord(filename, "peak_timeseries", "mz")
            try:
                peak_ids = load_coord(filename, "peak_timeseries", "peak_id")
            except KeyError as e:
                # A store written before peak ids were kept: stale, as the
                # peaks read of the same sample says
                raise m_compute.peak_ids_missing() from e
            return peak_ids, mz_values

        try:
            peak_ids, mz_values = await asyncio.to_thread(_load_peak_coords)
        except FileNotFoundError as e:
            raise NotFoundException(
                f"Sample file with name '{sample.filename}' was not found or has not been processed"
            ) from e

        mask = peak_ids == peak_id
        if not mask.any():
            raise NotFoundException(
                f"Peak ID '{peak_id}' not found in sample '{sample.sample_item_name}'"
            )

        peak_mz = float(mz_values[mask][0])
        peak_mz_tolerance_ppm = float("inf")  # exact match, skip tolerance check
        resolved_peak_id = peak_id

    # Step 2: Validate and set effective time limits with auto-correction
    t_min_eff, t_max_eff, time_adjustment_info = _validate_time_range(
        t_min, t_max, sample.t0, sample.t1
    )

    # Step 3: Get filtered scan timestamps using sample's polarity and time range (adjusted values)
    try:
        time_array = await asyncio.to_thread(
            m_compute.get_scan_timestamps,
            base_filename=sample.filename,
            t_min=t_min_eff,
            t_max=t_max_eff,
            polarity=sample.polarity,
        )
    except NoScansFoundError:
        # The scans asked for are MS1 scans. An acquisition of fragmentation
        # scans alone has none, and so no peak with a timeseries: answered
        # as no scans in the range are, below, as the spectrum is. A
        # selection of an MS1 sample that holds nothing still fails.
        if not await holds_only_fragmentation_scans(sample.filename):
            raise
        time_array = []

    if len(time_array) == 0:
        return {
            "message": f"No scans found for sample '{sample.filename}' with polarity '{sample.polarity}' in time range [{t_min_eff}, {t_max_eff}] seconds.",
            "results": 0,
            "data": {
                "peak_id": resolved_peak_id,
                "mz": None,
                "height": [],
                "time": [],
            },
        }

    # Step 4: Load sample file data
    try:
        label = peak_mz
        if resolved_peak_id is None:
            # A client's m/z, not a row's label: the row it is answered from
            # is the listed peak nearest to it, resolved before asking for
            # the timeseries, which answers any stored row by its label - a
            # reading the composite leaves out included, where that one is
            # the nearer of two. The m/z asked stays what the tolerance below
            # is measured from, so an ask nothing listed is near is refused.
            label = await asyncio.to_thread(
                _nearest_listed_mz, sample.filename, peak_mz
            )
        sample_file = await m_compute.load_peak_timeseries(sample.filename, [label])
        peaks = await asyncio.to_thread(get_peaks, sample_file, "height")
    except FileNotFoundError:
        raise NotFoundException(f"Sample file '{sample.filename}' not found")

    if len(peaks.mz) == 0:
        return {
            "message": f"No peaks found for sample '{sample.filename}' with polarity '{sample.polarity}' in time range [{t_min_eff}, {t_max_eff}] seconds.",
            "results": 0,
            "data": {
                "peak_id": resolved_peak_id,
                "mz": None,
                "height": [],
                "time": [],
            },
        }
    # Step 5: Filter sample file peaks to include times in filtered time_array and
    # select nearest to requested peak m/z
    peak_timeseries = await asyncio.to_thread(
        lambda: (
            peaks.sel(time=time_array, method="nearest")
            .sel(mz=peak_mz, method="nearest")
            .compute()
        )
    )

    # Step 6: Validate m/z tolerance and return timeseries data
    peak_mz_data = peak_timeseries.mz.item()

    # Calculate difference of the sample peak m/z to requested peak m/z
    mz_diff = peak_mz_data - peak_mz  # [Th]
    mz_diff_ppm = mz_diff / peak_mz * 1e6  # [ppm]

    # No peak found within given m/z tolerance
    if abs(mz_diff_ppm) > peak_mz_tolerance_ppm:
        message = (
            f"No peak found within given m/z tolerance {peak_mz_tolerance_ppm} ppm "
            f"of requested m/z {peak_mz} in sample '{sample.sample_item_name}' "
            f"with '{sample.polarity}' polarity."
        )
        return {
            "message": message,
            "results": 0,
            "data": {"peak_id": resolved_peak_id, "mz": None, "height": [], "time": []},
        }

    message = (
        f"Retrieved timeseries with {len(peak_timeseries.time.values)} data points "
        f"for peak m/z {peak_mz} in sample '{sample.sample_item_name}' "
        f"with '{sample.polarity}' polarity."
    )
    if time_adjustment_info:
        message += time_adjustment_info

    # Replace NaN values with None for JSON serialization
    heights_array = peak_timeseries.values.astype(float)
    heights_array = np.where(np.isnan(heights_array), None, heights_array)
    heights_list = heights_array.tolist()

    # Resolve peak_id from the timeseries if not already provided
    if resolved_peak_id is None and hasattr(peak_timeseries, "peak_id"):
        resolved_peak_id = str(peak_timeseries.peak_id.item())

    return {
        "message": message,
        "results": len(peak_timeseries.time.values),
        "data": {
            "peak_id": resolved_peak_id,
            "mz": peak_mz_data,
            "height": heights_list,
            "time": peak_timeseries.time.values.tolist(),
        },
    }


@api_controller()
async def compute_sample_peak_timeseries(
    sample_item_id: str,
    peak_ids: list[str],
) -> dict:
    """
    Compute and store the time series of many peaks of a sample, in one pass.

    The peaks are named by id and resolved to their m/z as
    :func:`get_sample_peak_timeseries` resolves one. Those without a time
    series are computed together, by one read of the sample's file
    (``mascope_signal.compute.load_peak_timeseries``), where asking for them
    one at a time reads it once each. Those that have one already are counted
    and left as they are. No series is returned: a time-ranged read of the
    sample's peaks lists them from now on.

    An id the sample has no peak under is reported by id and computes
    nothing; the others are computed all the same. A failure of the pass
    fails the whole request: it is one call, and what it computed before
    failing is not stored.

    :param sample_item_id: Sample item ID
    :type sample_item_id: str
    :param peak_ids: The ids of the peaks to compute; an id given twice is
        computed once
    :type peak_ids: list[str]
    :raises NotFoundException: If the sample, or its processed file, is not
        found
    :raises StalePeakStoreError: If the sample's peak store keeps no peak ids
    :return: Dictionary with keys "message", "results" (the number computed)
        and "data": "requested" (distinct ids asked for), "computed",
        "already_computed" and "not_found" (the ids the sample has no peak
        under, in the order asked)
    :rtype: dict
    """
    sample = await fetch_sample(sample_item_id)
    filename = sample.filename
    requested = list(dict.fromkeys(peak_ids))

    def _load_peak_rows():
        mz_values = load_coord(filename, "peak_timeseries", "mz")
        try:
            stored_ids = load_coord(filename, "peak_timeseries", "peak_id")
        except KeyError as e:
            # A store written before peak ids were kept: stale, as the
            # peaks read of the same sample says
            raise m_compute.peak_ids_missing() from e
        is_computed = load_coord(filename, "peak_timeseries", "is_timeseries_computed")
        return stored_ids, mz_values, is_computed

    try:
        stored_ids, mz_values, is_computed = await asyncio.to_thread(_load_peak_rows)
    except FileNotFoundError as e:
        raise NotFoundException(
            f"Sample file with name '{filename}' was not found or has not been processed"
        ) from e

    # The first row of an id, as the one-peak route reads it
    row_of: dict[str, int] = {}
    for row, stored_id in enumerate(stored_ids.tolist()):
        row_of.setdefault(str(stored_id), row)

    not_found = [peak_id for peak_id in requested if peak_id not in row_of]
    known_rows = [row_of[peak_id] for peak_id in requested if peak_id in row_of]
    to_compute = [row for row in known_rows if not is_computed[row]]
    already_computed = len(known_rows) - len(to_compute)

    if to_compute:
        try:
            await m_compute.load_peak_timeseries(
                filename, [float(mz_values[row]) for row in to_compute]
            )
        except FileNotFoundError as e:
            raise NotFoundException(f"Sample file '{filename}' not found") from e

    message = (
        f"Computed the timeseries of {len(to_compute)} peak(s) of sample "
        f"'{sample.sample_item_name}'; {already_computed} had one already."
    )
    if not_found:
        message += (
            f" {len(not_found)} id(s) name no peak of the sample: "
            f"{', '.join(not_found[:10])}{' ...' if len(not_found) > 10 else ''}"
        )
    return {
        "message": message,
        "results": len(to_compute),
        "data": {
            "requested": len(requested),
            "computed": len(to_compute),
            "already_computed": already_computed,
            "not_found": not_found,
        },
    }


@dataclass(frozen=True)
class _ListedSegments:
    """A sample's segments, read and described for an answer."""

    described: list[dict]


async def _segments_of(sample) -> _ListedSegments | None:
    """The segments of a sample's composite with what its file's stream rows
    say of them, or None where its store stitches nothing of its polarity.

    None as well for a store that cannot say - one that carries no map, or
    only part of what a per-stream store does. The peak listing answers for
    such a store as it did before it named segments, and what is wrong with
    the store is said by the reads that refuse it."""
    try:
        segments = await asyncio.to_thread(
            read_sample_segments, sample.filename, sample.polarity
        )
    except ValueError:
        return None
    if segments is None:
        return None
    return _ListedSegments(
        await with_stream_rows(sample.sample_file_id, segments.segments)
    )


@api_controller()
async def get_sample_spectrum(
    sample_item_id: str,
    t_min: float | None = None,
    t_max: float | None = None,
    mz_min: float | None = None,
    mz_max: float | None = None,
) -> dict:
    """
    Retrieves the spectrum data from a sample.

    This endpoint extracts averaged spectrum data for a sample, automatically filtered
    by the sample's polarity and optional time and/or m/z ranges.

    Steps:
    - Get sample data and extract required fields (t0, t1, polarity).
    - Set effective time limits with validation and auto-correction.
    - Compute averaged spectrum in the time range with polarity filtering.
    - Filter by m/z range if provided.
    - Extract m/z values and their corresponding intensities from the spectrum, filter out NaNs.
    - Return the spectrum data, including the total number of m/z points and optional metadata.

    :param sample_item_id: Unique identifier for the sample from which to retrieve the spectrum
    :type sample_item_id: str
    :param t_min: Minimum time limit in seconds, defaults to sample's t0 if not provided
    :type t_min: float | None
    :param t_max: Maximum time limit in seconds, defaults to sample's t1 if not provided
    :type t_max: float | None
    :param mz_min: Start of the optional m/z range, defaults to None
    :type mz_min: float | None
    :param mz_max: End of the optional m/z range, defaults to None
    :type mz_max: float | None
    :return: A dictionary containing spectrum data with m/z values, intensities, and metadata
    :rtype: dict
    """
    # - Get sample data
    sample = await fetch_sample(sample_item_id)

    # - Validate and set effective time limits with auto-correction
    t_min_eff, t_max_eff, time_adjustment_info = _validate_time_range(
        t_min, t_max, sample.t0, sample.t1
    )

    # - Compute averaged spectrum in the time range with polarity filtering
    intensity_unit = m_units.intensity_unit(
        sample.instrument_type, m_units.Quantity.SPECTRUM
    )

    # Use specific time range with polarity filtering.
    # One thread hop spans the call and the .tolist() materialization: the
    # spectrum is a lazy dask array, so offloading only the call would leave
    # every chunk read on the event loop.
    filename = sample.filename
    polarity = sample.polarity

    def _spectrum_arrays():
        # The polarity's signal as the sample reads it: stitched, each
        # stream over its own scans inside the sample's window, where the
        # store stitches the polarity; pooled otherwise. A listed peak is a
        # mean of the same stream, over the store's own scans - which can
        # hold a first scan the window leaves out - so it sits on the
        # profile it was detected in.
        spectrum = m_compute.get_sample_sum_signal(
            filename, polarity, t_min_eff, t_max_eff, average=True
        )
        if spectrum is None:
            return None
        if mz_min is not None and mz_max is not None:
            spectrum = spectrum.sel(mz=slice(mz_min, mz_max)).compute()
        # Filter out NaN values to ensure JSON serialization
        spectrum = spectrum.dropna(dim="mz", how="any")
        # A stitched signal says so itself: its samples carry their segment
        segments = (
            read_sample_segments(filename, polarity)
            if "segment" in spectrum.coords
            else None
        )
        runs = (
            segments.runs_of(spectrum.mz.values, spectrum.segment.values)
            if segments
            else None
        )
        return spectrum.mz.values.tolist(), spectrum.values.tolist(), segments, runs

    try:
        spectrum_arrays = await asyncio.to_thread(_spectrum_arrays)
    except NoScansFoundError:
        # A raw Orbitrap reader raises for a selection that holds no scans.
        # For the sample of an acquisition of fragmentation scans alone, which
        # has no MS1 scan in any window, that is the answer below: there is
        # no spectrum to show, and a browser opening such a sample is not
        # told its request was at fault. A selection of an MS1 sample that
        # holds nothing still is.
        if not await holds_only_fragmentation_scans(filename):
            raise
        spectrum_arrays = None

    # Check if spectrum computation returned None (no data found)
    if spectrum_arrays is None:
        message = (
            f"No spectrum data found for sample '{sample.sample_item_name}' "
            f"with '{sample.polarity}' polarity in time range "
            f"[{t_min_eff:.2f}s, {t_max_eff:.2f}s]. The sample file may not "
            f"contain scans of this polarity in the specified time window."
        )
        return {
            "message": message,
            "results": 0,
            "data": {
                "mz": [],
                "intensity": [],
                "intensity_unit": intensity_unit,
                "segments": None,
                "runs": None,
            },
        }

    mz_values, intensity_values, segments, runs = spectrum_arrays

    # - Return the spectrum data with metadata
    message = f"Retrieved spectrum data with {len(mz_values)} m/z points from sample '{sample.sample_item_name}' with '{sample.polarity}' polarity."

    if time_adjustment_info:
        message += time_adjustment_info

    return {
        "message": message,
        "results": len(mz_values),
        "data": {
            "mz": mz_values,
            "intensity": intensity_values,
            "intensity_unit": intensity_unit,
            # Where the spectrum is stitched from several scan streams: the
            # streams, and the map's runs in m/z order, each with the range
            # of positions its samples take in the arrays above. Nothing is
            # rescaled where two runs meet, so the signal can step there.
            # None for a spectrum of one stream, which is nearly every one.
            "segments": (
                await with_stream_rows(sample.sample_file_id, segments.segments)
                if segments
                else None
            ),
            "runs": runs,
        },
    }


@api_controller()
async def get_samples_centroids(
    sample_item_ids: list[str],
    independent_transaction: bool = False,
    user_id: int | None = None,
    process_id: str | None = None,
    parent_id: str | None = None,
    exclude: tuple[str, ...] = (),
    scans: CentroidScans = "all",
) -> dict:
    """Extracts centroids for a list of sample items by their IDs.

    :param sample_item_ids: List of sample item IDs for which to extract centroids.
    :type sample_item_ids: list[str]
    :param exclude: Names of the centroid flags whose centroids are left out
        (``mascope_thermo.backend.CENTROID_FLAGS``), defaults to none.
    :type exclude: tuple[str, ...], optional
    :param scans: ``"all"``, every scan of the sample's polarity starting in
        its window; ``"sample"``, only the scans its peak list is read from,
        as its axis fingerprint's ``item.scans`` lists them
        (``mascope_backend.api.new.axis_fingerprint.service``), each entry
        then marked ``scan_selection: "sample"``. Defaults to ``"all"``.
    :type scans: str, optional
    :param independent_transaction: Flag to indicate if the operation should be treated as an independent transaction, defaults to False.
    :type independent_transaction: bool, optional
    :param user_id: Current user triggered operation (for user notifications)
    :type user_id: int | None, optional
    :param process_id: Process identifier for tracking background operations, defaults to None.
    :type process_id: str | None, optional
    :param parent_id: Parent process identifier for tracking background operations, defaults to None.
    :type parent_id: str | None, optional
    :raises HTTPException: 422 when any of the samples has no Orbitrap raw
        file to read per-scan centroids from.
    :return: A dictionary containing the extracted centroids for each sample item ID.
    :rtype: dict
    """
    if not sample_item_ids:
        return {
            "message": "No sample items provided for centroid extraction.",
            "data": [],
        }

    runtime.logger.info(
        f"Extracting centroids for {len(sample_item_ids)} sample items: {sample_item_ids}"
    )

    # Step 1: Fetch sample items from the database in one go
    async with async_session() as session:
        stmt = select(Sample)
        stmt = stmt.where(Sample.sample_item_id.in_(sample_item_ids))
        result = await session.execute(stmt)
        sample_items = result.scalars().all()

    # Per-scan centroids are read from an Orbitrap raw file. A request naming
    # any sample without one - a TOF sample, or one whose raw file is not
    # kept - is refused before anything is extracted, as the request it is
    # rather than as a fault here.
    files = [(sample.sample_item_id, sample.filename) for sample in sample_items]
    without_raw = await asyncio.to_thread(
        lambda: [
            item_id
            for item_id, filename in files
            if get_sample_file_type(filename) != "orbi_raw"
        ]
    )
    if without_raw:
        named = ", ".join(without_raw[:_MAX_NAMED_SAMPLES])
        if len(without_raw) > _MAX_NAMED_SAMPLES:
            named += f" and {len(without_raw) - _MAX_NAMED_SAMPLES} more"
        raise HTTPException(
            status_code=422,
            detail=(
                "Per-scan centroids are read from Orbitrap raw files, and "
                f"these samples have none: {named}"
            ),
        )

    # The streams each sample's peak list is read from, where only its own
    # scans are asked for: selected as its axis fingerprint selects them.
    read_streams = (
        await m_fingerprint.samples_read_streams(
            [sample.sample_item_id for sample in sample_items]
        )
        if scans == "sample"
        else {}
    )

    # Step 2: Extract centroids for each sample item
    centroids = dict()
    for sample in sample_items:
        # Bind the ORM reads as defaults so they happen here on the loop, and
        # so the closure does not capture the loop variable (ruff B023).
        def _centroid_lists(
            filename=sample.filename,
            t0=sample.t0,
            t1=sample.t1,
            polarity=sample.polarity,
            streams=read_streams.get(sample.sample_item_id),
        ):
            own = None
            if scans == "sample":
                own = set(
                    m_fingerprint.item_scans(
                        m_fingerprint.scans_by_stream(
                            filename, polarity, t0, t1, streams
                        )
                    )
                )
            per_scan = m_compute.get_orbi_centroids_per_scan(
                base_filename=filename,
                t_min=t0,
                t_max=t1,
                polarity=polarity,
                # The peak list reads MS1 scans alone
                scan_type="Ms" if own is not None else None,
                exclude=exclude,
            )
            if own is not None:
                per_scan = [cen for cen in per_scan if cen["scan"] in own]
            selection = {"scan_selection": "sample"} if own is not None else {}
            return {
                **selection,
                "scan": [cen["scan"] for cen in per_scan],
                "masses": [cen["masses"].tolist() for cen in per_scan],
                "intensities": [cen["intensities"].tolist() for cen in per_scan],
                "resolutions": [cen["resolutions"].tolist() for cen in per_scan],
                "signal_to_noise": [
                    cen["signal_to_noise"].tolist() for cen in per_scan
                ],
                "flags": [cen["flags"].tolist() for cen in per_scan],
                "timestamp": [cen["timestamp"] for cen in per_scan],
                "mz_calibration_factor": [
                    cen["mz_calibration_factor"] for cen in per_scan
                ],
            }

        centroids[sample.sample_item_id] = await asyncio.to_thread(_centroid_lists)

    # Step 3: Return the extracted centroids
    return {
        "message": f"Extracted centroids for {len(sample_item_ids)} sample items.",
        "data": centroids,
    }


@api_controller()
async def get_samples_spectra(
    sample_item_ids: list[str],
    t_min: float | None = None,
    t_max: float | None = None,
    mz_min: float | None = None,
    mz_max: float | None = None,
) -> dict:
    """Retrieves the spectrum data from several sample items

    :param sample_item_ids: List of unique identifiers for the sample items from which to retrieve the spectra
    :type sample_item_ids: list[str]
    :param t_min: Minimum time limit in seconds, defaults to None
    :type t_min: float | None, optional
    :param t_max: Maximum time limit in seconds, defaults to None
    :type t_max: float | None, optional
    :param mz_min: Start of the optional m/z range, defaults to None
    :type mz_min: float | None, optional
    :param mz_max: End of the optional m/z range, defaults to None
    :type mz_max: float | None, optional
    :raises ValueError: If no sample_item_ids are provided or if more than 100 sample_item_ids are provided
    :raises ValueError: If the time limits are invalid or if the m/z range is invalid
    :return: A dictionary containing the spectra data for each sample item, including m/z values and intensities.
        One entry per sample asked for, in the order asked. A sample whose
        file's peak store is stale has an empty spectrum with a ``message``
        saying why, and is listed under ``stale`` with its file, so that
        whoever asked can have the store rebuilt. The ``warnings`` list says
        the same in a sentence: it is what a client that reads only
        ``data`` is told by, where the whole request failed before.
    :rtype: dict
    """
    if not sample_item_ids:
        raise ValueError("At least one sample_item_id must be provided")

    if len(sample_item_ids) > 100:
        raise ValueError("Cannot retrieve spectra for more than 100 samples at once")

    # Load all sample data in parallel
    sample_data_list = await asyncio.gather(
        *[fetch_sample(sample_id) for sample_id in sample_item_ids]
    )

    # Prepare the response data
    spectra_data = []
    stale: list[dict] = []
    for sample in sample_data_list:
        try:
            spectrum_response = await get_sample_spectrum(
                sample.sample_item_id, t_min, t_max, mz_min, mz_max
            )
        except ApiException as error:
            if not is_stale_peak_store(error):
                raise
            # A stale store is one file's condition, and its rebuild is not
            # this request's to wait for: the sample keeps its place in the
            # answer, empty, and every other sample is answered.
            stale.append(
                {
                    "sample_item_id": sample.sample_item_id,
                    "sample_file_id": sample.sample_file_id,
                    "filename": sample.filename,
                }
            )
            spectra_data.append(
                {
                    "mz": [],
                    "intensity": [],
                    "intensity_unit": m_units.intensity_unit(
                        sample.instrument_type, m_units.Quantity.SPECTRUM
                    ),
                    "segments": None,
                    "runs": None,
                    "message": error.user_message,
                }
            )
            continue
        spectra_data.append(spectrum_response["data"])

    message = "Spectra retrieved successfully."
    warnings: list[str] = []
    if stale:
        files = sorted({entry["filename"] for entry in stale})
        # Beside the data and not only in the message: the SDK pairs `data`
        # with the ids it asked for, so a stale sample is rows that are not
        # there, and `warnings` is the one thing it logs of an answer.
        warnings.append(
            f"No spectrum was read for {len(stale)} of the {len(spectra_data)} "
            f"sample{'s' if len(spectra_data) != 1 else ''} asked for: the peak "
            f"data of {len(files)} sample file{'s' if len(files) != 1 else ''} "
            f"has to be rebuilt first ({', '.join(files)})."
        )
        message = (
            f"Spectra retrieved for {len(spectra_data) - len(stale)} of "
            f"{len(spectra_data)} samples. The peak data of "
            f"{len(files)} sample file{'s' if len(files) != 1 else ''} has to be "
            "rebuilt before the spectra of the other "
            f"sample{'s' if len(stale) != 1 else ''} can be read: "
            f"{', '.join(files)}."
        )
    return {
        "message": message,
        "results": len(spectra_data),
        "warnings": warnings,
        "data": spectra_data,
        "stale": stale,
    }


def _validate_time_range(
    t_min: float | None, t_max: float | None, sample_t0: float, sample_t1: float
) -> tuple[float, float, str]:
    """
    Validate and set effective time limits based on sample's acquisition window.

    :param t_min: Minimum time limit in seconds
    :type t_min: float | None
    :param t_max: Maximum time limit in seconds
    :type t_max: float | None
    :param sample_t0: Sample acquisition start time in seconds
    :type sample_t0: float
    :param sample_t1: Sample acquisition end time in seconds
    :type sample_t1: float
    :return: Tuple of effective minimum and maximum time limits
    :rtype: tuple[float, float, str]
    """
    t_min_eff = t_min if t_min is not None else sample_t0
    t_max_eff = t_max if t_max is not None else sample_t1

    # Check for completely invalid ranges (user provided values outside sample window)
    if t_min is not None and t_min > sample_t1:
        raise ValueError(
            f"Requested minimum time ({t_min:.2f}s) is after sample's acquisition end time ({sample_t1:.2f}s)"
        )
    if t_max is not None and t_max < sample_t0:
        raise ValueError(
            f"Requested maximum time ({t_max:.2f}s) is before sample's acquisition start time ({sample_t0:.2f}s)"
        )

    # Auto-correct slight overshoots and track what was adjusted
    adjustments = []
    if t_min is not None and t_min < sample_t0:
        t_min_eff = max(sample_t0, t_min_eff)
        adjustments.append(f"minimum time from {t_min:.2f}s to {sample_t0:.2f}s")
    if t_max is not None and t_max > sample_t1:
        t_max_eff = min(sample_t1, t_max_eff)
        adjustments.append(f"maximum time from {t_max:.2f}s to {sample_t1:.2f}s")

    # Build user message if adjustments were made
    time_adjustment_info = ""
    if adjustments:
        adjustment_text = " and ".join(adjustments)
        warning_msg = f"Time range adjusted: {adjustment_text} to fit sample acquisition window [{sample_t0:.2f}s, {sample_t1:.2f}s]"
        # INFO: fires on common visualization requests and the adjustment is
        # already returned to the user in the response message
        runtime.logger.info(warning_msg)
        time_adjustment_info = f" {warning_msg}."
    else:
        time_adjustment_info = ""
    return t_min_eff, t_max_eff, time_adjustment_info
