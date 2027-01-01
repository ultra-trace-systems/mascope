"""Computing the time series of many peaks of a sample in one request (MAS-1444).

``POST /api/samples/{id}/peaks/timeseries/compute`` takes peak ids, resolves
them to m/z as the one-peak route does, and computes those without a time
series in one pass over the file. It answers with counts, no series: what
it is for is that a time-ranged listing of the sample names those peaks from
then on. An id the sample has no peak under is reported, not dropped.

The store is real: detected from a scripted acquisition, and the fill reads
the scripted scans back. Who may call the route, and the bound on its list,
are tested through HTTP in
``integration/api/workspace/test_compute_peak_timeseries_route.py``.
"""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError
from scripted_acquisition import SAMPLE_FILENAME

import mascope_file.io as m_io
import mascope_signal.compute as m_compute
import mascope_signal.peak as m_peak
from mascope_backend.api.controllers.samples import samples_controller
from mascope_backend.api.models.samples.sample_pydantic_model import (
    MAX_PEAK_TIMESERIES_COMPUTE,
    ComputeSamplePeakTimeseriesBody,
    GetSamplePeaksQueryParams,
)
from mascope_backend.api.routes.samples.samples_routes import (
    compute_sample_peak_timeseries_route,
    get_sample_peaks_route,
)


NEG = "FTMS - p NSI Full ms [40.0000-600.0000]"
MZS = (62.0, 125.0, 188.0, 250.0, 313.0)
SCANS = [(NEG, 1, {mz: 100.0 / (i + 1) for i, mz in enumerate(MZS)})] * 6
USER = SimpleNamespace(to_dict=lambda: {"id": "user_1"})


def _store():
    return m_io.load_array(SAMPLE_FILENAME, var="peak_timeseries")


@pytest.fixture
def detected(acquire, instrument_functions):
    """The scripted file, its peaks detected: none has a time series."""
    acquire(SCANS)
    m_peak.compute_peaks(SAMPLE_FILENAME, instrument_functions)
    store = _store()
    assert store.mz.size == len(MZS)
    assert not store.is_timeseries_computed.values.any()


def _ids() -> list[str]:
    """The peak ids, in m/z order."""
    store = _store()
    return [str(i) for i in store.peak_id.values]


def _sample():
    time = _store().time.values
    return SimpleNamespace(
        sample_item_id="si_1",
        sample_item_name="Sample 1",
        filename=SAMPLE_FILENAME,
        t0=float(time[0]),
        t1=float(time[-1]),
        polarity="-",
    )


def _compute(peak_ids: list[str]) -> tuple[int, dict]:
    with patch.object(
        samples_controller, "fetch_sample", AsyncMock(return_value=_sample())
    ):
        response = asyncio.run(
            compute_sample_peak_timeseries_route(
                sample_item_id="si_1",
                body=ComputeSamplePeakTimeseriesBody(peak_ids=peak_ids),
                user=USER,
                membership=None,
            )
        )
    if isinstance(response, dict):
        return 200, response
    return response.status_code, json.loads(response.body)


def _ranged_listing() -> list[str]:
    """The peak ids a time-ranged listing of the whole sample names."""
    sample = _sample()
    with (
        patch.object(
            samples_controller, "fetch_sample", AsyncMock(return_value=sample)
        ),
        patch.object(samples_controller, "_segments_of", AsyncMock(return_value=None)),
    ):
        response = asyncio.run(
            get_sample_peaks_route(
                sample_item_id="si_1",
                query_params=GetSamplePeaksQueryParams(
                    t_min=sample.t0, t_max=sample.t1
                ),
                user=USER,
                membership=None,
            )
        )
    body = response if isinstance(response, dict) else json.loads(response.body)
    return list(body["data"]["peak_id"] or [])


def test_the_peaks_named_are_computed_and_a_ranged_listing_names_them(detected):
    ids = _ids()
    named = [ids[0], ids[2], ids[4]]
    assert _ranged_listing() == []

    status, body = _compute(named)

    assert status == 200
    assert body["data"] == {
        "requested": 3,
        "computed": 3,
        "already_computed": 0,
        "not_found": [],
    }
    assert body["results"] == 3
    assert "series" not in json.dumps(body["data"])
    assert sorted(_ranged_listing()) == sorted(named)
    computed = dict(zip(_ids(), _store().is_timeseries_computed.values.tolist()))
    assert computed == {peak_id: peak_id in named for peak_id in ids}


def test_peaks_that_had_one_are_counted_as_such(detected):
    ids = _ids()
    _compute(ids[:2])

    status, body = _compute(ids)

    assert status == 200
    assert body["data"]["computed"] == 3
    assert body["data"]["already_computed"] == 2
    assert sorted(_ranged_listing()) == sorted(ids)


def test_a_sample_with_all_of_them_computed_reads_no_file(detected, monkeypatch):
    ids = _ids()
    _compute(ids)
    fill = AsyncMock(side_effect=AssertionError("the file was read again"))
    monkeypatch.setattr(m_compute, "load_peak_timeseries", fill)

    status, body = _compute(ids)

    assert status == 200
    assert body["data"]["computed"] == 0
    assert body["data"]["already_computed"] == len(ids)
    fill.assert_not_called()


def test_an_unknown_id_is_reported_and_the_others_computed(detected):
    ids = _ids()

    status, body = _compute(["nope-1", ids[1], "nope-2", ids[3]])

    assert status == 200
    assert body["data"]["not_found"] == ["nope-1", "nope-2"]
    assert body["data"]["requested"] == 4
    assert body["data"]["computed"] == 2
    assert "nope-1" in body["message"]
    assert sorted(_ranged_listing()) == sorted([ids[1], ids[3]])


def test_an_id_given_twice_is_computed_once(detected):
    ids = _ids()

    status, body = _compute([ids[0], ids[0], ids[1]])

    assert status == 200
    assert body["data"]["requested"] == 2
    assert body["data"]["computed"] == 2


def test_the_peaks_are_read_back_in_one_pass(detected, monkeypatch):
    """One request, one read of the file for every peak it computes, at the
    m/z the store holds them under."""
    ids = _ids()
    reads: list[list[float]] = []
    real = m_compute.get_peak_timeseries

    async def _read(base_filename, mzs, *args, **kwargs):
        reads.append(list(mzs))
        return await real(base_filename, mzs, *args, **kwargs)

    monkeypatch.setattr(m_compute, "get_peak_timeseries", _read)

    _compute(ids)

    assert len(reads) == 1
    assert reads[0] == pytest.approx(_store().mz.values.tolist())


def test_a_sample_without_a_processed_file_is_not_found(detected):
    sample = _sample()
    sample.filename = SAMPLE_FILENAME.replace("TestFile", "NeverProcessed")
    with patch.object(
        samples_controller, "fetch_sample", AsyncMock(return_value=sample)
    ):
        response = asyncio.run(
            compute_sample_peak_timeseries_route(
                sample_item_id="si_1",
                body=ComputeSamplePeakTimeseriesBody(peak_ids=["p1"]),
                user=USER,
                membership=None,
            )
        )

    assert response.status_code == 404


# --- the body -----------------------------------------------------------------


def test_the_body_takes_a_list_up_to_the_bound():
    ids = [f"p{i}" for i in range(MAX_PEAK_TIMESERIES_COMPUTE)]

    assert ComputeSamplePeakTimeseriesBody(peak_ids=ids).peak_ids == ids


def test_a_longer_list_is_refused_naming_the_bound():
    ids = [f"p{i}" for i in range(MAX_PEAK_TIMESERIES_COMPUTE + 1)]

    with pytest.raises(ValidationError, match=str(MAX_PEAK_TIMESERIES_COMPUTE)):
        ComputeSamplePeakTimeseriesBody(peak_ids=ids)


def test_the_sdk_sends_chunks_of_the_bound():
    """The SDK sends its chunks at the server's bound: a larger chunk would
    be refused, a smaller one would read the file more often than it must."""
    from mascope_sdk.resources import samples as sdk_samples

    assert sdk_samples._COMPUTE_CHUNK == MAX_PEAK_TIMESERIES_COMPUTE


def test_an_empty_list_is_refused():
    with pytest.raises(ValidationError):
        ComputeSamplePeakTimeseriesBody(peak_ids=[])
