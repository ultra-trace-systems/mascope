"""The tier reasons' vocabulary, and the small helpers every rule reads.

The lowest of the modules split out of :mod:`tiering`, whose docstring says
what each rule asks and what it was worth on the gate. Here: every rule's
name (``REASON_*``), the envelope reasons' ``held`` words (``HELD_*``), the
thresholds more than one rule reads, and how a reason is written
(:func:`_reason`). It imports nothing of the rules. What a rule cites that was
measured, and the record each fact is kept in, is :mod:`peak_facts`'.
"""

from __future__ import annotations

from mascope_backend.api.new.peak_assignments.cross_channel import (
    REASON_AMBIGUOUS_ADDUCT,
    REASON_AMBIGUOUS_NITROGEN,
    SAME_ION_SETTLED,
)
from mascope_backend.api.new.peak_assignments.mass_gate import (
    REASON_ISOTOPOLOGUE_IN_DOUBT,
    REASON_ISOTOPOLOGUE_UNTRACKED,
)
from mascope_backend.api.new.peak_assignments.peak_facts import (
    ABSENT_LINE,
    UNREAD_LINE,
    UNRESOLVED_PEAK,
)
from mascope_backend.api.new.peak_assignments.row_evidence import (
    provenance_of as _provenance,
)
from mascope_backend.api.new.peak_assignments.tiers import TIER_ASSIGNED, TIER_CANDIDATE
from mascope_tools.composition.line_model import LINE_EXPLAINS_AT_MOST


#: The row's evidence is under the band its tier would need. Not a rule of
#: this pass: the band is the floor every rule here lowers from, and naming it
#: first is what lets a row's reasons explain the tier it holds. So it never
#: ``caps``: that flag marks a rule that would take the top tier, and a reader
#: counting capped rows counts rules.
REASON_EVIDENCE_BAND = "evidence_band"


#: The row names a radical rather than a molecule.
REASON_ODD_ELECTRON = "odd_electron"


#: The row clusters an anion that holds on to oxygen with a neutral that has
#: none.
REASON_OXYGEN_FREE_CLUSTER = "oxygen_free_cluster"


#: The row attaches a halide to a neutral made of halogens only.
REASON_POLYHALIDE_CLUSTER = "polyhalide_cluster"


#: The peak is a line another committed reading's envelope predicts.
REASON_ENVELOPE_NEIGHBOUR = "envelope_neighbour"


#: The peak was committed as a compound of its own and is read as an assigned
#: neighbour's line instead.
REASON_ENVELOPE_CLAIM = "envelope_claim"


#: Why a row on an assigned neighbour's line was not read as that line.
HELD_NEIGHBOUR_NOT_ASSIGNED = "neighbour_not_assigned"
HELD_CORROBORATED = "corroborated"
HELD_LINE_TAKEN = "line_taken"
HELD_UNTRACKED = "untracked"


#: What each of those says on the row, after the envelope reason's own sentence.
_HELD_SENTENCES = {
    HELD_NEIGHBOUR_NOT_ASSIGNED: "that reading is not held at assigned",
    HELD_CORROBORATED: "another channel of this run committed its neutral",
    HELD_LINE_TAKEN: "that reading already holds a line there",
    HELD_UNTRACKED: (
        "its mass error does not follow that reading's, even allowing for what "
        "its line can deliver"
    ),
}


#: The peak's own evidence could not separate the winner from other formulas,
#: and no second channel saw the neutral.
REASON_CANDIDATE_DENSITY = "candidate_density"


#: The formula search elected the row on one peak, and nothing else in the run
#: saw its neutral: no line of its own isotope pattern, no second channel, no
#: list.
REASON_LONE_PEAK = "lone_peak"


#: A list hit no line of whose isotope pattern was read, and that nothing else
#: corroborates: no second channel, no series of its batch. The list it was
#: matched from is no second observation of the peak (decision MAS-1347).
REASON_NO_LINE_READ = "no_line_read"


#: The batch's untargeted search took the peak because it is present in more
#: of its partition's spectra than the batch's split of their occurrence
#: distribution, not because of its height (step 4.2b), and nothing besides
#: the peak saw the reading it elected there: no line of its isotope pattern
#: in a sample, no other channel of the batch, no series. A batch peak's rule,
#: applied by its consensus (``batch_peaks.hold_persistence_only``), which
#: records it in this vocabulary and lifts it on the second observations
#: :data:`REASON_LONE_PEAK` reads.
REASON_PERSISTENCE_ONLY = "persistence_only"


#: A line of the row's predicted envelope that the detectability gate says the
#: spectrum should have shown, and that the spectrum does not hold: the fact of
#: the same name (``peak_facts.ABSENT_LINE``), which the rule cites.
REASON_ABSENT_LINE = ABSENT_LINE


#: Lines of the row's predicted envelope the gate asked for that the spectrum
#: could not show apart (``line_reading.read_line``): named, and capping
#: nothing, since a line that could not be read is no evidence against the
#: reading. The fact of the same name (``peak_facts.UNREAD_LINE``).
REASON_UNREAD_LINE = UNREAD_LINE


#: Step 3.6: a formula the run's context holds only on corroboration
#: (:func:`context_prior_reason`).
REASON_CONTEXT_PRIOR = "context_prior"


#: Step 3.6: a formula only the carbon skeleton of its organonitrate groups
#: admits (:func:`nox_skeleton_reason`).
REASON_NOX_SKELETON = "nox_skeleton"


#: A row's peak the instrument did not separate from a neighbouring peak, so
#: neither its centroid nor its height is the ion's own: the fact of the same
#: name (``peak_facts.UNRESOLVED_PEAK``), where no other channel commits the
#: neutral on a separated peak.
REASON_UNRESOLVED_PEAK = UNRESOLVED_PEAK


#: Reasons a row KEEPS its tier, so that every committed row carries one.
#: ``no_close_rival`` and not "unique": a density of 1 says the evidence
#: SEPARATED the winner from the peak's other candidates, not that the run's
#: element box held no other formula for the mass. Uniqueness over a box is what
#: ``mascope_tools.composition.degeneracy`` measures, and it is a wider question
#: than this pass asks.
REASON_NO_CLOSE_RIVAL = "no_close_rival"
REASON_CORROBORATED = "corroborated"
REASON_INHERITED = "inherited_from_owner"


#: The second observations a row keeps the top tier on besides a second
#: channel, which ``corroborated`` names: a line of its own isotope pattern
#: committed with it, a homologous series of its batch, and the reference list
#: that names it, which the target library alone is not (MAS-1250).
REASON_SECOND_LINE = "second_line"
REASON_SERIES_ANCHOR = "series_anchor"
REASON_ON_A_LIST = "on_a_list"


#: A row whose ion reads another way, where something settled which reading it
#: is (the cross-channel pass's record of the same name).
REASON_SAME_ION_SETTLED = SAME_ION_SETTLED


#: Reasons the earlier passes recorded, folded into this list rather than
#: re-derived. ``off_calibration`` is the mass gate's (step 2.2) and
#: ``minor_channel`` the reagent-channel cap's.
REASON_OFF_CALIBRATION = "off_calibration"
REASON_MINOR_CHANNEL = "minor_channel"


#: How many formulas the evidence may leave unseparated before a lone reading
#: stops being assignable. Two: the winner and one rival the run ranked its
#: equal is already a coin toss, and the corroboration escape is what keeps a
#: contested peak that something else saw.
DENSITY_LIMIT = 2


#: The rules another pass already applied, listed so this one records them
#: without capping a second time.
_EARLIER_RULES = frozenset(
    {
        REASON_OFF_CALIBRATION,
        REASON_AMBIGUOUS_NITROGEN,
        REASON_AMBIGUOUS_ADDUCT,
        REASON_MINOR_CHANNEL,
        REASON_ISOTOPOLOGUE_IN_DOUBT,
        REASON_ISOTOPOLOGUE_UNTRACKED,
    }
)


#: How much taller than a neighbour's predicted line a peak may be and still
#: be read as that line: the line model's one factor, which the reagent pass's
#: isotope lines read too. A predicted isotope line and the peak it lands on
#: rarely agree closely - the matcher's own intensity tolerance is 40% - so the
#: test is deliberately one that only fires when the line could account for the
#: peak OUTRIGHT, not when it merely contributes to it.
ENVELOPE_HEIGHT_TOLERANCE = LINE_EXPLAINS_AT_MOST


#: The row's ion is another committed ion less a small neutral the source can
#: shed, through one channel: a grouping the run records, which caps nothing
#: and keeps nothing.
REASON_IN_SOURCE_FRAGMENT = "in_source_fragment"


#: What a row says when it was committed before this pass existed, or by an
#: engine that measures none of what the rules read. Honest about being an
#: absence rather than a finding, and it keeps "every committed row carries a
#: reason" true rather than nearly true.
REASON_NOT_MEASURED = "not_measured"


def _reason(rule: str, detail: str, *, caps: bool) -> dict:
    """One entry of ``tier_reasons``.

    ``caps`` rather than "demoted" because a rule that fires on a row already
    below the top tier changes nothing and still has something to say about it:
    the flag records what the rule WOULD take, and the row's tier records what
    was actually taken.
    """
    return {"rule": rule, "detail": detail, "caps": caps}


def cite(rule: str, fact: dict, *, caps: bool) -> dict:
    """A reason that cites a fact of the row (``peak_facts``): the fact's
    sentence, and what it carries beside it, under the rule's name."""
    return {
        **_reason(rule, fact["detail"], caps=caps),
        **{key: value for key, value in fact.items() if key != "detail"},
    }


def inherited_reason(*, caps: bool) -> dict:
    """An isotopologue's reason: its tier is its owner's, ``caps`` where the
    owner was capped. This pass's and the batch's isotope lines' (MAS-1325)."""
    return _reason(
        REASON_INHERITED,
        "an isotopologue of a reading judged on its own monoisotopic row",
        caps=caps,
    )


def _digits(value: float, against: float) -> int:
    """How many decimals a percentage needs not to read as ``against``."""
    for digits in (0, 1):
        if f"{value:.{digits}%}" != f"{against:.{digits}%}":
            return digits
    return 2


def held_for_its_one_peak(row: dict) -> bool:
    """Whether one peak being all that saw a row is all that holds it at candidate.

    Read off the reasons :func:`apply_tiering` left: every pass that lowers a
    tier leaves one that caps, and a row its evidence put under the top band
    names the band. A neighbour held so is one whose line may be committed as a
    compound of its own, which is exactly what a claim reads back as its line.

    :param row: A committed monoisotopic row, after :func:`apply_tiering`.
    :return: True where the lone-peak rule is the only thing holding the row
        under ``assigned``.
    """
    if row.get("tier") != TIER_CANDIDATE:
        return False
    holding = {
        reason.get("rule")
        for reason in _provenance(row).get("tier_reasons") or []
        if reason.get("caps") or reason.get("rule") == REASON_EVIDENCE_BAND
    }
    return holding == {REASON_LONE_PEAK}


def _cap(row: dict) -> bool:
    """Take a row's top tier, if it still has one. Never promotes."""
    if row.get("tier") != TIER_ASSIGNED:
        return False
    row["tier"] = TIER_CANDIDATE
    return True
