"""Integration tests for the batch's water ladders (step 4.2j).

Seeds a TOF batch of a bromide source: 24 samples folded into the ledger,
twelve dry and twelve humid three hours later. Three of them come from in-app
runs of their own (D00, H00, H01), one from an imported run (H02), the rest
from rows no run holds. Every sample shows Br- and its first two hydrates as
its pre-pass claimed them, and Br-.(H2O)3 read as an organic with its 81Br
line; the humid samples alone show the fourth and fifth hydrates, unread,
but for the fifth's 81Br line, read as an organic of its own (by hand in
H01). The dry samples show an organic at the fifth hydrate's mass, where
their ladder, ending at three, does not reach. The ladder's rules are the
library's (``test_water_ladder.py``) and the plan the pure tests'
(``unit/.../test_batch_water_ladder.py``); what is proven here is the
batch-level contract: the rungs claimed per segment, the members and the
in-app runs' rows rewritten and the import's left, a rung's line going with
it, a heavier line owned by its rung, the holds recorded, the consensus
keeping the record through a recompute, a new measurement replacing every
record, the report's unexplained share, and the route running it as a batch
run. See ``batch_water_ladder.py``.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio
from pass_runs import step_outcome  # the tests root, on sys.path
from sqlalchemy import select, update
from stage_stubs import (  # the tests root, on sys.path
    fold_sample,
    frame,
    run_sample,
    stub_known_set,
    stub_sample_reads,
)
from stage_stubs import mechanism as mechanism_row

from mascope_backend.api.new.peak_assignments import (
    batch_peaks,
    batch_peaks_routes,
    batch_water_ladder,
    stage_resolve,
)
from mascope_backend.api.new.peak_assignments.batch_known_species import (
    _load_batch,
    _row_marks,
    plan_batch,
    run_batch_known_species,
)
from mascope_backend.api.new.peak_assignments.batch_peaks import (
    role_code,
    water_ladder_record_of,
)
from mascope_backend.api.new.peak_assignments.batch_peaks_controller import (
    fold_sample_into_batch_peaks,
    recompute_batch_consensus,
)
from mascope_backend.api.new.peak_assignments.batch_runs import (
    ACTION_WATER_LADDERS,
    start_run,
)
from mascope_backend.api.new.peak_assignments.batch_water_ladder import (
    run_batch_water_ladders,
)
from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
from mascope_backend.db import (
    BatchPeak,
    BatchPeakOccurrence,
    BatchPeakRun,
    IonizationMechanism,
    PeakAssignment,
    PeakAssignmentRun,
    SampleBatch,
    SampleFile,
    SampleItem,
)
from mascope_backend.db.id import gen_id
from mascope_tools.composition.reagents import water_ladders


pytestmark = pytest.mark.asyncio

#: A mechanism no other suite names: the mechanism table's notations are
#: unique, and the integration database is shared by the whole run.
MECH, NOTATION = "mech-ladder-br", "[M+Br]- (water ladder test)"

BROMIDE = water_ladders("BR")[0]
M0, BR81 = BROMIDE.tracks
DRY = [f"D{i:02d}" for i in range(12)]
HUMID = [f"H{i:02d}" for i in range(12)]
RUN_SAMPLES, IMPORT_SAMPLE = ("D00", "H00", "H01"), "H02"
#: The window the TOF's batch peaks are read at once folded: half a 160 ppm
#: line and the fold's drift margin.
TOF_TOL = 82.0
F3, F5, F5B = "C2H8O2", "C4H4O", "C5H2"


def ion(waters):
    return BROMIDE.rung(waters).formula + "-"


#: Peak id -> its m/z.
MZ = {
    "core": BROMIDE.line_mz(0, M0),
    "core81": BROMIDE.line_mz(0, BR81),
    **{f"r{n}": BROMIDE.line_mz(n, M0) for n in range(1, 6)},
    **{f"r{n}b": BROMIDE.line_mz(n, BR81) for n in range(1, 6)},
}


def _reagent(ion_formula, label, owner=None, isotope_label=None):
    return dict(
        role="reagent",
        assigned_formula=None,
        ion_formula=ion_formula,
        ionization_mechanism_id=None,
        source="reagent",
        tier="unassigned",
        fit_score=None,
        isotope_label=isotope_label,
        owner=owner,
        provenance={"reagent": {"ion": label, "kind": "cluster", "family": "reagent"}},
    )


def _analyte(formula, *, source="untargeted", **extra):
    return {
        "role": "M0",
        "assigned_formula": formula,
        "ion_formula": formula + "Br-",
        "ionization_mechanism_id": MECH,
        "source": source,
        "tier": "assigned",
        "fit_score": 0.8,
        "provenance": {"evidence": 0.8},
        **extra,
    }


UNREAD = dict(
    role="unassigned",
    assigned_formula=None,
    ion_formula=None,
    ionization_mechanism_id=None,
    source=None,
    tier="unassigned",
    fit_score=None,
    provenance=None,
)


def _readings(name):
    """Peak id -> what the sample's run read it as; a peak absent is not in
    the sample."""
    humid = name.startswith("H")
    readings = {
        "core": _reagent("Br-", "[Br]-"),
        "core81": _reagent("Br-", "[Br]-", owner="core", isotope_label="81Br"),
        "r1": _reagent(ion(1), "[Br+H2O]-"),
        "r1b": _reagent(ion(1), "[Br+H2O]-", owner="r1", isotope_label="81Br"),
        "r2": _reagent(ion(2), "[Br+2xH2O]-"),
        "r2b": _reagent(ion(2), "[Br+2xH2O]-", owner="r2", isotope_label="81Br"),
        "r3": _analyte(F3),
        "r3b": {
            **_analyte(F3),
            "role": "iso_child",
            "isotope_label": "81Br",
            "owner": "r3",
        },
    }
    if humid:
        readings["r4"] = UNREAD
        readings["r4b"] = UNREAD
        # In one sample the rung's peak is another source ion's claim.
        readings["r5"] = _reagent("NO3-", "[NO3]-") if name == "H03" else UNREAD
        readings["r5b"] = _analyte(
            F5B, source="manual" if name == "H01" else "untargeted"
        )
    else:
        readings["r5"] = _analyte(F5)
    return readings


def _rows(sample_item_id, name, *, run_id=None):
    ids = {peak: gen_id(32) for peak in MZ}
    rows = []
    for i, (peak, reading) in enumerate(_readings(name).items()):
        reading = dict(reading)
        owner = reading.pop("owner", None)
        rows.append(
            {
                "peak_assignment_id": ids[peak],
                "peak_assignment_run_id": run_id or f"fold-{sample_item_id}",
                "sample_item_id": sample_item_id,
                "sample_peak_id": peak,
                "sample_peak_mz": MZ[peak],
                "sample_peak_intensity": 1e6 / (1 + i),
                "mz_error_ppm": 0.1,
                "isotope_label": None,
                "owner_peak_assignment_id": ids[owner] if owner else None,
                **reading,
            }
        )
    return rows


@pytest.fixture
def tof(monkeypatch):
    """Every sample of the batch is a TOF's, and its partition's profile the
    bromide one; which samples the profile was resolved on is kept."""
    monkeypatch.setattr(batch_peaks, "get_instrument_type", lambda filename: "tof")
    asked = []

    async def chemistry(sample_item_id, config):
        asked.append(sample_item_id)
        return SimpleNamespace(profile="BR")

    monkeypatch.setattr(batch_water_ladder, "_mode_chemistry", chemistry)
    return asked


async def _seed(async_session_factory, pa_test_data):
    now = datetime.now(timezone.utc)
    start = datetime(2026, 11, 12, 8, 0, tzinfo=timezone.utc)
    batch_id = gen_id()
    samples, runs = {}, {}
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
                sample_batch_name=f"Water ladders {batch_id}",
                sample_batch_utc_created=now,
            )
        )
        if await session.get(IonizationMechanism, MECH) is None:
            session.add(
                IonizationMechanism(
                    ionization_mechanism_id=MECH,
                    ionization_mechanism_polarity="-",
                    ionization_mechanism=NOTATION,
                )
            )
        for i, name in enumerate(DRY + HUMID):
            # Ten minutes apart, three hours between the dry and the humid.
            acquired = start + timedelta(minutes=10 * i)
            if name.startswith("H"):
                acquired += timedelta(hours=3)
            sample_file_id, sample_item_id = gen_id(), gen_id()
            session.add(
                SampleFile(
                    sample_file_id=sample_file_id,
                    filename=f"tof-ladder-{name}-{sample_file_id}.zarr",
                    instrument="tof-test",
                    datetime=acquired.replace(tzinfo=None),
                    datetime_utc=acquired,
                    length=60.0,
                    range=[30.0, 500.0],
                    polarity="-",
                )
            )
            session.add(
                SampleItem(
                    sample_item_id=sample_item_id,
                    sample_batch_id=batch_id,
                    sample_file_id=sample_file_id,
                    sample_item_name=f"Water ladders {name}",
                    sample_item_type="sample",
                    polarity="-",
                    sample_item_utc_created=now,
                )
            )
            samples[name] = sample_item_id
        await session.flush()
        for name in (*RUN_SAMPLES, IMPORT_SAMPLE):
            run_id = gen_id()
            runs[name] = run_id
            session.add(
                PeakAssignmentRun(
                    peak_assignment_run_id=run_id,
                    sample_item_id=samples[name],
                    engine="mascope" if name in RUN_SAMPLES else "peaky-test",
                    engine_version="0.1.0-test",
                    status="completed",
                    peak_assignment_run_utc_created=now,
                    peak_assignment_run_utc_completed=now,
                )
            )
            await session.flush()
            for row in _rows(samples[name], name, run_id=run_id):
                session.add(PeakAssignment(**row))
        await session.commit()
    for name in DRY + HUMID:
        if name in runs:
            folded = await fold_sample_into_batch_peaks(samples[name])
        else:
            folded = await fold_sample_into_batch_peaks(
                samples[name],
                rows=[SimpleNamespace(**r) for r in _rows(samples[name], name)],
                persisted=False,
            )
        assert folded is not None
    # The fold minted its windows at its drift margin alone (no resolution
    # function here): a TOF's are its line width's.
    async with async_session_factory() as session:
        for anchor in (
            (
                await session.execute(
                    select(BatchPeak).where(BatchPeak.sample_batch_id == batch_id)
                )
            )
            .scalars()
            .all()
        ):
            anchor.mz_tol_ppm = TOF_TOL
        await session.commit()
    return {
        "batch_id": batch_id,
        "samples": samples,
        "runs": runs,
        "ids": await _ids(async_session_factory, batch_id),
    }


async def _ids(session_factory, batch_id):
    """Peak id -> its batch peak's id, by the m/z each peak was seeded at."""
    async with session_factory() as session:
        anchors = (
            (
                await session.execute(
                    select(BatchPeak).where(BatchPeak.sample_batch_id == batch_id)
                )
            )
            .scalars()
            .all()
        )
    by_mz = {round(anchor.mz, 3): anchor.batch_peak_id for anchor in anchors}
    return {peak: by_mz[round(mz, 3)] for peak, mz in MZ.items()}


async def _anchors(session_factory, batch):
    async with session_factory() as session:
        anchors = {
            anchor.batch_peak_id: anchor
            for anchor in (
                await session.execute(
                    select(BatchPeak).where(
                        BatchPeak.sample_batch_id == batch["batch_id"]
                    )
                )
            )
            .scalars()
            .all()
        }
    return {key: anchors[batch_peak_id] for key, batch_peak_id in batch["ids"].items()}


async def _members(session_factory, batch_peak_id):
    async with session_factory() as session:
        return {
            member.sample_item_id: member
            for member in (
                await session.execute(
                    select(BatchPeakOccurrence).where(
                        BatchPeakOccurrence.batch_peak_id == batch_peak_id
                    )
                )
            )
            .scalars()
            .all()
        }


async def _run_rows(session_factory, run_id):
    """Peak id -> the run's row on it."""
    async with session_factory() as session:
        return {
            row.sample_peak_id: row
            for row in (
                await session.execute(
                    select(PeakAssignment).where(
                        PeakAssignment.peak_assignment_run_id == run_id
                    )
                )
            )
            .scalars()
            .all()
        }


@pytest_asyncio.fixture
async def ladder_batch(async_session_factory, pa_test_data, tof):
    return await _seed(async_session_factory, pa_test_data)


# The record is read off the stored provenance by the name the pass writes,
# not through the constant: a renamed key orphans every record a server
# already holds.
def _record(anchor):
    return (anchor.provenance or {}).get("water_ladder")


async def test_a_rung_in_every_segment_moves_its_analyte_to_the_reagent(
    async_session_factory, ladder_batch
):
    batch, runs = ladder_batch, ladder_batch["runs"]
    before = await _anchors(async_session_factory, batch)
    assert before["r3"].consensus_formula == F3
    summary = await run_batch_water_ladders(
        batch["batch_id"], batch_peak_run_id="run-1"
    )
    anchors = await _anchors(async_session_factory, batch)

    r3 = anchors["r3"]
    assert r3.consensus_role == "reagent"
    assert r3.consensus_ion_formula == ion(3)
    assert r3.consensus_formula is None
    record = _record(r3)
    assert record["rung"]["ion"] == "[Br+3xH2O]-"
    assert record["passed_in"] == [0, 1]
    assert record["turned"] is True and record["moved_analyte"] is True
    assert record["read_before"]["formula"] == F3
    assert record["members_rewritten"] == 24
    assert record["rows_rewritten"] == 3
    assert record["lines_rewritten"] == 24
    assert record["rows_kept"] == {"imported": 1, "no_row": 20}
    assert record["reads"]["role"] == "reagent"
    assert record["batch_peak_run_id"] == "run-1"
    for member in (await _members(async_session_factory, batch["ids"]["r3"])).values():
        assert member.role == role_code("reagent")
        assert member.fit_score is None

    # The in-app run's rows are the rung now; the line goes with it, owned as
    # it was; the import's rows are another engine's record.
    rows = await _run_rows(async_session_factory, runs["H00"])
    assert rows["r3"].role == "reagent"
    assert rows["r3"].assigned_formula is None
    assert rows["r3"].ion_formula == ion(3)
    reagent = rows["r3"].provenance["reagent"]
    assert reagent["reason"] == "batch_water_ladder"
    assert reagent["batch_water_ladder"]["segment"] == 1
    assert reagent["batch_water_ladder"]["waters"] == 3
    assert reagent["read_as"]["formula"] == F3
    assert rows["r3"].alternatives[0]["assigned_formula"] == F3
    assert rows["r3b"].role == "reagent"
    assert rows["r3b"].isotope_label == "81Br"
    assert rows["r3b"].owner_peak_assignment_id == rows["r3"].peak_assignment_id
    imported = await _run_rows(async_session_factory, runs[IMPORT_SAMPLE])
    assert imported["r3"].role == "M0" and imported["r3"].assigned_formula == F3

    # The 81Br line's batch peak reads the reagent's too, the rung's line.
    r3b = anchors["r3b"]
    assert r3b.consensus_role == "reagent"
    assert r3b.isotopologue_of == batch["ids"]["r3"]
    # Each line member went with its rung, marked as the ladder's.
    lines = await _members(async_session_factory, batch["ids"]["r3b"])
    assert {m.batch_written["stage"] for m in lines.values() if m.batch_written} == {
        "water_ladders"
    }

    (part,) = summary["partitions"]
    assert part["profile"] == "BR"
    assert [s["spectra"] for s in part["segments"]] == [12, 12]
    # Two analytes left the ledger (Br-.(H2O)3 and the fifth hydrate's 81Br
    # line); two unread batch peaks of the humid segment read the reagent too.
    assert summary["rows_moved"] == 2
    assert summary["peaks_turned"] == 4
    assert part["unexplained_after"] < part["unexplained_before"]
    assert summary["rungs_passed"] >= 10


async def test_a_rung_is_claimed_only_in_the_segment_it_passed_in(
    async_session_factory, ladder_batch
):
    batch, samples, runs = ladder_batch, ladder_batch["samples"], ladder_batch["runs"]
    await run_batch_water_ladders(batch["batch_id"])
    anchors = await _anchors(async_session_factory, batch)

    record = _record(anchors["r5"])
    assert record["passed_in"] == [1]
    assert [s["segment"] for s in record["segments"]] == [1]
    members = await _members(async_session_factory, batch["ids"]["r5"])
    for name in HUMID:
        assert members[samples[name]].role == role_code("reagent")
    for name in DRY:
        assert members[samples[name]].role == role_code("M0")
    # Twelve claimed, twelve analytes: the vote leaves the batch peak an
    # analyte, and the record says the claim did not turn it.
    assert anchors["r5"].consensus_formula == F5
    assert record["turned"] is False
    rows = await _run_rows(async_session_factory, runs["D00"])
    assert rows["r5"].assigned_formula == F5
    rows = await _run_rows(async_session_factory, runs["H00"])
    assert rows["r5"].role == "reagent"
    # An unread peak at a rung of the humid segment is the reagent's now.
    assert anchors["r4"].consensus_role == "reagent"
    assert _record(anchors["r4"])["moved_analyte"] is False


async def test_a_heavier_line_read_on_its_own_becomes_its_rungs_line(
    async_session_factory, ladder_batch
):
    batch, samples, runs = ladder_batch, ladder_batch["samples"], ladder_batch["runs"]
    await run_batch_water_ladders(batch["batch_id"])
    anchors = await _anchors(async_session_factory, batch)

    record = _record(anchors["r5b"])
    assert record["rung"]["track"] == "81Br"
    assert record["files_by_reason"] == {"hand_assigned": 1, "no_monoisotopic": 1}
    assert {
        entry["sample_item_id"]: entry["reason"] for entry in record["files_recorded"]
    } == {samples["H01"]: "hand_assigned", samples["H03"]: "no_monoisotopic"}
    members = await _members(async_session_factory, batch["ids"]["r5b"])
    assert members[samples["H01"]].role == role_code("M0")
    assert members[samples["H00"]].role == role_code("reagent")
    assert members[samples["H00"]].owner_batch_peak_id == batch["ids"]["r5"]
    rows = await _run_rows(async_session_factory, runs["H00"])
    assert rows["r5b"].role == "reagent"
    assert rows["r5b"].isotope_label == "81Br"
    assert rows["r5b"].owner_peak_assignment_id == rows["r5"].peak_assignment_id
    hand = await _run_rows(async_session_factory, runs["H01"])
    assert hand["r5b"].assigned_formula == F5B
    assert anchors["r5b"].consensus_role == "reagent"
    # Where the rung's peak is another ion's claim, the line has no peak of the
    # rung to be the line of: claimed with no owner it would read as the
    # rung's own ion, so it keeps its reading.
    assert members[samples["H03"]].role == role_code("M0")
    assert members[samples["H03"]].owner_batch_peak_id is None
    assert _record(anchors["r5"])["files_by_reason"] == {"claimed_otherwise": 1}


async def test_a_files_own_claim_of_a_rung_is_left_as_it_was(
    async_session_factory, ladder_batch
):
    batch, runs = ladder_batch, ladder_batch["runs"]
    await run_batch_water_ladders(batch["batch_id"])
    anchors = await _anchors(async_session_factory, batch)
    record = _record(anchors["r1"])
    assert record["claimed"] is False
    assert record["members_rewritten"] == 0
    rows = await _run_rows(async_session_factory, runs["H00"])
    assert rows["r1"].provenance["reagent"].get("reason") is None
    # The core is no rung, and carries no record.
    assert _record(anchors["core"]) is None


async def test_the_consensus_keeps_the_record_and_a_new_measurement_replaces_it(
    async_session_factory, ladder_batch
):
    batch = ladder_batch
    await run_batch_water_ladders(batch["batch_id"], batch_peak_run_id="first")
    await recompute_batch_consensus(batch["batch_id"], set(batch["ids"].values()))
    anchors = await _anchors(async_session_factory, batch)
    assert _record(anchors["r3"])["batch_peak_run_id"] == "first"

    # A second measurement claims nothing twice, and replaces every record.
    summary = await run_batch_water_ladders(
        batch["batch_id"], batch_peak_run_id="second"
    )
    anchors = await _anchors(async_session_factory, batch)
    assert _record(anchors["r3"])["batch_peak_run_id"] == "second"
    assert _record(anchors["r3"])["members_rewritten"] == 0
    assert summary["members_rewritten"] == 0
    assert summary["rows_moved"] == 0

    # A batch peak no longer at a passing rung loses its record.
    async with async_session_factory() as session:
        stray = await session.get(BatchPeak, batch["ids"]["core"])
        stray.provenance = {
            **(stray.provenance or {}),
            "water_ladder": {"rung": {}, "reads": {}},
        }
        await session.commit()
    summary = await run_batch_water_ladders(batch["batch_id"])
    assert summary["records_cleared"] == 1
    anchors = await _anchors(async_session_factory, batch)
    assert _record(anchors["core"]) is None


async def test_a_hand_assignment_made_since_the_reading_holds_its_sample(
    async_session_factory, ladder_batch
):
    batch, samples, runs = ladder_batch, ladder_batch["samples"], ladder_batch["runs"]
    anchors, members, _ = await batch_water_ladder._load_batch(batch["batch_id"])
    profiles, times = await batch_water_ladder._load_extras(
        batch["batch_id"], anchors, members
    )
    plan = batch_water_ladder.plan_batch(anchors, members, profiles, times)
    async with async_session_factory() as session:
        await session.execute(
            update(PeakAssignment)
            .where(
                PeakAssignment.peak_assignment_run_id == runs["H00"],
                PeakAssignment.sample_peak_id == "r3",
            )
            .values(source="manual")
        )
        await session.commit()
    segments = {part.key: part.segments for part in plan.partitions}
    await batch_water_ladder._write_chunk(
        batch["batch_id"], plan.claims, segments, None
    )
    record = _record((await _anchors(async_session_factory, batch))["r3"])
    assert record["files_by_reason"] == {"hand_assigned": 1}
    assert samples["H00"] not in record["displaced_members"]
    rows = await _run_rows(async_session_factory, runs["H00"])
    assert rows["r3"].role == "M0"


#: A hand assignment's own block (``curation``), on a line it set by hand.
HAND = {"action": "set_assignment", "user_id": 1, "at": "2026-11-27T00:00:00+00:00"}


async def _a_hand_line_under_the_rung(async_session_factory, batch):
    """H00's 81Br line under Br-.(H2O)3, read as an organic, becomes a line a
    person assigned by hand, linked under the run's M0 (MAS-1317)."""
    rows = await _run_rows(async_session_factory, batch["runs"]["H00"])
    async with async_session_factory() as session:
        await session.execute(
            update(PeakAssignment)
            .where(PeakAssignment.peak_assignment_id == rows["r3b"].peak_assignment_id)
            .values(source="manual", provenance={"manual": HAND})
        )
        await session.commit()
    return rows


async def test_a_rungs_claim_keeps_a_line_assigned_by_hand_and_detaches_it(
    async_session_factory, ladder_batch
):
    """The rung's claim rewrites H00's M0 as today and keeps its 81Br line a
    person assigned by hand (MAS-1335); the other in-app runs' lines go with
    their rows. A withdrawal of the claim links the line under the M0 put
    back, row and member."""
    batch, samples, ids = ladder_batch, ladder_batch["samples"], ladder_batch["ids"]
    before = await _a_hand_line_under_the_rung(async_session_factory, batch)
    other_before = await _run_rows(async_session_factory, batch["runs"]["D00"])
    summary = await run_batch_water_ladders(batch["batch_id"])
    record = _record((await _anchors(async_session_factory, batch))["r3"])
    assert record["lines_rewritten"] == 23
    assert record["rows_kept"] == {"hand_line": 1, "imported": 1, "no_row": 20}
    assert summary["rows_kept"]["hand_line"] == 1
    message = batch_water_ladder.measuring_outcome(summary, batch["batch_id"])
    assert "1 isotope peak assigned by hand kept as assigned" in message["message"]

    rows = await _run_rows(async_session_factory, batch["runs"]["H00"])
    assert rows["r3"].role == "reagent"
    hand = rows["r3b"]
    assert (hand.role, hand.assigned_formula, hand.tier, hand.source) == (
        "iso_child",
        F3,
        "assigned",
        "manual",
    )
    assert hand.owner_peak_assignment_id is None
    assert hand.provenance["manual"]["detached_from"] == rows["r3"].peak_assignment_id
    assert "batch_written_before" not in hand.provenance
    member = (await _members(async_session_factory, ids["r3b"]))[samples["H00"]]
    assert member.role == role_code("iso_child")
    assert member.owner_batch_peak_id is None
    assert member.batch_written is None
    # The run's own line in another in-app sample is rewritten as today.
    other = await _run_rows(async_session_factory, batch["runs"]["D00"])
    assert other["r3b"].role == "reagent"
    assert other["r3b"].owner_peak_assignment_id == other["r3"].peak_assignment_id

    # The rung's record comes off and its claims are withdrawn.
    await batch_water_ladder._clear_stale_records(batch["batch_id"], set())
    rows = await _run_rows(async_session_factory, batch["runs"]["H00"])
    assert (rows["r3"].role, rows["r3"].assigned_formula) == ("M0", F3)
    assert rows["r3b"].owner_peak_assignment_id == before["r3"].peak_assignment_id
    assert rows["r3b"].provenance["manual"]["action"] == "set_assignment"
    member = (await _members(async_session_factory, ids["r3b"]))[samples["H00"]]
    assert member.owner_batch_peak_id == ids["r3"]
    assert member.role == role_code("iso_child")
    # The run's own line is put back as it read, not linked as a hand line.
    other = (await _run_rows(async_session_factory, batch["runs"]["D00"]))["r3b"]
    assert other.provenance == other_before["r3b"].provenance
    assert other.owner_peak_assignment_id == other_before["r3"].peak_assignment_id


async def test_the_profile_is_resolved_on_a_sample_of_the_partition(
    async_session_factory, ladder_batch, tof
):
    batch = ladder_batch
    tof.clear()
    await run_batch_water_ladders(batch["batch_id"])
    assert len(tof) == 1
    assert tof[0] == min(batch["samples"].values())


async def test_a_partition_no_profile_resolves_reads_no_ladder(
    async_session_factory, ladder_batch, monkeypatch
):
    async def unresolved(sample_item_id, config):
        raise KeyError("no profile")

    monkeypatch.setattr(batch_water_ladder, "_mode_chemistry", unresolved)
    summary = await run_batch_water_ladders(ladder_batch["batch_id"])
    (part,) = summary["partitions"]
    assert part["profile"] is None
    assert part["cores"] == []
    assert summary["claimed"] == 0


async def test_the_known_species_decision_reads_a_ladders_claim_as_the_batchs(
    async_session_factory, ladder_batch
):
    batch = ladder_batch
    await run_batch_water_ladders(batch["batch_id"])
    async with async_session_factory() as session:
        marks = await _row_marks(session, batch["batch_id"], [batch["ids"]["r3"]])
    (reading, _, on_the_batchs_word) = marks.rows[
        (batch["ids"]["r3"], batch["samples"]["H00"])
    ]
    assert reading[0] == "reagent"
    assert on_the_batchs_word is True


async def _decided_after(async_session_factory, batch):
    """Decide known species, and what r5's members and D00's row read then."""
    await run_batch_known_species(batch["batch_id"])
    anchors = await _anchors(async_session_factory, batch)
    members = await _members(async_session_factory, batch["ids"]["r5"])
    rows = await _run_rows(async_session_factory, batch["runs"]["D00"])
    return anchors, members, rows


async def test_known_species_decided_after_a_measurement_spreads_no_rung(
    async_session_factory, ladder_batch
):
    """Br-.(H2O)5 passed in the humid segment alone. Its claims there are the
    batch's word, whatever the sample's row - none, an import's or a
    rewritten one - so the decision counts no file's own test in them and
    the dry segment keeps its analyte."""
    batch, samples = ladder_batch, ladder_batch["samples"]
    await run_batch_water_ladders(batch["batch_id"])
    claimed = set(
        _record((await _anchors(async_session_factory, batch))["r5"])["claimed_samples"]
    )
    assert claimed == {samples[name] for name in HUMID if name != "H03"}

    anchors, members, rows = await _decided_after(async_session_factory, batch)
    decided = (anchors["r5"].provenance or {})["known_species"]
    assert decided["species"]["ion_formula"] == ion(5)
    assert decided["test_held"] == 0
    assert decided["verdict"] == "absent"
    assert decided["own_test_samples"] == []
    for name in DRY:
        assert members[samples[name]].role == role_code("M0")
    assert rows["r5"].assigned_formula == F5
    for name in HUMID:
        if name != "H03":
            assert members[samples[name]].role == role_code("reagent")


async def test_the_claims_stay_the_batchs_after_the_ladders_record_comes_off(
    async_session_factory, ladder_batch
):
    """The mark that the batch claimed a member lives on the member (MAS-891):
    with the rung's record taken off the batch peak, as a later measurement or
    a moved reading takes it off, the decision still reads the humid
    segment's claims as the batch's word and spreads no rung."""
    batch, samples = ladder_batch, ladder_batch["samples"]
    await run_batch_water_ladders(batch["batch_id"])
    rung = (await _anchors(async_session_factory, batch))["r5"]
    for name in HUMID:
        if name != "H03":
            member = (await _members(async_session_factory, batch["ids"]["r5"]))[
                samples[name]
            ]
            assert member.batch_written["stage"] == "water_ladders"
    async with async_session_factory() as session:
        anchor = await session.get(BatchPeak, rung.batch_peak_id)
        anchor.provenance = {
            k: v for k, v in (anchor.provenance or {}).items() if k != "water_ladder"
        }
        await session.commit()

    # The plan reads the mark off each member, as the write reads it again:
    # no humid member is a file's own test of the rung.
    loaded, by_anchor, claims = await _load_batch(batch["batch_id"])
    assert {
        by_anchor[rung.batch_peak_id][samples[name]].batch_stage
        for name in HUMID
        if name != "H03"
    } == {"water_ladders"}
    plan = plan_batch(loaded, by_anchor, claims)
    [planned] = [
        d
        for d in plan.decisions
        if d.row.batch_peak_id == rung.batch_peak_id and d.species.ion_formula == ion(5)
    ]
    assert planned.verdict.evidence.test_held == 0

    anchors, members, rows = await _decided_after(async_session_factory, batch)
    decided = (anchors["r5"].provenance or {})["known_species"]
    assert decided["test_held"] == 0
    assert decided["verdict"] == "absent"
    assert decided["own_test_samples"] == []
    for name in DRY:
        assert members[samples[name]].role == role_code("M0")
    assert rows["r5"].assigned_formula == F5


async def test_a_new_measurement_takes_off_a_record_a_recompute_kept_stale(
    async_session_factory, ladder_batch
):
    """A record a consensus recompute kept marked stale is still the
    measurement's own: the next measurement that no longer passes its rung
    takes it off, as it takes off a standing one. Eight humid samples are
    folded again without the rung's peak, so it no longer passes, and the
    record is then marked stale as a recompute marks one whose batch peak's
    reading moved."""
    batch = ladder_batch
    await run_batch_water_ladders(batch["batch_id"])
    gone = [name for name in HUMID if name not in batch["runs"]][-8:]
    for name in gone:
        await fold_sample_into_batch_peaks(
            batch["samples"][name],
            rows=[
                SimpleNamespace(**r)
                for r in _rows(batch["samples"][name], name)
                if r["sample_peak_id"] != "r5"
            ],
            persisted=False,
        )
    rung = (await _anchors(async_session_factory, batch))["r5"]
    async with async_session_factory() as session:
        anchor = await session.get(BatchPeak, rung.batch_peak_id)
        provenance = dict(anchor.provenance or {})
        provenance["water_ladder"] = {**provenance["water_ladder"], "stale": True}
        anchor.provenance = provenance
        await session.commit()
    await run_batch_water_ladders(batch["batch_id"], batch_peak_run_id="second")
    rung = (await _anchors(async_session_factory, batch))["r5"]
    assert "water_ladder" not in (rung.provenance or {})


async def test_a_rung_that_no_longer_passes_withdraws_its_claims(
    async_session_factory, ladder_batch
):
    """A later measurement that no longer passes Br-.(H2O)5 takes its record
    off and withdraws its claims (MAS-983, task 8): every humid sample's
    member the ladder rewrote reads again what it read before, and the
    measurement names the samples it put back, which the stage judges again.
    Eight humid samples are folded again without the rung's peak, so it is
    present in too few of the segment's samples to pass."""
    batch, samples = ladder_batch, ladder_batch["samples"]
    await run_batch_water_ladders(batch["batch_id"])
    claimed = {
        name
        for name in HUMID
        if (await _members(async_session_factory, batch["ids"]["r5"])).get(
            samples[name]
        )
        and (await _members(async_session_factory, batch["ids"]["r5"]))[
            samples[name]
        ].batch_written
    }
    assert claimed
    gone = [name for name in HUMID if name not in batch["runs"]][-8:]
    for name in gone:
        await fold_sample_into_batch_peaks(
            samples[name],
            rows=[
                SimpleNamespace(**r)
                for r in _rows(samples[name], name)
                if r["sample_peak_id"] != "r5"
            ],
            persisted=False,
        )
    summary = await run_batch_water_ladders(batch["batch_id"])
    rung = (await _anchors(async_session_factory, batch))["r5"]
    assert water_ladder_record_of(rung, stale=True) is None
    kept = claimed - set(gone)
    assert set(summary["restored_samples"]) == {samples[name] for name in kept}
    members = await _members(async_session_factory, batch["ids"]["r5"])
    for name in kept:
        member = members[samples[name]]
        assert member.batch_written is None
        assert member.role == role_code("unassigned")


async def test_a_second_measurement_keeps_the_claims_the_batchs(
    async_session_factory, ladder_batch
):
    """The second measurement finds every claim reading the rung already and
    rewrites none; its record still names them, so the decision after it
    spreads nothing either."""
    batch, samples = ladder_batch, ladder_batch["samples"]
    await run_batch_water_ladders(batch["batch_id"])
    await run_batch_water_ladders(batch["batch_id"], batch_peak_run_id="second")
    record = _record((await _anchors(async_session_factory, batch))["r5"])
    assert record["batch_peak_run_id"] == "second"
    assert record["displaced_members"] == {}
    assert set(record["claimed_samples"]) == {
        samples[name] for name in HUMID if name != "H03"
    }

    anchors, members, rows = await _decided_after(async_session_factory, batch)
    decided = (anchors["r5"].provenance or {})["known_species"]
    assert (decided["verdict"], decided["test_held"]) == ("absent", 0)
    for name in DRY:
        assert members[samples[name]].role == role_code("M0")
    assert rows["r5"].assigned_formula == F5


async def test_the_route_runs_it_as_a_batch_run(
    editor_client,
    guest_client,
    async_session_factory,
    ladder_batch,
    monkeypatch,
    only_its_own_stage,
):
    monkeypatch.setenv("MASCOPE_PEAK_ASSIGNMENT", "1")
    batch_id = ladder_batch["batch_id"]
    refused = await guest_client.post(
        f"/api/batch-peaks/batch/{batch_id}/measure-water-ladders"
    )
    assert refused.status_code == 403

    accepted = await editor_client.post(
        f"/api/batch-peaks/batch/{batch_id}/measure-water-ladders"
    )
    assert accepted.status_code == 202, accepted.text
    assert "please wait" in accepted.json()["message"]
    async with async_session_factory() as session:
        runs = (
            (
                await session.execute(
                    select(BatchPeakRun).where(BatchPeakRun.sample_batch_id == batch_id)
                )
            )
            .scalars()
            .all()
        )
    [run] = [run for run in runs if run.action == ACTION_WATER_LADDERS]
    assert run.status == "completed"
    assert run.is_current == 1
    step = step_outcome(run, "water_ladders")
    assert step["config"]["presence_share"] == 0.5
    assert step["data"]["rows_moved"] == 2
    anchors = await _anchors(async_session_factory, ladder_batch)
    assert _record(anchors["r3"])["batch_peak_run_id"] == run.batch_peak_run_id


async def test_the_route_refuses_while_another_run_rewrites_the_ledger(
    editor_client, ladder_batch, monkeypatch
):
    monkeypatch.setenv("MASCOPE_PEAK_ASSIGNMENT", "1")
    launched = []

    async def fake_task(**kwargs):
        launched.append(kwargs)

    monkeypatch.setattr(batch_peaks_routes, "assign_batch", fake_task)
    await start_run(ladder_batch["batch_id"], ACTION_WATER_LADDERS)
    response = await editor_client.post(
        f"/api/batch-peaks/batch/{ladder_batch['batch_id']}/measure-water-ladders"
    )
    assert response.status_code == 409, response.text
    assert launched == []


# --- the batch stages: one ledger whichever order the steps are pressed in ----

#: What a record says of its run rather than of the ledger: which run wrote it,
#: at which version, and what that run rewrote - whether it claimed, turned or
#: moved anything, and what the batch peak read before it. Two click orders
#: run a stage a different number of times, and a second measurement finds
#: its claims already in place, so these differ while every reading agrees.
_RUN_FIELDS = frozenset(
    {
        "batch_peak_run_id",
        "stamping_run_id",
        "version",
        "members_rewritten",
        "rows_rewritten",
        "lines_rewritten",
        "rows_kept",
        "displaced_members",
        "claimed",
        "turned",
        "moved_analyte",
        "read_before",
    }
)


def _says_of_its_run(key, names):
    """Whether a record's key is a field of its run: one of `_RUN_FIELDS`, or a
    timestamp, whose name holds `utc`. A key that is an id of the fixture (a
    sample's, keying a map such as `stamps`) is never one: an id is sixteen
    random letters and digits, and now and then holds `utc` (MAS-1219)."""
    if key in names:
        return False
    return key in _RUN_FIELDS or "utc" in key


def _what_it_says(record, names):
    """A record as it reads, every id in it by the fixture's name: two copies
    of the batch hold the same peaks and samples under other ids."""
    if isinstance(record, dict):
        return {
            names.get(key, key): _what_it_says(value, names)
            for key, value in record.items()
            if not _says_of_its_run(key, names)
        }
    if isinstance(record, list):
        # In the order the copy's ids sort in, which is no order of the batch.
        return sorted((_what_it_says(value, names) for value in record), key=repr)
    if isinstance(record, str):
        return names.get(record, record)
    return record


async def _ledger(session_factory, batch):
    """The batch ledger by the fixture's names: each batch peak's reading,
    its records as they read, and each member's reading and batch mark."""
    anchors = await _anchors(session_factory, batch)
    key_of = {anchor.batch_peak_id: key for key, anchor in anchors.items()}
    name_of = {sample: name for name, sample in batch["samples"].items()}
    ledger = {}
    for key, anchor in anchors.items():
        members = await _members(session_factory, anchor.batch_peak_id)
        ledger[key] = {
            "reads": (
                anchor.consensus_role,
                anchor.consensus_formula,
                anchor.consensus_ion_formula,
                anchor.consensus_tier,
                key_of.get(anchor.isotopologue_of),
            ),
            "records": _what_it_says(
                {
                    k: v
                    for k, v in (anchor.provenance or {}).items()
                    if isinstance(v, dict)
                },
                {**key_of, **name_of},
            ),
            "members": sorted(
                (
                    name_of[m.sample_item_id],
                    m.role,
                    m.candidate,
                    m.tier,
                    (m.batch_written or {}).get("stage"),
                )
                for m in members.values()
            ),
        }
    return ledger


async def test_the_ledger_reader_keeps_an_id_that_holds_utc():
    """A map keyed by sample ids reads whole when an id holds `utc`, while the
    record's own run fields and timestamps still drop out (MAS-1219: the
    two-click test once lost one sample's stamp to a random id)."""
    plain, unlucky = gen_id(), "Ab3utcXy9" + gen_id()[:7]
    record = {
        "stamps": {plain: "picker", unlucky: "predicted"},
        "n_predicted": 1,
        "computed_utc": "2026-11-24T05:00:00+00:00",
        "stamping_run_id": gen_id(),
        "version": 3,
    }

    read = _what_it_says(record, {plain: "H01", unlucky: "H03"})

    assert read == {
        "stamps": {"H01": "picker", "H03": "predicted"},
        "n_predicted": 1,
    }


async def test_two_click_orders_leave_one_ledger(
    async_session_factory, pa_test_data, tof
):
    """The steps pressed in two different orders on two copies of one batch
    leave one ledger (MAS-983): each step's button starts the batch stages at
    its own, or at the first stage before it that is not current, so no stage
    ever runs on what an earlier one has not settled. Pressed alone, *Decide
    known species* before the water ladders claimed the humid segment's rung
    for another source ion on one file's word, and the ladder that ran after
    it found the rung taken."""
    from mascope_backend.api.new.peak_assignments.batch_stages import assign_batch

    clicked = {}
    for order in (
        ("co_variation", "known_species", "water_ladders"),
        ("water_ladders", "co_variation", "known_species"),
    ):
        batch = await _seed(async_session_factory, pa_test_data)
        for stage in order:
            await assign_batch(sample_batch_id=batch["batch_id"], from_stage=stage)
        clicked[order] = await _ledger(async_session_factory, batch)
    first, second = clicked.values()
    # The batch's own claims are there to agree on: the rungs the ladder
    # claimed, and the source ions the decision read present.
    assert first["r3"]["reads"][:3] == ("reagent", None, ion(3))
    assert first["r5"]["records"]["known_species"]["verdict"] == "absent"
    assert first == second


async def test_a_refolded_sample_leaves_the_stages_stale_and_the_pass_claims_it_again(
    async_session_factory, ladder_batch, only_these_stages
):
    """A sample folded in again reads its own run's rows, the rung's claim
    on it gone: every stage is stale, and the next pass, started where the
    first stale stage is, claims the rung in it again (MAS-983's Verify)."""
    from mascope_backend.api.new.peak_assignments.batch_stages import (
        assign_batch,
        stage_standing,
    )

    only_these_stages("water_ladders", "known_species")
    batch, samples, ids = ladder_batch, ladder_batch["samples"], ladder_batch["ids"]
    await assign_batch(sample_batch_id=batch["batch_id"])
    sample = samples["H05"]
    claimed = (await _members(async_session_factory, ids["r3"]))[sample]
    assert claimed.role == role_code("reagent")
    assert claimed.batch_written["stage"] == "water_ladders"

    await fold_sample_into_batch_peaks(
        sample,
        rows=[SimpleNamespace(**r) for r in _rows(sample, "H05")],
        persisted=False,
    )
    refolded = (await _members(async_session_factory, ids["r3"]))[sample]
    assert refolded.role == role_code("M0")
    assert refolded.batch_written is None
    standing = await stage_standing(batch["batch_id"])
    assert {e["stale_reason"] for e in standing["stages"]} == {"fold"}

    outcome = await assign_batch(sample_batch_id=batch["batch_id"])
    assert outcome["status"] == "success"
    restored = (await _members(async_session_factory, ids["r3"]))[sample]
    assert restored.role == role_code("reagent")
    assert restored.batch_written["stage"] == "water_ladders"
    assert (await stage_standing(batch["batch_id"]))["stale_stages"] == []


# --- a sample's run reads the rungs (MAS-985) --------------------------------------

#: A sample's run of the bromide source, the known set alone.
BROMIDE_RUN = PeakAssignmentConfig(run_untargeted=False, profile="BR")


def _stub_a_run(monkeypatch):
    """What a sample's run reads of its file, canned: every peak of the fixture
    at the height its rows give, the suite's mechanism, a TOF's file, and a
    known set that commits nothing, so every rung a run claims is its own
    pre-pass's or its batch's."""
    heights = {
        row["sample_peak_id"]: row["sample_peak_intensity"] for row in _rows("s", "H04")
    }

    def peaks_of(sample_item_id):
        return frame((peak, mz, heights[peak]) for peak, mz in MZ.items())

    stub_sample_reads(monkeypatch, peaks_of, [mechanism_row(NOTATION, MECH)])
    stub_known_set(monkeypatch, lambda sample_item_id, run_id: [])
    monkeypatch.setattr(stage_resolve, "get_instrument_type", lambda filename: "tof")


async def _add_sample(async_session_factory, batch, name, acquired):
    """A sample of the batch acquired at ``acquired``, not folded yet."""
    sample_file_id, sample_item_id = gen_id(), gen_id()
    async with async_session_factory() as session:
        session.add(
            SampleFile(
                sample_file_id=sample_file_id,
                filename=f"tof-ladder-{name}-{sample_file_id}.zarr",
                instrument="tof-test",
                datetime=acquired.replace(tzinfo=None),
                datetime_utc=acquired,
                length=60.0,
                range=[30.0, 500.0],
                polarity="-",
            )
        )
        session.add(
            SampleItem(
                sample_item_id=sample_item_id,
                sample_batch_id=batch["batch_id"],
                sample_file_id=sample_file_id,
                sample_item_name=f"Water ladders {name}",
                sample_item_type="sample",
                polarity="-",
                sample_item_utc_created=datetime.now(timezone.utc),
            )
        )
        await session.commit()
    return sample_item_id


def _claimed_on_the_ladder(ctx):
    """Peak -> what a pass's row of a rung it claimed on the batch's water
    ladder records; a rung's line, which cites the ladder too, is left out."""
    return {
        row["sample_peak_id"]: row["provenance"]["reagent"]["batch_water_ladder"]
        for row in ctx.reagent_rows
        if row["provenance"]["reagent"].get("reason") == "batch_water_ladder"
        and row["owner_peak_assignment_id"] is None
    }


async def test_a_samples_next_run_claims_the_rungs_its_segment_passed(
    async_session_factory, ladder_batch, monkeypatch, only_these_stages
):
    """A sample assigned again claims the rungs its batch passed in the
    segment it was acquired in, where its own pre-pass did not, each row
    citing the measurement; a sample of the other segment claims only the
    rungs that passed there; and the run records the version it read
    (MAS-887's and MAS-985's Verify)."""
    from mascope_backend.api.new.peak_assignments.batch_stages import (
        assign_batch,
        stage_standing,
    )

    only_these_stages("water_ladders")
    _stub_a_run(monkeypatch)
    batch, samples = ladder_batch, ladder_batch["samples"]
    await assign_batch(sample_batch_id=batch["batch_id"])
    [ladder] = [
        e
        for e in (await stage_standing(batch["batch_id"]))["stages"]
        if e["stage"] == "water_ladders"
    ]

    humid = await run_sample(samples["H04"], BROMIDE_RUN)
    dry = await run_sample(samples["D04"], BROMIDE_RUN)

    claimed = _claimed_on_the_ladder(humid)
    # Its own pre-pass claims Br- and the hydrates the library names; the
    # batch's word the rest of the humid segment's ladder.
    assert {"r3", "r4", "r5"} <= set(claimed)
    assert not {"core", "r1", "r2"} & set(claimed)
    rows = {row["sample_peak_id"]: row for row in humid.reagent_rows}
    assert rows["r4"]["ion_formula"] == ion(4)
    assert rows["r4"]["provenance"]["reagent"]["ion"] == "[Br+4xH2O]-"
    assert claimed["r4"]["segment"] == 1
    assert claimed["r4"]["batch_peak_id"] == batch["ids"]["r4"]
    assert claimed["r4"]["version"] == ladder["version"]
    # A rung's 81Br line is claimed with it, owned by its row.
    assert rows["r4b"]["owner_peak_assignment_id"] == rows["r4"]["peak_assignment_id"]
    assert rows["r4b"]["isotope_label"] == "81Br"
    # The dry segment passed its ladder to the third hydrate.
    assert set(_claimed_on_the_ladder(dry)) == {"r3"}
    assert _claimed_on_the_ladder(dry)["r3"]["segment"] == 0

    # The run records the version it read; the ledger reads the rungs too.
    async with async_session_factory() as session:
        config = (await session.get(PeakAssignmentRun, humid.run_id)).config
    read = config["batch_decisions"]["stages"]["water_ladders"]
    assert read["version"] == ladder["version"]
    assert read["records"] >= 3
    assert read["record_versions"] == [ladder["version"]]
    assert config["batch_decisions"]["applied"]["claimed"]["batch_water_ladder"] >= 3
    members = await _members(async_session_factory, batch["ids"]["r4"])
    assert members[samples["H04"]].role == role_code("reagent")


async def test_a_sample_folded_in_claims_the_rungs_of_its_segment_and_one_outside_none(
    async_session_factory, ladder_batch, monkeypatch, only_these_stages
):
    """A sample folded in after the measurement, acquired inside the humid
    segment, claims its rungs; one acquired between the two segments, or after
    the last, claims none: a rung is evidence about the segment it was
    measured in (decided 2026-11-17)."""
    from mascope_backend.api.new.peak_assignments.batch_stages import assign_batch

    only_these_stages("water_ladders")
    _stub_a_run(monkeypatch)
    batch = ladder_batch
    await assign_batch(sample_batch_id=batch["batch_id"])
    humid_start = datetime(2026, 11, 12, 13, 0, tzinfo=timezone.utc)
    inside = await _add_sample(
        async_session_factory, batch, "N-in", humid_start + timedelta(minutes=35)
    )
    between = await _add_sample(
        async_session_factory,
        batch,
        "N-gap",
        humid_start - timedelta(hours=1, minutes=30),
    )
    after = await _add_sample(
        async_session_factory, batch, "N-after", humid_start + timedelta(hours=6)
    )

    folded = await fold_sample(inside, BROMIDE_RUN)
    assert {"r3", "r4", "r5"} <= set(_claimed_on_the_ladder(folded))
    members = await _members(async_session_factory, batch["ids"]["r5"])
    assert members[inside].role == role_code("reagent")
    for outside in (between, after):
        ctx = await fold_sample(outside, BROMIDE_RUN)
        assert _claimed_on_the_ladder(ctx) == {}
        members = await _members(async_session_factory, batch["ids"]["r4"])
        assert members[outside].role != role_code("reagent")


async def test_a_samples_run_claims_a_rung_once_where_the_fold_split_its_trace(
    async_session_factory, ladder_batch, monkeypatch, only_these_stages
):
    """Two batch peaks of one rung's trace both carry its record: the run
    claims the ion once, read off the one its segment's spectra hold most,
    whichever comes first or last by id."""
    from mascope_backend.api.controllers.samples.lib.samples_fetch import fetch_sample
    from mascope_backend.api.new.peak_assignments.batch_decisions import rungs_for
    from mascope_backend.api.new.peak_assignments.batch_stages import assign_batch

    only_these_stages("water_ladders")
    batch = ladder_batch
    await assign_batch(sample_batch_id=batch["batch_id"])
    async with async_session_factory() as session:
        rung = await session.get(BatchPeak, batch["ids"]["r4"])
        record = _record(rung)
        faint = [
            {**entry, "presence": 0.01} if entry["segment"] == 1 else entry
            for entry in record["segments"]
        ]
        for i, key in enumerate(("!" + gen_id(15), "~" + gen_id(15))):
            twin = BatchPeak(
                **{
                    column.name: getattr(rung, column.name)
                    for column in BatchPeak.__table__.columns
                }
            )
            twin.batch_peak_id = key
            twin.mz = rung.mz * (1 + (i + 1) * 3e-6)
            twin.provenance = {
                **(rung.provenance or {}),
                "water_ladder": {**record, "segments": faint},
            }
            session.add(twin)
        await session.commit()

    rungs = await rungs_for(await fetch_sample(batch["samples"]["H04"]), "BR")

    fourth = [one for one in rungs if one.cluster == BROMIDE.rung(4)]
    assert [one.record["batch_peak_id"] for one in fourth] == [batch["ids"]["r4"]]


async def test_a_samples_run_reads_no_rung_of_another_partition(
    async_session_factory, ladder_batch, only_these_stages
):
    """A rung recorded on a batch peak of another partition - another
    ionization mode, or another intensity variable - is another source's
    measurement: the sample's run reads only its own partition's."""
    from mascope_backend.api.controllers.samples.lib.samples_fetch import fetch_sample
    from mascope_backend.api.new.peak_assignments.batch_decisions import rungs_for
    from mascope_backend.api.new.peak_assignments.batch_stages import assign_batch

    only_these_stages("water_ladders")
    batch = ladder_batch
    await assign_batch(sample_batch_id=batch["batch_id"])
    async with async_session_factory() as session:
        rung = await session.get(BatchPeak, batch["ids"]["r4"])
        record = _record(rung)
        brighter = [{**entry, "presence": 1.0} for entry in record["segments"]]
        twin = BatchPeak(
            **{
                column.name: getattr(rung, column.name)
                for column in BatchPeak.__table__.columns
            }
        )
        twin.batch_peak_id = "!" + gen_id(15)
        twin.intensity_variable = "another_variable"
        twin.provenance = {
            **(rung.provenance or {}),
            "water_ladder": {**record, "segments": brighter},
        }
        session.add(twin)
        await session.commit()

    rungs = await rungs_for(await fetch_sample(batch["samples"]["H04"]), "BR")

    fourth = [one for one in rungs if one.cluster == BROMIDE.rung(4)]
    assert [one.record["batch_peak_id"] for one in fourth] == [batch["ids"]["r4"]]
