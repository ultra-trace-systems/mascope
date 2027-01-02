"""Fluorine and its CF2 ladder, and the evidence a pair holds over its samples.

The facts behind two 5a ceilings of the identification level on peaky's
scale (``docs/dev/assignment_levels.md``, "The fact map"; peaky's contract
§4 and §2.7 at ``v0.11.0b1``). Recorded with no verdict: what the level and
the setters read of them is the one rule of :func:`read_fluorine`.

**Fluorine** (:data:`FLUORINE`, on every committed monoisotopic row whose
neutral carries fluorine). 19F has no isotope line, so no line confirms a
fluorine count and none refutes it. The fact records the count, the heavy
lines of the row's own envelope that confirm a heavy atom beside it (a 34S
line under a sulfur reading, 37Cl under chlorine, 81Br under bromine the
adduct does not bring), and whether the count is *unconfirmed*: at least
:data:`UNCONFIRMED_F_MIN` fluorines and no such line, the contract's
definition (peaky's ``cleanup.demote_unconfirmed_fluorine``). A line counts
where the run committed it as the row's own and it follows its owner
(``peak_facts.follows_its_owner``). Peaky spares a perfluorocarboxylic acid
the flag; the fact records the formula's count as it is, and the rule below
spares it.

**The CF2 ladder** (:data:`CF2_LADDER`, on a row whose ion carries fluorine,
where the run read the sample's peaks). What a spectrum can show for
fluorine is a homologous series: the same ion one, two, three CF2
(49.99681 Da) lighter or heavier. The step is measured between two peaks of
one spectrum, so the file's calibration offset cancels. Peaky's
``fluorine.verdicts``, read on Mascope's ledger:

- each member ``k`` (``-3..3``, every member still fluorinated) is looked for
  as a peak at the row's m/z plus ``k`` steps, within :func:`window_ppm` and
  within :data:`LADDER_HEIGHT_X` of the row's height either way; a peak the
  run commits as a monoisotopic row of exactly that ion is a *committed*
  member;
- a ladder of at least :data:`LADDER_MIN_NEIGHBOURS` members besides the row,
  one of them a neighbour (``k = ±1``), is asked what refutes it: the 14N
  twin of its 15N alias on a labelled-nitrate run (:func:`alias_twin`), then
  its own 13C line (:func:`c13_test`);
- it *lifts* the refusal where nothing refutes it, and is *full* where
  :data:`LADDER_MIN_COMMITTED` members (the row included) are committed and no
  15N alias is left untested.

**What the level reads of the two** (:func:`read_fluorine`, peaky's
``cleanup.demote_unconfirmed_fluorine`` and the fluorine rule of its tiers).
A count is *refused* where it is unconfirmed and the neutral is no
perfluorocarboxylic acid (``formula_shape.perfluoro_acid``):

- a refused count no ladder lifts is *unconfirmed*, 5a at most;
- a ladder that lifts and is not full holds the reading at 5a, the contract's
  pair fact ``f_ladder_lift``: a refused count's, and a partly fluorinated
  neutral's (two hydrogens or more) with no isotope line of its own;
- a refused count whose ladder a line refutes is rejected, 5b. On any other
  reading a refuted ladder says nothing: its fluorine was not in doubt.

**The lowconf pair fact** (:func:`lowconf_fact`). Peaky's ceiling reads its
own engine confidence, Low or Suspect in every file. Decision MAS-1710 (2A)
reads Mascope's evidence (fit x plausibility) in its place: a pair whose
evidence is under :data:`LOWCONF_EVIDENCE` in every sample. The constant is
the score at which peaky's grade turns from Low to Good (decision MAS-1937),
not Mascope's candidate band, and nothing of the tier's is read.

:func:`pair_facts` pools the members' facts of one batch peak, as the
contract pools a pair's rows over its files: the batch level stage records it
beside the batch's level (``batch_level``).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from mascope_backend.api.new.peak_assignments.line_reading import (
    LIST_FLOOR_SPAN_MZ,
    list_floor,
)
from mascope_backend.api.new.peak_assignments.mass_gate import SpectrumLines
from mascope_backend.api.new.peak_assignments.peak_facts import (
    PEAK_FACTS,
    follows_its_owner,
    isotope_lines,
    record_fact,
)
from mascope_backend.api.new.peak_assignments.row_terms import ROLE_M0
from mascope_tools.composition.custom_elements import label_purity
from mascope_tools.composition.formula_shape import perfluoro_acid
from mascope_tools.composition.utils import parse_composition


#: The facts, keys of a row's ``provenance.peak_facts``.
FLUORINE = "fluorine"
CF2_LADDER = "cf2_ladder"

#: The fewest fluorines an unconfirmed count is flagged at (peaky's
#: ``cleanup.F_DEMOTE_MIN``).
UNCONFIRMED_F_MIN = 4

#: The fewest hydrogens of a partly fluorinated neutral. Peaky's rule
#: (``tiers.F_H_COHERENCE``) also asks for under two fluorines a hydrogen, which
#: decides nothing here: a neutral with more holds four or more, so its count
#: is refused or a line of its own confirms it.
PARTLY_H_MIN = 2

#: The heavy line that confirms each element, by the element.
CONFIRMING_LINES = {"S": "34S", "Cl": "37Cl", "Br": "81Br"}

#: The repeat unit, and its exact mass (12 + 2 x 18.998403163).
CF2 = {"C": 1, "F": 2}
D_CF2 = 12.0 + 2 * 18.998403163
#: Members looked for each way.
LADDER_STEPS = 3
#: Members besides the row a lifting ladder holds ...
LADDER_MIN_NEIGHBOURS = 2
#: ... one of them this many steps away.
LADDER_ADJACENT = 1
#: Committed members, the row included, a full ladder holds.
LADDER_MIN_COMMITTED = 3
#: The step's window: at least this, else twice the run's match window.
LADDER_PPM = 2.0
#: A member reads within 1/x .. x of the row's height.
LADDER_HEIGHT_X = 30.0

#: The 13C line: its offset, the natural share per carbon its carbon count is
#: read against, and its window where the run's own is narrower.
D_13C = 1.0033548378
R13C = 0.0107
C13_PPM = 5.0
#: On an Orbitrap a 13C line refutes only where its predicted S/N reaches
#: this: below it the line gives no carbon count (peaky's
#: ``PassConfig.audit_min_snr13``, the isotope audit's carbon-clamp gate).
C13_MIN_SNR = 10.0

#: The 15N alias on a labelled-nitrate run: C2F3 out, H2 ^N O4 in, 0.21 mDa
#: apart, so every fluorine reading with C >= 2 and F >= 3 has a same-mass
#: reading with one more labelled nitrogen. Its 14N twin sits one 15N-14N step
#: down at (1 - p) / p of the alias's height, p the label's purity, and reads
#: inside this band of that share where it is the alias's.
ALIAS_OUT = {"C": 2, "F": 3}
ALIAS_NAME = "C2F3 -> H2^NO4"
D_15N = 15.00010889888 - 14.00307400443
ALIAS_TWIN_BAND = (0.5, 5.0)

#: The low-confidence bar: a pair whose evidence is under it in every sample
#: is the lowconf pair fact (MAS-1710, 2A). It is the score at which peaky's
#: grade turns from Low to Good (``PassConfig.tau_good`` at ``v0.11.0b1``,
#: decision MAS-1937), not Mascope's candidate band (0.45): the contract's
#: ceiling holds a pair graded Low or Suspect in every file, and a file at
#: Good lifts it. The one place the bar is stated; the level's rules import it.
LOWCONF_EVIDENCE = 0.80

#: What refuted a ladder, as its fact names it.
REFUTED_BY_ALIAS = "alias_twin"
REFUTED_BY_13C = "13c_line"

#: The key of the pooled record on a batch peak's level record.
PAIR_FACTS = "pair_facts"

#: The fact a row's own isotope lines are read off: ``isotope_line_facts.
#: ISOTOPE_LINES``, whose module reads this one's through the competitors.
_ISOTOPE_LINES = "isotope_lines"


# --- compositions ------------------------------------------------------------


def _counts(formula: Any) -> dict[str, int]:
    """A formula's element counts, the labelled ``^N`` kept apart; empty
    where nothing reads it."""
    text = str(formula or "").strip().rstrip("+-")
    if not text:
        return {}
    try:
        return {symbol: int(n) for symbol, n in parse_composition(text).items() if n}
    except Exception:  # noqa: BLE001 - an unreadable formula has no counts
        return {}


def _charge(ion_formula: Any) -> int:
    text = str(ion_formula or "").strip()
    return max(1, len(text) - len(text.rstrip("+-")))


def _dbe(counts: Mapping[str, int]) -> float:
    """A neutral's double-bond equivalents."""
    tetravalent = counts.get("C", 0) + counts.get("Si", 0)
    monovalent = sum(counts.get(el, 0) for el in ("H", "F", "Cl", "Br", "I"))
    trivalent = sum(counts.get(el, 0) for el in ("N", "^N", "P"))
    return tetravalent - monovalent / 2 + trivalent / 2 + 1


def _carries(counts: Mapping[str, int], part: Mapping[str, int]) -> bool:
    return all(counts.get(el, 0) >= n for el, n in part.items())


# --- fluorine ----------------------------------------------------------------


def fluorine_fact(
    row: dict, own_lines: Sequence[dict], adduct_notation: str | None = None
) -> dict | None:
    """A row's fluorine: the count, the heavy lines that confirm the reading,
    and whether the count is unconfirmed; None for a neutral without fluorine.

    :param row: A committed monoisotopic row.
    :param own_lines: Its committed isotopologue rows.
    :param adduct_notation: Its mechanism's notation: an 81Br line the adduct's
        bromine makes confirms the adduct, not the neutral.
    """
    neutral = _counts(row.get("assigned_formula"))
    fluorines = neutral.get("F", 0)
    if fluorines < 1:
        return None
    labels: set[str] = set()
    for line in own_lines:
        if follows_its_owner(line):
            labels.update(
                part for part in str(line.get("isotope_label") or "").split("+") if part
            )
    confirmed_by = sorted(
        label
        for element, label in CONFIRMING_LINES.items()
        if neutral.get(element)
        and label in labels
        and not (element == "Br" and "Br" in str(adduct_notation or ""))
    )
    return {
        "f": fluorines,
        "confirmed_by": confirmed_by,
        "unconfirmed": fluorines >= UNCONFIRMED_F_MIN and not confirmed_by,
    }


# --- the CF2 ladder ----------------------------------------------------------


def window_ppm(mz_tolerance_ppm: float | None) -> float:
    """The ladder step's window: :data:`LADDER_PPM`, or twice the run's match
    window where that is wider (peaky's ``fluorine.window_ppm`` off an exact
    offset)."""
    return max(LADDER_PPM, 2.0 * float(mz_tolerance_ppm or 0.0))


def _nearest(
    spectrum: SpectrumLines, target: float, ppm: float
) -> tuple[str, float, float] | None:
    """The peak nearest ``target`` within ``ppm``: its id, m/z and height."""
    peaks = spectrum.around(target, abs(target) * ppm * 1e-6)
    if not peaks:
        return None
    return min(peaks, key=lambda peak: abs(peak[1] - target))


def alias_twin(
    ion: Mapping[str, int],
    neutral: Mapping[str, int],
    mz: float,
    height: float,
    own_peak: str,
    spectrum: SpectrumLines,
    ppm: float,
    charge: int,
) -> tuple[dict | None, str | None]:
    """The reading's 15N alias on a labelled-nitrate run: (refuted, open).

    Refuted: the alias's 14N twin, a peak one 15N-14N step down inside
    :data:`ALIAS_TWIN_BAND` of its share, where the reading carries no labelled
    nitrogen. Open: why the alias is untested - the reading carries labelled
    nitrogen, so its own twin hides the alias's, or the alias's twin would read
    under what the peak list keeps there. (None, None): no alias - the ion
    short of C2F3, or a saturated neutral, whose alias would lose the one
    double-bond equivalent it lacks - or tested and absent.
    """
    if not _carries(ion, ALIAS_OUT) or _dbe(neutral) < 1:
        return None, None
    purity = label_purity("^N")
    share = (1.0 - purity) / purity
    if ion.get("^N"):
        return None, (
            f"the reading carries ^N{ion['^N']}: its own 14N twin cannot be told "
            "from its alias's"
        )
    low, high = ALIAS_TWIN_BAND
    twin_mz = mz - D_15N / charge
    hit = _nearest(spectrum, twin_mz, ppm)
    if hit is not None and low * share <= hit[2] / height <= high * share:
        return {
            "by": REFUTED_BY_ALIAS,
            "peak": hit[0],
            "ratio": round(hit[2] / height, 4),
            "detail": (
                f"the 14N twin of its 15N alias ({ALIAS_NAME}) reads "
                f"{hit[2] / height:.3f} of the line (the alias's share ~{share:.3f}) "
                "where the reading carries no ^N"
            ),
        }, None
    floor = list_floor(spectrum, twin_mz, LIST_FLOOR_SPAN_MZ, own_peak)
    if floor is None or low * share * height < floor:
        return None, (
            f"its alias's 14N twin would read ~{low * share * height:.3g}, under "
            "what the peak list keeps there"
        )
    return None, None


def c13_test(
    row: dict,
    ion: Mapping[str, int],
    own_lines: Sequence[dict],
    spectrum: SpectrumLines,
    claimed: frozenset[str],
    *,
    mz: float,
    height: float,
    charge: int,
    mz_tolerance_ppm: float | None,
    instrument_type: str | None,
) -> tuple[dict | None, str | None]:
    """The row's own 13C line against its carbon count: (refuted, open).

    The line is the row's committed 13C line, else a peak no committed row
    claims one 13C step up. Its carbon count, read off its height against the
    natural share, refutes the formula's where it is off by more than
    max(2.5, 0.35 n) (peaky's ``iso_response.contradicts`` without a
    response). On an Orbitrap the line refutes only where its predicted S/N
    reaches :data:`C13_MIN_SNR`; below it the line is open. On a TOF the
    line's peak also holds the 15N, 2H and 17O lines and reads high, so only a
    line that reads too few carbons refutes.
    """
    carbons = ion.get("C", 0)
    if carbons < 1 or height <= 0:
        return None, None
    line = next(
        (
            line
            for line in own_lines
            if str(line.get("isotope_label") or "") == "13C" and follows_its_owner(line)
        ),
        None,
    )
    if line is not None:
        peak = spectrum.peak(line.get("sample_peak_id"))
        line_height = (
            peak[1] if peak else float(line.get("sample_peak_intensity") or 0.0)
        )
    else:
        hit = _nearest(
            spectrum,
            mz + D_13C / charge,
            max(C13_PPM, float(mz_tolerance_ppm or 0.0)),
        )
        if hit is None or hit[0] in claimed:
            return None, None
        line_height = hit[2]
    if line_height <= 0:
        return None, None
    read = (line_height / height) / R13C
    tolerance = max(2.5, 0.35 * carbons)
    off = read - carbons
    refutes = -off > tolerance if instrument_type == "tof" else abs(off) > tolerance
    if not refutes:
        return None, None
    detail = f"its 13C line reads ~C{read:.0f} for C{carbons}"
    if instrument_type == "orbi":
        snr = spectrum.of(row.get("sample_peak_id")).snr
        if snr is not None and math.isfinite(snr) and snr > 0:
            predicted = snr * R13C * carbons
            if predicted < C13_MIN_SNR:
                return None, (
                    f"13C line not testable: predicted 13C S/N {predicted:.1f} < "
                    f"{C13_MIN_SNR:g}; the line reads ~C{read:.0f}, formula C{carbons}"
                )
    return {
        "by": REFUTED_BY_13C,
        "carbons_read": round(read, 1),
        "detail": detail,
    }, None


def ladder_fact(
    row: dict,
    own_lines: Sequence[dict],
    spectrum: SpectrumLines,
    committed_ions: Mapping[str, dict[str, int]],
    claimed: frozenset[str],
    *,
    mz_tolerance_ppm: float | None,
    instrument_type: str | None,
    labelled_nitrate: bool,
) -> dict | None:
    """A fluorine row's CF2 ladder in its sample (module docstring); None
    for an ion without fluorine or a row whose peak the spectrum does not
    hold.

    :param committed_ions: Each peak the run commits a monoisotopic row on,
        by its id, and that row's ion counts.
    :param claimed: The peaks committed rows stand on.
    :param labelled_nitrate: Whether the run commits on the labelled nitrate
        cluster, where the 15N alias exists.
    """
    ion = _counts(row.get("ion_formula"))
    if ion.get("F", 0) < 1:
        return None
    own_peak = str(row.get("sample_peak_id") or "")
    peak = spectrum.peak(own_peak)
    if peak is None or peak[1] <= 0:
        return None
    mz, height = peak
    charge = _charge(row.get("ion_formula"))
    ppm = window_ppm(mz_tolerance_ppm)
    members = []
    for k in [step for n in range(1, LADDER_STEPS + 1) for step in (-n, n)]:
        member = dict(ion)
        member["C"] = member.get("C", 0) + k * CF2["C"]
        member["F"] = member.get("F", 0) + k * CF2["F"]
        if member["C"] < 1 or member["F"] < 1:
            continue
        hit = _nearest(spectrum, mz + k * D_CF2 / charge, ppm)
        if hit is None or not (
            1.0 / LADDER_HEIGHT_X <= hit[2] / height <= LADDER_HEIGHT_X
        ):
            continue
        committed = committed_ions.get(hit[0]) == {
            el: n for el, n in member.items() if n
        }
        members.append(
            {"k": k, "peak": hit[0], "mz": round(hit[1], 6), "committed": committed}
        )
    members.sort(key=lambda member: member["k"])
    refuted = alias_open = c13_open = None
    if len(members) >= LADDER_MIN_NEIGHBOURS:
        # Only a ladder that would lift is asked what refutes it.
        if labelled_nitrate:
            neutral = _counts(row.get("assigned_formula"))
            refuted, alias_open = alias_twin(
                ion, neutral, mz, height, own_peak, spectrum, ppm, charge
            )
        if refuted is None:
            refuted, c13_open = c13_test(
                row,
                ion,
                own_lines,
                spectrum,
                claimed,
                mz=mz,
                height=height,
                charge=charge,
                mz_tolerance_ppm=mz_tolerance_ppm,
                instrument_type=instrument_type,
            )
    committed = 1 + sum(member["committed"] for member in members)
    lifts = (
        refuted is None
        and len(members) >= LADDER_MIN_NEIGHBOURS
        and any(abs(member["k"]) <= LADDER_ADJACENT for member in members)
    )
    return {
        "members": members,
        "lines": 1 + len(members),
        "committed": committed,
        "refuted_by": refuted,
        "alias_open": alias_open,
        "c13_open": c13_open,
        "lifts": lifts,
        "full": lifts and committed >= LADDER_MIN_COMMITTED and alias_open is None,
    }


def labelled_nitrate_run(
    rows: Iterable[dict], notation_by_id: Mapping[str, str]
) -> bool:
    """Whether the run commits on the labelled nitrate cluster."""
    return any(
        "^NO3" in str(notation_by_id.get(str(row.get("ionization_mechanism_id"))) or "")
        for row in rows
    )


def record_fluorine_facts(
    assignments: Iterable[dict],
    *,
    lines: SpectrumLines | None,
    mz_tolerance_ppm: float | None,
    instrument_type: str | None,
    notation_by_id: Mapping[str, str] | None = None,
) -> None:
    """Record :data:`FLUORINE` and :data:`CF2_LADDER` on every committed
    monoisotopic row of a run that carries fluorine, after the tiering pass
    started its facts record; a row whose fact no longer holds loses it.

    :param assignments: Every row of the run, mutated in place.
    :param lines: The sample's peaks; without them no ladder is read.
    :param mz_tolerance_ppm: The run's match window.
    :param instrument_type: The run's instrument class (``"orbi"``, ``"tof"``).
    :param notation_by_id: The run's mechanisms by id.
    """
    notation_by_id = notation_by_id or {}
    committed = [row for row in assignments if row.get("assigned_formula")]
    m0 = [row for row in committed if row.get("role") == ROLE_M0]
    lines_of = isotope_lines(committed)
    committed_ions = {
        str(row.get("sample_peak_id")): _counts(row.get("ion_formula")) for row in m0
    }
    claimed = frozenset(str(row.get("sample_peak_id")) for row in committed)
    labelled = labelled_nitrate_run(m0, notation_by_id)
    for row in m0:
        own = lines_of.get(str(row.get("peak_assignment_id")), [])
        notation = notation_by_id.get(str(row.get("ionization_mechanism_id")))
        fluorine = fluorine_fact(row, own, notation)
        record_fact(row, FLUORINE, fluorine)
        ladder = None
        if lines is not None:
            ladder = ladder_fact(
                row,
                own,
                lines,
                committed_ions,
                claimed,
                mz_tolerance_ppm=mz_tolerance_ppm,
                instrument_type=instrument_type,
                labelled_nitrate=labelled,
            )
        record_fact(row, CF2_LADDER, ladder)


# --- what the level reads of them --------------------------------------------


@dataclass(frozen=True)
class FluorineReading:
    """What a reading's recorded fluorine says of its level (module docstring).

    :ivar unconfirmed: A refused count no ladder lifts: 5a at most.
    :ivar held: A ladder that lifts the reading and is not full: 5a at most.
    :ivar refuted_by: What refutes a refused count's ladder, 5b, or empty.
    """

    unconfirmed: bool = False
    held: bool = False
    refuted_by: str = ""


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _own_line(facts: Mapping[str, Any]) -> bool:
    """Whether an isotope line of the row's own stands, the adduct's included:
    a line that confirms the count, or any in band in its file's line tests."""
    source = _mapping(_mapping(facts.get(_ISOTOPE_LINES)).get("source"))
    return bool(
        _mapping(facts.get(FLUORINE)).get("confirmed_by")
        or _mapping(source.get("matched")).get("lines")
    )


def read_fluorine(formula: Any, facts: Mapping[str, Any] | None) -> FluorineReading:
    """What a committed row's recorded fluorine says of its level: the one
    place the facts turn into the rule (module docstring).

    :param formula: The row's neutral.
    :param facts: Its facts record (``provenance.peak_facts``).
    """
    facts = _mapping(facts)
    counts = _counts(formula)
    ladder = _mapping(facts.get(CF2_LADDER))
    refused = bool(
        _mapping(facts.get(FLUORINE)).get("unconfirmed")
    ) and not perfluoro_acid(counts)
    partly = bool(counts.get("F")) and counts.get("H", 0) >= PARTLY_H_MIN
    lifts = bool(ladder.get("lifts"))
    return FluorineReading(
        unconfirmed=refused and not lifts,
        held=lifts
        and not ladder.get("full")
        and (refused or (partly and not _own_line(facts))),
        refuted_by=str(_mapping(ladder.get("refuted_by")).get("by") or "")
        if refused
        else "",
    )


def read_pooled_fluorine(formula: Any, pooled: Any) -> FluorineReading:
    """What a batch peak's pooled fluorine says of its level: each of
    :func:`read_fluorine`'s three where a sample's row says it, as the contract
    pools a pair's rows over its files.

    :param formula: The batch peak's neutral.
    :param pooled: The fluorine of its pooled facts (:func:`pair_facts`).
    """
    pooled = _mapping(pooled)
    refused = (
        set()
        if perfluoro_acid(_counts(formula))
        else set(pooled.get("unconfirmed_in") or [])
    )
    refuted = refused & set(pooled.get("ladder_refuted_in") or [])
    return FluorineReading(
        unconfirmed=bool(refused - set(pooled.get("ladder_lifts_in") or [])),
        held=bool(pooled.get("f_ladder_lift")),
        refuted_by="refuted" if refuted else "",
    )


# --- a pair over its samples -------------------------------------------------


def lowconf_fact(evidence_by_sample: Mapping[str, float | None]) -> dict | None:
    """Whether a pair's evidence is under :data:`LOWCONF_EVIDENCE` in every
    sample, and the samples at or above it that lift it; None for a pair with
    no sample. A sample with no evidence reaches nothing.
    """
    if not evidence_by_sample:
        return None
    lifted_by = sorted(
        sample
        for sample, evidence in evidence_by_sample.items()
        if evidence is not None and float(evidence) >= LOWCONF_EVIDENCE
    )
    return {
        "under": LOWCONF_EVIDENCE,
        "samples": len(evidence_by_sample),
        "every_sample_under": not lifted_by,
        "lifted_by": lifted_by,
        "without_evidence": sorted(
            sample
            for sample, evidence in evidence_by_sample.items()
            if evidence is None
        ),
    }


def pair_facts(
    members: Mapping[str, Mapping[str, Any] | None], formula: Any
) -> dict | None:
    """A batch peak's reading pooled over the members that commit it.

    :param members: Each member's sample, and the row's facts record
        (``provenance.peak_facts``) and evidence, as ``{"facts": ...,
        "evidence": ...}``; None or a missing facts record where its run
        recorded none.
    :param formula: The neutral they commit.
    :return: The lowconf fact, and where any member carries one, the
        fluorine facts by sample: where the count is unconfirmed, where a
        ladder lifts, is full, or is refuted, and ``f_ladder_lift`` where one
        that is not full holds a sample's row (:func:`read_fluorine`, which
        reads the row's own lines too); None for no member.
    """
    if not members:
        return None
    evidence = {
        sample: (None if member is None else member.get("evidence"))
        for sample, member in members.items()
    }
    pooled: dict[str, Any] = {"lowconf": lowconf_fact(evidence)}
    fluorine: dict[str, list[str]] = {
        "unconfirmed_in": [],
        "ladder_lifts_in": [],
        "ladder_full_in": [],
        "ladder_refuted_in": [],
        "not_recorded_in": [],
    }
    count = None
    held = False
    for sample in sorted(members):
        facts = (members[sample] or {}).get("facts")
        if not isinstance(facts, dict):
            fluorine["not_recorded_in"].append(sample)
            continue
        fact = facts.get(FLUORINE)
        ladder = facts.get(CF2_LADDER)
        held = held or read_fluorine(formula, facts).held
        if isinstance(fact, dict):
            count = fact.get("f", count)
            if fact.get("unconfirmed"):
                fluorine["unconfirmed_in"].append(sample)
        if isinstance(ladder, dict):
            if ladder.get("lifts"):
                fluorine["ladder_lifts_in"].append(sample)
            if ladder.get("full"):
                fluorine["ladder_full_in"].append(sample)
            if ladder.get("refuted_by"):
                fluorine["ladder_refuted_in"].append(sample)
    if count is not None:
        pooled[FLUORINE] = {"f": count, **fluorine, "f_ladder_lift": held}
    return pooled


__all__ = [
    "CF2_LADDER",
    "FLUORINE",
    "LOWCONF_EVIDENCE",
    "PAIR_FACTS",
    "PEAK_FACTS",
    "UNCONFIRMED_F_MIN",
    "FluorineReading",
    "alias_twin",
    "c13_test",
    "fluorine_fact",
    "ladder_fact",
    "lowconf_fact",
    "pair_facts",
    "read_fluorine",
    "read_pooled_fluorine",
    "record_fluorine_facts",
    "window_ppm",
]
