"""Sample files resource for the Mascope SDK."""

import os
from collections.abc import Iterable
from datetime import datetime
from email.message import Message
from pathlib import Path
from typing import Any

import pandas as pd
from loguru import logger
from requests.exceptions import RequestException

from ..exceptions import MascopeConnectionError
from ._base import BaseResource, _coerce_datetime_columns, _coerce_utc_columns


#: How much of a downloaded file is held in memory at once.
_DOWNLOAD_CHUNK_BYTES = 1024 * 1024

#: Files requested per page of :meth:`SampleFilesResource.list` when no
#: ``limit`` is given.
LIST_PAGE_LIMIT = 1000

#: The columns an empty listing still has, so a caller can select them.
_LIST_COLUMNS = [
    "sample_file_id",
    "filename",
    "instrument",
    "instrument_type",
    "datetime",
    "datetime_utc",
    "acquisition_timezone",
    "length",
    "polarity",
]

#: The characters a path given as text may end in to name a directory.
_SEPARATORS = tuple(sep for sep in (os.sep, os.altsep) if sep)


def _attachment_name(content_disposition: str | None) -> str | None:
    """The file name a ``Content-Disposition`` header gives, without a path.

    Both forms are read: ``filename="..."`` and the RFC 5987
    ``filename*=utf-8''...`` a server sends for a name that is not ASCII.

    :param content_disposition: The header, or None when it was not sent.
    :return: The name's last path component, or None when there is none.
    """
    if not content_disposition:
        return None
    header = Message()
    header["Content-Disposition"] = content_disposition
    name = header.get_filename()
    # The name is the server's, but it is used as a path here: keep only its
    # last component, so it cannot write outside the directory asked for.
    name = os.path.basename((name or "").replace("\\", "/"))
    return name if name not in ("", ".", "..") else None


class SampleFilesResource(BaseResource):
    """Resource for sample file operations.

    A sample file is the acquisition a sample was cut from, as the instrument
    wrote it. A sample names its file in ``sample_file_id``
    (``mascope.samples.get(sample_id)["sample_file_id"]``).

    Example::

        from mascope_sdk import MascopeClient

        mascope = MascopeClient(workspace="My Workspace")

        # Every file acquired in September, in a batch or not
        files = mascope.sample_files.list(
            datetime_min="2026-09-01", datetime_max="2026-10-01"
        )

        file_id = mascope.samples.get("sample-456")["sample_file_id"]
        scans = mascope.sample_files.get_scans(
            file_id, fields=["FT Resolution:", "ScanType"]
        )
    """

    def get_scans(
        self,
        sample_file_id: str,
        *,
        fields: Iterable[str] | None = None,
        first_scan: int | None = None,
        last_scan: int | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        polarity: str | None = None,
    ) -> pd.DataFrame | None:
        """Get the scan table of a sample file: one row per scan, without its
        centroids.

        A row holds the scan's statistics (``ScanNumber``, ``StartTime`` in
        minutes, ``TIC``, ``ScanType``, ``MsType``, ...) and its trailer under
        the instrument's own labels, colon included (``"FT Resolution:"``,
        ``"Conversion Parameter B:"``). The table describes the file: scans of
        every MS order are in it and none is left out, so narrow it by
        ``MsType`` for the MS1 scans alone. No peak is read for it, which
        keeps it small and quick for a file whose centroids run to hundreds
        of megabytes.

        Only a file whose raw Orbitrap data is stored has a scan table; any
        other is refused, as the other Orbitrap-only reads are, with
        :class:`~mascope_sdk.exceptions.ValidationError`. A server older than
        the route answers any path it does not know with a 404, raised as
        :class:`~mascope_sdk.exceptions.NotFoundError`.

        :param sample_file_id: The ID of the sample file.
        :type sample_file_id: str
        :param fields: The columns to return: statistics fields and trailer
            labels, spelled as the table spells them. ``ScanNumber`` is always
            returned. A name the file does not use is left out, with a
            warning; every column is returned when this is omitted.
        :type fields: Iterable[str], optional
        :param first_scan: Only the scans from this scan number on.
        :type first_scan: int, optional
        :param last_scan: Only the scans up to this scan number.
        :type last_scan: int, optional
        :param t_min: Only the scans starting at this time [s] or later.
        :type t_min: float, optional
        :param t_max: Only the scans starting at this time [s] or earlier.
        :type t_max: float, optional
        :param polarity: Only the scans of this polarity, ``"+"`` or ``"-"``.
        :type polarity: str, optional
        :return: A DataFrame with one row per scan in scan order, or None if
                 no scan matches. ``df.attrs["num_of_scans"]`` is the number
                 of scans in the file, whatever was asked for, and
                 ``df.attrs["stats_per_file"]`` the file's own statistics
                 (instrument model and name among them).
        :rtype: pd.DataFrame | None
        :raises ValidationError: If the file holds no raw Orbitrap data.
        :raises NotFoundError: If the server predates the scan table.
        :raises AuthenticationError: If authentication fails.
        :raises MascopeAPIError: If the API request fails.

        Example::

            scans = mascope.sample_files.get_scans(
                file_id,
                fields=[
                    "Conversion Parameter B:",
                    "Conversion Parameter C:",
                    "FT Resolution:",
                    "MsType",
                ],
                first_scan=1,
                last_scan=100,
            )
            ms1 = scans[scans["MsType"] == "Ms"]
        """
        if isinstance(fields, str):
            fields = [fields]
        elif fields is not None:
            # A query string cannot carry an empty list, so "no column but
            # the scan number" is asked for by naming that column.
            fields = list(fields) or ["ScanNumber"]

        params: dict[str, Any] = {
            name: value
            for name, value in {
                "fields": fields,
                "first_scan": first_scan,
                "last_scan": last_scan,
                "t_min": t_min,
                "t_max": t_max,
                "polarity": polarity,
            }.items()
            if value is not None
        }
        logger.debug("Fetching scans of sample file {}", sample_file_id)
        data = self._get(f"sample/files/{sample_file_id}/scans", params=params)
        if not data or not data.get("stats_per_scan"):
            return None

        df = pd.DataFrame(list(data["stats_per_scan"].values()))
        df.attrs["num_of_scans"] = data.get("num_of_scans")
        df.attrs["stats_per_file"] = (data.get("stats_per_file") or {}).get("Value")

        missing = [name for name in fields or [] if name not in df.columns]
        if missing:
            # WARNING: the frame lacks columns the caller named, and a trailer
            # label written without its colon is the usual reason
            logger.warning(
                "Sample file {} has no scan entry named {}; trailer labels "
                "end with a colon, as in 'FT Resolution:'.",
                sample_file_id,
                ", ".join(repr(name) for name in missing),
            )
        return df

    def get_axis_fingerprint(self, sample_file_id: str) -> dict:
        """Get the axis fingerprint of a raw Orbitrap file.

        On some Orbitrap models the data system divides the frequency axis
        into frequency bands, and each mass calibration stores one m/z offset
        per band on top of a smooth trend. The fingerprint reads those offsets
        back from the file's stored profile, per acquisition mode: the table of
        bands, the grid of their edges, and the lock mass each scan was
        corrected with. It describes the raw file's own m/z axis; Mascope
        computes it when the file is converted and never alters an m/z with
        it.
        :meth:`~mascope_sdk.resources.samples.SamplesResource.get_axis_fingerprint`
        adds what one sample reads of it.

        The document follows the JSON schema ``mascope.axis_fingerprint``,
        version 1, with ``sample_file_id`` added. Read its ``status`` first:
        ``ok`` (at least one mode has a table of bands; a mode without one
        has ``segments`` None), ``no_fingerprint`` (read, but no mode gave
        one), and three that carry nothing else:
        ``missing`` (not computed for this file), ``unavailable`` (the
        server's reader cannot read the stored profile) and ``error`` (the
        computation failed; ``error`` says how).

        :param sample_file_id: The ID of the sample file.
        :type sample_file_id: str
        :return: The fingerprint document.
        :rtype: dict
        :raises NotFoundError: If the file is not an Orbitrap file, does not
            exist (for an administrator), or the server predates the route.
        :raises AuthenticationError: If authentication fails, or the token's
            user may not read the file.
        :raises MascopeAPIError: If the API request fails.

        Example::

            file_id = mascope.samples.get(sample_id)["sample_file_id"]
            fingerprint = mascope.sample_files.get_axis_fingerprint(file_id)
            if fingerprint["status"] == "ok":
                # Some mode has a table of bands, not every one
                mode = next(mode for mode in fingerprint["modes"] if mode["segments"])
                bands = pd.DataFrame(
                    mode["segments"]["rows"], columns=mode["segments"]["columns"]
                )
        """
        logger.debug("Fetching the axis fingerprint of sample file {}", sample_file_id)
        return self._get(f"sample/files/{sample_file_id}/axis_fingerprint")

    def download_raw(self, sample_file_id: str, path: str | os.PathLike) -> Path:
        """Download the source data file of a sample file to disk.

        The file is the one the instrument wrote, byte for byte as the server
        stores it: an Orbitrap ``.raw`` or a TOF ``.h5``. It is streamed to
        disk a megabyte at a time, so a file of hundreds of megabytes is never
        held in memory.

        The download is not resumed: a connection lost part way raises, and
        the next call starts again from the first byte. Nothing is left at the
        destination by a download that did not finish - the file is written
        beside it under a ``.part`` name and moved into place once complete.

        A failure before the first byte (the server busy, the account past
        its download budget) is retried as every other read is. The server
        limits how many files one account may download in a while; past that
        it answers 429, raised as
        :class:`~mascope_sdk.exceptions.MascopeAPIError` once the retries are
        spent.

        :param sample_file_id: The ID of the sample file.
        :type sample_file_id: str
        :param path: Where to write the file. A directory takes the file under
            the name it was uploaded with: an existing one, or text ending in
            a path separator (``"downloads/"``), which is made if it does not
            exist yet. Any other path is the file itself, replaced if it
            exists.
        :type path: str | os.PathLike
        :return: The path the file was written to.
        :rtype: pathlib.Path
        :raises NotFoundError: If the sample file does not exist (for an
            administrator), keeps no source data file, or the server predates
            the route.
        :raises AuthenticationError: If authentication fails, or the token's
            user may not read the file.
        :raises MascopeConnectionError: If the connection is lost part way, or
            fewer bytes arrive than the server announced.
        :raises MascopeAPIError: If the API request fails.

        Example::

            file_id = mascope.samples.get(sample_id)["sample_file_id"]
            raw = mascope.sample_files.download_raw(file_id, "downloads/")
        """
        url_path = f"sample/files/{sample_file_id}/raw"
        logger.debug("Downloading the source file of sample file {}", sample_file_id)
        response = self._get(url_path, stream=True)
        with response:
            target = Path(path)
            # Path() drops a trailing separator, so read it off the text: a
            # directory named that way is one even before it exists.
            if isinstance(path, str) and path.endswith(_SEPARATORS):
                target.mkdir(parents=True, exist_ok=True)
            if target.is_dir():
                name = _attachment_name(response.headers.get("Content-Disposition"))
                target = target / (name or sample_file_id)
            partial = target.with_name(f"{target.name}.part")
            expected = response.headers.get("Content-Length")
            written = 0
            try:
                with open(partial, "wb") as file:
                    for chunk in response.iter_content(_DOWNLOAD_CHUNK_BYTES):
                        file.write(chunk)
                        written += len(chunk)
                if expected is not None and written != int(expected):
                    raise MascopeConnectionError(
                        f"The download of sample file {sample_file_id} stopped "
                        f"after {written} of {expected} bytes",
                        url=response.url,
                    )
            except RequestException as e:
                partial.unlink(missing_ok=True)
                raise MascopeConnectionError(
                    f"The download of sample file {sample_file_id} was cut "
                    f"off after {written} bytes: {e}",
                    url=response.url,
                ) from e
            except BaseException:
                partial.unlink(missing_ok=True)
                raise
        os.replace(partial, target)
        return target

    def list(
        self,
        *,
        datetime_min: "str | datetime | pd.Timestamp | None" = None,
        datetime_max: "str | datetime | pd.Timestamp | None" = None,
        instrument: str | None = None,
        filename_contains: str | None = None,
        page: int | None = None,
        limit: int | None = None,
    ) -> pd.DataFrame:
        """List the sample files acquired in a time range, whether or not a
        batch holds a sample of them, oldest first.

        Listed are the files of the instruments whose acquisition workspace
        the token's user belongs to, and the files of samples in any
        workspace they belong to. The listing is paged on the server; this
        pages through all of it unless ``page`` is given.

        :param datetime_min: Only files acquired at this time or later. A
            time without a timezone is taken as UTC.
        :type datetime_min: str | datetime | pd.Timestamp, optional
        :param datetime_max: Only files acquired at this time or earlier. A
            time without a timezone is taken as UTC.
        :type datetime_max: str | datetime | pd.Timestamp, optional
        :param instrument: Only the files of this instrument, by its exact
            name.
        :type instrument: str, optional
        :param filename_contains: Only the files whose name contains this
            text, in any case, as the Raw files search finds them. ``%`` and
            ``_`` match themselves.
        :type filename_contains: str, optional
        :param page: Only this page of the listing, counted from 0.
        :type page: int, optional
        :param limit: Files per page, at least 1. Defaults to 1000.
        :type limit: int, optional
        :return: A DataFrame with one row per file: ``sample_file_id``,
                 ``filename``, ``instrument``, ``instrument_type``,
                 ``datetime_utc`` (the acquisition's start, tz-aware UTC),
                 ``datetime`` (the same in the instrument's local time,
                 naive), ``acquisition_timezone`` (the zone that local time
                 is in, where known), ``length`` [s], ``polarity`` and the
                 file's other fields; empty when no file is in the range,
                 with the columns named here alone.
                 Stamped with the server's ``attrs["provenance"]`` as the
                 loaders' frames are.
        :rtype: pd.DataFrame
        :raises ValueError: If ``limit`` is below 1.
        :raises AuthenticationError: If authentication fails.
        :raises MascopeAPIError: If the API request fails.
        """
        if limit is not None and limit < 1:
            raise ValueError(f"limit must be at least 1, not {limit}")
        page_size = limit or LIST_PAGE_LIMIT
        params: dict[str, Any] = {"limit": page_size}
        for name, value in (
            ("datetime_min", datetime_min),
            ("datetime_max", datetime_max),
        ):
            if value is not None:
                moment = pd.Timestamp(value)
                if moment.tzinfo is None:
                    moment = moment.tz_localize("UTC")
                params[name] = moment.isoformat()
        if instrument is not None:
            params["instrument"] = instrument
        if filename_contains is not None:
            params["filename_contains"] = filename_contains

        rows: list[dict[str, Any]] = []
        number = page or 0
        while True:
            envelope = self._get_envelope("sample/files", {**params, "page": number})
            batch = envelope.get("data") or []
            rows.extend(batch)
            total = int(envelope.get("results") or 0)
            if (
                page is not None
                or not batch
                or number * page_size + len(batch) >= total
            ):
                break
            number += 1

        if not rows:
            frame = pd.DataFrame(columns=_LIST_COLUMNS).astype(
                {"datetime": "datetime64[ns]", "datetime_utc": "datetime64[ns, UTC]"}
            )
        else:
            frame = pd.DataFrame(rows).drop_duplicates(
                "sample_file_id", ignore_index=True
            )
            frame = _coerce_utc_columns(_coerce_datetime_columns(frame))
        logger.info("Listed {} sample file(s)", len(frame))
        return self._client._with_provenance(frame)
