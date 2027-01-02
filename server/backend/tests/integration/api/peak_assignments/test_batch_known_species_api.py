"""Integration tests for the batch's known-species decision (step 4.2h).

Seeds a batch of six samples folded into the ledger, two from in-app runs of
their own (S00, S02), one from an imported run (S01) and three from rows no
run holds. The urea monomer is claimed in every sample; the urea trimer is
claimed in one sample only (S02) and read as an analyte, with its 13C line,
or left unread in four others; a hydronium hydrate is claimed in one sample
alone; a listed siloxane is committed from its list in two samples, read as
another compound in two more (one of them by hand, one with an isotope line
of its own) and left unread in one. The verdict is the library's
(``test_known_species.py``) and the plan the pure tests'
(``unit/.../test_batch_known_species.py``); what is proven here is the
batch-level contract: the species claimed and recorded, the members and the
in-app runs' rows rewritten and the import's left, the lines going with a
library ion, the holds recorded with each file's reading, the consensus
keeping the record through a recompute and a re-fold, a new decision
replacing every record, the ledger and an earlier run's snapshot serving it,
a sample's next run taking the batch's word, and the route running it as a
batch run. See ``batch_known_species.py``.
"""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio
from pass_runs import step_outcome  # the tests root, on sys.path
from sqlalchemy import delete, select, update
from stage_stubs import (  # the tests root, on sys.path
    frame,
    run_sample,
    stub_known_set,
    stub_sample_reads,
    stub_seeded_scorer,
)
from stage_stubs import mechanism as mechanism_row

from mascope_backend.api.controllers.samples.lib.samples_fetch import fetch_sample
from mascope_backend.api.new.peak_assignments import (
    batch_known_species,
    batch_peaks_routes,
    batch_rejudge,
    pipeline,
    relevel,
    stage_resolve,
)
from mascope_backend.api.new.peak_assignments.batch_decisions import (
    control_source_claims,
)
from mascope_backend.api.new.peak_assignments.batch_known_species import (
    run_batch_known_species,
)
from mascope_backend.api.new.peak_assignments.batch_peaks import (
    candidate_index,
    mark_member,
    resolve_candidate,
    restore_marked,
    role_code,
    tier_code,
)
from mascope_backend.api.new.peak_assignments.batch_peaks_controller import (
    fold_sample_into_batch_peaks,
    recompute_batch_consensus,
)
from mascope_backend.api.new.peak_assignments.batch_runs import (
    ACTION_KNOWN_SPECIES,
    complete_run,
    start_run,
)
from mascope_backend.api.new.peak_assignments.batch_shared_readings import (
    shared_reading_of,
)
from mascope_backend.api.new.peak_assignments.batch_stages import assign_batch
from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
from mascope_backend.api.new.peak_assignments.identification_level import hand_level
from mascope_backend.api.new.peak_assignments.known_species import batch_species_for
from mascope_backend.api.new.peak_assignments.row_terms import MEASUREMENT_MODEL_KEY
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
    TargetCompound,
)
from mascope_backend.db.id import gen_id
from mascope_tools.composition.reagents import ion_mz


pytestmark = pytest.mark.asyncio

#: A mechanism no other suite names: the mechanism table's notations are
#: unique, and the integration database is shared by the whole run.
MECH, NOTATION = "mech-known-h", "[M+H]+ (known species test)"

N_SAMPLES = 6
#: The samples folded from in-app runs of their own, and the one folded from
#: an imported run.
RUN_SAMPLES, IMPORT_SAMPLE = ("S00", "S02"), "S01"

MONOMER, TRIMER, HYDRATE = "CH5N2O+", "C3H13N6O3+", "H5O2+"
D4, D4_ION, OTHER = "C8H24O4Si4", "C8H25O4Si4+", "C9H24N2O4Si3"
IDENTITIES = [
    {
        "name": "octamethylcyclotetrasiloxane",
        "source": "cyclic siloxanes",
        "xrefs": {"tags": ["background"]},
    }
]

#: Peak id -> its m/z.
MZ = {
    "m": 61.03964,
    "t": 181.10437,
    "t13": 182.10773,
    "h": 37.02841,
    "d": 297.08246,
    "d13": 298.08582,
    "a": 215.12779,
}


def _reagent(ion, label):
    return dict(
        role="reagent",
        assigned_formula=None,
        ion_formula=ion,
        ionization_mechanism_id=None,
        source="reagent",
        tier="unassigned",
        fit_score=None,
        provenance={"reagent": {"ion": label, "kind": "cluster", "family": "reagent"}},
    )


def _analyte(formula, ion, *, tier="assigned", fit=0.9, source="untargeted", **extra):
    return {
        "role": "M0",
        "assigned_formula": formula,
        "ion_formula": ion,
        "ionization_mechanism_id": MECH,
        "source": source,
        "tier": tier,
        "fit_score": fit,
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
    listed = _analyte(
        D4, D4_ION, source="database", provenance={"reference_identities": IDENTITIES}
    )
    readings = {
        "m": _reagent(MONOMER, "[CH4N2O+H]+"),
        "a": _analyte("C10H14O4", "C10H15O4+"),
    }
    readings["t"] = {
        "S02": _reagent(TRIMER, "[(CH4N2O)3+H]+"),
        "S03": UNREAD,
        "S05": None,
    }.get(name, _analyte("C3H12N6O3", TRIMER))
    if name == "S00":
        readings["t13"] = {
            **_analyte("C3H12N6O3", "[13C]C2H13N6O3+"),
            "role": "iso_child",
            "isotope_label": "13C",
            "owner": "t",
        }
    if name == "S03":
        readings["h"] = _reagent(HYDRATE, "[H3O+H2O]+")
    readings["d"] = {
        "S00": listed,
        "S01": _analyte(OTHER, D4_ION, fit=0.5, source="manual"),
        "S02": _analyte(OTHER, D4_ION, tier="candidate", fit=0.5),
        "S03": listed,
        "S04": _analyte(D4, D4_ION, tier="below_assignability", fit=0.4),
        "S05": _analyte(OTHER, D4_ION, fit=0.5),
    }[name]
    if name == "S04":
        # Its own reading of the siloxane, below candidate, with its own line.
        readings["d13"] = {
            **_analyte(D4, "[13C]C7H25O4Si4+", tier="below_assignability", fit=0.4),
            "role": "iso_child",
            "isotope_label": "13C",
            "owner": "d",
        }
    if name == "S05":
        readings["d13"] = {
            **_analyte(OTHER, "[13C]C8H25N2O4Si3+", fit=0.5),
            "role": "iso_child",
            "isotope_label": "13C",
            "owner": "d",
        }
    return {peak: reading for peak, reading in readings.items() if reading}


def _rows(sample_item_id, name, *, run_id=None, overrides=None):
    ids = {peak: gen_id(32) for peak in MZ}
    rows = []
    for peak, reading in _readings(name).items():
        reading = {**reading, **(overrides or {}).get(peak, {})}
        owner = reading.pop("owner", None)
        rows.append(
            {
                "peak_assignment_id": ids[peak],
                "peak_assignment_run_id": run_id or f"fold-{sample_item_id}",
                "sample_item_id": sample_item_id,
                "sample_peak_id": peak,
                "sample_peak_mz": MZ[peak],
                "sample_peak_intensity": 1e5 * (1 + int(name[1:])),
                "mz_error_ppm": 0.1,
                "isotope_label": None,
                "owner_peak_assignment_id": ids[owner] if owner else None,
                **reading,
            }
        )
    return rows


async def _seed(async_session_factory, pa_test_data, overrides=None):
    now = datetime.now(timezone.utc)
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
                sample_batch_name=f"Known species {batch_id}",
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
        for i in range(N_SAMPLES):
            name = f"S{i:02d}"
            sample_file_id, sample_item_id = gen_id(), gen_id()
            session.add(
                SampleFile(
                    sample_file_id=sample_file_id,
                    filename=f"orbi-known-{name}-{sample_file_id}.zarr",
                    instrument="orbi-test",
                    datetime=datetime(2026, 11, 12, 0, i, 0),
                    datetime_utc=now,
                    length=60.0,
                    range=[30.0, 500.0],
                    polarity="+",
                )
            )
            session.add(
                SampleItem(
                    sample_item_id=sample_item_id,
                    sample_batch_id=batch_id,
                    sample_file_id=sample_file_id,
                    sample_item_name=f"Known species {name}",
                    sample_item_type="sample",
                    polarity="+",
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
            for row in _rows(
                samples[name],
                name,
                run_id=run_id,
                overrides=(overrides or {}).get(name),
            ):
                session.add(PeakAssignment(**row))
        await session.commit()
    for i in range(N_SAMPLES):
        name = f"S{i:02d}"
        if name in runs:
            folded = await fold_sample_into_batch_peaks(samples[name])
        else:
            folded = await fold_sample_into_batch_peaks(
                samples[name],
                rows=[SimpleNamespace(**r) for r in _rows(samples[name], name)],
                persisted=False,
            )
        assert folded is not None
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
async def known_batch(async_session_factory, pa_test_data):
    return await _seed(async_session_factory, pa_test_data)


# The record is read off the stored provenance by the name the decision
# writes, not through the constant: a renamed key orphans every record a
# server already holds.
def _record(anchor):
    return (anchor.provenance or {}).get("known_species")


def _stub_the_stage_list(monkeypatch, errors_by_peak, fits_by_peak=None):
    """What a sample's judging reads, canned: every peak of the fixture, the
    suite's mechanism, and a seeded scorer that pairs each proposed reading
    to its peak at the given m/z error (0.2 ppm by default) and fit (0.9 by
    default)."""
    by_formula = {
        reading["assigned_formula"]: peak
        for name in ("S00", "S04")
        for peak, reading in _readings(name).items()
        if reading.get("role") == "M0" and reading.get("assigned_formula")
    }

    def peaks_of(sample_item_id):
        return frame((peak, mz, 1e5) for peak, mz in MZ.items())

    async def match_params(sample_item_id):
        return SimpleNamespace(isotope_abundance_threshold=0.01, mz_tolerance=50)

    async def seeded(sample, seeds, params, **kwargs):
        ion_by_seed, fit_by_ion, errors = {}, {}, {}
        for formula, mechanism in seeds:
            peak = by_formula.get(formula)
            if peak is None:
                continue
            ion = f"ion-{formula}"
            ion_by_seed[(formula, mechanism)] = ion
            fit_by_ion[ion] = (fits_by_peak or {}).get(peak, 0.9)
            errors[(ion, peak)] = {"mz_error_ppm": errors_by_peak.get(peak, 0.2)}
        return ion_by_seed, fit_by_ion, errors, None

    stub_sample_reads(monkeypatch, peaks_of, [mechanism_row(NOTATION, MECH)])
    monkeypatch.setattr(stage_resolve, "default_match_params", match_params)
    stub_seeded_scorer(monkeypatch, seeded, peaks_of)


async def test_a_claim_on_a_reading_below_candidate_goes_through_the_caps(
    async_session_factory, known_batch, monkeypatch, only_its_own_stage
):
    """Run as a batch stage, the decision's claims are judged again as a run
    judges them (MAS-983): proposed at candidate, the batch's word, and then
    asked every rule a run's reading is asked. Measured 40 ppm off against the
    measurement model its sample's run recorded, the gate holds S02's claim
    below assignability, where a step that set the tier directly put it at
    candidate; S04, whose run recorded none, keeps the batch's candidate."""
    samples, ids = known_batch["samples"], known_batch["ids"]
    async with async_session_factory() as session:
        await session.execute(
            update(PeakAssignmentRun)
            .where(
                PeakAssignmentRun.peak_assignment_run_id == known_batch["runs"]["S02"]
            )
            .values(
                config={
                    MEASUREMENT_MODEL_KEY: {
                        "version": 2,
                        "mu_ppm": 0.0,
                        "mu_source": "fitted",
                        "sigma_ppm": 0.1,
                        "fallback_sigma_ppm": 0.54,
                    }
                }
            )
        )
        await session.commit()
    _stub_the_stage_list(monkeypatch, {"d": 40.0})
    outcome = await assign_batch(
        sample_batch_id=known_batch["batch_id"], from_stage="known_species"
    )
    [stage] = outcome["data"]["stages"]
    assert stage["outcomes"][-1]["data"]["samples_judged"] >= 2
    members = await _members(async_session_factory, ids["d"])
    gated = members[samples["S02"]]
    assert gated.tier == tier_code("below_assignability")
    assert gated.batch_written["stage"] == "known_species"
    assert members[samples["S04"]].tier == tier_code("candidate")


async def test_a_sample_with_no_run_serves_the_level_a_pass_states(
    guest_client,
    async_session_factory,
    known_batch,
    monkeypatch,
    only_its_own_stage,
):
    """MAS-1343: S04 was folded with no run. After a pass its ledger serves a
    level with its evidence and lift, marked the batch's, for the reading the
    stage wrote and for one the fold did, and the batch peak's members' levels
    count it. S02 has a run, so its members take none."""
    samples, ids = known_batch["samples"], known_batch["ids"]
    _stub_the_stage_list(monkeypatch, {})
    anchor_before = (await _anchors(async_session_factory, known_batch))["a"]
    vote_before = (
        anchor_before.consensus_tier,
        anchor_before.support_fraction,
        (anchor_before.provenance or {}).get("winner_evidence_share"),
    )

    outcome = await assign_batch(
        sample_batch_id=known_batch["batch_id"], from_stage="known_species"
    )

    [stage] = outcome["data"]["stages"]
    assert stage["outcomes"][-1]["data"]["levels_written"] >= 2
    body = (
        await guest_client.get(f"/api/peak-assignments/sample/{samples['S04']}")
    ).json()
    rows = {row["batch_peak_id"]: row for row in body["data"]}
    for key in ("a", "d"):
        shown = rows[ids[key]]["batch_level"]
        assert shown["level"] and shown["lift"] and shown["about"] == "member"
        assert "stated by a pass of the batch" in shown["evidence"]
        assert rows[ids[key]]["level"] is None
    written = rows[ids["d"]]["batch_level"]["evidence"]
    assert "the batch's known_species decision" in written

    ledger = (
        await guest_client.get(f"/api/batch-peaks/batch/{known_batch['batch_id']}")
    ).json()["data"]
    counted = {row["batch_peak_id"]: row["member_levels"] for row in ledger}
    assert sum(counted[ids["d"]].values()) >= 1
    members = await _members(async_session_factory, ids["a"])
    assert members[samples["S04"]].level is not None
    assert members[samples["S02"]].level is None
    # The level counts in no vote: the consensus it did not rewrite is as it was.
    after = (await _anchors(async_session_factory, known_batch))["a"]
    assert vote_before == (
        after.consensus_tier,
        after.support_fraction,
        (after.provenance or {}).get("winner_evidence_share"),
    )


async def test_a_member_pinned_while_its_sample_is_judged_takes_no_level(
    async_session_factory, known_batch, monkeypatch, only_its_own_stage
):
    """What was judged is the reading the member carried before. A pin that
    lands meanwhile takes the level off, and the judging of the reading it
    replaced does not put one back; a member left alone takes its own."""
    sample, ids = known_batch["samples"]["S04"], known_batch["ids"]
    _stub_the_stage_list(monkeypatch, {})
    await assign_batch(
        sample_batch_id=known_batch["batch_id"], from_stage="known_species"
    )
    judge = batch_rejudge.run_stages

    async def judge_while_pinned(ctx):
        ctx = await judge(ctx)
        async with async_session_factory() as session:
            anchor = await session.get(BatchPeak, ids["a"])
            member = (
                await session.execute(
                    select(BatchPeakOccurrence).where(
                        BatchPeakOccurrence.batch_peak_id == ids["a"],
                        BatchPeakOccurrence.sample_item_id == sample,
                    )
                )
            ).scalar_one()
            entry = resolve_candidate(anchor.candidates, member.candidate)
            anchor.candidates = [*anchor.candidates, {**entry, "formula": "C2H2"}]
            mark_member(member, None)
            member.candidate = len(anchor.candidates) - 1
            other = (
                await session.execute(
                    select(BatchPeakOccurrence).where(
                        BatchPeakOccurrence.batch_peak_id == ids["d"],
                        BatchPeakOccurrence.sample_item_id == sample,
                    )
                )
            ).scalar_one()
            other.level = None
            await session.commit()
        return ctx

    monkeypatch.setattr(batch_rejudge, "run_stages", judge_while_pinned)
    counts = await batch_rejudge.rejudge_sample(
        known_batch["batch_id"], sample, PeakAssignmentConfig()
    )

    assert counts["levels_written"] >= 1
    pinned = (await _members(async_session_factory, ids["a"]))[sample]
    assert (pinned.level, pinned.level_evidence, pinned.level_lift) == (None,) * 3
    assert (await _members(async_session_factory, ids["d"]))[sample].level


async def _rewrite_while_judged(monkeypatch, session_factory, rewrite):
    """Have ``rejudge_sample``'s judging return as it does, then ``rewrite``
    the members in a session of its own before the judging writes, as a pin,
    a stage or a fold landing meanwhile does. The batch peaks recomputed are
    collected in the list returned."""
    judge = batch_rejudge.run_stages
    recompute = batch_rejudge._recompute_consensus
    recomputed: list[set] = []

    async def judge_then_rewrite(ctx):
        ctx = await judge(ctx)
        async with session_factory() as session:
            await rewrite(session)
            await session.commit()
        return ctx

    async def spy(session, touched, now):
        recomputed.append(set(touched))
        return await recompute(session, touched, now)

    monkeypatch.setattr(batch_rejudge, "run_stages", judge_then_rewrite)
    monkeypatch.setattr(batch_rejudge, "_recompute_consensus", spy)
    return recomputed


async def _member_of(session, batch_peak_id, sample_item_id):
    return (
        await session.execute(
            select(BatchPeakOccurrence).where(
                BatchPeakOccurrence.batch_peak_id == batch_peak_id,
                BatchPeakOccurrence.sample_item_id == sample_item_id,
            )
        )
    ).scalar_one()


async def _knock_off(session_factory, batch_peak_id, sample_item_id):
    async with session_factory() as session:
        member = await _member_of(session, batch_peak_id, sample_item_id)
        member.tier = tier_code("unassigned")
        await session.commit()


async def test_a_member_pinned_while_its_sample_is_judged_keeps_the_pins_tier(
    async_session_factory, known_batch, monkeypatch, only_its_own_stage
):
    """MAS-1394, the reviewer's repro (#3742): the batch peak is among the
    corroborated ones, and a pin lands on its member after the judging
    returned. The pin's tier stands, and the batch peak's consensus is not
    recomputed from the tier judged for the reading the pin replaced. Left
    alone, the same member takes that judged tier."""
    sample, ids = known_batch["samples"]["S04"], known_batch["ids"]
    batch_id, config = known_batch["batch_id"], PeakAssignmentConfig()
    corroborated = frozenset({ids["a"]})
    _stub_the_stage_list(monkeypatch, {})
    await assign_batch(sample_batch_id=batch_id, from_stage="known_species")

    # Left alone, a member knocked off takes the judged tier back.
    await _knock_off(async_session_factory, ids["a"], sample)
    alone = await batch_rejudge.rejudge_sample(
        batch_id, sample, config, corroborated=corroborated
    )
    judged = (await _members(async_session_factory, ids["a"]))[sample].tier
    assert judged != tier_code("unassigned")
    assert alone["members_moved"] >= 1

    async def pin(session):
        anchor = await session.get(BatchPeak, ids["a"])
        member = await _member_of(session, ids["a"], sample)
        entry = resolve_candidate(anchor.candidates, member.candidate)
        anchor.candidates = [*anchor.candidates, {**entry, "formula": "C2H2"}]
        mark_member(member, None)
        member.candidate = len(anchor.candidates) - 1
        member.tier = tier_code("unassigned")

    recomputed = await _rewrite_while_judged(monkeypatch, async_session_factory, pin)
    counts = await batch_rejudge.rejudge_sample(
        batch_id, sample, config, corroborated=corroborated
    )

    assert (await _members(async_session_factory, ids["a"]))[sample].tier == (
        tier_code("unassigned")
    )
    assert not any(ids["a"] in touched for touched in recomputed)
    assert counts["members_judged"] == alone["members_judged"] - 1


async def test_a_member_no_longer_the_batchs_while_judged_keeps_its_tier(
    async_session_factory, known_batch, monkeypatch, only_its_own_stage
):
    """MAS-1394: a fold replaces the member a stage wrote with its run's,
    reading the same, after the judging returned. Its anchor is no longer one
    the judging tiers, so the fold's tier stands. Left alone, the stage's
    member takes the judged tier."""
    sample, ids = known_batch["samples"]["S04"], known_batch["ids"]
    batch_id, config = known_batch["batch_id"], PeakAssignmentConfig()
    _stub_the_stage_list(monkeypatch, {})
    await assign_batch(sample_batch_id=batch_id, from_stage="known_species")
    assert (await _members(async_session_factory, ids["d"]))[sample].batch_written

    await _knock_off(async_session_factory, ids["d"], sample)
    alone = await batch_rejudge.rejudge_sample(batch_id, sample, config)
    assert (await _members(async_session_factory, ids["d"]))[sample].tier != (
        tier_code("unassigned")
    )

    async def fold(session):
        member = await _member_of(session, ids["d"], sample)
        member.batch_written = None
        member.tier = tier_code("unassigned")

    recomputed = await _rewrite_while_judged(monkeypatch, async_session_factory, fold)
    counts = await batch_rejudge.rejudge_sample(batch_id, sample, config)

    assert (await _members(async_session_factory, ids["d"]))[sample].tier == (
        tier_code("unassigned")
    )
    assert not any(ids["d"] in touched for touched in recomputed)
    assert counts["members_judged"] < alone["members_judged"]


async def test_a_claim_the_caps_let_stand_is_proposed_at_candidate(
    async_session_factory, known_batch, monkeypatch, only_its_own_stage
):
    """Measured on its mass, the reading below candidate is proposed at
    candidate, the batch's word, and the judging leaves it there. Its fit
    alone reads it below assignability: the batch's decision, not the
    evidence, is what puts it at candidate, and only a cap takes it lower."""
    samples, ids = known_batch["samples"], known_batch["ids"]
    _stub_the_stage_list(monkeypatch, {}, fits_by_peak={"d": 0.05})
    await assign_batch(
        sample_batch_id=known_batch["batch_id"], from_stage="known_species"
    )
    members = await _members(async_session_factory, ids["d"])
    assert members[samples["S04"]].tier == tier_code("candidate")


async def test_a_library_ion_in_most_samples_is_claimed_in_all_and_the_ledgers_agree(
    async_session_factory, known_batch
):
    batch, samples, ids = known_batch, known_batch["samples"], known_batch["ids"]
    before = await _anchors(async_session_factory, batch)
    assert before["t"].consensus_formula == "C3H12N6O3"
    summary = await run_batch_known_species(
        batch["batch_id"], batch_peak_run_id="run-known"
    )
    anchors = await _anchors(async_session_factory, batch)

    trimer = anchors["t"]
    assert trimer.consensus_role == "reagent"
    assert trimer.consensus_ion_formula == TRIMER
    assert trimer.consensus_formula is None
    record = _record(trimer)
    assert record["verdict"] == "present"
    assert record["species"]["kind"] == "library"
    assert record["species"]["label"] == "[(CH4N2O)3+H]+"
    assert (record["files"], record["present"], record["test_held"]) == (6, 5, 1)
    assert record["claimed"] is True
    assert record["members_rewritten"] == 4
    assert record["rows_rewritten"] == 1
    assert record["lines_rewritten"] == 1
    assert record["rows_kept"] == {"imported": 1, "no_row": 2}
    assert set(record["displaced_members"]) == {
        samples[name] for name in ("S00", "S01", "S03", "S04")
    }
    assert record["reads"]["role"] == "reagent"
    assert record["batch_peak_run_id"] == "run-known"
    for member in (await _members(async_session_factory, ids["t"])).values():
        assert member.role == role_code("reagent")
        assert member.tier == tier_code("unassigned")
        assert member.fit_score is None
    # Its line went with it, marked as the claim's, as the member is.
    line_member = (await _members(async_session_factory, ids["t13"]))[samples["S00"]]
    assert line_member.batch_written["stage"] == "known_species"

    # The in-app run's row is the pre-pass's claim, the reading it displaced
    # recorded; its 13C line goes with it, owned as it was.
    rows = await _run_rows(async_session_factory, batch["runs"]["S00"])
    row, line = rows["t"], rows["t13"]
    assert row.role == "reagent"
    assert (row.assigned_formula, row.ion_formula) == (None, TRIMER)
    assert row.tier == "unassigned"
    assert row.provenance["reagent"]["reason"] == "batch_known_species"
    assert row.provenance["reagent"]["batch_known_species"]["batch_peak_id"] == ids["t"]
    assert row.provenance["reagent"]["read_as"]["formula"] == "C3H12N6O3"
    assert row.alternatives[0]["assigned_formula"] == "C3H12N6O3"
    assert row.alternatives[0]["displaced_by_claim"] is True
    assert line.role == "reagent"
    assert line.isotope_label == "13C"
    assert line.owner_peak_assignment_id == row.peak_assignment_id
    line_member = (await _members(async_session_factory, ids["t13"]))[samples["S00"]]
    assert line_member.role == role_code("reagent")
    assert line_member.owner_batch_peak_id == ids["t"]
    assert anchors["t13"].consensus_role == "reagent"
    assert anchors["t13"].isotopologue_of == ids["t"]
    # The imported run is another engine's record, and is not rewritten.
    imported = await _run_rows(async_session_factory, batch["runs"][IMPORT_SAMPLE])
    assert imported["t"].role == "M0"
    assert imported["t"].assigned_formula == "C3H12N6O3"

    assert summary["species"] == 4
    assert (summary["library"], summary["listed"]) == (3, 1)
    assert (summary["present"], summary["unpooled"]) == (3, 1)
    assert summary["claimed"] == 2
    assert summary["partitions"][0]["files"] == N_SAMPLES


async def test_a_species_claimed_everywhere_is_present_with_nothing_to_claim(
    async_session_factory, known_batch
):
    await run_batch_known_species(known_batch["batch_id"])
    monomer = _record((await _anchors(async_session_factory, known_batch))["m"])
    assert monomer["verdict"] == "present"
    assert monomer["test_held"] == N_SAMPLES
    assert monomer["claimed"] is False
    assert monomer["co_variation"] is None


async def test_a_species_in_one_sample_is_not_pooled_and_its_claim_stands(
    async_session_factory, known_batch
):
    batch, samples, ids = known_batch, known_batch["samples"], known_batch["ids"]
    await run_batch_known_species(batch["batch_id"])
    record = _record((await _anchors(async_session_factory, batch))["h"])
    assert record["verdict"] == "unpooled"
    assert record["reason"] == "one_file"
    assert record["files_by_reason"] == {"own_claim": 1}
    assert record["files_recorded"][0]["sample_item_id"] == samples["S03"]
    [member] = (await _members(async_session_factory, ids["h"])).values()
    assert member.role == role_code("reagent")


async def test_a_listed_compound_is_claimed_where_present_and_its_holds_recorded(
    async_session_factory, known_batch
):
    batch, samples, ids = known_batch, known_batch["samples"], known_batch["ids"]
    await run_batch_known_species(batch["batch_id"])
    anchors = await _anchors(async_session_factory, batch)

    siloxane = anchors["d"]
    assert siloxane.consensus_formula == D4
    assert siloxane.ionization_mechanism_id == MECH
    record = _record(siloxane)
    assert record["verdict"] == "present"
    assert record["species"]["kind"] == "listed"
    assert record["species"]["formula"] == D4
    assert record["species"]["listing"]["tags"] == ["background"]
    assert record["test_held"] == 2
    assert record["files_by_reason"] == {"carries_lines": 1, "hand_assigned": 1}
    kept = {entry["sample_item_id"]: entry for entry in record["files_recorded"]}
    assert kept[samples["S01"]]["formula"] == OTHER
    assert kept[samples["S05"]]["reason"] == "carries_lines"
    assert set(record["displaced_members"]) == {samples["S02"], samples["S04"]}

    members = await _members(async_session_factory, ids["d"])
    claimed = members[samples["S02"]]
    assert claimed.tier == tier_code("candidate")
    assert claimed.role == role_code("M0")
    assert claimed.fit_score is None
    # Its own reading, lifted: what it measured, and its line, stay.
    lifted = members[samples["S04"]]
    assert lifted.tier == tier_code("candidate")
    assert lifted.fit_score == pytest.approx(0.4)
    line = (await _members(async_session_factory, ids["d13"]))[samples["S04"]]
    assert line.owner_batch_peak_id == ids["d"]
    assert line.role == role_code("iso_child")
    for name in ("S01", "S05"):
        assert members[samples[name]].tier == tier_code("assigned")
    # The in-app run's row reads the list's compound at candidate, with the
    # list's identities and the reading it displaced.
    row = (await _run_rows(async_session_factory, batch["runs"]["S02"]))["d"]
    assert (row.assigned_formula, row.ion_formula) == (D4, D4_ION)
    assert row.tier == "candidate"
    assert row.source == "database"
    assert row.provenance["reference_identities"] == IDENTITIES
    assert row.provenance["batch_known_species"]["read_as"]["formula"] == OTHER
    assert row.alternatives[0]["assigned_formula"] == OTHER
    # No run enumerated the compound's competitors, and this one recorded no
    # instrument class.
    assert row.level == "5a"
    # The hand assignment is a person's, and stays.
    imported = await _run_rows(async_session_factory, batch["runs"][IMPORT_SAMPLE])
    assert imported["d"].assigned_formula == OTHER


async def test_a_claimed_row_is_levelled_with_the_facts_its_run_recorded(
    async_session_factory, known_batch, monkeypatch
):
    """MAS-1634: no stage of the sample's run elected the claimed row, so its
    level reads what the run recorded. A TOF sample alone is not assessed, and
    a re-level of the run states the same."""
    run_id = known_batch["runs"]["S02"]
    instrument = {"class": "tof", "r200": 9000.0}
    async with async_session_factory() as session:
        run = await session.get(PeakAssignmentRun, run_id)
        run.config = {
            "measurement_model": {"instrument_class": instrument},
            "resolved_profile": {"profile": "UR"},
            "level_space": {"nox_skeleton": True},
        }
        await session.commit()
    read = []

    def spy(row, run):
        read.append(run)
        return hand_level(row, run)

    monkeypatch.setattr(relevel, "hand_level", spy)
    await run_batch_known_species(known_batch["batch_id"])

    row = (await _run_rows(async_session_factory, run_id))["d"]
    assert row.assigned_formula == D4
    assert row.level == "NA"
    [facts] = read
    assert facts.instrument_class == instrument
    assert facts.uronium and facts.nox_skeleton
    assert facts.notation_by_id[MECH] == NOTATION
    async with async_session_factory() as session:
        await relevel.relevel_run(session, run_id)
        again = await session.get(PeakAssignment, row.peak_assignment_id)
        assert (
            again.provenance["identification_level"]
            == (row.provenance["identification_level"])
        )


async def test_an_ordinary_analyte_is_never_claimed(async_session_factory, known_batch):
    await run_batch_known_species(known_batch["batch_id"])
    analyte = (await _anchors(async_session_factory, known_batch))["a"]
    assert analyte.consensus_formula == "C10H14O4"
    assert _record(analyte) is None


async def test_the_consensus_and_a_refold_keep_the_record(
    async_session_factory, known_batch
):
    batch, samples, ids = known_batch, known_batch["samples"], known_batch["ids"]
    await run_batch_known_species(batch["batch_id"])
    record = _record((await _anchors(async_session_factory, batch))["t"])

    await recompute_batch_consensus(batch["batch_id"], set(ids.values()))
    # The in-app sample folds again from its rewritten rows.
    assert await fold_sample_into_batch_peaks(samples["S00"]) is not None
    anchors = await _anchors(async_session_factory, batch)
    assert anchors["t"].consensus_role == "reagent"
    assert _record(anchors["t"]) == record
    member = (await _members(async_session_factory, ids["t"]))[samples["S00"]]
    assert member.role == role_code("reagent")


async def test_a_second_decision_claims_nothing_twice(
    async_session_factory, known_batch
):
    await run_batch_known_species(known_batch["batch_id"])
    first = {
        key: _record(anchor)
        for key, anchor in (await _anchors(async_session_factory, known_batch)).items()
    }
    again = await run_batch_known_species(known_batch["batch_id"])
    assert again["members_rewritten"] == 0
    assert again["present"] == 3
    anchors = await _anchors(async_session_factory, known_batch)
    assert _record(anchors["t"])["verdict"] == "present"
    # The evidence is each file's own test, as the first decision read it: the
    # batch's own claims (a rewritten row, an import's member, members with no
    # row) are not files whose test held.
    for key in ("t", "m", "d"):
        assert _record(anchors[key])["test_held"] == first[key]["test_held"]
        assert (
            _record(anchors[key])["own_test_samples"] == first[key]["own_test_samples"]
        )
    assert _record(anchors["t"])["own_test_samples"] == [known_batch["samples"]["S02"]]
    assert first["d"]["test_held"] == 2
    assert first["m"]["test_held"] == N_SAMPLES


async def test_the_batchs_own_claims_never_keep_a_species_present(
    async_session_factory, known_batch
):
    """The one sample whose own test held leaves the trimer: the batch's
    earlier claims do not keep it present, and the record lists them."""
    batch, samples, ids = known_batch, known_batch["samples"], known_batch["ids"]
    await run_batch_known_species(batch["batch_id"])
    async with async_session_factory() as session:
        await session.execute(
            delete(BatchPeakOccurrence).where(
                BatchPeakOccurrence.batch_peak_id == ids["t"],
                BatchPeakOccurrence.sample_item_id == samples["S02"],
            )
        )
        await session.commit()
    await run_batch_known_species(batch["batch_id"])
    record = _record((await _anchors(async_session_factory, batch))["t"])
    assert record["verdict"] == "absent"
    assert (record["present"], record["test_held"]) == (4, 0)
    assert record["files_by_reason"] == {"batch_claim": 4}


@pytest.mark.parametrize("stale", [False, True])
async def test_a_new_decision_replaces_every_record(
    async_session_factory, known_batch, stale
):
    """An ordinary analyte's batch peak carries a record no decision makes:
    the next decision takes it off, also where a consensus recompute kept it
    marked stale, which no reader serves but which is still the stage's own."""
    batch, ids = known_batch, known_batch["ids"]
    record = {"verdict": "present", "reads": {"role": None}}
    if stale:
        record["stale"] = True
    async with async_session_factory() as session:
        await session.execute(
            update(BatchPeak)
            .where(BatchPeak.batch_peak_id == ids["a"])
            .values(provenance={"known_species": record})
        )
        await session.commit()
    summary = await run_batch_known_species(batch["batch_id"])
    assert summary["records_cleared"] == 1
    anchor = (await _anchors(async_session_factory, batch))["a"]
    assert "known_species" not in (anchor.provenance or {})


async def test_a_claimed_isotope_peak_is_kept_as_its_m0s_line(
    async_session_factory, pa_test_data
):
    """A sample's member on the listed compound's peak is an isotope peak a
    hand M0 claimed (MAS-1390): no person decided that peak, so it is kept as
    another reading's line, not as a hand assignment, and its row stays."""
    claimed = {
        **_analyte("C10H14O4", "[13C]C9H15O4+", source="manual"),
        "role": "iso_child",
        "isotope_label": "13C",
        "owner": "a",
        "provenance": {"manual": {"action": "claim_isotope_peak"}},
    }
    batch = await _seed(
        async_session_factory,
        pa_test_data,
        overrides={"S01": {"a": {"source": "manual"}, "d": claimed}},
    )
    samples, ids = batch["samples"], batch["ids"]
    before = (await _run_rows(async_session_factory, batch["runs"]["S01"]))["d"]
    assert (await _members(async_session_factory, ids["d"]))[
        samples["S01"]
    ].owner_batch_peak_id == ids["a"]
    await run_batch_known_species(batch["batch_id"])
    record = _record((await _anchors(async_session_factory, batch))["d"])
    assert record["verdict"] == "present"
    kept = {entry["sample_item_id"]: entry for entry in record["files_recorded"]}
    assert kept[samples["S01"]]["reason"] == "line_of_another"
    assert "hand_assigned" not in record["files_by_reason"]
    assert samples["S01"] not in record["displaced_members"]
    after = (await _run_rows(async_session_factory, batch["runs"]["S01"]))["d"]
    assert (after.role, after.assigned_formula, after.source, after.provenance) == (
        before.role,
        before.assigned_formula,
        before.source,
        before.provenance,
    )


async def test_a_claim_made_since_the_fold_is_kept_off_its_live_row(
    async_session_factory, pa_test_data
):
    """On an in-app sample, a hand M0 claims the listed compound's peak after
    the last fold (MAS-1390): a hand edit folds nothing, so the member still
    reads it unassigned and ownerless. The claim on the live row keeps it as
    another reading's line, and the pass leaves the row as the claim wrote it."""
    batch = await _seed(
        async_session_factory,
        pa_test_data,
        overrides={"S00": {"a": {"source": "manual"}, "d": dict(UNREAD)}},
    )
    samples, ids = batch["samples"], batch["ids"]
    rows = await _run_rows(async_session_factory, batch["runs"]["S00"])
    async with async_session_factory() as session:
        await session.execute(
            update(PeakAssignment)
            .where(PeakAssignment.peak_assignment_id == rows["d"].peak_assignment_id)
            .values(
                role="iso_child",
                assigned_formula="C10H14O4",
                ion_formula="[13C]C9H15O4+",
                isotope_label="13C",
                source="manual",
                tier="assigned",
                owner_peak_assignment_id=rows["a"].peak_assignment_id,
                provenance={"manual": {"action": "claim_isotope_peak"}},
            )
        )
        await session.commit()
    member = (await _members(async_session_factory, ids["d"]))[samples["S00"]]
    assert (member.role, member.owner_batch_peak_id) == (role_code("unassigned"), None)
    await run_batch_known_species(batch["batch_id"])
    record = _record((await _anchors(async_session_factory, batch))["d"])
    kept = {entry["sample_item_id"]: entry for entry in record["files_recorded"]}
    assert kept[samples["S00"]]["reason"] == "line_of_another"
    assert samples["S00"] not in record["displaced_members"]
    after = (await _run_rows(async_session_factory, batch["runs"]["S00"]))["d"]
    assert (after.role, after.source, after.owner_peak_assignment_id) == (
        "iso_child",
        "manual",
        rows["a"].peak_assignment_id,
    )
    assert after.provenance == {"manual": {"action": "claim_isotope_peak"}}


async def test_a_hand_assignment_made_since_the_reading_holds_its_sample(
    async_session_factory, known_batch
):
    batch, samples = known_batch, known_batch["samples"]
    anchors, members, claims = await batch_known_species._load_batch(batch["batch_id"])
    plan = batch_known_species.plan_batch(anchors, members, claims)
    async with async_session_factory() as session:
        await session.execute(
            update(PeakAssignment)
            .where(
                PeakAssignment.peak_assignment_run_id == batch["runs"]["S00"],
                PeakAssignment.sample_peak_id == "t",
            )
            .values(source="manual")
        )
        await session.commit()
    files = {partition: c["files"] for partition, c in plan.counts.items()}
    await batch_known_species._write_chunk(
        batch["batch_id"], plan.decisions, files, None
    )
    record = _record((await _anchors(async_session_factory, batch))["t"])
    assert record["files_by_reason"] == {"hand_assigned": 1}
    rows = await _run_rows(async_session_factory, batch["runs"]["S00"])
    assert rows["t"].role == "M0"
    assert samples["S00"] not in record["displaced_members"]


async def test_a_samples_next_run_takes_the_batchs_word(
    async_session_factory, known_batch
):
    batch = known_batch
    sample = await fetch_sample(batch["samples"]["S04"])
    assert await batch_species_for(sample) == []
    await run_batch_known_species(batch["batch_id"])
    species = await batch_species_for(sample)
    # The present library ions; not the one too few samples showed, and not
    # the listed compound, which the stages read.
    assert sorted(one.cluster.formula for one in species) == ["C3H13N6O3", "CH5N2O"]
    [trimer] = [one for one in species if one.cluster.formula == "C3H13N6O3"]
    assert trimer.cluster.charge == 1
    assert trimer.record["batch_peak_id"] == batch["ids"]["t"]
    assert trimer.record["verdict"] == "present"


async def test_a_samples_run_takes_one_entry_per_ion(
    async_session_factory, known_batch
):
    """The fold split the trimer's trace over batch peaks decided present: the
    run claims the ion once, as the one in the most samples, whichever comes
    first or last by id."""
    batch = known_batch
    await run_batch_known_species(batch["batch_id"])
    async with async_session_factory() as session:
        trimer = await session.get(BatchPeak, batch["ids"]["t"])
        record = _record(trimer)
        # Ids that sort before and after any the fold mints.
        for i, key in enumerate(("!" + gen_id(15), "~" + gen_id(15))):
            twin = BatchPeak(
                **{
                    column.name: getattr(trimer, column.name)
                    for column in BatchPeak.__table__.columns
                }
            )
            twin.batch_peak_id = key
            twin.mz = trimer.mz * (1 + (i + 1) * 3e-6)
            twin.provenance = {
                **(trimer.provenance or {}),
                "known_species": {**record, "present": 2},
            }
            session.add(twin)
        await session.commit()
    species = await batch_species_for(await fetch_sample(batch["samples"]["S04"]))
    trimers = [one for one in species if one.cluster.formula == "C3H13N6O3"]
    assert [one.record["batch_peak_id"] for one in trimers] == [batch["ids"]["t"]]


async def test_the_ledger_and_an_earlier_run_serve_the_record(
    guest_client, async_session_factory, known_batch
):
    batch, ids = known_batch, known_batch["ids"]
    run_id = await start_run(batch["batch_id"], ACTION_KNOWN_SPECIES)
    await run_batch_known_species(batch["batch_id"], batch_peak_run_id=run_id)
    await complete_run(batch["batch_id"], run_id)

    async def ledger(**params):
        response = await guest_client.get(
            f"/api/batch-peaks/batch/{batch['batch_id']}",
            params={"min_n_present": 1, **params},
        )
        assert response.status_code == 200, response.text
        return {row["batch_peak_id"]: row for row in response.json()["data"]}

    live = await ledger()
    served = live[ids["t"]]["known_species"]
    assert served["verdict"] == "present"
    assert served["batch_peak_run_id"] == run_id
    # The members' earlier states are the run snapshot's to keep.
    assert "displaced_members" not in served
    assert live[ids["a"]]["known_species"] is None

    later = await start_run(batch["batch_id"], ACTION_KNOWN_SPECIES)
    await complete_run(batch["batch_id"], later)
    earlier = await ledger(batch_peak_run_id=run_id)
    assert earlier[ids["t"]]["known_species"] == served


async def test_the_route_runs_it_as_a_batch_run(
    editor_client,
    guest_client,
    async_session_factory,
    known_batch,
    monkeypatch,
    only_its_own_stage,
):
    monkeypatch.setenv("MASCOPE_PEAK_ASSIGNMENT", "1")
    batch_id = known_batch["batch_id"]
    refused = await guest_client.post(
        f"/api/batch-peaks/batch/{batch_id}/decide-known-species"
    )
    assert refused.status_code == 403

    accepted = await editor_client.post(
        f"/api/batch-peaks/batch/{batch_id}/decide-known-species"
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
    [run] = [run for run in runs if run.action == ACTION_KNOWN_SPECIES]
    assert run.status == "completed"
    assert run.is_current == 1
    step = step_outcome(run, "known_species")
    assert step["config"]["min_present_share"] == 0.5
    assert step["data"]["present"] == 3
    anchors = await _anchors(async_session_factory, known_batch)
    assert _record(anchors["t"])["batch_peak_run_id"] == run.batch_peak_run_id


async def test_the_route_refuses_while_another_run_rewrites_the_ledger(
    editor_client, known_batch, monkeypatch
):
    monkeypatch.setenv("MASCOPE_PEAK_ASSIGNMENT", "1")
    launched = []

    async def fake_task(**kwargs):
        launched.append(kwargs)

    monkeypatch.setattr(batch_peaks_routes, "assign_batch", fake_task)
    await start_run(known_batch["batch_id"], ACTION_KNOWN_SPECIES)
    response = await editor_client.post(
        f"/api/batch-peaks/batch/{known_batch['batch_id']}/decide-known-species"
    )
    assert response.status_code == 409, response.text
    assert launched == []


async def test_a_sample_the_target_library_named_is_kept(
    async_session_factory, known_batch
):
    batch, samples = known_batch, known_batch["samples"]
    compound_id = gen_id(16)
    async with async_session_factory() as session:
        session.add(
            TargetCompound(
                target_compound_id=compound_id, target_compound_formula="C3H12N6O3"
            )
        )
        await session.flush()
        await session.execute(
            update(PeakAssignment)
            .where(
                PeakAssignment.peak_assignment_run_id == batch["runs"]["S00"],
                PeakAssignment.sample_peak_id == "t",
            )
            .values(target_compound_id=compound_id)
        )
        await session.commit()
    await run_batch_known_species(batch["batch_id"])
    record = _record((await _anchors(async_session_factory, batch))["t"])
    assert record["files_by_reason"] == {"target_library": 1}
    assert samples["S00"] not in record["displaced_members"]
    rows = await _run_rows(async_session_factory, batch["runs"]["S00"])
    assert rows["t"].role == "M0"
    assert rows["t"].target_compound_id == compound_id


async def test_a_listed_species_whose_registry_moved_is_left_for_the_next_run(
    async_session_factory, known_batch
):
    batch, samples, ids = known_batch, known_batch["samples"], known_batch["ids"]
    anchors, members, claims = await batch_known_species._load_batch(batch["batch_id"])
    plan = batch_known_species.plan_batch(anchors, members, claims)
    async with async_session_factory() as session:
        siloxane = await session.get(BatchPeak, ids["d"])
        siloxane.candidates = [
            {key: value for key, value in entry.items() if key != "listing"}
            for entry in siloxane.candidates
        ]
        await session.commit()
    files = {partition: c["files"] for partition, c in plan.counts.items()}
    written = await batch_known_species._write_chunk(
        batch["batch_id"], plan.decisions, files, None
    )
    [done] = [w for w in written if w.decision.row.batch_peak_id == ids["d"]]
    assert not done.claimed
    assert done.decision.held == "moved"
    assert _record((await _anchors(async_session_factory, batch))["d"])["held"] == (
        "moved"
    )
    members = await _members(async_session_factory, ids["d"])
    assert members[samples["S04"]].tier == tier_code("below_assignability")
    assert members[samples["S02"]].tier == tier_code("candidate")
    assert members[samples["S02"]].fit_score == pytest.approx(0.5)


async def test_a_listed_species_whose_readings_moved_to_another_listed_formula_is_held(
    async_session_factory, known_batch
):
    """Between the reading and the write the list tags the other formula too,
    which most samples commit: the batch peak is another listed compound now,
    and the planned one is not claimed over it."""
    batch, samples, ids = known_batch, known_batch["samples"], known_batch["ids"]
    anchors, members, claims = await batch_known_species._load_batch(batch["batch_id"])
    plan = batch_known_species.plan_batch(anchors, members, claims)
    [planned] = [d for d in plan.decisions if d.row.batch_peak_id == ids["d"]]
    assert (planned.species.formula, planned.verdict.verdict) == (D4, "present")
    async with async_session_factory() as session:
        siloxane = await session.get(BatchPeak, ids["d"])
        listing = next(e["listing"] for e in siloxane.candidates if e.get("listing"))
        siloxane.candidates = [
            {**entry, "listing": listing} if entry["formula"] == OTHER else entry
            for entry in siloxane.candidates
        ]
        await session.commit()
    files = {partition: c["files"] for partition, c in plan.counts.items()}
    written = await batch_known_species._write_chunk(
        batch["batch_id"], plan.decisions, files, None
    )
    [done] = [w for w in written if w.decision.row.batch_peak_id == ids["d"]]
    assert not done.claimed
    assert done.decision.held == "moved"
    members = await _members(async_session_factory, ids["d"])
    assert members[samples["S02"]].tier == tier_code("candidate")
    assert members[samples["S04"]].tier == tier_code("below_assignability")
    row = (await _run_rows(async_session_factory, batch["runs"]["S02"]))["d"]
    assert row.assigned_formula == OTHER


async def test_a_line_the_ion_cannot_have_keeps_its_sample(
    async_session_factory, known_batch
):
    """S00 read the trimer's peak as an analyte whose line its row labels
    81Br: the trimer has no bromine, so S00 keeps its reading and the line."""
    batch, samples, ids = known_batch, known_batch["samples"], known_batch["ids"]
    async with async_session_factory() as session:
        await session.execute(
            update(PeakAssignment)
            .where(
                PeakAssignment.peak_assignment_run_id == batch["runs"]["S00"],
                PeakAssignment.sample_peak_id == "t13",
            )
            .values(isotope_label="81Br")
        )
        await session.commit()
    await run_batch_known_species(batch["batch_id"])
    record = _record((await _anchors(async_session_factory, batch))["t"])
    assert record["claimed"] is True
    assert record["files_by_reason"] == {"carries_lines": 1}
    assert samples["S00"] not in record["displaced_members"]
    assert record["lines_rewritten"] == 0
    rows = await _run_rows(async_session_factory, batch["runs"]["S00"])
    assert (rows["t"].role, rows["t13"].role) == ("M0", "iso_child")
    line_member = (await _members(async_session_factory, ids["t13"]))[samples["S00"]]
    assert line_member.role == role_code("iso_child")


async def test_the_plan_reads_each_lines_label_off_its_row(
    async_session_factory, known_batch
):
    """S00's 13C line under the trimer, a carbon ion, goes with the claim."""
    batch, samples, ids = known_batch, known_batch["samples"], known_batch["ids"]
    anchors, members, claims = await batch_known_species._load_batch(batch["batch_id"])
    assert members[ids["t13"]][samples["S00"]].isotope_label == "13C"
    plan = batch_known_species.plan_batch(anchors, members, claims)
    [trimer] = [d for d in plan.decisions if d.row.batch_peak_id == ids["t"]]
    assert trimer.samples[samples["S00"]] is None


async def _the_lists_own_tests_go(async_session_factory, batch):
    """S00's run and S03's fold stop reading the siloxane: the two files whose
    own test held read another compound, so no file's test holds."""
    samples = batch["samples"]
    rows = await _run_rows(async_session_factory, batch["runs"]["S00"])
    async with async_session_factory() as session:
        await session.execute(
            update(PeakAssignment)
            .where(PeakAssignment.peak_assignment_id == rows["d"].peak_assignment_id)
            .values(assigned_formula=OTHER, source="untargeted", provenance=None)
        )
        await session.commit()
    await fold_sample_into_batch_peaks(samples["S00"])
    other = _analyte(OTHER, D4_ION, fit=0.5)
    await fold_sample_into_batch_peaks(
        samples["S03"],
        rows=[
            SimpleNamespace(**r)
            for r in _rows(samples["S03"], "S03", overrides={"d": other})
        ],
        persisted=False,
    )


async def test_a_decision_that_no_longer_reads_a_species_present_withdraws_its_claims(
    async_session_factory, known_batch
):
    """A later decision that reads the siloxane absent puts back what the
    earlier one's claims overwrote (MAS-874): S02's member and its in-app row
    read the other compound again, at what they measured, and S04's member
    its own reading below candidate. The hand assignment it never claimed is
    as it was. The engine goes the same way (MAS-1438): S02's member was
    folded from another engine's run, the claim is this server's reading, and
    the withdrawal gives the member back to that engine."""
    batch, samples, ids = known_batch, known_batch["samples"], known_batch["ids"]
    async with async_session_factory() as s:
        await s.execute(
            update(BatchPeakOccurrence)
            .where(BatchPeakOccurrence.sample_item_id == samples["S02"])
            .values(engine="peaky")
        )
        await s.commit()
    await run_batch_known_species(batch["batch_id"])
    claimed = (await _members(async_session_factory, ids["d"]))[samples["S02"]]
    assert claimed.batch_written["stage"] == "known_species"
    assert claimed.engine == "mascope"
    await _the_lists_own_tests_go(async_session_factory, batch)

    await run_batch_known_species(batch["batch_id"])
    record = _record((await _anchors(async_session_factory, batch))["d"])
    assert record["verdict"] != "present"
    assert record["restored"]["members_restored"] == 2
    assert record["restored"]["rows_restored"] == 1
    assert record["restored"]["samples"] == sorted([samples["S02"], samples["S04"]])
    anchor = (await _anchors(async_session_factory, batch))["d"]
    members = await _members(async_session_factory, ids["d"])
    s02 = members[samples["S02"]]
    assert resolve_candidate(anchor.candidates, s02.candidate)["formula"] == OTHER
    assert s02.tier == tier_code("candidate")
    assert s02.fit_score == pytest.approx(0.5)
    assert s02.batch_written is None
    assert s02.engine == "peaky"
    s04 = members[samples["S04"]]
    assert s04.tier == tier_code("below_assignability")
    assert s04.fit_score == pytest.approx(0.4)
    row = (await _run_rows(async_session_factory, batch["runs"]["S02"]))["d"]
    assert (row.assigned_formula, row.tier) == (OTHER, "candidate")
    assert row.fit_score == pytest.approx(0.5)
    assert "batch_written_before" not in (row.provenance or {})
    hand = (await _run_rows(async_session_factory, batch["runs"]["S01"]))["d"]
    assert (hand.assigned_formula, hand.source) == (OTHER, "manual")


async def test_a_withdrawn_decision_judges_its_samples_again(
    async_session_factory, known_batch, monkeypatch, only_its_own_stage
):
    """Run as a batch stage, the decision that withdraws an earlier one's
    claims judges again every sample it put back (MAS-983, task 8), and the
    judging holds back the peaks the batch claimed for the source."""
    from mascope_backend.api.new.peak_assignments import batch_rejudge

    batch, samples = known_batch, known_batch["samples"]
    _stub_the_stage_list(monkeypatch, {})
    await run_batch_known_species(batch["batch_id"])
    await _the_lists_own_tests_go(async_session_factory, batch)
    held: dict[str, frozenset] = {}
    real = batch_rejudge.run_stages

    async def spy(ctx):
        held[ctx.sample.sample_item_id] = ctx.held_peak_ids
        return await real(ctx)

    monkeypatch.setattr(batch_rejudge, "run_stages", spy)
    outcome = await assign_batch(
        sample_batch_id=batch["batch_id"], from_stage="known_species"
    )
    [stage] = outcome["data"]["stages"]
    # The two it put back, among the samples its claims wrote in again.
    assert stage["outcomes"][-1]["data"]["samples_judged"] == len(held)
    assert {samples["S02"], samples["S04"]} <= set(held)
    # The urea monomer every sample's pre-pass claimed is no reading's.
    assert all("m" in peaks for peaks in held.values())


async def test_a_row_a_person_curated_since_is_left_when_the_claim_is_withdrawn(
    async_session_factory, known_batch
):
    """S02's row was assigned by hand after the claim: the withdrawal puts its
    member back, and leaves the person's row as the person left it."""
    batch, samples, ids = known_batch, known_batch["samples"], known_batch["ids"]
    await run_batch_known_species(batch["batch_id"])
    rows = await _run_rows(async_session_factory, batch["runs"]["S02"])
    async with async_session_factory() as session:
        await session.execute(
            update(PeakAssignment)
            .where(PeakAssignment.peak_assignment_id == rows["d"].peak_assignment_id)
            .values(source="manual", tier="assigned")
        )
        await session.commit()
    await _the_lists_own_tests_go(async_session_factory, batch)
    await run_batch_known_species(batch["batch_id"])
    record = _record((await _anchors(async_session_factory, batch))["d"])
    assert record["restored"]["rows_restored"] == 0
    row = (await _run_rows(async_session_factory, batch["runs"]["S02"]))["d"]
    assert (row.assigned_formula, row.source, row.tier) == (D4, "manual", "assigned")
    members = await _members(async_session_factory, ids["d"])
    assert members[samples["S02"]].fit_score == pytest.approx(0.5)


async def test_a_samples_own_claim_made_since_counts_as_its_own(
    async_session_factory, known_batch
):
    """S00's run claims the trimer again on its own after the first decision:
    its row says so, and the next decision counts it, though the first read
    S00 as the batch's."""
    batch, samples = known_batch, known_batch["samples"]
    await run_batch_known_species(batch["batch_id"])
    rows = await _run_rows(async_session_factory, batch["runs"]["S00"])
    async with async_session_factory() as session:
        await session.execute(
            update(PeakAssignment)
            .where(PeakAssignment.peak_assignment_id == rows["t"].peak_assignment_id)
            .values(provenance={"reagent": {"ion": "[(CH4N2O)3+H]+"}})
        )
        await session.commit()
    await run_batch_known_species(batch["batch_id"])
    record = _record((await _anchors(async_session_factory, batch))["t"])
    assert record["test_held"] == 2
    assert record["own_test_samples"] == sorted([samples["S00"], samples["S02"]])


async def test_a_line_row_another_row_owns_is_left_as_it_was(
    async_session_factory, known_batch
):
    """S00's line member names the trimer's batch peak, but its row is owned
    by another of the sample's rows: the member goes with the claim, the row
    is that other row's line and is not rewritten."""
    batch, samples, ids = known_batch, known_batch["samples"], known_batch["ids"]
    rows = await _run_rows(async_session_factory, batch["runs"]["S00"])
    async with async_session_factory() as session:
        await session.execute(
            update(PeakAssignment)
            .where(PeakAssignment.peak_assignment_id == rows["t13"].peak_assignment_id)
            .values(owner_peak_assignment_id=rows["a"].peak_assignment_id)
        )
        await session.commit()
    await run_batch_known_species(batch["batch_id"])
    record = _record((await _anchors(async_session_factory, batch))["t"])
    assert samples["S00"] in record["displaced_members"]
    assert record["lines_rewritten"] == 1
    line_member = (await _members(async_session_factory, ids["t13"]))[samples["S00"]]
    assert line_member.role == role_code("reagent")
    after = await _run_rows(async_session_factory, batch["runs"]["S00"])
    assert after["t"].role == "reagent"
    line = after["t13"]
    assert line.role == "iso_child"
    assert line.assigned_formula == "C3H12N6O3"
    assert line.owner_peak_assignment_id == rows["a"].peak_assignment_id


#: A hand assignment's own block (``curation``), on a line it set by hand.
HAND = {"action": "set_assignment", "user_id": 1, "at": "2026-11-27T00:00:00+00:00"}
#: The trimer's 13C2 line, a line of S00's run of its own beside the 13C one.
T13C2_MZ = MZ["t"] + 2 * 1.0033548


async def _a_hand_line_beside_the_runs_own(async_session_factory, batch):
    """S00's 13C line under the trimer becomes a line a person assigned by
    hand, linked under the run's M0 (MAS-1317); its run gets a 13C2 line of
    its own under the same M0. Returns the 13C2 line's batch peak."""
    rows = await _run_rows(async_session_factory, batch["runs"]["S00"])
    t, t13 = rows["t"], rows["t13"]
    async with async_session_factory() as session:
        await session.execute(
            update(PeakAssignment)
            .where(PeakAssignment.peak_assignment_id == t13.peak_assignment_id)
            .values(source="manual", provenance={"manual": HAND})
        )
        session.add(
            PeakAssignment(
                **{
                    key: getattr(t13, key)
                    for key in (
                        "peak_assignment_run_id",
                        "sample_item_id",
                        "role",
                        "assigned_formula",
                        "ionization_mechanism_id",
                        "source",
                        "tier",
                        "fit_score",
                        "mz_error_ppm",
                    )
                },
                peak_assignment_id=gen_id(32),
                sample_peak_id="t13c2",
                sample_peak_mz=T13C2_MZ,
                sample_peak_intensity=t13.sample_peak_intensity / 10,
                ion_formula="[13C]2CH13N6O3+",
                isotope_label="13C2",
                owner_peak_assignment_id=t.peak_assignment_id,
                provenance={"evidence": 0.8},
            )
        )
        await session.commit()
    await fold_sample_into_batch_peaks(batch["samples"]["S00"])
    async with async_session_factory() as session:
        (line_peak,) = (
            (
                await session.execute(
                    select(BatchPeak.batch_peak_id).where(
                        BatchPeak.sample_batch_id == batch["batch_id"],
                        BatchPeak.mz.between(T13C2_MZ - 0.001, T13C2_MZ + 0.001),
                    )
                )
            )
            .scalars()
            .all()
        )
    return line_peak


async def test_a_claim_keeps_a_line_assigned_by_hand_and_detaches_it(
    async_session_factory, known_batch
):
    """The trimer's claim rewrites S00's M0 and the run's own 13C2 line as
    today, and keeps the 13C line a person assigned by hand (MAS-1335): its
    row keeps its formula, hand block and tier and loses its owner, its
    member reads its own line with no owner, and the claim counts it kept."""
    batch, samples, ids = known_batch, known_batch["samples"], known_batch["ids"]
    t13c2 = await _a_hand_line_beside_the_runs_own(async_session_factory, batch)
    summary = await run_batch_known_species(batch["batch_id"])
    anchors = await _anchors(async_session_factory, batch)
    record = _record(anchors["t"])
    assert record["claimed"] is True
    assert record["lines_rewritten"] == 1
    assert record["rows_kept"] == {"hand_line": 1, "imported": 1, "no_row": 2}
    assert summary["rows_kept"]["hand_line"] == 1
    message = batch_known_species.deciding_outcome(summary, batch["batch_id"])
    assert "1 isotope peak assigned by hand kept as assigned" in message["message"]

    rows = await _run_rows(async_session_factory, batch["runs"]["S00"])
    assert rows["t"].role == "reagent"
    hand = rows["t13"]
    assert (hand.role, hand.assigned_formula, hand.tier, hand.source) == (
        "iso_child",
        "C3H12N6O3",
        "assigned",
        "manual",
    )
    assert hand.owner_peak_assignment_id is None
    assert hand.provenance["manual"]["action"] == "set_assignment"
    assert hand.provenance["manual"]["detached_from"] == rows["t"].peak_assignment_id
    assert "batch_written_before" not in hand.provenance
    member = (await _members(async_session_factory, ids["t13"]))[samples["S00"]]
    assert member.role == role_code("iso_child")
    assert member.owner_batch_peak_id is None
    assert member.batch_written is None
    # Its own line, never the trimer's ion.
    reading = resolve_candidate(anchors["t13"].candidates, member.candidate)
    assert reading["ion_formula"] == "[13C]C2H13N6O3+"
    assert anchors["t13"].isotopologue_of is None
    assert anchors["t13"].consensus_role != "reagent"

    own = rows["t13c2"]
    assert own.role == "reagent"
    assert own.owner_peak_assignment_id == rows["t"].peak_assignment_id
    own_member = (await _members(async_session_factory, t13c2))[samples["S00"]]
    assert own_member.role == role_code("reagent")
    assert own_member.owner_batch_peak_id == ids["t"]


async def test_a_withdrawn_claim_links_the_hand_line_under_its_m0_again(
    async_session_factory, known_batch
):
    """The one sample whose own test held leaves the trimer: the withdrawal
    puts S00's M0 back, and the hand line it detached is linked under it
    again, row and member, as an edit that commits an M0 links it."""
    batch, samples, ids = known_batch, known_batch["samples"], known_batch["ids"]
    await _a_hand_line_beside_the_runs_own(async_session_factory, batch)
    await run_batch_known_species(batch["batch_id"])
    async with async_session_factory() as session:
        await session.execute(
            delete(BatchPeakOccurrence).where(
                BatchPeakOccurrence.batch_peak_id == ids["t"],
                BatchPeakOccurrence.sample_item_id == samples["S02"],
            )
        )
        await session.commit()
    await run_batch_known_species(batch["batch_id"])
    anchors = await _anchors(async_session_factory, batch)
    record = _record(anchors["t"])
    assert record["verdict"] == "absent"
    assert record["restored"]["hand_lines_linked"] == 1

    rows = await _run_rows(async_session_factory, batch["runs"]["S00"])
    t = rows["t"]
    assert (t.role, t.assigned_formula) == ("M0", "C3H12N6O3")
    hand = rows["t13"]
    assert hand.owner_peak_assignment_id == t.peak_assignment_id
    assert hand.provenance["manual"]["action"] == "set_assignment"
    member = (await _members(async_session_factory, ids["t13"]))[samples["S00"]]
    assert member.owner_batch_peak_id == ids["t"]
    assert member.role == role_code("iso_child")
    assert anchors["t13"].isotopologue_of == ids["t"]


#: What an isotope peak's in-app row reads, compared before and after.
_LINE_ROW = (
    "role",
    "assigned_formula",
    "ion_formula",
    "tier",
    "fit_score",
    "isotope_label",
    "owner_peak_assignment_id",
)
#: What its member reads.
_LINE_MEMBER = ("role", "tier", "fit_score", "candidate", "owner_batch_peak_id")


async def _trimer_line(session_factory, batch):
    """S00's 13C peak of the trimer: its in-app row and its member."""
    row = (await _run_rows(session_factory, batch["runs"]["S00"]))["t13"]
    member = (await _members(session_factory, batch["ids"]["t13"]))[
        batch["samples"]["S00"]
    ]
    return row, member


async def test_a_withdrawn_library_claim_puts_its_isotope_peaks_back(
    async_session_factory, known_batch
):
    """The one sample whose own test held leaves the trimer (mascope#3978):
    the withdrawal puts back S00's 13C peak with its M0, the member and the
    in-app row reading again what they read before the claim, and the 13C
    batch peak's consensus is read again from it."""
    batch, samples, ids = known_batch, known_batch["samples"], known_batch["ids"]
    row, member = await _trimer_line(async_session_factory, batch)
    row_before = {key: getattr(row, key) for key in _LINE_ROW}
    member_before = {key: getattr(member, key) for key in _LINE_MEMBER}
    consensus_before = (await _anchors(async_session_factory, batch))["t13"]
    assert row_before["role"] == "iso_child"
    assert member_before["role"] == role_code("iso_child")
    await run_batch_known_species(batch["batch_id"])
    claimed = (await _anchors(async_session_factory, batch))["t13"]
    assert claimed.consensus_role == "reagent"
    async with async_session_factory() as session:
        await session.execute(
            delete(BatchPeakOccurrence).where(
                BatchPeakOccurrence.batch_peak_id == ids["t"],
                BatchPeakOccurrence.sample_item_id == samples["S02"],
            )
        )
        await session.commit()

    await run_batch_known_species(batch["batch_id"])
    anchors = await _anchors(async_session_factory, batch)
    record = _record(anchors["t"])
    assert record["verdict"] == "absent"
    # The four members claimed and S00's line; S00's M0 row and its line's row.
    assert record["restored"]["members_restored"] == 5
    assert record["restored"]["rows_restored"] == 2
    row, member = await _trimer_line(async_session_factory, batch)
    assert {key: getattr(row, key) for key in _LINE_ROW} == row_before
    assert "batch_written_before" not in (row.provenance or {})
    assert {key: getattr(member, key) for key in _LINE_MEMBER} == member_before
    assert member.batch_written is None
    assert anchors["t13"].consensus_role == consensus_before.consensus_role
    assert anchors["t13"].consensus_formula == consensus_before.consensus_formula


async def test_a_second_claim_keeps_the_isotope_peaks_reading_from_before_the_first(
    async_session_factory, known_batch
):
    """Two decisions that both read the trimer present: S00's M0 member reads
    its own reading again in between, so the second claims it again, but
    not its 13C peak, which it already claimed. The peak's mark still holds
    what it read before the first claim, and a withdrawal would put that
    back."""
    batch, samples, ids = known_batch, known_batch["samples"], known_batch["ids"]
    _, member = await _trimer_line(async_session_factory, batch)
    member_before = {key: getattr(member, key) for key in _LINE_MEMBER}
    await run_batch_known_species(batch["batch_id"])
    _, member = await _trimer_line(async_session_factory, batch)
    first_mark = member.batch_written
    assert first_mark["stage"] == "known_species"
    async with async_session_factory() as session:
        m0 = await _member_of(session, ids["t"], samples["S00"])
        assert restore_marked(m0, "known_species")
        await session.commit()
    await run_batch_known_species(batch["batch_id"])
    record = _record((await _anchors(async_session_factory, batch))["t"])
    assert record["verdict"] == "present"
    assert set(record["displaced_members"]) == {samples["S00"]}
    assert record["lines_rewritten"] == 0
    _, member = await _trimer_line(async_session_factory, batch)
    assert member.batch_written == first_mark
    before = member.batch_written["before"]
    assert "batch_written" not in before
    assert {key: before[key] for key in _LINE_MEMBER} == member_before


async def test_a_listed_compound_no_sample_row_committed_reads_off_the_registry(
    async_session_factory, pa_test_data
):
    """The in-app sample leaves the siloxane unread, so only a sample folded
    without a run committed it: the claim's reading comes off the batch
    peak's registry, at the ion's own mass."""
    batch = await _seed(
        async_session_factory, pa_test_data, overrides={"S00": {"d": UNREAD}}
    )
    await run_batch_known_species(batch["batch_id"])
    record = _record((await _anchors(async_session_factory, batch))["d"])
    assert record["verdict"] == "present"
    assert record["held"] is None
    row = (await _run_rows(async_session_factory, batch["runs"]["S00"]))["d"]
    assert (row.assigned_formula, row.ion_formula) == (D4, D4_ION)
    assert row.tier == "candidate"
    assert row.source == "database"
    exact = ion_mz("C8H25O4Si4", 1)
    assert row.mz_error_ppm == pytest.approx((MZ["d"] - exact) / exact * 1e6, abs=1e-3)


async def test_a_split_trace_is_claimed_once_and_its_twin_is_held(
    async_session_factory, known_batch, monkeypatch
):
    """The fold split the trimer's trace: a second batch peak of it, 3 ppm
    higher, holds S03's own claim, an analyte in S04 and an unread peak in
    S05. The trimer's batch peak, in more samples, claims; S03, which reads
    the ion on the twin, is kept; the twin is held, its analyte standing.
    One species per write, so the twin is read again in its own chunk."""
    batch, samples, ids = known_batch, known_batch["samples"], known_batch["ids"]
    twin_id = "~" + gen_id(15)
    async with async_session_factory() as session:
        trimer = await session.get(BatchPeak, ids["t"])
        twin = BatchPeak(
            **{
                column.name: getattr(trimer, column.name)
                for column in BatchPeak.__table__.columns
            }
        )
        twin.batch_peak_id = twin_id
        twin.mz = trimer.mz * (1 + 3e-6)
        registry = list(trimer.candidates or [])
        claim = candidate_index(registry, None, TRIMER, None, source="reagent")
        other = candidate_index(
            registry, "C4H12N4O4", TRIMER, MECH, source="untargeted"
        )
        twin.candidates = registry
        session.add(twin)
        await session.flush()
        for name, role, tier, candidate in (
            ("S03", "reagent", "unassigned", claim),
            ("S04", "M0", "assigned", other),
            ("S05", "unassigned", "unassigned", None),
        ):
            session.add(
                BatchPeakOccurrence(
                    batch_peak_id=twin_id,
                    sample_item_id=samples[name],
                    sample_peak_id="tw",
                    mz_delta_ppm=0.0,
                    intensity=1e5,
                    tier=tier_code(tier),
                    fit_score=0.9 if role == "M0" else None,
                    candidate=candidate,
                    role=role_code(role),
                )
            )
        await session.commit()
    monkeypatch.setattr(batch_known_species, "WRITE_CHUNK", 1)
    await run_batch_known_species(batch["batch_id"])

    anchors = await _anchors(async_session_factory, batch)
    record = _record(anchors["t"])
    assert record["claimed"] is True
    assert record["twin_of"] is None
    assert record["files_by_reason"] == {"reads_on_twin": 1}
    assert samples["S03"] not in record["displaced_members"]
    assert (await _members(async_session_factory, ids["t"]))[
        samples["S03"]
    ].role == role_code("unassigned")
    async with async_session_factory() as session:
        held = await session.get(BatchPeak, twin_id)
    twin_record = _record(held)
    assert twin_record["verdict"] == "present"
    assert twin_record["held"] == "twin"
    assert twin_record["twin_of"] == ids["t"]
    assert twin_record["twin_of_mz"] == pytest.approx(anchors["t"].mz, rel=1e-6)
    assert twin_record["claimed"] is False
    twin_members = await _members(async_session_factory, twin_id)
    assert twin_members[samples["S04"]].role == role_code("M0")
    assert twin_members[samples["S05"]].role == role_code("unassigned")
    # The next run takes the ion once, off the batch peak that claimed it.
    species = await batch_species_for(await fetch_sample(samples["S05"]))
    trimers = [one for one in species if one.cluster.formula == "C3H13N6O3"]
    assert [one.record["batch_peak_id"] for one in trimers] == [ids["t"]]


# --- a sample's run reads the listed compound (MAS-985) ----------------------------


def _rerun_reads_its_own(monkeypatch, batch):
    """A sample assigned again reads its peaks as its first run did: the
    known set proposes its own analyte rows again."""
    names = {sample: name for name, sample in batch["samples"].items()}
    stub_known_set(
        monkeypatch,
        lambda sample_item_id, run_id: [
            row
            for row in _rows(sample_item_id, names[sample_item_id], run_id=run_id)
            if row["role"] in ("M0", "iso_child")
        ],
    )


async def _decided_through_the_stage(batch, monkeypatch):
    """The decision run as its batch stage; the stage's version."""
    from mascope_backend.api.new.peak_assignments.batch_stages import stage_standing

    _stub_the_stage_list(monkeypatch, {})
    await assign_batch(sample_batch_id=batch["batch_id"], from_stage="known_species")
    [stage] = [
        e
        for e in (await stage_standing(batch["batch_id"]))["stages"]
        if e["stage"] == "known_species"
    ]
    return stage["version"]


async def test_a_samples_next_run_commits_the_listed_compound_at_candidate(
    async_session_factory, known_batch, monkeypatch, only_its_own_stage
):
    """A sample assigned again reads the siloxane's peak as another compound
    again; its run reads the batch's decision and commits the listed compound
    there at candidate, citing the decision, so the ledger it folds agrees
    with the batch's (MAS-871's and MAS-985's Verify)."""
    batch, samples, ids = known_batch, known_batch["samples"], known_batch["ids"]
    version = await _decided_through_the_stage(batch, monkeypatch)
    _rerun_reads_its_own(monkeypatch, batch)

    ctx = await run_sample(samples["S02"])

    row = (await _run_rows(async_session_factory, ctx.run_id))["d"]
    assert (row.role, row.assigned_formula, row.ion_formula) == ("M0", D4, D4_ION)
    assert row.ionization_mechanism_id == MECH
    assert row.tier == "candidate"
    assert row.source == "database"
    decision = row.provenance["batch_known_species"]
    assert decision["batch_peak_id"] == ids["d"]
    assert decision["verdict"] == "present"
    assert decision["version"] == version
    assert decision["read_as"]["formula"] == OTHER
    assert row.alternatives[0]["assigned_formula"] == OTHER
    assert "batch_known_species" in {
        reason["rule"] for reason in row.provenance["tier_reasons"]
    }
    member = (await _members(async_session_factory, ids["d"]))[samples["S02"]]
    assert member.tier == tier_code("candidate")
    assert (
        resolve_candidate(
            (await _anchors(async_session_factory, batch))["d"].candidates,
            member.candidate,
        )["formula"]
        == D4
    )
    async with async_session_factory() as session:
        config = (await session.get(PeakAssignmentRun, ctx.run_id)).config
    read = config["batch_decisions"]["stages"]["known_species"]
    assert read["version"] == version
    assert read["record_versions"] == [version]
    assert config["batch_decisions"]["applied"]["listed"] == {"elected": 1}


async def test_a_samples_next_run_reads_on_past_a_peak_it_no_longer_has(
    async_session_factory, known_batch, monkeypatch, only_its_own_stage
):
    """A re-detection mints the sample new peak ids, and its members name the
    old ones until its next fold: the run that brings it up to date leaves
    the decision on the old peak, records it as such, and reads the peak as
    its own lines read it."""
    batch, samples, ids = known_batch, known_batch["samples"], known_batch["ids"]
    await _decided_through_the_stage(batch, monkeypatch)
    _rerun_reads_its_own(monkeypatch, batch)
    async with async_session_factory() as session:
        await session.execute(
            update(BatchPeakOccurrence)
            .where(
                BatchPeakOccurrence.batch_peak_id == ids["d"],
                BatchPeakOccurrence.sample_item_id == samples["S02"],
            )
            .values(sample_peak_id="redetected-d")
        )
        await session.commit()

    ctx = await run_sample(samples["S02"])

    assert ctx.batch_applied["listed"] == {"peak_absent": 1}
    row = (await _run_rows(async_session_factory, ctx.run_id))["d"]
    assert row.assigned_formula == OTHER
    assert "batch_known_species" not in (row.provenance or {})


async def test_a_samples_next_run_keeps_what_the_batchs_claim_keeps(
    async_session_factory, known_batch, monkeypatch, only_its_own_stage
):
    """The run elects the decision as the batch's claim takes a member: its
    own reading of the compound below candidate is lifted, what it measured
    kept; a reading with isotope lines of another formula is kept; one that
    commits the compound on its own cites nothing, and stays the file's own
    test of the next decision."""
    batch, samples = known_batch, known_batch["samples"]
    await _decided_through_the_stage(batch, monkeypatch)
    _rerun_reads_its_own(monkeypatch, batch)

    lifted = await run_sample(samples["S04"])
    kept = await run_sample(samples["S05"])
    own = await run_sample(samples["S00"])

    row = (await _run_rows(async_session_factory, lifted.run_id))["d"]
    assert (row.assigned_formula, row.tier) == (D4, "candidate")
    assert row.fit_score == pytest.approx(0.4)
    assert row.provenance["batch_known_species"]["read_as"] == {
        "tier": "below_assignability"
    }
    assert lifted.batch_applied["listed"] == {"lifted": 1}
    row = (await _run_rows(async_session_factory, kept.run_id))["d"]
    assert row.assigned_formula == OTHER
    assert "batch_known_species" not in (row.provenance or {})
    assert kept.batch_applied["listed"] == {"carries_lines": 1}
    row = (await _run_rows(async_session_factory, own.run_id))["d"]
    assert row.assigned_formula == D4
    assert "batch_known_species" not in (row.provenance or {})
    assert own.batch_applied["listed"] == {"already": 1}

    # Decided again, the files whose own test held are the same two: the
    # run's claim on the batch's word is never a file's own test.
    await run_batch_known_species(batch["batch_id"])
    record = _record((await _anchors(async_session_factory, batch))["d"])
    assert record["verdict"] == "present"
    assert record["test_held"] == 2


async def test_a_samples_next_run_keeps_a_peak_the_batchs_claim_kept(
    async_session_factory, known_batch, monkeypatch, only_its_own_stage
):
    """The batch kept a sample's reading of the trimer's peak because the
    target library names it. Assigned again, the sample's run claims the
    trimer on the batch's word only after Stage A, by the same keep rule: it
    leaves the target's reading, and its fold brings no reagent member into
    the batch peak. A sample the batch claimed is claimed on its word. The
    batch's next decision then rewrites no member: the two ledgers agree
    with no further pass (MAS-1089's Verify)."""
    batch, samples, ids = known_batch, known_batch["samples"], known_batch["ids"]
    compound_id = gen_id(16)
    async with async_session_factory() as session:
        session.add(
            TargetCompound(
                target_compound_id=compound_id, target_compound_formula="C3H12N6O3"
            )
        )
        await session.flush()
        await session.execute(
            update(PeakAssignment)
            .where(
                PeakAssignment.peak_assignment_run_id == batch["runs"]["S00"],
                PeakAssignment.sample_peak_id.in_(("t", "t13")),
            )
            .values(target_compound_id=compound_id, source="database")
        )
        await session.commit()
    await _decided_through_the_stage(batch, monkeypatch)
    record = _record((await _anchors(async_session_factory, batch))["t"])
    assert record["verdict"] == "present"
    assert record["files_by_reason"] == {"target_library": 1}

    names = {sample: name for name, sample in samples.items()}
    target = {"target_compound_id": compound_id, "source": "database"}
    stub_known_set(
        monkeypatch,
        lambda sample_item_id, run_id: [
            {
                **row,
                **(
                    target
                    if names[sample_item_id] == "S00"
                    and row["sample_peak_id"] in ("t", "t13")
                    else {}
                ),
            }
            for row in _rows(sample_item_id, names[sample_item_id], run_id=run_id)
            if row["role"] in ("M0", "iso_child")
        ],
    )
    # Under the urea source, whose own claim takes the monomer and anchors
    # the file's mass on it; the trimer is too faint for its own claim.
    heights = {"m": 1e8, "t": 1e3, "t13": 3e1}
    stub_sample_reads(
        monkeypatch,
        lambda sample_item_id: frame(
            (peak, mz, heights.get(peak, 1e5)) for peak, mz in MZ.items()
        ),
        [mechanism_row(NOTATION, MECH)],
    )
    urea = PeakAssignmentConfig(profile="UR", run_untargeted=False)
    kept = await run_sample(samples["S00"], urea)
    claimed = await run_sample(samples["S04"], urea)

    rows = await _run_rows(async_session_factory, kept.run_id)
    assert (rows["t"].role, rows["t"].assigned_formula) == ("M0", "C3H12N6O3")
    assert rows["t"].target_compound_id == compound_id
    assert rows["t13"].owner_peak_assignment_id == rows["t"].peak_assignment_id
    assert "t" not in kept.reagent_peak_ids
    assert kept.batch_applied["source"] == {"target_library": 1}
    member = (await _members(async_session_factory, ids["t"]))[samples["S00"]]
    assert member.role == role_code("M0")

    rows = await _run_rows(async_session_factory, claimed.run_id)
    assert rows["t"].role == "reagent"
    assert rows["t"].provenance["reagent"]["reason"] == "batch_known_species"
    assert rows["t"].provenance["reagent"]["read_as"]["formula"] == "C3H12N6O3"
    assert claimed.batch_applied["source"] == {"claimed": 1}
    member = (await _members(async_session_factory, ids["t"]))[samples["S04"]]
    assert member.role == role_code("reagent")

    again = await run_batch_known_species(batch["batch_id"])
    assert again["members_rewritten"] == 0
    record = _record((await _anchors(async_session_factory, batch))["t"])
    assert record["files_by_reason"] == {"target_library": 1}
    # What a decoy arm of each run would claim on the batch's word.
    assert await control_source_claims(kept.run_id) == frozenset()
    assert await control_source_claims(claimed.run_id) == frozenset({"t"})


async def test_a_samples_next_run_keeps_its_reading_on_a_twin(
    async_session_factory, known_batch, monkeypatch, only_its_own_stage
):
    """The fold split the siloxane's trace: a second batch peak of it, 3 ppm
    higher, is held for the decided one, and S02's member there reads the
    compound. The run reads it there on its own again, and elects no second
    copy on the decided peak, as the batch's own claim keeps a sample that
    reads the species on a twin."""
    batch, samples, ids = known_batch, known_batch["samples"], known_batch["ids"]
    await _decided_through_the_stage(batch, monkeypatch)
    twin_id = "~" + gen_id(15)
    async with async_session_factory() as session:
        siloxane = await session.get(BatchPeak, ids["d"])
        twin = BatchPeak(
            **{
                column.name: getattr(siloxane, column.name)
                for column in BatchPeak.__table__.columns
            }
        )
        twin.batch_peak_id = twin_id
        twin.mz = siloxane.mz * (1 + 3e-6)
        record = {
            **_record(siloxane),
            "held": "twin",
            "twin_of": ids["d"],
            "twin_of_mz": siloxane.mz,
        }
        twin.provenance = {**siloxane.provenance, "known_species": record}
        session.add(twin)
        await session.flush()
        own = (await _members(async_session_factory, ids["d"]))[samples["S00"]]
        session.add(
            BatchPeakOccurrence(
                batch_peak_id=twin_id,
                sample_item_id=samples["S02"],
                sample_peak_id="tw",
                mz_delta_ppm=0.0,
                intensity=1e5,
                tier=tier_code("assigned"),
                fit_score=0.9,
                candidate=own.candidate,
                role=role_code("M0"),
            )
        )
        await session.commit()
    monkeypatch.setitem(MZ, "tw", MZ["d"] * (1 + 3e-6))
    names = {sample: name for name, sample in samples.items()}

    def rows_of(sample_item_id, run_id):
        rows = [
            row
            for row in _rows(sample_item_id, names[sample_item_id], run_id=run_id)
            if row["role"] in ("M0", "iso_child")
        ]
        [listed] = [
            row
            for row in _rows(sample_item_id, "S00", run_id=run_id)
            if row["sample_peak_id"] == "d"
        ]
        return [*rows, {**listed, "sample_peak_id": "tw", "sample_peak_mz": MZ["tw"]}]

    stub_known_set(monkeypatch, rows_of)

    ctx = await run_sample(samples["S02"])

    assert ctx.batch_applied["listed"] == {"reads_on_twin": 1}
    rows = await _run_rows(async_session_factory, ctx.run_id)
    assert rows["d"].assigned_formula == OTHER
    assert "batch_known_species" not in (rows["d"].provenance or {})
    assert [
        peak
        for peak, row in rows.items()
        if row.role == "M0" and row.assigned_formula == D4
    ] == ["tw"]


async def test_a_judging_after_a_stage_wrote_one_member_scores_that_member_alone(
    async_session_factory, known_batch, monkeypatch
):
    """MAS-1073: a pass keeps what it measured of a sample between two
    judgings of it. After a stage writes one member, the next judging scores
    that member's reading and no other; every other reading keeps the lines
    the first judging scored, and the member takes the tier its new reading
    is judged at."""
    from mascope_backend.api.new.peak_assignments.batch_peaks import mark_member
    from mascope_backend.api.new.peak_assignments.batch_rejudge import rejudge_sample
    from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
    from mascope_backend.api.new.peak_assignments.kept_measurement import (
        KeptMeasurement,
    )

    samples, ids = known_batch["samples"], known_batch["ids"]
    batch_id = known_batch["batch_id"]
    sample = samples["S02"]
    async with async_session_factory() as session:
        # S02's run recorded the model the pass keeps its measurement at.
        await session.execute(
            update(PeakAssignmentRun)
            .where(
                PeakAssignmentRun.peak_assignment_run_id == known_batch["runs"]["S02"]
            )
            .values(
                config={
                    MEASUREMENT_MODEL_KEY: {
                        "version": 2,
                        "mu_ppm": 0.0,
                        "mu_source": "fitted",
                        "sigma_ppm": 0.1,
                        "fallback_sigma_ppm": 0.54,
                    }
                }
            )
        )
        await session.commit()
    _stub_the_stage_list(monkeypatch, {})
    scored: list[set] = []
    scorer = pipeline.score_seeds

    async def spy(sample_row, seeds, params, **kwargs):
        scored.append(set(seeds))
        return await scorer(sample_row, seeds, params, **kwargs)

    monkeypatch.setattr(pipeline, "score_seeds", spy)
    anchors = frozenset((await _held_anchors(async_session_factory, sample)))
    kept, config = KeptMeasurement(), PeakAssignmentConfig()

    first = await rejudge_sample(
        batch_id, sample, config, corroborated=anchors, kept=kept
    )
    assert scored == [{("C10H14O4", MECH), (OTHER, MECH)}]
    assert first["readings_scored"] == 2 and first["readings_kept"] == 0

    # A stage writes one member: S02's siloxane now reads the listed one.
    async with async_session_factory() as session:
        anchor = await session.get(BatchPeak, ids["d"])
        registry = list(anchor.candidates or [])
        index = candidate_index(registry, D4, D4_ION, MECH)
        anchor.candidates = registry
        member = await session.get(BatchPeakOccurrence, (ids["d"], sample))
        mark_member(member, "series")
        member.candidate = index
        await session.commit()

    second = await rejudge_sample(
        batch_id, sample, config, corroborated=anchors, kept=kept
    )
    assert scored[-1] == {(D4, MECH)}
    assert second["readings_scored"] == 1 and second["readings_kept"] == 1
    assert second["members_judged"] >= 1
    judged = {
        key: (await _members(async_session_factory, ids[key]))[sample].tier
        for key in ("a", "d")
    }

    # Without the pass's store every reading is scored again, and the members
    # are judged as with it: knocked off, they take the same tiers back.
    async with async_session_factory() as session:
        await session.execute(
            update(BatchPeakOccurrence)
            .where(BatchPeakOccurrence.sample_item_id == sample)
            .values(tier=tier_code("unassigned"))
        )
        await session.commit()
    await rejudge_sample(batch_id, sample, config, corroborated=anchors)
    assert scored[-1] == {("C10H14O4", MECH), (D4, MECH)}
    assert {
        key: (await _members(async_session_factory, ids[key]))[sample].tier
        for key in ("a", "d")
    } == judged
    assert judged["d"] != tier_code("unassigned")


async def test_a_judging_that_moves_levels_alone_still_touches_the_ledger(
    async_session_factory, known_batch, monkeypatch
):
    """MAS-1343: the ledger's readers refresh on its touch, and a level is
    part of what they show, though no tier moved. A judging that changes
    nothing touches nothing."""
    from mascope_backend.api.new.peak_assignments import batch_rejudge
    from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig

    batch_id, sample = known_batch["batch_id"], known_batch["samples"]["S04"]
    _stub_the_stage_list(monkeypatch, {})
    anchors = frozenset(await _held_anchors(async_session_factory, sample))

    async def judge():
        return await batch_rejudge.rejudge_sample(
            batch_id, sample, PeakAssignmentConfig(), corroborated=anchors
        )

    await judge()
    async with async_session_factory() as session:
        await session.execute(
            update(BatchPeakOccurrence)
            .where(BatchPeakOccurrence.sample_item_id == sample)
            .values(level=None, level_by=None, level_evidence=None, level_lift=None)
        )
        await session.commit()
    touched = []
    real = batch_rejudge.touch_ledger

    async def spy(session, sample_batch_id):
        touched.append(sample_batch_id)
        await real(session, sample_batch_id)

    monkeypatch.setattr(batch_rejudge, "touch_ledger", spy)
    counts = await judge()
    assert counts["members_moved"] == 0 and counts["levels_written"] > 0
    assert touched == [batch_id]
    assert (await judge())["levels_written"] == 0
    assert touched == [batch_id]


async def test_a_judging_with_what_the_pass_read_judges_as_a_judging_without(
    async_session_factory, known_batch, monkeypatch
):
    """MAS-1172: a pass reads a sample's resolving power and lists once and
    predicts each ion's envelope once, for all its judgings of the sample. A
    later judging then reads and predicts nothing again, and judges every row
    as a judging with nothing kept does."""
    from mascope_backend.api.new.peak_assignments import (
        batch_rejudge,
        model_readers,
        sample_inputs,
    )
    from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
    from mascope_backend.api.new.peak_assignments.kept_measurement import (
        KeptMeasurement,
    )

    samples, batch_id = known_batch["samples"], known_batch["batch_id"]
    sample = samples["S02"]
    async with async_session_factory() as session:
        await session.execute(
            update(PeakAssignmentRun)
            .where(
                PeakAssignmentRun.peak_assignment_run_id == known_batch["runs"]["S02"]
            )
            .values(
                config={
                    MEASUREMENT_MODEL_KEY: {
                        "version": 2,
                        "mu_ppm": 0.0,
                        "mu_source": "fitted",
                        "sigma_ppm": 0.1,
                        "fallback_sigma_ppm": 0.54,
                    }
                }
            )
        )
        await session.commit()
    _stub_the_stage_list(monkeypatch, {})
    reads = {"resolution": 0, "lists": 0}

    async def resolution_of(sample_row):
        # A new function on every read, as the file's instrument functions
        # give one.
        reads["resolution"] += 1
        return lambda mz: 60_000.0

    lists_of = sample_inputs._fetch_known_isotopes

    async def known_isotopes(*args, **kwargs):
        reads["lists"] += 1
        return await lists_of(*args, **kwargs)

    for module in (sample_inputs, model_readers):
        monkeypatch.setattr(module, "_resolution_of", resolution_of)
    monkeypatch.setattr(sample_inputs, "_fetch_known_isotopes", known_isotopes)
    judged: list = []
    stage_list = batch_rejudge.run_stages

    async def keep_rows(ctx):
        ctx = await stage_list(ctx)
        judged.append((ctx.result, ctx.kept))
        return ctx

    monkeypatch.setattr(batch_rejudge, "run_stages", keep_rows)
    anchors = frozenset(await _held_anchors(async_session_factory, sample))
    kept, config = KeptMeasurement(), PeakAssignmentConfig()

    await batch_rejudge.rejudge_sample(
        batch_id, sample, config, corroborated=anchors, kept=kept
    )
    memo = kept.envelopes[sample]
    predicted = memo.predicted
    assert predicted > 0
    assert reads == {"resolution": 1, "lists": 1}
    await batch_rejudge.rejudge_sample(
        batch_id, sample, config, corroborated=anchors, kept=kept
    )
    assert reads == {"resolution": 1, "lists": 1}
    assert memo.predicted == predicted
    assert memo.asked > predicted
    await batch_rejudge.rejudge_sample(batch_id, sample, config, corroborated=anchors)
    assert reads == {"resolution": 2, "lists": 2}

    with_kept, without = judged[1][0], judged[2][0]
    assert judged[2][1] is None
    assert with_kept and _as_judged(with_kept) == _as_judged(without)


def _as_judged(rows: list[dict]) -> list[dict]:
    """Judged rows as what they say: each row's id, and every id of another
    row in it, as the peak that row is on."""
    peak_of = {row["peak_assignment_id"]: row["sample_peak_id"] for row in rows}

    def named(value):
        if isinstance(value, dict):
            return {key: named(item) for key, item in value.items()}
        if isinstance(value, list):
            return [named(item) for item in value]
        return peak_of.get(value, value) if isinstance(value, str) else value

    return sorted(
        (named(row) for row in rows),
        key=lambda row: (row["sample_peak_id"], str(row.get("assigned_formula"))),
    )


async def _held_anchors(session_factory, sample_item_id) -> set[str]:
    """The batch peaks a sample holds a member of."""
    async with session_factory() as session:
        return set(
            (
                await session.execute(
                    select(BatchPeakOccurrence.batch_peak_id).where(
                        BatchPeakOccurrence.sample_item_id == sample_item_id
                    )
                )
            )
            .scalars()
            .all()
        )


async def test_a_sample_whose_run_recorded_no_model_is_measured_whole_each_time(
    async_session_factory, known_batch, monkeypatch
):
    """A sample no run recorded a measurement model for is read at a stand-in
    its refit refits (MAS-1071): nothing is kept of it, every judging scores
    every reading, and the judging says so."""
    from mascope_backend.api.new.peak_assignments.batch_rejudge import rejudge_sample
    from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
    from mascope_backend.api.new.peak_assignments.kept_measurement import (
        KeptMeasurement,
    )

    sample = known_batch["samples"]["S04"]
    _stub_the_stage_list(monkeypatch, {})
    scored: list[set] = []
    scorer = pipeline.score_seeds

    async def spy(sample_row, seeds, params, **kwargs):
        scored.append(set(seeds))
        return await scorer(sample_row, seeds, params, **kwargs)

    monkeypatch.setattr(pipeline, "score_seeds", spy)
    anchors = frozenset(await _held_anchors(async_session_factory, sample))
    kept, config = KeptMeasurement(), PeakAssignmentConfig()
    for _ in range(2):
        counts = await rejudge_sample(
            known_batch["batch_id"], sample, config, corroborated=anchors, kept=kept
        )
        assert counts["samples_unrecorded"] == 1
        assert "readings_kept" not in counts
    assert len(scored) == 2 and scored[0] == scored[1] and scored[0]
    assert sample not in kept.samples


# --- a split listed compound and the shared-reading mark (MAS-1732) ----------------

#: What a sample's member of the siloxane's second batch peak reads: the
#: listed compound, the siloxane as an ordinary analyte, or nothing.
_LISTED = ("M0", "assigned", D4, "database")
_D4_ANALYTE = ("M0", "assigned", D4, "untargeted")
_UNREAD = ("unassigned", "unassigned", None, None)


async def _split_the_siloxane(session_factory, batch, readings):
    """A second batch peak of the siloxane, 3 ppm higher, whose members read
    it as ``readings`` says; folded into the consensus, so both batch peaks
    read the siloxane's formula, mechanism and ion. Its id."""
    samples, ids = batch["samples"], batch["ids"]
    twin_id = "~" + gen_id(15)
    async with session_factory() as session:
        siloxane = await session.get(BatchPeak, ids["d"])
        twin = BatchPeak(
            **{
                column.name: getattr(siloxane, column.name)
                for column in BatchPeak.__table__.columns
            }
        )
        twin.batch_peak_id = twin_id
        twin.mz = siloxane.mz * (1 + 3e-6)
        registry = list(siloxane.candidates or [])
        session.add(twin)
        await session.flush()
        for name, (role, tier, formula, source) in readings.items():
            session.add(
                BatchPeakOccurrence(
                    batch_peak_id=twin_id,
                    sample_item_id=samples[name],
                    sample_peak_id="tw",
                    mz_delta_ppm=0.0,
                    intensity=1e5,
                    tier=tier_code(tier),
                    fit_score=0.9 if role == "M0" else None,
                    candidate=None
                    if formula is None
                    else candidate_index(
                        registry, formula, D4_ION, MECH, source=source
                    ),
                    role=role_code(role),
                )
            )
        twin.candidates = registry
        await session.commit()
    await recompute_batch_consensus(batch["batch_id"], {twin_id})
    return twin_id


async def _the_pair(session_factory, batch, twin_id):
    async with session_factory() as session:
        return (
            await session.get(BatchPeak, batch["ids"]["d"]),
            await session.get(BatchPeak, twin_id),
        )


async def test_a_twin_the_stage_holds_keeps_its_record_and_gets_no_mark(
    async_session_factory, known_batch, monkeypatch
):
    """The siloxane's trace split: its batch peak claims, the second is held
    as its twin, in the stage's own run. The recompute inside that run read
    the pair before the twin's record was written; the mark pass after it
    leaves the twin with its twin record alone."""
    twin_id = await _split_the_siloxane(
        async_session_factory,
        known_batch,
        {"S03": _LISTED, "S04": _D4_ANALYTE, "S05": _UNREAD},
    )
    monkeypatch.setattr(batch_known_species, "WRITE_CHUNK", 1)
    await run_batch_known_species(known_batch["batch_id"])

    siloxane, twin = await _the_pair(async_session_factory, known_batch, twin_id)
    assert (twin.consensus_formula, twin.ionization_mechanism_id) == (D4, MECH)
    assert twin.consensus_ion_formula == siloxane.consensus_ion_formula
    assert _record(twin)["held"] == "twin"
    assert _record(twin)["twin_of"] == known_batch["ids"]["d"]
    assert shared_reading_of(twin) is None
    assert shared_reading_of(siloxane) is None


async def test_a_split_the_stage_holds_no_twin_of_is_marked(
    async_session_factory, known_batch
):
    """A second batch peak of the siloxane in one sample: decided unpooled,
    with no twin record, so the mark is what says it reads the siloxane's
    ion a second time."""
    twin_id = await _split_the_siloxane(
        async_session_factory, known_batch, {"S03": _LISTED}
    )
    await run_batch_known_species(known_batch["batch_id"])

    siloxane, twin = await _the_pair(async_session_factory, known_batch, twin_id)
    assert _record(twin)["verdict"] == "unpooled"
    assert _record(twin)["twin_of"] is None
    mark = shared_reading_of(twin)
    assert mark["principal"] == known_batch["ids"]["d"]
    assert mark["shared_samples"] == 1
    assert shared_reading_of(siloxane) is None


async def test_a_claimer_with_fewer_members_than_its_twin_is_the_principal(
    async_session_factory, known_batch, monkeypatch
):
    """The siloxane's batch peak keeps three members and its split takes
    four, all reading the listed compound. The split has nothing left to
    claim, so the siloxane claims and the split, with more members, is held
    as its twin: the siloxane is the principal, so neither carries a mark."""
    ids, samples = known_batch["ids"], known_batch["samples"]
    async with async_session_factory() as session:
        await session.execute(
            delete(BatchPeakOccurrence).where(
                BatchPeakOccurrence.batch_peak_id == ids["d"],
                BatchPeakOccurrence.sample_item_id.in_(
                    [samples["S00"], samples["S01"], samples["S02"]]
                ),
            )
        )
        await session.commit()
    await recompute_batch_consensus(known_batch["batch_id"], {ids["d"]})
    twin_id = await _split_the_siloxane(
        async_session_factory,
        known_batch,
        {name: _LISTED for name in ("S00", "S01", "S02", "S03")},
    )
    monkeypatch.setattr(batch_known_species, "WRITE_CHUNK", 1)
    await run_batch_known_species(known_batch["batch_id"])

    siloxane, twin = await _the_pair(async_session_factory, known_batch, twin_id)
    assert twin.consensus_ion_formula == siloxane.consensus_ion_formula
    assert _record(twin)["held"] == "twin"
    assert _record(twin)["twin_of"] == ids["d"]
    assert _record(siloxane)["verdict"] == "present"
    assert shared_reading_of(siloxane) is None
    assert shared_reading_of(twin) is None
