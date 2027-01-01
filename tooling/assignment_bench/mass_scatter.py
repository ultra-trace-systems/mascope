"""``bench mass-scatter``: how far committed rows sit from the mass they should
have, against the width they were scored at.

    bench.py mass-scatter [--card PATH]

It reads the in-app runs of develop's rolling baseline card (or of the card
named) and the pinned reference's runs, and prints, per set and pooled per
instrument class:

- **the runs**: the width each was scored at, and how many anchors its width
  was fitted on;
- **the spread**: every committed row's mass error, less its run's centre, in
  units of the width it was scored at;
- **the bands' cost**: the confirmed rows so far out that a fit of their one
  line falls under the assigned (0.75) or the candidate (0.45) band;
- **the scatter against the signal-to-noise**, beside the two laws the engine
  widens by.

A row's centre and width are its run's recorded model's
(``MeasurementModel.from_record``, ``centre_ppm`` and ``widths_ppm``). The
fit score widens that width once more by the line's own signal-to-noise
(``heuristic_filter.MASS_SNR_K``), so a monoisotopic row is read at both: the
run's width, and the line's, which is the one its score used. A row records the
signal-to-noise of its ion's monoisotopic peak alone (``provenance.base_snr``),
so an isotope line is read at the run's width only.

A row is **confirmed** where the reference commits the same neutral through the
same adduct on the same peak (``compare_runs.verdict``'s ``same_formula``), or
where the set carries an authors' list and the list holds its formula. Both
engines choose a formula by its mass among other things, so a confirmed row is
a right formula more often than any other, not always.

It reads as ``bench inspect`` does (``inspection.py``): through read-only
database sessions, without the bench's lock, writing nothing. It prints counts
and statistics by set letter and by class, every line through the card's scrub.
"""

from __future__ import annotations

import math
import re
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np


_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import inspection  # noqa: E402
import run as bench_run  # noqa: E402

from mascope_tools.composition.heuristic_filter import MASS_SNR_K  # noqa: E402
from mascope_tools.composition.mass_accuracy import (  # noqa: E402
    MASS_ACCURACY_MIN_ANCHORS,
)
from mascope_tools.composition.measurement_model import (  # noqa: E402
    ANCHOR_COMMITS,
    ANCHOR_LIBRARY_LINES,
    ANCHOR_SOURCE_LINES,
    MODEL_V2,
    RECORD_KEY,
    MeasurementModel,
    widen_sigma_ppm,
)
from mascope_tools.composition.robust import robust_spread  # noqa: E402


#: The two bands a fit score is read against, assigned and candidate
#: (``PeakAssignmentConfig``'s defaults), and the distance at which one line's Gaussian
#: mass term alone falls to each: 0.76 and 1.26 widths.
BANDS = (0.75, 0.45)
BAND_Z = tuple(math.sqrt(-2.0 * math.log(band)) for band in BANDS)

#: The mass gate's law for how a line's error narrows with its signal-to-noise,
#: in ppm at a signal-to-noise of one: 1.15 / sqrt(S/N), as ``mass_gate.py``
#: measured it on Orbitrap sets.
GATE_LAW_PPM = 1.15

#: The signal-to-noise below which the gate widens its class's precision, by
#: ``sqrt(PRECISION_SNR / S/N)``: ``mass_gate.PRECISION_SNR``.
PRECISION_SNR = 15.0

#: Anchors under which a fitted width is counted as thin.
THIN_ANCHORS = 20

#: The signal-to-noise bins' lower edges.
SNR_EDGES = (0, 5, 10, 20, 50, 100, 300, 1000)

ROLE_M0 = "M0"
ROLE_ISOTOPE = "iso_child"

#: The populations a spread is read over.
ALL = "committed"
CONFIRMED = "confirmed"

_ID = re.compile(r"^[A-Za-z0-9_-]+$")


# ------------------------------------------------------------- the queries


class Reader(inspection.Reader):
    """The fixed queries this command makes, beside ``inspect``'s own.

    The run ids a query takes come from the bench's database and state, and
    only what reads as an id reaches it.
    """

    def control_runs(self, start: str, end: str) -> list[dict]:
        """The in-app control runs a card completed, oldest first, each with
        the measurement model its config records."""
        return self.query(
            "select peak_assignment_run_id as run, sample_item_id as sample, "
            f"config -> '{RECORD_KEY}' as model from peak_assignment_run "
            f"where engine = '{bench_run.ENGINE}' and decoy is null "
            "and status = 'completed' "
            + inspection._window("peak_assignment_run_utc_created", start, end)
            + "order by peak_assignment_run_utc_created, peak_assignment_run_id"
        )

    def days(self) -> list[dict]:
        """The days the bench's in-app control runs were made on, each with
        its runs: what is left where a card's are gone."""
        return self.query(
            "select to_char(peak_assignment_run_utc_created, 'YYYY-MM-DD') as day, "
            "count(*) as n from peak_assignment_run "
            f"where engine = '{bench_run.ENGINE}' and decoy is null "
            "and status = 'completed' group by 1 order by 1"
        )

    def committed(self, runs: Iterable[str]) -> list[dict]:
        """The rows the runs commit a formula on, in a fixed order."""
        return self.query(
            "select peak_assignment_run_id as run, sample_peak_id as peak, "
            "sample_peak_mz as mz, role, assigned_formula as formula, "
            "ion_formula as ion, ionization_mechanism_id as mechanism, "
            "mz_error_ppm as error, fit_score as fit, "
            "provenance ->> 'base_snr' as snr, provenance ->> 'mass_z' as z "
            f"from peak_assignment where peak_assignment_run_id in ({_ids(runs)}) "
            f"and role in ('{ROLE_M0}', '{ROLE_ISOTOPE}') "
            "and assigned_formula is not null "
            "order by peak_assignment_run_id, sample_peak_id, peak_assignment_id"
        )

    def reference(self, runs: Iterable[str]) -> list[dict]:
        """The monoisotopic rows the reference's runs commit."""
        return self.query(
            "select sample_item_id as sample, sample_peak_id as peak, "
            "assigned_formula as formula, ionization_mechanism_id as mechanism "
            f"from peak_assignment where peak_assignment_run_id in ({_ids(runs)}) "
            f"and role = '{ROLE_M0}' and assigned_formula is not null "
            "order by peak_assignment_run_id, sample_peak_id, peak_assignment_id"
        )


def _ids(runs: Iterable[str]) -> str:
    runs = sorted(set(runs))
    if not runs or not all(_ID.match(str(r)) for r in runs):
        raise inspection.InspectError("a run to read has no usable id")
    return ", ".join(f"'{r}'" for r in runs)


# ---------------------------------------------------------------- the rows


@dataclass
class Rows:
    """Committed rows, one entry per row in every array.

    :ivar error: The mass error less the run's centre at the row's m/z, in ppm.
    :ivar width: The run's width at the row's m/z, in ppm.
    :ivar bare: That width with the prediction's 0.5 ppm taken back off and
        nothing else: a refit's width keeps the floor it was held at. In ppm.
    :ivar precision: The instrument class's width, in ppm.
    :ivar snr: The line's own signal-to-noise; NaN where not recorded.
    :ivar fit: The row's fit score; NaN where it has none.
    :ivar m0: Whether the row is an ion's monoisotopic line.
    :ivar confirmed: Whether the reference or an authors' list confirms it.
    :ivar ion: The ion's formula.
    :ivar stored_z: The distance the run stored on the row; NaN where none.
    """

    error: np.ndarray
    width: np.ndarray
    bare: np.ndarray
    precision: np.ndarray
    snr: np.ndarray
    fit: np.ndarray
    m0: np.ndarray
    confirmed: np.ndarray
    ion: np.ndarray
    stored_z: np.ndarray

    def __len__(self) -> int:
        return len(self.error)

    def where(self, mask: np.ndarray) -> Rows:
        return Rows(**{k: v[mask] for k, v in vars(self).items()})

    @classmethod
    def pooled(cls, parts: list[Rows]) -> Rows:
        return cls(
            **{
                k: np.concatenate([getattr(p, k) for p in parts])
                for k in cls.__dataclass_fields__
            }
        )

    @property
    def line_width(self) -> np.ndarray:
        """The width the fit score judged the line in: the run's, widened by
        the line's signal-to-noise where it has one."""
        return np.hypot(self.width, self._noise)

    @property
    def bare_line_width(self) -> np.ndarray:
        """:attr:`line_width` without the prediction's 0.5 ppm."""
        return np.hypot(self.bare, self._noise)

    @property
    def _noise(self) -> np.ndarray:
        known = np.isfinite(self.snr) & (self.snr > 0)
        return np.where(known, MASS_SNR_K / np.where(known, self.snr, 1.0), 0.0)


def _number(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return math.nan
    return number if math.isfinite(number) else math.nan


def read_rows(
    ledger: list[dict],
    models: dict[str, MeasurementModel],
    confirms: Callable[[dict], bool],
) -> tuple[Rows, int]:
    """The rows of a set's ledgers, each against its run's model.

    :param ledger: The committed rows (:meth:`Reader.committed`).
    :param models: Each run's model, by run id.
    :param confirms: Whether a monoisotopic row is confirmed.
    :return: The rows, and how many were left out for having no mass error.
    """
    kept: dict[str, list] = {k: [] for k in Rows.__dataclass_fields__}
    left_out = 0
    for row in ledger:
        error, mz = _number(row.get("error")), _number(row.get("mz"))
        model = models[row["run"]]
        if math.isnan(error) or math.isnan(mz):
            left_out += 1
            continue
        m0 = row.get("role") == ROLE_M0
        kept["error"].append(error - model.centre_ppm(mz))
        kept["width"].append(float(model.widths_ppm([mz])[0]))
        kept["bare"].append(float(model.fit_sigmas_ppm([mz])[0]))
        kept["precision"].append(_number(model.fallback_sigma_ppm))
        kept["snr"].append(_number(row.get("snr")) if m0 else math.nan)
        kept["fit"].append(_number(row.get("fit")))
        kept["m0"].append(m0)
        kept["confirmed"].append(m0 and confirms(row))
        kept["ion"].append(str(row.get("ion") or ""))
        kept["stored_z"].append(_number(row.get("z")))
    kinds = {"m0": bool, "confirmed": bool, "ion": object}
    return (
        Rows(**{k: np.array(v, dtype=kinds.get(k, float)) for k, v in kept.items()}),
        left_out,
    )


# ------------------------------------------------------------- the readings


@dataclass(frozen=True)
class Spread:
    """A population's distances, in widths: how many, over how many ions, their
    median, their robust and plain spread about it, and the share beyond each
    band's distance from zero."""

    n: int
    ions: int
    median: float
    robust: float
    plain: float
    beyond: tuple[int, ...]


def spread(z: np.ndarray, ions: np.ndarray) -> Spread | None:
    """The :class:`Spread` of ``z``; None over fewer than two rows."""
    if len(z) < 2:
        return None
    return Spread(
        n=len(z),
        ions=len(set(ions)),
        median=float(np.median(z)),
        robust=robust_spread(z),
        plain=float(np.std(z, ddof=1)),
        beyond=tuple(int((np.abs(z) > bar).sum()) for bar in BAND_Z),
    )


@dataclass(frozen=True)
class SnrBin:
    """One signal-to-noise bin: the scatter seen in it, and what each law says.

    :ivar robust: The errors' robust spread about their median, in ppm.
    :ivar plain: Their standard deviation, in ppm.
    :ivar score: The width the fit score judged them in, the median over them.
    :ivar score_bare: The same without the prediction's 0.5 ppm.
    :ivar gate: The gate's law at their signal-to-noise, 1.15 / sqrt(S/N).
    :ivar gate_class: The width the gate allows a line of the class there.
    """

    label: str
    n: int
    robust: float
    plain: float
    score: float
    score_bare: float
    gate: float
    gate_class: float


def snr_bins(rows: Rows) -> list[SnrBin]:
    """``rows`` by signal-to-noise, the bins of fewer than two rows left out."""
    out = []
    for i, low in enumerate(SNR_EDGES):
        high = SNR_EDGES[i + 1] if i + 1 < len(SNR_EDGES) else math.inf
        part = rows.where((rows.snr > low) & (rows.snr <= high))
        if len(part) < 2:
            continue
        out.append(
            SnrBin(
                label=f"over {low}" if math.isinf(high) else f"{low} to {high}",
                n=len(part),
                robust=robust_spread(part.error),
                plain=float(np.std(part.error, ddof=1)),
                score=float(np.median(part.line_width)),
                score_bare=float(np.median(part.bare_line_width)),
                gate=float(np.median(GATE_LAW_PPM / np.sqrt(part.snr))),
                gate_class=float(
                    np.median(
                        part.precision
                        * np.sqrt(np.maximum(1.0, PRECISION_SNR / part.snr))
                    )
                ),
            )
        )
    return out


@dataclass(frozen=True)
class RunWidth:
    """One run's width and the anchors behind it.

    :ivar sigma: The width the run was scored at's own fit, or its class's.
    :ivar width: The width it was scored at.
    :ivar anchors: The anchors that fit was made on; None where the class's
        width stood in.
    :ivar ranked_anchors: The same of the model the search ranked at.
    :ivar refitted: Whether the run was scored at its refit (v2).
    :ivar floored: Whether that refit's width was under the search's, which
        then stands.
    """

    sigma: float
    width: float
    anchors: int | None
    ranked_anchors: int | None
    refitted: bool
    floored: bool


def _anchors(model: MeasurementModel) -> int | None:
    if model.sigma_ppm is None:
        return None
    kinds = (
        (ANCHOR_COMMITS, ANCHOR_SOURCE_LINES)
        if model.version == MODEL_V2
        else (ANCHOR_LIBRARY_LINES,)
    )
    return sum(int(model.anchors.get(kind) or 0) for kind in kinds)


def run_width(model: MeasurementModel, ranked_at: MeasurementModel) -> RunWidth:
    """What a run's recorded models say of its width.

    :param model: The model its rows were scored at.
    :param ranked_at: The model the search ranked at: the same one, where the
        run was not scored again at its refit.
    """
    fitted = model.sigma_ppm
    return RunWidth(
        sigma=float(model.fallback_sigma_ppm if fitted is None else fitted),
        width=float(model.width_ppm),
        anchors=_anchors(model),
        ranked_anchors=_anchors(ranked_at),
        refitted=model.version == MODEL_V2,
        floored=fitted is not None
        and model.width_floor_ppm is not None
        and widen_sigma_ppm(fitted) < model.width_floor_ppm,
    )


# --------------------------------------------------------------- the report


@dataclass
class Part:
    """One set of the card, or the sets of one instrument class together."""

    name: str
    widths: list[RunWidth]
    rows: Rows
    left_out: int = 0


def _f(value: float, digits: int = 2) -> str:
    return f"{value:.{digits}f}"


def _share(n: int, of: int) -> str:
    return f"{100.0 * n / of:.1f}" if of else "-"


@dataclass
class MassScatter(inspection.Inspect):
    """``bench mass-scatter``: the readings above, printed as ``inspect``
    prints, through the same scrub.

    :ivar card_path: The card to read, as ``bench status`` names it; None
        reads develop's rolling baseline.
    """

    command = "mass-scatter"
    card_path: str | None = None
    parts: list[Part] = field(default_factory=list)

    def gather(self) -> None:
        self._tables = self.reader.tables()
        start, end = self._window_of_card()
        self._read(start, end)
        self._runs_table()
        self._spread_table()
        self._cost_table()
        for name in (ALL, CONFIRMED):
            self._snr_table(name)

    # ------------------------------------------------------------- reading

    def _window_of_card(self) -> tuple[str, str]:
        path = self.card_path or (self.state.get("baseline") or {}).get("path")
        if not path:
            raise inspection.InspectError("the bench has no baseline card")
        # Only a card the bench recorded: the path is never followed as given.
        cards = [*(self.state.get("cards") or []), self.state.get("baseline") or {}]
        found = next((c for c in cards if c.get("path") == path), None)
        if found is None:
            raise inspection.InspectError("no card of that path is on the bench")
        if found.get("reused"):
            raise inspection.InspectError("that card reused another's: it ran nothing")
        summary = inspection._summary(self.home.cards / str(path))
        start, end = summary.get("started"), summary.get("finished")
        if inspection.stamp(start) is None or inspection.stamp(end) is None:
            raise inspection.InspectError("the card's run.json names no window")
        if (summary.get("migration") or {}).get("restored") is True:
            raise inspection.InspectError(
                "the card's database was put back after it: its runs are gone"
            )
        reference = self.state.get("reference") or {}
        # The version alone does not tell two references apart: a batch one and
        # a per-sample one at one pin are other runs.
        if summary.get("reference") != bench_run.reference_named(reference):
            raise inspection.InspectError(
                "the card was read beside another reference than the bench holds"
            )
        self.say(
            "card {ref} at {sha}, ran from {start}; reference {version}",
            ref=found.get("ref"),
            sha=str(summary.get("sha") or found.get("sha"))[:9],
            start=start,
            version=reference.get("version") or "-",
        )
        return start, end

    def _read(self, start: str, end: str) -> None:
        # Oldest first, so the newest run of a sample stands.
        by_sample = {r["sample"]: r for r in self.reader.control_runs(start, end)}
        sets = self.state.get("sets") or {}
        plans = bench_run.plan_sets(
            self.state, list(sets), self.state.get("reference") or {}
        )
        classes: dict[str, list[Part]] = {}
        for name, plan in plans.items():
            runs = [by_sample[s] for s in plan.samples if s in by_sample]
            if len(runs) < len(plan.samples):
                self.say(
                    "set {name}: {n} of {of} samples have no run of the card",
                    name=name,
                    n=len(plan.samples) - len(runs),
                    of=len(plan.samples),
                )
            models = {
                r["run"]: MeasurementModel.from_record(r.get("model")) for r in runs
            }
            runs = [r for r in runs if models[r["run"]] is not None]
            if not runs:
                self.say("set {name}: no run that records its model", name=name)
                continue
            ledger = self.reader.committed(r["run"] for r in runs)
            if not ledger:
                raise inspection.InspectError(
                    f"the runs of set {name} hold no committed row, as while a run "
                    "puts the bench's database back"
                )
            rows, left_out = read_rows(
                ledger,
                models,
                self._confirms(
                    {r["run"]: r["sample"] for r in runs},
                    plan.reference,
                    (sets[name].get("truth") or {}).get("formulas") or [],
                ),
            )
            part = Part(
                name=name,
                widths=[
                    run_width(
                        models[r["run"]],
                        MeasurementModel.from_record(r["model"].get("ranked_at"))
                        or models[r["run"]],
                    )
                    for r in runs
                ],
                rows=rows,
                left_out=left_out,
            )
            self.parts.append(part)
            classes.setdefault(plan.instrument, []).append(part)
        if not self.parts:
            days = self.reader.days()
            held = (
                f"its control runs are of {days[0]['day']} to {days[-1]['day']}"
                if days
                else "it holds no control run at all, as while a run puts its "
                "database back"
            )
            raise inspection.InspectError(
                f"the bench holds no run of the card with its model recorded: {held}"
            )
        for name, members in classes.items():
            self.parts.append(
                Part(
                    name=f"all {name}",
                    widths=[w for m in members for w in m.widths],
                    rows=Rows.pooled([m.rows for m in members]),
                    left_out=sum(m.left_out for m in members),
                )
            )

    def _confirms(
        self, sample_of: dict[str, str], reference: dict[str, str], listed: list[str]
    ) -> Callable[[dict], bool]:
        """Whether the reference, or the set's authors' list, confirms a row."""
        cr = bench_run._compare_module()
        names = {cr.truth_key(f) for f in listed} - {None}
        said = {
            (r["sample"], str(r["peak"])): (cr.canonical(r["formula"]), r["mechanism"])
            for r in self.reader.reference(reference[s] for s in sample_of.values())
        }

        def confirms(row: dict) -> bool:
            formula = cr.canonical(row["formula"])
            if formula in names:
                return True
            other, mechanism = said.get(
                (sample_of[row["run"]], str(row["peak"])), (None, None)
            )
            # As ``compare_runs.verdict``: an adduct one side does not name is
            # no disagreement.
            same_adduct = mechanism == row["mechanism"] or None in (
                mechanism,
                row["mechanism"],
            )
            return other is not None and other == formula and same_adduct

        return confirms

    # ------------------------------------------------------------ printing

    def _table(self, title: str, heads: list[str], rows: list[list]) -> None:
        self.say("")
        self.say(title)
        self.say("")
        self.say("| " + " | ".join(heads) + " |")
        self.say("|" + "---|" * len(heads))
        for row in rows:
            cells = {f"c{i}": value for i, value in enumerate(row)}
            self.say("| " + " | ".join(f"{{{c}}}" for c in cells) + " |", **cells)

    def _runs_table(self) -> None:
        def thin(counts: list[int | None]) -> list:
            fitted = [n for n in counts if n is not None]
            return [
                len(counts) - len(fitted),
                sum(n < THIN_ANCHORS for n in fitted),
                sum(n == MASS_ACCURACY_MIN_ANCHORS for n in fitted),
                f"{np.median(fitted):.0f}" if fitted else "-",
            ]

        self._table(
            "Runs: the widths in ppm, medians over the runs. Class: the class's "
            f"width stood in for a fit. Under {THIN_ANCHORS} and at "
            f"{MASS_ACCURACY_MIN_ANCHORS}: the width was fitted on so many anchors. "
            "Search: the same of the model the search ranked at.",
            [
                "set",
                "runs",
                "refitted",
                "floored",
                "fitted width",
                "scoring width",
                "class",
                f"under {THIN_ANCHORS}",
                f"at {MASS_ACCURACY_MIN_ANCHORS}",
                "anchors",
                "search class",
                f"search under {THIN_ANCHORS}",
                f"search at {MASS_ACCURACY_MIN_ANCHORS}",
                "search anchors",
            ],
            [
                [
                    p.name,
                    len(p.widths),
                    sum(w.refitted for w in p.widths),
                    sum(w.floored for w in p.widths),
                    _f(np.median([w.sigma for w in p.widths])),
                    _f(np.median([w.width for w in p.widths])),
                    *thin([w.anchors for w in p.widths]),
                    *thin([w.ranked_anchors for w in p.widths]),
                ]
                for p in self.parts
            ],
        )

    def _spread_table(self) -> None:
        body = []
        for p in self.parts:
            m0, iso = p.rows.where(p.rows.m0), p.rows.where(~p.rows.m0)
            confirmed = m0.where(m0.confirmed)
            for rows, lines, at, width in (
                (p.rows, "all committed", "run", p.rows.width),
                (iso, "isotope lines", "run", iso.width),
                (m0, "M0 committed", "run", m0.width),
                (m0, "M0 committed", "line", m0.line_width),
                (confirmed, "M0 confirmed", "run", confirmed.width),
                (confirmed, "M0 confirmed", "line", confirmed.line_width),
            ):
                s = spread(rows.error / width, rows.ion)
                if s is None:
                    continue
                body.append(
                    [
                        p.name,
                        lines,
                        at,
                        s.n,
                        s.ions,
                        _f(s.median),
                        _f(s.robust),
                        _f(s.plain),
                        _f(robust_spread(rows.error)),
                    ]
                )
        self._table(
            "Spread: the mass error less the run's centre, in widths. Width run: "
            "the run's. Width line: that widened by the line's S/N, as the fit "
            "score does. ppm: the robust spread of the errors themselves.",
            [
                "set",
                "rows",
                "width",
                "n",
                "ions",
                "median",
                "robust",
                "plain",
                "ppm",
            ],
            body,
        )
        for p in self.parts:
            z = p.rows.error / p.rows.width
            known = np.isfinite(p.rows.stored_z)
            off = int((np.abs(z[known] - p.rows.stored_z[known]) > 0.02).sum())
            self.say(
                "check {name}: {off} of {n} rows with a stored distance differ from "
                "it by over 0.02; {left} rows with no mass error left out; {bare} "
                "M0 rows with no S/N",
                name=p.name,
                off=off,
                n=int(known.sum()),
                left=p.left_out,
                bare=int((p.rows.m0 & ~np.isfinite(p.rows.snr)).sum()),
            )

    def _cost_table(self) -> None:
        body = []
        for p in self.parts:
            rows = p.rows.where(p.rows.confirmed)
            s = spread(rows.error / rows.line_width, rows.ion)
            if s is None:
                continue
            z = np.abs(rows.error / rows.line_width)
            bare = np.abs(rows.error / rows.bare_line_width)
            cells = [p.name, s.n]
            for band, bar, beyond in zip(BANDS, BAND_Z, s.beyond, strict=True):
                under = rows.fit < band
                cells += [
                    beyond,
                    _share(beyond, s.n),
                    _share(int((bare > bar).sum()), s.n),
                    _share(int(under.sum()), s.n),
                    _share(int((under & (z > bar)).sum()), s.n),
                ]
            body.append(cells)
        heads = ["set", "confirmed M0"]
        for band, bar in zip(BANDS, BAND_Z, strict=True):
            heads += [
                f"beyond {bar:.2f}",
                "%",
                "no 0.5 ppm %",
                f"fit under {band} %",
                "both %",
            ]
        normal = ", ".join(
            f"{100 * math.erfc(bar / math.sqrt(2)):.1f} % beyond {bar:.2f}"
            for bar in BAND_Z
        )
        self._table(
            "Cost of the bands: confirmed M0 rows beyond the distance where one "
            "line's mass term falls under the band, at the line's width. A width "
            f"equal to the scatter puts {normal}. No 0.5 ppm: at that width "
            "with the prediction's 0.5 ppm taken off. Fit: the row's whole fit score.",
            heads,
            body,
        )

    def _snr_table(self, population: str) -> None:
        body = []
        for p in self.parts:
            rows = p.rows.where(
                p.rows.confirmed if population == CONFIRMED else p.rows.m0
            )
            for b in snr_bins(rows):
                body.append(
                    [
                        p.name,
                        b.label,
                        b.n,
                        _f(b.robust),
                        _f(b.plain),
                        _f(b.score),
                        _f(b.score_bare),
                        _f(b.gate),
                        _f(b.gate_class),
                    ]
                )
        self._table(
            f"Scatter by S/N, {population} M0 rows, in ppm. Score law: the width "
            f"the fit judged at, with {MASS_SNR_K} / S/N in it. No 0.5 ppm: the "
            "same with the prediction's 0.5 ppm taken off. Gate law: 1.15 / sqrt(S/N). Gate, class: "
            "the class's width, widened by sqrt(15 / S/N) under 15.",
            [
                "set",
                "S/N",
                "n",
                "robust",
                "plain",
                "score law",
                "no 0.5 ppm",
                "gate law",
                "gate, class",
            ],
            body,
        )
