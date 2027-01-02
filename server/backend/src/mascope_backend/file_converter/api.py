"""
Sample file record management module.

This module provides functions to interact with the sample file database
and filestore records via HTTP requests to the API service.
"""

import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import requests

from mascope_backend.api.new.instrument_configs.borrow import Lender
from mascope_backend.api.new.instrument_configs.lib import parse_instrument_functions
from mascope_backend.api.new.instrument_configs.schemas import PeakShape
from mascope_file.name import get_instrument_name

from .runtime import runtime
from .schema import SampleFileProps


HOST = runtime.config.server if runtime.mode == "prod" else "localhost"
URL = f"http://{HOST}:{runtime.meta.api_port}"

# The backend can be saturated during an ingest burst (connection-pool
# congestion answers 503 once its pool_timeout expires). The converter is a
# batch worker: transient server trouble should be waited out - quarantining
# a raw file is only right when processing that file itself fails.
#
# The client timeout must exceed the server's pool_timeout, or a request the
# server would still have answered gets killed from this side first and
# retried into a pool that is no less busy. pool_timeout is configurable while
# this timeout used to be a constant, so the invariant held only by the two
# staying in step by hand; derive the floor from the setting instead.
_POOL_TIMEOUT_S = runtime.full_config.backend.database.pool_timeout
_REQUEST_TIMEOUT_FLOOR_S = 180
_REQUEST_TIMEOUT_MARGIN_S = 60


def _client_timeout(pool_timeout: int) -> int:
    """
    Request timeout that stays above the server's wait for a pooled connection.

    :param pool_timeout: The backend's configured ``pool_timeout``, in seconds.
    :return: Seconds to allow a request, never below the floor.
    """
    return max(_REQUEST_TIMEOUT_FLOOR_S, pool_timeout + _REQUEST_TIMEOUT_MARGIN_S)


_REQUEST_TIMEOUT_S = _client_timeout(_POOL_TIMEOUT_S)
_RETRY_BACKOFF_S = (15, 30, 60)

if _REQUEST_TIMEOUT_S > _REQUEST_TIMEOUT_FLOOR_S:
    # Only when pool_timeout is raised past what the floor already covers, so
    # a stock deployment stays quiet.
    runtime.logger.warning(
        f"Backend pool_timeout is {_POOL_TIMEOUT_S}s, so the converter's "
        f"request timeout is raised to {_REQUEST_TIMEOUT_S}s to stay above it"
    )


def _request_with_retry(method: str, url: str, **kwargs) -> requests.Response:
    """
    Issue an HTTP request, retrying transport errors and 5xx responses.

    Retries with the ``_RETRY_BACKOFF_S`` delays, then returns the last 5xx
    response or re-raises the last transport error. 2xx-4xx responses return
    immediately: client-class statuses are not transient, retrying them only
    hides real bugs.

    The response returned carries how many attempts it took as
    ``attempts``, for a caller that reads an answer differently after a
    retry: a 409 to a POST the server may have committed on an attempt
    whose answer was lost.
    """
    kwargs.setdefault("timeout", _REQUEST_TIMEOUT_S)
    last_exc: requests.exceptions.RequestException | None = None
    response: requests.Response | None = None
    attempts = 0
    for delay in (*_RETRY_BACKOFF_S, None):
        attempts += 1
        try:
            response = requests.request(method, url, **kwargs)
        except requests.exceptions.RequestException as e:
            response = None
            last_exc = e
            failure = f"{type(e).__name__}: {e}"
        else:
            if response.status_code < 500:
                response.attempts = attempts
                return response
            failure = f"HTTP {response.status_code}"
        if delay is None:
            break
        # INFO, not WARNING: the error-monitoring sink subscribes at WARNING
        # (see mascope_runtime.logging), so each retry would mint an event for
        # a blip the next attempt rides out - a backend restart, a busy pool.
        # A request that still fails is reported once, by its caller.
        runtime.logger.info(f"{method} {url} failed ({failure}), retrying in {delay}s")
        time.sleep(delay)
    if response is None:
        if last_exc is None:
            # Unreachable: the loop always runs, and a missing response means
            # the last attempt raised. Guard so a logic change here can never
            # turn into `raise None` (TypeError).
            raise RuntimeError(f"{method} {url}: retry loop exited without result")
        raise last_exc
    response.attempts = attempts
    return response


def fetch_instrument_functions(
    filename: str, access_token: str
) -> tuple[dict, callable]:
    """Fetch instrument functions for a sample file via HTTP and parse them.

    Calls "GET /api/instrument_configs/by_filename/{filename}" on the backend
    API and reconstructs the peakshape dict + resolution function callable.

    :param filename: Sample filename whose instrument config to fetch.
    :type filename: str
    :param access_token: Bearer token for request authentication.
    :type access_token: str
    :return: Tuple of (peakshape_dict, resolution_function_callable).
    :rtype: tuple[dict, callable]
    :raises ValueError: If the backend returns no instrument config.
    :raises Exception: If the HTTP request fails.
    """

    headers = {
        "X-Service-Name": "file-converter",
        "Authorization": f"Bearer {access_token}",
    }

    try:
        response = _request_with_retry(
            "GET",
            f"{URL}/api/instrument_configs/by_filename/{filename}",
            headers=headers,
        )
        if response.status_code != 200:
            raise ValueError(
                f"Failed to fetch instrument config for {filename}: HTTP {response.status_code}"
            )

        data = response.json().get("data", {})
        # parse_instrument_functions expects a model with .peakshape and .resolution_function
        instrument_config = SimpleNamespace(
            peakshape=data["peakshape"],
            resolution_function=data["resolution_function"],
        )
        return parse_instrument_functions(instrument_config)

    except requests.exceptions.RequestException as e:
        raise Exception(
            f"Failed to fetch instrument functions for {filename}: {e}"
        ) from e


def _datetime_utc(props: SampleFileProps) -> str:
    """A file's start in UTC, ISO: its local timestamp less its UTC offset."""
    utc_offset = timedelta(seconds=int(props.utc_offset))
    return (
        (datetime.fromisoformat(props.timestamp) - utc_offset)
        .replace(tzinfo=timezone.utc)
        .isoformat()
    )


def fetch_lender(
    sample_file_props: SampleFileProps, access_token: str
) -> Lender | None:
    """The file a TOF file may take its instrument function from.

    Calls "GET /api/instrument_configs/lender" with the file's instrument,
    polarity, start and length: the file has no record yet
    (``mascope_backend.api.new.instrument_configs.lender.find_lender``).

    :param sample_file_props: The file's properties.
    :param access_token: Bearer token for request authentication.
    :return: The lender, or None where there is none.
    :raises Exception: If the request fails or is refused.
    """
    headers = {
        "X-Service-Name": "file-converter",
        "Authorization": f"Bearer {access_token}",
    }
    params = {
        "instrument": get_instrument_name(sample_file_props.filename),
        "polarity": sample_file_props.polarity,
        "datetime_utc": _datetime_utc(sample_file_props),
        "length": sample_file_props.length,
    }
    try:
        response = _request_with_retry(
            "GET",
            f"{URL}/api/instrument_configs/lender",
            headers=headers,
            params=params,
        )
    except requests.exceptions.RequestException as e:
        raise Exception(f"Failed to look for a lender: {e}") from e
    if response.status_code != 200:
        raise Exception(f"Failed to look for a lender: HTTP {response.status_code}")
    data = response.json().get("data")
    return None if data is None else Lender.from_dict(data)


def create_sample_file_db_record(
    data: SampleFileProps,
    instrument_function_id: str,
    access_token: str,
    device_id: int | None = None,
    source_filename: str | None = None,
    acquisition: dict | None = None,
    sha256: str | None = None,
) -> None:
    """Create a sample file database record via HTTP request.

    :param data: Sample file object to create
    :type data: SampleFileProps
    :param instrument_function_id: FK to instrument config
    :type instrument_function_id: str
    :param access_token: Access token required for request authentication
    :type access_token: str
    :param device_id: The paired device the upload came from, for attribution
    :type device_id: int | None, optional
    :param source_filename: The file's name on the uploading machine, before
        the server filed it under an instrument; None when not reported
    :type source_filename: str | None, optional
    :param acquisition: The acquisition record the upload carried, if any
    :type acquisition: dict | None, optional
    :param sha256: The file's SHA-256 as the server verified it at upload;
        None when its uploader reported none
    :type sha256: str | None, optional
    :raises Exception: HTTP request failed
    """
    runtime.logger.info(
        f"Creating sample file database record for file: {data.filename}"
    )

    utc_offset = timedelta(seconds=int(data.utc_offset))
    date = data.timestamp
    date_utc = (
        (datetime.fromisoformat(date) - utc_offset)
        .replace(tzinfo=timezone.utc)
        .isoformat()
    )

    sample_file_db_record = {
        "instrument_function_id": instrument_function_id,
        "filename": data.filename,
        "instrument": get_instrument_name(data.filename),
        "datetime": date,
        "datetime_utc": date_utc,
        "length": data.length,
        "range": data.range,
        "method_file": data.method_file,
        "mz_calibration": data.mz_calibration,
        "polarity": data.polarity,
        "uploaded_by_device_id": device_id,
        "acquisition_timezone": data.acquisition_timezone,
        "utc_offset_source": data.utc_offset_source,
        "instrument_type": data.instrument_type,
        "vendor": data.vendor,
        "instrument_model": data.instrument_model,
        "source_filename": source_filename,
        "acquisition": acquisition,
        "sha256": sha256,
    }

    headers = {
        "Content-Type": "application/json",
        "X-Service-Name": "file-converter",
        "Authorization": f"Bearer {access_token}",
    }

    try:
        response = _request_with_retry(
            "POST",
            f"{URL}/api/sample/files",
            headers=headers,
            json=sample_file_db_record,
        )

        if response.status_code == 409:
            # The record is there, and the directory made for this file now
            # backs it either way; what the 409 says differs. After a retried
            # POST it is most likely the row this call made from this body -
            # the first attempt answered after the server committed and the
            # answer lost on the way (the retry's INFO line is just above) -
            # though not certainly: with every earlier attempt refused before
            # it reached the server, or a 503 given before the commit, the
            # row was there already. The converter cannot tell these apart,
            # so the line says what it knows. On the first answer it is an
            # earlier upload's row, with that upload's fields - a record that
            # was sitting there without its directory: a run that lost such
            # an answer and removed its own, a directory removed by hand, a
            # filestore restored to an older state than the database.
            # Nothing compares that row with the file now behind it and
            # nothing is scheduled for it, so an operator hears of it. (A
            # response that does not say how many attempts it took, a
            # stub's, reads as a first answer.)
            if getattr(response, "attempts", 1) > 1:
                runtime.logger.info(
                    f"Sample file record of {data.filename} is there after a "
                    "retried POST; keeping the directory made for it"
                )
            else:
                runtime.logger.warning(
                    f"Sample file record of {data.filename} was there "
                    "without its directory; the directory made for it now "
                    "backs it"
                )
            return
        if response.status_code != 201:
            raise Exception(
                f"Failed to create database record! Status code: {response.status_code}"
            )

    except requests.exceptions.RequestException as e:
        raise Exception(
            f"Failed to create database record due to request error: {e}"
        ) from e


def check_sample_file_db_record(filename: str, access_token: str) -> bool:
    """Check if a sample file database record exists by filename.

    :param filename: Sample filename to check
    :type filename: str
    :param access_token: Access token for request authentication
    :type access_token: str
    :return: True if record exists, False otherwise
    :rtype: bool
    :raises Exception: If request fails unexpectedly
    """
    headers = {
        "X-Service-Name": "file-converter",
        "Authorization": f"Bearer {access_token}",
    }

    params = {"filename": filename, "limit": 1}

    try:
        response = _request_with_retry(
            "GET", f"{URL}/api/sample/files", headers=headers, params=params
        )

        if response.status_code == 200:
            data = response.json()
            return data.get("results") == 1
        else:
            runtime.logger.warning(
                f"Failed to check sample file record for {filename}: HTTP {response.status_code}"
            )
            return False

    except requests.exceptions.RequestException as e:
        # No log here: the raised exception is logged with its traceback by
        # the processing loop's handler
        raise Exception(f"Failed to check sample file record: {e}") from e


def is_blank_sample_file(filename: str, access_token: str) -> bool:
    """Return whether the sample file is a blank measurement (has no peaks).

    Blank files are persisted without an instrument_function_id.

    :param filename: Sample filename to inspect
    :type filename: str
    :param access_token: Access token for request authentication
    :type access_token: str
    :return: True if the sample file is blank, False otherwise
    :rtype: bool
    :raises Exception: If request fails unexpectedly or file is not found
    """
    headers = {
        "X-Service-Name": "file-converter",
        "Authorization": f"Bearer {access_token}",
    }
    params = {"filename": filename, "limit": 1}

    try:
        response = _request_with_retry(
            "GET", f"{URL}/api/sample/files", headers=headers, params=params
        )

        if response.status_code != 200:
            raise Exception(
                f"Failed to fetch sample file metadata for {filename}: HTTP {response.status_code}"
            )

        response_data = response.json()
        sample_files = response_data.get("data", [])
        if not sample_files:
            raise Exception(f"Sample file {filename} not found")

        sample_file = sample_files[0]
        return sample_file.get("instrument_function_id") is None

    except requests.exceptions.RequestException as e:
        # No log here: the raised exception is logged by the caller's handler
        raise Exception(f"Failed to fetch sample file metadata: {e}") from e


def delete_sample_file_by_filename(filename: str, access_token: str) -> bool:
    """Delete sample file from filestore by filename via HTTP request.

    :param filename: Sample filename to delete from filestore
    :type filename: str
    :param access_token: Access token for request authentication
    :type access_token: str
    :return: True if deletion was successful, False if file not found
    :rtype: bool
    :raises Exception: If request fails unexpectedly
    """
    headers = {
        "X-Service-Name": "file-converter",
        "Authorization": f"Bearer {access_token}",
    }

    try:
        response = requests.post(
            f"{URL}/api/sample/files/delete",
            headers=headers,
            json={"filenames": [filename]},
            timeout=30,
        )

        if response.status_code in [200, 207]:
            runtime.logger.debug(f"Successfully deleted file: {filename}")
            return True
        elif response.status_code == 422:
            runtime.logger.debug(f"File not found for deletion: {filename}")
            return False
        else:
            # No log here: the raised exception is logged by the caller's
            # handler
            raise Exception(f"Failed to delete file: HTTP {response.status_code}")

    except requests.exceptions.RequestException as e:
        raise Exception(f"Failed to delete file: {e}") from e


def create_instrument_config_db_record(
    sample_file_props: SampleFileProps,
    peakshape: PeakShape,
    resolution_function: list,
    access_token: str,
    borrowed_from: dict | None = None,
) -> str:
    """Create an instrument configuration database record via HTTP request.

    :param instrument_config: Instrument configuration object to create
    :type instrument_config: dict
    :param access_token: Access token required for request authentication
    :type access_token: str
    :param borrowed_from: Where the functions were borrowed from
        (``instrument_configs.borrow.borrowed_record``); None for a fit of
        the file's own
    :type borrowed_from: dict | None, optional
    :return: The created instrument_function_id
    :rtype: str
    :raises Exception: HTTP request failed
    """
    runtime.logger.info(
        f"Creating instrument config database record for file: {sample_file_props.filename}"
    )

    # Construct the request body based on the function parameters
    data = {
        "instrument": get_instrument_name(sample_file_props.filename),
        "datetime_utc": _datetime_utc(sample_file_props),
        "peakshape": peakshape.model_dump(),
        "resolution_function": resolution_function,
        # The row's column takes no null, and a file may name no method
        "method_file": sample_file_props.method_file or "",
    }
    if borrowed_from is not None:
        data["borrowed_from"] = borrowed_from

    # Make the POST request to the instrument_configs endpoint
    headers = {
        "Content-Type": "application/json",
        "X-Service-Name": "file-converter",
        "Authorization": f"Bearer {access_token}",
    }

    try:
        response = _request_with_retry(
            "POST",
            f"{URL}/api/instrument_configs",
            headers=headers,
            json=data,
        )

        if response.status_code != 201:
            raise Exception(
                f"Failed to create database record! Status code: {response.status_code}"
            )

        return (response.json())["data"]["instrument_function_id"]

    except requests.exceptions.RequestException as e:
        raise Exception(
            f"Failed to create database record due to request error: {e}"
        ) from e


def rematch_sample(
    sample_item_id: str, access_token: str, full_remove: bool = False, timeout: int = 30
) -> dict:
    """
    Trigger a rematch for a sample via the backend rematch route.

    :param sample_item_id: Sample item id to rematch
    :param access_token: Bearer token for authentication
    :param full_remove: If True, request a full removal before recompute
    :param timeout: HTTP request timeout in seconds
    :return: Response JSON from the backend (expected keys: 'message', 'process_id')
    :raises Exception: On network error or non-expected HTTP status
    """
    headers = {
        "X-Service-Name": "file-converter",
        "Authorization": f"Bearer {access_token}",
    }
    params = {"full_remove": "true" if full_remove else "false"}

    try:
        resp = requests.post(
            f"{URL}/api/match/rematch/sample/{sample_item_id}",
            headers=headers,
            params=params,
            timeout=timeout,
        )
        # Callers ignore the return value, so an unchecked non-2xx response
        # would make a failed rematch completely invisible.
        if resp.status_code >= 400:
            raise Exception(
                f"Failed to request rematch for {sample_item_id}: "
                f"HTTP {resp.status_code}"
            )
        return resp.json()
    except requests.exceptions.RequestException as e:
        raise Exception(f"Failed to request rematch for {sample_item_id}: {e}") from e
