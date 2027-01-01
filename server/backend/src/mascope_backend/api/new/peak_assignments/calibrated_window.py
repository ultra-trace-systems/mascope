"""Each sample's calibrated window, and its batch's: a fact, with no verdict.

Peaky's level rules count a reading's competitors only inside the calibrated
window of the file it was read in: mu +- 3 sigma of the file's mass
calibration (its contract at ``v0.11.0b1``, section 5.1, and its ``MERGE.md``
section 3 step 1a for the pooled core). This records that window as Mascope
measures it, for the identification level to read (MAS-1634). Nothing reads it
yet, and it moves no row, tier or level (``docs/dev/assignment_levels.md``,
"The fact map").

**The core** (decision MAS-1710, 4A). A window rests on the rows the mass
gate's refit anchors on (``mass_gate.fit_run_mass_accuracy``): the committed
monoisotopic rows an isotopologue tracks (``mass_gate.corroboration_of``, read
off the row's ``mass_gate.corroborated_by``) and the source's own monoisotopic
lines under the calibrant cap (``mass_gate.anchoring_source_lines``). No grade
and no tier: peaky's core reads its engine's confidence, which the level may
not read. Unlike the refit, it keeps the contract's minimum and its trim.

**A sample's own window** (:func:`sample_window`). A sample calibrates alone
on :data:`CAL_MIN_N` anchors. mu and sigma are the median and the scaled MAD
of the errors within :data:`CORE_TRIM_PPM` of their median, all of them where
fewer than the minimum are; sigma is at least :data:`CAL_SIGMA_FLOOR_PPM`
(:func:`robust_centre`). The window is mu +- :data:`K_SIGMA` sigma, constant
over the mass range, and sigma is not widened: the measurement model's
``width_ppm`` adds the prediction's 0.5 ppm in quadrature and may follow a
mass trend, and this does neither.

**The batch** (:func:`batch_windows`), read by the batch's level stage over
what each sample's run recorded:

- **The pooled core**, on an Orbitrap batch only (:func:`pool_core`): the
  samples' carbon-bearing committed anchors, the source's lines left out; one
  row per distinct ion, the tallest; an ion only where it anchors in at least
  :data:`POOL_MIN_SAMPLES` samples. It calibrates on at least
  :data:`POOL_MIN_IONS` ions spanning at least :data:`POOL_MIN_SPAN_FRAC` of
  the batch's committed m/z range, by the same fit as a sample's own window.
- **A short sample** of a batch whose pool calibrates is lent a window: the
  run sigma where any sample calibrated alone, else the pooled sigma, about
  the median of its own anchors where it has :data:`CENTRE_MIN_ANCHORS`, else
  about the batch's centre (the run mu, else the pooled mu).
- **The run window** is the median of the windows of the samples that
  calibrated alone, and of the lent windows only where none did.
- **A short sample of a batch whose pool falls short** takes the median of its
  own anchors, else the run centre, and the run sigma.
- **No window** where no sample calibrated alone and the pool fell short too.
- **Per ionization mode** (:func:`batch_windows_by_mode`): an analysis batch
  holds both polarities, and its batch peaks are kept apart per mode. Each
  mode's windows are stated over its own samples alone, as a batch of that
  mode alone would state them: its pool, its run window and what it lends
  are none of the other mode's.

**Positions** (:func:`position`): an error's z in a window, ``(error - mu) /
sigma``, and whether it sits inside ``K_SIGMA``. A committed row records its
position in its own sample's window where the sample calibrated alone
(:func:`record_sample_window`); a batch peak its pooled m/z's in the run
window, and each member's in its sample's window, own or lent
(:func:`peak_window`).
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Optional

import numpy as np
from pyteomics.auxiliary import PyteomicsError

from mascope_backend.api.new.peak_assignments.batch_stage_records import (
    CALIBRATED_WINDOW_KEY,
    batch_checks_record_reads,
    is_stale,
)
from mascope_backend.api.new.peak_assignments.mass_gate import (
    SourceLineCap,
    anchoring_source_lines,
    is_committed,
    peak_mz,
)
from mascope_backend.api.new.peak_assignments.row_terms import ROLE_M0
from mascope_tools.composition.batch_checks import element_count
from mascope_tools.composition.ms2.subformula import ion_mz
from mascope_tools.composition.reagents import ion_mz as composition_ion_mz


#: The key the window is recorded under: in a committed row's provenance, in a
#: run's measurement model record, and in a batch peak's provenance.
CALIBRATED_WINDOW = CALIBRATED_WINDOW_KEY

#: The window's half-width, in sigma (the contract's ``K_SIGMA``).
K_SIGMA = 3.0
#: The anchors a sample calibrates alone on (the contract's ``CAL_MIN_N``).
CAL_MIN_N = 20
#: The least sigma a window takes, in ppm: a lucky-tight core must not put
#: every other reading outside it (the contract's ``CAL_SIGMA_FLOOR``).
CAL_SIGMA_FLOOR_PPM = 0.15
#: The errors a window is fitted over lie within this many ppm of their median.
CORE_TRIM_PPM = 2.0
#: The MAD's scale to a normal sigma.
MAD_SCALE = 1.4826
#: Distinct ions the pooled core needs (``calpool.POOL_MIN_IONS``).
POOL_MIN_IONS = 15
#: An ion enters the pool only where it anchors in this many samples.
POOL_MIN_SAMPLES = 2
#: The pooled core's m/z span, as a share of the batch's committed range.
POOL_MIN_SPAN_FRAC = 0.25
#: A lent window is centred on the sample's own anchors where it has this
#: many (``calpool.CENTRE_MIN_ROWS``).
CENTRE_MIN_ANCHORS = 15

#: The instrument class a batch is not pooled on (``get_instrument_type``).
TOF = "tof"

#: Where a sample's window comes from: its own anchors, lent by the batch's
#: pool, or the run's sigma about its centre where the pool fell short.
SOURCE_OWN = "own"
SOURCE_LENT = "lent"
SOURCE_RUN = "run"
#: Where a lent or run window's width comes from.
WIDTH_POOL = "pool"
WIDTH_RUN = "run"
#: Where a lent or run window's centre comes from.
CENTRE_OWN = "own"
CENTRE_BATCH = "batch"


def _finite(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def robust_centre(errors: Sequence[float], min_n: int) -> tuple[float, float, int]:
    """mu and sigma of a core's errors, and how many it kept: the median and
    the scaled MAD (sigma floored at :data:`CAL_SIGMA_FLOOR_PPM`) over the
    errors within :data:`CORE_TRIM_PPM` of their median, all of them where
    fewer than ``min_n`` are. The trim is about the median, not about zero:
    a source sitting 2 ppm off keeps its core."""
    values = np.asarray(errors, dtype=float)
    core = values[np.abs(values - np.median(values)) <= CORE_TRIM_PPM]
    if len(core) < min_n:
        core = values
    mu = float(np.median(core))
    sigma = max(float(MAD_SCALE * np.median(np.abs(core - mu))), CAL_SIGMA_FLOOR_PPM)
    return mu, sigma, len(core)


def position(error_ppm: Any, mu_ppm: Any, sigma_ppm: Any) -> Optional[dict]:
    """An error's position in a window: its z against the window's own sigma,
    not widened, and whether it sits within :data:`K_SIGMA` of the centre.
    None where the error or the window is missing."""
    error, mu, sigma = _finite(error_ppm), _finite(mu_ppm), _finite(sigma_ppm)
    if error is None or mu is None or sigma is None or sigma <= 0:
        return None
    z = (error - mu) / sigma
    return {"z": round(z, 2), "inside": abs(z) <= K_SIGMA}


# --- a sample's window ------------------------------------------------------------


def is_anchor(row: dict) -> bool:
    """Whether a committed row anchors the window: a monoisotopic commit an
    isotopologue tracks, with an error, as the refit takes it."""
    if row.get("role") != ROLE_M0 or not is_committed(row):
        return False
    provenance = row.get("provenance")
    gate = provenance.get("mass_gate") if isinstance(provenance, dict) else None
    return (
        isinstance(gate, dict)
        and bool(gate.get("corroborated_by"))
        and _finite(row.get("mz_error_ppm")) is not None
    )


def _pool_row(row: dict) -> Optional[list]:
    """A carbon-bearing anchor as the batch's pool reads it: its ion, m/z,
    error and height; None for any other."""
    ion = row.get("ion_formula")
    mz = peak_mz(row)
    if not ion or mz is None or element_count(row.get("assigned_formula"), "C") < 1:
        return None
    height = _finite(row.get("sample_peak_intensity")) or 0.0
    return [str(ion), round(mz, 6), round(float(row["mz_error_ppm"]), 4), height]


def sample_window(
    rows: Iterable[dict],
    reagent_lines: Sequence[dict] = (),
    source_line_cap: Optional[SourceLineCap] = None,
    instrument_type: Optional[str] = None,
) -> dict:
    """A sample's calibrated window, as its run records it.

    :param rows: The sample's judged rows.
    :param reagent_lines: The reagent pre-pass's rows, whose monoisotopic
        lines under the cap anchor it beside the commits.
    :param source_line_cap: The calibrant cap, or None for none.
    :param instrument_type: The sample's instrument class, which decides
        whether its batch pools.
    :return: A JSON-serializable record: the anchors it rests on, whether it
        calibrated alone and, where it did, mu and sigma; the median of its
        anchors, which centres a window it is lent; its committed m/z range
        and the rows its batch's pool may take (``pool_rows``: ion, m/z,
        error, height).
    """
    rows = list(rows)
    commits = [row for row in rows if is_anchor(row)]
    lines = anchoring_source_lines(reagent_lines, source_line_cap)
    errors = [float(row["mz_error_ppm"]) for row in commits + lines]
    committed_mz = [
        mz
        for row in rows
        if row.get("role") == ROLE_M0
        and is_committed(row)
        and (mz := peak_mz(row)) is not None
    ]
    record: dict = {
        "k_sigma": K_SIGMA,
        "min_anchors": CAL_MIN_N,
        "instrument": instrument_type,
        "anchors": len(errors),
        "commits": len(commits),
        "source_lines": len(lines),
        "calibrated_alone": len(errors) >= CAL_MIN_N,
        "anchor_median_ppm": (round(float(np.median(errors)), 4) if errors else None),
        "committed_mz": (
            [round(min(committed_mz), 6), round(max(committed_mz), 6)]
            if committed_mz
            else None
        ),
        "pool_rows": [found for row in commits if (found := _pool_row(row))],
    }
    if record["calibrated_alone"]:
        mu, sigma, kept = robust_centre(errors, CAL_MIN_N)
        record.update(
            mu_ppm=round(mu, 4), sigma_ppm=round(sigma, 4), trimmed=len(errors) - kept
        )
    return record


def record_sample_window(
    rows: list[dict],
    reagent_lines: Sequence[dict] = (),
    source_line_cap: Optional[SourceLineCap] = None,
    instrument_type: Optional[str] = None,
    inherited: Optional[dict] = None,
) -> dict:
    """Record a sample's calibrated window (:func:`sample_window`), and on
    each committed row and each anchoring source line what it is of it.

    Each row's provenance carries :data:`CALIBRATED_WINDOW`: ``anchor``,
    whether the window rests on it, and where the sample calibrated alone its
    :func:`position` in that window. A sample short of its own window has its
    rows' positions read by its batch (:func:`peak_window`), whose pool or run
    sigma it is then lent.

    :param inherited: A window another run recorded, which the rows are placed
        in instead of one fitted on their own anchors: a decoy arm's, its
        control's (``decoy.DecoyPlan.calibrated_window``). It rests on none of
        the rows, and none anchors it.
    :return: The window's record, for the run's measurement model record; an
        inherited one says so (``inherited``).
    """
    if inherited is not None:
        window = {**inherited, "inherited": "control"}
        anchoring: set[int] = set()
    else:
        window = sample_window(rows, reagent_lines, source_line_cap, instrument_type)
        anchoring = {
            id(row) for row in anchoring_source_lines(reagent_lines, source_line_cap)
        }
    mu, sigma = window.get("mu_ppm"), window.get("sigma_ppm")
    marked = [row for row in rows if is_committed(row)] + [
        row for row in reagent_lines if id(row) in anchoring
    ]
    for row in marked:
        fact: dict = {
            "anchor": inherited is None and (id(row) in anchoring or is_anchor(row))
        }
        found = position(row.get("mz_error_ppm"), mu, sigma)
        if found is not None:
            fact.update(found)
        provenance = row.get("provenance")
        if not isinstance(provenance, dict):
            provenance = {}
            row["provenance"] = provenance
        provenance[CALIBRATED_WINDOW] = fact
    return window


# --- the batch's windows ----------------------------------------------------------


def _window(mu: float, sigma: float, source: str, **where: str) -> dict:
    return {
        "mu_ppm": round(mu, 4),
        "sigma_ppm": round(sigma, 4),
        "source": source,
        **where,
    }


def committed_range(samples: Mapping[str, dict]) -> Optional[tuple[float, float]]:
    """The m/z range the batch's samples committed monoisotopic rows over."""
    ends = [
        end
        for record in samples.values()
        for end in (record.get("committed_mz") or ())
        if _finite(end) is not None
    ]
    return (min(ends), max(ends)) if ends else None


def pool_core(samples: Mapping[str, dict]) -> dict:
    """The batch's pooled core and whether it calibrates (``calpool``).

    :param samples: Each sample's window record (:func:`sample_window`), by id.
    :return: A JSON-serializable record: ``pooled`` (False on a TOF batch),
        ``calibrates`` with ``mu_ppm`` and ``sigma_ppm`` where it does, else
        ``reason``; the ions it holds, each with its m/z and error (the
        tallest row's) and the samples it anchors in; their span and the
        batch's committed range.
    """
    backed: dict[str, set[str]] = defaultdict(set)
    tallest: dict[str, tuple] = {}
    for sample_id in sorted(samples):
        for ion, mz, error, height in samples[sample_id].get("pool_rows") or ():
            backed[ion].add(sample_id)
            best = tallest.get(ion)
            if best is None or height > best[2]:
                tallest[ion] = (mz, error, height, sample_id)
    kept = sorted(
        (ion for ion, ids in backed.items() if len(ids) >= POOL_MIN_SAMPLES),
        key=lambda ion: (tallest[ion][0], ion),
    )
    span = (tallest[kept[0]][0], tallest[kept[-1]][0]) if kept else None
    batch_range = committed_range(samples)
    record: dict = {
        "pooled": not any(r.get("instrument") == TOF for r in samples.values()),
        "calibrates": False,
        "min_ions": POOL_MIN_IONS,
        "min_samples": POOL_MIN_SAMPLES,
        "min_span_frac": POOL_MIN_SPAN_FRAC,
        "candidate_ions": len(backed),
        "ions": [
            {
                "ion": ion,
                "mz": tallest[ion][0],
                "error_ppm": tallest[ion][1],
                "samples": sorted(backed[ion]),
            }
            for ion in kept
        ],
        "span": list(span) if span else None,
        "committed_range": list(batch_range) if batch_range else None,
    }
    if not record["pooled"]:
        record["reason"] = "tof"
        return record
    if len(kept) < POOL_MIN_IONS:
        record["reason"] = "too_few_ions"
        return record
    width = batch_range[1] - batch_range[0] if batch_range else 0.0
    if not (width > 0 and span[1] - span[0] >= POOL_MIN_SPAN_FRAC * width):
        record["reason"] = "too_narrow"
        return record
    mu, sigma, _ = robust_centre([tallest[ion][1] for ion in kept], POOL_MIN_IONS)
    record.update(calibrates=True, mu_ppm=round(mu, 4), sigma_ppm=round(sigma, 4))
    return record


def _median_window(windows: Iterable[dict]) -> Optional[tuple[float, float]]:
    windows = list(windows)
    if not windows:
        return None
    return (
        float(np.median([w["mu_ppm"] for w in windows])),
        float(np.median([w["sigma_ppm"] for w in windows])),
    )


def batch_windows(samples: Mapping[str, dict]) -> dict:
    """The batch's windows: the pooled core, each sample's window, and the
    run window (the module's docstring has the rules).

    :param samples: Each sample's window record (:func:`sample_window`), by id;
        a sample its run recorded none for is left out by the caller.
    :return: A JSON-serializable record: ``pool`` (:func:`pool_core`),
        ``windows`` by sample id (mu, sigma, ``source``, and for a window not
        its own where its ``width`` and ``centre`` come from), ``run_window``
        (mu, sigma, ``from`` the samples' own windows or the lent ones, and how
        many), and ``no_window``.
    """
    windows: dict[str, dict] = {}
    for sample_id, record in sorted(samples.items()):
        if record.get("calibrated_alone") and record.get("sigma_ppm"):
            windows[sample_id] = _window(
                record["mu_ppm"], record["sigma_ppm"], SOURCE_OWN
            )
    alone = _median_window(windows.values())
    short = sorted(sample_id for sample_id in samples if sample_id not in windows)
    pool = pool_core(samples)

    def own_centre(sample_id: str, least: int) -> Optional[float]:
        record = samples[sample_id]
        if (record.get("anchors") or 0) >= least:
            return _finite(record.get("anchor_median_ppm"))
        return None

    if pool["calibrates"]:
        width, width_from = (
            (alone[1], WIDTH_RUN) if alone else (pool["sigma_ppm"], WIDTH_POOL)
        )
        batch_centre = alone[0] if alone else pool["mu_ppm"]
        for sample_id in short:
            centre = own_centre(sample_id, CENTRE_MIN_ANCHORS)
            windows[sample_id] = _window(
                batch_centre if centre is None else centre,
                width,
                SOURCE_LENT,
                width=width_from,
                centre=CENTRE_BATCH if centre is None else CENTRE_OWN,
            )
    run = alone or _median_window(
        w for w in windows.values() if w["source"] == SOURCE_LENT
    )
    if run is not None and not pool["calibrates"]:
        # The contract's uncalibrated file of a calibrated batch: its own
        # centre where it has one, and the run sigma.
        for sample_id in short:
            centre = own_centre(sample_id, 1)
            windows[sample_id] = _window(
                run[0] if centre is None else centre,
                run[1],
                SOURCE_RUN,
                width=WIDTH_RUN,
                centre=CENTRE_BATCH if centre is None else CENTRE_OWN,
            )
    return {
        "k_sigma": K_SIGMA,
        "samples": len(samples),
        "calibrated_alone": sum(
            1 for w in windows.values() if w["source"] == SOURCE_OWN
        ),
        "pool": pool,
        "windows": windows,
        "run_window": (
            None
            if run is None
            else {
                "mu_ppm": round(run[0], 4),
                "sigma_ppm": round(run[1], 4),
                "from": SOURCE_OWN if alone else SOURCE_LENT,
                "samples": sum(
                    1
                    for w in windows.values()
                    if w["source"] == (SOURCE_OWN if alone else SOURCE_LENT)
                ),
            }
        ),
        "no_window": run is None,
    }


def batch_windows_by_mode(
    samples: Mapping[str, dict], mode_of: Mapping[str, Optional[str]]
) -> dict[Optional[str], dict]:
    """The batch's windows per ionization mode: :func:`batch_windows` over
    each mode's samples alone, as ``level_competitors.batch_level_spaces``
    states the level space.

    :param samples: Each sample's window record, by id; a sample its run
        recorded none for is left out by the caller.
    :param mode_of: Each sample's ionization mode, as its batch peaks name it
        (the first version of the setup); None for a sample of none.
    :return: Per mode, its windows with the mode's id, in the order its first
        sample comes in ``mode_of``; a mode none of whose samples recorded a
        window is left out.
    """
    by_mode: dict[Optional[str], dict[str, dict]] = {}
    for sample_id in mode_of:
        if sample_id in samples:
            by_mode.setdefault(mode_of[sample_id], {})[sample_id] = samples[sample_id]
    return {
        mode: {"ionization_mode_id": mode, **batch_windows(group)}
        for mode, group in by_mode.items()
    }


# --- a batch peak's position ------------------------------------------------------

#: Radical marks an ion formula may end in after its sign (``'C7H8+.'``).
_RADICAL_MARKS = ".\u2022\u00b7"


def _exact_mz(ion_formula: Optional[str]) -> Optional[float]:
    """The exact m/z of a batch peak's ion, or None where it has none.

    The MS2 module's reader comes first: it reads isotope labels such as
    ``[15N]`` and checks a radical mark. It knows only the organic elements
    and the halogens, so an adduct of Na, K, Li, Ag or any other element is
    read off its composition instead, at its signs' charge, as
    ``batch_known_species`` reads one. A label in brackets that reader refused
    is left without a mass rather than read as its plain element.
    """
    if not ion_formula:
        return None
    try:
        return ion_mz(ion_formula)
    except ValueError:
        pass
    body = ion_formula.strip().rstrip(_RADICAL_MARKS)
    composition = body.rstrip("+-")
    signs = body[len(composition) :]
    charge = signs.count("+") - signs.count("-")
    if not charge or "[" in composition:
        return None
    try:
        return composition_ion_mz(composition, charge)
    except PyteomicsError:  # an element with no mass on record
        return None


def peak_window(
    ion_formula: Optional[str],
    member_mz: Mapping[str, float],
    batch: dict,
) -> Optional[dict]:
    """A batch peak's position in the run window at its pooled m/z, and each
    member's in its own sample's window, for the peak's ion.

    :param ion_formula: The batch peak's consensus ion.
    :param member_mz: Each member's m/z, by sample id.
    :param batch: The batch's windows (:func:`batch_windows`).
    :return: A JSON-serializable record: the pooled m/z (the members'
        median), its error from the ion's m/z, its position in the run window
        (none where the batch has none) and each member's by sample id; None
        where the ion has no m/z or no member has one.
    """
    exact = _exact_mz(ion_formula)
    found = {sid: mz for sid, mz in member_mz.items() if _finite(mz) is not None}
    if not found or exact is None or exact <= 0:
        return None

    def error_of(mz: float) -> float:
        return (mz - exact) / exact * 1e6

    pooled = float(np.median(list(found.values())))
    run = batch.get("run_window") or {}
    record: dict = {
        "pooled_mz": round(pooled, 6),
        "error_ppm": round(error_of(pooled), 4),
    }
    at_run = position(error_of(pooled), run.get("mu_ppm"), run.get("sigma_ppm"))
    if at_run is not None:
        record.update(at_run)
    windows = batch.get("windows") or {}
    record["members"] = {
        sid: at
        for sid, mz in sorted(found.items())
        if sid in windows
        and (
            at := position(
                error_of(mz), windows[sid]["mu_ppm"], windows[sid]["sigma_ppm"]
            )
        )
        is not None
    }
    return record


def calibrated_window_record_of(anchor: Any, *, stale: bool = False) -> Optional[dict]:
    """The window record a batch peak carries under
    ``provenance.calibrated_window``, or None; a stale one is left out unless
    asked for (``batch_peaks.kept_record``)."""
    provenance = getattr(anchor, "provenance", None)
    record = provenance.get(CALIBRATED_WINDOW) if isinstance(provenance, dict) else None
    if isinstance(record, dict) and "pooled_mz" in record:
        return record if stale or not is_stale(record) else None
    return None


def standing_calibrated_window_record(anchor: Any) -> Optional[dict]:
    """The window record a batch peak carries, where it was read for the
    peak's consensus reading (its ion, formula and mechanism); None
    otherwise. The consensus keeps it while it names that reading
    (``batch_peaks.compute_consensus``)."""
    record = calibrated_window_record_of(anchor)
    if record is None or not batch_checks_record_reads(
        record,
        getattr(anchor, "consensus_ion_formula", None),
        getattr(anchor, "consensus_formula", None),
        getattr(anchor, "ionization_mechanism_id", None),
    ):
        return None
    return record


__all__ = [
    "CALIBRATED_WINDOW",
    "CAL_MIN_N",
    "CAL_SIGMA_FLOOR_PPM",
    "CENTRE_MIN_ANCHORS",
    "K_SIGMA",
    "POOL_MIN_IONS",
    "POOL_MIN_SAMPLES",
    "POOL_MIN_SPAN_FRAC",
    "batch_windows",
    "batch_windows_by_mode",
    "calibrated_window_record_of",
    "committed_range",
    "is_anchor",
    "peak_window",
    "pool_core",
    "position",
    "record_sample_window",
    "robust_centre",
    "sample_window",
    "standing_calibrated_window_record",
]
