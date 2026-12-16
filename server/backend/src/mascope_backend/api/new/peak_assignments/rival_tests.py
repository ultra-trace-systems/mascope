"""The rivals of a row's reading, and the test that put each out.

A fact (:mod:`peak_facts`): each rival of a committed row's measured shortlist
(:func:`shortlist`), the row's rival set (``rival_set.RIVAL_SET``), every
other ion the run measured on its peak, and the test that excluded it, or
``open`` with what held it (:func:`judge_rival`): its fit against the
reading's, a line of the reading's pattern it cannot make or a line of its own
the spectrum lacks, a second channel. Recorded on the row as
:data:`peak_facts.RIVALS` (:func:`judge_rivals`), and read by the
identification level, whose docstring says what each test is worth there.
Moved out of ``identification_level`` (MAS-1650): the level states what the
tests found, and runs none of its own.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from mascope_backend.api.new.peak_assignments.cross_channel import (
    CHANNELS_FOR_CORROBORATION,
    SAME_ION,
)
from mascope_backend.api.new.peak_assignments.cut_contenders import (
    FORMULA_ONLY_PAST_CAP,
)
from mascope_backend.api.new.peak_assignments.engine import (
    GRID_RIVALS,
    MEASURED_SHORTLIST,
    formula_identity,
    ion_identity,
)
from mascope_backend.api.new.peak_assignments.line_facts import expected_lines
from mascope_backend.api.new.peak_assignments.line_reading import (
    LINE_ABSENT,
    LineGate,
)
from mascope_backend.api.new.peak_assignments.mass_gate import SpectrumLines
from mascope_backend.api.new.peak_assignments.peak_facts import (
    PEAK_FACTS,
    RIVALS,
    SEPARATED_THROUGH,
    fact_of,
    follows_its_owner,
)
from mascope_backend.api.new.peak_assignments.peak_facts import (
    provenance_of as _provenance,
)
from mascope_backend.api.new.peak_assignments.rival_set import (
    CONTENDERS_NOT_HELD,
    RIVAL_SET,
    ties_by_fit,
    unlisted_ties,
)
from mascope_backend.api.new.peak_assignments.row_terms import (
    SOURCE_DATABASE,
    SOURCE_UNTARGETED,
)
from mascope_tools.composition.arbitration import tie_gap as arbitration_tie_gap
from mascope_tools.composition.heuristic_filter import (
    element_counts,
    formula_plausibility,
)
from mascope_tools.composition.profiles import ChemistryContext


#: The tests a rival can be excluded on, and the word for one none excluded.
TEST_MASS = "mass"
TEST_ISOTOPES = "isotopes"
TEST_SECOND_CHANNEL = "second_channel"
OPEN = "open"

#: What held an open rival back without excluding it: the plausibility its
#: evidence was weighted by, or a prior of the run's context (step 3.6).
HELD_BY_PLAUSIBILITY = "plausibility"
HELD_BY_PRIOR = "prior"

#: The words each element is named by in a sentence.
_ELEMENT_WORDS = {
    "C": "carbon",
    "H": "hydrogen",
    "N": "nitrogen",
    "O": "oxygen",
    "S": "sulfur",
    "Cl": "chlorine",
    "Br": "bromine",
    "Si": "silicon",
    "P": "phosphorus",
    "F": "fluorine",
    "I": "iodine",
}

#: One part of an isotopologue's label (``"34S"``, ``"13C2"``): its mass number
#: and its element, as ``tiering`` reads it.
_LABEL_PART = re.compile(r"^(\d+)([A-Z][a-z]?)\d*$")

#: Each element's lightest isotope, whose mass number never names a line.
_LIGHTEST = {
    "H": 1,
    "C": 12,
    "N": 14,
    "O": 16,
    "S": 32,
    "Cl": 35,
    "Br": 79,
    "Si": 28,
}


def _fit(value: Any) -> float | None:
    """A fit as a finite number in [0, 1], or None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def tie_gap(best: float) -> float:
    """The arbitration's tie margin below a best value
    (``arbitration.tie_gap``): relative, floored in absolute."""
    return arbitration_tie_gap(best)


@dataclass(frozen=True)
class Rival:
    """One rival of a row's reading, as the row recorded it.

    :param formula: The rival's neutral.
    :param ion_formula: Its ion, where the record names one.
    :param fit: Its fit at the run's width, None where it was not measured.
    :param against: The winner's fit on the same scale, which the tie margin
        is read against.
    :param mz_error_ppm: Its mass error, where measured.
    :param monoisotopic: Whether it reads the peak as its ion's monoisotopic
        line; a reading of another ion's isotope line is asked by mass and
        channel alone.
    :param placed: False where no channel of the run placed it on the peak.
    :param record: The provenance record it was read from.
    """

    formula: str
    ion_formula: str | None
    fit: float | None
    against: float | None
    mz_error_ppm: float | None
    monoisotopic: bool
    placed: bool
    record: str


def _key(rival: Rival) -> tuple:
    """A rival's identity: its ion where one is named, else its formula."""
    return ion_identity(rival.ion_formula) or (
        "formula",
        formula_identity(rival.formula),
    )


def shortlist(row: dict) -> tuple[list[Rival] | None, int]:
    """The rivals a row's measured shortlist holds, and how many it leaves unlisted.

    The row's rival set (``rival_set.RIVAL_SET``): every other ion the run
    measured on its peak, at the model its caps read, each with its fit beside
    the row's own in the same frame. The level reads the rivals the density
    and the arbitration read, and measures none of its own.

    Where the set is all of a row's rivals is the search's to say. A Stage A
    row's set holds the search's rivals only where the search measured its
    peak (``engine.GRID_RIVALS``): a row with no such record - a run that did
    not search, or a reading the search could not read - was competed against
    the formulas a list named and no others, so it reads as not measured. An
    untargeted winner's is complete only where step 4.15 measured its
    formula-only shortlist (``engine.MEASURED_SHORTLIST``), off by default; a
    formula of it that no channel placed on the peak is listed as such. A
    reading of the row's own ion is no rival: it is the same measurement split
    another way, and the split is the 4b question.

    :param row: A committed monoisotopic row.
    :return: The rivals, best fit first per ion, or None where the shortlist
        was not measured; and how many open rivals the row knows of and does
        not list (past the set's named ones and tied with the reading
        (:func:`unlisted_ties`), past the search's candidate limit
        (:func:`unscored_rivals`), or, on an untargeted winner, past the
        stored cap and outside the set: its formula-only entries, which no
        pass measured, and a contender no frame measured on the peak).
    """
    provenance = _provenance(row)
    source = row.get("source")
    measured = provenance.get(MEASURED_SHORTLIST)
    if source == SOURCE_UNTARGETED:
        if not isinstance(measured, list):
            return None, 0
    elif source != SOURCE_DATABASE or not isinstance(provenance.get(GRID_RIVALS), dict):
        # A hand row, a source no stage of this engine is, or a list row the
        # search did not measure.
        return None, 0
    record = provenance.get(RIVAL_SET)
    if not isinstance(record, dict):
        return None, 0
    against = _fit(record.get("fit_score"))
    own = formula_identity(row.get("assigned_formula"))
    found = _set_rivals(record, against, own)
    found += [
        Rival(str(entry["formula"]), None, None, against, None, True, False, RIVAL_SET)
        for entry in measured or []
        if isinstance(entry, dict)
        and entry.get("formula")
        and entry.get("placed") is False
        and formula_identity(entry["formula"]) != own
    ]
    # A stored alternative no frame measured is a rival nobody tested: it
    # stays listed, open, its fit not measured.
    tested = {formula_identity(rival.formula) for rival in found} | {
        formula_identity(entry.get("formula"))
        for entry in measured or []
        if isinstance(entry, dict)
    }
    for entry in row.get("alternatives") or []:
        formula = entry.get("assigned_formula") if isinstance(entry, dict) else None
        if (
            not formula
            or entry.get(SAME_ION)
            or formula_identity(formula) in tested | {own}
        ):
            continue
        found.append(
            Rival(
                str(formula),
                entry.get("ion_formula"),
                None,
                against,
                None,
                entry.get("isotope_label") in (None, "", "M0"),
                True,
                "alternatives",
            )
        )
    unlisted = unlisted_ties(row) + unscored_rivals(row)
    if source == SOURCE_UNTARGETED:
        # The rivals the cap cut that the set does not hold: the formula-only
        # entries no pass measured, and a contender no frame measured on the
        # peak. A cut contender the set holds is listed or counted above.
        unlisted += int(provenance.get(FORMULA_ONLY_PAST_CAP) or 0)
        unlisted += int(record.get(CONTENDERS_NOT_HELD) or 0)
    winner_ion = ion_identity(row.get("ion_formula"))
    best: dict[tuple, Rival] = {}
    for rival in found:
        key = _key(rival)
        if winner_ion is not None and key == winner_ion:
            continue
        held = best.get(key)
        if held is None or _rank(rival) > _rank(held):
            best[key] = rival
    return sorted(best.values(), key=lambda r: (-_rank(r), r.formula)), unlisted


def _set_rivals(record: dict, against: float | None, own: str | None) -> list[Rival]:
    """The rivals a row's rival set names."""
    return [
        Rival(
            str(entry["formula"]),
            entry.get("ion_formula"),
            _fit(entry.get("fit_score")),
            against,
            _fit(entry.get("mz_error_ppm")),
            bool(entry.get("monoisotopic", True)),
            True,
            RIVAL_SET,
        )
        for entry in record.get("rivals") or []
        if isinstance(entry, dict)
        and entry.get("formula")
        and formula_identity(entry["formula"]) != own
    ]


def unscored_rivals(row: dict) -> int:
    """How many ions of a list row's peak the formula search left unscored,
    past its candidate limit (``engine.GRID_RIVALS``, ``unscored``): rivals
    whose fit nothing measured, so none of them is excluded."""
    grid = _provenance(row).get(GRID_RIVALS)
    if row.get("source") != SOURCE_DATABASE or not isinstance(grid, dict):
        return 0
    count = grid.get("unscored")
    return count if isinstance(count, int) and count > 0 else 0


def _rank(rival: Rival) -> float:
    """A rival's fit for picking one entry per ion: a measured fit, 0.0
    included, before one that was not measured."""
    return -1.0 if rival.fit is None else rival.fit


def _heavy_elements(label: str | None) -> list[str]:
    """The elements an isotopologue's label names a heavy isotope of.

    ``"34S"`` names sulfur, ``"13C+37Cl"`` carbon and chlorine; a line merged
    at the file's resolving power (``"M+2"``) names none, and neither does an
    element's lightest isotope. Each part is read as the tiering pass reads it
    (``tiering.names_element``).
    """
    elements = []
    for part in str(label or "").split("+"):
        match = _LABEL_PART.match(part.strip())
        if match and int(match.group(1)) != _LIGHTEST.get(match.group(2)):
            elements.append(match.group(2))
    return elements


def _ion_counts(ion_formula: str | None) -> dict[str, int] | None:
    """An ion's element counts, its charge signs aside."""
    if not ion_formula:
        return None
    return element_counts(str(ion_formula).strip().rstrip("+-"))


@dataclass
class RivalContext:
    """What the rival tests read of the run beside the row.

    :param neutral_channels: Per normalized neutral, the channels the run
        committed it through (``cross_channel.channels_by_neutral``).
    :param notation_by_id: The run's mechanisms, by the id the rows carry.
    :param tof: Whether the run's instrument class is a TOF.
    :param context: The run's chemistry context, whose priors an open rival
        is named as held by; None names none.
    :param lines: The sample's peaks, which a rival's own lines are asked
        of; None asks none.
    :param gate: What the run asked its rows' lines at (``line_reading.LineGate``).
    :param resolution: The file's resolving power as a function of m/z, at
        which a rival's envelope is predicted one line per peak the file
        resolves, as the run's own rows' are.
    """

    neutral_channels: dict[str, dict]
    notation_by_id: dict[str, str]
    tof: bool = False
    context: ChemistryContext | None = None
    lines: SpectrumLines | None = None
    gate: LineGate | None = None
    resolution: Callable[[float], float] | None = None


def _absent_line_of(row: dict, rival: Rival, ctx: RivalContext) -> dict | None:
    """A line the rival's own envelope predicts that the spectrum lacks.

    The absent-line rule of step 3.4e, asked of the rival at the gate the run
    asked its own rows at: the rival read as the peak's monoisotopic line, at
    the peak's height and signal-to-noise, shifted by the rival's own mass
    error. A window only the artifact pre-pass's peaks hold reads as found
    here rather than untestable, which comes to the same: neither is absent.
    """
    if ctx.lines is None or ctx.gate is None or not rival.ion_formula:
        return None
    record = expected_lines(
        {
            "sample_peak_id": row.get("sample_peak_id"),
            "ion_formula": rival.ion_formula,
            "sample_peak_intensity": row.get("sample_peak_intensity"),
            "mz_error_ppm": rival.mz_error_ppm,
        },
        ctx.lines,
        ctx.gate,
        resolution=ctx.resolution,
    )
    absent = [
        line
        for line in (record or {}).get("lines") or []
        if line.get("state") == LINE_ABSENT
    ]
    if not absent:
        return None
    return max(absent, key=lambda line: float(line.get("predicted_share") or 0.0))


def _corroborating_channels(row: dict, ctx: RivalContext) -> list[str]:
    """The run's other channels committing the row's neutral: those on a peak
    the instrument separated, where the run read its peaks' widths."""
    cross_channel = _provenance(row).get("cross_channel") or {}
    channels = cross_channel.get("channels")
    if not isinstance(channels, list) or len(channels) < CHANNELS_FOR_CORROBORATION:
        return []
    separated, _ = fact_of(row, SEPARATED_THROUGH)
    if isinstance(separated, list):
        return [str(channel) for channel in separated]
    own = ctx.notation_by_id.get(str(row.get("ionization_mechanism_id")))
    return [str(channel) for channel in channels if channel != own]


def judge_rival(
    row: dict, rival: Rival, own_lines: Sequence[dict], ctx: RivalContext
) -> dict:
    """The test that excluded a rival, or *open* with what held it.

    :param row: The committed monoisotopic row.
    :param rival: One rival of its shortlist (:func:`shortlist`).
    :param own_lines: The row's committed isotopologue rows.
    :param ctx: What the pass reads of the run.
    :return: The rival's entry: ``formula``, ``ion_formula``, ``test`` (one
        of :data:`TEST_MASS`, :data:`TEST_ISOTOPES`,
        :data:`TEST_SECOND_CHANNEL` or :data:`OPEN`), ``detail``, the
        ``record`` it was read from, its ``fit`` where measured, and on an
        open rival what ``held_by`` it, where anything did.
    """
    entry: dict = {
        "formula": rival.formula,
        "ion_formula": rival.ion_formula,
        "record": rival.record,
    }
    if rival.fit is not None:
        entry["fit"] = round(rival.fit, 4)
    if not rival.placed:
        return {
            **entry,
            "test": TEST_MASS,
            "detail": "no channel of the run puts a line the gate kept on this peak",
        }
    if rival.fit is None:
        return {
            **entry,
            "test": OPEN,
            "detail": "its fit on this peak was not measured",
        }
    against = rival.against
    if against is not None and not ties_by_fit(rival.fit, against):
        return {
            **entry,
            "test": TEST_MASS,
            "detail": (
                f"its fit at the run's width, mass and isotope pattern together, "
                f"is {rival.fit:.2f} against the reading's {against:.2f}, under it "
                "by more than the tie margin"
            ),
        }
    if rival.monoisotopic:
        counts = _ion_counts(rival.ion_formula) or _ion_counts(rival.formula)
        if counts is not None:
            for line in own_lines:
                if not follows_its_owner(line):
                    continue
                for element in _heavy_elements(line.get("isotope_label")):
                    if counts.get(element, 0) == 0:
                        word = _ELEMENT_WORDS.get(element, element)
                        return {
                            **entry,
                            "test": TEST_ISOTOPES,
                            "detail": (
                                f"the reading's {line.get('isotope_label')} line is "
                                f"committed and tracks it, and "
                                f"{rival.ion_formula or rival.formula} carries no "
                                f"{word} to make it"
                            ),
                        }
        absent = _absent_line_of(row, rival, ctx)
        if absent is not None:
            return {
                **entry,
                "test": TEST_ISOTOPES,
                "detail": (
                    f"its {absent['line']} line, predicted at m/z "
                    f"{float(absent['predicted_mz']):.4f}, is not in the spectrum "
                    "where the detectability gate says it would show"
                ),
            }
    if not ctx.tof:
        through = _corroborating_channels(row, ctx)
        if through and formula_identity(rival.formula) not in ctx.neutral_channels:
            return {
                **entry,
                "test": TEST_SECOND_CHANNEL,
                "detail": (
                    f"{row.get('assigned_formula')} is also committed through "
                    f"{', '.join(through)}, and {rival.formula} through no channel "
                    "of the run"
                ),
            }
    held: list[str] = []
    detail = "no test of the run excluded it"
    if against is not None:
        detail = (
            f"its fit at the run's width, {rival.fit:.2f}, is within the tie "
            f"margin of the reading's {against:.2f}"
        )
        winner_evidence = against * formula_plausibility(
            str(row.get("assigned_formula") or "")
        )
        rival_evidence = rival.fit * formula_plausibility(rival.formula)
        if rival_evidence < winner_evidence - tie_gap(winner_evidence):
            held.append(HELD_BY_PLAUSIBILITY)
            detail += (
                "; its plausibility weighs it under the reading, which excludes nothing"
            )
    if ctx.context is not None and ctx.context.priors_met(rival.formula):
        held.append(HELD_BY_PRIOR)
        detail += (
            f"; the {ctx.context.label.lower()} context's prior on its shape holds "
            "it back, which excludes nothing"
        )
    return {
        **entry,
        "test": OPEN,
        "detail": detail,
        **({"held_by": held} if held else {}),
    }


def judge_rivals(
    row: dict,
    rivals: Sequence[Rival] | None,
    own_lines: Sequence[dict],
    ctx: RivalContext,
) -> list[dict] | None:
    """Each rival of a row's measured shortlist, with the test that put it
    out, recorded as the row's fact (:data:`peak_facts.RIVALS`).

    A reading of another ion's isotope line is asked by mass and channel
    alone, here and by the batch's isotope checks (``batch_level``), and says
    so (``monoisotopic``). Recorded only on a row that carries its facts
    (:data:`peak_facts.PEAK_FACTS`): a row from before them reads its other
    facts off its tier reasons, which a record of its rivals alone would hide.

    :param row: A committed monoisotopic row.
    :param rivals: Its shortlist (:func:`shortlist`), or None where it was
        not measured.
    :param own_lines: The row's committed isotopologue rows.
    :param ctx: What the tests read of the run.
    :return: The rivals' entries (:func:`judge_rival`), or None where the
        shortlist was not measured.
    """
    if rivals is None:
        return None
    tested = [
        judge_rival(row, rival, own_lines, ctx)
        | ({} if rival.monoisotopic else {"monoisotopic": False})
        for rival in rivals
    ]
    facts = _provenance(row).get(PEAK_FACTS)
    if isinstance(facts, dict):
        facts[RIVALS] = tested
    return tested


__all__ = [
    "HELD_BY_PLAUSIBILITY",
    "HELD_BY_PRIOR",
    "OPEN",
    "TEST_ISOTOPES",
    "TEST_MASS",
    "TEST_SECOND_CHANNEL",
    "Rival",
    "RivalContext",
    "judge_rival",
    "judge_rivals",
    "shortlist",
    "tie_gap",
    "unscored_rivals",
]
