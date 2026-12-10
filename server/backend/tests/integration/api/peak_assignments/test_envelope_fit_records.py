"""What a run's envelope tolerance reads from the database (step 3.5b).

A thin Orbitrap file pools the lines of the files of its batch nearest it in
acquisition time that share its acquisition settings, each read fresh and never
from a run of theirs (``envelope_fit.read_pool``), so the curve is the same
whichever of them ran before it, or at once with it; a formula measured outside
any run reads the tolerance the sample's latest completed in-app run recorded,
with the rest of its model (``model_readers.recorded_measurement``); the settings are
the sample's stream's where it points at one, else its file's ``.props``
(``envelope_fit.acquisition_settings``). A decoy run is the sample's for no
reader: it scored at its control's tolerance (step 5.2).
"""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
import pytest_asyncio

from mascope_backend.api.controllers.samples.lib.samples_fetch import fetch_sample
from mascope_backend.api.new.peak_assignments import envelope_fit, model_readers
from mascope_backend.api.new.peak_assignments.config import IN_APP_ENGINE
from mascope_backend.api.new.peak_assignments.engine import SampleMassAccuracy
from mascope_backend.db import (
    AcquisitionStream,
    Dataset,
    PeakAssignmentRun,
    SampleBatch,
    SampleFile,
    SampleItem,
    Workspace,
)
from mascope_backend.db.id import gen_id
from mascope_tools.composition.envelope_tolerance import (
    FORM_CURVE,
    LEVEL_POOLED,
    EnvelopeLines,
    EnvelopeTolerance,
    fit_envelope_tolerance,
)
from mascope_tools.composition.measurement_model import MeasurementModel
from mascope_tools.composition.profiles import INSTRUMENT_FALLBACK_SIGMA_PPM


pytestmark = pytest.mark.asyncio

_NOW = datetime.now(timezone.utc)
TEN = {"polarity": "-", "microscans": 10.0, "resolution": 120000.0}
HUNDRED = {"polarity": "-", "microscans": 100.0, "resolution": 120000.0}


def _record(ratio: float, acquisition: dict, lines: int = 12) -> dict:
    """A curve run's record of ``lines`` 13C lines read at ``ratio``."""
    record = fit_envelope_tolerance(
        FORM_CURVE, EnvelopeLines(np.full(lines, 15.0), np.full(lines, ratio))
    ).record()
    record["acquisition"] = acquisition
    return record


@pytest_asyncio.fixture
async def batch(async_session_factory, pa_sample_view):
    """A batch of samples, each with one file, and a sample of another batch.

    :return: The ids, and a ``run`` writer.
    """
    workspace_id, dataset_id = gen_id(), gen_id()
    batch_id, other_batch_id = gen_id(), gen_id()
    samples: dict[str, str] = {}
    streams: dict[str, str] = {}
    async with async_session_factory() as session:
        session.add(
            Workspace(
                workspace_id=workspace_id,
                workspace_name=f"Envelope Fit Workspace {workspace_id}",
                workspace_status="active",
                workspace_utc_created=_NOW,
                workspace_utc_modified=_NOW,
            )
        )
        session.add(
            Dataset(
                dataset_id=dataset_id,
                workspace_id=workspace_id,
                dataset_name="Envelope Fit Dataset",
                dataset_utc_created=_NOW,
            )
        )
        for sample_batch_id in (batch_id, other_batch_id):
            session.add(
                SampleBatch(
                    sample_batch_id=sample_batch_id,
                    dataset_id=dataset_id,
                    sample_batch_name="Envelope Fit Batch",
                    sample_batch_utc_created=_NOW,
                )
            )
        await session.flush()
        for name in ("S", "A", "B", "C", "D", "E", "F"):
            file_id, item_id = gen_id(), gen_id()
            session.add(
                SampleFile(
                    sample_file_id=file_id,
                    filename=f"envelope-fit-{file_id}.zarr",
                    instrument="orbi-test",
                    datetime=datetime(2026, 7, 4, 12, 0, 0),
                    datetime_utc=_NOW,
                    length=60.0,
                    range=[50.0, 500.0],
                    polarity="-",
                )
            )
            await session.flush()
            stream_id = None
            if name == "S":
                stream_id = gen_id()
                session.add(
                    AcquisitionStream(
                        stream_id=stream_id,
                        sample_file_id=file_id,
                        stream_key="FTMS - p ESI Full ms [50.0000-500.0000]",
                        signature_key="FTMS - p ESI Full ms [50.0000-500.0000]",
                        signature={"polarity": "-", "ms_order": 1},
                        acquisition_params={
                            "constant": {
                                "Micro Scan Count:": 10,
                                "FT Resolution:": "120000",
                            },
                            "varying": [],
                        },
                        scan_count=2,
                        blocks=1,
                        t_first=0.0,
                        t_last=60.0,
                    )
                )
                await session.flush()
                streams[name] = stream_id
            session.add(
                SampleItem(
                    sample_item_id=item_id,
                    sample_batch_id=other_batch_id if name == "C" else batch_id,
                    sample_file_id=file_id,
                    sample_item_name=f"Envelope Fit {name}",
                    sample_item_type="sample",
                    polarity="-",
                    stream_id=stream_id,
                    sample_item_utc_created=_NOW,
                )
            )
            samples[name] = item_id
        await session.commit()

    async def run(
        name,
        record,
        *,
        minutes_ago,
        status="completed",
        engine=IN_APP_ENGINE,
        decoy=None,
    ):
        async with async_session_factory() as session:
            session.add(
                PeakAssignmentRun(
                    peak_assignment_run_id=gen_id(),
                    sample_item_id=samples[name],
                    engine=engine,
                    engine_version="0.1.0-test",
                    status=status,
                    decoy=decoy,
                    config={"run_untargeted": True, "envelope_tolerance": record},
                    peak_assignment_run_utc_created=_NOW
                    - timedelta(minutes=minutes_ago),
                )
            )
            await session.commit()

    return SimpleNamespace(id=batch_id, samples=samples, streams=streams, run=run)


def _sample(batch, name: str, filename: str = "orbi-sample.raw") -> SimpleNamespace:
    return SimpleNamespace(
        sample_item_id=batch.samples[name],
        sample_item_name=f"Envelope Fit {name}",
        sample_batch_id=batch.id,
        filename=filename,
        polarity="-",
    )


def _stream(file_id: str, microscans: int) -> AcquisitionStream:
    return AcquisitionStream(
        stream_id=gen_id(),
        sample_file_id=file_id,
        stream_key="FTMS - p ESI Full ms [50.0000-500.0000]",
        signature_key="FTMS - p ESI Full ms [50.0000-500.0000]",
        signature={"polarity": "-", "ms_order": 1},
        acquisition_params={
            "constant": {
                "Micro Scan Count:": microscans,
                "FT Resolution:": "120000",
            },
            "varying": [],
        },
        scan_count=2,
        blocks=1,
        t_first=0.0,
        t_last=60.0,
    )


#: When the sequence below started.
T0 = datetime(2026, 7, 4, 8, 0, tzinfo=timezone.utc)


@pytest_asyncio.fixture
async def sequence(async_session_factory, pa_sample_view, batch):
    """An Orbitrap sequence of thin files, one every ten minutes, in a batch of
    its own: ``X0`` to ``X8`` at 10 microscans, ``H`` at 100 between ``X3``
    and ``X4``, and ``Y`` at 10 in another batch, at ``X4``'s time.

    :return: The ids by name, the batch, and a ``run`` writer.
    """
    sequence_id = gen_id()
    other_id = gen_id()
    samples: dict[str, str] = {}
    async with async_session_factory() as session:
        dataset_id = (
            await session.get(SampleBatch, batch.id)
        ).dataset_id  # the batch fixture's dataset
        for sample_batch_id in (sequence_id, other_id):
            session.add(
                SampleBatch(
                    sample_batch_id=sample_batch_id,
                    dataset_id=dataset_id,
                    sample_batch_name="Envelope Pool Sequence",
                    sample_batch_utc_created=_NOW,
                )
            )
        await session.flush()
        files = [(f"X{index}", 10 * index, 10, sequence_id) for index in range(9)]
        files += [("H", 35, 100, sequence_id), ("Y", 40, 10, other_id)]
        for name, minutes, microscans, sample_batch_id in files:
            file_id, item_id = gen_id(), gen_id()
            session.add(
                SampleFile(
                    sample_file_id=file_id,
                    filename=f"orbi-envelope-pool-{file_id}.raw",
                    instrument="orbi-test",
                    datetime=datetime(2026, 7, 4, 8, 0, 0),
                    datetime_utc=T0 + timedelta(minutes=minutes),
                    length=60.0,
                    range=[50.0, 500.0],
                    polarity="-",
                )
            )
            await session.flush()
            stream = _stream(file_id, microscans)
            session.add(stream)
            await session.flush()
            session.add(
                SampleItem(
                    sample_item_id=item_id,
                    sample_batch_id=sample_batch_id,
                    sample_file_id=file_id,
                    sample_item_name=f"Envelope Pool {name}",
                    sample_item_type="sample",
                    polarity="-",
                    stream_id=stream.stream_id,
                    sample_item_utc_created=_NOW,
                )
            )
            samples[name] = item_id
        await session.commit()

    async def run(name, record):
        async with async_session_factory() as session:
            session.add(
                PeakAssignmentRun(
                    peak_assignment_run_id=gen_id(),
                    sample_item_id=samples[name],
                    engine=IN_APP_ENGINE,
                    engine_version="0.1.0-test",
                    status="completed",
                    config={"run_untargeted": True, "envelope_tolerance": record},
                    peak_assignment_run_utc_created=datetime.now(timezone.utc),
                )
            )
            await session.commit()

    return SimpleNamespace(id=sequence_id, samples=samples, run=run)


async def test_the_batch_is_read_nearest_in_acquisition_time_first(sequence):
    sample = await fetch_sample(sequence.samples["X3"])

    candidates = [
        candidate for candidate, _ in await envelope_fit._batch_candidates(sample)
    ]

    names = {item_id: name for name, item_id in sequence.samples.items()}
    order = [names[candidate.sample_item_id] for candidate in candidates]
    # Not the file itself, nor Y of another batch; ties in time by sample id.
    assert sorted(order) == sorted(
        ["X0", "X1", "X2", "X4", "X5", "X6", "X7", "X8", "H"]
    )
    distance = {
        name: abs(
            (
                next(
                    c for c in candidates if names[c.sample_item_id] == name
                ).datetime_utc
                - sample.datetime_utc
            ).total_seconds()
        )
        for name in order
    }
    assert order == sorted(
        order, key=lambda name: (distance[name], sequence.samples[name])
    )
    assert order[0] == "H"


def _reader(lines_of: dict[str, EnvelopeLines], read: list[str] | None = None):
    """A neighbour's first pass, stood in for: fixed lines per sample."""

    async def read_neighbour(neighbour):
        if read is not None:
            read.append(neighbour.sample_item_id)
        return lines_of[neighbour.sample_item_id]

    return read_neighbour


async def _fit(sample_item_id: str, read_neighbour) -> envelope_fit.RunEnvelopeFit:
    """A run's fit on a file whose own lists committed nothing: it is thin."""
    return await envelope_fit.fit_run_envelope_tolerance(
        await fetch_sample(sample_item_id),
        pd.DataFrame(),
        [],
        model=MeasurementModel.v1(
            SampleMassAccuracy(), INSTRUMENT_FALLBACK_SIGMA_PPM["orbi"]
        ),
        read_neighbour=read_neighbour,
    )


async def test_a_thin_file_pools_its_nearest_files_at_its_settings(sequence):
    # Five lines per file, each file's at a ratio of its own.
    lines_of = {
        item_id: EnvelopeLines(np.full(5, 15.0), np.full(5, 0.5 + index / 100))
        for index, item_id in enumerate(sequence.samples.values())
    }
    read: list[str] = []

    fit = await _fit(sequence.samples["X3"], _reader(lines_of, read))

    names = {item_id: name for name, item_id in sequence.samples.items()}
    pooled = [names[entry["sample_item_id"]] for entry in fit.record()["pool"]["files"]]
    # The six nearest at 10 microscans: H, at 100, and Y, of another batch,
    # take no place.
    assert sorted(pooled) == ["X0", "X1", "X2", "X4", "X5", "X6"]
    assert [names[item_id] for item_id in read] == pooled
    assert (fit.fit.level, fit.fit.pooled_files, fit.fit.pooled_lines) == (
        LEVEL_POOLED,
        7,
        30,
    )
    record = fit.record()
    assert {entry["lines"] for entry in record["pool"]["files"]} == {5}
    assert record["pool"]["span"] == {
        "from": T0.isoformat(),
        "to": (T0 + timedelta(minutes=60)).isoformat(),
        "hours": 1.0,
    }


async def test_a_thin_file_pools_alike_whatever_order_its_batch_ran_in(sequence):
    """The issue's batch: thin files of about five lines each. Run one after
    the other, again with every run in place, in reverse, and all at once,
    each file pools the same files and scores at the same curve."""
    names = [f"X{index}" for index in range(9)]
    lines_of = {
        item_id: EnvelopeLines(
            np.r_[np.full(4, 15.0), 6.0], np.r_[np.full(4, 0.6 + index / 50), np.nan]
        )
        for index, item_id in enumerate(sequence.samples.values())
    }
    read_neighbour = _reader(lines_of)

    first = {}
    for name in names:
        # Each run is recorded before the next starts, as a batch run one
        # file at a time records them.
        fit = await _fit(sequence.samples[name], read_neighbour)
        first[name] = fit.record()
        await sequence.run(name, first[name])
    again = {
        name: (await _fit(sequence.samples[name], read_neighbour)).record()
        for name in names
    }
    backwards = {
        name: (await _fit(sequence.samples[name], read_neighbour)).record()
        for name in reversed(names)
    }
    at_once = dict(
        zip(
            names,
            [
                fit.record()
                for fit in await asyncio.gather(
                    *(_fit(sequence.samples[name], read_neighbour) for name in names)
                )
            ],
        )
    )

    assert again == first
    assert backwards == first
    assert at_once == first
    # The first file of the batch to run pooled too: it did not wait for a
    # sibling's run.
    assert first["X0"]["level"] == LEVEL_POOLED
    assert len(first["X0"]["pool"]["files"]) == envelope_fit.POOL_NEIGHBOURS
    assert {
        EnvelopeTolerance.from_record(record) == EnvelopeTolerance()
        for record in first.values()
    } == {False}


async def _recorded_tolerance(sample_item_id: str) -> EnvelopeTolerance:
    """The tolerance a reader outside a run reads a sample's lines at: its
    model's, the reagent lines claimed as none."""
    sample = SimpleNamespace(
        sample_item_id=sample_item_id, filename="sample.raw", polarity="+"
    )
    model = await model_readers.recorded_model(sample, reagent_offset=None)
    return model.envelope_tolerance


async def test_outside_a_run_a_line_is_read_at_the_latest_runs_tolerance(batch):
    fitted = _record(0.8, TEN, lines=25)
    await batch.run("S", _record(0.5, TEN, lines=25), minutes_ago=60)
    await batch.run("S", fitted, minutes_ago=30)
    await batch.run("S", _record(0.2, TEN, lines=25), minutes_ago=5, status="running")

    tolerance = await _recorded_tolerance(batch.samples["S"])

    assert tolerance == EnvelopeTolerance.from_record(fitted)
    assert tolerance.lower[1] == pytest.approx(0.8)


async def test_outside_a_run_a_decoy_run_s_tolerance_is_never_read(batch):
    control = _record(0.8, TEN, lines=25)
    await batch.run("S", control, minutes_ago=30)
    await batch.run(
        "S", _record(0.2, TEN, lines=25), minutes_ago=5, decoy="swap_adducts"
    )

    tolerance = await _recorded_tolerance(batch.samples["S"])

    assert tolerance == EnvelopeTolerance.from_record(control)


async def test_a_sample_no_run_fitted_is_read_at_today_s_numbers(batch):
    assert await _recorded_tolerance(batch.samples["A"]) == EnvelopeTolerance()


async def test_the_settings_are_the_sample_s_stream_s(batch, monkeypatch):
    def unread(filename):
        raise AssertionError("a sample on a stream is not read off its .props")

    monkeypatch.setattr(envelope_fit.m_io, "read_props", unread)

    assert await envelope_fit.acquisition_settings(_sample(batch, "S")) == TEN


async def test_else_the_file_s_own(batch, monkeypatch):
    params = {"constant": {"Micro Scan Count:": "100", "FT Resolution:": 120000}}
    monkeypatch.setattr(
        envelope_fit.m_io,
        "read_props",
        lambda filename: {"acquisition_params": params},
    )

    assert await envelope_fit.acquisition_settings(_sample(batch, "A")) == HUNDRED


@pytest.mark.parametrize(
    "props",
    [
        OSError("no .props"),
        {"acquisition_params": None},
        {"acquisition_params": {"constant": {}, "varying": ["Micro Scan Count:"]}},
    ],
    ids=["unreadable", "none recorded", "varying"],
)
async def test_a_file_that_records_neither_count_has_no_settings(
    batch, monkeypatch, props
):
    def read(filename):
        if isinstance(props, Exception):
            raise props
        return props

    monkeypatch.setattr(envelope_fit.m_io, "read_props", read)

    assert await envelope_fit.acquisition_settings(_sample(batch, "A")) is None


def _fold_record(ratio: float, mu_ppm: float) -> dict:
    """What a run-less fold keeps for a sample: its model, a v2 centred at
    ``mu_ppm``, and its curve at ``ratio``."""
    model = MeasurementModel.v1(
        SampleMassAccuracy(mu_ppm=0.0, sigma_ppm=0.2, anchors=30, anchor_ions=9),
        INSTRUMENT_FALLBACK_SIGMA_PPM["orbi"],
    ).v2(mu_ppm=mu_ppm, sigma_ppm=0.1, commits=120, source_lines=4)
    return {
        "measurement_model": model.record(),
        "envelope_tolerance": _record(ratio, TEN, lines=25),
    }


async def _recorded(sample_item_id: str):
    sample = SimpleNamespace(
        sample_item_id=sample_item_id, filename="sample.raw", polarity="+"
    )
    return await model_readers.recorded_measurement(sample, reagent_offset=None)


async def test_after_a_run_less_fold_a_reader_reads_the_folds_model(batch):
    # MAS-725: the fold scored its rows at a model and a curve of its own; a
    # reader of the sample outside a run - the inspector, a pin, the batch
    # search - reads them, not the class's width and today's numbers.
    kept = _fold_record(0.8, -0.6)
    await model_readers.record_sample_model(batch.samples["S"], kept)

    recorded, model, from_record = await _recorded(batch.samples["S"])

    assert from_record is True
    assert recorded == kept
    assert (model.version, model.scoring_mu_ppm) == (2, -0.6)
    assert model.envelope_tolerance == EnvelopeTolerance.from_record(
        kept["envelope_tolerance"]
    )
    assert model.envelope_tolerance.lower[1] == pytest.approx(0.8)


async def test_a_later_fold_replaces_the_samples_record(batch):
    await model_readers.record_sample_model(batch.samples["S"], _fold_record(0.8, -0.6))
    await model_readers.record_sample_model(batch.samples["S"], _fold_record(0.5, 0.3))

    _recorded_config, model, _ = await _recorded(batch.samples["S"])

    assert model.scoring_mu_ppm == pytest.approx(0.3)
    assert model.envelope_tolerance.lower[1] == pytest.approx(0.5)


async def test_a_samples_run_comes_before_its_folds_record(batch):
    # A completed in-app run is the sample's result: its record is read, and
    # the fold's only where there is none.
    await model_readers.record_sample_model(batch.samples["S"], _fold_record(0.8, -0.6))
    await batch.run("S", _record(0.5, TEN, lines=25), minutes_ago=30)

    _recorded_config, model, from_record = await _recorded(batch.samples["S"])

    # That run recorded no model of its own: the sample is read as a run
    # whose library fitted nothing, at its tolerance.
    assert from_record is False
    assert model.version == 1
    assert model.envelope_tolerance.lower[1] == pytest.approx(0.5)


async def test_a_decoy_run_does_not_hide_the_folds_record(batch):
    await model_readers.record_sample_model(batch.samples["S"], _fold_record(0.8, -0.6))
    await batch.run(
        "S", _record(0.2, TEN, lines=25), minutes_ago=5, decoy="swap_adducts"
    )

    _recorded_config, model, _ = await _recorded(batch.samples["S"])

    assert model.scoring_mu_ppm == pytest.approx(-0.6)


async def test_the_batch_reads_a_folded_samples_tolerance_where_it_has_no_run(batch):
    # The batch's isotopologue stamping reads each sample's tolerance in one
    # read: a run's where the sample has one, else what its fold kept.
    run_record = _record(0.5, TEN, lines=25)
    await batch.run("S", run_record, minutes_ago=30)
    await model_readers.record_sample_model(batch.samples["S"], _fold_record(0.2, 0.0))
    folded = _fold_record(0.8, -0.6)
    await model_readers.record_sample_model(batch.samples["A"], folded)

    tolerances = await envelope_fit.recorded_envelope_tolerances(batch.id)

    assert tolerances[batch.samples["S"]] == EnvelopeTolerance.from_record(run_record)
    assert tolerances[batch.samples["A"]] == EnvelopeTolerance.from_record(
        folded["envelope_tolerance"]
    )


#: When the file cut into windows below was acquired.
W0 = datetime(2026, 7, 5, 8, 0, tzinfo=timezone.utc)


@pytest_asyncio.fixture
async def windows(async_session_factory, pa_sample_view, batch):
    """One Orbitrap file cut into samples of one batch (MAS-987), beside seven
    files of their own, all at 10 microscans.

    Of file ``F``, on its stream ``s`` (windows in seconds): ``A`` ``[0, 600]``,
    ``A copy`` the same, ``B`` ``[610, 1200]``, apart from ``A``, ``D``
    ``[1200, 1800]``, touching ``B``, ``C`` ``[300, 900]``, ``whole`` with no
    window; ``filter`` ``[0, 600]`` on another stream of ``F``;
    ``composite`` ``[0, 300]`` on the composite ``s`` is a segment of;
    ``positive`` ``[0, 600]`` at the other polarity, naming no stream. ``G0``
    to ``G6``, files of their own, start 30, 60, ... 210 minutes after ``F``.

    :return: The ids by name and the batch id.
    """
    batch_id = gen_id()
    samples: dict[str, str] = {}
    async with async_session_factory() as session:
        dataset_id = (await session.get(SampleBatch, batch.id)).dataset_id
        session.add(
            SampleBatch(
                sample_batch_id=batch_id,
                dataset_id=dataset_id,
                sample_batch_name="Envelope Pool Windows",
                sample_batch_utc_created=_NOW,
            )
        )

        async def add_file(minutes: int) -> str:
            file_id = gen_id()
            session.add(
                SampleFile(
                    sample_file_id=file_id,
                    filename=f"orbi-envelope-windows-{file_id}.raw",
                    instrument="orbi-test",
                    datetime=datetime(2026, 7, 5, 8, 0, 0),
                    datetime_utc=W0 + timedelta(minutes=minutes),
                    length=3600.0,
                    range=[50.0, 500.0],
                    polarity="-",
                )
            )
            await session.flush()
            return file_id

        def add_item(name, file_id, stream_id, t0=None, t1=None, polarity="-"):
            item_id = gen_id()
            session.add(
                SampleItem(
                    sample_item_id=item_id,
                    sample_batch_id=batch_id,
                    sample_file_id=file_id,
                    sample_item_name=f"Envelope Windows {name}",
                    sample_item_type="sample",
                    polarity=polarity,
                    stream_id=stream_id,
                    t0=t0,
                    t1=t1,
                    sample_item_utc_created=_NOW,
                )
            )
            samples[name] = item_id

        file_id = await add_file(0)
        composite = AcquisitionStream(
            stream_id=gen_id(),
            sample_file_id=file_id,
            stream_key="composite -",
            signature={"polarity": "-", "ms_order": 1, "composite": True},
            stitch={},
        )
        session.add(composite)
        await session.flush()
        stream, other = _stream(file_id, 10), _stream(file_id, 10)
        stream.composite_stream_id = composite.stream_id
        other.stream_key = other.signature_key = "FTMS - p ESI Full ms [80-800]"
        session.add_all([stream, other])
        await session.flush()
        add_item("A", file_id, stream.stream_id, 0.0, 600.0)
        add_item("A copy", file_id, stream.stream_id, 0.0, 600.0)
        add_item("B", file_id, stream.stream_id, 610.0, 1200.0)
        add_item("D", file_id, stream.stream_id, 1200.0, 1800.0)
        add_item("C", file_id, stream.stream_id, 300.0, 900.0)
        add_item("whole", file_id, stream.stream_id)
        add_item("filter", file_id, other.stream_id, 0.0, 600.0)
        add_item("composite", file_id, composite.stream_id, 0.0, 300.0)
        add_item("positive", file_id, None, 0.0, 600.0, polarity="+")
        for index in range(7):
            own_file = await add_file(30 * (index + 1))
            own_stream = _stream(own_file, 10)
            session.add(own_stream)
            await session.flush()
            add_item(f"G{index}", own_file, own_stream.stream_id)
        await session.commit()
    return SimpleNamespace(id=batch_id, samples=samples)


async def _candidate_names(windows, sample) -> list[str]:
    names = {item_id: name for name, item_id in windows.samples.items()}
    return [
        names[c.sample_item_id] for c, _ in await envelope_fit._batch_candidates(sample)
    ]


GS = [f"G{index}" for index in range(7)]


@pytest.mark.parametrize(
    ("reading", "left_out"),
    [
        # A copy shares every scan, either way round; an overlapping window,
        # the whole file and the composite A's stream is a segment of share
        # some. A window that touches another shares the scan at their bound:
        # D and B at 1200 s, the composite and C at 300 s. B, ten seconds
        # after A's end, shares none with A.
        ("A", {"A copy", "C", "whole", "composite"}),
        ("A copy", {"A", "C", "whole", "composite"}),
        ("C", {"A", "A copy", "B", "whole", "composite"}),
        ("B", {"C", "D", "whole"}),
        ("D", {"B", "whole"}),
        ("whole", {"A", "A copy", "B", "C", "D", "composite"}),
        ("composite", {"A", "A copy", "C", "whole"}),
    ],
)
async def test_a_sample_of_the_file_that_shares_its_scans_is_no_neighbour(
    windows, reading, left_out
):
    sample = await fetch_sample(windows.samples[reading])

    names = await _candidate_names(windows, sample)

    every = set(windows.samples) - {reading}
    assert set(names) == every - left_out


async def test_a_window_is_placed_by_its_own_start(windows):
    sample = await fetch_sample(windows.samples["B"])

    names = await _candidate_names(windows, sample)

    # B starts 610 s into F; A, its copy, filter, composite and positive at
    # F's start, and G0 about 20 minutes after B. D, touching B, is left out.
    assert names[:5] == sorted(
        ["A", "A copy", "filter", "composite", "positive"],
        key=lambda n: windows.samples[n],
    )
    assert names[5:] == GS


async def test_a_sample_its_batch_does_not_hold_spans_its_polarity(windows):
    """Read off the sample itself, it names no stream, so every sample of its
    file whose window meets its own is left out, on any stream."""
    a = await fetch_sample(windows.samples["A"])
    outsider = SimpleNamespace(
        sample_item_id=gen_id(),
        sample_batch_id=windows.id,
        sample_file_id=a.sample_file_id,
        polarity="-",
        t0=300.0,
        t1=600.0,
        datetime_utc=a.datetime_utc,
    )

    names = await _candidate_names(windows, outsider)

    # Composite and filter touch or overlap its window, which names no
    # stream; B and D start after its end; positive is of the other polarity.
    assert set(names) == {"B", "D", "positive", *GS}


async def test_a_thin_window_pools_its_file_s_other_windows_each_as_one(windows):
    lines_of = {
        item_id: EnvelopeLines(np.full(5, 15.0), np.full(5, 0.5 + index / 100))
        for index, item_id in enumerate(windows.samples.values())
    }
    read: list[str] = []
    names = {item_id: name for name, item_id in windows.samples.items()}

    fit = await _fit(windows.samples["A"], _reader(lines_of, read))
    again = await _fit(windows.samples["A"], _reader(lines_of))

    files = fit.record()["pool"]["files"]
    # Six read where more than six are there: filter at A's own start, B ten
    # minutes on, then G0 to G3. D, twenty minutes on, touches B, pooled
    # before it, so it is passed over unread and G3 takes its place
    # (MAS-1153). The composite, at
    # no settings of its own, would take no place even if it shared no scans.
    assert [names[entry["sample_item_id"]] for entry in files] == [
        "filter",
        "B",
        "G0",
        "G1",
        "G2",
        "G3",
    ]
    assert [names[item_id] for item_id in read] == ["filter", "B", *GS[:4]]
    assert [entry.get("same_file", False) for entry in files] == [
        True,
        True,
        False,
        False,
        False,
        False,
    ]
    assert fit.fit.pooled_files == 7
    assert again.record() == fit.record()


@pytest.mark.parametrize(
    ("one", "other", "pooled"),
    [
        # Ten seconds apart: other scans of the file, each the other's
        # neighbour once.
        ("A", "B", True),
        # Touching at 1200 s: both read the scan there, so neither pools the
        # other.
        ("B", "D", False),
    ],
)
async def test_two_windows_pool_each_other_only_with_a_gap(windows, one, other, pooled):
    names = {item_id: name for name, item_id in windows.samples.items()}
    lines_of = {
        item_id: EnvelopeLines(np.full(5, 15.0), np.full(5, 0.6))
        for item_id in windows.samples.values()
    }

    for reading, neighbour in ((one, other), (other, one)):
        fit = await _fit(windows.samples[reading], _reader(lines_of))

        files = [
            names[entry["sample_item_id"]] for entry in fit.record()["pool"]["files"]
        ]
        # A has a copy in the batch: of the two, the lower sample id takes the
        # place and the other is passed over (MAS-1153), so either may be the
        # one pooled, never both.
        copies = files.count(neighbour) + files.count(f"{neighbour} copy")
        assert copies == (1 if pooled else 0)


async def test_a_copy_pools_neither_its_source_nor_what_overlaps_it(windows):
    names = {item_id: name for name, item_id in windows.samples.items()}
    lines_of = {
        item_id: EnvelopeLines(np.full(5, 15.0), np.full(5, 0.6))
        for item_id in windows.samples.values()
    }

    for reading, source in (("A copy", "A"), ("A", "A copy")):
        fit = await _fit(windows.samples[reading], _reader(lines_of))

        pooled = {
            names[entry["sample_item_id"]] for entry in fit.record()["pool"]["files"]
        }
        assert source not in pooled
        assert pooled.isdisjoint({"C", "whole"})


#: When the reading file of the batch below was acquired.
C0 = datetime(2026, 7, 6, 8, 0, tzinfo=timezone.utc)


@pytest_asyncio.fixture
async def copies(async_session_factory, pa_sample_view, batch):
    """A thin file ``S`` and its batch, where two other files were each put in
    more than once (MAS-1153), all at 10 microscans, each sample on its file's
    one stream.

    File ``G``, 10 minutes after ``S``: ``G`` and ``G copy``, both the whole
    file. File ``W``, 20 minutes after ``S`` (windows in seconds): ``W1``
    ``[0, 600]``, ``W2`` ``[300, 900]``, overlapping it, and ``W3``
    ``[1000, 1500]``, apart from both. ``N0`` to ``N5``, files of their own,
    40, 50, ... 90 minutes after ``S``.

    :return: The ids by name.
    """
    batch_id = gen_id()
    samples: dict[str, str] = {}
    async with async_session_factory() as session:
        dataset_id = (await session.get(SampleBatch, batch.id)).dataset_id
        session.add(
            SampleBatch(
                sample_batch_id=batch_id,
                dataset_id=dataset_id,
                sample_batch_name="Envelope Pool Copies",
                sample_batch_utc_created=_NOW,
            )
        )

        async def add_file(minutes: int) -> tuple[str, str]:
            file_id = gen_id()
            session.add(
                SampleFile(
                    sample_file_id=file_id,
                    filename=f"orbi-envelope-copies-{file_id}.raw",
                    instrument="orbi-test",
                    datetime=datetime(2026, 7, 6, 8, 0, 0),
                    datetime_utc=C0 + timedelta(minutes=minutes),
                    length=3600.0,
                    range=[50.0, 500.0],
                    polarity="-",
                )
            )
            await session.flush()
            stream = _stream(file_id, 10)
            session.add(stream)
            await session.flush()
            return file_id, stream.stream_id

        def add_item(name, file, t0=None, t1=None):
            item_id = gen_id()
            file_id, stream_id = file
            session.add(
                SampleItem(
                    sample_item_id=item_id,
                    sample_batch_id=batch_id,
                    sample_file_id=file_id,
                    sample_item_name=f"Envelope Copies {name}",
                    sample_item_type="sample",
                    polarity="-",
                    stream_id=stream_id,
                    t0=t0,
                    t1=t1,
                    sample_item_utc_created=_NOW,
                )
            )
            samples[name] = item_id

        add_item("S", await add_file(0))
        g = await add_file(10)
        add_item("G", g)
        add_item("G copy", g)
        w = await add_file(20)
        add_item("W1", w, 0.0, 600.0)
        add_item("W2", w, 300.0, 900.0)
        add_item("W3", w, 1000.0, 1500.0)
        for index in range(6):
            add_item(f"N{index}", await add_file(40 + 10 * index))
        await session.commit()
    return SimpleNamespace(samples=samples)


def _copy_lines(copies) -> dict[str, EnvelopeLines]:
    return {
        item_id: EnvelopeLines(np.full(5, 15.0), np.full(5, 0.5 + index / 100))
        for index, item_id in enumerate(copies.samples.values())
    }


async def test_a_pool_reads_one_copy_of_a_neighbour_and_one_of_overlapping_windows(
    copies,
):
    names = {item_id: name for name, item_id in copies.samples.items()}
    # Of G and its copy, at one time, the lower sample id comes first.
    first, second = sorted(["G", "G copy"], key=lambda name: copies.samples[name])
    read: list[str] = []

    fit = await _fit(copies.samples["S"], _reader(_copy_lines(copies), read))
    again = await _fit(copies.samples["S"], _reader(_copy_lines(copies)))

    pooled = [names[entry["sample_item_id"]] for entry in fit.record()["pool"]["files"]]
    # The second of G and W2, which overlaps W1, are passed over unread; W3,
    # apart from W1, is a neighbour of its own; N1 and N2 take the two places
    # they would have taken.
    assert pooled == [first, "W1", "W3", "N0", "N1", "N2"]
    assert [names[item_id] for item_id in read] == pooled
    assert second not in pooled
    assert fit.fit.pooled_files == 7
    assert fit.fit.pooled_lines == 30
    # The pool is the same on a second fit.
    assert again.record() == fit.record()


async def test_a_neighbour_the_reader_refuses_leaves_its_copy_its_turn(copies):
    names = {item_id: name for name, item_id in copies.samples.items()}
    first, second = sorted(["G", "G copy"], key=lambda name: copies.samples[name])
    lines_of = _copy_lines(copies)
    read: list[str] = []

    async def read_neighbour(neighbour):
        read.append(names[neighbour.sample_item_id])
        if names[neighbour.sample_item_id] == first:
            return None
        return lines_of[neighbour.sample_item_id]

    fit = await _fit(copies.samples["S"], read_neighbour)

    pooled = [names[entry["sample_item_id"]] for entry in fit.record()["pool"]["files"]]
    assert pooled == [second, "W1", "W3", "N0", "N1", "N2"]
    assert read == [first, *pooled]
