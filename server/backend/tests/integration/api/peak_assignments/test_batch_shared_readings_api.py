"""Integration tests for the mark of two batch peaks with one consensus
reading (``batch_shared_readings``, MAS-1732).

Seeds one batch straight into the ledger: in one partition, pairs of batch
peaks whose members read the same formula through the same mechanism - one
pair under half the FWHM apart, one wider, one minted with no width, one a
known species split over two batch peaks - beside a batch peak of the same
reading in a second partition and one of a reading no other carries. Then
runs the consensus recompute the fold and every stage run
(``batch_peaks_controller._recompute_consensus``).

What is proven: the recompute marks each pair's second batch peak with its
principal, the gap and its kind; the known species' twin gets no mark; the
ledger route serves the mark and the export writes it on every member; a
batch peak whose reading moves loses it; a recompute that moves nothing
writes nothing; and every other field of the ledger is what it was without
the mark.
"""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select

from mascope_backend.api.new.peak_assignments import (
    batch_known_species,
    batch_peaks_controller,
    batch_shared_readings,
)
from mascope_backend.api.new.peak_assignments.batch_peaks import tier_code
from mascope_backend.api.new.peak_assignments.batch_stage_records import (
    KNOWN_SPECIES_KEY,
    STAMPED_ISOTOPOLOGUE_OF_KEY,
    reading_of,
)
from mascope_backend.db import (
    BatchPeak,
    BatchPeakOccurrence,
    IonizationMechanism,
    IonizationMode,
    SampleBatch,
    SampleFile,
    SampleItem,
)
from mascope_backend.db.id import gen_id


pytestmark = pytest.mark.asyncio

#: A mechanism no other suite names: the integration database is shared.
MECH, NOTATION = "mech-shared-h", "[M+H]+ (shared reading test)"
ORBI, TOF = "sum_peak_heights", "sum_peak_areas"


def _ppm(mz, ppm):
    return mz * (1 + ppm / 1e6)


#: name -> (unit, m/z, tolerance in ppm, formula, samples). A tolerance of 5
#: ppm is a half FWHM of 3 over the 2 ppm drift margin; one of 2 ppm is the
#: margin alone, an anchor minted with no resolving power.
ANCHORS = {
    "near_a": (ORBI, 200.0, 5.0, "C6H12O6", ("x", "y", "z")),
    "near_b": (ORBI, _ppm(200.0, 2.0), 5.0, "C6H12O6", ("x", "y")),
    "wide_a": (ORBI, 300.0, 5.0, "C10H16O4", ("x", "y")),
    "wide_b": (ORBI, _ppm(300.0, 8.0), 5.0, "C10H16O4", ("x", "y", "z")),
    "blind_a": (ORBI, 250.0, 2.0, "C9H14O5", ("x", "y")),
    "blind_b": (ORBI, _ppm(250.0, 1.0), 2.0, "C9H14O5", ("z",)),
    "known_a": (ORBI, 150.0, 5.0, "C5H10O3", ("x", "y", "z")),
    "known_b": (ORBI, _ppm(150.0, 1.0), 5.0, "C5H10O3", ("x",)),
    "lone": (ORBI, 400.0, 5.0, "C20H30O2", ("x", "y")),
    "line_parent": (ORBI, 350.0, 5.0, "C15H22O5", ("x", "y")),
    "line": (ORBI, _ppm(350.0, 1.0), 5.0, "C15H22O5", ("x", "y", "z")),
    "tof_near": (TOF, _ppm(200.0, 1.0), 5.0, "C6H12O6", ("u",)),
    "near_13c": (ORBI, 201.0034, 5.0, "C6H12O6", ("x", "y", "z")),
}

#: An ion other than ``{formula}+H``: an isotope line no link reaches, whose
#: members read its parent's neutral formula and mechanism as another ion.
IONS = {"near_13c": "[13C]C5H12O6+H"}


async def _add_sample(session, batch_id, name, now):
    sample_file_id, sample_item_id = gen_id(), gen_id()
    session.add(
        SampleFile(
            sample_file_id=sample_file_id,
            filename=f"shared-{name}-{sample_file_id}.zarr",
            instrument="orbi-test",
            datetime=datetime(2026, 12, 1, 12, 0, 0),
            datetime_utc=now,
            length=60.0,
            range=[50.0, 500.0],
            polarity="+",
        )
    )
    session.add(
        SampleItem(
            sample_item_id=sample_item_id,
            sample_batch_id=batch_id,
            sample_file_id=sample_file_id,
            sample_item_name=f"Shared {name}",
            sample_item_type="sample",
            polarity="+",
            sample_item_utc_created=now,
        )
    )
    return sample_item_id


@pytest_asyncio.fixture
async def shared_batch(async_session_factory, pa_test_data):
    now = datetime.now(timezone.utc)
    batch_id, mode_id = gen_id(), gen_id()
    ids = {name: gen_id() for name in ANCHORS}
    async with async_session_factory() as session:
        dataset_id = (
            await session.execute(
                select(SampleBatch.dataset_id).where(
                    SampleBatch.sample_batch_id == pa_test_data["sample_batch_id"]
                )
            )
        ).scalar_one()
        session.add(
            SampleBatch(
                sample_batch_id=batch_id,
                dataset_id=dataset_id,
                sample_batch_name=f"Shared readings {batch_id}",
                sample_batch_utc_created=now,
            )
        )
        if await session.get(IonizationMechanism, MECH) is None:
            session.add(
                IonizationMechanism(
                    ionization_mechanism_id=MECH,
                    ionization_mechanism_polarity="+",
                    ionization_mechanism=NOTATION,
                )
            )
        session.add(
            IonizationMode(
                ionization_mode_id=mode_id,
                ionization_mode_name=f"Shared reading test {mode_id}",
                ionization_mode_polarity="+",
                ionization_mechanism_ids=[MECH],
            )
        )
        samples = {
            name: await _add_sample(session, batch_id, name, now)
            for name in ("x", "y", "z", "u")
        }
        await session.flush()
        for name, (unit, mz, tol, formula, held) in ANCHORS.items():
            session.add(
                BatchPeak(
                    batch_peak_id=ids[name],
                    sample_batch_id=batch_id,
                    ionization_mode_id=mode_id,
                    intensity_variable=unit,
                    mz=mz,
                    mz_tol_ppm=tol,
                    consensus_tier="unassigned",
                    n_present=0,
                    candidates=[
                        {
                            "formula": formula,
                            "ion_formula": IONS.get(name, f"{formula}+H"),
                            "ionization_mechanism_id": MECH,
                            "source": "untargeted",
                        }
                    ],
                )
            )
        await session.flush()
        for name, (_, _, _, _, held) in ANCHORS.items():
            for sample in held:
                session.add(
                    BatchPeakOccurrence(
                        batch_peak_id=ids[name],
                        sample_item_id=samples[sample],
                        sample_peak_id=f"p-{name}-{sample}",
                        mz_delta_ppm=0.0,
                        intensity=1e5,
                        tier=tier_code("assigned"),
                        fit_score=0.9,
                        candidate=0,
                    )
                )
        await session.commit()
    return SimpleNamespace(batch_id=batch_id, ids=ids, samples=samples)


async def _recompute(session_factory, ids):
    async with session_factory() as session:
        await batch_peaks_controller._recompute_consensus(
            session, set(ids), datetime.now(timezone.utc)
        )
        await session.commit()


async def _anchors(session_factory, batch):
    async with session_factory() as session:
        rows = (
            (
                await session.execute(
                    select(BatchPeak).where(BatchPeak.sample_batch_id == batch.batch_id)
                )
            )
            .scalars()
            .all()
        )
    by_id = {bp.batch_peak_id: bp for bp in rows}
    return {name: by_id[bp_id] for name, bp_id in batch.ids.items()}


async def _hold_known_twin(session_factory, batch):
    """A known species split over ``known_a`` and ``known_b``: the decision's
    records, the second held as the first's twin."""
    async with session_factory() as session:
        for name, held in (("known_a", None), ("known_b", "twin")):
            bp = await session.get(BatchPeak, batch.ids[name])
            record = {"verdict": {"present": True}, "reads": reading_of(bp)}
            if held:
                record.update(held=held, twin_of=batch.ids["known_a"])
            bp.provenance = {**(bp.provenance or {}), KNOWN_SPECIES_KEY: record}
        # And an isotope line the stamping read as another batch peak's,
        # whose members read the formula ``line_parent`` does.
        line = await session.get(BatchPeak, batch.ids["line"])
        line.provenance = {
            **(line.provenance or {}),
            STAMPED_ISOTOPOLOGUE_OF_KEY: {"batch_peak_id": batch.ids["lone"]},
        }
        await session.commit()


@pytest_asyncio.fixture
async def marked(async_session_factory, shared_batch):
    await _recompute(async_session_factory, shared_batch.ids.values())
    await _hold_known_twin(async_session_factory, shared_batch)
    # Any recompute marks the whole batch: one anchor's is enough.
    await _recompute(async_session_factory, [shared_batch.ids["lone"]])
    return shared_batch


def _marks(anchors):
    return {
        name: batch_shared_readings.shared_reading_of(bp)
        for name, bp in anchors.items()
    }


async def test_the_recompute_marks_each_pairs_second_with_its_principal(
    async_session_factory, marked
):
    ids = marked.ids
    marks = _marks(await _anchors(async_session_factory, marked))

    assert {name for name, mark in marks.items() if mark} == {
        "near_b",
        "wide_a",
        "blind_b",
    }
    near = marks["near_b"]
    assert near["principal"] == ids["near_a"]
    assert near["kind"] == "same_line"
    assert near["gap_ppm"] == pytest.approx(2.0, abs=1e-3)
    assert near["gap_half_fwhm"] == pytest.approx(2.0 / 3.0, abs=1e-3)
    assert near["shared_samples"] == 2
    # The one with the most members is the principal, whatever its m/z.
    wide = marks["wide_a"]
    assert wide["principal"] == ids["wide_b"]
    assert wide["kind"] == "resolved"
    assert wide["gap_ppm"] == pytest.approx(8.0, abs=1e-2)
    assert marks["blind_b"]["principal"] == ids["blind_a"]
    assert marks["blind_b"]["kind"] == "unknown_width"
    assert marks["blind_b"]["gap_half_fwhm"] is None
    # Its one sample is not the principal's.
    assert marks["blind_b"]["shared_samples"] == 0


async def test_a_known_species_keeps_its_twin_record_and_no_second_mark(
    async_session_factory, marked
):
    anchors = await _anchors(async_session_factory, marked)

    twin = anchors["known_b"].provenance[KNOWN_SPECIES_KEY]
    assert twin["held"] == "twin"
    assert twin["twin_of"] == marked.ids["known_a"]
    assert batch_shared_readings.shared_reading_of(anchors["known_b"]) is None


async def test_a_twin_whose_record_the_stage_clears_is_marked(
    async_session_factory, marked
):
    """The known-species stage decides nothing in this batch, so it takes
    both records off (``_clear_stale_records``), with no consensus recompute:
    the mark pass after it marks the twin it freed."""
    summary = await batch_known_species.run_batch_known_species(marked.batch_id)

    assert summary["records_cleared"] == 2
    anchors = await _anchors(async_session_factory, marked)
    assert KNOWN_SPECIES_KEY not in anchors["known_b"].provenance
    mark = batch_shared_readings.shared_reading_of(anchors["known_b"])
    assert mark["principal"] == marked.ids["known_a"]


async def test_an_isotope_line_shares_no_reading(async_session_factory, marked):
    """A line with more members than the batch peak whose formula its
    members read would be that one's principal: it is in no pair."""
    marks = _marks(await _anchors(async_session_factory, marked))

    assert marks["line"] is None
    assert marks["line_parent"] is None


async def test_the_ledger_serves_the_mark_and_the_export_writes_it(
    guest_client, marked
):
    ids = marked.ids
    response = await guest_client.get(
        f"/api/batch-peaks/batch/{marked.batch_id}", params={"min_n_present": 1}
    )
    assert response.status_code == 200, response.text
    served = {row["batch_peak_id"]: row for row in response.json()["data"]}
    assert served[ids["near_b"]]["shared_reading"]["principal"] == ids["near_a"]
    assert served[ids["near_a"]]["shared_reading"] is None
    assert served[ids["lone"]]["shared_reading"] is None

    response = await guest_client.get(
        f"/api/batch-peaks/batch/{marked.batch_id}/members"
    )
    assert response.status_code == 200, response.text
    rows = response.json()["data"]
    near_b = [row for row in rows if row["batch_peak_id"] == ids["near_b"]]
    assert len(near_b) == 2
    for row in near_b:
        assert row["shared_reading_principal"] == ids["near_a"]
        assert row["shared_reading_gap_ppm"] == pytest.approx(2.0, abs=1e-3)
        assert row["shared_reading_kind"] == "same_line"
    near_a = [row for row in rows if row["batch_peak_id"] == ids["near_a"]]
    assert {row["shared_reading_kind"] for row in near_a} == {None}


async def test_a_batch_peak_whose_reading_moves_loses_its_mark(
    async_session_factory, marked
):
    async with async_session_factory() as session:
        bp = await session.get(BatchPeak, marked.ids["near_b"])
        bp.candidates = [{**bp.candidates[0], "formula": "C6H14O6"}]
        await session.commit()
    await _recompute(async_session_factory, [marked.ids["near_b"]])

    marks = _marks(await _anchors(async_session_factory, marked))
    assert marks["near_b"] is None
    assert marks["wide_a"] is not None


async def test_the_principal_moving_moves_the_mark_of_a_batch_peak_not_recomputed(
    async_session_factory, marked
):
    ids = marked.ids
    async with async_session_factory() as session:
        for sample in ("z", "u"):
            session.add(
                BatchPeakOccurrence(
                    batch_peak_id=ids["near_b"],
                    sample_item_id=marked.samples[sample],
                    sample_peak_id=f"p-near_b-{sample}-late",
                    mz_delta_ppm=0.0,
                    intensity=1e5,
                    tier=tier_code("assigned"),
                    fit_score=0.9,
                    candidate=0,
                )
            )
        await session.commit()
    # Only near_b is recomputed; near_a, now the smaller, is marked all the same.
    await _recompute(async_session_factory, [ids["near_b"]])

    marks = _marks(await _anchors(async_session_factory, marked))
    assert marks["near_b"] is None
    assert marks["near_a"]["principal"] == ids["near_b"]


async def test_a_recompute_that_moves_nothing_writes_no_anchor(
    async_session_factory, marked
):
    before = {
        name: bp.batch_peak_utc_modified
        for name, bp in (await _anchors(async_session_factory, marked)).items()
    }
    await _recompute(async_session_factory, marked.ids.values())

    after = await _anchors(async_session_factory, marked)
    assert {name: bp.batch_peak_utc_modified for name, bp in after.items()} == before
    assert _marks(after)["near_b"] is not None


async def test_every_other_field_of_the_ledger_is_what_it_was_without_the_mark(
    guest_client, async_session_factory, shared_batch, monkeypatch
):
    async def ledger():
        response = await guest_client.get(
            f"/api/batch-peaks/batch/{shared_batch.batch_id}",
            params={"min_n_present": 1},
        )
        assert response.status_code == 200, response.text
        return {row["batch_peak_id"]: row for row in response.json()["data"]}

    async def unmarked(session, sample_batch_ids):
        return 0

    with monkeypatch.context() as patched:
        patched.setattr(batch_peaks_controller, "mark_shared_readings", unmarked)
        await _recompute(async_session_factory, shared_batch.ids.values())
        without = await ledger()
    await _recompute(async_session_factory, shared_batch.ids.values())
    with_mark = await ledger()

    assert with_mark.keys() == without.keys()
    assert any(row["shared_reading"] for row in with_mark.values())
    for bp_id, row in with_mark.items():
        assert {k: v for k, v in row.items() if k != "shared_reading"} == {
            k: v for k, v in without[bp_id].items() if k != "shared_reading"
        }
        assert without[bp_id]["shared_reading"] is None
