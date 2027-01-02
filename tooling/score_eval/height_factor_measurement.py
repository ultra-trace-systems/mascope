"""MAS-1052: the three fixed height factors, measured beside the fitted band.

Three readers ask whether a predicted isotope line could account for a peak
outright, each by a fixed factor of the line's predicted height
(``line_model.height_within(observed, expected, at_most=...)``):

- the envelope-neighbour rule (``envelope_rules.envelope_neighbours``,
  ``tier_reasons.ENVELOPE_HEIGHT_TOLERANCE`` = 2.0), which caps a committed
  monoisotopic row sitting on a committed neighbour's predicted line;
- the envelope claims (``envelope_rules._predicted_line_for``, the same 2.0),
  which carry a claimed row's own isotopologues with the claim, or release
  them;
- the reagent pre-pass's isotopologue claim (``reagents._isotopologue_hits``,
  ``DEFAULT_ISOTOPOLOGUE_MAX_EXCESS`` = 3.0).

The ladder's rise limit (``DEFAULT_LADDER_MAX_RISE``) and the fragment limit
(``DEFAULT_FRAGMENT_MAX_EXCESS``, ``FragmentIon.max_ratio``) reuse the 3.0 and
are reported apart.

Those are the factors as measured. The decision on this measurement (MAS-1901)
gave the three readers one factor, ``line_model.LINE_EXPLAINS_AT_MOST`` = 2.0,
and the ladder and the fragment limits a 3.0 of their own, so a run of a later
build reads the reagent claim at 2.0. The tables' headings keep the names and
the numbers of the measured build.

This script changes nothing the engine runs. It has three steps.

``collect`` runs develop's engine on every sample of a bench env, in process,
with the engine's defaults (the bench's control arm), and wraps each reader
so that, beside the engine's own call, it records every line the reader
asked at a wide bound: the peak's height, the line's predicted height, both
signal-to-noise ratios, and what the engine decided. The wrappers return the
engine's own result, so the stored run is develop's. After each run it reads
the run's stored ledger back, which is what the replay is reconciled against.
The env is a second bench of the bench's manifest (``bench.py --home <dir>
--env <env> init <manifest>``, the README's "second bench on one box"): the
shared bench's runs stay in a database no worker reads row by row
(``bench.py inspect`` gives counts, not rows), and its own engine runs are
put back after a card. It must run under that env's settings
(``MASCOPE_ENV``, peak assignment switched on), one process per part:

    MASCOPE_ENV=<env> MASCOPE_PEAK_ASSIGNMENT=1 uv run python \\
        tooling/score_eval/height_factor_measurement.py collect \\
        --state <bench home>/state.json --out <dir> --part 0 --parts 3

``ledger`` reads each recorded run's stored ledger, its tolerance record and
its peaks' m/z again, read only, under the same settings.

``analyse`` reads what ``collect`` wrote, reconciles the replay with the
engine's decisions and with the stored ledgers, bins every row by observed /
predicted height, labels each row by the reference's reading of the same
peak, counts what the two candidate rules would flip, and writes the numbers
(``_height_factor_metrics.json``) and the tables (Markdown):

    uv run python tooling/score_eval/height_factor_measurement.py analyse \\
        --out <dir> --state <bench home>/state.json \\
        --reference-state <shared bench>/state.json \\
        --reference-runs <shared bench>/reference/runs/<pin> \\
        --build <commit> --pin <pin> \\
        --metrics tooling/score_eval/_height_factor_metrics.json \\
        --rows tooling/score_eval/_height_factor_rows.tsv --markdown <file>

The candidates (the brief's):

(a) **within the fitted band**: a peak is read as the line only when its
    height is inside the run's fitted share band, as
    ``diagnostic_isotopologues.judge_ratio`` reads a ratio
    (``line_model.height_deviation`` at the line's expected signal-to-noise,
    the anchor's times the predicted share; the width is the two peaks'
    inverse signal-to-noise in quadrature, the tolerance's floor, or the
    width floor), at 1, 2 (``HOLD_WIDTHS``) and 3 widths.
(b) **the line is at least half the peak**: observed <= 2 x upper x
    predicted, where upper is the top of the run's fitted band
    (``EnvelopeTolerance.admitted``), the same in all three readers.

Everything is first-order: a flip is read off the records of one run, and
what a claim applied in rounds would do to the passes after it comes only
from a run with the rule switched.
"""

from __future__ import annotations

import argparse
import asyncio
import bisect
import csv
import glob
import json
import math
import os
import sys
import time
import traceback
from collections import Counter, defaultdict
from dataclasses import asdict
from pathlib import Path


#: The bins of observed / predicted height: finer around 1, 2 and 3.
BIN_EDGES = (
    0.0,
    0.5,
    0.8,
    0.9,
    1.0,
    1.1,
    1.25,
    1.5,
    1.75,
    1.9,
    2.0,
    2.1,
    2.25,
    2.5,
    2.75,
    2.9,
    3.0,
    3.1,
    3.25,
    3.5,
    4.0,
    6.0,
    10.0,
)

#: The widths candidate (a) is read at: ``HOLD_WIDTHS`` and one either side.
WIDTHS = (1.0, 2.0, 3.0)

#: How far, in ppm, a peak of this bench is joined to the reference's peak of
#: the same file: the two benches ingested the files with different builds,
#: so the peak ids differ and the m/z may move in the last digits.
JOIN_PPM = 1.0

#: The instrument class of each bench set.
INSTRUMENT = {
    "Db": "orbitrap",
    "Du": "orbitrap",
    "Nq": "orbitrap",
    "Nm": "tof",
    "Nc": "tof",
    "Na": "tof",
}

#: A bound no reader's height test reaches: the replay's "wide".
WIDE = 1e9


# --- collect -----------------------------------------------------------------


class Recorder:
    """What the wrappers wrote during one engine run."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.tiering_calls: list[dict] = []
        self.claim_children: list[dict] = []
        self.reagent_lines: list[dict] = []
        self.ladder_calls: list[dict] = []
        self.tolerance: dict | None = None
        self.lines = None
        self.reagent_frame = None
        self.reagent_kind: str | None = None
        self.quiet = False
        self.errors: list[str] = []


REC = Recorder()


def _num(value, digits: int = 6):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return round(value, digits) if math.isfinite(value) else None


def _snr_of(lines, peak_id) -> float | None:
    """A peak's signal-to-noise as the run's spectrum holds it."""
    if lines is None or getattr(lines, "_snr", None) is None:
        return None
    at = lines._position.get(str(peak_id))
    return None if at is None else _num(lines._snr[at], 4)


def install() -> None:
    """Wrap the readers; each wrapper returns the engine's own answer."""
    from mascope_backend.api.new.peak_assignments import (
        envelope_rules,
        judging_loop,
        model_readers,
        prepasses,
        reagent_pass,
        tiering,
    )
    from mascope_backend.api.new.peak_assignments.engine import tier_under_ceiling
    from mascope_backend.api.new.peak_assignments.line_facts import (
        predicted_envelope,
    )
    from mascope_backend.api.new.peak_assignments.tier_reasons import (
        ENVELOPE_HEIGHT_TOLERANCE,
    )
    from mascope_backend.api.new.peak_assignments.tiers import (
        TIER_ASSIGNED,
        TIER_CANDIDATE,
    )
    from mascope_tools.composition import reagents
    from mascope_tools.composition.line_model import height_within

    original_apply = judging_loop.apply_tiering
    original_neighbours = tiering.envelope_neighbours
    original_line_for = envelope_rules._predicted_line_for
    original_hits = reagents._isotopologue_hits
    original_ladders = reagent_pass.match_ion_ladders
    original_claim_reagents = model_readers.claim_reagent_peaks
    original_claim_ladders = prepasses.claim_ladder_peaks
    original_claim_batch = prepasses.claim_batch_species
    original_clusters = reagent_pass.match_reagent_clusters
    original_batch = reagent_pass.match_batch_species

    def apply_tiering(assignments, **kwargs):
        tolerance = kwargs.get("envelope_tolerance")
        if tolerance is not None:
            REC.tolerance = asdict(tolerance)
        REC.lines = kwargs.get("lines")
        return original_apply(assignments, **kwargs)

    def envelope_neighbours(
        m0_rows, *, mz_tolerance_ppm, abundance_floor, resolution=None
    ):
        found = original_neighbours(
            m0_rows,
            mz_tolerance_ppm=mz_tolerance_ppm,
            abundance_floor=abundance_floor,
            resolution=resolution,
        )
        try:
            # The engine's loop, with the height test recorded instead of
            # asked: every (owner, line, row) within the window.
            ordered = sorted(
                m0_rows, key=lambda row: float(row.get("sample_peak_mz") or 0.0)
            )
            mzs = [float(row.get("sample_peak_mz") or 0.0) for row in ordered]
            pairs: dict[str, list[dict]] = defaultdict(list)
            replay: dict[str, str] = {}
            for owner in ordered:
                if tier_under_ceiling(owner) not in (TIER_ASSIGNED, TIER_CANDIDATE):
                    continue
                owner_intensity = float(owner.get("sample_peak_intensity") or 0.0)
                if owner_intensity <= 0:
                    continue
                envelope = predicted_envelope(
                    owner.get("ion_formula"), abundance_floor, resolution
                )
                if envelope is None:
                    continue
                predicted_mzs, shares, labels = envelope
                for index in range(1, len(predicted_mzs)):
                    line_mz = float(predicted_mzs[index])
                    share = float(shares[index])
                    window = line_mz * mz_tolerance_ppm * 1e-6
                    low = bisect.bisect_left(mzs, line_mz - window)
                    high = bisect.bisect_right(mzs, line_mz + window)
                    for candidate in ordered[low:high]:
                        if candidate.get("sample_peak_id") == owner.get(
                            "sample_peak_id"
                        ):
                            continue
                        key = str(candidate.get("peak_assignment_id"))
                        intensity = float(candidate.get("sample_peak_intensity") or 0.0)
                        pairs[key].append(
                            {
                                "owner": str(owner.get("peak_assignment_id")),
                                "owner_peak": str(owner.get("sample_peak_id")),
                                "owner_formula": owner.get("assigned_formula"),
                                "owner_tier": tier_under_ceiling(owner),
                                "owner_intensity": owner_intensity,
                                "owner_snr": _snr_of(
                                    REC.lines, owner.get("sample_peak_id")
                                ),
                                "line": str(labels[index]),
                                "line_mz": _num(line_mz),
                                "share": share,
                            }
                        )
                        if key not in replay and height_within(
                            intensity,
                            owner_intensity * share,
                            at_most=ENVELOPE_HEIGHT_TOLERANCE,
                        ):
                            replay[key] = str(owner.get("peak_assignment_id"))
            by_id = {str(row.get("peak_assignment_id")): row for row in m0_rows}
            REC.tiering_calls.append(
                {
                    "engine": {key: hit["neighbour"] for key, hit in found.items()},
                    "replay": replay,
                    "rows": [
                        {
                            "id": key,
                            "peak": str(by_id[key].get("sample_peak_id")),
                            "mz": _num(by_id[key].get("sample_peak_mz")),
                            "formula": by_id[key].get("assigned_formula"),
                            "tier": by_id[key].get("tier"),
                            "intensity": float(
                                by_id[key].get("sample_peak_intensity") or 0.0
                            ),
                            "snr": _snr_of(REC.lines, by_id[key].get("sample_peak_id")),
                            "pairs": found_pairs,
                        }
                        for key, found_pairs in pairs.items()
                    ],
                }
            )
        except Exception:  # noqa: BLE001 - the run goes on; the replay says so
            REC.errors.append("envelope_neighbours: " + traceback.format_exc())
        return found

    def _predicted_line_for(child, owner, envelope, **kwargs):
        line = original_line_for(child, owner, envelope, **kwargs)
        try:
            lines_in_window = []
            if envelope is not None:
                predicted_mzs, shares, labels = envelope
                mz = float(child.get("sample_peak_mz") or 0.0)
                for index in range(1, len(predicted_mzs)):
                    line_mz = float(predicted_mzs[index])
                    if abs(mz - line_mz) > line_mz * kwargs["mz_tolerance_ppm"] * 1e-6:
                        continue
                    lines_in_window.append(
                        {
                            "line": str(labels[index]),
                            "line_mz": _num(line_mz),
                            "share": float(shares[index]),
                        }
                    )
            REC.claim_children.append(
                {
                    "id": str(child.get("peak_assignment_id")),
                    "peak": str(child.get("sample_peak_id")),
                    "mz": _num(child.get("sample_peak_mz")),
                    "formula": child.get("assigned_formula"),
                    "intensity": float(child.get("sample_peak_intensity") or 0.0),
                    "snr": _snr_of(
                        kwargs.get("lines") or REC.lines, child.get("sample_peak_id")
                    ),
                    "owner": str(owner.get("peak_assignment_id")),
                    "owner_formula": owner.get("assigned_formula"),
                    "owner_intensity": float(owner.get("sample_peak_intensity") or 0.0),
                    "owner_snr": _snr_of(
                        kwargs.get("lines") or REC.lines, owner.get("sample_peak_id")
                    ),
                    "lines": lines_in_window,
                    "engine": None if line is None else line.label,
                }
            )
        except Exception:  # noqa: BLE001
            REC.errors.append("_predicted_line_for: " + traceback.format_exc())
        return line

    def _isotopologue_hits(
        cluster,
        parent,
        mz_array,
        intensity_array,
        taken,
        *,
        ppm,
        purity,
        min_relative,
        max_excess,
        resolution=None,
    ):
        if REC.quiet:
            return original_hits(
                cluster,
                parent,
                mz_array,
                intensity_array,
                taken,
                ppm=ppm,
                purity=purity,
                min_relative=min_relative,
                max_excess=max_excess,
                resolution=resolution,
            )
        recorded = []
        try:
            # The engine's loop, on a copy of the claimed peaks, recording the
            # height test instead of only asking it.
            import numpy as np

            mirror = set(taken)
            predicted_mz, predicted_intensity, labels = (
                reagents.predict_resolved_isotopes(
                    cluster.formula, cluster.charge, min_relative, resolution, purity
                )
            )
            if len(predicted_mz):
                predicted_mz = np.asarray(predicted_mz, dtype=float)
                predicted_intensity = np.asarray(predicted_intensity, dtype=float)
                mono = reagents.monoisotopic_index(predicted_mz, labels)
                base = float(predicted_intensity[mono])
                if base > 0.0:
                    shift = parent.mz - float(predicted_mz[mono])
                    for position in range(len(predicted_mz)):
                        if position == mono:
                            continue
                        relative = float(predicted_intensity[position]) / base
                        if relative < min_relative:
                            continue
                        target = float(predicted_mz[position]) + shift
                        index = reagents.nearest_peak(
                            mz_array, target, ppm, skip=mirror
                        )
                        if index is None:
                            continue
                        observed = float(intensity_array[index])
                        expected = relative * parent.intensity
                        passes = not (
                            expected > 0.0
                            and not height_within(
                                observed, expected, at_most=max_excess
                            )
                        )
                        if passes:
                            mirror.add(index)
                        recorded.append(
                            {
                                "index": int(index),
                                "line": labels[position]
                                if position < len(labels)
                                else None,
                                "relative": relative,
                                "observed": observed,
                                "parent_intensity": float(parent.intensity),
                                "parent_index": int(parent.index),
                                "passes": bool(passes),
                            }
                        )
        except Exception:  # noqa: BLE001
            REC.errors.append("_isotopologue_hits: " + traceback.format_exc())
        hits = original_hits(
            cluster,
            parent,
            mz_array,
            intensity_array,
            taken,
            ppm=ppm,
            purity=purity,
            min_relative=min_relative,
            max_excess=max_excess,
            resolution=resolution,
        )
        frame = REC.reagent_frame
        snr = None
        ids = None
        if frame is not None and len(frame) == len(mz_array):
            ids = frame["sample_peak_id"].astype(str).tolist()
            if "signal_to_noise" in frame.columns:
                snr = frame["signal_to_noise"].to_numpy()
        engine = {int(hit.index) for hit in hits}
        for line in recorded:
            line["peak"] = None if ids is None else ids[line["index"]]
            line["parent_peak"] = None if ids is None else ids[line["parent_index"]]
            line["snr"] = None if snr is None else _num(snr[line["index"]], 4)
            line["parent_snr"] = (
                None if snr is None else _num(snr[line["parent_index"]], 4)
            )
            line["engine"] = line["index"] in engine
            line["kind"] = REC.reagent_kind
            line["cluster"] = cluster.label
            line["max_excess"] = max_excess
            REC.reagent_lines.append(line)
        return hits

    def match_ion_ladders(ladders, mz, intensity, **kwargs):
        REC.reagent_kind = "ladder"
        result = original_ladders(ladders, mz, intensity, **kwargs)
        try:
            REC.quiet = True
            wide = original_ladders(
                ladders, mz, intensity, **{**kwargs, "max_rise": WIDE}
            )
        finally:
            REC.quiet = False
        frame = REC.reagent_frame
        ids = (
            frame["sample_peak_id"].astype(str).tolist()
            if frame is not None and len(frame) == len(mz)
            else None
        )

        def rungs(hits):
            return {
                hit.cluster.label: {
                    "peak": None if ids is None else ids[hit.index],
                    "ratio": (hit.ladder.get("below") or {}).get("ratio"),
                    "below": (hit.ladder.get("below") or {}).get("ion"),
                }
                for hit in hits[0]
                if hit.ladder is not None and not hit.is_isotopologue
            }

        REC.ladder_calls.append({"engine": rungs(result), "wide": rungs(wide)})
        REC.reagent_kind = None
        return result

    def match_reagent_clusters(*args, **kwargs):
        REC.reagent_kind = "cluster"
        try:
            return original_clusters(*args, **kwargs)
        finally:
            REC.reagent_kind = None

    def match_batch_species(*args, **kwargs):
        REC.reagent_kind = "batch"
        try:
            return original_batch(*args, **kwargs)
        finally:
            REC.reagent_kind = None

    def claim_reagent_peaks(peaks_df, *args, **kwargs):
        REC.reagent_frame = peaks_df
        return original_claim_reagents(peaks_df, *args, **kwargs)

    def claim_ladder_peaks(peaks_df, *args, **kwargs):
        REC.reagent_frame = peaks_df
        return original_claim_ladders(peaks_df, *args, **kwargs)

    def claim_batch_species(peaks_df, *args, **kwargs):
        REC.reagent_frame = peaks_df
        return original_claim_batch(peaks_df, *args, **kwargs)

    judging_loop.apply_tiering = apply_tiering
    tiering.envelope_neighbours = envelope_neighbours
    envelope_rules._predicted_line_for = _predicted_line_for
    reagents._isotopologue_hits = _isotopologue_hits
    reagent_pass.match_ion_ladders = match_ion_ladders
    reagent_pass.match_reagent_clusters = match_reagent_clusters
    reagent_pass.match_batch_species = match_batch_species
    model_readers.claim_reagent_peaks = claim_reagent_peaks
    prepasses.claim_ladder_peaks = claim_ladder_peaks
    prepasses.claim_batch_species = claim_batch_species


async def stored_ledger(run_id: str) -> list[dict]:
    """The run's committed rows as the run stored them: what is reconciled."""
    from sqlalchemy import text

    from mascope_backend.db import async_session

    async with async_session() as session:
        result = await session.execute(
            text(
                "select peak_assignment_id, sample_peak_id, sample_peak_mz, role, "
                "tier, assigned_formula, owner_peak_assignment_id, source, "
                "provenance from peak_assignment where peak_assignment_run_id = :run "
                "and role <> 'unassigned'"
            ),
            {"run": run_id},
        )
        rows = []
        for row in result.mappings():
            provenance = row["provenance"] or {}
            if isinstance(provenance, str):
                provenance = json.loads(provenance)
            reasons = provenance.get("tier_reasons") or []
            neighbour = next(
                (
                    reason
                    for reason in reasons
                    if isinstance(reason, dict)
                    and reason.get("rule") == "envelope_neighbour"
                ),
                None,
            )
            claim = provenance.get("envelope_claim")
            reagent = provenance.get("reagent") or {}
            rows.append(
                {
                    "id": row["peak_assignment_id"],
                    "peak": row["sample_peak_id"],
                    "mz": _num(row["sample_peak_mz"]),
                    "role": row["role"],
                    "tier": row["tier"],
                    "formula": row["assigned_formula"],
                    "owner": row["owner_peak_assignment_id"],
                    "source": row["source"],
                    "caps": sorted(
                        {
                            reason.get("rule")
                            for reason in reasons
                            if isinstance(reason, dict) and reason.get("caps")
                        }
                    ),
                    "neighbour": None
                    if neighbour is None
                    else {
                        "neighbour": neighbour.get("neighbour"),
                        "line": neighbour.get("line"),
                        "predicted_share": neighbour.get("predicted_share"),
                    },
                    "claim": None
                    if not isinstance(claim, dict)
                    else {
                        "carried_with": claim.get("carried_with"),
                        "line": claim.get("line"),
                        "predicted_share": claim.get("predicted_share"),
                        "observed_share": claim.get("observed_share"),
                        "displaced_tier": (claim.get("displaced") or {}).get("tier"),
                        "displaced_held_tier": (claim.get("displaced") or {}).get(
                            "held_tier"
                        ),
                        "displaced_formula": (claim.get("displaced") or {}).get(
                            "assigned_formula"
                        ),
                    },
                    "reagent_relative": reagent.get("predicted_relative"),
                    "reagent_ladder_ratio": (
                        (reagent.get("ladder") or {}).get("below") or {}
                    ).get("ratio"),
                    "reagent_reason": reagent.get("reason"),
                }
            )
        return rows


async def run_tolerance_record(run_id: str) -> dict | None:
    """The run's ``envelope_tolerance`` record, as its config stored it."""
    from sqlalchemy import text

    from mascope_backend.db import async_session

    async with async_session() as session:
        config = (
            await session.execute(
                text(
                    "select config from peak_assignment_run "
                    "where peak_assignment_run_id = :run"
                ),
                {"run": run_id},
            )
        ).scalar()
    if isinstance(config, str):
        config = json.loads(config)
    return (config or {}).get("envelope_tolerance")


async def peak_mz(run_id: str) -> dict[str, float]:
    """Every peak of the run's sample with its m/z, as the run read it."""
    from sqlalchemy import text

    from mascope_backend.db import async_session

    async with async_session() as session:
        result = await session.execute(
            text(
                "select sample_peak_id, sample_peak_mz from peak_assignment "
                "where peak_assignment_run_id = :run"
            ),
            {"run": run_id},
        )
        return {str(peak): _num(mz) for peak, mz in result}


async def reread(args) -> None:
    """Read each recorded run's stored ledger and tolerance record again."""
    import mascope_backend.db as db

    db.db_cfg.pool_size, db.db_cfg.max_overflow = 1, 2
    await db.configure_database_engine()
    for path in sorted(Path(args.out).glob("*.json")):
        record = json.loads(path.read_text())
        record["ledger"] = await stored_ledger(record["run_id"])
        record["tolerance_record"] = await run_tolerance_record(record["run_id"])
        record["peak_mz"] = await peak_mz(record["run_id"])
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(record, default=str))
        os.replace(tmp, path)


async def collect(args) -> None:
    import mascope_backend.db as db
    from mascope_backend.api.new.peak_assignments import service

    # Few connections: the dev Postgres is shared with every worker's runs.
    db.db_cfg.pool_size, db.db_cfg.max_overflow = 1, 2
    await db.configure_database_engine()
    install()
    state = json.loads(Path(args.state).read_text())
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    jobs = []
    for set_name, block in state["sets"].items():
        if args.sets and set_name not in args.sets:
            continue
        for key in sorted(block["samples"]):
            for item in block["samples"][key].get("items") or []:
                jobs.append((set_name, key, item["sample_item_id"]))
    for position, (set_name, key, sample) in enumerate(jobs):
        if position % args.parts != args.part:
            continue
        path = out / f"{set_name}.{sample}.json"
        if path.exists():
            continue
        REC.reset()
        started = time.perf_counter()
        result = await service.assign_sample_peaks(
            sample_item_id=sample,
            config=None,
            independent_transaction=True,
            user_id=None,
            process_id="mas1052",
        )
        run_id = (result.get("data") or {}).get("peak_assignment_run_id")
        record = {
            "set": set_name,
            "file_key": key,
            "sample": sample,
            "run_id": run_id,
            "status": result.get("status"),
            "seconds": round(time.perf_counter() - started, 1),
            "errors": REC.errors,
            "tolerance": REC.tolerance,
            "tiering_calls": REC.tiering_calls,
            "claim_children": REC.claim_children,
            "reagent_lines": REC.reagent_lines,
            "ladder_calls": REC.ladder_calls,
        }
        if result.get("status") == "success" and run_id:
            record["ledger"] = await stored_ledger(run_id)
            record["tolerance_record"] = await run_tolerance_record(run_id)
            record["peak_mz"] = await peak_mz(run_id)
        print(
            set_name,
            sample,
            record["status"],
            record["seconds"],
            "calls",
            len(REC.tiering_calls),
            "children",
            len(REC.claim_children),
            "reagent",
            len(REC.reagent_lines),
            "errors",
            len(REC.errors),
            flush=True,
        )
        if record["status"] == "success" and not REC.errors:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(record, default=str))
            os.replace(tmp, path)
        else:
            print(str(result.get("message"))[-1500:], REC.errors[:1], flush=True)


# --- analyse -----------------------------------------------------------------


def bin_of(ratio: float) -> str:
    """The bin a ratio falls in: above its lower edge, up to and including its
    upper edge, so a ratio of exactly 2.0 is in the bin today's 2.0 admits;
    the last bin is open."""
    at = bisect.bisect_left(BIN_EDGES, ratio) - 1
    at = max(at, 0)
    if at == len(BIN_EDGES) - 1:
        return f">{BIN_EDGES[-1]:g}"
    return f"{BIN_EDGES[at]:g}-{BIN_EDGES[at + 1]:g}"


BINS = [f"{BIN_EDGES[i]:g}-{BIN_EDGES[i + 1]:g}" for i in range(len(BIN_EDGES) - 1)] + [
    f">{BIN_EDGES[-1]:g}"
]

#: The bins the S/N table and the row list cover: up to and including 4x.
BINS_UP_TO_4 = BINS[: BIN_EDGES.index(4.0)]


def tolerance_of(record: dict | None):
    """The run's fitted tolerance, as the tiering pass was handed it."""
    from mascope_tools.composition.envelope_tolerance import EnvelopeTolerance

    if not record:
        return EnvelopeTolerance()
    return EnvelopeTolerance(
        snr_edges=tuple(record.get("snr_edges") or ()),
        lower=tuple(record.get("lower") or ()),
        centre=float(record.get("centre") or 0.0),
        floor=float(record.get("floor") or 0.05),
        detect_snr=record.get("detect_snr"),
    )


def reading(observed: float, expected: float, line_snr, parent_snr, tolerance) -> dict:
    """One line under today's test and the two candidates.

    :param observed: The peak's height over its anchor's.
    :param expected: The line's predicted share of its anchor.
    """
    from mascope_tools.composition.diagnostic_isotopologues import judge_ratio

    ratio = observed / expected if expected > 0 else math.inf
    parent = parent_snr if parent_snr and parent_snr > 0 else None
    expected_snr = parent * expected if parent is not None else math.nan
    lower, upper = tolerance.admitted([expected_snr])
    deviation = judge_ratio(
        observed,
        expected,
        tolerance=tolerance,
        parent_snr=parent_snr,
        line_snr=line_snr,
    ).deviation
    return {
        "ratio": ratio,
        "expected_snr": None if math.isnan(expected_snr) else expected_snr,
        "band": (float(lower[0]), float(upper[0])),
        "deviation": deviation,
        "b": ratio <= 2.0 * float(upper[0]),
        "a": {k: abs(deviation) <= k for k in WIDTHS},
    }


def fires(readings: list[dict], rule) -> bool:
    return any(rule(one) for one in readings)


RULES = {
    "a1": lambda one: one["a"][1.0],
    "a2": lambda one: one["a"][2.0],
    "a3": lambda one: one["a"][3.0],
    "b": lambda one: one["b"],
}


class Reference:
    """The reference's reading of a peak: its ledger of the same file."""

    def __init__(self, state_path: str, runs_dir: str):
        state = json.loads(Path(state_path).read_text())
        self.sample_of: dict[tuple[str, str], str] = {}
        for set_name, block in state["sets"].items():
            for key, entry in block["samples"].items():
                for item in entry.get("items") or []:
                    self.sample_of[(set_name, key)] = item["sample_item_id"]
        self.runs = Path(runs_dir)
        self.cache: dict[tuple[str, str], tuple[list[float], list[str]] | None] = {}

    def ledger(self, set_name: str, key: str):
        if (set_name, key) in self.cache:
            return self.cache[(set_name, key)]
        sample = self.sample_of.get((set_name, key))
        found = None
        if sample is not None:
            files = sorted(
                glob.glob(str(self.runs / set_name / sample / "*_ledger.csv"))
            )
            if files:
                rows = []
                with open(files[-1], newline="") as handle:
                    for row in csv.DictReader(handle):
                        try:
                            rows.append((float(row["mz"]), row.get("role") or ""))
                        except (TypeError, ValueError):
                            continue
                rows.sort()
                found = ([mz for mz, _ in rows], [role for _, role in rows])
        self.cache[(set_name, key)] = found
        return found

    def label(self, set_name: str, key: str, mz: float | None) -> str:
        """``compound`` (a compound of its own), ``line`` (an isotope line, a
        reagent or an artifact: not a compound of its own) or ``none``."""
        ledger = self.ledger(set_name, key)
        if ledger is None or mz is None:
            return "none"
        mzs, roles = ledger
        at = bisect.bisect_left(mzs, mz)
        best = None
        for index in (at - 1, at):
            if 0 <= index < len(mzs):
                ppm = abs(mzs[index] - mz) / mz * 1e6
                if ppm <= JOIN_PPM and (best is None or ppm < best[0]):
                    best = (ppm, roles[index])
        if best is None:
            return "unmatched"
        role = best[1]
        if role == "M0":
            return "compound"
        if role in ("iso_child", "reagent", "artifact"):
            return "line"
        return "none"


def _empty_bins():
    return {
        name: {
            "fired": 0,
            "missed": 0,
            "fired_labels": Counter(),
            "missed_labels": Counter(),
            "fired_owner_tier": Counter(),
        }
        for name in BINS
    }


def _flip_block():
    return {
        rule: {"lost": 0, "gained": 0, "lost_lower_end": 0, "effects": Counter()}
        for rule in RULES
    }


def analyse(args) -> None:
    from mascope_tools.composition import reagents
    from mascope_tools.composition.envelope_tolerance import EnvelopeTolerance

    reference = Reference(args.reference_state, args.reference_runs)
    runs = sorted(
        (json.loads(path.read_text()) for path in Path(args.out).glob("*.json")),
        key=lambda run: (run["set"], run["file_key"]),
    )
    state = json.loads(Path(args.state).read_text())
    expected_runs = Counter(
        set_name
        for set_name, block in state["sets"].items()
        for entry in block["samples"].values()
        for _ in entry.get("items") or []
    )
    sets = [name for name in INSTRUMENT if name in expected_runs]
    readers = ("envelope_neighbour", "envelope_claim", "reagent_isotopologue")
    bins = {reader: {name: _empty_bins() for name in sets} for reader in readers}
    flips = {reader: {name: _flip_block() for name in sets} for reader in readers}
    recon = {
        reader: {name: Counter() for name in sets} for reader in (*readers, "tolerance")
    }
    unreconciled: list[dict] = []
    rows_out = {reader: [] for reader in readers}
    ladder = {name: {"rungs": [], "engine": 0, "wide_only": 0} for name in sets}
    tolerances = {name: Counter() for name in sets}
    joined = {name: Counter() for name in sets}
    owner_labels = {cls: defaultdict(Counter) for cls in ("orbitrap", "tof")}
    runs_read = Counter()

    for ordinal, run in enumerate(runs):
        set_name, key = run["set"], run["file_key"]
        runs_read[set_name] += 1
        tolerance = tolerance_of(run.get("tolerance"))
        # The tolerance the tiering pass was handed is the one the run's
        # record says it scored at.
        recon["tolerance"][set_name]["runs"] += 1
        if EnvelopeTolerance.from_record(run.get("tolerance_record")) != tolerance:
            recon["tolerance"][set_name]["differing"] += 1
            unreconciled.append(
                {
                    "reader": "tolerance",
                    "set": set_name,
                    "run": ordinal,
                    "why": "handed tolerance differs from the run's record",
                }
            )
        upper = float(tolerance.admitted([math.nan])[1][0])
        tolerances[set_name][
            "curve"
            if tolerance.snr_edges
            else ("centre" if tolerance.centre else "default")
        ] += 1
        ledger = run.get("ledger") or []
        for mz in (run.get("peak_mz") or {}).values():
            joined[set_name]["peaks"] += 1
            joined[set_name]["joined"] += (
                reference.label(set_name, key, mz) != "unmatched"
            )
        by_peak = defaultdict(list)
        for row in ledger:
            by_peak[str(row["peak"])].append(row)

        def label(mz):
            return reference.label(set_name, key, mz)

        # The envelope-neighbour rule. In-process: the replay at today's
        # factor is the engine's own answer, call by call.
        calls = run.get("tiering_calls") or []
        for call in calls:
            recon["envelope_neighbour"][set_name]["calls"] += 1
            if call["replay"] != call["engine"]:
                recon["envelope_neighbour"][set_name]["calls_differing"] += 1
                unreconciled.append(
                    {
                        "reader": "envelope_neighbour",
                        "set": set_name,
                        "run": ordinal,
                        "why": "replay differs from the engine's answer in a call",
                    }
                )
        # Each row as the last round that asked it read it: a row a claim
        # took is read in the round it was claimed, as the monoisotopic row
        # it was (the claim's displaced reading).
        last: dict[str, tuple[dict, dict]] = {}
        for call in calls:
            for row in call["rows"]:
                last[row["peak"]] = (row, call)
        # The record: the last round's rows carrying the reason, and the
        # claimed rows, must be rows the replay finds firing.
        recorded_reason = {
            str(row["peak"])
            for row in ledger
            if row["role"] == "M0" and row.get("neighbour")
        }
        recorded_claimed = {
            str(row["peak"])
            for row in ledger
            if row.get("claim") and not row["claim"].get("carried_with")
        }
        final = calls[-1] if calls else None
        final_fired = (
            {row["peak"] for row in final["rows"] if row["id"] in final["engine"]}
            if final
            else set()
        )
        ever_fired = {
            row["peak"]
            for call in calls
            for row in call["rows"]
            if row["id"] in call["engine"]
        }
        block = recon["envelope_neighbour"][set_name]
        block["recorded_reason"] += len(recorded_reason)
        block["recorded_reason_matched"] += len(recorded_reason & final_fired)
        block["replay_final_not_recorded"] += len(final_fired - recorded_reason)
        block["recorded_claimed"] += len(recorded_claimed)
        block["recorded_claimed_matched"] += len(recorded_claimed & ever_fired)
        for peak in sorted(recorded_reason ^ final_fired):
            unreconciled.append(
                {
                    "reader": "envelope_neighbour",
                    "set": set_name,
                    "run": ordinal,
                    "why": "recorded reason not replayed"
                    if peak in recorded_reason
                    else "replayed, no reason recorded",
                }
            )
        for peak in sorted(recorded_claimed - ever_fired):
            unreconciled.append(
                {
                    "reader": "envelope_neighbour",
                    "set": set_name,
                    "run": ordinal,
                    "why": "recorded claim not replayed",
                }
            )
        for peak, (row, call) in last.items():
            today = row["id"] in call["engine"]
            readings = []
            for pair in row["pairs"]:
                one = reading(
                    row["intensity"] / pair["owner_intensity"],
                    pair["share"],
                    row["snr"],
                    pair["owner_snr"],
                    tolerance,
                )
                one["owner_tier"] = pair["owner_tier"]
                one["owner_formula"] = pair["owner_formula"]
                readings.append(one)
            if not readings:
                continue
            nearest = min(readings, key=lambda one: one["ratio"])
            chosen = (
                next(one for one in readings if one["ratio"] <= 2.0)
                if today
                else nearest
            )
            # A fired row is binned by the pair the engine read, a missed row
            # by its nearest pair: the same unrounded ratio the row list
            # reports, so the counts, the S/N table and the list agree.
            name = bin_of(chosen["ratio"])
            tag = label(row["mz"])
            cell = bins["envelope_neighbour"][set_name][name]
            cell["fired" if today else "missed"] += 1
            cell["fired_labels" if today else "missed_labels"][tag] += 1
            if today:
                cell["fired_owner_tier"][chosen["owner_tier"]] += 1
                owner_labels[INSTRUMENT[set_name]][chosen["owner_tier"]][tag] += 1
            stored = by_peak.get(peak) or []
            claimed = next(
                (
                    r
                    for r in stored
                    if r.get("claim") and not r["claim"].get("carried_with")
                ),
                None,
            )
            m0 = next((r for r in stored if r["role"] == "M0"), None)
            for rule_name, rule in RULES.items():
                new = fires(readings, rule)
                if new == today:
                    continue
                flip = flips["envelope_neighbour"][set_name][rule_name]
                if today:
                    flip["lost"] += 1
                    if rule_name.startswith("a") and all(
                        one["deviation"] < 0 for one in readings if one["ratio"] <= 2.0
                    ):
                        flip["lost_lower_end"] += 1
                    if claimed is not None:
                        flip["effects"][
                            f"claim lost, evidence {claimed['claim'].get('displaced_tier')}"
                        ] += 1
                    elif m0 is not None:
                        others = [c for c in m0["caps"] if c != "envelope_neighbour"]
                        flip["effects"][
                            "cap lost, still capped by another rule"
                            if others
                            else "cap lost, no other cap"
                        ] += 1
                    else:
                        flip["effects"]["cap lost, row not in the stored ledger"] += 1
                else:
                    flip["gained"] += 1
                    # A row capped under an assigned owner is one a claim may
                    # then read as that owner's line, in the next round.
                    owner = next(one for one in readings if rule(one))["owner_tier"]
                    flip["effects"][
                        f"cap gained on a {m0['tier'] if m0 else row['tier']} row, "
                        f"owner {owner}"
                    ] += 1
            if chosen["ratio"] <= 4.0 or today:
                rows_out["envelope_neighbour"].append(
                    {
                        "set": set_name,
                        "run": ordinal,
                        "mz": row["mz"],
                        "formula": row["formula"],
                        "fires": today,
                        "ratio": _num(chosen["ratio"], 4),
                        "bin": name,
                        "expected_snr": _num(chosen["expected_snr"], 2),
                        "band": [_num(v, 4) for v in chosen["band"]],
                        "deviation": _num(chosen["deviation"], 3),
                        "owner_tier": chosen["owner_tier"],
                        "owner": chosen["owner_formula"],
                        "label": tag,
                    }
                )

        # The envelope claims' own isotopologues.
        children: dict[tuple[str, str], dict] = {}
        for child in run.get("claim_children") or []:
            children[(child["owner"], child["peak"])] = child
        carried_recorded = {
            str(row["peak"])
            for row in ledger
            if row.get("claim") and row["claim"].get("carried_with")
        }
        carried_replayed = set()
        for child in children.values():
            block = recon["envelope_claim"][set_name]
            block["children"] += 1
            readings = [
                reading(
                    child["intensity"] / child["owner_intensity"]
                    if child["owner_intensity"] > 0
                    else math.inf,
                    line["share"],
                    child["snr"],
                    child["owner_snr"],
                    tolerance,
                )
                for line in child["lines"]
            ]
            passing = [
                (abs(child["mz"] - line["line_mz"]), line["line"])
                for line, one in zip(child["lines"], readings)
                if one["ratio"] <= 2.0
            ]
            replay = min(passing)[1] if passing else None
            if replay != child["engine"]:
                block["differing"] += 1
                unreconciled.append(
                    {
                        "reader": "envelope_claim",
                        "set": set_name,
                        "run": ordinal,
                        "why": "replay differs from the engine's line",
                    }
                )
            today = child["engine"] is not None
            if today:
                carried_replayed.add(child["peak"])
            if not readings:
                block["no_line_in_window"] += 1
                continue
            nearest = min(readings, key=lambda one: one["ratio"])
            name = bin_of(nearest["ratio"])
            tag = label(child["mz"])
            cell = bins["envelope_claim"][set_name][name]
            cell["fired" if today else "missed"] += 1
            cell["fired_labels" if today else "missed_labels"][tag] += 1
            for rule_name, rule in RULES.items():
                new = fires(readings, rule)
                if new == today:
                    continue
                flip = flips["envelope_claim"][set_name][rule_name]
                if today:
                    flip["lost"] += 1
                    if rule_name.startswith("a") and all(
                        one["deviation"] < 0 for one in readings if one["ratio"] <= 2.0
                    ):
                        flip["lost_lower_end"] += 1
                    flip["effects"]["carried with the claim -> leaves the ledger"] += 1
                else:
                    flip["gained"] += 1
                    flip["effects"]["leaves the ledger -> carried with the claim"] += 1
            rows_out["envelope_claim"].append(
                {
                    "set": set_name,
                    "run": ordinal,
                    "mz": child["mz"],
                    "formula": child["formula"],
                    "owner": child["owner_formula"],
                    "fires": today,
                    "ratio": _num(nearest["ratio"], 4),
                    "bin": name,
                    "expected_snr": _num(nearest["expected_snr"], 2),
                    "band": [_num(v, 4) for v in nearest["band"]],
                    "deviation": _num(nearest["deviation"], 3),
                    "label": tag,
                }
            )
        block = recon["envelope_claim"][set_name]
        block["recorded_carried"] += len(carried_recorded)
        block["recorded_carried_matched"] += len(carried_recorded & carried_replayed)
        for peak in sorted(carried_recorded - carried_replayed):
            unreconciled.append(
                {
                    "reader": "envelope_claim",
                    "set": set_name,
                    "run": ordinal,
                    "why": "recorded carried line not replayed",
                }
            )

        # The reagent pre-pass's isotopologue claim (the clusters' lines and
        # the ladder rungs' lines; a batch's source ions apart).
        recorded_reagent = {
            str(row["peak"])
            for row in ledger
            if row.get("reagent_relative") is not None and row["role"] != "M0"
        }
        claimed_reagent = set()
        block = recon["reagent_isotopologue"][set_name]
        seen_lines: dict[tuple, dict] = {}
        for line in run.get("reagent_lines") or []:
            if line["kind"] not in ("cluster", "ladder"):
                block[f"kind_{line['kind']}"] += 1
                continue
            if str(line["peak"]) not in (run.get("peak_mz") or {}):
                # A claim the run made on another sample's peaks (a reading
                # of its neighbours' axis), not on its own.
                block["other_sample"] += 1
                continue
            if line["passes"] != line["engine"]:
                block["differing"] += 1
                unreconciled.append(
                    {
                        "reader": "reagent_isotopologue",
                        "set": set_name,
                        "run": ordinal,
                        "why": "replay differs from the engine's claim",
                    }
                )
            seen_lines[(line["cluster"], line["line"], line["peak"])] = line
        for line in seen_lines.values():
            block["lines"] += 1
            today = line["engine"]
            if today:
                claimed_reagent.add(line["peak"])
            parent = line["parent_intensity"]
            one = reading(
                line["observed"] / parent if parent > 0 else math.inf,
                line["relative"],
                line["snr"],
                line["parent_snr"],
                tolerance,
            )
            name = bin_of(one["ratio"])
            peak_mz = (run.get("peak_mz") or {}).get(str(line["peak"]))
            tag = label(peak_mz) if peak_mz is not None else "none"
            cell = bins["reagent_isotopologue"][set_name][name]
            cell["fired" if today else "missed"] += 1
            cell["fired_labels" if today else "missed_labels"][tag] += 1
            for rule_name, rule in RULES.items():
                new = rule(one)
                if new == today:
                    continue
                flip = flips["reagent_isotopologue"][set_name][rule_name]
                if today:
                    flip["lost"] += 1
                    if rule_name.startswith("a") and one["deviation"] < 0:
                        flip["lost_lower_end"] += 1
                    flip["effects"]["claim lost, peak left for the stages"] += 1
                else:
                    flip["gained"] += 1
                    held = [
                        r
                        for r in by_peak.get(str(line["peak"]), [])
                        if r["role"] == "M0"
                    ]
                    flip["effects"][
                        f"claim gained over a {held[0]['tier']} row"
                        if held
                        else "claim gained, peak holds no committed row"
                    ] += 1
            if one["ratio"] <= 4.0 or today:
                rows_out["reagent_isotopologue"].append(
                    {
                        "set": set_name,
                        "run": ordinal,
                        "mz": peak_mz,
                        "cluster": line["cluster"],
                        "line": line["line"],
                        "fires": today,
                        "ratio": _num(one["ratio"], 4),
                        "bin": name,
                        "expected_snr": _num(one["expected_snr"], 2),
                        "band": [_num(v, 4) for v in one["band"]],
                        "deviation": _num(one["deviation"], 3),
                        "label": tag,
                    }
                )
        block["recorded"] += len(recorded_reagent)
        block["recorded_matched"] += len(recorded_reagent & claimed_reagent)
        block["claimed_not_recorded"] += len(claimed_reagent - recorded_reagent)
        for peak in sorted(recorded_reagent ^ claimed_reagent):
            unreconciled.append(
                {
                    "reader": "reagent_isotopologue",
                    "set": set_name,
                    "run": ordinal,
                    "why": "recorded claim not replayed"
                    if peak in recorded_reagent
                    else "replayed claim not in the stored ledger",
                }
            )

        # The ladder's rise limit: each rung's height over the rung below.
        for call in run.get("ladder_calls") or []:
            for rung_label, rung in call["wide"].items():
                if rung.get("ratio") is None:
                    continue
                ladder[set_name]["rungs"].append(
                    {
                        "ratio": rung["ratio"],
                        "engine": rung_label in call["engine"],
                        "upper": upper,
                    }
                )
            ladder[set_name]["engine"] += len(call["engine"])
            ladder[set_name]["wide_only"] += len(
                set(call["wide"]) - set(call["engine"])
            )

    # A reader whose replay does not reconcile on a set is not measured there.
    measured = {
        reader: {
            name: runs_read[name] == expected_runs[name]
            and not any(
                item["reader"] == reader and item["set"] == name
                for item in unreconciled
            )
            for name in sets
        }
        for reader in readers
    }

    def plain(value):
        if isinstance(value, Counter):
            return dict(sorted(value.items()))
        if isinstance(value, dict):
            return {k: plain(v) for k, v in value.items()}
        if isinstance(value, list):
            return [plain(v) for v in value]
        return value

    ladder_out = {}
    for name, block in ladder.items():
        ratios = [r["ratio"] for r in block["rungs"]]
        ladder_out[name] = {
            "rungs_wide": len(ratios),
            "rungs_engine": block["engine"],
            "wide_only": block["wide_only"],
            "bins": dict(Counter(bin_of(r) for r in ratios)),
            "between_2_and_3": sum(2.0 < r <= 3.0 for r in ratios),
            "just_over_3": sum(3.0 < r <= 4.0 for r in ratios),
            "over_4": sum(r > 4.0 for r in ratios),
            # Following candidate (b): the rise limit becomes 2 x the top of
            # the run's band; these rungs, claimed today, would be held.
            "follow_b_lost": sum(
                r["engine"] and r["ratio"] > 2.0 * r["upper"] for r in block["rungs"]
            ),
        }
    fragment_profiles = {
        profile: len(reagents.fragment_ladders(profile))
        for profile in ("BR", "UR", "NO3")
    }
    metrics = {
        "measurement": "MAS-1052 height factors",
        "build": args.build,
        "reference_pin": args.pin,
        "bin_edges": list(BIN_EDGES),
        "widths": list(WIDTHS),
        "join_ppm": JOIN_PPM,
        "runs": {
            name: {"read": runs_read[name], "expected": expected_runs[name]}
            for name in sets
        },
        "tolerance_forms": plain(tolerances),
        "reference_join": plain(joined),
        "neighbour_fired_by_owner_tier": plain(
            {cls: dict(tiers) for cls, tiers in owner_labels.items()}
        ),
        "measured": measured,
        "reconciliation": plain(recon),
        "unreconciled": unreconciled,
        "bins": plain(bins),
        "flips": plain(flips),
        "ladder": ladder_out,
        "fragment_ladders_by_profile": fragment_profiles,
        "rows": rows_out,
    }
    Path(args.markdown).write_text(markdown(metrics, sets))
    Path(args.rows).write_text(rows_tsv(rows_out))
    metrics["rows"] = {reader: len(rows) for reader, rows in rows_out.items()}
    Path(args.metrics).write_text(json.dumps(metrics, indent=1, sort_keys=True) + "\n")


#: The row list's columns: every row a reader fired on, and every row it
#: missed up to 4x, with the line's expected signal-to-noise and the run's
#: fitted band there (multiples of the predicted share).
ROW_COLUMNS = (
    "reader",
    "set",
    "run",
    "mz",
    "formula",
    "of",
    "fires",
    "ratio",
    "bin",
    "expected_snr",
    "band_lower",
    "band_upper",
    "deviation",
    "owner_tier",
    "label",
)


def rows_tsv(rows_out: dict[str, list[dict]]) -> str:
    """The row list, one tab-separated line per row."""
    lines = ["\t".join(ROW_COLUMNS)]
    for reader, rows in rows_out.items():
        for row in sorted(rows, key=lambda r: (r["set"], r["run"], r["mz"] or 0.0)):
            values = {
                **row,
                "reader": reader,
                "formula": row.get("formula") or row.get("line") or "",
                "of": row.get("owner") or row.get("cluster") or "",
                "band_lower": row["band"][0],
                "band_upper": row["band"][1],
            }
            lines.append(
                "\t".join(
                    "" if values.get(column) is None else str(values.get(column))
                    for column in ROW_COLUMNS
                )
            )
    return "\n".join(lines) + "\n"


def _labels(counter: Counter) -> str:
    """Compound / line / no label, as one cell."""
    if not sum(counter.values()):
        return "-"
    none = counter.get("none", 0) + counter.get("unmatched", 0)
    return f"{counter.get('compound', 0)} / {counter.get('line', 0)} / {none}"


RULE_NAMES = {
    "a1": "(a) 1 width",
    "a2": "(a) 2 widths",
    "a3": "(a) 3 widths",
    "b": "(b) 2 x upper",
}

READER_NAMES = {
    "envelope_neighbour": "Envelope-neighbour rule (`ENVELOPE_HEIGHT_TOLERANCE` 2.0)",
    "envelope_claim": "Envelope claims: the claimed row's own lines (2.0)",
    "reagent_isotopologue": (
        "Reagent pre-pass: isotopologue claim (`DEFAULT_ISOTOPOLOGUE_MAX_EXCESS` 3.0)"
    ),
}


def markdown(metrics: dict, sets: list[str]) -> str:
    """The tables, as the PR body, the plan log and the issue carry them."""
    classes = ("orbitrap", "tof")
    out = [
        f"Runs of develop at `{metrics['build']}` on every bench set (control "
        f"arm, engine defaults); reference peaky `{metrics['reference_pin']}`. "
        "Runs read: "
        + ", ".join(
            f"{name} {metrics['runs'][name]['read']}/{metrics['runs'][name]['expected']}"
            for name in sets
        )
        + ".",
        "",
        "#### Reconciliation (task 5)",
        "",
        "| set | neighbour: calls replayed = engine | reason rows recorded / replayed "
        "| claimed rows recorded / replayed | claim lines replayed = engine "
        "| carried lines recorded / replayed | reagent lines replayed = engine "
        "| reagent lines recorded / replayed | tolerance = record | measured |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name in sets:
        rec = metrics["reconciliation"]
        n = rec["envelope_neighbour"][name]
        c = rec["envelope_claim"][name]
        r = rec["reagent_isotopologue"][name]
        t = rec["tolerance"][name]
        measured = ", ".join(
            reader.split("_")[-1]
            for reader, by_set in metrics["measured"].items()
            if by_set[name]
        )
        out.append(
            f"| {name} | {n.get('calls', 0) - n.get('calls_differing', 0)}/{n.get('calls', 0)} "
            f"| {n.get('recorded_reason', 0)} / {n.get('recorded_reason_matched', 0)} "
            f"| {n.get('recorded_claimed', 0)} / {n.get('recorded_claimed_matched', 0)} "
            f"| {c.get('children', 0) - c.get('differing', 0)}/{c.get('children', 0)} "
            f"| {c.get('recorded_carried', 0)} / {c.get('recorded_carried_matched', 0)} "
            f"| {r.get('lines', 0) - r.get('differing', 0)}/{r.get('lines', 0)} "
            f"| {r.get('recorded', 0)} / {r.get('recorded_matched', 0)} "
            f"| {t.get('runs', 0) - t.get('differing', 0)}/{t.get('runs', 0)} "
            f"| {measured or 'none'} |"
        )
    out.append("")
    join = metrics["reference_join"]
    out.append(
        "Reference join: "
        + ", ".join(
            f"{name} {join[name].get('joined', 0)}/{join[name].get('peaks', 0)} peaks"
            for name in sets
        )
        + f" within {metrics['join_ppm']:g} ppm."
    )
    out.append("")
    for reader, title in READER_NAMES.items():
        out.append(f"#### {title}")
        out.append("")
        out.append(
            "Rows by observed / predicted height (a bin holds the ratios above "
            "its lower edge, up to and including its upper edge), fired / "
            "missed today, per set."
        )
        out.append("")
        out.append("| bin | " + " | ".join(sets) + " | all |")
        out.append("|---|" + "---|" * (len(sets) + 1))
        totals = Counter()
        for name in BINS:
            cells = []
            f_all = m_all = 0
            for set_name in sets:
                cell = metrics["bins"][reader][set_name][name]
                f_all += cell["fired"]
                m_all += cell["missed"]
                totals[(set_name, "f")] += cell["fired"]
                totals[(set_name, "m")] += cell["missed"]
                cells.append(f"{cell['fired']} / {cell['missed']}")
            if f_all or m_all:
                out.append(
                    f"| {name} | " + " | ".join(cells) + f" | {f_all} / {m_all} |"
                )
        out.append(
            "| **total** | "
            + " | ".join(f"{totals[(s, 'f')]} / {totals[(s, 'm')]}" for s in sets)
            + f" | {sum(totals[(s, 'f')] for s in sets)} / "
            f"{sum(totals[(s, 'm')] for s in sets)} |"
        )
        out.append("")
        out.append(
            "The line's expected signal-to-noise and the run's fitted band at it "
            "(multiples of the predicted share), medians over the rows of each "
            "bin up to 4x, all sets; n/a where the anchor has no noise estimate."
        )
        out.append("")
        out.append(
            "| bin | rows | expected S/N | band lower | band upper | known S/N |"
        )
        out.append("|---|---|---|---|---|---|")
        # Each row carries the bin the counts table put it in (binned on the
        # unrounded ratio), so this table's rows are that table's fired plus
        # missed, bin for bin.
        by_bin = defaultdict(list)
        for row in metrics["rows"][reader]:
            if row["bin"] in BINS_UP_TO_4:
                by_bin[row["bin"]].append(row)
        for name in BINS:
            rows = by_bin.get(name)
            if not rows:
                continue
            snrs = [r["expected_snr"] for r in rows if r["expected_snr"] is not None]
            out.append(
                f"| {name} | {len(rows)} | "
                + (f"{_median(snrs):.0f}" if snrs else "n/a")
                + f" | {_median([r['band'][0] for r in rows]):.2f}"
                f" | {_median([r['band'][1] for r in rows]):.2f} | {len(snrs)} |"
            )
        out.append("")
        out.append(
            "The reference's reading of the same peak, per bin: compound of its "
            "own / isotope line, reagent or artifact / no label (unexplained). "
            "Agreement with the reference is a reading, not a target (decision 27)."
        )
        out.append("")
        header = "| bin | " + " | ".join(
            f"{cls} fired | {cls} missed" for cls in classes
        )
        if reader == "envelope_neighbour":
            header += " | fired, owner assigned / candidate"
        out.append(header + " |")
        out.append(
            "|---|" + "---|" * (2 * len(classes) + (reader == "envelope_neighbour"))
        )
        for name in BINS:
            parts = []
            owners = Counter()
            for cls in classes:
                fired, missed = Counter(), Counter()
                for set_name in sets:
                    if INSTRUMENT[set_name] != cls:
                        continue
                    cell = metrics["bins"][reader][set_name][name]
                    fired.update(cell["fired_labels"])
                    missed.update(cell["missed_labels"])
                    owners.update(cell.get("fired_owner_tier") or {})
                parts += [_labels(fired), _labels(missed)]
            if all(part == "-" for part in parts):
                continue
            row = f"| {name} | " + " | ".join(parts)
            if reader == "envelope_neighbour":
                row += f" | {owners.get('assigned', 0)} / {owners.get('candidate', 0)}"
            out.append(row + " |")
        out.append("")
        if reader == "envelope_neighbour":
            out.append(
                "Fired rows by the owner's tier (read under the mass gate's "
                "ceiling, as the rule reads it): compound / line / no label."
            )
            out.append("")
            out.append("| owner tier | orbitrap | tof |")
            out.append("|---|---|---|")
            tiers = metrics["neighbour_fired_by_owner_tier"]
            for tier in ("assigned", "candidate"):
                out.append(
                    f"| {tier} | "
                    + " | ".join(
                        _labels(Counter(tiers[cls].get(tier) or {})) for cls in classes
                    )
                    + " |"
                )
            out.append("")
        out.append(
            "Flips against today's rule, first order: lost (fires today, would "
            "not; for (a), how many of those only for the band's lower end) / "
            "gained."
        )
        out.append("")
        out.append("| rule | " + " | ".join(sets) + " | orbitrap | tof |")
        out.append("|---|" + "---|" * (len(sets) + 2))
        for rule in RULES:
            cells = []
            by_class = {cls: Counter() for cls in classes}
            for set_name in sets:
                flip = metrics["flips"][reader][set_name][rule]
                by_class[INSTRUMENT[set_name]].update(
                    {k: flip[k] for k in ("lost", "gained", "lost_lower_end")}
                )
                cells.append(_flip_cell(rule, flip))
            cells += [_flip_cell(rule, by_class[cls]) for cls in classes]
            out.append(f"| {RULE_NAMES[rule]} | " + " | ".join(cells) + " |")
        out.append("")
        out.append("What each flip does to the row (all sets):")
        out.append("")
        out.append("| rule | " + " | ".join(classes) + " |")
        out.append("|---|" + "---|" * len(classes))
        for rule in RULES:
            cells = []
            for cls in classes:
                effects = Counter()
                for set_name in sets:
                    if INSTRUMENT[set_name] == cls:
                        effects.update(
                            metrics["flips"][reader][set_name][rule]["effects"]
                        )
                cells.append(
                    "; ".join(f"{k}: {v}" for k, v in sorted(effects.items())) or "-"
                )
            out.append(f"| {RULE_NAMES[rule]} | " + " | ".join(cells) + " |")
        out.append("")
    out.append("#### The ladder's rise limit and the fragment limit (3.0, reused)")
    out.append("")
    out.append(
        "A claimed rung's height over the rung below it, read with the limit "
        "lifted (`max_rise` wide); claimed today / claimed only with it lifted."
    )
    out.append("")
    out.append(
        "| set | rungs claimed today | more with the limit lifted | <=2x | 2x-3x | "
        "3x-4x | >4x | lost if it follows (b) |"
    )
    out.append("|---|---|---|---|---|---|---|---|")
    for name in sets:
        block = metrics["ladder"][name]
        under_2 = (
            block["rungs_wide"]
            - block["between_2_and_3"]
            - block["just_over_3"]
            - block["over_4"]
        )
        out.append(
            f"| {name} | {block['rungs_engine']} | {block['wide_only']} | {under_2} "
            f"| {block['between_2_and_3']} | {block['just_over_3']} | {block['over_4']} "
            f"| {block['follow_b_lost']} |"
        )
    out.append("")
    out.append(
        "Fragment ladders per profile: "
        + ", ".join(
            f"{profile} {count}"
            for profile, count in metrics["fragment_ladders_by_profile"].items()
        )
        + "."
    )
    return "\n".join(out) + "\n"


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def _flip_cell(rule: str, flip) -> str:
    lower = (
        f" ({flip['lost_lower_end']} low)"
        if rule.startswith("a") and flip.get("lost_lower_end")
        else ""
    )
    return f"-{flip['lost']}{lower} / +{flip['gained']}"


# --- main --------------------------------------------------------------------


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("collect", help="run the engine with the readers recorded")
    one.add_argument("--state", required=True, help="the bench home's state.json")
    one.add_argument("--out", required=True, help="where each run's record goes")
    one.add_argument("--sets", nargs="*", default=None)
    one.add_argument("--part", type=int, default=0)
    one.add_argument("--parts", type=int, default=1)
    again = sub.add_parser(
        "ledger", help="read the recorded runs' stored ledgers again"
    )
    again.add_argument("--out", required=True)
    two = sub.add_parser("analyse", help="reconcile, bin, label and count flips")
    two.add_argument("--out", required=True, help="what collect wrote")
    two.add_argument("--state", required=True, help="the bench home's state.json")
    two.add_argument("--reference-state", required=True)
    two.add_argument("--reference-runs", required=True)
    two.add_argument("--build", required=True, help="the commit the runs were made at")
    two.add_argument("--pin", required=True, help="the reference's pin")
    two.add_argument("--metrics", required=True)
    two.add_argument("--markdown", required=True)
    two.add_argument("--rows", required=True, help="the row list (TSV)")
    args = parser.parse_args(argv)
    if args.command == "collect":
        asyncio.run(collect(args))
    elif args.command == "ledger":
        asyncio.run(reread(args))
    else:
        analyse(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
