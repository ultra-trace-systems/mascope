"""Time the batch steps that measure a batch decision on a sample (MAS-1363).

A batch decision measured on a sample's members runs the stage list's
PROPAGATION path: the batch search's propagation, *Detect series*, an import,
and the batch's own judging of a sample again (``batch_rejudge``). Each asks
the formula grid for the rivals of the readings it judges
(``given_rivals``), and measures them beside the readings. This script runs
those steps in this process, one after another, on an env's copy of one
batch, and records for each:

- its wall time, and the time and count of each sample's propagation or
  judging;
- the rivals' split: the grid read (``finder.rivals_of_readings``) and its
  parts by function, the seeded pass that measures the rivals, the readings'
  own seeded pass, how many readings the grid was asked of and how many
  rivals were measured;
- with ``--rows``, every judged row of the path (tier, level, density, rival
  set, identification level), so two builds' rows compare row for row.

The steps, in order, as a pass of the batch stages runs them (``batch_stages``),
with one store of what the pass measured (``KeptMeasurement``):

1. the batch search, then every sample judged again;
2. *Detect series*, then every sample judged again;
3. an import of the batch's own consensus readings, which runs in no pass and
   so with no store;
4. every sample judged again with a new store (a pass's first judging), and
   once more with it (a later judging).

A backend whose propagation reads the pass's store (``kept_measurement``'s
``PASS_KEPT``) has it set around steps 1 and 2, as the pass sets it around a
stage; an older one runs them without.

The steps need a batch folded as ingest folds it, each sample with the model
its fold recorded (``model_readers.record_sample_model``), which the store
keys on; the demo env's batch has no ledger. ``ingest`` folds each sample of
the batch as ingest does (``service.auto_assign_sample_peaks``), earliest
acquisition first.

``state`` writes what the batch stores, every member's columns (the levels
kept on members included) and every anchor's but their records and times
(a time inside a JSON column too), with ``perf.py``'s digest of the records beside them; ``diff`` counts how two
such states differ.

Usage (from a checkout, ``MASCOPE_ENV`` naming a copy of the demo env)::

    uv run python tooling/assignment_perf/steps.py ingest BATCH
    uv run python tooling/assignment_perf/steps.py run BATCH OUT.json [--rows ROWS.jsonl]
    uv run python tooling/assignment_perf/steps.py table A.json [B.json ...]
    uv run python tooling/assignment_perf/steps.py rows A.rows.jsonl B.rows.jsonl
    uv run python tooling/assignment_perf/steps.py state BATCH OUT.json
    uv run python tooling/assignment_perf/steps.py diff A.state.json B.state.json

``README.md`` beside this file has the recipe.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Optional


#: The steps, in the order they run, and what the table calls them.
STEPS = (
    ("search", "Batch search"),
    ("search_judge", "Judging after the search"),
    ("series", "Detect series"),
    ("series_judge", "Judging after the series"),
    ("import", "Import"),
    ("judge", "A pass's first judging"),
    ("judge_kept", "A pass's later judging"),
)

#: The grid read's parts, timed inside ``rivals_of_readings`` only.
GRID_PARTS = (
    "grids_for_targets",
    "find_compositions",
    "apply_heuristic_rules",
    "elect_same_ion_families",
    "match_isotopic_pattern",
)

#: What the import's rows are: one per monoisotopic anchor with a consensus.
IMPORT_ENGINE = "timing-probe"
IMPORT_TOLERANCE_PPM = 5.0


class Split:
    """The rivals' time and counts, by the step that is running."""

    def __init__(self) -> None:
        self.step: Optional[str] = None
        self.inside_grid = False
        self.parts: dict[str, Counter] = defaultdict(Counter)
        self.samples: dict[str, list[float]] = defaultdict(list)

    def add(self, key: str, value: float) -> None:
        self.parts[self.step][key] += value


SPLIT = Split()


def _wrap_sync(module: Any, name: str, part: str) -> None:
    real = getattr(module, name)

    def timed(*args, **kwargs):
        if not SPLIT.inside_grid:
            return real(*args, **kwargs)
        started = time.perf_counter()
        try:
            return real(*args, **kwargs)
        finally:
            SPLIT.add(f"grid.{part}", time.perf_counter() - started)

    setattr(module, name, timed)


def _wrap_generator(module: Any, name: str, part: str) -> None:
    real = getattr(module, name)

    def timed(*args, **kwargs):
        generator = real(*args, **kwargs)
        while True:
            started = time.perf_counter()
            try:
                item = next(generator)
            except StopIteration:
                return
            finally:
                if SPLIT.inside_grid:
                    SPLIT.add(f"grid.{part}", time.perf_counter() - started)
            yield item

    setattr(module, name, timed)


def _wrap_per_sample(modules: tuple, name: str) -> None:
    """Time each call of a per-sample function, by step, in every module that
    holds it by name."""
    real = getattr(modules[0], name)

    async def timed(*args, **kwargs):
        started = time.perf_counter()
        try:
            return await real(*args, **kwargs)
        finally:
            SPLIT.samples[SPLIT.step].append(time.perf_counter() - started)

    for module in modules:
        if getattr(module, name) is not real:
            raise SystemExit(f"{module.__name__}.{name} is not the one timed")
        setattr(module, name, timed)


def instrument(rows_out: Optional[Any] = None) -> None:
    """Put the timers around the backend's functions; nothing in them
    changes. A function this names that the backend no longer has stops the
    run before it starts.

    :param rows_out: Where each judged row of the PROPAGATION path is written,
        one JSON line each; None writes none.
    """
    from mascope_backend.api.new.peak_assignments import (
        batch_import,
        batch_propagation,
        batch_rejudge,
        batch_series,
        batch_untargeted,
        given_rivals,
        kept_measurement,
        pipeline,
    )
    from mascope_tools.composition import list_readings

    for name in GRID_PARTS[1:]:
        _wrap_sync(list_readings, name, name)
    _wrap_generator(list_readings, GRID_PARTS[0], GRID_PARTS[0])

    real_ask = given_rivals.rivals_of_readings

    def ask(peaks, config, readings, *args, **kwargs):
        SPLIT.inside_grid = True
        started = time.perf_counter()
        try:
            return real_ask(peaks, config, readings, *args, **kwargs)
        finally:
            SPLIT.inside_grid = False
            SPLIT.add("grid_s", time.perf_counter() - started)
            SPLIT.add("readings_asked", len(readings))

    given_rivals.rivals_of_readings = ask

    real_score = kept_measurement.score_kept

    async def score(ctx, scorer, listed, *, rivals=None):
        started = time.perf_counter()
        try:
            return await real_score(ctx, scorer, listed, rivals=rivals)
        finally:
            took = time.perf_counter() - started
            if rivals is None:
                SPLIT.add("readings_seeded_s", took)
            else:
                SPLIT.add("rivals_seeded_s", took)
                SPLIT.add("rivals_measured", len(rivals))

    kept_measurement.score_kept = score

    _wrap_per_sample(
        (batch_propagation, batch_untargeted, batch_series, batch_import),
        "_propagate_to_sample",
    )
    _wrap_per_sample((batch_rejudge,), "rejudge_sample")

    real_persist = pipeline.STAGE_FUNCTIONS[pipeline.Stage.PERSIST]

    async def persist(ctx):
        if (
            rows_out is not None
            and ctx.path is pipeline.PROPAGATION
            and ctx.judged is not None
        ):
            for row in ctx.judged.rows:
                rows_out.write(json.dumps(row_record(SPLIT.step, ctx, row)) + "\n")
        return await real_persist(ctx)

    pipeline.STAGE_FUNCTIONS[pipeline.Stage.PERSIST] = persist


def row_record(step: str, ctx: Any, row: dict) -> dict:
    """What the rows' comparison reads of one judged row: the identification
    level without the id of the row a line inherits it from, which each
    judging makes anew."""
    provenance = row.get("provenance") or {}
    level = provenance.get("identification_level")
    if isinstance(level, dict):
        level = {k: v for k, v in level.items() if k != "inherited_from"}
    return {
        "step": step,
        "sample": str(ctx.sample.sample_item_id),
        "peak": str(row.get("sample_peak_id")),
        "role": row.get("role"),
        "formula": row.get("assigned_formula"),
        "mechanism": str(row.get("ionization_mechanism_id")),
        "tier": row.get("tier"),
        "level": row.get("level"),
        "density": provenance.get("candidate_density"),
        "rival_set": provenance.get("rival_set"),
        "identification_level": level,
    }


def store_reaches_propagation() -> bool:
    """Whether the backend's propagation reads the pass's store."""
    from mascope_backend.api.new.peak_assignments import kept_measurement

    return hasattr(kept_measurement, "PASS_KEPT")


def as_pass_store(kept: Any):
    """Set ``kept`` as the pass's store for the steps run inside, as a pass
    sets it around a stage; nothing on a backend that reads none."""
    from contextlib import nullcontext

    from mascope_backend.api.new.peak_assignments import kept_measurement

    var = getattr(kept_measurement, "PASS_KEPT", None)
    if var is None:
        return nullcontext()

    class _Set:
        def __enter__(self):
            self.token = var.set(kept)

        def __exit__(self, *exc):
            var.reset(self.token)

    return _Set()


async def _batch_samples(sample_batch_id: str) -> list[str]:
    from sqlalchemy import select

    from mascope_backend.db import BatchPeak, BatchPeakOccurrence, async_session

    async with async_session() as session:
        return sorted(
            (
                await session.execute(
                    select(BatchPeakOccurrence.sample_item_id)
                    .join(
                        BatchPeak,
                        BatchPeak.batch_peak_id == BatchPeakOccurrence.batch_peak_id,
                    )
                    .where(BatchPeak.sample_batch_id == sample_batch_id)
                    .distinct()
                )
            )
            .scalars()
            .all()
        )


async def _import_rows(sample_batch_id: str) -> tuple[list, dict]:
    """The batch's own consensus readings as import rows, one per
    monoisotopic anchor with a formula and a mechanism, and each mechanism's
    polarity."""
    from sqlalchemy import select

    from mascope_backend.api.new.peak_assignments.schemas_imports import (
        BatchImportRow,
    )
    from mascope_backend.db import BatchPeak, IonizationMechanism, async_session

    async with async_session() as session:
        anchors = (
            (
                await session.execute(
                    select(BatchPeak)
                    .where(
                        BatchPeak.sample_batch_id == sample_batch_id,
                        BatchPeak.consensus_formula.is_not(None),
                        BatchPeak.ionization_mechanism_id.is_not(None),
                        BatchPeak.isotopologue_of.is_(None),
                    )
                    .order_by(BatchPeak.mz)
                )
            )
            .scalars()
            .all()
        )
        polarity = dict(
            (
                await session.execute(
                    select(
                        IonizationMechanism.ionization_mechanism_id,
                        IonizationMechanism.ionization_mechanism_polarity,
                    )
                )
            ).all()
        )
    rows = [
        BatchImportRow(
            mz=a.mz,
            formula=a.consensus_formula,
            ion_formula=a.consensus_ion_formula,
            ionization_mechanism_id=a.ionization_mechanism_id,
        )
        for a in anchors
    ]
    return rows, polarity


def step_record(step: str, took: float, summary: Any) -> dict:
    """One step's entry: its time, its outcome's counts, its samples' times
    and the rivals' split."""
    seconds = SPLIT.samples.get(step, [])
    return {
        "total_s": took,
        "summary": summary,
        "samples": len(seconds),
        "sample_s_median": statistics.median(seconds) if seconds else None,
        "sample_s_max": max(seconds) if seconds else None,
        "split": dict(SPLIT.parts.get(step, {})),
        "load_at_end": os.getloadavg() if hasattr(os, "getloadavg") else None,
    }


async def run_steps(sample_batch_id: str, out: str, rows: Optional[str]) -> None:
    from mascope_backend.api.new.peak_assignments import (
        batch_import,
        batch_rejudge,
        batch_series,
        batch_untargeted,
    )
    from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
    from mascope_backend.api.new.peak_assignments.kept_measurement import (
        KeptMeasurement,
    )
    from mascope_backend.db import configure_database_engine

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from perf import _environment

    rows_out = open(rows, "w") if rows else None
    try:
        await configure_database_engine()
        instrument(rows_out)
        config = PeakAssignmentConfig()
        result = {
            **_environment(),
            "batch": sample_batch_id,
            "store_reaches_propagation": store_reaches_propagation(),
            "steps": {},
        }
        pass_store, fresh = KeptMeasurement(), KeptMeasurement()
        samples = await _batch_samples(sample_batch_id)
        every = {sample: frozenset() for sample in samples}
        import_rows, polarity = await _import_rows(sample_batch_id)
        result["import_rows"] = len(import_rows)

        def judge(kept):
            return lambda: batch_rejudge.rejudge_samples(
                sample_batch_id, every, config, kept=kept
            )

        calls = {
            "search": lambda: batch_untargeted.run_batch_untargeted_search(
                sample_batch_id, config
            ),
            "search_judge": judge(pass_store),
            "series": lambda: batch_series.run_batch_series_detection(
                sample_batch_id, config
            ),
            "series_judge": judge(pass_store),
            "import": lambda: batch_import.run_batch_import(
                sample_batch_id,
                IMPORT_ENGINE,
                IMPORT_TOLERANCE_PPM,
                import_rows,
                polarity,
            ),
            "judge": judge(fresh),
            "judge_kept": judge(fresh),
        }
        for step, label in STEPS:
            SPLIT.step = step
            started = time.perf_counter()
            in_pass = step in ("search", "series")
            with as_pass_store(pass_store) if in_pass else _nothing():
                summary = await calls[step]()
            took = time.perf_counter() - started
            result["steps"][step] = step_record(step, took, summary)
            print(f"{label}: {took:.0f} s", file=sys.stderr, flush=True)
            Path(out).write_text(json.dumps(result, indent=1, default=str))
    finally:
        if rows_out is not None:
            rows_out.close()
    print(render([(Path(out).stem, result)]))


def _nothing():
    from contextlib import nullcontext

    return nullcontext()


async def ingest(sample_batch_id: str) -> None:
    """Fold every sample of the batch as ingest does, earliest acquisition
    first; the samples ``perf.py limit`` holds outside it are left alone. A
    sample ingest skips or fails, which lands no member, stops the command, as
    the steps would read a batch without it."""
    from sqlalchemy import func, select

    from mascope_backend.api.new.peak_assignments import service
    from mascope_backend.db import BatchPeakOccurrence, configure_database_engine

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from perf import _session, acquisition_order, batch_members

    await configure_database_engine()
    async with await _session() as session:
        members = await batch_members(session, sample_batch_id)
        order = await acquisition_order(session, sample_batch_id)
    samples = [sample for sample in order if sample in members]
    for done, sample in enumerate(samples, start=1):
        started = time.perf_counter()
        await service.auto_assign_sample_peaks(sample)
        async with await _session() as session:
            landed = (
                await session.execute(
                    select(func.count()).where(
                        BatchPeakOccurrence.sample_item_id == sample
                    )
                )
            ).scalar()
        if not landed:
            raise SystemExit(f"Sample {done} of {len(samples)} landed no member.")
        took = time.perf_counter() - started
        print(f"{done}/{len(samples)}: {took:.0f} s", file=sys.stderr, flush=True)


# --- reading runs ------------------------------------------------------------


def _s(value: Any) -> str:
    return "" if value is None else f"{value:,.0f}"


def render(runs: list[tuple[str, dict]]) -> str:
    """The steps' table for one or more runs, side by side, then the split
    of each and the grid read's parts."""
    names = [name for name, _ in runs]
    lines = [
        "| Step | " + " | ".join(names) + " |",
        "| -- | " + " | ".join("--" for _ in names) + " |",
    ]
    for step, label in STEPS:
        cells = [_s(run["steps"].get(step, {}).get("total_s")) for _, run in runs]
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    columns = (
        ("grid_s", "grid read s"),
        ("rivals_seeded_s", "rivals' seeded s"),
        ("readings_seeded_s", "readings' seeded s"),
        ("readings_asked", "readings asked"),
        ("rivals_measured", "rivals measured"),
    )
    for name, run in runs:
        lines += [
            "",
            f"{name} ({run.get('commit')}, store reaches propagation: "
            f"{run.get('store_reaches_propagation')}, load at start "
            f"{_load(run.get('load_at_start'))})",
            "",
            "| Step | total s | " + " | ".join(label for _, label in columns) + " |",
            "| -- | -- | " + " | ".join("--" for _ in columns) + " |",
        ]
        for step, label in STEPS:
            entry = run["steps"].get(step)
            if entry is None:
                continue
            split = entry.get("split", {})
            cells = [_s(split.get(key, 0)) for key, _ in columns]
            lines.append(
                f"| {label} | {_s(entry['total_s'])} | " + " | ".join(cells) + " |"
            )
        lines += [
            "",
            "| Step | " + " | ".join(GRID_PARTS) + " |",
            "| -- | " + " | ".join("--" for _ in GRID_PARTS) + " |",
        ]
        for step, label in STEPS:
            split = run["steps"].get(step, {}).get("split", {})
            if not split:
                continue
            cells = [_s(split.get(f"grid.{part}", 0)) for part in GRID_PARTS]
            lines.append(f"| {label} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _load(load: Any) -> str:
    return "?" if not load else f"{load[0]:.0f}"


def _row_key(row: dict) -> tuple:
    return (
        row["step"],
        row["sample"],
        row["peak"],
        row["role"],
        row["formula"],
        row["mechanism"],
    )


#: The readings two builds' rows must agree on.
ROW_READINGS = ("tier", "level", "density", "rival_set", "identification_level")


def compare_rows(one: list[dict], two: list[dict]) -> Counter:
    """How two runs' judged rows differ: rows in one only, and per step the
    rows compared and those whose reading differs, by reading. A row judged
    twice in a step (a sample judged twice) is compared in order."""
    by_key: list[dict[tuple, list[dict]]] = []
    for rows in (one, two):
        keyed: dict[tuple, list[dict]] = defaultdict(list)
        for row in rows:
            keyed[_row_key(row)].append(row)
        by_key.append(keyed)
    a, b = by_key
    counts: Counter = Counter()
    counts["rows only in the first"] = sum(len(a[k]) for k in set(a) - set(b))
    counts["rows only in the second"] = sum(len(b[k]) for k in set(b) - set(a))
    for key in set(a) & set(b):
        step = key[0]
        if len(a[key]) != len(b[key]):
            counts[f"{step}: judged a different number of times"] += 1
        for x, y in zip(a[key], b[key]):
            counts[f"{step}: rows"] += 1
            for reading in ROW_READINGS:
                if x.get(reading) != y.get(reading):
                    counts[f"{step}: {reading} differs"] += 1
    return counts


def _read_rows(path: str) -> list[dict]:
    with open(path) as handle:
        return [json.loads(line) for line in handle]


# --- the stored state --------------------------------------------------------

#: Anchor columns the state leaves out: its records (``perf.py``'s digest
#: reads them, without their times and run ids) and its times.
ANCHOR_LEFT_OUT = frozenset({"provenance"})


def _plain(value: Any) -> Any:
    """A column's value as the state compares it: a float to six places, and
    inside a JSON column every key but a time (``*_utc``), which says when it
    was written, not what."""
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items() if not str(k).endswith("_utc")}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    return str(value)


def named_state(members: list[dict], anchors: list[dict]) -> dict:
    """The stored state keyed by what two copies of one batch share: a member
    by its sample and peak, an anchor by its first member's, and every anchor
    id a member or an anchor names replaced by that name."""
    first: dict[str, str] = {}
    for member in members:
        key = f"{member['sample_item_id']}/{member['sample_peak_id']}"
        anchor = member["batch_peak_id"]
        first[anchor] = min(first.get(anchor, key), key)

    def name(anchor_id: Optional[str]) -> Optional[str]:
        return None if anchor_id is None else first.get(anchor_id, anchor_id)

    named_members = {}
    for member in members:
        key = f"{member['sample_item_id']}/{member['sample_peak_id']}"
        named_members[key] = {
            **{k: _plain(v) for k, v in member.items()},
            "batch_peak_id": name(member["batch_peak_id"]),
            "owner_batch_peak_id": name(member.get("owner_batch_peak_id")),
        }
    named_anchors = {}
    for anchor in anchors:
        named_anchors[name(anchor["batch_peak_id"])] = {
            **{k: _plain(v) for k, v in anchor.items()},
            "batch_peak_id": name(anchor["batch_peak_id"]),
            "isotopologue_of": name(anchor.get("isotopologue_of")),
        }
    return {"members": named_members, "anchors": named_anchors}


async def write_state(sample_batch_id: str, out: str) -> None:
    from sqlalchemy import select
    from sqlalchemy.types import DateTime

    from mascope_backend.db import (
        BatchPeak,
        BatchPeakOccurrence,
        async_session,
        configure_database_engine,
    )

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from perf import ledger_digest

    def columns(model, left_out=frozenset()):
        return [
            c
            for c in model.__table__.columns
            if not isinstance(c.type, DateTime) and c.name not in left_out
        ]

    await configure_database_engine()
    member_columns = columns(BatchPeakOccurrence)
    anchor_columns = columns(BatchPeak, ANCHOR_LEFT_OUT)
    async with async_session() as session:
        members = [
            dict(zip([c.name for c in member_columns], row, strict=True))
            for row in await session.execute(
                select(*member_columns)
                .join(
                    BatchPeak,
                    BatchPeak.batch_peak_id == BatchPeakOccurrence.batch_peak_id,
                )
                .where(BatchPeak.sample_batch_id == sample_batch_id)
            )
        ]
        anchors = [
            dict(zip([c.name for c in anchor_columns], row, strict=True))
            for row in await session.execute(
                select(*anchor_columns).where(
                    BatchPeak.sample_batch_id == sample_batch_id
                )
            )
        ]
    state = named_state(members, anchors)
    state["digest"] = await ledger_digest(sample_batch_id)
    Path(out).write_text(json.dumps(state, default=str))
    print(f"{len(state['members'])} members, {len(state['anchors'])} anchors")


def diff_states(one: dict, two: dict) -> Counter:
    """How two stored states differ: members and anchors in one only, and
    those whose columns differ, by column; and the records' digest."""
    counts: Counter = Counter()
    for part in ("members", "anchors"):
        a, b = one[part], two[part]
        counts[f"{part}"] = len(a)
        counts[f"{part} only in the first"] = len(set(a) - set(b))
        counts[f"{part} only in the second"] = len(set(b) - set(a))
        for key in set(a) & set(b):
            for column in set(a[key]) | set(b[key]):
                if a[key].get(column) != b[key].get(column):
                    counts[f"{part}: {column} differs"] += 1
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from perf import digest_changes

    for key, value in digest_changes(one["digest"], two["digest"]).items():
        if isinstance(value, (int, float)):
            counts[f"digest: {key}"] = value
    return counts


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("ingest", help="fold every sample as ingest does")
    p.add_argument("batch")
    p = sub.add_parser("run", help="run and time the steps")
    p.add_argument("batch")
    p.add_argument("out")
    p.add_argument("--rows", help="write every judged row here, one JSON line each")
    p = sub.add_parser("table", help="the steps' table of saved runs")
    p.add_argument("runs", nargs="+")
    p = sub.add_parser("rows", help="how two runs' judged rows differ")
    p.add_argument("one")
    p.add_argument("two")
    p = sub.add_parser("state", help="write what the batch stores")
    p.add_argument("batch")
    p.add_argument("out")
    p = sub.add_parser("diff", help="how two stored states differ")
    p.add_argument("one")
    p.add_argument("two")
    args = parser.parse_args(argv)

    if args.command == "table":
        runs = [(Path(f).stem, json.loads(Path(f).read_text())) for f in args.runs]
        print(render(runs))
        return
    if args.command == "rows":
        counts = compare_rows(_read_rows(args.one), _read_rows(args.two))
        for key, value in sorted(counts.items()):
            print(f"{key}: {value}")
        return
    if args.command == "diff":
        one, two = (json.loads(Path(f).read_text()) for f in (args.one, args.two))
        for key, value in sorted(diff_states(one, two).items()):
            print(f"{key}: {value}")
        return
    if not os.environ.get("MASCOPE_ENV"):
        raise SystemExit("Set MASCOPE_ENV to the env this measures: it writes there.")
    os.environ.setdefault("MASCOPE_PEAK_ASSIGNMENT", "1")
    if args.command == "ingest":
        asyncio.run(ingest(args.batch))
    elif args.command == "run":
        asyncio.run(run_steps(args.batch, args.out, args.rows))
    else:
        asyncio.run(write_state(args.batch, args.out))


if __name__ == "__main__":
    sys.exit(main())
