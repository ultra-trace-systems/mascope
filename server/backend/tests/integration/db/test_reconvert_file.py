"""
A stored raw Orbitrap file converted again in place, for real.

The committed MS1 file is converted into a filestore of the test's own, as an
upload is, and filed in the database with samples in three batches, their
matches, and an uploader. Then it is put in the state an earlier reader would
have left it in, and converted again
(``mascope_backend.file_converter.reconvert``). Nothing is stood in for but
what a test breaks on purpose.

Four readings of that one file (``READINGS``): as it is; as an acquisition
that stored centroids alone, which is what #2651 is about
(``centroid_acquisition``: no such file can be committed); as one with
fragmentation scans, which has an MS2 store (``ms2_fixture``); and as one
whose scans alternate between two ranges, which can be stitched
(``_two_ranges``).
"""

import asyncio
import json
import os
import re
import shutil
import threading
from collections import Counter
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import ANY, patch

import centroid_acquisition
import ms2_fixture
import numpy as np
import pytest
import pytest_asyncio
import xarray as xr
from sqlalchemy import delete, func, select, text, update
from test_utils import captured_logs

import mascope_file.io as m_io
import mascope_file.name as m_name
import mascope_signal.compute as m_compute
from mascope_backend.acquisition_record import file_sha256
from mascope_backend.api.controllers.sample.batches.status.service import (
    update_sample_batch_status,
)
from mascope_backend.api.controllers.sample.files.process import (
    status as process_status,
)
from mascope_backend.api.controllers.sample.files.process.status import (
    claim_for_processing,
)
from mascope_backend.api.controllers.sample.files.process.streams import (
    StoreStreams,
    composite_key,
    read_store_streams,
    sync_stream_rows,
)
from mascope_backend.api.controllers.sample.items.sample_items_controller import (
    _sample_item_tic,
)
from mascope_backend.api.new.instrument_configs.lib import read_instrument_functions
from mascope_backend.api.new.ms2.inventory import write_ms2_inventory
from mascope_backend.db import (
    AcquisitionStream,
    Dataset,
    InstrumentFunction,
    IonizationMechanism,
    MatchCollection,
    MatchCompound,
    MatchIon,
    MatchIsotope,
    MatchSample,
    Ms2Group,
    Sample,
    SampleBatch,
    SampleFile,
    SampleItem,
    TargetCollection,
    TargetCompound,
    TargetIon,
    TargetIsotope,
    User,
    Workspace,
)
from mascope_backend.db.id import gen_id
from mascope_backend.db.scripts import backfill_ms2_store as backfill
from mascope_backend.db.scripts import rebuild_stale_peak_stores as rebuild
from mascope_backend.db.scripts import reconvert_raw_files as script
from mascope_backend.db.scripts import reflag_orbitrap_weak_peaks as reflag
from mascope_backend.file_converter import base_processor
from mascope_backend.file_converter import reconvert as module
from mascope_signal import ms2_store as m_ms2_store
from mascope_signal import peak as m_peak
from mascope_signal.instrument_func.fit import InsufficientPeaksError
from mascope_signal.peak import PER_STREAM_PROP, write_empty_peak_timeseries
from mascope_thermo import processor
from mascope_thermo.backend import OpenTFRawBackend


SOURCE_FILE = ms2_fixture.SOURCE_FILE


@contextmanager
def _two_ranges(*ranges: str):
    """Read the committed file, and any copy of it, as one whose scans
    alternate between two overlapping ranges: two MS1 streams of a polarity."""
    all_scans = OpenTFRawBackend._all_scans
    ranges = ranges or ("[200.0000-500.0000]", "[40.0000-250.0000]")

    def alternating(self):
        return [
            {
                **scan,
                "filter_string": re.sub(
                    r"\[.*\]", ranges[number % 2], scan["filter_string"]
                ),
            }
            for number, scan in enumerate(all_scans(self))
        ]

    with (
        patch.dict(os.environ, {"MASCOPE_THERMO_BACKEND": "opentfraw"}),
        patch.object(OpenTFRawBackend, "_all_scans", alternating),
    ):
        yield SOURCE_FILE


#: How the committed file reads while one of these is entered.
READINGS = {
    "profile": lambda: nullcontext(SOURCE_FILE),
    "centroids": centroid_acquisition.presented,
    "ms2": lambda: ms2_fixture.presented("interleaved"),
    "two ranges": _two_ranges,
}

#: A scan stream of an analyzer the instrument does not have, as misread scan
#: events gave one.
MISREAD_KEY = "ITMS - c NSI Full ms [50.0000-600.0000]"
MISREAD_STREAM = {
    "key": MISREAD_KEY,
    "signature_key": MISREAD_KEY,
    "signature": {
        "analyzer": "ITMS",
        "polarity": "-",
        "data_type": "c",
        "ms_order": 1,
    },
    "scan_segment": 1,
    "scan_event": 1,
    "scans": 1,
    "blocks": 1,
    "t_first": 0.5,
    "t_last": 0.5,
    "filters": [],
    "acquisition_params": {},
}

_NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
_MATCHES = (MatchIsotope, MatchIon, MatchCompound, MatchCollection, MatchSample)


@contextmanager
def _in_filestore(filestore):
    """The filestore the file library reads and writes, at a directory."""
    with (
        patch("mascope_file.name.runtime") as name_runtime,
        patch("mascope_file.io.runtime") as io_runtime,
    ):
        for runtime in (name_runtime, io_runtime):
            runtime.filestore = lambda *parts: os.path.join(filestore, *parts)
        yield


@pytest.fixture(scope="module")
def conversions(tmp_path_factory):
    """Each reading of the file, converted once, as an upload is."""
    if not SOURCE_FILE.exists():
        pytest.skip(f"sample file missing: {SOURCE_FILE}")
    made = {}

    def of(kind: str) -> SimpleNamespace:
        if kind not in made:
            filestore = tmp_path_factory.mktemp(f"converted_{kind}")
            fitted = []
            fit = processor.fit_raw_instrument_config

            def recorded(filename):
                fitted.append(fit(filename))
                return fitted[-1]

            with (
                READINGS[kind]() as source,
                patch.object(base_processor, "composites_scan_streams", lambda: True),
                patch.object(processor, "fit_raw_instrument_config", recorded),
                ms2_fixture.convert(source, filestore) as done,
            ):
                made[kind] = SimpleNamespace(
                    filestore=filestore,
                    props=done.props,
                    stored=json.loads((done.sample_dir / ".props").read_text()),
                    peaks=_peaks(done.props.filename),
                    fitted=fitted[0],
                )
        return made[kind]

    return of


@pytest.fixture
def acquisition(request, conversions, tmp_path, monkeypatch):
    """A copy of a converted file for one test, with its reading in place, on
    a server that detects peaks per stream, as for its first conversion."""
    monkeypatch.setattr(module, "composites_scan_streams", lambda: True)
    kind = getattr(request, "param", "profile")
    fresh = conversions(kind)
    filestore = tmp_path / "filestore"
    shutil.copytree(fresh.filestore, filestore)
    filename = fresh.props.filename
    with READINGS[kind](), _in_filestore(filestore):
        yield SimpleNamespace(
            fresh=fresh,
            filename=filename,
            path=Path(m_name.parse_path_from_item_filename(filename)),
        )


def _peaks(filename: str) -> dict:
    """What a store holds of its peaks, but for their ids, made anew each time."""
    store = m_io.load_array(filename, "peak_timeseries").compute()
    return {
        "mz": store.mz.values,
        "heights": store.sum_peak_heights.values,
        "areas": store.sum_peak_areas.values,
        "polarity": store.polarity.values,
        "time": store.time.values,
    }


def _assert_same_peaks(one: dict, other: dict) -> None:
    for name, values in one.items():
        np.testing.assert_array_equal(values, other[name], err_msg=name)


@pytest_asyncio.fixture(scope="module", autouse=True)
async def sample_view(async_engine):
    """A match removal reads its sample through ``sample_view``, which
    ``create_all`` does not make (``tests/integration/api/match/conftest.py``)."""
    async with async_engine.begin() as conn:
        await conn.execute(text(Sample.drop_view()))
        await conn.execute(text(Sample.create_view()))


@pytest_asyncio.fixture
async def stored(acquisition, async_session_factory):
    """The file's row as its upload filed it, its stream rows, and a matched
    sample in each of three batches: one ready, one in another workspace, and
    one waiting on a recalibration."""
    fresh, filename = acquisition.fresh, acquisition.filename
    peakshape, coefficients, *_ = fresh.fitted
    ids = SimpleNamespace(
        file=gen_id(),
        function=gen_id(32),
        workspaces=[gen_id(), gen_id()],
        datasets=[gen_id(), gen_id()],
        ready=gen_id(),
        copied=gen_id(),
        recalibrate=gen_id(),
        mechanism=gen_id(),
        collection=gen_id(),
        compound=gen_id(),
        ion=gen_id(),
        isotope=gen_id(),
    )
    ids.items = {batch: gen_id() for batch in (ids.ready, ids.copied, ids.recalibrate)}
    props = fresh.props
    when = datetime.fromisoformat(props.timestamp)
    async with async_session_factory() as session:
        user = User(
            email=f"uploader_{ids.file}@example.com",
            username=f"uploader_{ids.file}",
            hashed_password="x",
        )
        session.add(user)
        for workspace, dataset in zip(ids.workspaces, ids.datasets):
            session.add(
                Workspace(
                    workspace_id=workspace, workspace_name=f"Reconvert {workspace}"
                )
            )
            session.add(
                Dataset(
                    dataset_id=dataset,
                    workspace_id=workspace,
                    dataset_name=f"Reconvert {dataset}",
                    dataset_type="ANALYSIS",
                )
            )
        session.add(
            InstrumentFunction(
                instrument_function_id=ids.function,
                instrument="KORBI2",
                method_file=props.method_file,
                datetime_utc=_NOW,
                peakshape=peakshape.model_dump(),
                resolution_function=coefficients,
            )
        )
        await session.flush()
        ids.user = user.id
        for batch, dataset, status in (
            (ids.ready, ids.datasets[0], "ready"),
            (ids.copied, ids.datasets[1], "ready"),
            (ids.recalibrate, ids.datasets[0], "recalibrate"),
        ):
            session.add(
                SampleBatch(
                    sample_batch_id=batch,
                    dataset_id=dataset,
                    sample_batch_name=f"Batch {batch}",
                    sample_batch_type="ANALYSIS",
                    status=status,
                )
            )
        session.add(
            SampleFile(
                sample_file_id=ids.file,
                instrument_function_id=ids.function,
                filename=filename,
                instrument="KORBI2",
                instrument_type="orbi",
                method_file=props.method_file,
                datetime=when.replace(tzinfo=None),
                datetime_utc=_NOW,
                length=props.length,
                range=props.range,
                polarity=props.polarity,
                uploaded_by_user_id=user.id,
                acquisition_timezone="Europe/Helsinki",
                utc_offset_source="agent",
                source_filename="as uploaded.raw",
                acquisition={"schema": "mascope-acquisition/1", "step": "a step"},
                sha256=file_sha256(str(acquisition.path / "data.raw")),
            )
        )
        session.add(
            IonizationMechanism(
                ionization_mechanism_id=ids.mechanism,
                ionization_mechanism_polarity="+",
                ionization_mechanism=f"[M+H]+ {ids.mechanism}",
            )
        )
        session.add(
            TargetCollection(
                target_collection_id=ids.collection,
                target_collection_name=f"Reconvert {ids.collection}",
                workspace_id=ids.workspaces[0],
            )
        )
        session.add(
            TargetCompound(
                target_compound_id=ids.compound,
                target_compound_name=f"Reconvert {ids.compound}",
                target_compound_formula="C6H12O6",
            )
        )
        await session.flush()
        session.add(
            TargetIon(
                target_ion_id=ids.ion,
                target_compound_id=ids.compound,
                ionization_mechanism_id=ids.mechanism,
                target_ion_formula="C6H13O6+",
            )
        )
        await session.flush()
        session.add(
            TargetIsotope(
                target_isotope_id=ids.isotope,
                target_ion_id=ids.ion,
                target_isotope_formula="C6H13O6+",
                mz=181.07,
                relative_abundance=1.0,
                resolution="HIGH",
            )
        )
        await session.commit()

    rows = await sync_stream_rows(ids.file, await read_store_streams(filename))
    ids.stream = rows.item_stream("+")
    assert ids.stream is not None
    await write_ms2_inventory(ids.file, filename)
    async with async_session_factory() as session:
        for batch, item in ids.items.items():
            session.add(
                SampleItem(
                    sample_item_id=item,
                    sample_batch_id=batch,
                    sample_file_id=ids.file,
                    sample_item_name=f"Sample {item}",
                    sample_item_type="ANALYSIS",
                    polarity="+",
                    stream_id=ids.stream,
                    tic=1.0,
                    t0=0.0,
                    t1=props.length,
                )
            )
        await session.flush()
        for item in ids.items.values():
            session.add_all(_matches_of(item, ids))
        await session.commit()

    yield ids

    async with async_session_factory() as session:
        for statement in (
            delete(SampleItem).where(SampleItem.sample_file_id == ids.file),
            delete(SampleFile).where(SampleFile.sample_file_id == ids.file),
            delete(TargetCompound).where(
                TargetCompound.target_compound_id == ids.compound
            ),
            delete(Workspace).where(Workspace.workspace_id.in_(ids.workspaces)),
            delete(IonizationMechanism).where(
                IonizationMechanism.ionization_mechanism_id == ids.mechanism
            ),
            delete(InstrumentFunction).where(InstrumentFunction.instrument == "KORBI2"),
            delete(User).where(User.id == ids.user),
        ):
            await session.execute(statement)
        await session.commit()


def _matches_of(item: str, ids: SimpleNamespace) -> list:
    """A match of one sample at every level a removal takes."""
    level = {
        "sample_item_id": item,
        "match_score": 0.9,
        "match_category": 2,
        "sample_peak_intensity_sum": 5.0,
    }
    return [
        MatchIsotope(
            match_isotope_id=gen_id(32),
            target_isotope_id=ids.isotope,
            sample_item_id=item,
            sample_peak_id=gen_id(20),
            sample_peak_mz=181.07,
            sample_peak_intensity=5.0,
            sample_peak_intensity_relative=1.0,
            sample_peak_tof=0.0,
            match_abundance_error=0.0,
            match_mz_error=0.0,
            match_score=0.9,
        ),
        MatchIon(match_ion_id=gen_id(32), target_ion_id=ids.ion, **level),
        MatchCompound(
            match_compound_id=gen_id(32), target_compound_id=ids.compound, **level
        ),
        MatchCollection(
            match_collection_id=gen_id(32), target_collection_id=ids.collection, **level
        ),
        MatchSample(match_sample_id=gen_id(32), **level),
    ]


@pytest.fixture
def rows_of(async_session_factory):
    """The rows a conversion may change, as the database holds them now."""

    async def read(ids: SimpleNamespace) -> SimpleNamespace:
        items = list(ids.items.values())

        async def table(session, model, condition) -> list[dict]:
            result = await session.execute(select(model.__table__).where(condition))
            # As text, so that rows with JSON columns sort too
            return sorted((dict(row) for row in result.mappings()), key=repr)

        async with async_session_factory() as session:
            (file,) = await table(
                session, SampleFile, SampleFile.sample_file_id == ids.file
            )
            samples = await table(
                session, SampleItem, SampleItem.sample_file_id == ids.file
            )
            batches = await table(
                session, SampleBatch, SampleBatch.sample_batch_id.in_(ids.items)
            )
            return SimpleNamespace(
                file=file,
                # When a sample was last changed is not part of what it is
                samples=[
                    {k: v for k, v in row.items() if k != "sample_item_utc_modified"}
                    for row in samples
                ],
                tics={row["sample_item_id"]: row["tic"] for row in samples},
                statuses={row["sample_batch_id"]: row["status"] for row in batches},
                matches=[
                    await table(session, model, model.sample_item_id.in_(items))
                    for model in _MATCHES
                ],
                groups=await table(
                    session, Ms2Group, Ms2Group.sample_file_id == ids.file
                ),
                streams=await table(
                    session,
                    AcquisitionStream,
                    AcquisitionStream.sample_file_id == ids.file,
                ),
                functions=await session.scalar(
                    select(func.count()).select_from(InstrumentFunction)
                ),
            )

    return read


@pytest.fixture
def change_row(async_session_factory):
    """Change columns of a row of a model, by its key."""

    async def change(model, key, **columns) -> None:
        async with async_session_factory() as session:
            row = await session.get(model, key)
            for name, value in columns.items():
                setattr(row, name, value)
            await session.commit()

    return change


def _files_of(path: Path, *left_out: str) -> dict[str, bytes]:
    """Every file under a directory, by its path, but for those whose path
    starts with one of these."""
    return {
        name: file.read_bytes()
        for file in sorted(path.rglob("*"))
        if file.is_file()
        and not (name := str(file.relative_to(path))).startswith(left_out or ("\0",))
    }


async def _misread(acquisition, stored, change_row) -> None:
    """Put a file in the state misread scan events left one in, by a
    converter that did not record its instrument's class and model yet."""
    await change_row(
        SampleFile,
        stored.file,
        polarity="+-",
        range=[1.0, 2.0],
        length=3.0,
        method_file="misread.meth",
    )
    props = m_io.read_props(acquisition.filename)
    for name in ("instrument_type", "instrument_model"):
        del props[name]
    m_io.write_props(
        acquisition.filename,
        {
            **props,
            "polarity": "+-",
            "range": [1.0, 2.0],
            "length": 3.0,
            "interval": 4.0,
            "method_file": "misread.meth",
            "acquisition_params": {"source": "misread"},
            "axis_fingerprint": {"status": "misread"},
            "scan_streams": [*props["scan_streams"], MISREAD_STREAM],
        },
    )


@pytest.fixture
def held(monkeypatch):
    """The paths of the locks held, as the file library takes them."""
    paths = []
    zarr_write_lock = m_io.zarr_write_lock

    @contextmanager
    def recorded(path, *args, **kwargs):
        with zarr_write_lock(path, *args, **kwargs):
            paths.append(path)
            try:
                yield
            finally:
                paths.remove(path)

    monkeypatch.setattr(m_io, "zarr_write_lock", recorded)
    return paths


async def _make_blank(acquisition, stored, change_row) -> None:
    """Put a file in the state of one converted as a blank: an empty peak
    store, no instrument function, and the empty sum signal that was
    averaged for its fit."""
    filename = acquisition.filename
    await asyncio.to_thread(write_empty_peak_timeseries, filename)
    await change_row(SampleFile, stored.file, instrument_function_id=None)
    cached = m_compute._get_sum_signal_hash_name(None, None, None, "orbi_raw")
    path = m_name.filename_to_zarr_path(filename, cached)
    m_io.remove_path(path)
    empty = np.empty(0)
    xr.DataArray(empty, dims="mz", coords={"mz": empty}, name="sum_signal").to_zarr(
        path
    )
    assert m_compute.get_sum_signal(filename).size == 0


# --- what a conversion writes and keeps ----------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("acquisition", ["profile", "ms2", "two ranges"], indirect=True)
async def test_a_misread_file_becomes_what_a_fresh_conversion_makes_of_it(
    acquisition, stored, rows_of, change_row
):
    before = await rows_of(stored)
    await _misread(acquisition, stored, change_row)
    assert m_io.read_props(acquisition.filename) != acquisition.fresh.stored

    done = await module.reconvert(stored.file)

    # Every column: what the raw file gives is as the upload filed it, and
    # the id, the SHA-256, the uploader, the times and the rest never changed
    after = await rows_of(stored)
    assert after.file == before.file
    assert after.file["uploaded_by_user_id"] == stored.user
    assert after.file["polarity"] == "+"
    # All of .props, the census and the MS2 store's record among them
    props = m_io.read_props(acquisition.filename)
    fresh = acquisition.fresh.stored
    assert {k: v for k, v in props.items() if k != "axis_fingerprint"} == {
        k: v for k, v in fresh.items() if k != "axis_fingerprint"
    }
    assert props["axis_fingerprint"]["status"] == fresh["axis_fingerprint"]["status"]
    _assert_same_peaks(_peaks(acquisition.filename), acquisition.fresh.peaks)
    assert not list(acquisition.path.glob("*.kept"))
    assert done.outcome == module.PEAKS
    assert done.reading.stored.polarity == "+-"
    assert done.reading.read.polarity == "+"
    assert MISREAD_KEY in done.reading.stored.streams
    assert MISREAD_KEY not in done.reading.read.streams
    assert done.lost == []


@pytest.mark.asyncio
async def test_every_sample_stays_and_its_batches_wait_for_a_rematch(
    acquisition, stored, rows_of, monkeypatch
):
    dropped = []
    monkeypatch.setattr(m_io, "delete_batch_cache", dropped.append)
    before = await rows_of(stored)
    assert all(len(level) == 3 for level in before.matches)

    done = await module.reconvert(stored.file)

    after = await rows_of(stored)
    # Each is the sample it was but for its TIC, in the batch it was in
    for row_before, row_after in zip(before.samples, after.samples, strict=True):
        assert {**row_after, "tic": None} == {**row_before, "tic": None}
    assert after.matches == [[], [], [], [], []]
    # One waiting on a recalibration keeps it: that rematches it as well
    assert after.statuses == {
        stored.ready: "rematch",
        stored.copied: "rematch",
        stored.recalibrate: "recalibrate",
    }
    assert sorted(dropped) == sorted(stored.items)
    tic = m_compute.get_sample_tic(acquisition.filename, "+")
    assert list(after.tics.values()) == [pytest.approx(tic)] * 3
    assert {sample.sample_item_id for sample in done.samples} == set(
        stored.items.values()
    )


@pytest.mark.asyncio
async def test_a_sample_copied_during_the_detection_is_reset_too(
    acquisition, stored, rows_of, async_session_factory, monkeypatch
):
    """The samples are those the file has once its peaks are detected."""
    copied = gen_id()
    write = module._write_store

    async def copied_meanwhile(*args):
        async with async_session_factory() as session:
            session.add(
                SampleItem(
                    sample_item_id=copied,
                    sample_batch_id=stored.copied,
                    sample_file_id=stored.file,
                    sample_item_name="Copied meanwhile",
                    sample_item_type="ANALYSIS",
                    polarity="+",
                )
            )
            await session.flush()
            session.add(_matches_of(copied, stored)[0])
            await session.commit()
        await write(*args)

    monkeypatch.setattr(module, "_write_store", copied_meanwhile)

    done = await module.reconvert(stored.file)

    assert copied in {sample.sample_item_id for sample in done.samples}
    async with async_session_factory() as session:
        left = await session.scalar(
            select(func.count())
            .select_from(MatchIsotope)
            .where(MatchIsotope.sample_item_id == copied)
        )
    assert left == 0


@pytest.mark.asyncio
async def test_a_calibrated_file_keeps_its_calibration_and_its_range(
    acquisition, stored, change_row, rows_of
):
    """In .props and on the row: a calibration writes its range to both."""
    factor = 1.00001
    calibration = {"mode": "one-point", "par": {"calibration_factor": factor}}
    m_io.update_props(
        acquisition.filename, {"mz_calibration": calibration, "range": [41.5, 499.5]}
    )
    await change_row(
        SampleFile, stored.file, range=[41.5, 499.5], mz_calibration=calibration
    )
    await change_row(SampleFile, stored.file, polarity="+-", length=3.0)

    done = await module.reconvert(stored.file)

    props = m_io.read_props(acquisition.filename)
    assert props["mz_calibration"] == calibration
    assert props["range"] == [41.5, 499.5]
    after = (await rows_of(stored)).file
    assert after["range"] == [41.5, 499.5]
    assert (after["mz_min"], after["mz_max"]) == (41.5, 499.5)
    assert after["mz_calibration"] == calibration
    # The rest of what the raw file gives is written all the same
    assert (after["polarity"], after["length"]) == (
        "+",
        acquisition.fresh.props.length,
    )
    assert done.reading.calibrated
    # And its peaks are on its calibrated axis
    np.testing.assert_allclose(
        _peaks(acquisition.filename)["mz"],
        acquisition.fresh.peaks["mz"] * factor,
        rtol=1e-12,
    )


@pytest.mark.asyncio
async def test_a_range_is_written_with_its_bounds(
    acquisition, stored, change_row, rows_of
):
    before = await rows_of(stored)
    await change_row(SampleFile, stored.file, range=[1.0, 2.0])

    await module.reconvert(stored.file)

    after = (await rows_of(stored)).file
    assert after["range"] == before.file["range"]
    assert [after["mz_min"], after["mz_max"]] == before.file["range"]


@pytest.mark.asyncio
async def test_props_a_conversion_does_not_write_are_left_alone(acquisition, stored):
    m_io.update_props(acquisition.filename, {"someone_elses": {"at": "once"}})

    await module.reconvert(stored.file)

    props = m_io.read_props(acquisition.filename)
    assert props["someone_elses"] == {"at": "once"}


@pytest.mark.asyncio
@pytest.mark.parametrize("setting", [True, False])
async def test_the_peaks_are_detected_as_the_server_is_set_now(
    acquisition, stored, monkeypatch, setting
):
    """Explicitly either way, as a first conversion does, so that what the
    file's .props recorded does not decide it."""
    asked = []
    compute_peaks = m_peak.compute_peaks

    def recorded(*args, **kwargs):
        asked.append(kwargs["per_stream"])
        return compute_peaks(*args, **kwargs)

    monkeypatch.setattr(m_peak, "compute_peaks", recorded)
    monkeypatch.setattr(module, "composites_scan_streams", lambda: setting)

    await module.reconvert(stored.file)

    assert asked == [setting]


# --- MS2 ------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("acquisition", ["ms2"], indirect=True)
async def test_the_ms2_store_and_its_groups_are_written_by_the_new_census(
    acquisition, stored, rows_of, async_session_factory
):
    """A census that missed the fragmentation scans left the file without."""
    before = await rows_of(stored)
    assert before.groups
    filename = acquisition.filename
    m_ms2_store.remove_ms2_store(filename)
    m_io.update_props(filename, {"scan_streams": [MISREAD_STREAM]})
    async with async_session_factory() as session:
        await session.execute(
            delete(Ms2Group).where(Ms2Group.sample_file_id == stored.file)
        )
        await session.commit()

    await module.reconvert(stored.file)

    assert m_ms2_store.Ms2Store.open(filename) is not None
    assert (await rows_of(stored)).groups == before.groups


@pytest.mark.asyncio
@pytest.mark.parametrize("acquisition", ["ms2"], indirect=True)
async def test_an_ms2_store_that_cannot_be_written_costs_no_file(
    acquisition, stored, rows_of, monkeypatch
):
    """As at conversion. The old conversion's store goes all the same."""

    def broken(filename):
        raise OSError("no space left")

    monkeypatch.setattr(m_ms2_store, "refresh_ms2_store", broken)

    done = await module.reconvert(stored.file)

    assert done.outcome == module.PEAKS
    assert not os.path.exists(m_ms2_store.store_path(acquisition.filename))
    assert m_io.read_props(acquisition.filename)["ms2_store"] == {}
    assert (await rows_of(stored)).groups == []


# --- a file with no peaks -------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("acquisition", ["centroids"], indirect=True)
async def test_a_centroid_file_stored_as_a_blank_gets_its_peaks(
    acquisition, stored, rows_of, change_row, async_session_factory
):
    """#2651, with the empty sum signal its first fit was made on cached."""
    await _make_blank(acquisition, stored, change_row)
    assert script.is_blank_centroid(acquisition.filename)
    assert _peaks(acquisition.filename)["mz"].size == 0

    done = await module.reconvert(stored.file)

    assert done.outcome == module.PEAKS
    assert done.reading.instrument_function_id is None
    assert acquisition.fresh.peaks["mz"].size > 0
    _assert_same_peaks(_peaks(acquisition.filename), acquisition.fresh.peaks)
    assert m_compute.get_sum_signal(acquisition.filename).size > 0
    assert not script.is_blank_centroid(acquisition.filename)

    function_id = (await rows_of(stored)).file["instrument_function_id"]
    assert function_id not in (None, stored.function)
    async with async_session_factory() as session:
        function = await session.get(InstrumentFunction, function_id)
        file = await session.get(SampleFile, stored.file)
    peakshape, coefficients, *_ = acquisition.fresh.fitted
    assert function.resolution_function == coefficients
    assert function.peakshape == peakshape.model_dump()
    assert function.instrument == file.instrument
    assert function.instrument_id is not None
    assert function.method_file == acquisition.fresh.props.method_file
    assert function.datetime_utc == file.datetime_utc


@pytest.mark.asyncio
@pytest.mark.parametrize("acquisition", ["centroids"], indirect=True)
async def test_a_blank_with_too_few_peaks_stays_blank(
    acquisition, stored, rows_of, change_row, monkeypatch
):
    await _make_blank(acquisition, stored, change_row)
    await _misread(acquisition, stored, change_row)
    functions = (await rows_of(stored)).functions

    def too_few(filename):
        raise InsufficientPeaksError("too few")

    monkeypatch.setattr(module, "fit_raw_instrument_config", too_few)

    done = await module.reconvert(stored.file)

    assert done.outcome == module.BLANK
    assert _peaks(acquisition.filename)["mz"].size == 0
    after = await rows_of(stored)
    assert after.file["instrument_function_id"] is None
    assert after.functions == functions
    # What its scan events say is written all the same
    assert after.file["polarity"] == "+"
    assert after.matches == [[], [], [], [], []]
    streams = m_io.read_props(acquisition.filename)["scan_streams"]
    assert streams == acquisition.fresh.stored["scan_streams"]


@pytest.mark.asyncio
@pytest.mark.parametrize("acquisition", ["ms2"], indirect=True)
async def test_a_file_with_no_ms1_scans_is_stored_without_peaks(
    acquisition, stored, rows_of, monkeypatch
):
    """As at conversion: no function, and a store on every scan's axis."""
    monkeypatch.setattr(
        processor.StoredRawFile, "records_survey_scans", lambda self: False
    )
    every_scan = m_compute.get_scan_timestamps(acquisition.filename, scan_type=None)
    assert every_scan.size > m_compute.get_scan_timestamps(acquisition.filename).size

    done = await module.reconvert(stored.file)

    assert done.outcome == module.NO_MS1_SCANS
    peaks = _peaks(acquisition.filename)
    assert peaks["mz"].size == 0
    np.testing.assert_array_equal(peaks["time"], every_scan)
    assert (await rows_of(stored)).file["instrument_function_id"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("acquisition", ["centroids"], indirect=True)
async def test_what_a_calibration_moves_is_changed_under_its_lock(
    acquisition, stored, change_row, monkeypatch, held
):
    """An m/z calibration holds the file's detection lock while it moves the
    cached sum signals and the store. A blank's store is written without a
    detection, which takes that lock by itself."""
    await _make_blank(acquisition, stored, change_row)
    detection = m_io.peak_detection_lock_path(acquisition.filename)
    seen = {}
    remove_path, make = m_io.remove_path, module._Change.make
    write_empty = module.write_empty_peak_timeseries

    def recorded_remove(path):
        if "sum_signal" in path:
            seen["sum signals"] = detection in held and path in held
        remove_path(path)

    async def recorded_make(self):
        seen["steps"] = detection in held
        await make(self)

    def recorded_write(*args, **kwargs):
        seen["store"] = detection in held
        write_empty(*args, **kwargs)

    def too_few(filename):
        raise InsufficientPeaksError("too few")

    monkeypatch.setattr(m_io, "remove_path", recorded_remove)
    monkeypatch.setattr(module._Change, "make", recorded_make)
    monkeypatch.setattr(module, "write_empty_peak_timeseries", recorded_write)
    monkeypatch.setattr(module, "fit_raw_instrument_config", too_few)

    await module.reconvert(stored.file)

    assert seen == {"sum signals": True, "steps": True, "store": True}


# --- samples that read what the file no longer has -----------------------------


@pytest.mark.asyncio
async def test_a_sample_of_a_lost_polarity_is_kept_and_named(
    acquisition, stored, rows_of, change_row
):
    """Its TIC stays as well: there is no scan left to read one from."""
    await _misread(acquisition, stored, change_row)
    lost = stored.items[stored.copied]
    await change_row(SampleItem, lost, polarity="-", stream_id=None, tic=77.0)
    before = await rows_of(stored)

    reading = await module.read_again(stored.file)
    done = await module.reconvert(stored.file)

    # The dry run names it as the run does
    for named in (reading.lost, done.lost):
        ((sample, reads),) = [(one.sample, one.reads) for one in named]
        assert (sample.sample_item_id, sample.sample_batch_id) == (lost, stored.copied)
        assert reads == "polarity '-'"
    after = await rows_of(stored)
    (row_before,) = [r for r in before.samples if r["sample_item_id"] == lost]
    (row_after,) = [r for r in after.samples if r["sample_item_id"] == lost]
    assert row_after == row_before
    # The others' are read again
    assert all(tic != 1.0 for item, tic in after.tics.items() if item != lost)


@pytest.mark.asyncio
async def test_a_sample_of_a_lost_stream_is_kept_and_named(
    acquisition, stored, rows_of, change_row, async_session_factory
):
    """Its stream row stays with it, and the streams the file still has keep
    their rows, and their ids."""
    found = await read_store_streams(acquisition.filename)
    rows = await sync_stream_rows(
        stored.file, StoreStreams(streams=[*found.streams, MISREAD_STREAM])
    )
    misread = rows.ids[MISREAD_KEY]
    lost = stored.items[stored.ready]
    await change_row(SampleItem, lost, stream_id=misread)
    # As the stored census says as well: what counts is what the file reads
    await _misread(acquisition, stored, change_row)
    async with async_session_factory() as session:
        await session.execute(
            update(AcquisitionStream)
            .where(AcquisitionStream.stream_id == stored.stream)
            .values(scan_count=1)
        )
        await session.commit()

    reading = await module.read_again(stored.file)
    done = await module.reconvert(stored.file)

    for named in (reading.lost, done.lost):
        assert [(one.sample.sample_item_id, one.reads) for one in named] == [
            (lost, f"scan stream '{MISREAD_KEY}'")
        ]
    after = await rows_of(stored)
    assert {row["stream_id"] for row in after.streams} == {stored.stream, misread}
    # And brought up to date
    (kept,) = [row for row in after.streams if row["stream_id"] == stored.stream]
    assert kept["scan_count"] == found.streams[0]["scans"] > 1


def _stitched(key: str) -> StoreStreams:
    """What a store that stitches polarity + of two streams says."""
    stream = {**MISREAD_STREAM, "signature": {"polarity": "+", "ms_order": 1}}
    streams = [{**stream, "key": key}, {**stream, "key": "other"}]
    return StoreStreams(
        streams=streams,
        per_stream=[key, "other"],
        stitch={"rule": 1, "runs": {"+": [[40, 100, 0], [100, 500, 1]]}},
    )


def test_a_composite_is_one_of_the_streams_a_sample_can_read():
    def sample(stream_key):
        return module.FileSample("item", "name", "batch", "name", "+", stream_key)

    found = _stitched("one")
    reads = [sample(key) for key in (None, "one", composite_key("+"))]

    assert module.lost_samples(reads, "+", found) == []
    (lost,) = module.lost_samples([sample(composite_key("-"))], "+", found)
    assert lost.reads == "scan stream 'composite -'"
    # Once nothing is stitched, the composite is gone too
    pooled = StoreStreams(streams=found.streams)
    assert len(module.lost_samples(reads, "+", pooled)) == 1


@pytest.mark.parametrize("setting", [True, False])
def test_the_streams_expected_of_a_file_follow_the_setting(monkeypatch, setting):
    """What a dry run judges the samples by: what the detection will do."""
    monkeypatch.setattr(module, "composites_scan_streams", lambda: setting)
    census = [
        {
            **MISREAD_STREAM,
            "key": key,
            "filters": [f"FTMS + p NSI Full ms [{low}-{high}]"],
            "signature": {
                "analyzer": "FTMS",
                "polarity": "+",
                "ms_order": 1,
                "scan_ranges": [[low, high]],
            },
        }
        for key, low, high in (("low", 40.0, 120.0), ("high", 110.0, 500.0))
    ]

    found = module.expected_streams(census)

    assert found.streams == census
    assert found.per_stream == (["low", "high"] if setting else [])
    assert found.segments() == ({"+": ["low", "high"]} if setting else {})


def _is_stitched(filename: str) -> bool:
    stitch = m_compute.read_peak_store_header(filename).stitch_map() or {}
    return bool(stitch.get("runs"))


@pytest.mark.asyncio
@pytest.mark.parametrize("acquisition", ["two ranges"], indirect=True)
@pytest.mark.parametrize(
    ("was", "stitches"),
    [("stitched", False), ("whole", True), ("of other streams", True)],
)
async def test_the_tic_is_that_of_the_new_store(
    acquisition, stored, rows_of, monkeypatch, was, stitches
):
    """A stitched polarity has the TIC of its composite, by the store on
    disk: the old one, until the new one is written. A store of streams the
    file does not hold is read as a whole one."""
    filename = acquisition.filename
    functions = await read_instrument_functions(filename=filename)
    if was == "whole":
        await asyncio.to_thread(
            m_peak.compute_peaks, filename, functions, per_stream=False
        )
    elif was == "of other streams":
        with _two_ranges("[150.0000-500.0000]", "[40.0000-300.0000]"):
            await asyncio.to_thread(
                m_peak.compute_peaks, filename, functions, per_stream=True
            )
    assert bool((await read_store_streams(filename)).segments()) is (was == "stitched")
    old_tic = await _sample_item_tic(filename, "+")
    monkeypatch.setattr(module, "composites_scan_streams", lambda: stitches)

    await module.reconvert(stored.file)

    assert _is_stitched(filename) is stitches
    tic = m_compute.get_sample_tic(filename, "+")
    assert tic != pytest.approx(old_tic)
    after = await rows_of(stored)
    assert list(after.tics.values()) == [pytest.approx(tic)] * 3


@pytest.mark.asyncio
@pytest.mark.parametrize("acquisition", ["two ranges"], indirect=True)
async def test_a_sample_of_a_composite_is_named_once_nothing_is_stitched(
    acquisition, stored, rows_of, monkeypatch
):
    """Kept, with the composite's row it reads. The two streams' own rows
    stay as well."""
    before = await rows_of(stored)
    assert len(before.streams) == 3
    monkeypatch.setattr(module, "composites_scan_streams", lambda: False)

    reading = await module.read_again(stored.file)
    done = await module.reconvert(stored.file)

    for named in (reading.lost, done.lost):
        assert {one.sample.sample_item_id: one.reads for one in named} == {
            item: f"scan stream '{composite_key('+')}'"
            for item in stored.items.values()
        }
    after = await rows_of(stored)
    assert {row["stream_id"] for row in after.samples} == {stored.stream}
    assert {row["stream_id"] for row in after.streams} == {
        row["stream_id"] for row in before.streams
    }


# --- a failure ------------------------------------------------------------------


def _then_fails(function):
    """Do what ``function`` does, then fail."""
    if asyncio.iscoroutinefunction(function):

        async def broken(*args, **kwargs):
            await function(*args, **kwargs)
            raise OSError("broken on purpose")

    else:

        def broken(*args, **kwargs):
            function(*args, **kwargs)
            raise OSError("broken on purpose")

    return broken


async def _fails(*args, **kwargs):
    raise OSError("broken on purpose")


#: Each step of a conversion up to the write of its store, as the object that
#: holds it and its name. Broken once it has done what it does.
_STEPS = {
    "reading the raw file": (processor.StoredRawFile, "read_fields"),
    "the fit": (module, "fit_raw_instrument_config"),
    "recording what was there": (module._Change, "_record"),
    "the props": (m_io, "update_props"),
    "the row": (module._Change, "_write_row"),
    "the TIC": (rebuild, "_refresh_tic"),
    "the MS2 groups": (module, "write_ms2_inventory"),
    "the batch statuses": (rebuild, "_queue_rematch"),
    "the matches": (rebuild, "_remove_matches"),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("acquisition", ["ms2"], indirect=True)
@pytest.mark.parametrize("step", [*_STEPS, "the peak store"])
async def test_a_failure_before_the_store_is_written_leaves_all_as_it_was(
    acquisition,
    stored,
    rows_of,
    change_row,
    async_session_factory,
    monkeypatch,
    step,
):
    """A blank with an MS2 store takes every step there is: a function
    fitted, its MS2 store and its groups written, its samples reset."""
    await _make_blank(acquisition, stored, change_row)
    await _misread(acquisition, stored, change_row)
    # An earlier reader's MS2 store, its record and its groups: one written
    # again from the same scans would be the same
    filename = acquisition.filename
    (acquisition.path / "ms2.zarr" / "earlier").write_text("an earlier reader's")
    m_io.update_props(
        filename,
        {"ms2_store": {**m_io.read_props(filename)["ms2_store"], "reader": "earlier"}},
    )
    async with async_session_factory() as session:
        await session.execute(
            update(Ms2Group)
            .where(Ms2Group.sample_file_id == stored.file)
            .values(scan_count=999)
        )
        await session.commit()
    before = await rows_of(stored)
    assert before.groups and all(before.matches)
    # Its caches and its locks are not part of what it is
    caches = (
        "sum_signal",
        "detection.lock",
        "ms2.lock",
        "peak_timeseries.lock",
        "reconvert.lock",
    )
    files = _files_of(acquisition.path, *caches)
    assert any(name.startswith("ms2.zarr") for name in files)

    if step == "the peak store":
        # It is staged beside the old one, so a write that fails leaves that
        monkeypatch.setattr(m_io, "write_peaks", _fails)
    else:
        holder, name = _STEPS[step]
        monkeypatch.setattr(holder, name, _then_fails(getattr(holder, name)))

    with pytest.raises(OSError, match="broken on purpose"):
        await module.reconvert(stored.file)
    monkeypatch.undo()

    assert await rows_of(stored) == before
    left = _files_of(acquisition.path, *caches)
    # .props is written anew, so by what it says
    assert json.loads(left.pop(".props")) == json.loads(files.pop(".props"))
    assert left == files


@pytest.mark.asyncio
async def test_a_file_with_no_store_yet_keeps_no_decision_of_a_failed_write(
    acquisition, stored, monkeypatch
):
    """The detection keeps the decision it records for a first store, which
    a conversion that failed has not written."""
    m_io.remove_path(
        m_name.filename_to_zarr_path(acquisition.filename, "peak_timeseries")
    )
    m_io.update_props(acquisition.filename, {PER_STREAM_PROP: True})
    before = m_io.read_props(acquisition.filename)
    monkeypatch.setattr(module, "composites_scan_streams", lambda: False)
    monkeypatch.setattr(m_io, "write_peaks", _fails)

    with pytest.raises(OSError, match="broken on purpose"):
        await module.reconvert(stored.file)

    assert m_io.read_props(acquisition.filename) == before


@pytest.mark.asyncio
async def test_what_someone_else_changed_meanwhile_is_not_put_back(
    acquisition, stored, rows_of, change_row, monkeypatch
):
    """A calibration applied, and a batch set to recalibrate, between the
    steps and the failure."""
    await _misread(acquisition, stored, change_row)
    calibration = {"mode": "one-point", "par": {"calibration_factor": 1.00001}}

    async def calibrated_then_fails(*args, **kwargs):
        m_io.update_props(
            acquisition.filename,
            {"mz_calibration": calibration, "range": [41.5, 499.5]},
        )
        await change_row(SampleBatch, stored.ready, status="recalibrate")
        raise OSError("broken on purpose")

    monkeypatch.setattr(
        module, "_write_store", _steps_then(module._write_store, calibrated_then_fails)
    )
    await change_row(SampleFile, stored.file, length=5.0)

    with pytest.raises(OSError, match="broken on purpose"):
        await module.reconvert(stored.file)

    props = m_io.read_props(acquisition.filename)
    assert props["mz_calibration"] == calibration
    assert props["range"] == [41.5, 499.5]
    # What is still the conversion's own is put back
    assert props["polarity"] == "+-"
    after = await rows_of(stored)
    assert (after.file["polarity"], after.file["length"]) == ("+-", 5.0)
    assert after.statuses == {
        stored.ready: "recalibrate",
        stored.copied: "ready",
        stored.recalibrate: "recalibrate",
    }


@contextmanager
def _applying(filename: str):
    """Hold what an m/z calibration holds while it is applied
    (``BaseCalibrationHandler._guarded_apply``)."""
    with (
        m_io.zarr_write_lock(m_io.peak_detection_lock_path(filename)),
        m_io.zarr_write_lock(m_io.mz_calibration_lock_path(filename)),
    ):
        yield


_CALIBRATION = {"mode": "one-point", "par": {"calibration_factor": 1.00001}}


def _calibrate(filename: str) -> None:
    with _applying(filename):
        m_io.update_props(
            filename, {"mz_calibration": _CALIBRATION, "range": [41.5, 499.5]}
        )


#: What a reflag records of a file, whenever it does.
_REFLAGGED = {**reflag._record_of("unchanged"), "at": ANY}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("write", "written"),
    [
        (_calibrate, {"mz_calibration": _CALIBRATION, "range": [41.5, 499.5]}),
        (
            lambda filename: reflag._record(filename, "unchanged"),
            {reflag.RECORD_FIELD: _REFLAGGED},
        ),
    ],
    ids=["an m/z calibration", "a weak-peak reflag"],
)
async def test_props_written_during_the_put_back_stay(
    acquisition, stored, change_row, monkeypatch, write, written
):
    """By one that waits for the detection lock. It may not come between the
    put-back's read of the props and its write, which would lose it."""
    await _misread(acquisition, stored, change_row)
    filename = acquisition.filename
    put_back, read_props = module._Change._put_back_files, m_io.read_props
    writing = threading.Thread(target=write, args=(filename,), daemon=True)

    def read_then_written(name):
        props = read_props(name)
        if writing.ident is None:
            writing.start()
            # It is done at once, unless it has to wait for the lock
            writing.join(0.5)
        return props

    def put_back_files(self, before):
        monkeypatch.setattr(m_io, "read_props", read_then_written)
        try:
            put_back(self, before)
        finally:
            monkeypatch.setattr(m_io, "read_props", read_props)

    monkeypatch.setattr(m_io, "write_peaks", _fails)
    monkeypatch.setattr(module._Change, "_put_back_files", put_back_files)

    with pytest.raises(OSError, match="broken on purpose"):
        await module.reconvert(stored.file)
    writing.join(10)
    assert writing.ident is not None and not writing.is_alive()

    props = m_io.read_props(filename)
    assert {name: props[name] for name in written} == written
    # What is the conversion's own is put back
    assert props["polarity"] == "+-"


def _overtaking(monkeypatch, detect):
    """Have another detection of the file wait for the detection lock while a
    conversion takes its steps and then fails, and be given every chance to
    come before the rows are put back.

    :param detect: Makes the other detection, to await.
    :return: The other detection, once it is begun.
    """
    others, ended = [], threading.Event()
    make, put_back_rows = module._Change.make, module._Change._put_back_rows
    write_peaks = m_io.write_peaks

    async def other():
        try:
            await detect()
        finally:
            ended.set()

    async def make_beside_the_other(self):
        others.append(asyncio.ensure_future(other()))
        await make(self)

    async def fails_once(*args, **kwargs):
        monkeypatch.setattr(m_io, "write_peaks", write_peaks)
        raise OSError("broken on purpose")

    async def rows_put_back_late(self, before):
        # Were the lock let go already, the other would end meanwhile
        assert not await asyncio.to_thread(ended.wait, 3)
        await put_back_rows(self, before)

    monkeypatch.setattr(module._Change, "make", make_beside_the_other)
    monkeypatch.setattr(module._Change, "_put_back_rows", rows_put_back_late)
    monkeypatch.setattr(m_io, "write_peaks", fails_once)
    return others


@pytest.mark.asyncio
@pytest.mark.parametrize("acquisition", ["ms2"], indirect=True)
async def test_a_waiting_detection_begins_once_everything_is_put_back(
    acquisition, stored, rows_of, monkeypatch
):
    """It ends with its own matches, here none yet, and no old ones. Let in
    before, the old matches would come back beside the new peaks, their
    batches at ``ready``, and the old record of the MS2 store beside the new
    one."""
    filename = acquisition.filename
    earlier = {**m_io.read_props(filename)["ms2_store"], "reader": "earlier"}
    m_io.update_props(filename, {"ms2_store": earlier})
    before = await rows_of(stored)
    old_ids = set(_peak_ids(filename))
    functions = await read_instrument_functions(filename=filename)
    found = []

    async def resets():
        found.append((await rows_of(stored), m_io.read_props(filename)["ms2_store"]))
        assert await rebuild._refresh_ms2(stored.file, filename)
        await rebuild._queue_rematch(sorted(stored.items))
        await rebuild._remove_matches(list(stored.items.values()))

    others = _overtaking(
        monkeypatch, lambda: rebuild._detect_and_write(filename, functions, resets)
    )

    with pytest.raises(OSError, match="broken on purpose"):
        await module.reconvert(stored.file)
    await others[0]

    # It found the file as it was before the conversion, but for the claim,
    # which the conversion gives back last
    ((rows, record),) = found
    assert (rows.matches, rows.statuses, rows.tics, rows.groups) == (
        before.matches,
        before.statuses,
        before.tics,
        before.groups,
    )
    assert record == earlier
    after = await rows_of(stored)
    assert after.matches == [[], [], [], [], []]
    assert after.statuses == {
        stored.ready: "rematch",
        stored.copied: "rematch",
        stored.recalibrate: "recalibrate",
    }
    assert (
        m_io.read_props(filename)["ms2_store"] == acquisition.fresh.stored["ms2_store"]
    )
    assert not old_ids & set(_peak_ids(filename))


def _peak_ids(filename: str) -> list[str]:
    return m_io.load_array(filename, "peak_timeseries").peak_id.values.tolist()


@pytest.mark.asyncio
@pytest.mark.parametrize("acquisition", ["two ranges"], indirect=True)
@pytest.mark.parametrize("had_store", [True, False])
async def test_the_decision_of_a_waiting_detection_stays(
    acquisition, stored, monkeypatch, had_store
):
    """Another detection, by another decision than the file's, waits for the
    lock as the conversion fails. The record is the one its store is built
    by, whether or not the file had a store before."""
    filename = acquisition.filename
    functions = await read_instrument_functions(filename=filename)
    assert m_io.read_props(filename)[PER_STREAM_PROP] is True
    if not had_store:
        m_io.remove_path(m_name.filename_to_zarr_path(filename, "peak_timeseries"))

    others = _overtaking(
        monkeypatch,
        lambda: asyncio.to_thread(
            m_peak.compute_peaks, filename, functions, per_stream=False
        ),
    )

    with pytest.raises(OSError, match="broken on purpose"):
        await module.reconvert(stored.file)
    await others[0]

    assert m_io.read_props(filename)[PER_STREAM_PROP] is False
    assert not _is_stitched(filename)


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", [module.PEAKS, module.BLANK])
@pytest.mark.parametrize("broken", ["the last step", "the write"])
async def test_everything_is_put_back_under_the_detection_lock(
    acquisition, stored, rows_of, change_row, monkeypatch, held, outcome, broken
):
    """That of a detection, and that an empty store is written under, when
    the write fails or a step before it does."""
    if outcome == module.BLANK:
        await _make_blank(acquisition, stored, change_row)
    await _misread(acquisition, stored, change_row)
    before = await rows_of(stored)
    props = m_io.read_props(acquisition.filename)
    detection = m_io.peak_detection_lock_path(acquisition.filename)
    under_lock = []
    put_back = module._Change.put_back

    async def recorded(self, error):
        under_lock.append(detection in held)
        await put_back(self, error)
        under_lock.append(detection in held)

    def too_few(filename):
        raise InsufficientPeaksError("too few")

    monkeypatch.setattr(module, "fit_raw_instrument_config", too_few)
    monkeypatch.setattr(module._Change, "put_back", recorded)
    if broken == "the write":
        monkeypatch.setattr(m_io, "write_peaks", _fails)
    else:
        removed = _then_fails(rebuild._remove_matches)
        monkeypatch.setattr(rebuild, "_remove_matches", removed)

    with pytest.raises(OSError, match="broken on purpose"):
        await module.reconvert(stored.file)

    assert under_lock == [True, True]
    assert await rows_of(stored) == before
    assert m_io.read_props(acquisition.filename) == props


@pytest.mark.asyncio
@pytest.mark.parametrize("acquisition", ["ms2"], indirect=True)
@pytest.mark.parametrize(
    "step",
    ["_refresh_tic", "_refresh_ms2", "_queue_rematch", "_remove_matches", None],
)
async def test_a_rebuild_that_fails_puts_everything_back_too(
    acquisition, stored, rows_of, async_session_factory, monkeypatch, held, step
):
    """``rebuild_stale_peak_stores``, under the detection lock as well: a
    step broken once it has done what it does, or the write (None)."""
    filename = acquisition.filename
    (acquisition.path / "ms2.zarr" / "earlier").write_text("an earlier reader's")
    m_io.update_props(
        filename,
        {"ms2_store": {**m_io.read_props(filename)["ms2_store"], "reader": "earlier"}},
    )
    async with async_session_factory() as session:
        await session.execute(
            update(Ms2Group)
            .where(Ms2Group.sample_file_id == stored.file)
            .values(scan_count=999)
        )
        await session.commit()
    before = await rows_of(stored)
    left_out = ("sum_signal", *(f"{name}.lock" for name in _LOCKS))
    files = _files_of(acquisition.path, *left_out)
    under_lock = []
    put_back = module.PutBack.put_back

    async def recorded(self, error):
        await put_back(self, error)
        under_lock.append(m_io.peak_detection_lock_path(filename) in held)

    monkeypatch.setattr(module.PutBack, "put_back", recorded)
    if step is None:
        monkeypatch.setattr(m_io, "write_peaks", _fails)
    else:
        monkeypatch.setattr(rebuild, step, _then_fails(getattr(rebuild, step)))

    outcome = await rebuild.rebuild_all(
        [_stale(stored, filename)], rebuild._steps(False)
    )

    assert outcome.failed == [filename]
    # The run's totals leave out what was put back
    assert outcome.counts == Counter({"failed": 1})
    assert under_lock == [True]
    assert await rows_of(stored) == before
    left = _files_of(acquisition.path, *left_out)
    assert json.loads(left.pop(".props")) == json.loads(files.pop(".props"))
    assert left == files


_LOCKS = ("detection", "ms2", "peak_timeseries", "mz_calibration")


def _stale(stored, filename: str) -> dict:
    """The file as the rebuild's survey finds it."""
    return {
        "sample_file_id": stored.file,
        "filename": filename,
        "instrument": "KORBI2",
        "stored": 8,
        "reads": 7,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("acquisition", ["ms2"], indirect=True)
async def test_a_rebuild_that_works_puts_nothing_back(acquisition, stored, rows_of):
    filename = acquisition.filename

    outcome = await rebuild.rebuild_all(
        [_stale(stored, filename)], rebuild._steps(False)
    )

    assert outcome.failed == []
    assert (await rows_of(stored)).matches == [[], [], [], [], []]
    assert not list(acquisition.path.glob("*.kept"))


@pytest.mark.asyncio
@pytest.mark.parametrize("acquisition", ["ms2"], indirect=True)
async def test_an_ms2_backfill_leaves_a_file_that_is_being_converted(
    acquisition, stored, monkeypatch
):
    """And names it. The next run, after the conversion, writes what is
    missing: nothing here, as the conversion wrote the store."""
    filename = acquisition.filename
    m_ms2_store.remove_ms2_store(filename)
    started, go_on = asyncio.Event(), asyncio.Event()
    write = module._write_store

    async def held(*args):
        started.set()
        await go_on.wait()
        await write(*args)

    monkeypatch.setattr(module, "_write_store", held)
    conversion = asyncio.ensure_future(module.reconvert(stored.file))
    await started.wait()
    try:
        with captured_logs("INFO") as records:
            _, written = await backfill.backfill("run", pause=0)
        assert not (acquisition.path / "ms2.zarr").exists()
        assert not m_io.read_props(filename)["ms2_store"]
    finally:
        go_on.set()
        await conversion

    assert written == {"claimed": 1}
    assert any(f"{filename}: left, as it is" in r["message"] for r in records)
    assert (acquisition.path / "ms2.zarr").exists()
    _, written = await backfill.backfill("run", pause=0)
    assert written == {}


@pytest.mark.asyncio
async def test_a_batch_that_was_processing_is_left_to_rematch(
    acquisition, stored, rows_of, change_row, monkeypatch
):
    """Put back, a batch whose run has ended since would stay locked: a run
    releases it only over ``processing``, and nothing else would."""
    await change_row(SampleBatch, stored.ready, status="processing")

    async def run_ends_then_fails():
        await update_sample_batch_status(
            sample_batch_ids=[stored.ready], status="ready", only_over=["processing"]
        )
        raise OSError("broken on purpose")

    monkeypatch.setattr(
        module, "_write_store", _steps_then(module._write_store, run_ends_then_fails)
    )

    with pytest.raises(OSError, match="broken on purpose"):
        await module.reconvert(stored.file)

    after = await rows_of(stored)
    assert after.statuses == {
        stored.ready: "rematch",
        stored.copied: "ready",
        stored.recalibrate: "recalibrate",
    }
    assert all(len(level) == 3 for level in after.matches)


def _steps_then(write_store, then):
    """The steps before the write, and ``then`` in place of the write."""

    async def stand_in(filename, outcome, functions, before_write, on_failure):
        assert write_store is not None
        try:
            await before_write()
            await then()
        except Exception as error:
            await on_failure(error)
            raise

    return stand_in


@pytest.mark.asyncio
async def test_a_row_changed_by_someone_else_meanwhile_stays(
    acquisition, stored, rows_of, change_row, monkeypatch
):
    await _misread(acquisition, stored, change_row)

    async def changed_then_fails():
        await change_row(SampleFile, stored.file, range=[41.5, 499.5])
        raise OSError("broken on purpose")

    monkeypatch.setattr(
        module, "_write_store", _steps_then(module._write_store, changed_then_fails)
    )

    with pytest.raises(OSError, match="broken on purpose"):
        await module.reconvert(stored.file)

    after = (await rows_of(stored)).file
    assert after["range"] == [41.5, 499.5]
    assert after["polarity"] == "+-"


@pytest.mark.asyncio
async def test_a_step_not_begun_is_not_put_back(
    acquisition, stored, rows_of, change_row, async_session_factory, monkeypatch
):
    """A batch someone sets to rematch, matches a rematch removes, and an MS2
    store a backfill records, while a conversion fails before it came to any
    of them, are theirs."""

    async def others_then_fails(*args, **kwargs):
        m_io.update_props(acquisition.filename, {"ms2_store": {"by": "a backfill"}})
        await change_row(SampleBatch, stored.ready, status="rematch")
        await change_row(SampleItem, stored.items[stored.copied], tic=9.0)
        async with async_session_factory() as session:
            await session.execute(
                delete(MatchIsotope).where(
                    MatchIsotope.sample_item_id == stored.items[stored.ready]
                )
            )
            await session.commit()
        raise OSError("broken on purpose")

    monkeypatch.setattr(module._Change, "_write_row", others_then_fails)

    with pytest.raises(OSError, match="broken on purpose"):
        await module.reconvert(stored.file)

    after = await rows_of(stored)
    assert after.statuses[stored.ready] == "rematch"
    assert after.tics[stored.items[stored.copied]] == 9.0
    assert len(after.matches[0]) == 2
    props = m_io.read_props(acquisition.filename)
    assert props["ms2_store"] == {"by": "a backfill"}


@pytest.mark.asyncio
async def test_matches_are_put_back_under_their_locks(
    acquisition, stored, rows_of, monkeypatch
):
    """The locks every writer of a batch's matches takes first."""
    locked = []
    acquire = module.acquire_match_write_locks

    async def recorded(session, item_ids):
        locked.append(set(item_ids))
        await acquire(session, item_ids)

    monkeypatch.setattr(module, "acquire_match_write_locks", recorded)
    monkeypatch.setattr(m_io, "write_peaks", _fails)

    with pytest.raises(OSError, match="broken on purpose"):
        await module.reconvert(stored.file)

    assert locked == [set(stored.items.values())]
    assert all(len(level) == 3 for level in (await rows_of(stored)).matches)


@pytest.mark.asyncio
@pytest.mark.parametrize("broken", ["files", "rows"])
async def test_a_failure_that_cannot_be_put_back_says_so(
    acquisition, stored, rows_of, change_row, monkeypatch, broken
):
    """And what can be is: each half is tried whatever the other did."""
    await _misread(acquisition, stored, change_row)
    before = await rows_of(stored)
    props = m_io.read_props(acquisition.filename)

    def files_fail(self, before):
        raise OSError("no space left")

    async def rows_fail(self, before):
        raise OSError("no database")

    monkeypatch.setattr(m_io, "write_peaks", _fails)
    monkeypatch.setattr(
        module._Change,
        f"_put_back_{broken}",
        {"files": files_fail, "rows": rows_fail}[broken],
    )

    with pytest.raises(module.NotPutBack, match=f"put back: its {broken}") as raised:
        await module.reconvert(stored.file)

    assert isinstance(raised.value.__cause__, OSError)
    assert "broken on purpose" in str(raised.value)
    assert (await rows_of(stored) == before) is (broken == "files")
    assert (m_io.read_props(acquisition.filename) == props) is (broken == "rows")


@pytest.mark.asyncio
async def test_a_failure_after_the_store_is_written_says_so(
    acquisition, stored, rows_of, change_row, monkeypatch
):
    """Nothing is put back then: the rows go with the new store."""
    await _misread(acquisition, stored, change_row)
    monkeypatch.setattr(module, "sync_stream_rows", _fails)

    with pytest.raises(module.NotFollowed, match="peak store is written"):
        await module.reconvert(stored.file)

    after = await rows_of(stored)
    assert after.file["polarity"] == "+"
    assert after.matches == [[], [], [], [], []]


@pytest.mark.asyncio
async def test_the_peak_store_is_written_after_every_reset(
    acquisition, stored, rows_of, monkeypatch
):
    """So that a process that dies partway leaves a file that can be
    converted again from the start."""
    seen = []
    write_peaks = m_io.write_peaks
    loop = asyncio.get_running_loop()

    async def recorded(*args, **kwargs):
        # On the detection's own loop; the database is on the test's
        rows = asyncio.run_coroutine_threadsafe(rows_of(stored), loop)
        seen.append(await asyncio.wrap_future(rows))
        await write_peaks(*args, **kwargs)

    monkeypatch.setattr(m_io, "write_peaks", recorded)

    await module.reconvert(stored.file)

    ((rows),) = seen
    assert rows.matches == [[], [], [], [], []]
    assert rows.statuses[stored.ready] == rows.statuses[stored.copied] == "rematch"
    assert all(tic != 1.0 for tic in rows.tics.values())


@pytest.mark.asyncio
async def test_a_cancelled_conversion_runs_to_its_end(
    acquisition, stored, rows_of, change_row, monkeypatch
):
    """Its detection is in a thread that nothing stops."""
    await _misread(acquisition, stored, change_row)
    started = asyncio.Event()
    write = module._write_store

    async def announced(*args):
        started.set()
        await write(*args)

    monkeypatch.setattr(module, "_write_store", announced)

    conversion = asyncio.ensure_future(module.reconvert(stored.file))
    await started.wait()
    conversion.cancel()
    with pytest.raises(asyncio.CancelledError):
        await conversion

    after = await rows_of(stored)
    assert after.file["polarity"] == "+"
    assert MISREAD_KEY not in {row["stream_key"] for row in after.streams}
    _assert_same_peaks(_peaks(acquisition.filename), acquisition.fresh.peaks)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "level", "ended"),
    [
        (None, "INFO", "ran to its end"),
        (OSError("a cause"), "ERROR", "and left the file as it was: a cause"),
        (module.NotPutBack("a cause"), "ERROR", "and has to be run again: a cause"),
        (module.NotFollowed("a cause"), "ERROR", "and has to be run again: a cause"),
    ],
)
async def test_the_log_names_the_file_of_a_cancelled_conversion(
    monkeypatch, error, level, ended
):
    """Its caller reports nothing of it. Named when it is cancelled too, for
    an operator who does not wait."""
    started, go_on = asyncio.Event(), asyncio.Event()

    async def converted(sample_file_id):
        started.set()
        await go_on.wait()
        if error is not None:
            raise error

    monkeypatch.setattr(module, "_reconvert", converted)

    with captured_logs("INFO") as records:
        conversion = asyncio.ensure_future(module.reconvert("the-file-id"))
        await started.wait()
        conversion.cancel()
        go_on.set()
        with pytest.raises(asyncio.CancelledError):
            await conversion

    named = [one for one in records if "file the-file-id" in one["message"]]
    assert [one["level"].name for one in named] == ["INFO", level]
    waiting, end = [one["message"] for one in named]
    assert "waiting for its end" in waiting
    assert end.endswith(ended)


@pytest.mark.asyncio
async def test_a_file_is_converted_once_at_a_time(
    acquisition, stored, rows_of, monkeypatch
):
    """A second conversion is refused until the first is done. It would
    record the first one's changes as what was there, and the first could put
    back over its own. The first holds the file's claim, which refuses the
    second before its lock does (the lock is the next test's)."""
    started, go_on = asyncio.Event(), asyncio.Event()
    write = module._write_store

    async def held(*args):
        assert not started.is_set(), "a second conversion was let in"
        started.set()
        await go_on.wait()
        await write(*args)

    monkeypatch.setattr(module, "_write_store", held)
    first = asyncio.ensure_future(module.reconvert(stored.file))
    await started.wait()
    try:
        before = await rows_of(stored)
        with pytest.raises(module.NotConvertible, match=module.BUSY):
            await module.reconvert(stored.file)
        assert await rows_of(stored) == before
    finally:
        go_on.set()
        await first

    # And the file can be converted again after it
    monkeypatch.setattr(module, "_write_store", write)
    await module.reconvert(stored.file)


@pytest.mark.parametrize("is_free", [True, False])
def test_a_conversion_holds_the_file_from_other_processes_too(
    acquisition, monkeypatch, is_free
):
    """A lock of this process's threads says nothing to another process."""
    calls = []
    lock = SimpleNamespace(
        acquire=lambda blocking: calls.append(f"acquire {blocking}") or is_free,
        release=lambda: calls.append("release"),
    )
    monkeypatch.setattr(m_io, "get_zarr_process_lock", lambda path: lock)

    for _ in range(2):  # let go of either way, so a second try meets the same
        calls.clear()
        if is_free:
            with module._only_conversion(acquisition.filename):
                calls.append("converted")
            assert calls == ["acquire False", "converted", "release"]
        else:
            with (
                pytest.raises(module.NotConvertible, match="already"),
                module._only_conversion(acquisition.filename),
            ):
                pytest.fail("a second conversion was let in")
            assert calls == ["acquire False"]


# --- the file's processing claim ----------------------------------------------

#: A time long enough ago that a run in progress since would be stalled.
_LONG_AGO = datetime(2025, 1, 1, tzinfo=timezone.utc)

#: What the Raw files view shows of a file, as its status columns.
_STATUS = ("processing_status", "processing_detail", "processing_updated_utc")


def _status_of(rows: SimpleNamespace) -> tuple:
    return tuple(rows.file[name] for name in _STATUS)


@pytest.fixture
def emitted(monkeypatch):
    """The rows of files sent to their viewers, by the claim and its release."""
    records = []

    async def emit(**kwargs):
        records.append(kwargs["record"])

    monkeypatch.setattr(process_status, "emit_record_updated", emit)
    return records


async def _set_status(change_row, stored, status, updated=None) -> None:
    await change_row(
        SampleFile,
        stored.file,
        processing_status=status,
        processing_detail=None if status is None else f"The run said {status}.",
        processing_updated_utc=updated or datetime.now(timezone.utc),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["queued", "bound", "calibrated", "converted"])
async def test_a_file_whose_run_is_queued_or_going_is_refused(
    acquisition, stored, rows_of, change_row, status
):
    """Its row, samples, matches and stores are untouched, and a dry run
    names it as refused too."""
    await _set_status(change_row, stored, status)
    before = await rows_of(stored)
    files = _files_of(acquisition.path)

    with pytest.raises(module.NotConvertible, match=module.BUSY):
        await module.reconvert(stored.file)
    with captured_logs("INFO") as records:
        outcome = await script.convert_all([stored.file], module.read_again, None)

    assert await rows_of(stored) == before
    assert _files_of(acquisition.path) == files
    assert outcome.refused == [stored.file]
    assert any(
        f"{stored.file}: refused: {module.BUSY}" in record["message"]
        for record in records
    )


@pytest.mark.asyncio
async def test_a_file_claimed_after_it_was_read_is_refused(
    acquisition, stored, rows_of, monkeypatch
):
    """The read only says what the claim will likely say: the claim decides."""
    read_again = module.read_again

    async def claimed_meanwhile(sample_file_id):
        reading = await read_again(sample_file_id)
        assert await claim_for_processing([sample_file_id], "Queued for processing.")
        return reading

    monkeypatch.setattr(module, "read_again", claimed_meanwhile)

    async def converted(*args):
        pytest.fail("a file it could not claim was converted")

    monkeypatch.setattr(module, "_convert", converted)

    with pytest.raises(module.NotConvertible, match=module.BUSY):
        await module.reconvert(stored.file)

    # The other claim stands
    after = await rows_of(stored)
    assert after.file["processing_status"] == "queued"
    assert after.file["processing_detail"] == "Queued for processing."


@pytest.mark.asyncio
async def test_a_run_stalled_for_a_day_does_not_hold_the_file(
    acquisition, stored, rows_of, change_row
):
    """As it holds no Re-process back; and its status is put back as it was."""
    await _set_status(change_row, stored, "bound", _LONG_AGO)
    before = await rows_of(stored)

    await module.reconvert(stored.file)

    assert _status_of(await rows_of(stored)) == _status_of(before)


@pytest.mark.asyncio
async def test_a_conversion_holds_the_file_s_claim_until_it_ends(
    acquisition, stored, rows_of, monkeypatch, emitted
):
    """So that a Re-process, or a run of the pipeline, does not start on it."""
    seen = []
    write = module._write_store

    async def meanwhile(*args):
        seen.append(
            (
                _status_of(await rows_of(stored)),
                await claim_for_processing([stored.file], "Queued for processing."),
            )
        )
        await write(*args)

    monkeypatch.setattr(module, "_write_store", meanwhile)

    await module.reconvert(stored.file)

    (((status, detail, _when), claimed),) = seen
    assert (status, detail, claimed) == ("queued", module.CLAIM_DETAIL, [])
    # Its viewers saw it queued, then as it was
    assert [record["processing_status"] for record in emitted] == ["queued", None]
    assert emitted[-1]["sample_file_id"] == stored.file


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status", ["done", "needs_chemistry", "calibration_failed", None]
)
@pytest.mark.parametrize("fails", [False, True])
async def test_the_file_gets_back_the_status_it_had(
    acquisition, stored, rows_of, change_row, monkeypatch, emitted, status, fails
):
    """A conversion ends no processing: a done file stays done, and one parked
    for a chemistry stays parked, whether it worked or failed and was put
    back."""
    await _set_status(change_row, stored, status, _NOW)
    before = await rows_of(stored)
    if fails:
        monkeypatch.setattr(m_io, "write_peaks", _fails)

    if fails:
        with pytest.raises(OSError, match="broken on purpose"):
            await module.reconvert(stored.file)
    else:
        await module.reconvert(stored.file)

    assert _status_of(await rows_of(stored)) == _status_of(before)
    assert tuple(emitted[-1][name] for name in _STATUS) == _status_of(before)


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [module.NotPutBack, module.NotFollowed])
async def test_a_conversion_not_left_as_it_was_gives_the_status_back_too(
    acquisition, stored, rows_of, change_row, monkeypatch, error
):
    await _set_status(change_row, stored, "done", _NOW)
    before = await rows_of(stored)
    if error is module.NotPutBack:
        monkeypatch.setattr(m_io, "write_peaks", _fails)
        monkeypatch.setattr(module._Change, "_put_back_rows", _fails)
    else:
        monkeypatch.setattr(module, "sync_stream_rows", _fails)

    with pytest.raises(error):
        await module.reconvert(stored.file)

    assert _status_of(await rows_of(stored)) == _status_of(before)


@pytest.mark.asyncio
async def test_a_status_set_meanwhile_is_not_put_back_over(
    acquisition, stored, rows_of, change_row, monkeypatch
):
    """A restart that marked the file failed, say, or a run that took a
    stalled claim over."""
    await _set_status(change_row, stored, "done", _NOW)
    write = module._write_store
    later = datetime.now(timezone.utc)

    async def failed_meanwhile(*args):
        await change_row(
            SampleFile,
            stored.file,
            processing_status="failed",
            processing_detail="Interrupted.",
            processing_updated_utc=later,
        )
        await write(*args)

    monkeypatch.setattr(module, "_write_store", failed_meanwhile)

    with captured_logs("INFO") as records:
        await module.reconvert(stored.file)

    assert _status_of(await rows_of(stored)) == ("failed", "Interrupted.", later)
    assert any("was not put back" in record["message"] for record in records)


@pytest.mark.asyncio
async def test_a_claim_taken_over_is_not_released(stored, rows_of):
    """The release matches the claim by its detail and its time, not only
    by the queued status a later claim writes as well."""
    claim = await process_status.claim_keeping_status(stored.file, "One step.")
    assert claim is not None
    taken_over = replace(claim, claimed_utc=claim.claimed_utc - timedelta(seconds=1))
    other_detail = replace(claim, claim_detail="Another step.")

    assert await process_status.release_claim(taken_over) is False
    assert await process_status.release_claim(other_detail) is False
    held = _status_of(await rows_of(stored))
    assert held[:2] == ("queued", "One step.")

    assert await process_status.release_claim(claim) is True
    assert _status_of(await rows_of(stored)) == (None, None, None)
    # Once released, it is not the row's to release again
    assert await process_status.release_claim(claim) is False


@pytest.mark.asyncio
async def test_a_claim_whose_status_was_changed_is_not_released(
    stored, rows_of, change_row
):
    """By its status alone, its detail and time left as the claim wrote them."""
    claim = await process_status.claim_keeping_status(stored.file, "One step.")
    await change_row(SampleFile, stored.file, processing_status="failed")

    assert await process_status.release_claim(claim) is False
    assert (await rows_of(stored)).file["processing_status"] == "failed"


@pytest.mark.asyncio
async def test_a_conversion_cancelled_once_gives_the_claim_back_at_its_end(
    acquisition, stored, rows_of, monkeypatch
):
    """A first cancel waits for the conversion, which then puts the status
    back as one that was not cancelled does."""
    before = await rows_of(stored)
    started = asyncio.Event()
    write = module._write_store

    async def announced(*args):
        started.set()
        await write(*args)

    monkeypatch.setattr(module, "_write_store", announced)

    conversion = asyncio.ensure_future(module.reconvert(stored.file))
    await started.wait()
    conversion.cancel()
    with pytest.raises(asyncio.CancelledError):
        await conversion

    assert _status_of(await rows_of(stored)) == _status_of(before)


@pytest.mark.asyncio
async def test_a_conversion_cancelled_itself_keeps_the_claim(
    acquisition, stored, rows_of, monkeypatch
):
    """As a second SIGINT cancels it: its detection may still be writing in
    its thread, so the file stays queued, as a killed run leaves it."""
    started = asyncio.Event()

    async def going(reading):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(module, "_convert", going)

    conversion = asyncio.ensure_future(module._reconvert(stored.file))
    await started.wait()
    conversion.cancel()
    with pytest.raises(asyncio.CancelledError):
        await conversion

    after = await rows_of(stored)
    assert after.file["processing_status"] == "queued"
    assert after.file["processing_detail"] == module.CLAIM_DETAIL


@pytest.mark.asyncio
async def test_a_release_that_cannot_be_written_fails_no_conversion(
    acquisition, stored, rows_of, monkeypatch
):
    """The conversion did its work; the file stays queued, for the next
    start of the backend or a claim a day later."""

    def broken_session():
        raise OSError("no database")

    async def release(claim):
        with patch.object(process_status, "async_session", broken_session):
            return await release_claim(claim)

    release_claim = process_status.release_claim
    monkeypatch.setattr(module, "release_claim", release)

    with captured_logs("INFO") as records:
        done = await module.reconvert(stored.file)

    assert done.outcome == module.PEAKS
    assert (await rows_of(stored)).file["processing_status"] == "queued"
    assert any("it stays queued" in record["message"] for record in records)


@pytest.mark.asyncio
async def test_an_unknown_file_cannot_be_claimed(stored):
    assert await process_status.claim_keeping_status("nosuchfile", "A step.") is None


# --- a dry run, and the files refused ------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("acquisition", ["profile", "ms2"], indirect=True)
async def test_a_dry_run_writes_nothing(
    acquisition, stored, rows_of, change_row, monkeypatch
):
    """Not a byte of the file's directory, caches and locks included."""
    await _misread(acquisition, stored, change_row)
    before = await rows_of(stored)
    files = _files_of(acquisition.path)

    async def configured():
        """The test's database is in place."""

    monkeypatch.setattr(script, "configure_database_engine", configured)
    monkeypatch.setenv("SAMPLE_FILE_IDS", stored.file)
    monkeypatch.delenv("BLANK_CENTROID", raising=False)
    monkeypatch.delenv("RECONVERT_LIMIT", raising=False)
    monkeypatch.setenv("DRY_RUN", "1")

    await script.run()

    assert await rows_of(stored) == before
    assert _files_of(acquisition.path) == files

    # The same without DRY_RUN converts it
    monkeypatch.delenv("DRY_RUN")
    await script.run()
    assert (await rows_of(stored)).file["polarity"] == "+"


@pytest.mark.asyncio
async def test_a_file_that_is_not_a_raw_orbitrap_file_is_refused(
    acquisition, stored, change_row
):
    await change_row(SampleFile, stored.file, instrument_type="tof")

    with pytest.raises(module.NotConvertible, match="not a raw Orbitrap file"):
        await module.reconvert(stored.file)


@pytest.mark.asyncio
async def test_a_file_whose_raw_file_is_missing_is_refused(acquisition, stored):
    (acquisition.path / "data.raw").unlink()

    with pytest.raises(module.NotConvertible, match="not in the filestore"):
        await module.reconvert(stored.file)


@pytest.mark.asyncio
async def test_a_file_whose_raw_file_is_another_is_refused(
    acquisition, stored, rows_of, change_row
):
    await change_row(SampleFile, stored.file, sha256="0" * 64)
    before = await rows_of(stored)
    files = _files_of(acquisition.path)

    with pytest.raises(module.NotConvertible, match="does not match the SHA-256"):
        await module.reconvert(stored.file)

    assert await rows_of(stored) == before
    assert _files_of(acquisition.path) == files


@pytest.mark.asyncio
async def test_a_file_with_no_stored_hash_is_not_checked(
    acquisition, stored, change_row
):
    assert (await module.read_again(stored.file)).hash_checked is True
    await change_row(SampleFile, stored.file, sha256=None)

    assert (await module.read_again(stored.file)).hash_checked is False


@pytest.mark.asyncio
async def test_an_unknown_file_is_refused(stored):
    with pytest.raises(module.NotConvertible, match="no file has this id"):
        await module.read_again("nosuchfile")


@pytest.mark.asyncio
async def test_a_file_whose_census_cannot_be_read_keeps_the_one_it_has(
    acquisition, stored, monkeypatch
):
    """The converter reads no census where its reader fails, and stores the
    file without one. Converted again, the file would lose the one it has."""

    def broken(handle):
        raise OSError("no streams today")

    monkeypatch.setattr(processor, "scan_streams", broken)
    before = _files_of(acquisition.path)

    with pytest.raises(module.UnreadableCensus):
        await module.reconvert(stored.file)

    assert _files_of(acquisition.path) == before


@pytest.mark.asyncio
async def test_every_orbitrap_file_is_looked_at_newest_first(
    stored, change_row, async_session_factory
):
    tof, older = gen_id(), gen_id()
    async with async_session_factory() as session:
        for file_id, kind, when in (
            (tof, "tof", _NOW),
            (older, "orbi", _NOW.replace(year=2020)),
        ):
            session.add(
                SampleFile(
                    sample_file_id=file_id,
                    filename=f"{file_id}.raw",
                    instrument="KORBI2",
                    instrument_type=kind,
                    datetime=when.replace(tzinfo=None),
                    datetime_utc=when,
                    length=1.0,
                    range=[1.0, 2.0],
                    polarity="+",
                )
            )
        await session.commit()
    try:
        listed = [file_id for file_id, _ in await script._orbitrap_files()]
    finally:
        async with async_session_factory() as session:
            await session.execute(
                delete(SampleFile).where(SampleFile.sample_file_id.in_([tof, older]))
            )
            await session.commit()

    assert tof not in listed
    assert listed.index(stored.file) < listed.index(older)
