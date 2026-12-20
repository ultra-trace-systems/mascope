"""Integration tests for the batch-peak fold-in controller.

Seeds a two-sample batch (a shared m/z, two unique m/z, and an unassigned peak)
and folds each sample, asserting the load-bearing behaviours end-to-end against a
real database: append-only anchor stability, cross-sample consensus, unassigned
peaks as first-class batch peaks, idempotent re-folding, and -- driving the race
deliberately -- that concurrent folds of one batch cannot duplicate an anchor.
"""

import asyncio
from collections import defaultdict
from contextlib import suppress
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text, update
from test_utils import captured_logs  # the tests root, on sys.path

from mascope_backend.api.controllers.sample.files.process import (
    service as process_service,
)
from mascope_backend.api.controllers.sample.files.sample_files_controller import (
    delete_sample_file_db_record,
)
from mascope_backend.api.controllers.sample.items.sample_items_controller import (
    delete_sample_items,
    move_sample_items,
)
from mascope_backend.api.new.peak_assignments import (
    batch_fold,
    batch_peaks,
    batch_peaks_controller,
    batch_rejudge,
    batch_runs,
    batch_stages,
    batch_staleness,
    continuity,
    member_removal,
)
from mascope_backend.api.new.peak_assignments.batch_export import (
    get_batch_peak_members,
)
from mascope_backend.api.new.peak_assignments.batch_fold import (
    backfill_outcome,
    backfill_sample_batch_peaks,
    rebuild_batch_ledger,
)
from mascope_backend.api.new.peak_assignments.batch_peaks import (
    mz_from_delta,
    role_name,
    tier_name,
)
from mascope_backend.api.new.peak_assignments.batch_peaks_controller import (
    fold_sample_into_batch_peaks,
)
from mascope_backend.api.new.peak_assignments.batch_peaks_records import (
    get_batch_peak_counterpart,
    get_batch_peak_ledger,
    get_batch_peak_series,
)
from mascope_backend.api.new.peak_assignments.batch_runs import (
    ACTION_SEARCH,
    complete_run,
    start_run,
)
from mascope_backend.api.new.peak_assignments.fold_view import (
    fold_assignment_id,
    fold_run_id,
)
from mascope_backend.api.new.peak_assignments.ledger_reads import (
    get_peak_assignment_detail,
    get_peak_assignments,
)
from mascope_backend.api.new.peak_assignments.sample_status import (
    get_batch_sample_assignment_status,
)
from mascope_backend.db import (
    BatchPeak,
    BatchPeakOccurrence,
    BatchPeakRun,
    BatchPeakStage,
    Dataset,
    IonizationMode,
    PeakAssignment,
    PeakAssignmentRun,
    SampleBatch,
    SampleFile,
    SampleItem,
    TargetCompound,
    Workspace,
)
from mascope_backend.db.id import gen_id
from mascope_backend.socket.records import service as records_service


pytestmark = pytest.mark.asyncio

# (peak_id, mz, neutral_formula, ion_formula, role, tier, fit, intensity, mz_err_ppm)
_SPECS = {
    "A": [
        ("A1", 181.0707, "C6H12O6", "C6H13O6+", "M0", "assigned", 0.95, 5000.0, 1.0),
        ("A2", 200.0500, "C10H8O", "C10H9O+", "M0", "candidate", 0.60, 800.0, 1.0),
        ("A3", 250.1000, None, None, "unassigned", "unassigned", None, 300.0, None),
    ],
    "B": [
        # B1 shares A1's m/z -> must snap to the SAME anchor (append-only).
        ("B1", 181.0707, "C6H12O6", "C6H13O6+", "M0", "assigned", 0.90, 4500.0, 1.0),
        ("B2", 300.2000, "C12H10", "C12H11+", "M0", "assigned", 0.85, 2000.0, 1.0),
    ],
}


async def _seed(session, now):
    ws, ds, batch = gen_id(), gen_id(), gen_id()
    session.add(
        Workspace(
            workspace_id=ws,
            workspace_name=f"Batch Peak WS {ws}",
            workspace_status="active",
            workspace_utc_created=now,
            workspace_utc_modified=now,
        )
    )
    session.add(
        Dataset(
            dataset_id=ds,
            workspace_id=ws,
            dataset_name="BP DS",
            dataset_utc_created=now,
        )
    )
    session.add(
        SampleBatch(
            sample_batch_id=batch,
            dataset_id=ds,
            sample_batch_name="BP Batch",
            sample_batch_utc_created=now,
        )
    )
    samples = {}
    for name, rows in _SPECS.items():
        sf, si, run = gen_id(), gen_id(), gen_id()
        session.add(
            SampleFile(
                sample_file_id=sf,
                filename=f"orbi-bp-test-{name}-{sf}.zarr",
                instrument="orbi-test",
                datetime=datetime(2026, 7, 4, 12, 0, 0),
                datetime_utc=now,
                length=60.0,
                range=[50.0, 500.0],
                polarity="+",
            )
        )
        session.add(
            SampleItem(
                sample_item_id=si,
                sample_batch_id=batch,
                sample_file_id=sf,
                sample_item_name=f"BP Sample {name}",
                sample_item_type="sample",
                polarity="+",
                sample_item_utc_created=now,
            )
        )
        session.add(
            PeakAssignmentRun(
                peak_assignment_run_id=run,
                sample_item_id=si,
                engine_version="0.1.0-test",
                status="completed",
                peak_assignment_run_utc_created=now,
                peak_assignment_run_utc_completed=now,
            )
        )
        for pid, mz, nf, ionf, role, tier, fit, inten, err in rows:
            session.add(
                PeakAssignment(
                    peak_assignment_id=gen_id(32),
                    peak_assignment_run_id=run,
                    sample_item_id=si,
                    sample_peak_id=pid,
                    sample_peak_mz=mz,
                    sample_peak_intensity=inten,
                    role=role,
                    assigned_formula=nf,
                    ion_formula=ionf,
                    source=("database" if nf else None),
                    fit_score=fit,
                    mz_error_ppm=err,
                    tier=tier,
                )
            )
        samples[name] = si
    await session.commit()
    return batch, samples


@pytest_asyncio.fixture
async def seeded(async_session_factory, patch_db, pa_sample_view):
    now = datetime.now(timezone.utc)
    async with async_session_factory() as session:
        return await _seed(session, now)


async def _batch_peaks(session_factory, batch):
    async with session_factory() as s:
        return (
            (
                await s.execute(
                    select(BatchPeak).where(BatchPeak.sample_batch_id == batch)
                )
            )
            .scalars()
            .all()
        )


async def test_fold_is_append_only_with_cross_sample_consensus(
    async_session_factory, seeded
):
    batch, samples = seeded

    # --- Fold sample A: three anchors (two assigned, one unassigned). ---
    assert await fold_sample_into_batch_peaks(samples["A"]) == batch
    peaks_a = await _batch_peaks(async_session_factory, batch)
    assert len(peaks_a) == 3
    anchor181 = next(p for p in peaks_a if p.consensus_formula == "C6H12O6")
    id181, mz181 = anchor181.batch_peak_id, anchor181.mz
    assert anchor181.n_present == 1

    # --- Fold sample B: B1 snaps to the existing 181 anchor, B2 mints one. ---
    assert await fold_sample_into_batch_peaks(samples["B"]) == batch
    peaks_b = {
        p.batch_peak_id: p for p in await _batch_peaks(async_session_factory, batch)
    }
    assert len(peaks_b) == 4  # 181 (shared) + 200 + 250 + 300

    # Append-only: the shared anchor keeps its id AND its frozen m/z.
    assert id181 in peaks_b
    assert peaks_b[id181].mz == mz181

    shared = peaks_b[id181]
    assert shared.n_present == 2
    assert shared.consensus_formula == "C6H12O6"
    assert shared.consensus_tier == "assigned"
    assert shared.support_fraction == pytest.approx(1.0)

    async with async_session_factory() as s:
        occ = (
            (
                await s.execute(
                    select(BatchPeakOccurrence).where(
                        BatchPeakOccurrence.batch_peak_id == id181
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(occ) == 2
    assert {o.sample_item_id for o in occ} == {samples["A"], samples["B"]}


async def test_unassigned_peak_is_a_first_class_batch_peak(
    async_session_factory, seeded
):
    batch, samples = seeded
    await fold_sample_into_batch_peaks(samples["A"])
    peaks = await _batch_peaks(async_session_factory, batch)
    unassigned = [p for p in peaks if p.consensus_formula is None]
    assert len(unassigned) == 1
    assert unassigned[0].consensus_tier == "unassigned"
    assert unassigned[0].n_present == 1  # still a drawable trace


async def test_refold_is_idempotent(async_session_factory, seeded):
    batch, samples = seeded
    await fold_sample_into_batch_peaks(samples["A"])
    await fold_sample_into_batch_peaks(samples["B"])
    await fold_sample_into_batch_peaks(samples["A"])  # re-fold A

    peaks = await _batch_peaks(async_session_factory, batch)
    assert len(peaks) == 4
    shared = next(p for p in peaks if p.consensus_formula == "C6H12O6")
    assert shared.n_present == 2

    async with async_session_factory() as s:
        occ = (
            (
                await s.execute(
                    select(BatchPeakOccurrence).where(
                        BatchPeakOccurrence.batch_peak_id == shared.batch_peak_id
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(occ) == 2  # not duplicated
    assert len({o.sample_item_id for o in occ}) == 2


async def test_refold_with_unchanged_members_leaves_the_anchors_unwritten(
    async_session_factory, seeded
):
    """Re-folding a sample reaches the consensus it reached before, so no anchor
    is rewritten and no modified stamp moves. This is what keeps a fold from
    rewriting most of the batch every time a sample arrives."""
    batch, samples = seeded
    await fold_sample_into_batch_peaks(samples["A"])
    await fold_sample_into_batch_peaks(samples["B"])
    before = {
        p.batch_peak_id: p.batch_peak_utc_modified
        for p in await _batch_peaks(async_session_factory, batch)
    }

    await fold_sample_into_batch_peaks(samples["A"])  # re-fold A, nothing changes

    after = {
        p.batch_peak_id: p.batch_peak_utc_modified
        for p in await _batch_peaks(async_session_factory, batch)
    }
    assert after == before


def _consensus_of(peak):
    """The consensus columns of an anchor, as a comparable tuple."""
    return (
        peak.consensus_formula,
        peak.consensus_ion_formula,
        peak.ionization_mechanism_id,
        peak.consensus_tier,
        peak.best_fit_score,
        peak.support_fraction,
        peak.n_present,
        peak.is_ambiguous,
        peak.max_intensity,
        peak.isotopologue_of,
        peak.batch_peak_utc_modified,
    )


async def test_backfill_leaves_anchors_no_fold_touched_alone(
    async_session_factory, seeded
):
    """A backfill recomputes only what its folds wrote, never the whole batch.

    Folding nothing must change nothing: with no completed run left the pass
    has no anchors to walk, and an anchor nobody touched keeps its consensus -
    modified stamp included - exactly as it was.
    """
    batch, samples = seeded
    await fold_sample_into_batch_peaks(samples["A"])
    await fold_sample_into_batch_peaks(samples["B"])
    before = {
        p.batch_peak_id: _consensus_of(p)
        for p in await _batch_peaks(async_session_factory, batch)
    }
    # There is a consensus worth preserving.
    assert any(c[1] for c in before.values())

    # Prune every run of the batch, as the nightly retention pass would.
    async with async_session_factory() as s:
        await s.execute(
            delete(PeakAssignmentRun).where(
                PeakAssignmentRun.sample_item_id.in_(list(samples.values()))
            )
        )
        await s.commit()

    # The precondition the wipe needs: members with no assignment row left.
    async with async_session_factory() as s:
        links = (
            (
                await s.execute(
                    select(BatchPeakOccurrence.peak_assignment_id)
                    .join(
                        BatchPeak,
                        BatchPeak.batch_peak_id == BatchPeakOccurrence.batch_peak_id,
                    )
                    .where(BatchPeak.sample_batch_id == batch)
                )
            )
            .scalars()
            .all()
        )
    assert links and all(link is None for link in links)

    folded, failed = await backfill_sample_batch_peaks(batch)
    assert (folded, failed) == (0, 0)  # no completed run left to fold

    after = {
        p.batch_peak_id: _consensus_of(p)
        for p in await _batch_peaks(async_session_factory, batch)
    }
    assert after == before


async def test_every_chunk_of_a_split_recompute_does_its_work(
    async_session_factory, seeded, monkeypatch
):
    """The recompute walks its anchors in chunks, because a fold's touched set is
    one anchor per detected peak and asyncpg refuses a query carrying more than
    32767 bind parameters. EVERY chunk has to be walked, so the membership is
    changed first and each anchor is put in a chunk of its own: a walk that
    stopped after the first chunk would leave the later anchors stale, which
    comparing a re-fold against already-correct values could never catch.
    """
    batch, samples = seeded
    await fold_sample_into_batch_peaks(samples["A"])
    await fold_sample_into_batch_peaks(samples["B"])
    before = {
        p.batch_peak_id: p.n_present
        for p in await _batch_peaks(async_session_factory, batch)
    }
    assert sorted(before.values()) == [1, 1, 1, 2]  # 181 shared, three unique

    # Take sample A out from under every anchor it occupied, so each of those
    # anchors now has real work waiting for it: one to drop to n_present 1, two
    # to lose their last member and be deleted.
    async with async_session_factory() as s:
        await s.execute(
            delete(BatchPeakOccurrence).where(
                BatchPeakOccurrence.sample_item_id == samples["A"]
            )
        )
        await s.commit()

    monkeypatch.setattr(batch_peaks_controller, "_CONSENSUS_CHUNK", 1)
    async with async_session_factory() as s:
        await batch_peaks_controller._recompute_consensus(
            s, set(before), datetime.now(timezone.utc)
        )
        await s.commit()

    after = {
        p.batch_peak_id: p.n_present
        for p in await _batch_peaks(async_session_factory, batch)
    }
    # Only B's two anchors survive, both at one member - which requires every
    # one of the four single-anchor chunks to have been walked.
    assert sorted(after.values()) == [1, 1]
    assert len(after) == 2


async def test_a_recompute_survives_more_ids_than_the_driver_can_bind(
    async_session_factory, seeded
):
    """asyncpg refuses a query carrying more than 32767 bind parameters, and a
    fold's touched set is one anchor per detected peak - the ingest ceiling
    admits a hundred thousand of them. The recompute therefore has to survive a
    set far past that cap.

    Driven directly rather than by seeding 40k peaks: the recompute takes its id
    set as an argument, so the statement under test is the same one and the test
    costs a second instead of minutes.
    """
    batch, samples = seeded
    await fold_sample_into_batch_peaks(samples["A"])
    await fold_sample_into_batch_peaks(samples["B"])
    anchors = await _batch_peaks(async_session_factory, batch)
    shared = next(a.batch_peak_id for a in anchors if a.n_present == 2)
    padding = {f"pad-{i:07d}" for i in range(40_000)}

    # Negative control: the unchunked IN this replaced really does raise, so a
    # pass below cannot be passing vacuously.
    async with async_session_factory() as s:
        with pytest.raises(Exception, match="cannot exceed 32767"):
            await s.execute(
                select(BatchPeak).where(BatchPeak.batch_peak_id.in_(list(padding)))
            )

    # Give the pass real work, so it is the recompute being proven and not just
    # the absence of a driver error: drop sample B from every anchor it occupied.
    async with async_session_factory() as s:
        await s.execute(
            delete(BatchPeakOccurrence).where(
                BatchPeakOccurrence.sample_item_id == samples["B"]
            )
        )
        await s.commit()

    # The chunked path: real anchors recomputed, the 40k absent ids no-op.
    async with async_session_factory() as s:
        await batch_peaks_controller._recompute_consensus(
            s, {a.batch_peak_id for a in anchors} | padding, datetime.now(timezone.utc)
        )
        await s.commit()
    after = {
        p.batch_peak_id: p for p in await _batch_peaks(async_session_factory, batch)
    }
    assert after[shared].n_present == 1  # B really was folded out
    assert len(after) == 3  # B's own anchor lost its last member and went


async def test_series_full_load_applies_occupancy_filter(async_session_factory, seeded):
    batch, samples = seeded
    await fold_sample_into_batch_peaks(samples["A"])
    await fold_sample_into_batch_peaks(samples["B"])

    # Default occupancy (present in >= 2 samples): only the shared 181 peak.
    res = await get_batch_peak_series(sample_batch_id=batch)
    assert res["results"] == 1
    rec = res["data"][0]
    assert rec["consensus_formula"] == "C6H12O6"
    assert rec["consensus_tier"] == "assigned"
    assert rec["n_present"] == 2
    series = rec["peak_series"]
    assert set(series["sample_item_ids"]) == {samples["A"], samples["B"]}
    assert set(series["intensities"]) == {5000.0, 4500.0}
    assert series["tiers"] == ["assigned", "assigned"]

    # min_n_present=1 keeps every batch peak (181 + 200 + 250 + 300).
    res_all = await get_batch_peak_series(sample_batch_id=batch, min_n_present=1)
    assert res_all["results"] == 4


async def test_series_carries_the_sample_peak_behind_each_point(
    async_session_factory, seeded
):
    """The series pairs each sample with the peak folded in from it.

    This is what lets a click on a chart point land on the peak it was drawn
    from: without it the point knows its batch peak and its sample but not which
    of that sample's peaks it is. Row order is not guaranteed, so the arrays are
    asserted as pairs rather than by position.
    """
    batch, samples = seeded
    await fold_sample_into_batch_peaks(samples["A"])
    await fold_sample_into_batch_peaks(samples["B"])

    res = await get_batch_peak_series(sample_batch_id=batch)
    series = res["data"][0]["peak_series"]

    # The shared 181 peak was folded from A1 in sample A and B1 in sample B.
    assert dict(zip(series["sample_item_ids"], series["sample_peak_ids"])) == {
        samples["A"]: "A1",
        samples["B"]: "B1",
    }
    # Parallel to every other array, so a point index means the same thing in all.
    assert len(series["sample_peak_ids"]) == len(series["intensities"])

    # An unassigned batch peak carries its sample peak too -- it is a first-class
    # trace, and clicking it is how you get to a peak nothing was assigned to.
    res_all = await get_batch_peak_series(sample_batch_id=batch, min_n_present=1)
    unassigned = next(r for r in res_all["data"] if r["consensus_tier"] == "unassigned")
    assert unassigned["peak_series"]["sample_peak_ids"] == ["A3"]


async def test_series_sample_slice_ignores_occupancy(async_session_factory, seeded):
    batch, samples = seeded
    await fold_sample_into_batch_peaks(samples["A"])
    await fold_sample_into_batch_peaks(samples["B"])

    # A single-sample slice returns sample A's three peaks, each series limited to A.
    res = await get_batch_peak_series(sample_item_ids=[samples["A"]])
    assert res["results"] == 3
    for rec in res["data"]:
        assert rec["peak_series"]["sample_item_ids"] == [samples["A"]]


async def test_backfill_folds_every_sample_of_the_batch(async_session_factory, seeded):
    batch, samples = seeded
    # Backfill from the samples' existing completed runs (no re-assignment).
    # The failure count is what tells "nothing was assigned" apart from "every
    # fold raised", which are the same zero to the caller otherwise.
    folded, failed = await backfill_sample_batch_peaks(batch)
    assert (folded, failed) == (2, 0)

    peaks = await _batch_peaks(async_session_factory, batch)
    assert len(peaks) == 4  # same as folding A and B one by one
    shared = next(p for p in peaks if p.consensus_formula == "C6H12O6")
    assert shared.n_present == 2


async def test_ledger_returns_metadata_without_series(async_session_factory, seeded):
    batch, samples = seeded
    await fold_sample_into_batch_peaks(samples["A"])
    await fold_sample_into_batch_peaks(samples["B"])

    # Default occupancy (>= 2 samples): only the shared 181 peak, metadata only.
    res = await get_batch_peak_ledger(sample_batch_id=batch)
    assert res["results"] == 1
    rec = res["data"][0]
    assert rec["consensus_formula"] == "C6H12O6"
    assert rec["n_present"] == 2
    assert "peak_series" not in rec  # ledger is metadata-only

    # min_n_present=1 lists every batch peak, still without per-sample series.
    res_all = await get_batch_peak_ledger(sample_batch_id=batch, min_n_present=1)
    assert res_all["results"] == 4
    assert all("peak_series" not in r for r in res_all["data"])


# --- the fold-in lock -------------------------------------------------------
#
# Two folds of one batch that both read the frozen anchor set before either
# commits each mint their own anchor for the species they share, and since
# anchors never move the split is permanent. The two tests below drive that race
# on purpose: one fold is held open after it has read the anchors and minted its
# own, and the other is released into that window. With the lock the second fold
# cannot get in and the species keeps one anchor; with the lock patched out the
# same harness produces the duplicate -- which is what proves the passing test
# is not passing vacuously.
#
# The gate only ever holds the fold that arrives FIRST, only until the second
# reaches its anchor read, and only for a bounded time. So it cannot deadlock
# against the lock it is testing: under the lock the second fold never reaches
# that read, and the first waits out the hold alone and commits.

#: How long the first fold holds the window open under the lock. Nothing can
#: signal it early there -- the second fold is blocked before the anchor read
#: that would -- so this is always paid in full and is the whole cost of that
#: test. The assertions do not depend on its length: whether the second fold
#: waits on the lock or arrives after the release, it reads a committed anchor
#: set either way.
_LOCKED_HOLD_SECONDS = 1.0

#: The same hold with the lock removed, where it means the opposite thing: a
#: ceiling the second fold is expected to beat, not a wait. It costs nothing to
#: be generous (reaching the anchor read ends it early, and always does), and
#: being generous is what keeps a slow first connection on a cold pool from
#: overrunning it -- which would silently turn the race into a serialized run
#: and fail the test for a reason that is not the code's.
_UNLOCKED_HOLD_SECONDS = 10.0

#: Ceiling on the whole two-fold run, so a fold that raises before it reaches
#: the window fails the test instead of hanging the suite on an event that will
#: never be set.
_FOLD_RACE_TIMEOUT_SECONDS = 30.0


class _FoldGate:
    """Holds the first fold open inside its read-mint-insert window.

    ``in_window`` fires once a fold has read the anchor set and minted its own
    anchors but has not yet committed; ``second_read_anchors`` fires when a
    second fold reaches its own anchor read, which is what the first one is
    waiting to see. Under the fold-in lock the second never gets there while the
    window is open -- that is the whole point -- so the wait is bounded rather
    than a rendezvous.

    ``raced`` is the verdict: whether the second fold reached its anchor read
    *while the first still held the window open*. It has to be sampled at the
    moment the hold ends, because the second fold reads the anchors either way
    in the end -- under the lock it just does so afterwards, off a committed
    anchor set. Reading the event after both folds return would say "yes" to
    both the serialized and the racing run.
    """

    def __init__(self) -> None:
        self.in_window = asyncio.Event()
        self.second_read_anchors = asyncio.Event()
        self.anchor_reads = 0
        self.folds_in_window = 0
        self.raced: bool | None = None


def _install_fold_gate(monkeypatch, hold_seconds: float) -> _FoldGate:
    """Patch the two seams the race needs and return the gate driving them.

    ``_recompute_consensus`` is the last thing a fold awaits before its commit,
    so it sits inside the window and after the anchor mint; ``AnchorSet`` is
    constructed exactly once per fold, immediately after the anchor read, so
    counting its constructions counts folds that got as far as reading.
    """
    gate = _FoldGate()
    real_recompute = batch_peaks_controller._recompute_consensus
    real_anchor_set = batch_peaks_controller.AnchorSet

    async def gated_recompute(session, batch_peak_ids, now):
        gate.folds_in_window += 1
        if gate.folds_in_window == 1:
            gate.in_window.set()
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(gate.second_read_anchors.wait(), hold_seconds)
            gate.raced = gate.second_read_anchors.is_set()
        return await real_recompute(session, batch_peak_ids, now)

    def counting_anchor_set(anchors=()):
        gate.anchor_reads += 1
        if gate.anchor_reads >= 2:
            gate.second_read_anchors.set()
        return real_anchor_set(anchors)

    monkeypatch.setattr(batch_peaks_controller, "_recompute_consensus", gated_recompute)
    monkeypatch.setattr(batch_peaks_controller, "AnchorSet", counting_anchor_set)
    return gate


async def _fold_two_samples_concurrently(gate, samples) -> list:
    """Fold A and B at once, B entering only once A is inside its window."""

    async def first():
        return await fold_sample_into_batch_peaks(samples["A"])

    async def second():
        await gate.in_window.wait()
        return await fold_sample_into_batch_peaks(samples["B"])

    return await asyncio.wait_for(
        asyncio.gather(first(), second()), _FOLD_RACE_TIMEOUT_SECONDS
    )


def _anchors_near(peaks, mz: float, tol_ppm: float = 5.0) -> list:
    """The batch peaks within ``tol_ppm`` of ``mz`` -- one species' anchors."""
    return [p for p in peaks if abs(p.mz - mz) / mz * 1e6 <= tol_ppm]


async def test_concurrent_folds_of_one_batch_keep_one_anchor_per_species(
    async_session_factory, seeded, monkeypatch
):
    """The lock serializes the window, so the shared species keeps one anchor."""
    batch, samples = seeded
    gate = _install_fold_gate(monkeypatch, _LOCKED_HOLD_SECONDS)

    assert await _fold_two_samples_concurrently(gate, samples) == [batch, batch]

    # The lock held: the second fold never reached the anchor read while the
    # first had the window open, so it read a committed anchor set afterwards.
    assert gate.raced is False

    peaks = await _batch_peaks(async_session_factory, batch)
    assert len(peaks) == 4  # 181 (shared) + 200 + 250 + 300

    shared = _anchors_near(peaks, 181.0707)
    assert len(shared) == 1
    assert shared[0].n_present == 2  # both samples on one trace
    assert shared[0].consensus_formula == "C6H12O6"
    assert shared[0].support_fraction == pytest.approx(1.0)


async def test_concurrent_folds_without_the_lock_split_one_species(
    async_session_factory, seeded, monkeypatch
):
    """Negative control: the same race, lock removed, mints the duplicate.

    This is what the fold did before ``_acquire_batch_fold_lock`` existed, and
    it is what makes the test above meaningful -- without it, a fold that simply
    never interleaved would pass just as well.
    """
    batch, samples = seeded
    gate = _install_fold_gate(monkeypatch, _UNLOCKED_HOLD_SECONDS)

    async def _no_lock(session, sample_batch_id):
        return None

    # Every module that takes the lock reads it as its own name.
    for module in (
        batch_peaks_controller,
        batch_runs,
        batch_rejudge,
        continuity,
        batch_staleness,
        batch_stages,
    ):
        monkeypatch.setattr(module, "_acquire_batch_fold_lock", _no_lock)

    assert await _fold_two_samples_concurrently(gate, samples) == [batch, batch]

    # The second fold really did read the anchor set inside the first's window;
    # that is the race, not a timing accident.
    assert gate.raced is True

    peaks = await _batch_peaks(async_session_factory, batch)
    assert len(peaks) == 5  # one more than the serialized fold produces

    # One species, two anchors, neither of which knows about the other sample --
    # and because anchors are frozen, no later fold ever merges them.
    shared = _anchors_near(peaks, 181.0707)
    assert len(shared) == 2
    assert [p.n_present for p in shared] == [1, 1]


async def test_counterpart_follows_a_peak_into_another_sample(seeded):
    """A peak resolves to the sample peak that shares its anchor.

    This is the mapping read backwards: A1 and B1 are different sample peaks at
    the same m/z, so they fold into one batch peak, and that is what makes them
    "the same peak" for a user moving between the two samples. Asserted in both
    directions, because the follow runs whichever way the user goes.
    """
    _, samples = seeded
    await fold_sample_into_batch_peaks(samples["A"])
    await fold_sample_into_batch_peaks(samples["B"])

    forward = await get_batch_peak_counterpart(
        sample_item_id=samples["A"],
        sample_peak_id="A1",
        target_sample_item_id=samples["B"],
    )
    assert forward["results"] == 1
    assert forward["data"][0]["sample_peak_id"] == "B1"
    assert forward["data"][0]["sample_item_id"] == samples["B"]

    back = await get_batch_peak_counterpart(
        sample_item_id=samples["B"],
        sample_peak_id="B1",
        target_sample_item_id=samples["A"],
    )
    assert back["results"] == 1
    assert back["data"][0]["sample_peak_id"] == "A1"
    # Both directions travel through the one anchor, so they agree on it.
    assert back["data"][0]["batch_peak_id"] == forward["data"][0]["batch_peak_id"]


async def test_counterpart_is_empty_when_the_species_is_absent(seeded):
    """No counterpart is an ordinary answer, not a failure.

    A2 was seen only in sample A, so its anchor has no member in sample B. The
    caller reads that as "leave the selection empty", which is why it must come
    back as a successful empty result rather than as an error.
    """
    _, samples = seeded
    await fold_sample_into_batch_peaks(samples["A"])
    await fold_sample_into_batch_peaks(samples["B"])

    result = await get_batch_peak_counterpart(
        sample_item_id=samples["A"],
        sample_peak_id="A2",
        target_sample_item_id=samples["B"],
    )

    assert result["status"] == "success"
    assert result["results"] == 0
    assert result["data"] == []


async def test_counterpart_resolves_an_unassigned_peak_through_its_own_anchor(seeded):
    """An unassigned peak is resolvable by this read like any other.

    Every observed peak folds into a batch peak, assigned or not, so the follow
    is not a privilege of assigned species -- which matters, because comparing
    an unexplained m/z across samples is exactly when you want it. Only sample A
    saw this m/z, so what is asserted here is that the peak has an anchor and
    resolves through it; the cross-sample hop is covered above.
    """
    _, samples = seeded
    await fold_sample_into_batch_peaks(samples["A"])

    # A3 is the unassigned peak; it has an anchor of its own in sample A.
    own = await get_batch_peak_counterpart(
        sample_item_id=samples["A"],
        sample_peak_id="A3",
        target_sample_item_id=samples["A"],
    )
    assert own["results"] == 1
    assert own["data"][0]["tier"] == "unassigned"


async def test_counterpart_is_empty_before_the_batch_is_folded(seeded):
    """Nothing to follow until batch peaks exist.

    A batch assigned before this feature, or never folded, has no occurrences at
    all -- the read has to answer that quietly rather than fail, because it is
    the state every batch starts in.
    """
    _, samples = seeded

    result = await get_batch_peak_counterpart(
        sample_item_id=samples["A"],
        sample_peak_id="A1",
        target_sample_item_id=samples["B"],
    )

    assert result["results"] == 0


async def test_counterpart_of_an_unknown_peak_is_empty(seeded):
    """An id that is not in the batch resolves to nothing, not to a wrong peak.

    Recomputing a sample's peaks mints new ids, so a stale id is a real thing to
    be handed; it must never be answered with someone else's peak.
    """
    _, samples = seeded
    await fold_sample_into_batch_peaks(samples["A"])
    await fold_sample_into_batch_peaks(samples["B"])

    result = await get_batch_peak_counterpart(
        sample_item_id=samples["A"],
        sample_peak_id="no-such-peak",
        target_sample_item_id=samples["B"],
    )

    assert result["results"] == 0


# --- the batch ledger stands on its own ---------------------------------------


async def test_the_consensus_stands_without_the_ledger_rows(
    async_session_factory, seeded
):
    """A member carries what the vote reads, and its anchor's registry carries
    the ion formula and mechanism its candidate index names - so the batch
    ledger no longer depends on the per-sample ledger it was folded from.
    Delete every run (cascading to the ledger rows and NULLing the members'
    links), recompute over those very members, and the consensus, ion formula
    included, comes out as it went in.
    """
    batch, samples = seeded
    await fold_sample_into_batch_peaks(samples["A"])
    await fold_sample_into_batch_peaks(samples["B"])
    before = {
        p.batch_peak_id: _consensus_of(p)
        for p in await _batch_peaks(async_session_factory, batch)
    }
    shared = next(i for i, c in before.items() if c[6] == 2)
    assert before[shared][1] == "C6H13O6+"  # there is an ion formula to lose

    async with async_session_factory() as s:
        await s.execute(
            delete(PeakAssignmentRun).where(
                PeakAssignmentRun.sample_item_id.in_(list(samples.values()))
            )
        )
        await s.commit()
    async with async_session_factory() as s:
        links = (
            (
                await s.execute(
                    select(BatchPeakOccurrence.peak_assignment_id).where(
                        BatchPeakOccurrence.batch_peak_id == shared
                    )
                )
            )
            .scalars()
            .all()
        )
    assert links == [None, None]

    # Recompute the very anchors whose members just lost their rows - the
    # operation that used to blank their ion formula and mechanism.
    async with async_session_factory() as s:
        await batch_peaks_controller._recompute_consensus(
            s, set(before), datetime.now(timezone.utc)
        )
        await s.commit()

    after = {
        p.batch_peak_id: _consensus_of(p)
        for p in await _batch_peaks(async_session_factory, batch)
    }
    assert after == before


async def _member_engines(session_factory, batch_peak_id) -> dict[str, str | None]:
    async with session_factory() as s:
        rows = (
            await s.execute(
                select(
                    BatchPeakOccurrence.sample_item_id, BatchPeakOccurrence.engine
                ).where(BatchPeakOccurrence.batch_peak_id == batch_peak_id)
            )
        ).all()
    return dict(rows)


async def test_a_member_names_the_engine_its_sample_was_read_by(
    async_session_factory, seeded
):
    """A sample folded from a run another engine published counts as that
    engine's on the batch peaks it joins, beside one the in-app engine read,
    and the ledger row serves the count per engine (MAS-1438). The member
    keeps its engine when the run is deleted and the consensus recomputed:
    retention deleting a run is a normal event, and the engine outlives it."""
    batch, samples = seeded
    async with async_session_factory() as s:
        await s.execute(
            update(PeakAssignmentRun)
            .where(PeakAssignmentRun.sample_item_id == samples["B"])
            .values(engine="peaky")
        )
        await s.commit()
    await fold_sample_into_batch_peaks(samples["A"])
    await fold_sample_into_batch_peaks(samples["B"])

    anchors = await _batch_peaks(async_session_factory, batch)
    shared = next(p.batch_peak_id for p in anchors if p.n_present == 2)
    expected = {samples["A"]: "mascope", samples["B"]: "peaky"}
    assert await _member_engines(async_session_factory, shared) == expected

    rows = {
        r["batch_peak_id"]: r
        for r in (await get_batch_peak_ledger(sample_batch_id=batch, min_n_present=1))[
            "data"
        ]
    }
    assert rows[shared]["member_engines"] == {"mascope": 1, "peaky": 1}
    # A batch peak only B holds is wholly the other engine's, one only A holds
    # wholly the in-app engine's.
    only_b = next(p.batch_peak_id for p in anchors if p.consensus_formula == "C12H10")
    only_a = next(p.batch_peak_id for p in anchors if p.consensus_formula == "C10H8O")
    assert rows[only_b]["member_engines"] == {"peaky": 1}
    assert rows[only_a]["member_engines"] == {"mascope": 1}

    async with async_session_factory() as s:
        await s.execute(
            delete(PeakAssignmentRun).where(
                PeakAssignmentRun.sample_item_id == samples["B"]
            )
        )
        await s.commit()
    async with async_session_factory() as s:
        await batch_peaks_controller._recompute_consensus(
            s, {p.batch_peak_id for p in anchors}, datetime.now(timezone.utc)
        )
        await s.commit()
    assert await _member_engines(async_session_factory, shared) == expected
    rows = {
        r["batch_peak_id"]: r
        for r in (await get_batch_peak_ledger(sample_batch_id=batch))["data"]
    }
    assert rows[shared]["member_engines"] == {"mascope": 1, "peaky": 1}


async def test_a_ledger_row_of_members_written_before_the_engine_counts_none(
    async_session_factory, seeded
):
    """A member written before the column names no engine, and is left out of
    the count: a batch peak none of whose members names one serves None, and
    one with a member that does counts that member alone."""
    batch, samples = seeded
    await fold_sample_into_batch_peaks(samples["A"])
    await fold_sample_into_batch_peaks(samples["B"])
    anchors = await _batch_peaks(async_session_factory, batch)
    shared = next(p.batch_peak_id for p in anchors if p.n_present == 2)
    async with async_session_factory() as s:
        await s.execute(
            update(BatchPeakOccurrence)
            .where(
                BatchPeakOccurrence.batch_peak_id.in_(
                    [p.batch_peak_id for p in anchors]
                )
            )
            .values(engine=None)
        )
        await s.execute(
            update(BatchPeakOccurrence)
            .where(
                BatchPeakOccurrence.batch_peak_id == shared,
                BatchPeakOccurrence.sample_item_id == samples["B"],
            )
            .values(engine="peaky")
        )
        await s.commit()

    rows = (await get_batch_peak_ledger(sample_batch_id=batch, min_n_present=1))["data"]
    engines = {r["batch_peak_id"]: r["member_engines"] for r in rows}
    assert engines.pop(shared) == {"peaky": 1}
    assert set(engines.values()) == {None}


async def test_an_earlier_runs_ledger_counts_its_members_engines(
    async_session_factory, seeded
):
    """A run's snapshot keeps each member's engine, so the ledger as that run
    left it counts them as the live one did; the live one moves on."""
    batch, samples = seeded
    await fold_sample_into_batch_peaks(samples["A"])
    await fold_sample_into_batch_peaks(samples["B"])
    anchors = await _batch_peaks(async_session_factory, batch)
    shared = next(p.batch_peak_id for p in anchors if p.n_present == 2)
    # The next run snapshots the fold's ledger; B is then read by another
    # engine and folded again.
    run_id = await start_run(batch, ACTION_SEARCH)
    await complete_run(batch, run_id, {})
    async with async_session_factory() as s:
        fold_run = (
            await s.execute(
                select(BatchPeakRun.batch_peak_run_id).where(
                    BatchPeakRun.sample_batch_id == batch,
                    BatchPeakRun.batch_peak_run_id != run_id,
                )
            )
        ).scalar_one()
        await s.execute(
            update(PeakAssignmentRun)
            .where(PeakAssignmentRun.sample_item_id == samples["B"])
            .values(engine="peaky")
        )
        await s.commit()
    await fold_sample_into_batch_peaks(samples["B"])

    def engines_of(res):
        return {r["batch_peak_id"]: r["member_engines"] for r in res["data"]}

    then = engines_of(
        await get_batch_peak_ledger(sample_batch_id=batch, batch_peak_run_id=fold_run)
    )
    assert then[shared] == {"mascope": 2}
    live = engines_of(await get_batch_peak_ledger(sample_batch_id=batch))
    assert live[shared] == {"mascope": 1, "peaky": 1}


async def test_members_name_their_identity_in_the_anchors_registry(
    async_session_factory, seeded
):
    """Each assigned member points at the registry entry for its own
    (formula, ion formula, mechanism); an unassigned one points at none; and
    the registry holds each identity once however many members share it."""
    batch, samples = seeded
    await fold_sample_into_batch_peaks(samples["A"])
    await fold_sample_into_batch_peaks(samples["B"])
    anchors = await _batch_peaks(async_session_factory, batch)
    shared = next(p for p in anchors if p.n_present == 2)
    assert shared.candidates == [
        {
            "formula": "C6H12O6",
            "ion_formula": "C6H13O6+",
            "ionization_mechanism_id": None,
            "source": "database",
        }
    ]
    bare = next(p for p in anchors if p.consensus_formula is None)
    assert bare.candidates == []

    async with async_session_factory() as s:
        members = (
            (
                await s.execute(
                    select(BatchPeakOccurrence).where(
                        BatchPeakOccurrence.batch_peak_id.in_(
                            [shared.batch_peak_id, bare.batch_peak_id]
                        )
                    )
                )
            )
            .scalars()
            .all()
        )
    by_anchor = defaultdict(list)
    for member in members:
        by_anchor[member.batch_peak_id].append(member)
    assert [m.candidate for m in by_anchor[shared.batch_peak_id]] == [0, 0]
    assert {role_name(m.role) for m in by_anchor[shared.batch_peak_id]} == {"M0"}
    assert {tier_name(m.tier) for m in by_anchor[shared.batch_peak_id]} == {"assigned"}
    (bare_member,) = by_anchor[bare.batch_peak_id]
    assert bare_member.candidate is None
    assert role_name(bare_member.role) == "unassigned"
    # The m/z is stored as an offset from the anchor and recovers exactly enough.
    assert mz_from_delta(bare.mz, bare_member.mz_delta_ppm) == pytest.approx(
        250.1, abs=1e-6
    )
    assert bare_member.owner_batch_peak_id is None


async def test_a_list_match_names_its_list_on_the_registry_and_the_ledger(
    async_session_factory, seeded
):
    """Step 3.4d: the batch ledger shows what a list calls the consensus
    formula, off the registry entry a member that matched it from a list
    brought. Sample A's glucose row names no list; B's matched the same identity
    from one, so the entry A made gains B's listing - written back although the
    registry did not grow - and the ledger row shows it."""
    batch, samples = seeded
    await fold_sample_into_batch_peaks(samples["A"])

    identity = {
        "name": "D-glucose",
        "source": "sugars",
        "license": "CC0-1.0",
        "inchikey": None,
        "source_native_id": "glc",
        "xrefs": {"tags": ["background"]},
    }
    async with async_session_factory() as s:
        row = (
            await s.execute(
                select(PeakAssignment).where(
                    PeakAssignment.sample_item_id == samples["B"],
                    PeakAssignment.sample_peak_id == "B1",
                )
            )
        ).scalar_one()
        row.provenance = {"reference_identities": [identity]}
        await s.commit()
    await fold_sample_into_batch_peaks(samples["B"])

    listing = {
        "name": "D-glucose",
        "source": "sugars",
        "inchikey": None,
        "tags": ["background"],
        "total": 1,
    }
    shared = next(
        p for p in await _batch_peaks(async_session_factory, batch) if p.n_present == 2
    )
    assert shared.candidates == [
        {
            "formula": "C6H12O6",
            "ion_formula": "C6H13O6+",
            "ionization_mechanism_id": None,
            "source": "database",
            "listing": listing,
        }
    ]
    (record,) = (await get_batch_peak_ledger(sample_batch_id=batch))["data"]
    assert record["reference_listing"] == listing

    # An anchor no member matched from a list shows none.
    everything = await get_batch_peak_ledger(sample_batch_id=batch, min_n_present=1)
    unlisted = [
        r for r in everything["data"] if r["batch_peak_id"] != shared.batch_peak_id
    ]
    assert unlisted and all(r["reference_listing"] is None for r in unlisted)


async def test_a_target_match_names_its_compound_on_the_registry_and_the_ledger(
    async_session_factory, seeded
):
    """Identification claims, section 4.2: the batch ledger shows what the
    target compound the consensus was matched to declares, off the registry
    entry a member that matched it brought - on the live ledger, the series and
    an earlier run's snapshot alike. Sample A's glucose row names no target; B's
    was matched to one, so the entry A made gains B's compound."""
    batch, samples = seeded
    await fold_sample_into_batch_peaks(samples["A"])
    compound_id = gen_id(16)
    async with async_session_factory() as s:
        s.add(
            TargetCompound(
                target_compound_id=compound_id,
                target_compound_name="glucose",
                target_compound_formula="C6H12O6",
                inchikey="WQZGKKKJIJFFOK-GASJEMHNSA-N",
            )
        )
        await s.flush()
        row = (
            await s.execute(
                select(PeakAssignment).where(
                    PeakAssignment.sample_item_id == samples["B"],
                    PeakAssignment.sample_peak_id == "B1",
                )
            )
        ).scalar_one()
        row.target_compound_id = compound_id
        await s.commit()
    try:
        await fold_sample_into_batch_peaks(samples["B"])
        shared = next(
            p
            for p in await _batch_peaks(async_session_factory, batch)
            if p.n_present == 2
        )
        assert [entry.get("target_compound_id") for entry in shared.candidates] == [
            compound_id
        ]
        target = {
            "label": "target",
            "name": "glucose",
            "inchikey": "WQZGKKKJIJFFOK-GASJEMHNSA-N",
            "listed": False,
        }
        (record,) = (await get_batch_peak_ledger(sample_batch_id=batch))["data"]
        assert record["reference_listing"] == {
            "name": None,
            "source": None,
            "inchikey": None,
            "tags": [],
            "total": 0,
            "target": target,
        }
        series = await get_batch_peak_series(sample_batch_id=batch)
        (charted,) = [
            r for r in series["data"] if r["batch_peak_id"] == shared.batch_peak_id
        ]
        assert charted["reference_listing"]["target"] == target
        # An anchor no member matched to a target shows none.
        everything = await get_batch_peak_ledger(sample_batch_id=batch, min_n_present=1)
        others = [
            r for r in everything["data"] if r["batch_peak_id"] != shared.batch_peak_id
        ]
        assert others and all(r["reference_listing"] is None for r in others)

        # An earlier run's snapshot reads the same off its own registry copy.
        async with async_session_factory() as s:
            fold_run = (
                await s.execute(
                    select(BatchPeakRun.batch_peak_run_id).where(
                        BatchPeakRun.sample_batch_id == batch,
                        BatchPeakRun.is_current == 1,
                    )
                )
            ).scalar_one()
        run_id = await start_run(batch, ACTION_SEARCH)
        await complete_run(batch, run_id)
        before = await get_batch_peak_ledger(
            sample_batch_id=batch, batch_peak_run_id=fold_run
        )
        (earlier,) = before["data"]
        assert earlier["reference_listing"]["target"] == target
        earlier_series = await get_batch_peak_series(
            sample_batch_id=batch, batch_peak_run_id=fold_run
        )
        (earlier_charted,) = earlier_series["data"]
        assert earlier_charted["reference_listing"]["target"] == target
    finally:
        async with async_session_factory() as s:
            await s.execute(
                update(PeakAssignment)
                .where(PeakAssignment.target_compound_id == compound_id)
                .values(target_compound_id=None)
            )
            await s.execute(
                delete(TargetCompound).where(
                    TargetCompound.target_compound_id == compound_id
                )
            )
            await s.commit()


async def test_a_consensus_target_serves_its_id_though_it_declares_nothing(
    async_session_factory, seeded
):
    """A target compound that declares neither a name nor an InChIKey leaves
    no ``reference_listing.target``, yet the ledger still says the consensus
    is that compound's, by ``consensus_target_id``: on the live ledger, the
    series and an earlier run's snapshot of both (MAS-1773). An anchor whose
    consensus names no target serves null, and so does every read once the
    compound is deleted, though the snapshot's member arrays and the registry
    entry keep its id."""
    batch, samples = seeded
    await fold_sample_into_batch_peaks(samples["A"])
    compound_id = gen_id(16)
    async with async_session_factory() as s:
        s.add(
            TargetCompound(
                target_compound_id=compound_id,
                target_compound_formula="C6H12O6",
            )
        )
        await s.flush()
        row = (
            await s.execute(
                select(PeakAssignment).where(
                    PeakAssignment.sample_item_id == samples["B"],
                    PeakAssignment.sample_peak_id == "B1",
                )
            )
        ).scalar_one()
        row.target_compound_id = compound_id
        await s.commit()
    try:
        await fold_sample_into_batch_peaks(samples["B"])
        shared = next(
            p
            for p in await _batch_peaks(async_session_factory, batch)
            if p.n_present == 2
        )

        def named(records):
            (record,) = [
                r for r in records if r["batch_peak_id"] == shared.batch_peak_id
            ]
            # The compound declares nothing to list.
            assert record["reference_listing"] is None
            return record["consensus_target_id"]

        everything = await get_batch_peak_ledger(sample_batch_id=batch, min_n_present=1)
        assert named(everything["data"]) == compound_id
        others = [
            r for r in everything["data"] if r["batch_peak_id"] != shared.batch_peak_id
        ]
        assert others and all(r["consensus_target_id"] is None for r in others)
        series = await get_batch_peak_series(sample_batch_id=batch)
        assert named(series["data"]) == compound_id
        assert all(
            r["consensus_target_id"] is None
            for r in series["data"]
            if r["batch_peak_id"] != shared.batch_peak_id
        )

        # An earlier run's snapshot names it off its own member arrays.
        async with async_session_factory() as s:
            fold_run = (
                await s.execute(
                    select(BatchPeakRun.batch_peak_run_id).where(
                        BatchPeakRun.sample_batch_id == batch,
                        BatchPeakRun.is_current == 1,
                    )
                )
            ).scalar_one()
        run_id = await start_run(batch, ACTION_SEARCH)
        await complete_run(batch, run_id)
        before = await get_batch_peak_ledger(
            sample_batch_id=batch, batch_peak_run_id=fold_run, min_n_present=1
        )
        assert named(before["data"]) == compound_id
        assert all(
            r["consensus_target_id"] is None
            for r in before["data"]
            if r["batch_peak_id"] != shared.batch_peak_id
        )
        earlier_series = await get_batch_peak_series(
            sample_batch_id=batch, batch_peak_run_id=fold_run
        )
        assert named(earlier_series["data"]) == compound_id

        # The compound goes; a member the fold did not read answers off its
        # registry entry, which still names it, as the snapshot's arrays do.
        async with async_session_factory() as s:
            await s.execute(
                delete(TargetCompound).where(
                    TargetCompound.target_compound_id == compound_id
                )
            )
            await s.execute(
                update(BatchPeakOccurrence)
                .where(BatchPeakOccurrence.batch_peak_id == shared.batch_peak_id)
                .values(target_read=False)
            )
            await s.commit()
        for run in (None, fold_run):
            ledger = await get_batch_peak_ledger(
                sample_batch_id=batch, batch_peak_run_id=run, min_n_present=1
            )
            assert named(ledger["data"]) is None
            series = await get_batch_peak_series(
                sample_batch_id=batch, batch_peak_run_id=run
            )
            assert named(series["data"]) is None
    finally:
        async with async_session_factory() as s:
            await s.execute(
                update(PeakAssignment)
                .where(PeakAssignment.target_compound_id == compound_id)
                .values(target_compound_id=None)
            )
            await s.execute(
                delete(TargetCompound).where(
                    TargetCompound.target_compound_id == compound_id
                )
            )
            await s.commit()


async def test_a_sample_read_off_the_batch_ledger_shows_the_target_its_identity_has(
    async_session_factory, seeded
):
    """A sample whose run is gone reads its rows off the batch ledger. A row
    whose identity a member of the batch matched to a target shows what that
    compound declares under ``reference_listing``, in the ledger and in the
    inspector detail, but never names it as its own ``target_compound_id``:
    the registry entry is shared by every member of the identity. A member
    the fold wrote with no target of its own (A1) shows none (MAS-1218), and
    one folded before members said so shows the entry's target, and still
    names none; a member of no target shows none; and once the compound is
    deleted, the entry's stale id shows nothing."""
    batch, samples = seeded
    compound_id = gen_id(16)
    async with async_session_factory() as s:
        s.add(
            TargetCompound(
                target_compound_id=compound_id,
                target_compound_name="glucose",
                target_compound_formula="C6H12O6",
                inchikey="WQZGKKKJIJFFOK-GASJEMHNSA-N",
            )
        )
        await s.flush()
        row = (
            await s.execute(
                select(PeakAssignment).where(
                    PeakAssignment.sample_item_id == samples["B"],
                    PeakAssignment.sample_peak_id == "B1",
                )
            )
        ).scalar_one()
        row.target_compound_id = compound_id
        await s.commit()
    try:
        # A first, its A1 row of no target, so B1's target is added to the
        # entry A made.
        await fold_sample_into_batch_peaks(samples["A"])
        await fold_sample_into_batch_peaks(samples["B"])
        async with async_session_factory() as s:
            await s.execute(
                delete(PeakAssignmentRun).where(
                    PeakAssignmentRun.sample_item_id.in_([samples["A"], samples["B"]])
                )
            )
            await s.commit()
        shared = next(
            p
            for p in await _batch_peaks(async_session_factory, batch)
            if p.n_present == 2
        )
        target = {
            "label": "target",
            "name": "glucose",
            "inchikey": "WQZGKKKJIJFFOK-GASJEMHNSA-N",
            "listed": False,
        }

        async def derived(sample, peak):
            rows = {
                r["sample_peak_id"]: r
                for r in (await get_peak_assignments(samples[sample]))["data"]
            }
            assert rows[peak]["peak_assignment_run_id"] == fold_run_id(samples[sample])
            (detail,) = (
                await get_peak_assignment_detail(
                    samples[sample], fold_assignment_id(shared.batch_peak_id)
                )
            )["data"]
            return rows, detail

        rows, detail = await derived("B", "B1")
        assert rows["B1"]["reference_listing"]["target"] == target
        assert detail["reference_listing"]["target"] == target
        assert rows["B1"]["target_compound_id"] is None
        assert detail["target_compound_id"] is None
        # B2 came from no target and shows none.
        assert rows["B2"]["reference_listing"] is None
        # A1 was never matched to the target, and the fold read that: it shows
        # none, though B1 added the target to the entry A made (MAS-1218).
        rows, detail = await derived("A", "A1")
        assert rows["A1"]["reference_listing"] is None
        assert detail["reference_listing"] is None
        # A member folded before members said whether the fold read their
        # target answers off its entry: A1 then shows the identity's target,
        # and names it as its own no more than B1 does.
        async with async_session_factory() as s:
            await s.execute(
                update(BatchPeakOccurrence)
                .where(BatchPeakOccurrence.sample_item_id == samples["A"])
                .values(target_read=False)
            )
            await s.commit()
        rows, detail = await derived("A", "A1")
        assert rows["A1"]["reference_listing"]["target"] == target
        assert detail["reference_listing"]["target"] == target
        assert rows["A1"]["target_compound_id"] is None
        assert detail["target_compound_id"] is None

        # The compound deleted, the registry keeps its id; nothing shows it.
        async with async_session_factory() as s:
            await s.execute(
                update(PeakAssignment)
                .where(PeakAssignment.target_compound_id == compound_id)
                .values(target_compound_id=None)
            )
            await s.execute(
                delete(TargetCompound).where(
                    TargetCompound.target_compound_id == compound_id
                )
            )
            await s.commit()
        rows, detail = await derived("B", "B1")
        assert rows["B1"]["reference_listing"] is None
        assert detail["reference_listing"] is None
        assert rows["B1"]["target_compound_id"] is None
    finally:
        async with async_session_factory() as s:
            await s.execute(
                update(PeakAssignment)
                .where(PeakAssignment.target_compound_id == compound_id)
                .values(target_compound_id=None)
            )
            await s.execute(
                delete(TargetCompound).where(
                    TargetCompound.target_compound_id == compound_id
                )
            )
            await s.commit()


async def test_isomeric_targets_each_member_keeps_its_own_compound(
    async_session_factory, seeded
):
    """MAS-992: two members of one anchor matched two isomeric target compounds
    through the same ion. The registry keeps the first compound on the entry
    they share, byte for byte, but each member keeps its own: a sample read off
    the batch ledger shows its own compound, and the batch ledger names one only
    while the members agree. A member folded before it kept one (NULL) answers
    off its registry entry, as before. An earlier run's snapshot reads its own
    member arrays, whatever the live members say since."""
    batch, samples = seeded
    glucose, fructose = gen_id(16), gen_id(16)
    declared = {
        glucose: ("glucose", "WQZGKKKJIJFFOK-GASJEMHNSA-N"),
        fructose: ("fructose", "BJHIKXHVCXFQLS-UYFOZJQFSA-N"),
    }

    def target_of(compound_id):
        name, inchikey = declared[compound_id]
        return {"label": "target", "name": name, "inchikey": inchikey, "listed": False}

    async def match(sample, peak, compound_id):
        async with async_session_factory() as s:
            await s.execute(
                update(PeakAssignment)
                .where(
                    PeakAssignment.sample_item_id == samples[sample],
                    PeakAssignment.sample_peak_id == peak,
                )
                .values(target_compound_id=compound_id)
            )
            await s.commit()

    async def shared_anchor():
        return next(
            p
            for p in await _batch_peaks(async_session_factory, batch)
            if p.n_present == 2
        )

    async def registry_text(batch_peak_id):
        async with async_session_factory() as s:
            return (
                await s.execute(
                    text(
                        "SELECT candidates::text FROM batch_peak WHERE batch_peak_id = :id"
                    ),
                    {"id": batch_peak_id},
                )
            ).scalar_one()

    async def ledger_target(**params):
        (record,) = (await get_batch_peak_ledger(sample_batch_id=batch, **params))[
            "data"
        ]
        listing = record["reference_listing"]
        return listing["target"] if listing else None

    async with async_session_factory() as s:
        for compound_id, (name, inchikey) in declared.items():
            s.add(
                TargetCompound(
                    target_compound_id=compound_id,
                    target_compound_name=name,
                    target_compound_formula="C6H12O6",
                    inchikey=inchikey,
                )
            )
        await s.commit()
    try:
        # Both members matched glucose: the batch peak names it.
        await match("A", "A1", glucose)
        await match("B", "B1", glucose)
        await fold_sample_into_batch_peaks(samples["A"])
        await fold_sample_into_batch_peaks(samples["B"])
        shared = await shared_anchor()
        assert await ledger_target() == target_of(glucose)
        registry = await registry_text(shared.batch_peak_id)

        # B's peak is matched to fructose instead and B folds again. The
        # registry keeps glucose on the shared entry, untouched; the members
        # disagree, so the batch peak names neither.
        await match("B", "B1", fructose)
        await fold_sample_into_batch_peaks(samples["B"])
        assert await registry_text(shared.batch_peak_id) == registry
        async with async_session_factory() as s:
            members = {
                m.sample_item_id: m.target_compound_id
                for m in (
                    await s.execute(
                        select(BatchPeakOccurrence).where(
                            BatchPeakOccurrence.batch_peak_id == shared.batch_peak_id
                        )
                    )
                ).scalars()
            }
            fold_run = (
                await s.execute(
                    select(BatchPeakRun.batch_peak_run_id).where(
                        BatchPeakRun.sample_batch_id == batch,
                        BatchPeakRun.is_current == 1,
                    )
                )
            ).scalar_one()
        assert members == {samples["A"]: glucose, samples["B"]: fructose}
        assert await ledger_target() is None
        series = await get_batch_peak_series(sample_batch_id=batch)
        (charted,) = [
            r for r in series["data"] if r["batch_peak_id"] == shared.batch_peak_id
        ]
        assert charted["reference_listing"] is None
        # The fold's run is snapshotted as the next run starts.
        run_id = await start_run(batch, ACTION_SEARCH)
        await complete_run(batch, run_id)

        # Both runs deleted: each sample reads its row off the batch ledger,
        # and each row shows the compound its own member matched.
        async with async_session_factory() as s:
            await s.execute(
                delete(PeakAssignmentRun).where(
                    PeakAssignmentRun.sample_item_id.in_([samples["A"], samples["B"]])
                )
            )
            await s.commit()

        async def derived(sample, peak):
            rows = {
                r["sample_peak_id"]: r
                for r in (await get_peak_assignments(samples[sample]))["data"]
            }
            assert rows[peak]["peak_assignment_run_id"] == fold_run_id(samples[sample])
            (detail,) = (
                await get_peak_assignment_detail(
                    samples[sample], fold_assignment_id(shared.batch_peak_id)
                )
            )["data"]
            assert rows[peak]["target_compound_id"] is None
            assert detail["target_compound_id"] is None
            assert detail["reference_listing"] == rows[peak]["reference_listing"]
            return rows[peak]["reference_listing"]["target"]

        assert await derived("A", "A1") == target_of(glucose)
        assert await derived("B", "B1") == target_of(fructose)

        # A member folded before it kept a target (and so before the flag
        # that says the fold read it) answers off its registry entry: B's then
        # shows glucose, and the members agree on it.
        async with async_session_factory() as s:
            await s.execute(
                update(BatchPeakOccurrence)
                .where(BatchPeakOccurrence.sample_item_id == samples["B"])
                .values(target_compound_id=None, target_read=False)
            )
            await s.commit()
        assert await derived("B", "B1") == target_of(glucose)
        assert await ledger_target() == target_of(glucose)
        # The fold's snapshot reads the members as they were, in the ledger
        # and the chart alike.
        assert await ledger_target(batch_peak_run_id=fold_run) is None
        earlier = await get_batch_peak_series(
            sample_batch_id=batch, batch_peak_run_id=fold_run
        )
        (earlier_charted,) = [
            r for r in earlier["data"] if r["batch_peak_id"] == shared.batch_peak_id
        ]
        assert earlier_charted["reference_listing"] is None
    finally:
        async with async_session_factory() as s:
            await s.execute(
                update(PeakAssignment)
                .where(PeakAssignment.target_compound_id.in_(list(declared)))
                .values(target_compound_id=None)
            )
            await s.execute(
                delete(TargetCompound).where(
                    TargetCompound.target_compound_id.in_(list(declared))
                )
            )
            await s.commit()


async def test_a_member_folded_again_with_no_target_names_none(
    async_session_factory, seeded
):
    """MAS-1218, the issue's example. Sample A's peak matched glucose and
    brought the identity's registry entry; B's matched fructose through the
    same ion. A is folded again with no target match. The entry still keeps
    glucose, but A's member says the fold read its target, so A's row names
    none and the batch peak's consensus names fructose, where it named none
    before (A read as glucose beside B's fructose).

    A stage's claim re-points A to another entry: A reads that entry's
    target until the claim is withdrawn, which puts back its own reading.
    The snapshot taken of the live ledger serves what it served, whatever the
    members read since."""
    batch, samples = seeded
    glucose, fructose, galactose = gen_id(16), gen_id(16), gen_id(16)
    declared = {
        glucose: ("glucose", "WQZGKKKJIJFFOK-GASJEMHNSA-N"),
        fructose: ("fructose", "BJHIKXHVCXFQLS-UYFOZJQFSA-N"),
        galactose: ("galactose", "WQZGKKKJIJFFOK-SVZMEOIVSA-N"),
    }

    def target_of(compound_id):
        name, inchikey = declared[compound_id]
        return {"label": "target", "name": name, "inchikey": inchikey, "listed": False}

    async def match(sample, peak, compound_id):
        async with async_session_factory() as s:
            await s.execute(
                update(PeakAssignment)
                .where(
                    PeakAssignment.sample_item_id == samples[sample],
                    PeakAssignment.sample_peak_id == peak,
                )
                .values(target_compound_id=compound_id)
            )
            await s.commit()

    async def ledger_target(**params):
        (record,) = (await get_batch_peak_ledger(sample_batch_id=batch, **params))[
            "data"
        ]
        listing = record["reference_listing"]
        return listing["target"] if listing else None

    async def shown_target(sample, peak, batch_peak_id):
        rows = {
            r["sample_peak_id"]: r
            for r in (await get_peak_assignments(samples[sample]))["data"]
        }
        (detail,) = (
            await get_peak_assignment_detail(
                samples[sample], fold_assignment_id(batch_peak_id)
            )
        )["data"]
        assert rows[peak]["peak_assignment_run_id"] == fold_run_id(samples[sample])
        assert detail["reference_listing"] == rows[peak]["reference_listing"]
        listing = rows[peak]["reference_listing"]
        return listing["target"] if listing else None

    async def member_of(session, sample, batch_peak_id):
        return (
            await session.execute(
                select(BatchPeakOccurrence).where(
                    BatchPeakOccurrence.batch_peak_id == batch_peak_id,
                    BatchPeakOccurrence.sample_item_id == samples[sample],
                )
            )
        ).scalar_one()

    async with async_session_factory() as s:
        for compound_id, (name, inchikey) in declared.items():
            s.add(
                TargetCompound(
                    target_compound_id=compound_id,
                    target_compound_name=name,
                    target_compound_formula="C6H12O6",
                    inchikey=inchikey,
                )
            )
        await s.commit()
    try:
        await match("A", "A1", glucose)
        await match("B", "B1", fructose)
        await fold_sample_into_batch_peaks(samples["A"])
        await fold_sample_into_batch_peaks(samples["B"])
        shared = next(
            p
            for p in await _batch_peaks(async_session_factory, batch)
            if p.n_present == 2
        )
        # Every member the fold wrote says it read its target, one of no
        # identity (A3) and one of no target (A2, B2) included.
        async with async_session_factory() as s:
            reads = (
                await s.execute(
                    select(
                        BatchPeakOccurrence.sample_peak_id,
                        BatchPeakOccurrence.target_read,
                    ).where(
                        BatchPeakOccurrence.sample_item_id.in_(list(samples.values()))
                    )
                )
            ).all()
        assert dict(reads) == dict.fromkeys(["A1", "A2", "A3", "B1", "B2"], True)
        # A brought the entry, which keeps glucose; the members disagree.
        assert [e.get("target_compound_id") for e in shared.candidates] == [glucose]
        assert await ledger_target() is None

        # A's target list changed: its peak matches no target, and A folds
        # again. Its member names none, and says the fold read that.
        await match("A", "A1", None)
        await fold_sample_into_batch_peaks(samples["A"])
        async with async_session_factory() as s:
            a = await member_of(s, "A", shared.batch_peak_id)
            b = await member_of(s, "B", shared.batch_peak_id)
            assert (a.target_compound_id, a.target_read) == (None, True)
            assert (b.target_compound_id, b.target_read) == (fructose, True)
            registry = (
                await s.execute(
                    select(BatchPeak.candidates).where(
                        BatchPeak.batch_peak_id == shared.batch_peak_id
                    )
                )
            ).scalar_one()
        assert [e.get("target_compound_id") for e in registry] == [glucose]
        assert await ledger_target() == target_of(fructose)

        # Both runs deleted: each sample reads its row off the batch ledger.
        # The fold's run is snapshotted first, as the next run starts.
        async with async_session_factory() as s:
            fold_run = (
                await s.execute(
                    select(BatchPeakRun.batch_peak_run_id).where(
                        BatchPeakRun.sample_batch_id == batch,
                        BatchPeakRun.is_current == 1,
                    )
                )
            ).scalar_one()
        run_id = await start_run(batch, ACTION_SEARCH)
        await complete_run(batch, run_id)
        async with async_session_factory() as s:
            await s.execute(
                delete(PeakAssignmentRun).where(
                    PeakAssignmentRun.sample_item_id.in_([samples["A"], samples["B"]])
                )
            )
            await s.commit()
        assert await shown_target("A", "A1", shared.batch_peak_id) is None
        assert await shown_target("B", "B1", shared.batch_peak_id) == target_of(
            fructose
        )
        # The snapshot serves what the live ledger served.
        assert await ledger_target(batch_peak_run_id=fold_run) == target_of(fructose)

        # A stage's claim re-points A to an identity whose entry names
        # galactose: A reads that entry's target, as a member folded before
        # the flag does, and dissents from B.
        async with async_session_factory() as s:
            anchor = (
                await s.execute(
                    select(BatchPeak).where(
                        BatchPeak.batch_peak_id == shared.batch_peak_id
                    )
                )
            ).scalar_one()
            anchor.candidates = [
                *anchor.candidates,
                {
                    **anchor.candidates[0],
                    "ionization_mechanism_id": "m-claim",
                    "target_compound_id": galactose,
                },
            ]
            a = await member_of(s, "A", shared.batch_peak_id)
            batch_peaks.mark_member(a, batch_peaks.MARK_KNOWN_SPECIES)
            a.candidate = len(anchor.candidates) - 1
            await s.commit()
        async with async_session_factory() as s:
            a = await member_of(s, "A", shared.batch_peak_id)
            assert (a.target_compound_id, a.target_read) == (None, False)
        assert await shown_target("A", "A1", shared.batch_peak_id) == target_of(
            galactose
        )
        assert await ledger_target() is None
        # The snapshot still serves the reading it was taken of.
        assert await ledger_target(batch_peak_run_id=fold_run) == target_of(fructose)

        # The claim withdrawn, A reads its own again: none, the fold's.
        async with async_session_factory() as s:
            a = await member_of(s, "A", shared.batch_peak_id)
            assert batch_peaks.restore_marked(a, batch_peaks.MARK_KNOWN_SPECIES)
            await s.commit()
        async with async_session_factory() as s:
            a = await member_of(s, "A", shared.batch_peak_id)
            assert (a.candidate, a.target_compound_id, a.target_read) == (0, None, True)
        assert await shown_target("A", "A1", shared.batch_peak_id) is None
        assert await ledger_target() == target_of(fructose)
    finally:
        async with async_session_factory() as s:
            await s.execute(
                update(PeakAssignment)
                .where(PeakAssignment.target_compound_id.in_(list(declared)))
                .values(target_compound_id=None)
            )
            await s.execute(
                delete(TargetCompound).where(
                    TargetCompound.target_compound_id.in_(list(declared))
                )
            )
            await s.commit()


async def test_a_reagent_anchor_reads_as_its_ion_with_its_lines_folded_under_it(
    async_session_factory, seeded
):
    """Step 3.3c's follow-up, built in 3.4d. The reagent pre-pass writes an ion's
    row with its ion and no formula, and each isotope line of its envelope as a
    reagent row owned by the ion's. The fold registers the ion on the anchor, the
    consensus reads the anchor as the reagent's ion rather than as a peak nothing
    explained, and the line's anchor folds under the ion's - while the sample's
    count of assigned members still counts the formulas alone."""
    batch, samples = seeded
    async with async_session_factory() as s:
        run_id = (
            await s.execute(
                select(PeakAssignmentRun.peak_assignment_run_id).where(
                    PeakAssignmentRun.sample_item_id == samples["A"]
                )
            )
        ).scalar_one()
        ion_id, line_id = gen_id(32), gen_id(32)
        for assignment_id, peak_id, mz, intensity, owner, label in (
            (ion_id, "A-br79", 78.9189, 9000.0, None, None),
            (line_id, "A-br81", 80.9168, 8700.0, ion_id, "81Br"),
        ):
            s.add(
                PeakAssignment(
                    peak_assignment_id=assignment_id,
                    peak_assignment_run_id=run_id,
                    sample_item_id=samples["A"],
                    sample_peak_id=peak_id,
                    sample_peak_mz=mz,
                    sample_peak_intensity=intensity,
                    role="reagent",
                    assigned_formula=None,
                    ion_formula="Br-",
                    isotope_label=label,
                    owner_peak_assignment_id=owner,
                    tier="unassigned",
                )
            )
        await s.commit()

    await fold_sample_into_batch_peaks(samples["A"])

    anchors = await _batch_peaks(async_session_factory, batch)

    def at(mz):
        return next(p for p in anchors if abs(p.mz - mz) < 1e-3)

    ion, line = at(78.9189), at(80.9168)
    assert (ion.consensus_role, ion.consensus_ion_formula) == ("reagent", "Br-")
    assert (ion.consensus_formula, ion.consensus_tier) == (None, "unassigned")
    assert ion.isotopologue_of is None
    # The ion's registry names it with no formula - which is also why batch
    # curation can never pin it.
    assert ion.candidates == [
        {"formula": None, "ion_formula": "Br-", "ionization_mechanism_id": None}
    ]
    assert line.consensus_role == "reagent"
    assert line.isotopologue_of == ion.batch_peak_id

    # The ledger row says the same; an anchor nothing accounts for says nothing.
    ledger = {
        r["batch_peak_id"]: r
        for r in (await get_batch_peak_ledger(sample_batch_id=batch, min_n_present=1))[
            "data"
        ]
    }
    assert ledger[ion.batch_peak_id]["consensus_role"] == "reagent"
    assert ledger[line.batch_peak_id]["isotopologue_of"] == ion.batch_peak_id
    bare = at(250.1)
    assert ledger[bare.batch_peak_id]["consensus_role"] is None

    # Two formulas assigned among five members: the claimed ones name an entry
    # but carry no assignment.
    status = await get_batch_sample_assignment_status(sample_batch_id=batch)
    record = next(r for r in status["data"] if r["sample_item_id"] == samples["A"])
    assert (record["n_members"], record["n_assigned"]) == (5, 2)


# --- the run-less ingest path -----------------------------------------------------


async def test_a_fold_from_rows_in_memory_links_no_ledger_row(
    async_session_factory, seeded
):
    """The ingest path that writes no run hands the fold its rows directly. The
    members are written as from a run - formula, tier, fit, the anchor's
    registry entry - but link to no ledger row; a later run-backed fold of the
    same sample replaces them and links them."""
    batch, samples = seeded
    async with async_session_factory() as s:
        ledger = (
            (
                await s.execute(
                    select(PeakAssignment).where(
                        PeakAssignment.sample_item_id == samples["A"]
                    )
                )
            )
            .scalars()
            .all()
        )
        rows = [
            SimpleNamespace(
                **{c.key: getattr(r, c.key) for c in PeakAssignment.__table__.columns}
            )
            for r in ledger
        ]

    assert (
        await fold_sample_into_batch_peaks(samples["A"], rows=rows, persisted=False)
        == batch
    )

    async with async_session_factory() as s:
        members = (
            (
                await s.execute(
                    select(BatchPeakOccurrence).where(
                        BatchPeakOccurrence.sample_item_id == samples["A"]
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(members) == 3
    assert all(m.peak_assignment_id is None for m in members)
    # Judged in memory by this server: the in-app engine read them.
    assert {m.engine for m in members} == {"mascope"}
    # Two assigned members name a registry entry; the unassigned one names none.
    assert sorted(m.candidate is not None for m in members) == [False, True, True]
    anchors = await _batch_peaks(async_session_factory, batch)
    glucose = next(p for p in anchors if p.consensus_formula == "C6H12O6")
    assert glucose.consensus_ion_formula == "C6H13O6+"  # from the registry
    assert glucose.n_present == 1

    # A run-backed fold of the same sample re-links the members to their rows.
    assert await fold_sample_into_batch_peaks(samples["A"]) == batch
    async with async_session_factory() as s:
        links = (
            (
                await s.execute(
                    select(BatchPeakOccurrence.peak_assignment_id).where(
                        BatchPeakOccurrence.sample_item_id == samples["A"]
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(links) == 3 and all(links)


async def test_two_versions_of_one_setup_fold_into_one_partition(
    async_session_factory, seeded
):
    """The ledger is partitioned per setup, not per version.

    A sample bound under a later version of a mode folds into the anchors its
    batch already has under the first: the m/z axis is the same, and a batch
    holds both whenever a mode is edited between its files.
    """
    batch, samples = seeded
    first, second = gen_id(), gen_id()
    async with async_session_factory() as session:
        session.add(
            IonizationMode(
                ionization_mode_id=first,
                ionization_mode_name=f"Ledger setup {first}",
                ionization_mode_polarity="+",
                ionization_mechanism_ids=[],
                is_active=False,
            )
        )
        session.add(
            IonizationMode(
                ionization_mode_id=second,
                ionization_mode_name=f"Ledger setup {first}",
                ionization_mode_polarity="+",
                ionization_mechanism_ids=[],
                version=2,
                supersedes_id=first,
            )
        )
        await session.flush()
        for name, mode_id in (("A", first), ("B", second)):
            item = await session.get(SampleItem, samples[name])
            item.ionization_mode_id = mode_id
        await session.commit()

    try:
        await fold_sample_into_batch_peaks(samples["A"])
        await fold_sample_into_batch_peaks(samples["B"])
        peaks = await _batch_peaks(async_session_factory, batch)
    finally:
        async with async_session_factory() as session:
            await session.execute(
                delete(SampleBatch).where(SampleBatch.sample_batch_id == batch)
            )
            await session.execute(
                delete(IonizationMode).where(
                    IonizationMode.ionization_mode_id.in_([second, first])
                )
            )
            await session.commit()

    # 181 shared, 200 and 250 from A, 300 from B: one partition, four anchors.
    assert len(peaks) == 4
    assert {p.ionization_mode_id for p in peaks} == {first}
    assert next(p for p in peaks if p.consensus_formula == "C6H12O6").n_present == 2


async def test_a_second_instrument_type_folds_into_a_partition_of_its_own(
    async_session_factory, seeded, monkeypatch
):
    """An Orbitrap member's intensity is a height and a TOF member's an area,
    so the two cannot share an anchor. A batch of both folds each instrument
    type into anchors of its own, the m/z they share included, and the ledger
    names each row's partition."""
    batch, samples = seeded
    # Sample B is the batch's TOF file; the classifier reads the file name.
    monkeypatch.setattr(
        batch_peaks,
        "get_instrument_type",
        lambda filename: "tof" if "-test-B-" in filename else "orbi",
    )
    await fold_sample_into_batch_peaks(samples["A"])
    await fold_sample_into_batch_peaks(samples["B"])
    first = {p.batch_peak_id for p in await _batch_peaks(async_session_factory, batch)}
    # A re-fold of the TOF sample finds its own partition's anchors again.
    await fold_sample_into_batch_peaks(samples["B"])
    peaks = await _batch_peaks(async_session_factory, batch)
    assert {p.batch_peak_id for p in peaks} == first

    by_unit = defaultdict(set)
    for p in peaks:
        by_unit[p.intensity_variable].add(round(p.mz, 2))
    assert dict(by_unit) == {
        "sum_peak_heights": {181.07, 200.05, 250.1},
        "sum_peak_areas": {181.07, 300.2},
    }
    shared = [p for p in peaks if round(p.mz, 2) == 181.07]
    assert len(shared) == 2
    assert [p.n_present for p in shared] == [1, 1]
    assert {p.consensus_formula for p in shared} == {"C6H12O6"}

    ledger = await get_batch_peak_ledger(sample_batch_id=batch, min_n_present=1)
    assert sorted(
        (row["instrument_type"], round(row["mz"], 2)) for row in ledger["data"]
    ) == [
        ("orbi", 181.07),
        ("orbi", 200.05),
        ("orbi", 250.1),
        ("tof", 181.07),
        ("tof", 300.2),
    ]


# --- deleting samples ---------------------------------------------------------


@pytest_asyncio.fixture
async def folded(async_session_factory, seeded):
    """The seeded batch with both samples folded, and what A's delete reaches.

    ``of_a`` are the batch peaks A has a member on: the one it shares with B
    and the two of its own. ``files`` are the samples' files.
    """
    batch, samples = seeded
    await fold_sample_into_batch_peaks(samples["A"])
    await fold_sample_into_batch_peaks(samples["B"])
    async with async_session_factory() as s:
        of_a = set(
            (
                await s.execute(
                    select(BatchPeakOccurrence.batch_peak_id).where(
                        BatchPeakOccurrence.sample_item_id == samples["A"]
                    )
                )
            ).scalars()
        )
        files = {
            name: (await s.get(SampleItem, item)).sample_file_id
            for name, item in samples.items()
        }
    assert len(of_a) == 3
    return SimpleNamespace(batch=batch, samples=samples, of_a=of_a, files=files)


@pytest.fixture
def recomputed(monkeypatch):
    """The recomputes the deletes ask for, run and recorded in order."""
    calls = []
    recompute = member_removal.recompute_batch_consensus

    async def recording(sample_batch_id, batch_peak_ids):
        calls.append((sample_batch_id, set(batch_peak_ids)))
        return await recompute(sample_batch_id, batch_peak_ids)

    monkeypatch.setattr(member_removal, "recompute_batch_consensus", recording)
    return calls


@pytest.fixture
def reloads(monkeypatch, recomputed):
    """The ``peak_assignment_reload`` events sent, with the feature on.

    Each is its room and how many recomputes had run when it was sent, read
    where every reload goes out, so one sent by any path is counted.
    """
    monkeypatch.setenv("MASCOPE_PEAK_ASSIGNMENT", "1")
    sent = []
    emit = records_service._emit

    async def recording(event, room):
        if (event.record_type, event.operation) == ("peak_assignment", "reload"):
            sent.append((room, len(recomputed)))
        return await emit(event, room)

    monkeypatch.setattr(records_service, "_emit", recording)
    return sent


@pytest.fixture
def warned(monkeypatch):
    """The warnings the deletes log of batches they left uncounted."""
    messages = []
    monkeypatch.setattr(
        member_removal.runtime.logger, "warning", lambda m, *a, **k: messages.append(m)
    )
    return messages


async def _exists(session_factory, sample_item_id) -> bool:
    async with session_factory() as s:
        return await s.get(SampleItem, sample_item_id) is not None


async def _assert_only_b_is_left(session_factory, folded):
    """A is gone, its own batch peaks with it, and the shared one reads B."""
    assert not await _exists(session_factory, folded.samples["A"])
    peaks = {
        p.consensus_formula: p
        for p in await _batch_peaks(session_factory, folded.batch)
    }
    assert set(peaks) == {"C6H12O6", "C12H10"}
    shared = peaks["C6H12O6"]
    assert shared.batch_peak_id in folded.of_a
    assert shared.n_present == 1
    assert shared.best_fit_score == pytest.approx(0.90)
    assert shared.max_intensity == pytest.approx(4500.0)


async def test_deleting_a_sample_takes_it_out_of_its_batch_peaks(
    async_session_factory, folded, recomputed, reloads
):
    """The shared batch peak counts and reads B alone, the batch peaks only A
    sat on are gone, and only A's batch peaks are recomputed. Then, and once,
    the batch's open views are told to read again."""
    shared = next(
        p
        for p in await _batch_peaks(async_session_factory, folded.batch)
        if p.consensus_formula == "C6H12O6"
    )
    assert (shared.n_present, shared.max_intensity) == (2, pytest.approx(5000.0))

    await delete_sample_items([folded.samples["A"]])

    await _assert_only_b_is_left(async_session_factory, folded)
    assert recomputed == [(folded.batch, folded.of_a)]
    assert reloads == [(folded.batch, 1)]


async def test_deleting_a_sample_runs_no_stage_and_marks_none_stale(
    async_session_factory, folded
):
    """What the batch stages decided waits for a pass: a stage whose records
    the delete does not move stays current, and no stage runs."""
    async with async_session_factory() as s:
        await s.execute(
            delete(BatchPeakStage).where(BatchPeakStage.sample_batch_id == folded.batch)
        )
        s.add(
            BatchPeakStage(
                sample_batch_id=folded.batch, stage="series", version=3, state="current"
            )
        )
        await s.commit()

    await delete_sample_items([folded.samples["A"]])

    async with async_session_factory() as s:
        rows = (
            await s.execute(
                select(
                    BatchPeakStage.stage, BatchPeakStage.version, BatchPeakStage.state
                ).where(BatchPeakStage.sample_batch_id == folded.batch)
            )
        ).all()
    assert [tuple(row) for row in rows] == [("series", 3, "current")]


async def test_moving_a_sample_settles_the_batch_it_left(
    async_session_factory, folded, recomputed, reloads
):
    """A move copies the sample, then deletes the original: the batch it left
    is recomputed and reloaded, and the one it went to, with batch peaks of its
    own, is not written."""
    async with async_session_factory() as s:
        target, others = await _seed(s, datetime.now(timezone.utc))
        mode = gen_id()
        s.add(
            IonizationMode(
                ionization_mode_id=mode,
                ionization_mode_name=f"Move mode {mode}",
                ionization_mode_polarity="+",
                ionization_mechanism_ids=[],
            )
        )
        await s.flush()
        # A copy takes these from its source, and reads the file for none.
        await s.execute(
            update(SampleItem)
            .where(SampleItem.sample_item_id == folded.samples["A"])
            .values(
                sample_item_type="UNKNOWN",
                sample_item_attributes={},
                ionization_mode_id=mode,
                tic=5.0,
                t0=0.0,
                t1=60.0,
            )
        )
        await s.commit()
    for other in others.values():
        await fold_sample_into_batch_peaks(other)

    async def target_peaks():
        return {
            p.batch_peak_id: _consensus_of(p)
            for p in await _batch_peaks(async_session_factory, target)
        }

    before = await target_peaks()
    assert len(before) == 4

    moved = await move_sample_items([folded.samples["A"]], target)

    assert moved["status"] == "success"
    await _assert_only_b_is_left(async_session_factory, folded)
    assert recomputed == [(folded.batch, folded.of_a)]
    assert reloads == [(folded.batch, 1)]
    assert await target_peaks() == before


async def test_deleting_a_sample_file_settles_its_samples_batch(
    async_session_factory, folded, recomputed, reloads
):
    """The file's samples go by cascade, and their members with them."""
    await delete_sample_file_db_record(folded.files["A"])

    await _assert_only_b_is_left(async_session_factory, folded)
    assert recomputed == [(folded.batch, folded.of_a)]
    assert reloads == [(folded.batch, 1)]


async def test_a_delete_that_takes_no_member_sends_no_reload(
    async_session_factory, reloads
):
    """A sample never folded sits on no batch peak: nothing is recomputed,
    and the ledger, unchanged, is not told to read again."""
    async with async_session_factory() as s:
        _, samples = await _seed(s, datetime.now(timezone.utc))

    await delete_sample_items([samples["A"]])

    assert not await _exists(async_session_factory, samples["A"])
    assert reloads == []


async def test_a_delete_across_two_batches_reloads_each(
    async_session_factory, folded, recomputed, reloads
):
    other, others = await _fold_a_second_batch(async_session_factory)

    await delete_sample_items([folded.samples["A"], others["A"]])

    first, second = sorted([folded.batch, other])
    assert [batch for batch, _ in recomputed] == [first, second]
    # Each right after its own batch's recompute.
    assert reloads == [(first, 1), (second, 2)]


async def test_clearing_a_files_samples_to_reprocess_it_settles_their_batch(
    async_session_factory, folded, recomputed
):
    cleared = await process_service._clear_sample_items_for_reprocessing(
        folded.files["A"], independent_transaction=False
    )

    assert cleared == {folded.batch}
    await _assert_only_b_is_left(async_session_factory, folded)
    assert recomputed == [(folded.batch, folded.of_a)]


async def test_clearing_the_pipelines_partial_samples_settles_their_batch(
    async_session_factory, folded, recomputed
):
    """Only the pipeline's own samples go, so only their batch is recomputed:
    the sample a person made of the same file stays, and so do the batch
    peaks it sits on."""
    async with async_session_factory() as s:
        kept_batch, kept = await _seed(s, datetime.now(timezone.utc))
        await s.execute(
            update(SampleItem)
            .where(SampleItem.sample_item_id == kept["A"])
            .values(sample_file_id=folded.files["A"])
        )
        batch = await s.get(SampleBatch, folded.batch)
        batch.sample_batch_type = "ACQUISITION"
        dataset = await s.get(Dataset, batch.dataset_id)
        dataset.dataset_type = "ACQUISITION"
        (await s.get(Workspace, dataset.workspace_id)).is_system = True
        (await s.get(SampleItem, folded.samples["A"])).sample_item_type = "ACQUISITION"
        await s.commit()
    await fold_sample_into_batch_peaks(kept["A"])

    await process_service._delete_partial_acquisition_items(folded.files["A"])

    await _assert_only_b_is_left(async_session_factory, folded)
    assert recomputed == [(folded.batch, folded.of_a)]
    assert await _exists(async_session_factory, kept["A"])
    assert len(await _batch_peaks(async_session_factory, kept_batch)) == 3


async def _fold_a_second_batch(session_factory):
    async with session_factory() as s:
        batch, samples = await _seed(s, datetime.now(timezone.utc))
    for sample in samples.values():
        await fold_sample_into_batch_peaks(sample)
    return batch, samples


async def test_a_recompute_that_fails_leaves_the_delete_and_says_so(
    async_session_factory, folded, monkeypatch, warned, recomputed, reloads
):
    """The delete has committed by then, so it stands, the other batch is
    still recomputed and reloaded, and the warning names the batch that was
    not. That one gets no reload: its batch peaks did not change."""
    other, others = await _fold_a_second_batch(async_session_factory)
    fails, settles = sorted([folded.batch, other])
    recompute = member_removal.recompute_batch_consensus

    async def failing(sample_batch_id, batch_peak_ids):
        if sample_batch_id == fails:
            raise RuntimeError("no connection")
        return await recompute(sample_batch_id, batch_peak_ids)

    monkeypatch.setattr(member_removal, "recompute_batch_consensus", failing)

    result = await delete_sample_items([folded.samples["A"], others["A"]])

    assert result["message"] == "Deleted 2 sample items."
    assert not await _exists(async_session_factory, folded.samples["A"])
    assert not await _exists(async_session_factory, others["A"])
    assert len(await _batch_peaks(async_session_factory, fails)) == 4
    assert len(await _batch_peaks(async_session_factory, settles)) == 2
    [message] = warned
    assert fails in message
    assert "no connection" in message
    assert "still count the removed samples" in message
    assert "ledger is rebuilt (Re-assign from scratch), which repairs them" in message
    assert [batch for batch, _ in recomputed] == [settles]
    assert reloads == [(settles, 1)]


async def test_with_the_feature_off_a_delete_sends_no_reload(
    async_session_factory, folded, recomputed, reloads, monkeypatch
):
    """The batch peaks are still settled; nothing listens for the event."""
    monkeypatch.setenv("MASCOPE_PEAK_ASSIGNMENT", "0")

    await delete_sample_items([folded.samples["A"]])

    await _assert_only_b_is_left(async_session_factory, folded)
    assert recomputed == [(folded.batch, folded.of_a)]
    assert reloads == []


async def test_a_reload_that_fails_is_logged_and_changes_nothing(
    async_session_factory, folded, recomputed, monkeypatch
):
    """The delete and both recomputes stand, and so does the second batch's
    reload: the first one's failure is logged and goes no further."""
    monkeypatch.setenv("MASCOPE_PEAK_ASSIGNMENT", "1")
    other, others = await _fold_a_second_batch(async_session_factory)
    first, second = sorted([folded.batch, other])
    tried = []

    async def failing(event, room):
        if (event.record_type, event.operation) == ("peak_assignment", "reload"):
            tried.append(room)
            if room == first:
                raise RuntimeError("socket gone")

    monkeypatch.setattr(records_service, "_emit", failing)

    with captured_logs("ERROR") as logs:
        result = await delete_sample_items([folded.samples["A"], others["A"]])

    assert result["message"] == "Deleted 2 sample items."
    await _assert_only_b_is_left(async_session_factory, folded)
    assert [batch for batch, _ in recomputed] == [first, second]
    assert tried == [first, second]
    [logged] = [r for r in logs if "peak_assignment_reload" in r["message"]]
    assert first in logged["message"]
    assert "socket gone" in str(logged["exception"])


async def test_a_cancelled_recompute_names_every_batch_it_left(
    async_session_factory, folded, monkeypatch, warned
):
    """A cancellation goes on to the caller, after the warnings."""
    other, others = await _fold_a_second_batch(async_session_factory)

    async def cancelled(sample_batch_id, batch_peak_ids):
        raise asyncio.CancelledError

    monkeypatch.setattr(member_removal, "recompute_batch_consensus", cancelled)

    with pytest.raises(asyncio.CancelledError):
        await member_removal.settle_batch_peaks(
            {folded.batch: folded.of_a, other: {"never-reached"}}
        )

    assert len(warned) == 2
    for sample_batch_id, message in zip(sorted([folded.batch, other]), warned):
        assert sample_batch_id in message
        assert "interrupted" in message


async def test_a_delete_locks_every_batch_in_order_and_reads_each_ones_peaks(
    async_session_factory, folded, monkeypatch
):
    """The batches are the samples' own and those their members sit on, which
    differ once a sample is edited into another batch: its members stay in the
    batch they were folded into, and that batch's peaks are the ones read."""
    other, others = await _fold_a_second_batch(async_session_factory)
    third, _ = await _fold_a_second_batch(async_session_factory)
    async with async_session_factory() as s:
        await s.execute(
            update(SampleItem)
            .where(SampleItem.sample_item_id == folded.samples["A"])
            .values(sample_batch_id=third)
        )
        await s.commit()
    locked = []
    lock = member_removal._acquire_batch_fold_lock

    async def recording(session, sample_batch_id):
        locked.append(sample_batch_id)
        await lock(session, sample_batch_id)

    monkeypatch.setattr(member_removal, "_acquire_batch_fold_lock", recording)

    async with async_session_factory() as s:
        going = await member_removal.read_members_going(
            s, SampleItem.sample_item_id.in_([folded.samples["A"], others["A"]])
        )

    assert locked == sorted([folded.batch, other, third])
    assert set(going) == {folded.batch, other}
    assert going[folded.batch] == folded.of_a
    assert len(going[other]) == 3


async def _a_wait_for_a_lock(session_factory):
    """Return once a session of this database waits on a lock."""
    async with session_factory() as s:
        while not (
            await s.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity"
                    " WHERE datname = current_database()"
                    " AND wait_event_type = 'Lock'"
                )
            )
        ).scalar_one():
            await s.rollback()
            await asyncio.sleep(0.02)


async def test_a_delete_waits_for_a_fold_and_settles_what_it_wrote(
    async_session_factory, folded
):
    """A fold that holds the batch's lock as a delete starts is waited for, and
    the members it writes are among those the delete reads. Read before the
    lock, its batch peak would keep counting the deleted sample."""
    only_b = next(
        p
        for p in await _batch_peaks(async_session_factory, folded.batch)
        if p.consensus_formula == "C12H10"
    )

    async with async_session_factory() as fold:
        await member_removal._acquire_batch_fold_lock(fold, folded.batch)
        fold.add(
            BatchPeakOccurrence(
                batch_peak_id=only_b.batch_peak_id,
                sample_item_id=folded.samples["A"],
                sample_peak_id="A4",
                intensity=9000.0,
            )
        )
        await fold.execute(
            update(BatchPeak)
            .where(BatchPeak.batch_peak_id == only_b.batch_peak_id)
            .values(n_present=2)
        )
        deleting = asyncio.create_task(delete_sample_items([folded.samples["A"]]))
        await asyncio.wait_for(
            _a_wait_for_a_lock(async_session_factory), _FOLD_RACE_TIMEOUT_SECONDS
        )
        assert not deleting.done()
        await fold.commit()
    await asyncio.wait_for(deleting, _FOLD_RACE_TIMEOUT_SECONDS)

    await _assert_only_b_is_left(async_session_factory, folded)
    after = next(
        p
        for p in await _batch_peaks(async_session_factory, folded.batch)
        if p.batch_peak_id == only_b.batch_peak_id
    )
    assert after.n_present == 1


@pytest.fixture
def rebuild_recomputes(monkeypatch):
    """The batch peaks a rebuild hands its recompute, run and recorded."""
    calls = []
    recompute = batch_fold.recompute_batch_consensus

    async def recording(sample_batch_id, batch_peak_ids):
        calls.append(set(batch_peak_ids))
        return await recompute(sample_batch_id, batch_peak_ids)

    monkeypatch.setattr(batch_fold, "recompute_batch_consensus", recording)
    return calls


async def _delete_a_as_an_older_version_did(session_factory, folded):
    """Delete sample A with no settling, as a delete before the fix did: its
    members go by cascade, and every batch peak they sat on keeps its count."""
    async with session_factory() as s:
        await s.execute(
            delete(SampleItem).where(SampleItem.sample_item_id == folded.samples["A"])
        )
        await s.commit()


async def test_a_rebuild_removes_the_batch_peaks_a_delete_left_memberless(
    async_session_factory, folded, rebuild_recomputes, monkeypatch
):
    """Two of A's batch peaks are left with no members, one still counting 2
    samples and the other 0. No fold can name either, and the rebuild removes
    both. Its outcome and its progress packets are those of a rebuild of B
    alone."""
    await _delete_a_as_an_older_version_did(async_session_factory, folded)
    own = {
        p.consensus_formula or "unassigned": p.batch_peak_id
        for p in await _batch_peaks(async_session_factory, folded.batch)
        if p.batch_peak_id in folded.of_a and p.consensus_formula != "C6H12O6"
    }
    assert set(own) == {"C10H8O", "unassigned"}
    async with async_session_factory() as s:
        for batch_peak_id, n_present in (
            (own["C10H8O"], 2),
            (own["unassigned"], 0),
        ):
            await s.execute(
                update(BatchPeak)
                .where(BatchPeak.batch_peak_id == batch_peak_id)
                .values(n_present=n_present)
            )
        await s.commit()
    packets = []
    send = batch_fold.send_progress_user_notification

    async def recording(notification, progress=None):
        packets.append((notification.type, notification.status, notification.message))
        return await send(notification, progress)

    monkeypatch.setattr(batch_fold, "send_progress_user_notification", recording)

    outcome = await rebuild_batch_ledger(folded.batch, process_id="rebuild-1")

    assert outcome == backfill_outcome(1, 0, folded.batch)
    assert outcome["message"] == "Rebuilt the batch ledger from 1 sample(s)."
    await _assert_only_b_is_left(async_session_factory, folded)
    assert set(own.values()) <= rebuild_recomputes[0]
    folding = "Rebuilding the batch ledger, folding sample 1/1."
    assert packets[:2] == [("compute_batch_peaks", "pending", folding)] * 2
    assert [p[:2] for p in packets[2:]] == [("compute_batch_peaks", "pending")] * 2
    assert "ratio stability" in packets[2][2]


async def test_a_rebuild_recounts_a_batch_peak_whose_sample_it_does_not_fold(
    async_session_factory, folded, rebuild_recomputes, monkeypatch
):
    """The shared batch peak keeps B alone as its member, and B's fold fails,
    so no fold touches it: the rebuild counts it again and reads its consensus
    from B. B's own batch peak, whose count is right, is not recomputed, and
    neither is another batch's miscounted one."""
    other, others = await _fold_a_second_batch(async_session_factory)
    await _delete_a_as_an_older_version_did(
        async_session_factory, SimpleNamespace(samples=others)
    )
    await _delete_a_as_an_older_version_did(async_session_factory, folded)
    peaks = {
        p.consensus_formula: p
        for p in await _batch_peaks(async_session_factory, folded.batch)
    }
    shared, of_b = peaks["C6H12O6"], peaks["C12H10"]
    assert (shared.n_present, shared.max_intensity) == (2, pytest.approx(5000.0))
    assert of_b.n_present == 1

    async def failing(sample_item_id, **kwargs):
        raise RuntimeError("no connection")

    monkeypatch.setattr(batch_fold, "fold_sample_into_batch_peaks", failing)

    outcome = await rebuild_batch_ledger(folded.batch)

    assert outcome == backfill_outcome(0, 1, folded.batch)
    await _assert_only_b_is_left(async_session_factory, folded)
    [handed] = rebuild_recomputes
    assert shared.batch_peak_id in handed
    assert of_b.batch_peak_id not in handed
    assert not handed & {
        p.batch_peak_id for p in await _batch_peaks(async_session_factory, other)
    }
    after = next(
        p
        for p in await _batch_peaks(async_session_factory, folded.batch)
        if p.batch_peak_id == of_b.batch_peak_id
    )
    assert _consensus_of(after) == _consensus_of(of_b)


async def test_a_rebuild_still_recomputes_what_its_folds_touched(
    async_session_factory, folded
):
    """A batch peak whose count is right but whose member changed is
    recomputed because the fold touched it, as before: B's member of the
    shared batch peak now reads brighter, and so does the batch peak."""
    async with async_session_factory() as s:
        await s.execute(
            update(PeakAssignment)
            .where(
                PeakAssignment.sample_item_id == folded.samples["B"],
                PeakAssignment.sample_peak_id == "B1",
            )
            .values(sample_peak_intensity=9000.0)
        )
        await s.commit()

    await rebuild_batch_ledger(folded.batch)

    shared = next(
        p
        for p in await _batch_peaks(async_session_factory, folded.batch)
        if p.consensus_formula == "C6H12O6"
    )
    assert (shared.n_present, shared.max_intensity) == (2, pytest.approx(9000.0))


async def _edit_a_into(session_factory, folded, sample_batch_id):
    """Put sample A into another batch by setting the column alone, as an
    edit through PATCH /api/sample/items/{id} did before it was refused."""
    async with session_factory() as s:
        await s.execute(
            update(SampleItem)
            .where(SampleItem.sample_item_id == folded.samples["A"])
            .values(sample_batch_id=sample_batch_id)
        )
        await s.commit()


async def _members(session_factory, sample_item_id, batch):
    """The batch peaks of ``batch`` the sample has a member on."""
    async with session_factory() as s:
        return set(
            (
                await s.execute(
                    select(BatchPeakOccurrence.batch_peak_id)
                    .join(
                        BatchPeak,
                        BatchPeak.batch_peak_id == BatchPeakOccurrence.batch_peak_id,
                    )
                    .where(
                        BatchPeakOccurrence.sample_item_id == sample_item_id,
                        BatchPeak.sample_batch_id == batch,
                    )
                )
            ).scalars()
        )


async def test_a_rebuild_drops_the_members_of_a_sample_edited_into_another_batch(
    async_session_factory, folded, rebuild_recomputes
):
    """A was edited into another batch and kept its members here. The rebuild
    of the batch it left takes them out: the shared batch peak counts and reads
    B alone, the two only A had are gone, and B, still in the batch, keeps
    its members. The batch A is in now is not touched."""
    other, others = await _fold_a_second_batch(async_session_factory)
    await _edit_a_into(async_session_factory, folded, other)
    of_b = await _members(async_session_factory, folded.samples["B"], folded.batch)
    in_other = {
        p.batch_peak_id: _consensus_of(p)
        for p in await _batch_peaks(async_session_factory, other)
    }

    outcome = await rebuild_batch_ledger(folded.batch)

    assert outcome == backfill_outcome(1, 0, folded.batch)
    assert not await _members(async_session_factory, folded.samples["A"], folded.batch)
    assert (
        await _members(async_session_factory, folded.samples["B"], folded.batch) == of_b
    )
    peaks = {
        p.consensus_formula: p
        for p in await _batch_peaks(async_session_factory, folded.batch)
    }
    assert set(peaks) == {"C6H12O6", "C12H10"}
    shared = peaks["C6H12O6"]
    assert shared.batch_peak_id in folded.of_a
    assert shared.n_present == 1
    assert shared.best_fit_score == pytest.approx(0.90)
    assert shared.max_intensity == pytest.approx(4500.0)
    assert folded.of_a <= rebuild_recomputes[0]
    assert {
        p.batch_peak_id: _consensus_of(p)
        for p in await _batch_peaks(async_session_factory, other)
    } == in_other


async def test_a_rebuild_hands_on_a_batch_peak_whose_count_hid_the_edit(
    async_session_factory, folded, rebuild_recomputes, monkeypatch
):
    """The shared batch peak counted 1 while A and B sat on it, so with A's
    member gone its count is right and the miscount read misses it, and B's
    fold fails, so no fold touches it. It is recomputed because A's member
    was taken off it, and reads B alone."""
    other, _ = await _fold_a_second_batch(async_session_factory)
    await _edit_a_into(async_session_factory, folded, other)
    shared = next(
        p
        for p in await _batch_peaks(async_session_factory, folded.batch)
        if p.consensus_formula == "C6H12O6"
    )
    async with async_session_factory() as s:
        await s.execute(
            update(BatchPeak)
            .where(BatchPeak.batch_peak_id == shared.batch_peak_id)
            .values(n_present=1)
        )
        await s.commit()

    async def failing(sample_item_id, **kwargs):
        raise RuntimeError("no connection")

    monkeypatch.setattr(batch_fold, "fold_sample_into_batch_peaks", failing)

    await rebuild_batch_ledger(folded.batch)

    [handed] = rebuild_recomputes
    assert shared.batch_peak_id in handed
    after = next(
        p
        for p in await _batch_peaks(async_session_factory, folded.batch)
        if p.batch_peak_id == shared.batch_peak_id
    )
    assert after.max_intensity == pytest.approx(4500.0)


async def test_a_rebuild_of_the_batch_a_sample_was_edited_into_folds_it_there(
    async_session_factory, folded
):
    """As before the change: the batch A is in now folds it onto its own batch
    peaks, and the members A left behind are the other batch's to drop."""
    other, others = await _fold_a_second_batch(async_session_factory)
    await _edit_a_into(async_session_factory, folded, other)

    outcome = await rebuild_batch_ledger(other)

    assert outcome == backfill_outcome(3, 0, other)
    assert len(await _members(async_session_factory, folded.samples["A"], other)) == 3
    assert (
        await _members(async_session_factory, folded.samples["A"], folded.batch)
        == folded.of_a
    )
    shared = next(
        p
        for p in await _batch_peaks(async_session_factory, other)
        if p.consensus_formula == "C6H12O6"
    )
    assert shared.n_present == 3


async def test_a_rebuild_drops_an_edited_samples_members_under_the_fold_lock(
    async_session_factory, folded
):
    """A fold that holds the batch's lock as the rebuild's recompute starts is
    waited for: A's members stay on the batch's peaks until the fold commits,
    and go after. Deleted without the lock, they would go while it ran."""
    other, _ = await _fold_a_second_batch(async_session_factory)
    await _edit_a_into(async_session_factory, folded, other)

    async with async_session_factory() as fold:
        await batch_fold._acquire_batch_fold_lock(fold, folded.batch)
        recomputing = asyncio.create_task(
            batch_fold._recompute_touched_and_miscounted(folded.batch, set())
        )
        await asyncio.wait_for(
            _a_wait_for_a_lock(async_session_factory), _FOLD_RACE_TIMEOUT_SECONDS
        )
        assert not recomputing.done()
        assert (
            await _members(async_session_factory, folded.samples["A"], folded.batch)
            == folded.of_a
        )
        await fold.commit()
    await asyncio.wait_for(recomputing, _FOLD_RACE_TIMEOUT_SECONDS)

    assert not await _members(async_session_factory, folded.samples["A"], folded.batch)


async def test_an_unassigned_member_keeps_its_reason_and_the_anchor_states_it(
    async_session_factory, seeded
):
    """MAS-1651: the fold keeps a row's reason for having no formula on its
    member, and an anchor that reads nothing states one from its samples;
    one that reads a formula states none."""
    batch, samples = seeded
    async with async_session_factory() as session:
        await session.execute(
            update(PeakAssignment)
            .where(
                PeakAssignment.sample_item_id == samples["A"],
                PeakAssignment.sample_peak_id == "A3",
            )
            .values(provenance={"unexplained": {"reason": "every_candidate_refused"}})
        )
        await session.commit()

    await fold_sample_into_batch_peaks(samples["A"])

    async with async_session_factory() as session:
        codes = dict(
            (
                await session.execute(
                    select(
                        BatchPeakOccurrence.sample_peak_id,
                        BatchPeakOccurrence.unexplained,
                    ).where(BatchPeakOccurrence.sample_item_id == samples["A"])
                )
            ).all()
        )
    assert codes == {"A1": None, "A2": None, "A3": 5}
    peaks = await _batch_peaks(async_session_factory, batch)
    [unassigned] = [p for p in peaks if p.consensus_formula is None]
    assert unassigned.provenance["unexplained"] == {
        "reason": "every_candidate_refused",
        "from": "samples",
        "samples": {"every_candidate_refused": 1},
    }
    assert all(
        "unexplained" not in (p.provenance or {})
        for p in peaks
        if p.consensus_formula is not None
    )


async def test_the_ledger_and_the_export_say_why_a_batch_peak_reads_nothing(
    async_session_factory, seeded
):
    """MAS-1656: the batch ledger serves the record an anchor that reads
    nothing states, the export carries it beside the member's own reason, and
    an anchor with a formula serves none."""
    batch, samples = seeded
    async with async_session_factory() as session:
        await session.execute(
            update(PeakAssignment)
            .where(
                PeakAssignment.sample_item_id == samples["A"],
                PeakAssignment.sample_peak_id == "A3",
            )
            .values(provenance={"unexplained": {"reason": "past_peak_limit"}})
        )
        await session.commit()

    await fold_sample_into_batch_peaks(samples["A"])

    ledger = (await get_batch_peak_ledger(sample_batch_id=batch, min_n_present=1))[
        "data"
    ]
    [unread] = [row for row in ledger if row["consensus_formula"] is None]
    assert unread["unexplained"] == {
        "reason": "past_peak_limit",
        "from": "samples",
        "samples": {"past_peak_limit": 1},
    }
    assert all(row["unexplained"] is None for row in ledger if row["consensus_formula"])

    members = (await get_batch_peak_members(sample_batch_id=batch))["data"]
    [row] = [
        member
        for member in members
        if member["batch_peak_id"] == unread["batch_peak_id"]
    ]
    assert (row["unexplained"], row["batch_unexplained"]) == (
        "past_peak_limit",
        "past_peak_limit",
    )
    assert row["batch_unexplained_from"] == "samples"
    assert all(
        member["unexplained"] is None and member["batch_unexplained"] is None
        for member in members
        if member["consensus_formula"]
    )
