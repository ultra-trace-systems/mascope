"""The batch ledger's terms: what its records and its consensus are written in.

The tolerances and the continuity pass's gates, the partition, the member
row's codes, the anchors and the fold (:func:`fold_in_sample`), the candidate
registry, and the :class:`Consensus` a batch peak is rolled up to.

Split from ``batch_peaks``, which re-exports every public name here, so
``from ...batch_peaks import AnchorSet`` keeps working. The lowest of its five
modules: it imports none of the others, and it is pure, as they are. The vote
that fills a :class:`Consensus` in is ``batch_peaks.compute_consensus``.
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

from mascope_backend.api.new.peak_assignments.tiers import TIER_RANK, TIER_UNASSIGNED


# --- tolerances ---------------------------------------------------------------

#: Extra half-window added to the resolution half-FWHM to absorb residual
#: per-sample calibration drift (ppm). Small on a well-calibrated Orbitrap;
#: matters for TOF / long runs.
DEFAULT_DRIFT_MARGIN_PPM = 2.0

# --- consensus ----------------------------------------------------------------

#: Minimum vote weight for any assigned member, so a real-but-weak fit still counts.
WEIGHT_FLOOR = 1e-3
#: Evidence-share gap below which the top-two consensus formulas are called a tie.
CONSENSUS_TIE_TOL = 0.10
#: Assigned-member agreement below which the batch peak is flagged ambiguous
#: (likely a co-eluting blend or a mass-degenerate pair).
AMBIGUOUS_SUPPORT = 0.5

#: The per-sample role a member carries when it is an isotopologue of
#: another peak in the same sample. Spelled again here rather than imported from
#: the assignment engine: this module is pure, and the engine pulls in pandas,
#: numpy and the database id helper. A unit test holds the two spellings in step.
ROLE_ISO_CHILD = "iso_child"
ROLE_M0 = "M0"
ROLE_UNASSIGNED = "unassigned"
ROLE_REAGENT = "reagent"
ROLE_ARTIFACT = "artifact"

#: The roles a pre-pass claims a peak for, in the order a tie between them is
#: settled: the source's own ion and the detector's ringing. A member carrying
#: one carries no formula, and an anchor whose members are such rows is read by
#: the role (:func:`compute_consensus`) rather than as a peak nothing explained.
SOURCE_ROLES = (ROLE_REAGENT, ROLE_ARTIFACT)


# --- continuity: the ratio-stability pass (step 4.11) ---------------------------
#
# The gates and thresholds of ``continuity.py``, the pass that reads the
# within-sample ratio of two related batch peaks across the batch. Each is a
# first-principles starting point (the continuity design, section 1.4, in git
# history before 2026-10-22), marked provisional. Step 4.13 read them on the
# testbed's time-ordered batches on 2026-11-14 and moved none: the spreads split
# where isotope statistics would, but most drifts follow the parent's level
# rather than time, which no constant separates (#3233; the assignment plan,
# step 4.13). The grade is display-only: no tier, reason or level reads it.

#: The two kinds of pair a ratio is read for: an M0 and one of its isotope
#: lines (the ratio is fixed by isotopic abundance), and two channels of one
#: neutral (the ratio is fixed by the source's chemistry).
PAIR_ISOTOPOLOGUE = "isotopologue"
PAIR_ADDUCT = "adduct"

#: Provisional. The fewest samples both members of a pair must count in for
#: any grade: under six a median absolute deviation is not a spread estimate.
MIN_PAIRED_SAMPLES = 6
#: Provisional. The fewest distinct acquisition times those samples must span:
#: the segments of one file share its timestamp, and six of them are one time
#: point, not six. Also what keeps a wash, which the metric knows nothing of,
#: from passing for a series.
MIN_DISTINCT_TIMES = 5
#: Provisional. The fewest samples the drift test runs on: a slope over seven
#: points is not a trend. A pair graded on fewer is never ``stable``.
MIN_DRIFT_SAMPLES = 8
#: Provisional. The drift's monotonicity leg: Spearman's |rho| between the log
#: ratio and the acquisition order.
RHO_DRIFT = 0.6
#: Provisional. The drift's effect-size leg: the end-to-end change of the log
#: ratio over the pair's time span, |Theil-Sen slope x span|. A 1.5x change in a
#: fixed isotope ratio is chemically loud; an adduct ratio legitimately moves
#: more (ln 2).
DRIFT_LOG_RED: dict[str, float] = {
    PAIR_ISOTOPOLOGUE: math.log(1.5),
    PAIR_ADDUCT: math.log(2.0),
}
#: Provisional. The spread, 1.4826 x MAD of the log ratio, at or under which a
#: pair whose drift was tested reads as ``stable``: isotope physics pins the
#: ratio tighter than source chemistry pins an adduct partition.
SPREAD_STABLE: dict[str, float] = {PAIR_ISOTOPOLOGUE: 0.15, PAIR_ADDUCT: 0.25}
#: Provisional. The spread at or above which the ratio jumps rather than
#: scatters: roughly a factor-of-1.65 typical swing.
SPREAD_RED = 0.50
#: Provisional. The pairs an anchor's detail lists, alarm first and then the
#: best supported. A display cap only: the anchor's grade reads every pair.
MAX_PAIRS_PER_ANCHOR = 4
#: Provisional. The pairs one pass grades. The rest are left ungraded and their
#: anchors marked ``partial``, so a truncated batch reads as truncated.
MAX_PAIRS_PER_BATCH = 20_000
#: Provisional. The time-ordering gate of an ANALYSIS batch: its largest gap
#: between distinct acquisition times may be at most this many times the median
#: gap. An ACQUISITION batch, made per day of continuous acquisition, is
#: time-ordered by construction. Not the water ladder's
#: ``water_ladder.SEGMENT_GAP_FACTOR`` (5): that one cuts a batch into segments
#: read one by one, and only past an hour as well; this one refuses the whole
#: batch for the continuity pass, so it lets a longer gap through.
TIME_ORDER_GAP_FACTOR = 10

#: Whether a fold runs the pass after it commits. Off: the pass runs from its
#: endpoint and at a rebuild's end only. A fold-triggered pass may cost about what
#: the fold it follows does, 10 s and 500 MB at the ceiling of order 10^5 batch
#: peaks; step 4.13 measured 43 s and over 1 GB there (3.7 s at most on the
#: testbed's batches), so the trigger stays off until the pass meets that budget
#: (#3234; the assignment plan, step 4.13).
CONTINUITY_ON_FOLD = False

#: A pair's grade, and an anchor's, which is its most alarming pair's. ``red``:
#: the ratio drifts while nothing says the two traces co-vary, or it jumps.
#: ``drift``: it drifts and the batch's co-variation reading (step 4.2) says the
#: two traces co-vary - the source's chemistry moved and the assignment stands.
#: ``stable``: it holds. ``inconclusive``: tested, and none of these.
#: ``insufficient``: too few samples or times for any reading.
GRADE_RED = "red"
GRADE_DRIFT = "drift"
GRADE_STABLE = "stable"
GRADE_INCONCLUSIVE = "inconclusive"
GRADE_INSUFFICIENT = "insufficient"
#: Every grade, the most alarming first: an anchor takes the first its pairs
#: hold.
CONTINUITY_GRADES = (
    GRADE_RED,
    GRADE_DRIFT,
    GRADE_STABLE,
    GRADE_INCONCLUSIVE,
    GRADE_INSUFFICIENT,
)


# --- the partition ----------------------------------------------------------------

#: The instrument type whose batch peaks are in each intensity unit. A batch's
#: anchors are partitioned by ionization mode and by instrument type, and the
#: unit an anchor is stamped with when it is minted is what records the second:
#: an Orbitrap member's intensity is a height and a TOF member's an area, so
#: the two never share an anchor or a trace.
INSTRUMENT_TYPE_BY_INTENSITY_VARIABLE: dict[str, str] = {
    "sum_peak_heights": "orbi",
    "sum_peak_areas": "tof",
}


def instrument_type_of(intensity_variable: Optional[str]) -> Optional[str]:
    """The instrument type (``orbi`` or ``tof``) of the partition an anchor in
    ``intensity_variable`` belongs to; None for a unit no instrument names."""
    return INSTRUMENT_TYPE_BY_INTENSITY_VARIABLE.get(intensity_variable)


def is_isotope_line(anchor: Any) -> bool:
    """Whether an anchor is known to read an isotope line: another batch peak's
    (``isotopologue_of``), or an ion that names its isotope in brackets
    (``[13C]C9H15+``). An anchor with no ion is not known to be one.

    The readers that also take unassigned anchors (the series walk's targets,
    the co-variation reading's traces, the known species) leave out what this
    names; the readers that need the line to be an ion's own read
    :func:`is_monoisotopic`.

    :param anchor: A ``BatchPeak`` row or anything with its
        ``consensus_ion_formula`` and ``isotopologue_of``.
    """
    ion = anchor.consensus_ion_formula
    return bool(anchor.isotopologue_of) or (bool(ion) and "[" in ion)


def is_monoisotopic(anchor: Any) -> bool:
    """Whether an anchor reads an ion's monoisotopic line: an ion that names no
    isotope, and no other batch peak's isotope line (:func:`is_isotope_line`).
    An anchor with no ion is not: nothing is known about it.

    :param anchor: A ``BatchPeak`` row or anything with its
        ``consensus_ion_formula`` and ``isotopologue_of``.
    """
    return bool(anchor.consensus_ion_formula) and not is_isotope_line(anchor)


# --- the member row's codes -----------------------------------------------------

#: A member stores its tier as a ``smallint``: the tier's rank, so the code
#: compares the way the engine compares tiers (higher is more confident).
TIER_CODES: dict[str, int] = dict(TIER_RANK)
TIER_NAMES: dict[int, str] = {code: tier for tier, code in TIER_CODES.items()}

#: A member stores its per-sample role as a ``smallint`` too. Order is
#: arbitrary but fixed: a code, once written, means one role for good.
ROLE_CODES: dict[str, int] = {
    ROLE_UNASSIGNED: 0,
    ROLE_M0: 1,
    ROLE_ISO_CHILD: 2,
    ROLE_REAGENT: 3,
    ROLE_ARTIFACT: 4,
}
ROLE_NAMES: dict[int, str] = {code: role for role, code in ROLE_CODES.items()}


def tier_code(tier: Optional[str]) -> Optional[int]:
    """The stored code of a tier name; ``None`` for no tier or an unknown one."""
    return TIER_CODES.get(tier) if tier is not None else None


def tier_name(code: Optional[int]) -> Optional[str]:
    """The tier name a stored code means; ``None`` for no code or an unknown one."""
    return TIER_NAMES.get(code) if code is not None else None


def role_code(role: Optional[str]) -> Optional[int]:
    """The stored code of a role name; ``None`` for no role or an unknown one."""
    return ROLE_CODES.get(role) if role is not None else None


def role_name(code: Optional[int]) -> Optional[str]:
    """The role name a stored code means; ``None`` for no code or an unknown one."""
    return ROLE_NAMES.get(code) if code is not None else None


def mz_delta_ppm(mz: float, anchor_mz: float) -> float:
    """A member's offset from its anchor's frozen m/z, in ppm - what the member
    stores in place of its absolute m/z. Single precision suffices: an offset
    of tens of ppm carried to seven significant digits places the peak to well
    below the precision the peak file itself carries."""
    return (mz - anchor_mz) / anchor_mz * 1e6


def mz_from_delta(anchor_mz: float, delta_ppm: Optional[float]) -> float:
    """The absolute m/z a member's stored offset recovers to; the anchor's own
    m/z when the member carries none."""
    return anchor_mz * (1.0 + (delta_ppm or 0.0) / 1e6)


def resolution_adaptive_tol_ppm(
    mz: float,
    resolution: Optional[float],
    drift_margin_ppm: float = DEFAULT_DRIFT_MARGIN_PPM,
) -> float:
    """Membership half-window (ppm) for an anchor created at ``mz``.

    Half the peak FWHM at this m/z (``FWHM_ppm = 1e6 / R``) plus a calibration-drift
    margin. Falls back to the margin alone when no resolution is available.
    """
    half_fwhm_ppm = (0.5 * 1e6 / resolution) if resolution and resolution > 0 else 0.0
    return half_fwhm_ppm + drift_margin_ppm


# --- anchors ------------------------------------------------------------------


@dataclass
class Anchor:
    """A frozen cross-sample m/z anchor (one batch peak)."""

    batch_peak_id: str
    mz: float
    tol_ppm: float
    #: Minted at a target ion's m/z rather than at the minting peak's own
    #: (:func:`fold_in_sample`'s ``seed_of``).
    seeded: bool = False


def _peak_mz(peak: Any) -> float:
    if isinstance(peak, dict):
        return float(peak["mz"])
    return float(peak.mz)


class AnchorSet:
    """A sorted, append-only set of frozen anchors for one (batch, ionization mode).

    ``find`` snaps an m/z to the nearest anchor whose *own* frozen tolerance
    contains it; ``add`` inserts a new anchor keeping the set sorted. Existing
    anchors are never moved or removed here -- the append-only invariant.
    """

    def __init__(self, anchors: Iterable[Anchor] = ()) -> None:
        self._anchors: list[Anchor] = sorted(anchors, key=lambda a: a.mz)
        self._mzs: list[float] = [a.mz for a in self._anchors]

    def __len__(self) -> int:
        return len(self._anchors)

    def anchors(self) -> list[Anchor]:
        return list(self._anchors)

    def get(self, index: int) -> Anchor:
        return self._anchors[index]

    def find(self, mz: float) -> Optional[int]:
        """Index of the nearest anchor whose frozen tolerance contains ``mz``,
        or ``None`` if no anchor is within tolerance."""
        mzs = self._mzs
        if not mzs:
            return None
        j = bisect.bisect_left(mzs, mz)
        best: Optional[int] = None
        best_d: Optional[float] = None
        for k in (j - 1, j):
            if 0 <= k < len(self._anchors):
                a = self._anchors[k]
                d = abs(a.mz - mz) / a.mz * 1e6
                if d <= a.tol_ppm and (best_d is None or d < best_d):
                    best, best_d = k, d
        return best

    def add(self, anchor: Anchor) -> Anchor:
        i = bisect.bisect_left(self._mzs, anchor.mz)
        self._mzs.insert(i, anchor.mz)
        self._anchors.insert(i, anchor)
        return anchor


@dataclass
class FoldedPeak:
    """One peak folded into a batch peak during :func:`fold_in_sample`."""

    batch_peak_id: str
    peak: Any
    is_new_anchor: bool
    mz_error_ppm: float


def fold_in_sample(
    anchor_set: AnchorSet,
    peaks: Iterable[Any],
    *,
    new_id: Callable[[], str],
    tol_fn: Callable[[float], float],
    seed_of: Optional[Callable[[Any], Optional[float]]] = None,
) -> list[FoldedPeak]:
    """Fold one sample's peaks into ``anchor_set`` (append-only).

    Each peak joins the nearest in-tolerance existing anchor or mints a new one
    (``anchor_set`` is extended in place). Peaks are processed in ascending m/z so
    an anchor minted earlier in the sample is visible to later peaks. One member
    per anchor per sample: on a contested anchor the nearest peak wins and the
    other is dropped (two peaks within half-FWHM in one sample are effectively the
    same m/z -- a split/satellite).

    A new anchor sits at the minting peak's m/z, unless ``seed_of`` names a
    seed for that peak: the m/z of the target ion the sample's run assigned
    the peak's line to. The anchor is then minted at the seed instead, marked
    ``seeded``, so the target's trace sits at the ion's m/z rather than where
    this sample's calibration put it. Only where the evidence allows: the
    peak has to lie inside the window an anchor at the seed would carry, and
    no anchor may already hold the seed, as two anchors whose windows hold
    one m/z would split its trace. Otherwise the anchor sits at the peak, as
    with no seed. A target no sample's peak was assigned to mints nothing.
    Either way the minting peak holds the anchor in its own sample: a later
    peak of the sample that lands in the same window is the contested one,
    as it would be beside an anchor at the minting peak.

    :param new_id: zero-arg factory for a fresh ``batch_peak_id``.
    :param tol_fn: ``mz -> tol_ppm`` for a NEW anchor created at that m/z.
    :param seed_of: ``peak -> m/z or None``, the seed a peak would mint at.
    :returns: one :class:`FoldedPeak` per anchor that received a member this sample.
    """
    ordered = sorted(peaks, key=_peak_mz)
    claimed: dict[str, FoldedPeak] = {}
    for p in ordered:
        mz = _peak_mz(p)
        idx = anchor_set.find(mz)
        if idx is None:
            anchor = anchor_set.add(
                _minted_anchor(anchor_set, p, mz, new_id, tol_fn, seed_of)
            )
            # Distance 0 whatever the seed: the peak that minted the anchor
            # wins its own sample's contest for it.
            claimed[anchor.batch_peak_id] = FoldedPeak(
                anchor.batch_peak_id, p, True, 0.0
            )
            continue
        anchor = anchor_set.get(idx)
        d = abs(anchor.mz - mz) / anchor.mz * 1e6
        prev = claimed.get(anchor.batch_peak_id)
        if prev is None or d < prev.mz_error_ppm:
            is_new = prev.is_new_anchor if prev is not None else False
            claimed[anchor.batch_peak_id] = FoldedPeak(
                anchor.batch_peak_id, p, is_new, d
            )
    return list(claimed.values())


def _minted_anchor(
    anchor_set: AnchorSet,
    peak: Any,
    mz: float,
    new_id: Callable[[], str],
    tol_fn: Callable[[float], float],
    seed_of: Optional[Callable[[Any], Optional[float]]],
) -> Anchor:
    """The anchor a peak at ``mz`` that no anchor holds mints: at its seed
    where :func:`fold_in_sample`'s rule allows one, otherwise at ``mz``."""
    seed = seed_of(peak) if seed_of is not None else None
    if seed is not None:
        seed_tol = tol_fn(seed)
        if abs(mz - seed) / seed * 1e6 <= seed_tol and anchor_set.find(seed) is None:
            return Anchor(new_id(), seed, seed_tol, seeded=True)
    return Anchor(new_id(), mz, tol_fn(mz))


# --- candidates ---------------------------------------------------------------

#: Keys of one entry in ``BatchPeak.candidates``: the identity of an assignment
#: a member can point at, and nothing that varies per member (fit, tier and
#: intensity stay on the member row, where the vote reads them). An entry may
#: also say where the identity came from (``source``) and what a reference
#: list calls its formula (``listing``, ``listing.reference_listing``); neither
#: is part of the match.
CANDIDATE_KEYS = ("formula", "ion_formula", "ionization_mechanism_id")


def candidate_index(
    candidates: list[dict],
    formula: str,
    ion_formula: Optional[str],
    ionization_mechanism_id: Optional[str],
    source: Optional[str] = None,
    listing: Optional[dict] = None,
    target_compound_id: Optional[str] = None,
) -> int:
    """Index of the candidate (``formula``, ``ion_formula``, mechanism) in
    ``candidates``, appending it when absent.

    The list is the anchor's registry of every assignment identity its members
    have carried, and member rows reference it by position - so it is
    **append-only**: an entry is never removed or reordered while a member may
    point at it, and a re-fold that no longer needs an entry leaves it in
    place. ``candidates`` is extended in place; the caller persists it.

    :param candidates: The anchor's registry, in stored order.
    :param formula: The member's neutral formula.
    :param ion_formula: The member's ion formula, or None.
    :param ionization_mechanism_id: The member's mechanism, or None.
    :param source: Where the identity came from (``database``, ``untargeted``,
        ``manual``), recorded on a NEW entry only - the first member to bring
        an identity names its source, and a later member with the same
        identity from elsewhere does not rewrite it. Not part of the match.
    :param listing: What a reference list calls the formula, where the member
        matched it from one (``listing.reference_listing``). Recorded on a new
        entry, and on an existing entry that has none - a member of the search
        may have brought the identity first, and a later member matching it
        from a list says the list holds it. An entry that has one keeps it, as
        it keeps its source. Such an entry is replaced by a copy rather than
        written into, so a registry copied out of a loaded row leaves the
        row's own value alone and compares unequal to it. Not part of the
        match.
    :param target_compound_id: The target compound the member was matched to,
        where it came from the target library. Recorded as ``listing`` is: on a
        new entry, and on an existing entry that has none. So an entry keeps
        the first member's compound, and an isomer a later member matched
        through the same ion is not on it: each member keeps its own
        (``BatchPeakOccurrence.target_compound_id``), and the entry's answers
        only for a member whose own the fold did not read - folded before it
        kept one, or re-pointed since (``target_read`` false;
        ``fold_view.member_target_id``, ``listing.consensus_target_id``). A
        member the fold read that matched none names none. Not part of the
        match.
    :return: The position the member's row should name.
    """
    for index, entry in enumerate(candidates):
        if (
            entry.get("formula") == formula
            and entry.get("ion_formula") == ion_formula
            and entry.get("ionization_mechanism_id") == ionization_mechanism_id
        ):
            added = {}
            if listing is not None and not entry.get("listing"):
                added["listing"] = listing
            if target_compound_id is not None and not entry.get("target_compound_id"):
                added["target_compound_id"] = target_compound_id
            if added:
                candidates[index] = {**entry, **added}
            return index
    entry = {
        "formula": formula,
        "ion_formula": ion_formula,
        "ionization_mechanism_id": ionization_mechanism_id,
    }
    if source is not None:
        entry["source"] = source
    if listing is not None:
        entry["listing"] = listing
    if target_compound_id is not None:
        entry["target_compound_id"] = target_compound_id
    candidates.append(entry)
    return len(candidates) - 1


def resolve_candidate(candidates: Optional[list], index: Optional[int]) -> dict:
    """The registry entry a member's index names, or ``{}`` when it names none:
    an unassigned member, an anchor with no registry, or an index the list does
    not reach.

    :param candidates: The anchor's registry, as stored (may be None).
    :param index: The member's ``candidate`` column (may be None).
    :return: The entry, or an empty dict.
    """
    if index is None or not candidates or index < 0 or index >= len(candidates):
        return {}
    entry = candidates[index]
    return entry if isinstance(entry, dict) else {}


# --- consensus ----------------------------------------------------------------


@dataclass
class Consensus:
    """Rolled-up formula/tier for a batch peak (maps onto ``BatchPeak`` columns)."""

    consensus_formula: Optional[str] = None
    consensus_ion_formula: Optional[str] = None
    ionization_mechanism_id: Optional[str] = None
    consensus_tier: str = TIER_UNASSIGNED
    #: The role accounting for an anchor most of whose members a pre-pass
    #: claimed (``reagent``, ``artifact``), or None; the tier stays
    #: ``unassigned`` beside it.
    consensus_role: Optional[str] = None
    best_fit_score: Optional[float] = None
    support_fraction: Optional[float] = None
    n_present: int = 0
    is_ambiguous: bool = False
    #: Brightest member, in the batch peak's own intensity unit.
    max_intensity: Optional[float] = None
    #: The batch peak this one is an isotopologue of, or None.
    isotopologue_of: Optional[str] = None
    alternatives: list[dict] = field(default_factory=list)
    provenance: dict = field(default_factory=dict)


def _member(m: Any, key: str, default=None):
    if isinstance(m, dict):
        return m.get(key, default)
    return getattr(m, key, default)
