"""A row's predicted envelope, and the rules that read a neighbour's lines.

Split out of :mod:`tiering`, whose docstring says what each rule asks and
what it was worth on the gate: :func:`predicted_envelope`, which every rule
that reads a line asks, and the ``envelope_neighbour`` and ``envelope_claim``
rules. The row surgery of a claim is :mod:`envelope_claims`'.
"""

from __future__ import annotations

import bisect
from collections import Counter, defaultdict
from collections.abc import Callable
from typing import Any, Iterable

import numpy as np

from mascope_backend.api.new.peak_assignments import envelope_memo
from mascope_backend.api.new.peak_assignments.engine import tier_under_ceiling
from mascope_backend.api.new.peak_assignments.envelope_claims import (
    ClaimedLine,
    EnvelopeClaim,
    claimed_tier,
)
from mascope_backend.api.new.peak_assignments.mass_gate import (
    TRACKING_UNTRACKED,
    UNREAD_LINE,
    SpectrumLines,
    tracking_of,
)
from mascope_backend.api.new.peak_assignments.row_evidence import is_corroborated
from mascope_backend.api.new.peak_assignments.row_evidence import (
    provenance_of as _provenance,
)
from mascope_backend.api.new.peak_assignments.row_terms import ROLE_ISO_CHILD, ROLE_M0
from mascope_backend.api.new.peak_assignments.tier_reasons import (
    _HELD_SENTENCES,
    ENVELOPE_HEIGHT_TOLERANCE,
    HELD_CORROBORATED,
    HELD_LINE_TAKEN,
    HELD_NEIGHBOUR_NOT_ASSIGNED,
    HELD_UNTRACKED,
    REASON_ENVELOPE_CLAIM,
    REASON_ENVELOPE_NEIGHBOUR,
    _reason,
    held_for_its_one_peak,
)
from mascope_backend.api.new.peak_assignments.tiers import TIER_ASSIGNED, TIER_CANDIDATE
from mascope_tools.composition.diagnostic_isotopologues import ion_charge
from mascope_tools.composition.line_model import (
    anchor_on_monoisotopic,
    height_within,
    predict_resolved_isotopes,
)


def envelope_neighbours(
    m0_rows: list[dict],
    *,
    mz_tolerance_ppm: float,
    abundance_floor: float,
    resolution: Callable[[float], float] | None = None,
) -> dict[str, dict]:
    """Which committed rows sit on a line another committed row predicts.

    Decision 11's rider. Two committed readings a mass apart that is exactly one
    of the first one's isotope spacings are not independent claims: the second
    peak is the line the first one's envelope already accounts for, and
    committing a compound on it says the spectrum holds two things where the
    evidence holds one.

    The envelope has to be predicted here rather than read off the ledger. A
    predicted line that landed on a peak ANOTHER reading had already claimed
    never became an isotopologue row - peaks are claimed once - so by the time
    the ledger exists the collision is exactly the thing that was dropped.

    Height is what makes the rule a rule rather than a mass coincidence. A
    spectrum is dense enough that some committed peak sits one 13C spacing above
    another most of the time; what distinguishes an isotope line from a compound is
    that the line is no taller than its prediction. Without that test the
    rule takes more rows the reference confirms than rows it does not: on the
    step 2.3 ledgers it flags 342 of set B's rows and 203 are confirmed.

    :param m0_rows: The run's committed monoisotopic rows.
    :param mz_tolerance_ppm: The matcher's own window, so a line this claims
        would have been claimed by the targeted matcher too.
    :param abundance_floor: How deep an envelope is predicted, relative to the
        ion's own line - the run's own floor.
    :param resolution: The file's resolving power as a function of m/z, or None
        where the run could read none; with it a line is one peak of the file
        (:func:`predicted_envelope`).
    :return: Peak assignment id -> the neighbour and line explaining it.
    """
    ordered = sorted(m0_rows, key=lambda row: float(row.get("sample_peak_mz") or 0.0))
    mzs = [float(row.get("sample_peak_mz") or 0.0) for row in ordered]
    found: dict[str, dict] = {}
    for owner in ordered:
        # Only a reading the run stands behind predicts lines that can take
        # another row's tier. The line's height comes from the owner's formula -
        # its carbon count, its halogens - and a formula below assignability is
        # one whose envelope the run itself does not believe. Measured on the
        # gate before this condition, those owners took 52 of the rule's 218
        # rows and were wrong on 4 of them, the rule's worst precision by owner
        # tier (assigned owners: 1 of 76). Read under the mass gate's ceiling,
        # the one cap that can take an owner under candidate, so the rule reads
        # the owner the same before and after that gate's cap.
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
                # A reading is never its own isotope line. Nothing in THIS module
                # makes that true: it holds because every substitution the
                # predictor returns adds mass, so a line cannot land back on the
                # peak it was predicted from - a fact of `predict_isotopes` two
                # modules away, and the reason to state it here rather than rely
                # on it. Keyed on the peak so that two rows committed on ONE
                # peak, which an imported ledger may hold, are also not read as
                # each other's line.
                if candidate.get("sample_peak_id") == owner.get("sample_peak_id"):
                    continue
                key = str(candidate.get("peak_assignment_id"))
                if key in found:
                    continue
                intensity = float(candidate.get("sample_peak_intensity") or 0.0)
                if not height_within(
                    intensity,
                    owner_intensity * share,
                    at_most=ENVELOPE_HEIGHT_TOLERANCE,
                ):
                    continue
                found[key] = {
                    "neighbour": str(owner.get("peak_assignment_id")),
                    "neighbour_formula": owner.get("assigned_formula"),
                    "line": labels[index],
                    "line_mz": round(line_mz, 6),
                    "predicted_share": round(share, 6),
                }
    return found


@envelope_memo.memoised
def predicted_envelope(
    ion_formula,
    abundance_floor: float,
    resolution: Callable[[float], float] | None = None,
) -> tuple[np.ndarray, np.ndarray, list[str]] | None:
    """An ion's predicted lines, its own first, with heights relative to it.

    A line is a peak the file can resolve, as the envelope match predicts one
    (``line_model.predict_resolved_isotopes``): what both rules that read
    this compare with a line is one measured peak. On a TOF the neighbour's
    peak one mass unit up holds its 13C, 15N, 2H and 17O lines, and read
    against the 13C line alone it sits over the line's share and off its mass:
    by 6% for C10H16NO3+, and for C2H9N4O2+, two carbons and four nitrogens,
    by over 70% and 20 ppm at a resolving power of 5000.

    :param ion_formula: The ion, its charge last (``C6H13O6+``,
        ``C6H14O6++``).
    :param abundance_floor: How deep to predict, relative to the ion's own line.
    :param resolution: The file's resolving power as a function of m/z, or None,
        which predicts one line per isotopologue.
    :return: The lines' m/z, relative heights and labels, or None for an ion
        with nothing beyond its own line, or none the predictor can read.
    """
    ion = str(ion_formula or "").strip()
    charge = ion_charge(ion)
    if charge is None or len(ion.rstrip("+-")) < 1:
        return None
    try:
        # Predicted at the ion's own charge, its sign once per charge: the
        # lines of a doubly charged ion sit half a unit apart.
        mzs, intensities, labels = predict_resolved_isotopes(
            ion.rstrip("+-"), charge, abundance_floor, resolution
        )
    except Exception:  # noqa: BLE001 - an unpredictable ion predicts nothing
        return None
    if mzs.size < 2:
        return None
    mzs, intensities, labels = anchor_on_monoisotopic(mzs, intensities, labels)
    base = float(intensities[0])
    if base <= 0:
        return None
    return mzs, intensities / base, labels


def envelope_reason(row: dict, on_a_neighbours_line: dict[str, dict]) -> dict | None:
    """The peak is a line a committed neighbour's envelope already accounts for.

    Carries the neighbour and the line beside the sentence, which is what
    :func:`find_envelope_claims` reads the row's claim off.
    """
    hit = on_a_neighbours_line.get(str(row.get("peak_assignment_id")))
    if not hit:
        return None
    return {
        **_reason(
            REASON_ENVELOPE_NEIGHBOUR,
            f"this peak is the {hit['line']} line of {hit['neighbour_formula']}, "
            f"predicted at {hit['predicted_share']:.1%} of that reading's own line "
            "and tall enough here to account for the peak outright",
            caps=True,
        ),
        "neighbour": hit["neighbour"],
        "line": hit["line"],
        "line_mz": hit["line_mz"],
        "predicted_share": hit["predicted_share"],
    }


def claim_reason(row: dict, claim: dict) -> dict:
    """What a line a claim read as its owner's says about it."""
    displaced = claim.get("displaced") or {}
    formula = displaced.get("assigned_formula") or "another formula"
    line = claim.get("line")
    if claim.get("carried_with"):
        detail = (
            f"committed as an isotopologue of {formula}, a reading this run gave "
            f"up for a line of {row.get('assigned_formula')}; the {line} line of "
            f"{row.get('assigned_formula')} is predicted on this peak too"
        )
    else:
        predicted, observed = claim.get("predicted_share"), claim.get("observed_share")
        heights = (
            f", predicted at {predicted:.2%} of that reading's own line and found at "
            f"{observed:.2%}"
            if isinstance(predicted, (int, float))
            and isinstance(observed, (int, float))
            else ""
        )
        held = claimed_tier(displaced.get("tier"), displaced.get("held_tier"))
        detail = (
            f"this peak is the {line} line of {row.get('assigned_formula')}, which "
            f"the run holds at assigned{heights}; it was committed as {formula} "
            "first, which is what puts the line in doubt, so it is read as that "
            + (
                "isotopologue at candidate"
                if held == TIER_CANDIDATE
                else "isotopologue, below assignability as that reading was"
            )
        )
    return _reason(REASON_ENVELOPE_CLAIM, detail, caps=True)


def find_envelope_claims(
    assignments: Iterable[dict[str, Any]],
    *,
    mz_tolerance_ppm: float,
    abundance_floor: float,
    precision_ppm: float,
    lines: SpectrumLines | None = None,
    resolution: Callable[[float], float] | None = None,
) -> tuple[list[EnvelopeClaim], dict[str, int]]:
    """The rows on a neighbour's line that are read as that line.

    Reads what :func:`apply_tiering` left: the envelope reason on each row it
    found on a neighbour's line, and every row's final tier. So it is asked
    after that pass, over the same rows.

    A row is read as the neighbour's line when the neighbour holds ``assigned``
    - or would but for its one peak (:func:`held_for_its_one_peak`), since the
    line the claim reads is the second observation it lacked, which the next
    round's passes find on it - and none of these holds it back: a second
    channel of the run committed its neutral, which is evidence from outside
    the peak; the neighbour already holds a line within the window of the
    predicted one; or the peak's mass error does not follow the neighbour's
    even allowing for what its line can deliver (``mass_gate.tracking_of``),
    which is the tracking test's own word for a peak that is not this ion's
    line. A row held back keeps its reading, and its envelope reason says which
    of these held it. A target library's row is not held for being one
    (MAS-1250).

    Where two rows sit on one predicted line, the nearer one is read as it. The
    row's own isotopologues go with it where the neighbour's envelope predicts
    their lines too, by the same tests, and leave the ledger where it does not.

    :param assignments: Every row of the run, after :func:`apply_tiering`.
    :param mz_tolerance_ppm: The run's own match window.
    :param abundance_floor: The run's own envelope floor.
    :param precision_ppm: The instrument class's precision.
    :param lines: The sample's peaks, read for how well each places its line.
    :param resolution: The file's resolving power as a function of m/z, the
        one :func:`apply_tiering` read the lines at. The row's own line is the
        one that pass found; its isotopologues are read against the same
        envelope, so a line is one peak of the file for both.
    :return: The claims, and how many rows each reason held back.
    """
    committed = [row for row in assignments if row.get("assigned_formula")]
    by_id = {str(row.get("peak_assignment_id")): row for row in committed}
    lines_of: dict[str, list[dict]] = defaultdict(list)
    for row in committed:
        owner_id = row.get("owner_peak_assignment_id")
        if row.get("role") == ROLE_ISO_CHILD and owner_id:
            lines_of[str(owner_id)].append(row)

    flagged: list[tuple[float, dict, dict, dict]] = []
    for row in committed:
        if row.get("role") != ROLE_M0:
            continue
        entry = next(
            (
                reason
                for reason in _provenance(row).get("tier_reasons") or []
                if reason.get("rule") == REASON_ENVELOPE_NEIGHBOUR
            ),
            None,
        )
        owner = by_id.get(str((entry or {}).get("neighbour")))
        if entry is None or owner is None or entry.get("line_mz") is None:
            continue
        line_mz = float(entry["line_mz"])
        distance = abs(_mz(row) - line_mz) / line_mz
        flagged.append((distance, row, owner, entry))

    envelopes: dict[str, tuple | None] = {}
    taken: set[tuple[str, str]] = set()
    claims: list[EnvelopeClaim] = []
    held: Counter = Counter()
    for _, row, owner, entry in sorted(flagged, key=lambda item: item[0]):
        owner_id = str(owner.get("peak_assignment_id"))
        why = None
        line = None
        if owner.get("tier") != TIER_ASSIGNED and not held_for_its_one_peak(owner):
            why = HELD_NEIGHBOUR_NOT_ASSIGNED
        elif is_corroborated(row):
            why = HELD_CORROBORATED
        else:
            line = _as_line(
                row,
                owner,
                str(entry.get("line")),
                float(entry["line_mz"]),
                float(entry.get("predicted_share") or 0.0),
                precision_ppm=precision_ppm,
                lines=lines,
            )
            if (owner_id, line.label) in taken or _holds_line_near(
                lines_of.get(owner_id, ()), line.line_mz, mz_tolerance_ppm
            ):
                why = HELD_LINE_TAKEN
            elif line.tracking == TRACKING_UNTRACKED:
                why = HELD_UNTRACKED
        if why is not None:
            held[why] += 1
            entry["detail"] = (
                f"{entry.get('detail', '')}; it is not read as that line, because "
                f"{_HELD_SENTENCES[why]}"
            )
            continue
        taken.add((owner_id, line.label))
        if owner_id not in envelopes:
            envelopes[owner_id] = predicted_envelope(
                owner.get("ion_formula"), abundance_floor, resolution
            )
        carried: list[ClaimedLine] = []
        released: list[str] = []
        for child in lines_of.get(str(row.get("peak_assignment_id")), ()):
            child_line = _predicted_line_for(
                child,
                owner,
                envelopes[owner_id],
                mz_tolerance_ppm=mz_tolerance_ppm,
                precision_ppm=precision_ppm,
                lines=lines,
            )
            if (
                child_line is None
                or child_line.tracking == TRACKING_UNTRACKED
                or (owner_id, child_line.label) in taken
                or _holds_line_near(
                    lines_of.get(owner_id, ()), child_line.line_mz, mz_tolerance_ppm
                )
            ):
                released.append(str(child.get("peak_assignment_id")))
                continue
            taken.add((owner_id, child_line.label))
            carried.append(child_line)
        claims.append(
            EnvelopeClaim(
                owner_id=owner_id,
                line=line,
                carried=tuple(carried),
                released=tuple(released),
            )
        )
    return claims, dict(held)


def _mz(row: dict) -> float:
    return float(row.get("sample_peak_mz") or 0.0)


def _as_line(
    row: dict,
    owner: dict,
    label: str,
    line_mz: float,
    share: float,
    *,
    precision_ppm: float,
    lines: SpectrumLines | None,
) -> ClaimedLine:
    """A peak read as one predicted line of the owner, with its tracking."""
    return ClaimedLine(
        row_id=str(row.get("peak_assignment_id")),
        label=label,
        line_mz=line_mz,
        share=share,
        tracking=tracking_of(
            (_mz(row) - line_mz) / line_mz * 1e6,
            owner.get("mz_error_ppm"),
            precision_ppm=precision_ppm,
            child=UNREAD_LINE if lines is None else lines.of(row.get("sample_peak_id")),
            parent=(
                UNREAD_LINE if lines is None else lines.of(owner.get("sample_peak_id"))
            ),
        ),
        # Asked after every cap of the round, so this is the tier the run held
        # the row at: a claim reads the line no higher.
        held_tier=row.get("tier"),
    )


def _predicted_line_for(
    child: dict,
    owner: dict,
    envelope: tuple | None,
    *,
    mz_tolerance_ppm: float,
    precision_ppm: float,
    lines: SpectrumLines | None,
) -> ClaimedLine | None:
    """The owner's predicted line a peak sits on, by the envelope rule's tests."""
    if envelope is None:
        return None
    predicted_mzs, shares, labels = envelope
    mz = _mz(child)
    intensity = float(child.get("sample_peak_intensity") or 0.0)
    owner_intensity = float(owner.get("sample_peak_intensity") or 0.0)
    best = None
    for index in range(1, len(predicted_mzs)):
        line_mz = float(predicted_mzs[index])
        if abs(mz - line_mz) > line_mz * mz_tolerance_ppm * 1e-6:
            continue
        if not height_within(
            intensity,
            owner_intensity * float(shares[index]),
            at_most=ENVELOPE_HEIGHT_TOLERANCE,
        ):
            continue
        if best is None or abs(mz - line_mz) < abs(mz - best[1]):
            best = (index, line_mz)
    if best is None:
        return None
    index, line_mz = best
    return _as_line(
        child,
        owner,
        str(labels[index]),
        line_mz,
        float(shares[index]),
        precision_ppm=precision_ppm,
        lines=lines,
    )


def _holds_line_near(
    owned: Iterable[dict], line_mz: float, tolerance_ppm: float
) -> bool:
    """Whether an owner already committed a line within the window of this one."""
    window = line_mz * tolerance_ppm * 1e-6
    return any(abs(_mz(line) - line_mz) <= window for line in owned)
