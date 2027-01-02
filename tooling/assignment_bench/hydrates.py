"""``bench hydrates``: unexplained peaks one or two waters above an ion the same
run commits, against offsets that no water gives.

    bench.py hydrates [--card PATH]

It reads the in-app control runs of develop's rolling baseline card (or of the
card named). Every monoisotopic ion the run reads as assigned or candidate is moved by
a mass step, and the run's unexplained peaks inside its own mass window of where
the ion lands are counted, each once. Unexplained is read two ways, since most
peaks the engine cannot explain still carry a formula it refused:

- **no formula**: the peaks of role ``unassigned``;
- **none or refused**: those, and the monoisotopic rows below assignability.

The steps are:

- **one and two waters up**, where a hydrate of the ion would sit;
- **one and two waters down**, the mirror. Formulas of one sample differ by
  whole groups, water among them, in both directions; a hydrate only goes up.
  A fragment that lost water sits here too, so the mirror is not empty of
  chemistry;
- **CH2 and O, up and down**: the same reading of steps no cluster makes.

Each step has a count by chance of its own: the median over :data:`SHIFTS_MDA`,
the same step taken 8 to 40 mDa to either side. That far off, a step is outside
any run's window and still inside the mass-defect band the peaks lie in. One
shift can meet another chemistry (NH4 is 24 mDa above water), so the median
over all of them is read, with their range beside it.

The window is the one the run searched formulas in (``resolved_profile.
mz_precision_ppm``), about the run's own centre. The same counts are printed
inside two scoring widths, which on an Orbitrap is the narrower.

It reads as ``bench mass-scatter`` does (``mass_scatter.py``): through read-only
database sessions, without the bench's lock, writing nothing, every line
through the card's scrub.
"""

from __future__ import annotations

import sys
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np


_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import inspection  # noqa: E402
import mass_scatter  # noqa: E402
import run as bench_run  # noqa: E402

from mascope_tools.composition.measurement_model import (  # noqa: E402
    RECORD_KEY,
    MeasurementModel,
)


_H, _C, _O = 1.00782503207, 12.0, 15.99491461956
WATER = 2 * _H + _O
CH2 = _C + 2 * _H

#: The steps read, by the name they are printed under, in Da on a singly
#: charged ion.
STEPS = {
    "+H2O": WATER,
    "-H2O": -WATER,
    "+2 H2O": 2 * WATER,
    "-2 H2O": -2 * WATER,
    "+CH2": CH2,
    "-CH2": -CH2,
    "+O": _O,
    "-O": -_O,
}

#: How far to either side a step is moved for its count by chance, in mDa.
SHIFTS_MDA = tuple(sign * (8.0 + 2.0 * i) for sign in (-1.0, 1.0) for i in range(17))

#: The narrower window, in the run's scoring widths.
WIDTHS = 2.0

#: Queries at once: the database is shared.
READERS = 3


class Reader(mass_scatter.Reader):
    """The fixed queries this command makes, beside ``mass-scatter``'s own."""

    def control_runs(self, start: str, end: str) -> list[dict]:
        """The in-app control runs a card completed, oldest first, each with
        its measurement model and the window it searched in."""
        return self.query(
            "select peak_assignment_run_id as run, sample_item_id as sample, "
            f"config -> '{RECORD_KEY}' as model, "
            "config -> 'resolved_profile' ->> 'mz_precision_ppm' as reach "
            "from peak_assignment_run "
            f"where engine = '{bench_run.ENGINE}' and decoy is null "
            "and status = 'completed' "
            + inspection._window("peak_assignment_run_utc_created", start, end)
            + "order by peak_assignment_run_utc_created, peak_assignment_run_id"
        )

    def indexed(self) -> bool:
        """Whether the ledger has an index that leads with its run: a restore
        builds the indexes last, and without that one every read is a scan of
        the whole table."""
        rows = self.query(
            "select count(*) as n from pg_index i "
            "join pg_attribute a on a.attrelid = i.indrelid and a.attnum = i.indkey[0] "
            "where i.indrelid = to_regclass('peak_assignment') and i.indisvalid "
            "and a.attname = 'peak_assignment_run_id'"
        )
        return bool(rows and rows[0]["n"])

    def ions(self, runs: Iterable[str]) -> list[dict]:
        """The monoisotopic ions the runs stand on, assigned or candidate, each
        with its mass error."""
        return self.query(
            "select peak_assignment_run_id as run, sample_peak_mz as mz, "
            "ion_formula as ion, mz_error_ppm as error from peak_assignment "
            f"where peak_assignment_run_id in ({mass_scatter._ids(runs)}) "
            f"and role = '{mass_scatter.ROLE_M0}' and assigned_formula is not null "
            "and tier in ('assigned', 'candidate') "
            "order by peak_assignment_run_id, sample_peak_id, peak_assignment_id"
        )

    def unexplained(self, runs: Iterable[str]) -> list[dict]:
        """Each run's unexplained peaks' m/z, rising: those with no formula,
        and those with one below assignability."""
        return self.query(
            "select peak_assignment_run_id as run, "
            "json_agg(sample_peak_mz order by sample_peak_mz) "
            "filter (where role = 'unassigned') as blank, "
            "json_agg(sample_peak_mz order by sample_peak_mz) "
            "filter (where role <> 'unassigned') as refused "
            "from peak_assignment "
            f"where peak_assignment_run_id in ({mass_scatter._ids(runs)}) "
            f"and (role = 'unassigned' or (role = '{mass_scatter.ROLE_M0}' "
            "and tier = 'below_assignability')) "
            "and sample_peak_mz is not null group by 1 order by 1"
        )


@dataclass(frozen=True)
class RunPeaks:
    """One run: its ions' own m/z, their names, its unexplained peaks' m/z with
    the run's centre taken off, rising, whether each has no formula at all, and
    the two windows at each, in ppm."""

    ion_mz: np.ndarray
    ion: np.ndarray
    peaks: np.ndarray
    blank: np.ndarray
    reach_ppm: np.ndarray
    narrow_ppm: np.ndarray

    def blanks(self) -> RunPeaks:
        """The run with the peaks of no formula alone."""
        held = ("peaks", "blank", "reach_ppm", "narrow_ppm")
        return replace(self, **{k: getattr(self, k)[self.blank] for k in held})


def run_peaks(
    ions: list[dict],
    blank: list[float],
    refused: list[float],
    model: MeasurementModel,
    reach_ppm: float,
) -> RunPeaks:
    """A run's rows, put on one axis.

    :param ions: The ions it stands on (:meth:`Reader.ions`).
    :param blank: The m/z of its peaks with no formula.
    :param refused: The m/z of its peaks with one below assignability.
    :param model: Its measurement model.
    :param reach_ppm: The window it searched formulas in.
    """
    rows = [r for r in ions if r.get("error") is not None and r.get("mz") is not None]
    seen = np.array([float(r["mz"]) for r in rows])
    error = np.array([float(r["error"]) for r in rows])
    mz = np.array([*blank, *refused], dtype=float)
    order = np.argsort(mz, kind="stable")
    mz = mz[order]
    return RunPeaks(
        ion_mz=seen / (1.0 + error * 1e-6),
        ion=np.array([str(r.get("ion") or "") for r in rows], dtype=object),
        peaks=mz * (1.0 - np.asarray(model.centres_ppm(mz)) * 1e-6),
        blank=order < len(blank),
        reach_ppm=np.full(len(mz), float(reach_ppm)),
        narrow_ppm=WIDTHS * np.asarray(model.widths_ppm(mz)),
    )


def landed(
    run: RunPeaks, step: float, window_ppm: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Which unexplained peaks an ion moved by ``step`` lands on, and which
    ions land on one.

    :return: A mask over the peaks, and one over the ions.
    """
    target = np.sort(run.ion_mz + step)
    half = run.peaks * window_ppm * 1e-6
    hit = np.searchsorted(target, run.peaks + half, "right") > np.searchsorted(
        target, run.peaks - half, "left"
    )
    found, width = run.peaks[hit], half[hit]
    low, high = np.sort(found - width), np.sort(found + width)
    moved = run.ion_mz + step
    lands = np.searchsorted(low, moved, "right") > np.searchsorted(high, moved, "left")
    return hit, lands


@dataclass(frozen=True)
class Count:
    """A step over a set's runs.

    :ivar peaks: The unexplained peaks it lands on, summed over the samples.
    :ivar chance: The median of the same over the shifted steps.
    :ivar low: The least of those.
    :ivar high: The most.
    :ivar ions: The different ions that land on one in any sample.
    :ivar ions_chance: The median of that over the shifted steps.
    """

    peaks: int
    chance: float
    low: int
    high: int
    ions: int
    ions_chance: float


def count(runs: list[RunPeaks], step: float, narrow: bool = False) -> Count:
    """``step`` over ``runs``, in the search window or the narrower one."""

    def at(offset: float) -> tuple[int, int]:
        peaks, ions = 0, set()
        for run in runs:
            hit, lands = landed(
                run, offset, run.narrow_ppm if narrow else run.reach_ppm
            )
            peaks += int(hit.sum())
            ions.update(run.ion[lands])
        return peaks, len(ions)

    here = at(step)
    shifted = [at(step + shift * 1e-3) for shift in SHIFTS_MDA]
    peaks = [s[0] for s in shifted]
    return Count(
        peaks=here[0],
        chance=float(np.median(peaks)),
        low=min(peaks),
        high=max(peaks),
        ions=here[1],
        ions_chance=float(np.median([s[1] for s in shifted])),
    )


@dataclass
class Hydrates(mass_scatter.MassScatter):
    """``bench hydrates``: the counts above, printed as ``inspect`` prints."""

    command = "hydrates"

    def gather(self) -> None:
        self._tables = self.reader.tables()
        start, end = self._window_of_card()
        if not self.reader.indexed():
            raise inspection.InspectError(
                "the ledger has no index on its run, as while a run puts the bench's database "
                "back: ask again when it has ended"
            )
        sets = self._sets(start, end)
        self._table(
            "Sets: what the card's runs hold, summed over the samples. Window: "
            "the search window in ppm, the median over the runs; narrow: "
            f"{WIDTHS:g} scoring widths.",
            ["set", "runs", "ions", "no formula", "refused", "window", "narrow"],
            [
                [
                    name,
                    len(runs),
                    sum(len(r.ion_mz) for r in runs),
                    sum(int(r.blank.sum()) for r in runs),
                    sum(int((~r.blank).sum()) for r in runs),
                    *(
                        f"{np.median(np.concatenate([getattr(r, w) for r in runs])):.1f}"
                        for w in ("reach_ppm", "narrow_ppm")
                    ),
                ]
                for name, runs in sets
            ],
        )
        blanks = [(name, [r.blanks() for r in runs]) for name, runs in sets]
        for narrow in (False, True):
            self._counts(blanks, "no formula", narrow)
            self._counts(sets, "no formula or a refused one", narrow)

    def _sets(self, start: str, end: str) -> list[tuple[str, list[RunPeaks]]]:
        # Oldest first, so the newest run of a sample stands.
        by_sample = {r["sample"]: r for r in self.reader.control_runs(start, end)}
        plans = bench_run.plan_sets(
            self.state,
            list(self.state.get("sets") or {}),
            self.state.get("reference") or {},
        )
        jobs = []
        for name, plan in plans.items():
            runs = [by_sample[s] for s in plan.samples if s in by_sample]
            models = {
                r["run"]: MeasurementModel.from_record(r.get("model")) for r in runs
            }
            kept = [r for r in runs if models[r["run"]] is not None and r.get("reach")]
            if len(kept) < len(plan.samples):
                self.say(
                    "set {name}: {n} of {of} samples have no run of the card that "
                    "records its model and window",
                    name=name,
                    n=len(plan.samples) - len(kept),
                    of=len(plan.samples),
                )
            if kept:
                jobs.append((name, kept, models))
        if not jobs:
            raise inspection.InspectError(
                "the bench holds no run of the card with its model recorded, as "
                "while a run puts its database back"
            )
        with ThreadPoolExecutor(READERS) as pool:
            return list(pool.map(lambda job: self._set(*job), jobs))

    def _set(
        self, name: str, runs: list[dict], models: dict[str, MeasurementModel]
    ) -> tuple[str, list[RunPeaks]]:
        ids = [r["run"] for r in runs]
        ions: dict[str, list[dict]] = {i: [] for i in ids}
        for row in self.reader.ions(ids):
            ions[row["run"]].append(row)
        peaks = {r["run"]: r for r in self.reader.unexplained(ids)}
        if not any(ions.values()) or not peaks:
            raise inspection.InspectError(
                f"the runs of set {name} hold no ledger, as while a run puts the "
                "bench's database back"
            )
        return (
            name,
            [
                run_peaks(
                    ions[i],
                    (peaks.get(i) or {}).get("blank") or [],
                    (peaks.get(i) or {}).get("refused") or [],
                    models[i],
                    float(r["reach"]),
                )
                for i, r in zip(ids, runs, strict=True)
            ],
        )

    def _counts(
        self, sets: list[tuple[str, list[RunPeaks]]], which: str, narrow: bool
    ) -> None:
        body = []
        for name, runs in sets:
            total = sum(len(r.peaks) for r in runs)
            for label, step in STEPS.items():
                c = count(runs, step, narrow)
                body.append(
                    [
                        name,
                        label,
                        c.peaks,
                        mass_scatter._share(c.peaks, total),
                        f"{c.chance:.0f}",
                        f"{c.low} to {c.high}",
                        f"{c.peaks - c.chance:.0f}",
                        f"{c.peaks / c.chance:.2f}" if c.chance else "-",
                        c.ions,
                        f"{c.ions_chance:.0f}",
                    ]
                )
        where = f"{WIDTHS:g} scoring widths" if narrow else "the search window"
        self._table(
            f"Peaks with {which} a step from a committed ion, inside {where}. "
            f"Chance: the median over {len(SHIFTS_MDA)} steps 8 to 40 mDa off, and "
            "their range. Ions: the different ions that reach one.",
            [
                "set",
                "step",
                "peaks",
                "% of them",
                "chance",
                "range",
                "excess",
                "ratio",
                "ions",
                "ions by chance",
            ],
            body,
        )
