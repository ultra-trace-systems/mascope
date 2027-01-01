"""Re-score a bench's committed rows three ways (MAS-1888).

For every sample of an assignment bench, this reads the in-app engine's
newest completed control run and each decoy arm's newest run of that control,
and every committed row of them (a monoisotopic row, ``role = 'M0'``, with a
formula). It reads each row's lines again and scores them the three ways of
``fit_three_ways``, beside the fit the run stored.

**Why read the lines again.** A run stores a row's fit, its own line's mass
error and height, and its isotope lines that matched, but not the frame its
fit was scored on: an absent line, each line's predicted share and its
signal-to-noise are not in the database. The frame is rebuilt by the
engine's own chain outside a run, ``seeded_scoring.score_seeds``: the row's
formula and mechanism as a seed, the lines predicted at the file's resolving
power, matched against the sample's stored peaks and gated as Stage A gates
them, at the measurement model the run recorded
(``model_readers.recorded_model`` with the run's config). A decoy row is read
on its arm's moved axis (``mascope_match.shifted_mz_axis`` with the arm the
run recorded), at the control's model the arm ran at. The shipped score of
that frame is compared with the stored fit (``stored``, ``rescored``): they
agree to :data:`STORED_ROUNDING`, the four decimals a control run's re-score
stores, where the row was scored on the frame read here. A row whose two
differ further was scored on another frame in its run (a list ion read
without the lines on claimed peaks, say). A row whose lines could not be read
again (``read`` false) scores 0 in every column. ``fit_report.py`` counts both
apart, and leaves the unread rows out of its readings.

**Confirmation.** A row is confirmed where the reference engine's newest
published run of the sample holds a monoisotopic row on the same peak with
the same neutral formula (``confirmed_by = "reference"``). None of the
bench's sets names an authors' list today; ``--truth SET=FILE`` reads one (a
JSON list of neutral formulas) where a set has one.

Run it against a bench's env with the dev stack up, read-only, from the
runtime home that holds the bench::

    MASCOPE_PATH=<runtime home> MASCOPE_ENV=<env> uv run python tooling/score_eval/fit_rows.py \\
        --state <bench home>/state.json --out rows.parquet \\
        [--card <bench home>/cards/<ref>/<stamp>]

``--card`` takes the runs a card made (those made between its ``started``
and ``finished``); without it each sample's newest runs are read. A card that
reused another's made no run: give the folder of the card it reuses. Where no
run is found the reader says so, writes nothing and exits 2.

The table holds formulas, set letters, arms and numbers: no sample, file or
run names. ``fit_report.py`` turns it into the report.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd


sys.path.insert(0, str(Path(__file__).resolve().parent))

import fit_three_ways as ftw  # noqa: E402


IN_APP = "mascope"
COMPLETED = "completed"
ROLE_M0 = "M0"
CONTROL = "control"

#: How far a stored fit may sit from the one its lines give: a run that took
#: its v2 model re-scores its rows and stores each fit to four decimals
#: (``judging_loop.rescore_rows``), and a decoy arm's run, which re-scores
#: nothing, stores it whole.
STORED_ROUNDING = 1e-4


def ion_frames(
    scored: pd.DataFrame, model
) -> dict[str, tuple[ftw.LineTerms | None, dict]]:
    """Each ion of a scored frame read to its lines, as the engine's fit reads
    them (``fit_scoring.score_frame_at``, ``match_score_v2.ion_scores_v2``):
    its rows most abundant first, the shares over the top one, a satellite's
    line absent, each line's error from the model's centre, its width the
    model's widened by ``PRED_SIGMA_PPM``.

    :param scored: A gated, scored frame (``score_seeds``' fourth answer).
    :param model: The measurement model it was scored at.
    :return: Ion id -> (its lines, counts of them: ``n_lines``, ``n_matched``,
        the peak its anchor sits on as ``anchor_peak``).
    """
    from mascope_tools.composition.mass_accuracy import PRED_SIGMA_PPM

    if scored.empty:
        return {}
    frame = scored.reset_index(drop=True)
    mz_column = "mz" if "mz" in frame.columns else "sample_peak_mz"
    if model.trend is not None and mz_column in frame.columns:
        mz = pd.to_numeric(frame[mz_column], errors="coerce").to_numpy(float)
        sigma = np.asarray(model.fit_sigmas_ppm(mz), float)
        centre = np.asarray(model.centres_ppm(mz), float)
    else:
        sigma = model.fit_sigma_ppm
        sigma = (
            None if sigma is None else np.full(len(frame), float(sigma), dtype=float)
        )
        centre = np.full(len(frame), float(model.scoring_mu_ppm or 0.0))
    abundance = pd.to_numeric(frame["relative_abundance"], errors="coerce").to_numpy(
        float
    )
    intensity = (
        pd.to_numeric(frame["sample_peak_intensity"], errors="coerce")
        .fillna(0.0)
        .to_numpy(float)
    )
    if "is_satellite" in frame.columns:
        satellite = frame["is_satellite"].fillna(False).astype(bool).to_numpy()
        intensity = np.where(satellite, 0.0, intensity)
    error = pd.to_numeric(frame["match_mz_error"], errors="coerce").to_numpy(float)
    snr = (
        pd.to_numeric(frame["signal_to_noise"], errors="coerce").to_numpy(float)
        if "signal_to_noise" in frame
        else None
    )
    scans = (
        (
            pd.to_numeric(frame["n_scans"], errors="coerce").to_numpy(float),
            pd.to_numeric(frame["n_scans_total"], errors="coerce").to_numpy(float),
        )
        if "n_scans" in frame and "n_scans_total" in frame
        else (None, None)
    )
    peaks = (
        frame["sample_peak_id"].astype(str).to_numpy()
        if "sample_peak_id" in frame
        else np.full(len(frame), "", dtype=object)
    )
    out: dict[str, tuple[ftw.LineTerms | None, dict]] = {}
    for ion, index in frame.groupby("target_ion_id", sort=False).indices.items():
        a = abundance[index]
        missing = np.isnan(a)
        order = index[
            np.lexsort((np.arange(a.size), np.where(missing, 0.0, -a), missing))
        ]
        pr = abundance[order]
        top = np.nanmax(pr) if np.isfinite(pr).any() else np.nan
        if not (top > 0):
            out[str(ion)] = (None, {"n_lines": len(order), "n_matched": 0})
            continue
        pr = np.nan_to_num(pr) / top
        width = None if sigma is None else np.hypot(sigma[order], PRED_SIGMA_PPM)
        terms = ftw.line_terms(
            error[order] - centre[order],
            intensity[order],
            None if snr is None else snr[order],
            pr,
            sigma_ppm=width,
            tolerance=model.envelope_tolerance,
            n_scans=None if scans[0] is None else scans[0][order],
            n_scans_total=None if scans[1] is None else scans[1][order],
        )
        out[str(ion)] = (
            terms,
            {
                "n_lines": len(order),
                "n_matched": int((intensity[order] > 0).sum()),
                "anchor_peak": peaks[order[0]],
                "lines": _lines_record(
                    error[order] - centre[order],
                    intensity[order],
                    None if snr is None else snr[order],
                    pr,
                    width,
                    None if scans[0] is None else scans[0][order],
                    None if scans[1] is None else scans[1][order],
                ),
            },
        )
    return out


def _values(array) -> list | None:
    if array is None:
        return None
    return [None if not np.isfinite(v) else float(v) for v in np.asarray(array, float)]


def _lines_record(error, intensity, snr, share, width, n_scans, n_scans_total):
    """One ion's lines as the scorer took them, for the sampled rows a test
    re-scores: numbers only."""
    record = {
        "error": _values(error),
        "intensity": _values(intensity),
        "snr": _values(snr),
        "share": _values(share),
        "sigma": _values(width),
    }
    if n_scans is not None and n_scans_total is not None:
        record["n_scans"] = _values(n_scans)
        record["n_scans_total"] = _values(n_scans_total)
    return record


def _scores(terms: ftw.LineTerms | None) -> dict[str, float]:
    return {
        "as_shipped": ftw.score_as_shipped(terms),
        "summed": ftw.score_summed(terms),
        "censored": ftw.score_censored(terms),
    }


def _absent_detectable(terms: ftw.LineTerms | None) -> int:
    if terms is None:
        return 0
    return int((terms.absent & ~np.isnan(terms.likelihood)).sum())


def _within(run, window) -> bool:
    """Whether a run was made inside a card's window (None: any run)."""
    if window is None:
        return True
    made = run.peak_assignment_run_utc_created
    if made is None:
        return False
    if made.tzinfo is None:
        made = made.replace(tzinfo=timezone.utc)
    return window[0] <= made <= window[1]


def card_window(folder: str) -> tuple[datetime, datetime]:
    """The times a bench card ran from and to, from its ``run.json``.

    :param folder: The card's folder (``<bench home>/cards/<ref>/<stamp>``).
    :raises ValueError: For a card that reused another's: it made no run.
    """
    record = json.loads((Path(folder) / "run.json").read_text(encoding="utf-8"))
    if reused := record.get("reused"):
        raise ValueError(
            f"this card made no run, it reuses the card {reused['path']}: "
            "give that card's folder"
        )
    return (
        datetime.fromisoformat(record["started"]),
        datetime.fromisoformat(record["finished"]),
    )


def _tolerance_record(tolerance) -> dict | None:
    if tolerance is None:
        return None
    return {
        "snr_edges": list(tolerance.snr_edges),
        "lower": list(tolerance.lower),
        "centre": tolerance.centre,
        "floor": tolerance.floor,
        "detect_snr": tolerance.detect_snr,
    }


async def _runs(session, sample_item_id: str, window=None):
    from sqlalchemy import select

    from mascope_backend.db.models import PeakAssignmentRun

    runs = (
        (
            await session.execute(
                select(PeakAssignmentRun)
                .where(
                    PeakAssignmentRun.sample_item_id == sample_item_id,
                    PeakAssignmentRun.status == COMPLETED,
                )
                .order_by(PeakAssignmentRun.peak_assignment_run_utc_created)
            )
        )
        .scalars()
        .all()
    )
    in_app = [r for r in runs if r.engine == IN_APP and _within(r, window)]
    controls = [r for r in in_app if r.decoy is None]
    control = controls[-1] if controls else None
    decoys: dict[str, object] = {}
    if control is not None:
        for run in in_app:
            arm = ((run.config or {}).get("decoy_arm") or {}) if run.decoy else {}
            if (
                run.decoy
                and arm.get("control_run_id") == control.peak_assignment_run_id
            ):
                decoys[run.decoy] = run
    references = [r for r in runs if r.engine != IN_APP]
    return control, decoys, (references[-1] if references else None)


async def _m0_rows(session, run_id: str) -> list:
    from sqlalchemy import select

    from mascope_backend.db.models import PeakAssignment

    return (
        (
            await session.execute(
                select(PeakAssignment).where(
                    PeakAssignment.peak_assignment_run_id == run_id,
                    PeakAssignment.role == ROLE_M0,
                    PeakAssignment.assigned_formula.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )


def _formula_key(formula: str | None):
    from mascope_tools.composition.utils import parse_formula_tokens

    if not formula:
        return None
    try:
        counts = parse_formula_tokens(formula)
        return tuple(sorted((k, v) for k, v in counts.items() if v)) or None
    except Exception:  # noqa: BLE001 - an unparsable formula confirms nothing
        return None


async def _score_run(sample, match_params, run, rows) -> list[dict]:
    from mascope_backend.api.new.peak_assignments.model_readers import recorded_model
    from mascope_backend.api.new.peak_assignments.seeded_scoring import score_seeds
    from mascope_match import shifted_mz_axis

    config = run.config if isinstance(run.config, dict) else {}
    decoy = config.get("decoy") if isinstance(config.get("decoy"), dict) else {}
    seeds = {
        (row.assigned_formula, row.ionization_mechanism_id)
        for row in rows
        if row.ionization_mechanism_id
    }
    model = await recorded_model(sample, recorded=config)
    with shifted_mz_axis(ppm=decoy.get("mz_shift_ppm"), da=decoy.get("mz_shift_da")):
        ion_by_seed, fit_by_ion, _errors, scored = await score_seeds(
            sample, seeds, match_params, model=model
        )
    ions = ion_frames(scored, model)
    out = []
    for row in rows:
        ion = ion_by_seed.get((row.assigned_formula, row.ionization_mechanism_id))
        terms, counts = (
            ions.get(str(ion), (None, {})) if ion is not None else (None, {})
        )
        rescored = fit_by_ion.get(str(ion)) if ion is not None else None
        out.append(
            {
                "formula": row.assigned_formula,
                "ion_formula": row.ion_formula,
                "tier": row.tier,
                "level": row.level,
                "source": row.source,
                "peak": row.sample_peak_id,
                "stored": row.fit_score,
                "rescored": rescored,
                "read": terms is not None or ion in ions,
                "same_peak": counts.get("anchor_peak") == str(row.sample_peak_id),
                "n_lines": counts.get("n_lines", 0),
                "n_matched": counts.get("n_matched", 0),
                "n_absent_detectable": _absent_detectable(terms),
                **_scores(terms),
                "lines": json.dumps(counts.get("lines")),
                "tolerance": json.dumps(_tolerance_record(model.envelope_tolerance)),
            }
        )
    return out


async def collect(
    state: dict,
    *,
    sets: set[str] | None = None,
    limit: int | None = None,
    truth: dict[str, set] | None = None,
    window: tuple[datetime, datetime] | None = None,
    progress=print,
) -> pd.DataFrame:
    """Every committed row of every sample's control and decoy runs, re-scored.

    :param state: The bench's ``state.json``: each set's class and samples.
    :param sets: Only these sets; None for all.
    :param limit: At most this many samples a set, for a trial.
    :param truth: Set -> the formula keys of its authors' list.
    :param window: Only in-app runs made in it (:func:`card_window`): a
        card's runs. None takes each sample's newest.
    :param progress: Called with a line per sample; names nothing.
    """
    from sqlalchemy import text

    from mascope_backend.api.controllers.samples.lib.samples_fetch import fetch_sample
    from mascope_backend.api.new.match.params.lib import default_match_params
    from mascope_backend.db import async_session, configure_database_engine

    await configure_database_engine()
    lines: list[dict] = []
    for set_name, block in state["sets"].items():
        if sets and set_name not in sets:
            continue
        klass = block.get("instrument_class")
        items = [
            item["sample_item_id"]
            for sample in block.get("samples", {}).values()
            for item in sample.get("items") or []
        ]
        for number, sample_item_id in enumerate(items[:limit] if limit else items):
            async with async_session() as session:
                await session.execute(text("SET TRANSACTION READ ONLY"))
                control, decoys, reference = await _runs(
                    session, sample_item_id, window
                )
                if control is None:
                    progress(f"{set_name} #{number}: no completed control run")
                    continue
                arms = {CONTROL: control, **decoys}
                rows = {
                    arm: await _m0_rows(session, run.peak_assignment_run_id)
                    for arm, run in arms.items()
                }
                confirmed = set()
                if reference is not None:
                    for row in await _m0_rows(
                        session, reference.peak_assignment_run_id
                    ):
                        confirmed.add(
                            (
                                str(row.sample_peak_id),
                                _formula_key(row.assigned_formula),
                            )
                        )
            sample = await fetch_sample(sample_item_id)
            match_params = await default_match_params(sample_item_id)
            listed = (truth or {}).get(set_name, set())
            for arm, run in arms.items():
                for line in await _score_run(sample, match_params, run, rows[arm]):
                    key = _formula_key(line["formula"])
                    by = (
                        "reference"
                        if (str(line["peak"]), key) in confirmed
                        else "authors' list"
                        if key in listed
                        else ""
                    )
                    line.update(
                        set=set_name,
                        instrument_class=klass,
                        arm=arm,
                        sample=number,
                        confirmed=bool(by),
                        confirmed_by=by,
                    )
                    line.pop("peak")
                    lines.append(line)
            progress(
                f"{set_name} #{number}: "
                + ", ".join(f"{arm} {len(r)}" for arm, r in rows.items())
            )
    return pd.DataFrame(lines)


def wrong_runtime(runtime, state: dict) -> str | None:
    """Why this runtime cannot read the bench the state describes, or None.

    A shell whose ``MASCOPE_PATH`` names another home, a production one say,
    would look for the bench's database on that home's server.

    :param runtime: The backend's runtime.
    :param state: The bench's state.
    :return: The reason, for the terminal.
    """
    if runtime.env.name != state["env"]:
        return (
            f"the state is of env {state['env']!r}, MASCOPE_ENV is {runtime.env.name!r}"
        )
    if runtime.mode != "dev":
        return (
            f"the runtime home is in {runtime.mode!r} mode, a bench runs in 'dev': "
            "set MASCOPE_PATH to the home that holds the bench"
        )
    return None


def write_sample(rows: pd.DataFrame, path: str, *, per_group: int = 4) -> None:
    """Rows drawn per instrument class and arm, seeded, among those whose
    re-read lines give the fit the run stored, with the lines: the fixture the
    reader's test re-scores. Formulas, classes, arms and numbers only.

    :param rows: The re-scored table.
    :param path: Where to write the JSON.
    :param per_group: Rows drawn per class and arm.
    """
    held = rows[
        rows["stored"].notna()
        & rows["rescored"].notna()
        & ((rows["stored"] - rows["rescored"]).abs() <= STORED_ROUNDING)
        & rows["lines"].ne("null")
    ]
    drawn = pd.concat(
        [
            group.sample(min(per_group, len(group)), random_state=1888)
            for _, group in held.groupby(["instrument_class", "arm"])
        ]
    ).sort_values(["instrument_class", "arm", "formula"])
    payload = {
        "what": "committed rows of a bench run, their lines as re-read, the fit stored",
        "rows": [
            {
                "instrument_class": r.instrument_class,
                "arm": r.arm,
                "formula": r.formula,
                "stored": float(r.stored),
                "tolerance": json.loads(r.tolerance),
                "lines": json.loads(r.lines),
            }
            for r in drawn.itertuples()
        ],
    }
    # One row a line: the fixture stays readable in a diff without an indent
    # that would spread each row's lines over a hundred.
    rows_text = ",\n".join(json.dumps(row) for row in payload["rows"])
    text = f'{{"what": {json.dumps(payload["what"])},\n"rows": [\n{rows_text}\n]}}\n'
    Path(path).write_text(text, encoding="utf-8")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--state", required=True, help="the bench's state.json")
    parser.add_argument("--out", required=True, help="the table to write (parquet)")
    parser.add_argument("--sets", help="only these sets, comma-separated")
    parser.add_argument(
        "--card",
        help="a card's folder: read the in-app runs made while it ran "
        "(default each sample's newest)",
    )
    parser.add_argument("--limit", type=int, help="at most this many samples a set")
    parser.add_argument(
        "--truth",
        action="append",
        default=[],
        help="SET=FILE, a set's authors' list (JSON list of neutral formulas)",
    )
    parser.add_argument(
        "--sample-out",
        help="also write sampled rows whose lines reproduce the stored fit (JSON)",
    )
    parser.add_argument(
        "--sample-size", type=int, default=4, help="rows per class and arm"
    )
    args = parser.parse_args(argv)
    state = json.loads(Path(args.state).read_text(encoding="utf-8"))

    from mascope_backend.runtime import runtime

    if reason := wrong_runtime(runtime, state):
        print(f"fit_rows: {reason}")
        return 2
    truth = {}
    for entry in args.truth:
        name, _, path = entry.partition("=")
        truth[name] = {
            _formula_key(f) for f in json.loads(Path(path).read_text(encoding="utf-8"))
        }
    try:
        window = card_window(args.card) if args.card else None
    except ValueError as error:
        print(f"fit_rows: {error}")
        return 2
    rows = asyncio.run(
        collect(
            state,
            sets=set(args.sets.split(",")) if args.sets else None,
            limit=args.limit,
            truth=truth,
            window=window,
            progress=lambda line: print(line, flush=True),
        )
    )
    if rows.empty:
        made = " made while the card ran" if window else ""
        print(f"fit_rows: no committed row of a completed control run{made}")
        return 2
    rows.to_parquet(args.out, index=False)
    if args.sample_out:
        write_sample(rows, args.sample_out, per_group=args.sample_size)
    print(f"{len(rows)} rows -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
