"""Integration tests: the file a TOF file borrows its peak width and shape from
(MAS-1667).

Against a real database: which files the lookup finds
(``instrument_configs.lender.find_lender``) - the instrument, the polarity,
TOF, a sample in a mode with a calibration collection, a function fitted on
the file's own spectrum, the window, centre to centre - what the converter's
route answers, and what a borrowed function's row stores: where it came
from, in a copy that outlives the lender's row. The choice between a file's
own function and the lender's is the unit tests'
(``unit/api/instrument_configs/test_borrow.py``).
"""

from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy import select

from mascope_backend.api.new.instrument_configs.lender import find_lender
from mascope_backend.db import (
    Dataset,
    InstrumentFunction,
    IonizationMechanism,
    IonizationMode,
    SampleBatch,
    SampleFile,
    SampleItem,
    TargetCollection,
    Workspace,
)
from mascope_backend.db.id import gen_id


#: The asking file's start; it runs two minutes, so its centre is a minute on.
_T0 = datetime(2026, 11, 3, 12, 0, tzinfo=timezone.utc)
_LENGTH = 120.0
_PEAKSHAPE = {"x": [-1.0, 0.0, 1.0], "y": [0.2, 1.0, 0.2]}


def _centre_start(minutes: float) -> datetime:
    """The start of a two-minute file whose centre is ``minutes`` from the
    asking file's centre."""
    return _T0 + timedelta(minutes=minutes)


@pytest_asyncio.fixture
async def instrument(async_session_factory):
    """A multi-mode TOF: a file in a mode with calibrants 8 minutes before the
    asking file and one 10 minutes after it, and nearer than both, files no
    lookup lends from - one in a mode without calibrants, one with no sample,
    one whose function was borrowed itself, one with no function (a blank),
    a positive one, an Orbitrap one, another instrument's - and one in a mode
    with calibrants 31 minutes before it."""
    name = f"Lend{gen_id(6)}"
    other = f"Lendother{gen_id(6)}"
    now = datetime.now(timezone.utc)
    ids = {"workspace": gen_id(), "dataset": gen_id(), "batch": gen_id()}
    files: dict[str, dict] = {}
    async with async_session_factory() as session:
        session.add(
            Workspace(
                workspace_id=ids["workspace"],
                workspace_name=f"Lender WS {ids['workspace']}",
                workspace_description="Lender test workspace",
                workspace_status="active",
                workspace_utc_created=now,
                workspace_utc_modified=now,
            )
        )
        session.add(
            Dataset(
                dataset_id=ids["dataset"],
                workspace_id=ids["workspace"],
                dataset_name=f"Lender DS {ids['dataset']}",
                dataset_description="Lender test dataset",
                dataset_type="ACQUISITION",
                dataset_utc_created=now,
            )
        )
        session.add(
            SampleBatch(
                sample_batch_id=ids["batch"],
                dataset_id=ids["dataset"],
                sample_batch_name="Lender batch",
                sample_batch_utc_created=now,
            )
        )
        collection, mechanism = gen_id(), gen_id()
        session.add(
            TargetCollection(
                target_collection_id=collection,
                target_collection_name=f"Calibrants {collection}",
                workspace_id=ids["workspace"],
            )
        )
        session.add(
            IonizationMechanism(
                ionization_mechanism_id=mechanism,
                ionization_mechanism_polarity="-",
                ionization_mechanism=f"[M+NO3]- {mechanism}",
            )
        )
        modes = {"calibrated": gen_id(), "ambient": gen_id()}
        for key, mode_id in modes.items():
            session.add(
                IonizationMode(
                    ionization_mode_id=mode_id,
                    ionization_mode_name=f"Lender {key} {mode_id}",
                    ionization_mode_polarity="-",
                    ionization_mechanism_ids=[mechanism],
                    calibration_collection_id=(
                        collection if key == "calibrated" else None
                    ),
                )
            )
        await session.flush()

        def add(
            key,
            minutes,
            mode="calibrated",
            polarity="-",
            kind="tof",
            instrument_name=name,
            function=True,
            borrowed_from=None,
            resolution_function=None,
        ):
            sample_file_id = gen_id(16)
            function_id = gen_id(32) if function else None
            start = _centre_start(minutes)
            if function:
                session.add(
                    InstrumentFunction(
                        instrument_function_id=function_id,
                        instrument=instrument_name,
                        method_file="",
                        datetime_utc=start,
                        peakshape=_PEAKSHAPE,
                        resolution_function=resolution_function
                        or [1e-4, 0.02 + minutes * 1e-5],
                        borrowed_from=borrowed_from,
                    )
                )
            session.add(
                SampleFile(
                    sample_file_id=sample_file_id,
                    instrument_function_id=function_id,
                    filename=f"{instrument_name}_{start:%Y.%m.%d-%Hh%Mm%Ss}_{key}",
                    instrument=instrument_name,
                    instrument_type=kind,
                    datetime=start.replace(tzinfo=None),
                    datetime_utc=start,
                    length=_LENGTH,
                    range=[10.0, 600.0],
                    polarity=polarity,
                )
            )
            if mode is not None:
                session.add(
                    SampleItem(
                        sample_item_id=gen_id(),
                        sample_batch_id=ids["batch"],
                        sample_file_id=sample_file_id,
                        ionization_mode_id=modes[mode],
                        sample_item_name=key,
                        sample_item_type="ANALYSIS",
                        sample_item_attributes={},
                        polarity=polarity,
                        tic=1.0,
                        t0=0.0,
                        t1=_LENGTH,
                        sample_item_utc_created=now,
                    )
                )
            files[key] = {"id": sample_file_id, "function_id": function_id}

        add("reagent", -8)
        add("after", 10)
        add("ambient", -1, mode="ambient")
        add("no_sample", -1, mode=None)
        add(
            "borrowed",
            -1,
            borrowed_from={"sample_file_id": "x", "reason": "own_fit_failed"},
        )
        add("blank", -1, function=False)
        add("positive", -1, polarity="+")
        add("orbi", -1, kind="orbi")
        add("other", -1, instrument_name=other)
        add("too_far", -31)
        # Nearer than any, in the calibrated mode, but its row holds an
        # Orbitrap's one coefficient: not a TOF's function to lend
        add("unlendable", -0.5, resolution_function=[3.0e5])
        await session.commit()
    return {"name": name, "files": files}


async def _lender(instrument, minutes=0.0, **kwargs):
    return await find_lender(
        instrument["name"], "-", _centre_start(minutes), _LENGTH, **kwargs
    )


@pytest.mark.asyncio
async def test_the_nearest_file_of_a_mode_with_calibrants_lends(instrument):
    """The reagent-mode file 8 minutes before, not the one 10 after, and none
    of the nearer files: another mode's, one with no sample, one borrowed
    itself, a blank, another polarity's, an Orbitrap's, another
    instrument's, nor one whose row holds no TOF function."""
    lender = await _lender(instrument)

    files = instrument["files"]
    assert lender is not None
    assert lender.sample_file_id == files["reagent"]["id"]
    assert lender.instrument_function_id == files["reagent"]["function_id"]
    assert lender.gap_s == pytest.approx(-480.0)
    assert lender.peakshape == _PEAKSHAPE
    assert lender.resolution_function == pytest.approx([1e-4, 0.02 - 8e-5])


@pytest.mark.asyncio
async def test_a_naive_start_is_read_as_utc(instrument):
    lender = await find_lender(
        instrument["name"], "-", _T0.replace(tzinfo=None), _LENGTH
    )

    assert lender.sample_file_id == instrument["files"]["reagent"]["id"]


@pytest.mark.asyncio
async def test_the_file_itself_is_left_out_by_its_id(instrument):
    """A caller over stored files leaves the file out: the next nearest lends."""
    files = instrument["files"]

    lender = await _lender(instrument, exclude_sample_file_id=files["reagent"]["id"])

    assert lender.sample_file_id == files["after"]["id"]
    assert lender.gap_s == pytest.approx(600.0)


@pytest.mark.asyncio
async def test_a_file_31_minutes_away_does_not_lend(instrument):
    """Centre to centre: 29 minutes from the file 31 before the asking one
    finds it, 31 minutes from it does not, and nothing else is that near."""
    files = instrument["files"]

    assert (await _lender(instrument, -60)).sample_file_id == files["too_far"]["id"]
    assert await _lender(instrument, -62) is None


@pytest.mark.asyncio
async def test_a_polarity_borrows_from_its_own_files_alone(instrument):
    """The positive file, a minute away, lends to a positive file and to no
    negative one (the first test); a file of both polarities has no lender."""
    files = instrument["files"]

    positive = await find_lender(instrument["name"], "+", _T0, _LENGTH)

    assert positive.sample_file_id == files["positive"]["id"]
    assert await find_lender(instrument["name"], "+-", _T0, _LENGTH) is None


@pytest.mark.asyncio
async def test_the_route_answers_the_lender_and_none(editor_client, instrument):
    params = {
        "instrument": instrument["name"],
        "polarity": "-",
        "datetime_utc": _T0.isoformat(),
        "length": _LENGTH,
    }

    found = await editor_client.get("/api/instrument_configs/lender", params=params)
    alone = await editor_client.get(
        "/api/instrument_configs/lender",
        params={**params, "datetime_utc": (_T0 - timedelta(hours=3)).isoformat()},
    )

    assert found.status_code == 200, found.text
    data = found.json()["data"]
    assert data["sample_file_id"] == instrument["files"]["reagent"]["id"]
    assert data["gap_s"] == pytest.approx(-480.0)
    assert data["peakshape"] == _PEAKSHAPE
    assert alone.status_code == 200, alone.text
    assert alone.json()["data"] is None


@pytest.mark.asyncio
async def test_a_borrowed_row_says_where_it_came_from_and_outlives_the_lender(
    editor_client, admin_client, async_session_factory, instrument
):
    """The converter stores the borrowed function as a row of the file's own
    that names its lender. Deleting the lender's row leaves it whole, and it
    is never lent on; a row posted without the field stores SQL NULL, which
    the lookup takes for a fit of the file's own."""
    files = instrument["files"]
    borrowed_from = {
        "sample_file_id": files["reagent"]["id"],
        "filename": "the lender",
        "instrument_function_id": files["reagent"]["function_id"],
        "gap_s": -480.0,
        "reason": "width_differs",
        "width_ratio": 1.5,
    }
    body = {
        "instrument": instrument["name"],
        "datetime_utc": _centre_start(-0.5).isoformat(),
        "peakshape": _PEAKSHAPE,
        "resolution_function": [1e-4, 0.02],
        "method_file": "",
    }

    borrowed = await editor_client.post(
        "/api/instrument_configs", json={**body, "borrowed_from": borrowed_from}
    )
    own = await editor_client.post(
        "/api/instrument_configs", json={**body, "borrowed_from": None}
    )
    assert borrowed.status_code == 201, borrowed.text
    assert own.status_code == 201, own.text
    borrowed_id = borrowed.json()["data"]["instrument_function_id"]
    own_id = own.json()["data"]["instrument_function_id"]
    assert borrowed.json()["data"]["borrowed_from"] == borrowed_from

    # Two files half a minute before the asking one, in the calibrated mode:
    # the one with the borrowed row never lends, the one with its own does.
    async with async_session_factory() as session:
        reagent = await session.get(SampleFile, files["reagent"]["id"])
        item = (
            await session.scalars(
                select(SampleItem).where(
                    SampleItem.sample_file_id == reagent.sample_file_id
                )
            )
        ).one()
        for key, function_id in (("borrower", borrowed_id), ("own", own_id)):
            sample_file_id = gen_id(16)
            start = _centre_start(-0.5 if key == "own" else -0.25)
            session.add(
                SampleFile(
                    sample_file_id=sample_file_id,
                    instrument_function_id=function_id,
                    filename=f"{instrument['name']}_{key}_{sample_file_id}",
                    instrument=instrument["name"],
                    instrument_type="tof",
                    datetime=start.replace(tzinfo=None),
                    datetime_utc=start,
                    length=_LENGTH,
                    range=[10.0, 600.0],
                    polarity="-",
                )
            )
            await session.flush()
            session.add(
                SampleItem(
                    sample_item_id=gen_id(),
                    sample_batch_id=item.sample_batch_id,
                    sample_file_id=sample_file_id,
                    ionization_mode_id=item.ionization_mode_id,
                    sample_item_name=key,
                    sample_item_type="ANALYSIS",
                    sample_item_attributes={},
                    polarity="-",
                    tic=1.0,
                    t0=0.0,
                    t1=_LENGTH,
                    sample_item_utc_created=item.sample_item_utc_created,
                )
            )
            files[key] = {"id": sample_file_id, "function_id": function_id}
        await session.commit()

    assert (await _lender(instrument)).sample_file_id == files["own"]["id"]

    deleted = await admin_client.delete(
        f"/api/instrument_configs/{files['reagent']['function_id']}"
    )
    assert deleted.status_code == 200, deleted.text
    async with async_session_factory() as session:
        borrower = await session.get(SampleFile, files["borrower"]["id"])
        row = await session.get(InstrumentFunction, borrowed_id)
    assert borrower.instrument_function_id == borrowed_id
    assert row.peakshape == _PEAKSHAPE
    assert row.borrowed_from == borrowed_from
