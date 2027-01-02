"""What a sample's other channels say about a reading, and the readings of one
ion that nothing measured can tell apart.

A compound in a reagent-ionization spectrum rarely appears once. It appears
through whichever of the mode's channels it can take - protonated and
ammoniated, deprotonated and clustered with the reagent anion - and those are
independent observations of one neutral. Grouping a run's committed winners by
their neutral and counting the channels each was seen through is the mechanical
form of the adduct corroboration Stage A already does for curated compounds
(``mascope_tools.composition.corroboration``), which reaches only rows that
matched the library: 25 of 2,062 committed rows on the sparse Orbitrap set, 22
of 9,077 on the dense one, and none at all on the other six gate sets. This
reaches every committed row, because it needs nothing but the ledger.

Measured on the 43-sample gate, it is the strongest single separator the engine
has. Over the reference's own Assigned rows, the share this engine gets the
formula right on is 98.7% for a neutral seen in two or more channels against
54.7% for a lone one on the sparse Orbitrap set, 98.0 against 71.2 on the dense
one, 97.6 against 83.2 on the bromide set, 100 against 5.1 on one TOF set. It is
not brightness in disguise: inside every intensity decile of the sets big enough
to run one, the two populations stay as far apart as they are pooled.

Nothing here promotes a row on that evidence - the flag is recorded and step
2.4's mechanical tiers are where it is weighed. What this module does demote is
the one reading the flag's ABSENCE leaves resting on a prior, below.

The same-ion rule
-----------------

``[M+NH4]+`` on a neutral M and ``[M+H]+`` on the neutral M+NH3 are the same ion
formula. Not similar - the same, so the same exact mass, the same isotope
envelope, and the same fit score at every width. Nothing measured separates
them, and the engine does not pretend otherwise: the finder collapses the two
into one hypothesis before anything is ranked
(``heuristic_filter.elect_same_ion_families``, step 1.3) and elects a reading by
a stated policy - a closed-shell neutral first, then the mechanism carrying the
most mass, then the fewest molecules - so the ammoniated reading of M beats the
protonated reading of M+NH3, the nitrate cluster beats the deprotonated nitrate
ester, and protonated glucose beats the protonated dimer of C3H6O3. The
readings it displaces stay on the row as ``same_ion`` alternatives, carrying the
winner's own fit and mass error, because they are the same measurement split
differently rather than weaker hypotheses.

That policy is a prior, and a defensible one. What it is not is an observation:
on a run where nothing else saw the neutral, which molecule the ion came from is
the prior's answer and no part of the spectrum's. So a committed reading whose
ion also reads as another molecule is capped at ``candidate`` - keeping its
formula - unless something settled which reading it is. The reason says what
the two readings disagree about. :data:`REASON_AMBIGUOUS_NITROGEN` is the
analyte's nitrogen count: an ammonium, urea or nitrate adduct against a plain
channel, or two such adducts against each other, since urea through its proton
is ammonium plus isocyanic acid. :data:`REASON_AMBIGUOUS_ADDUCT` is the rest: a
bromide cluster against the deprotonated molecule that holds the hydrogen
bromide, a water cluster against the hydrate.

Four things settle it, and a row that one of them settles records which
(:data:`SAME_ION_SETTLED`):

- **A second channel.** If the same neutral is also committed through any other
  channel, the alternative reading would need a different analyte for each ion,
  the two differing by exactly the difference of the two channels' moieties -
  one neutral explains both, two coincidences are needed to avoid it. Unless the
  sample shows the other reading's molecule too, committed through one of the
  mode's own channels: then each reading has its own second observation, the
  argument cuts both ways, and the two are weighed, below. What the weighing
  asks depends on the row's channel. A reading through one of the mode's own
  channels is the mode's own reading of the ion - the operator declared that
  channel as what the source does - and its second channel still settles it
  unless the sample shows the other molecule ``partner_gate.PARTNER_MARGIN`` times as
  brightly as the row's own or more, or shows the row's own molecule through
  no other of the mode's channels at all: a rival has to beat the declared
  reading by the margin a contest demands, not merely fail to lose by it. The
  row then records the rival it weighed, with the ratio. A reading through a
  channel the run opened for itself has no such standing, and a rival the
  sample shows stays the doubt it is unless the stronger partner settles it.
- **The stronger partner.** Where the sample shows both molecules, the two are
  weighed the way the partner gate weighs two opportunistic readings
  (``partner_gate.apply_partner_gates``, ``partner_gate.outweighs``): where the row's
  molecule is committed through one of the mode's own channels on a peak
  ``partner_gate.PARTNER_MARGIN`` times as bright as the other's or more, the ion is
  settled, whichever channel the row is read through. A reading's own channel
  shows nothing for it: another peak of the row's molecule through the row's
  channel is the row's ion again, split or on a shoulder, and one of the other
  molecule through that reading's channel is the same ion read the other way.
  So on a mode with one channel of its own, such as protonation in ESI, the
  row's molecule has no partner but its own peak, and a rival the sample shows
  holds the row at candidate however faint it is.
- **A radical.** A neutral that breaks the nitrogen rule names a radical rather
  than a molecule, and the tiering pass refuses to hold one at the top tier on
  the measurement (``tiering.odd_electron_reason``: the reference engine confirms
  none of 1,794). A reading whose ion reads otherwise only as a radical has no
  rival. The carbonate radical anion's families are the common case - C5H8O5
  through ``[M-H]-`` is the radical C4H7O2 through ``[M+CO3]-`` - and exactly one
  reading of every such family is a radical.

The rule reaches every reagent, not only the ones that donate nitrogen. The
bromide prior looks borne out on the gate - the reference engine confirms 246 of
277 lone bromide readings against 79 of 409 lone nitrogen ones - but that engine
prefers the cluster reading by a policy of its own, so its agreement says the
two priors agree, not that the spectrum chose. A reading the spectrum cannot
tell from another molecule is not assigned on a prior (the plan owner's rule,
step 2.8).

A partner that is no second observation
---------------------------------------

Where a row's peak and its partner's are both isotope lines of one other
neutral, the partner is no second observation: two neutrals of one mass
overlap in every channel (``shared_lines``, MAS-1494). The row names each such
partner before this module reads it, and every count of its own neutral's
channels here leaves them out: its record, and what settles its ion's other
readings. A rival's partners are read off the whole ledger.

A list's row
------------

A Stage A row is matched rather than elected. A reference mirror's row is a
list's formula matched against every sample, and the same arithmetic reaches
it - dimethylformamide through ``[M+H]+`` is the same ion as acrolein through
``[M+NH4]+``. Such a row is given the readings the one family enumerator gives
its ion (``engine.record_same_ion_readings``) and asked what an election is
asked. A target library's row carries its family too and is asked the same:
the same-ion rule is a cap on the ion (``formula_shape.RULE_HALF``), which the
formula-shape exemption rule asks of every row, and neither a list nor a target
decides between readings of one ion (decision MAS-979, MAS-885). A target used
to settle it, which runs before that decision record as settled by
``"target_library"``.

A labelled reagent donates no nitrogen, and that is the whole reason to run
one: the 15N of a ``[M+[15N]O3]-`` reagent is 0.997 Da from an analyte's own
nitrogen, so the two readings are two ions at two masses and the spectrum
chooses between them. The finder never proposes the labelled neutral, and a
reading whose neutral carries a labelled atom is not weighed if one ever
reaches a row (:func:`carries_label`): the label is the reagent's, and an
analyte does not carry it.

Two more readings of the same ledger, recorded and not weighed
--------------------------------------------------------------

Step 4.16 reads two more layers of the adduct model
(``mascope_tools.composition.corroboration``), each off the peak a neutral
is read at through each channel: the brightest monoisotopic row committing
it at candidate or better (:func:`brightest_by_channel`).

- **The ratio of a neutral's channels** (:data:`INTENSITY_CONSISTENCY`): per
  pair of its channels, ``ln(I_b / I_a)`` read against the same pair's ratio
  over the sample's other neutrals, in their robust spread, and its band. It
  is the per-sample point of the ratio the continuity pass reads across a
  batch (step 4.11).
- **In-source fragments** (:data:`IN_SOURCE_FRAGMENT_OF`,
  :data:`IN_SOURCE_FRAGMENTS`): two neutrals committed through one channel,
  one the other less a small neutral an ion sheds in the source, the lighter
  on the shorter peak. The tiering pass names the pair on the lighter row as
  a reason that caps nothing.

Neither enters ``p_correct`` or a tier. On the anchor-swap benchmark
(``tooling/score_eval/corroboration_benchmark.py``) a real adduct pair's ratio
sits in its sample's consistent band less often than a chance pair's, so the
ratio corroborates no consistency; and a peak one loss below a real ion is
nearly as likely as one the same neutral above it, the spectrum's lattice of
related formulas rather than fragmentation, nitric acid aside. The measurement
is step 4.16's in ``docs/dev/assignment_quality_plan.md``.
"""

from __future__ import annotations

import math
import re
from typing import NamedTuple

from mascope_backend.api.new.peak_assignments.engine import (
    CORROBORATION_RULE,
    is_reference_mirror_row,
    shows_molecule,
    tier_under_ceiling,
)
from mascope_backend.api.new.peak_assignments.mass_gate import is_committed
from mascope_backend.api.new.peak_assignments.partner_gate import (
    PARTNER_GATE_UNMET,
    PARTNER_MARGIN,
    outweighs,
    partner_ratio,
)
from mascope_backend.api.new.peak_assignments.peak_facts import _count_word
from mascope_backend.api.new.peak_assignments.row_terms import ROLE_ISO_CHILD, ROLE_M0
from mascope_backend.api.new.peak_assignments.tiers import (
    TIER_ASSIGNED,
    TIER_CANDIDATE,
    TIER_RANK,
)
from mascope_backend.api.new.peak_assignments.uncounted_partners import uncounted_ids
from mascope_tools.composition.corroboration import (
    RATIO_BANDS,
    channel_ratio_consistency,
    in_source_fragment_pairs,
)
from mascope_tools.composition.custom_elements import CUSTOM_ELEMENTS
from mascope_tools.composition.heuristic_filter import (
    element_counts,
    neutral_is_closed_shell,
)
from mascope_tools.composition.mechanism_notation import (
    MechanismNotationError,
    parse_mechanism,
)
from mascope_tools.composition.utils import (
    formula_identity,
    parse_composition,
    parse_ionization,
)


#: How many distinct channels a neutral needs before the run calls it
#: corroborated. Two, because the second one is the whole of the evidence: one
#: channel is the observation being judged and any second channel is an
#: independent measurement of the same neutral through different chemistry.
CHANNELS_FOR_CORROBORATION = 2

#: The reason a row carries whose ion also reads as a molecule with another
#: nitrogen count, when nothing settled which.
REASON_AMBIGUOUS_NITROGEN = "ambiguous_nitrogen"

#: The reason a row carries whose ion also reads as another molecule with the
#: same nitrogen count, when nothing settled which.
REASON_AMBIGUOUS_ADDUCT = "ambiguous_adduct"

#: The two reasons, in the order a record is read for them.
AMBIGUITY_REASONS = (REASON_AMBIGUOUS_NITROGEN, REASON_AMBIGUOUS_ADDUCT)

#: The flag the finder puts on a same-ion alternative: not a weaker hypothesis
#: but this row's own measurement, split differently between analyte and
#: mechanism (``untargeted_rows.untargeted_matches_to_peak_assignments``).
SAME_ION = "same_ion"

#: An explicitly labelled atom in a formula: the bracketed isotope form the
#: finder writes a labelled reagent's atom in (``[15N]``).
_LABELLED_ATOM = re.compile(r"\[\d+[A-Z][a-z]?\]")

#: The record a row carries whose ion reads another way, where something
#: settled which reading it is - and what did.
SAME_ION_SETTLED = "same_ion_settled"
SETTLED_BY_SECOND_CHANNEL = "second_channel"
SETTLED_BY_PARTNER = "partner"
SETTLED_BY_RADICAL = "radical"

#: The record a row carries of its channel's ratios to its neutral's other
#: channels, each read against the same pair's over the sample's other
#: neutrals (step 4.16).
INTENSITY_CONSISTENCY = "intensity_consistency"

#: The records a row carries of the in-source fragment pairs it is in: the
#: neutrals it may be a fragment of, and those that may be its fragments, each
#: through the row's own channel (step 4.16).
IN_SOURCE_FRAGMENT_OF = "in_source_fragment_of"
IN_SOURCE_FRAGMENTS = "in_source_fragments"


def donates_nitrogen(notation: str | None) -> bool:
    """Whether this channel's moiety carries nitrogen an analyte could carry.

    Asked of the mechanism rather than of a table of known reagents, so a
    deployment that adds a channel is described for free. The run records the
    answer (``reagent_channels``); the same-ion rule itself reads the nitrogen
    of the two readings' neutrals, which says the same thing for a pair of
    channels and also covers two donors against each other.

    A LABELLED moiety answers False. ``[M+[15N]O3]-`` carries a nitrogen no analyte
    has - 0.997 Da from the ordinary one - so the deprotonated nitrate ester is
    a different ion at a different mass, and the spectrum, not a prior, chooses
    between them. That is the whole point of running a labelled reagent. The
    check is explicit here rather than left to the parser: ``parse_ionization``
    re-spells the bracketed form production sends into the caret form, which
    ``element_counts`` then cannot read, so such a row would fall out of the rule
    anyway - but for a reason that reads like an accident and would go silently
    wrong the day either of those two behaviours changed.

    :param notation: A mechanism, in either notation (``"[M+NH4]+"``,
        ``"[M-H]-"``).
    :return: Whether a reported analyte nitrogen could be this channel's instead.
    """
    if not notation:
        return False
    try:
        moiety = parse_ionization(notation).formula
    except Exception:  # noqa: BLE001 - a mechanism nobody can parse gates nothing
        return False
    if not moiety or any(symbol in moiety for symbol in CUSTOM_ELEMENTS):
        return False
    counts = element_counts(moiety)
    return bool(counts) and counts.get("N", 0) > 0


def nitrogen_donating_channels(notations: list[str]) -> frozenset[str]:
    """Which of this sample's channels could be carrying a reported nitrogen."""
    return frozenset(notation for notation in notations if donates_nitrogen(notation))


def same_ion_readings(row: dict, notation_by_id: dict[str, str]) -> list[dict]:
    """The readings of this row's ion that the row's own reading displaced.

    Read off the row rather than re-derived. On an election the finder already
    decided which readings of one ion exist - it enumerated them, elected one
    and kept the rest - so asking the row is asking what this run actually
    proposed, where rebuilding a candidate from the element grid would ask what
    it might have. A Stage A row carries the family the same enumerator gives
    its ion, written onto it before this pass runs.

    :param row: A committed assignment row.
    :param notation_by_id: The run's mechanisms, by the id the rows carry.
    :return: The displaced readings, each with its channel notation resolved.
    """
    readings = []
    for alternative in row.get("alternatives") or []:
        if not alternative.get(SAME_ION):
            continue
        # An opportunistic reading the partner gate displaced: the sample was
        # asked to bear it out and did not, so it is no doubt about the reading
        # it did bear out (``partner_gate.apply_partner_gates``). One its contest
        # outweighed the sample did bear out, and is weighed again here.
        if alternative.get("partner_gate") == PARTNER_GATE_UNMET:
            continue
        notation = notation_by_id.get(str(alternative.get("ionization_mechanism_id")))
        if notation:
            readings.append({**alternative, "channel": notation})
    return readings


def other_readings(row: dict, notation_by_id: dict[str, str]) -> list[dict]:
    """The readings of this row's ion that name another neutral.

    A reading of the row's own neutral is the row's reading again, whatever
    channel it names: one ion and one neutral leave one moiety between them. A
    family can hold one - a channel searched twice proposes every neutral
    through it twice, and the election keeps the twin - and it is no other
    reading of the ion.

    :param row: A committed monoisotopic row.
    :param notation_by_id: The run's mechanisms, by the id the rows carry.
    :return: The displaced readings that name another neutral.
    """
    own_neutral = formula_identity(row.get("assigned_formula"))
    return [
        reading
        for reading in same_ion_readings(row, notation_by_id)
        if formula_identity(reading.get("assigned_formula")) != own_neutral
    ]


def carries_label(formula: str | None) -> bool:
    """Whether a neutral carries an explicitly labelled atom.

    A labelled reagent's atom, written ``[15N]`` or ``^N``: a reading that puts
    one on the analyte names an analyte the source does not make.
    """
    text = str(formula or "")
    return bool(_LABELLED_ATOM.search(text)) or any(
        symbol in text for symbol in CUSTOM_ELEMENTS
    )


def is_molecule(formula: str | None) -> bool:
    """Whether a reading's neutral is a closed-shell molecule.

    A formula nothing can read is not one: the rule that asks this caps a row
    on the answer, and a rule that caps fails open.
    """
    text = str(formula or "")
    return element_counts(text) is not None and neutral_is_closed_shell(text)


def nitrogen_count(formula: str | None) -> int:
    """How many nitrogen atoms a neutral carries; 0 for one nothing can read."""
    return (element_counts(str(formula or "")) or {}).get("N", 0)


def ambiguity_detail(row: dict, rule: str, ambiguity: dict) -> str:
    """What a reading its ion shares with another molecule says about the row.

    :param row: A committed monoisotopic row.
    :param rule: One of the cross-channel pass's ambiguity reasons.
    :param ambiguity: Its record: the rival molecule and its channel, and on a
        corroborated row the sample's own showing of the rival (``shown``) and
        the ratio of the two molecules' partners, the row's over the rival's.
    :return: The reason's sentence.
    """
    alternative = ambiguity.get("alternative") or "another molecule"
    via = ambiguity.get("via") or "another channel"
    if rule == REASON_AMBIGUOUS_NITROGEN:
        difference = nitrogen_count(alternative) - nitrogen_count(
            row.get("assigned_formula")
        )
        moved = (
            f", which puts {_count_word(abs(difference))} "
            f"{'more' if difference > 0 else 'fewer'} nitrogen on the analyte"
            if difference
            else ""
        )
        reading = f"the same ion reads as {alternative} through {via}{moved}"
        question = "the count"
    else:
        reading = (
            f"the same ion reads as {alternative} through {via}, another molecule "
            "the spectrum cannot tell from this one"
        )
        question = "which"
    if ambiguity.get("shown") is not True:
        return f"{reading}, and no second channel of this run settles {question}"
    # The sample commits the rival's molecule too, so a second channel of the
    # row's own is no longer the whole of the evidence.
    ratio = ambiguity.get("ratio")
    if not isinstance(ratio, (int, float)):
        return (
            f"{reading}, and the sample also commits {alternative} through one of "
            f"the mode's own channels, so a second channel does not settle {question}"
        )
    both = f"{reading}; the sample commits both molecules through the mode's own "
    if ratio < 1:
        return (
            f"{both}channels, {alternative} on the brighter peak, so a second "
            f"channel does not settle {question}"
        )
    # Rounded down, so a ratio short of the margin never reads as it.
    shown = math.floor(ratio * 10) / 10
    return (
        f"{both}channels, {row.get('assigned_formula')} on a peak only {shown:.1f} "
        f"times as bright as {alternative}'s, short of the {PARTNER_MARGIN:g} "
        f"times that would settle {question}"
    )


def settled_detail(row: dict, settled: dict) -> str:
    """Why another reading of the row's ion takes nothing from it.

    :param row: A committed monoisotopic row.
    :param settled: The cross-channel pass's record: the other reading, its
        channel, what settled it and, for a second channel, which; for the
        stronger partner, and for a second channel that settled the mode's own
        reading against a rival the sample shows too, the ratio of the two
        molecules' partners.
    :return: The reason's sentence.
    """
    other = settled.get("alternative") or "another neutral"
    reading = (
        f"the same ion also reads as {other}"
        f" through {settled.get('via') or 'another channel'}"
    )
    by = settled.get("by")
    if by == SETTLED_BY_RADICAL:
        return f"{reading}, a radical rather than a molecule, so it is no rival"
    if by == SETTLED_BY_PARTNER:
        ratio = settled.get("ratio")
        strength = (
            f"on a peak {math.floor(ratio)} times as bright as {other}'s"
            if isinstance(ratio, (int, float))
            else f"more strongly than {other}"
        )
        return (
            f"{reading}; the sample commits {row.get('assigned_formula')} through "
            f"one of the mode's own channels {strength}, which settles it"
        )
    through = ", ".join(settled.get("through") or []) or "another channel"
    if by == SETTLED_BY_SECOND_CHANNEL:
        formula = row.get("assigned_formula")
        channel = f"{reading}; {formula} is also committed through {through}"
        if "ratio" not in settled:
            return f"{channel}, which settles it"
        # The mode's own reading, against a rival the sample shows too. The
        # ratio is the row's over the rival's, rounded down, and is not
        # inverted into a number here: the margin was read from the rival's
        # side, and an inverted rounded ratio could read as the margin.
        ratio = settled.get("ratio")
        rival = f"the sample commits {other} through one of the mode's own channels"
        if isinstance(ratio, (int, float)) and ratio >= 1:
            return (
                f"{channel}, which settles it: {rival} too, on a peak no brighter "
                f"than {formula}'s"
            )
        peak = (
            "on a brighter peak but not one"
            if isinstance(ratio, (int, float))
            else "but not on a peak"
        )
        return (
            f"{channel}, which settles it: {rival} too, {peak} "
            f"{PARTNER_MARGIN:g} times as bright as {formula}'s, which it would "
            "take to doubt the mode's own reading"
        )
    return reading


def ambiguity_of(row: dict, reading: dict) -> str:
    """What two readings of one ion disagree about.

    :param row: A committed monoisotopic row.
    :param reading: Another reading of its ion, a molecule.
    :return: :data:`REASON_AMBIGUOUS_NITROGEN` where the two put a different
        number of nitrogen atoms on the analyte, else
        :data:`REASON_AMBIGUOUS_ADDUCT`.
    """
    if nitrogen_count(row.get("assigned_formula")) != nitrogen_count(
        reading.get("assigned_formula")
    ):
        return REASON_AMBIGUOUS_NITROGEN
    return REASON_AMBIGUOUS_ADDUCT


def sharpest(row: dict, readings: list[dict]) -> dict | None:
    """The reading of one ion that doubts the row most sharply.

    One that puts a different number of nitrogen atoms on the analyte: the
    count is the sharper doubt, and the order the family was stored in does
    not decide which doubt the row records. Otherwise the first.

    :param row: A committed monoisotopic row.
    :param readings: Other readings of its ion, molecules.
    :return: The reading, or None where there are none.
    """
    return next(
        (
            reading
            for reading in readings
            if ambiguity_of(row, reading) == REASON_AMBIGUOUS_NITROGEN
        ),
        readings[0] if readings else None,
    )


def weighed(
    row: dict,
    channel: str | None,
    reading: dict,
    partners: dict[str, list[tuple[str, float]]],
) -> dict | None:
    """How strongly the sample shows the row's molecule against a reading's.

    Each read as the partner gate reads a partner (``partner_gate.apply_partner_gates``):
    the brightest row that commits the neutral through one of the mode's own
    channels (:func:`partner_heights`). Rows through the row's own channel are
    left out of its molecule's, the row itself with them: its peak is the one
    ion both readings explain, and another peak of the same neutral through the
    same channel is that ion again, split or on a shoulder - the same evidence,
    as :func:`partner_tier` counts it. Rows through the reading's channel are
    left out of the reading's molecule's for the same reason: each is the same
    ion read the other way.

    :param row: A committed monoisotopic row.
    :param channel: The row's own channel.
    :param reading: Another reading of its ion, a molecule.
    :param partners: :func:`partner_heights`.
    :return: None where the sample does not commit the reading's molecule
        through a mode channel. Otherwise the ratio of the two partners' peaks,
        the row's over the reading's (``partner_gate.partner_ratio``, None where the
        row's molecule has no partner of its own); whether it settles the
        reading (``partner_gate.outweighs``, ``decisive``); and whether the margin
        read from the reading's side goes to the reading (``rival_decisive``):
        its molecule's peak is ``partner_gate.PARTNER_MARGIN`` times as bright as the
        row's or more, or the row's molecule has no partner at all.
    """
    theirs = [
        height
        for through, height in partners.get(
            formula_identity(reading.get("assigned_formula")), ()
        )
        if through != reading.get("channel")
    ]
    if not theirs:
        return None
    other = max(theirs)
    ours = [
        height
        for through, height in partners.get(
            formula_identity(row.get("assigned_formula")), ()
        )
        if through != channel
    ]
    own = max(ours, default=0.0)
    return {
        "ratio": partner_ratio(own, other),
        "decisive": outweighs(own, other),
        "rival_decisive": not ours or outweighs(other, own),
    }


def same_ion_question(
    row: dict,
    notation_by_id: dict[str, str],
    *,
    corroborated: bool,
    partners: dict[str, list[tuple[str, float]]] | None = None,
    minor_channels: frozenset[str] = frozenset(),
) -> tuple[str, dict] | None:
    """Whether this row's ion reads another way, and what that leaves it.

    Only readings this can weigh are asked: one whose formula nothing can
    parse, or that puts a labelled atom on the analyte (:func:`carries_label`),
    is neither a molecule nor a radical. A row whose own channel the run cannot
    name is not asked at all, as a formula nothing can read is not.

    Where the ion reads as more than one molecule, the rival is the one that
    doubts it most sharply (:func:`sharpest`).

    A reading whose molecule the sample also commits through one of the mode's
    own channels is weighed against the row's own (:func:`weighed`): where the
    sample shows the row's molecule ``partner_gate.PARTNER_MARGIN`` times as brightly
    or more, the stronger partner settles it. Otherwise the reading has a second
    observation of its own, and the row's is no longer the whole of the
    evidence. A row read through a channel the run opened for itself is then in
    doubt, and a corroborated one records the rival the sample shows, marked
    ``shown``. The mode's own reading is in doubt only where the margin, read
    from the other side, goes to the reading: its molecule is shown
    ``partner_gate.PARTNER_MARGIN`` times as brightly as the row's or more, or the
    row's own molecule is shown through no other of the mode's channels. Short
    of that, the declared reading stands on its second channel.

    Where nothing is left in doubt, the row names the reading that doubted it
    most sharply and what settled that one, a reading the sample shows first:
    its weighing is on the record.

    :param row: A committed monoisotopic row.
    :param notation_by_id: The run's mechanisms, by the id the rows carry.
    :param corroborated: Whether a second channel committed the row's neutral.
    :param partners: :func:`partner_heights`; nothing is shown where it is not
        given.
    :param minor_channels: The run's opportunistic channels. A row through any
        other channel is the mode's own reading of its ion; none by default,
        where every channel is the mode's own.
    :return: None where the ion has no other reading this can weigh. Otherwise
        the reason and its record: one of :data:`AMBIGUITY_REASONS` with the
        rival molecule where nothing settled it - on a corroborated row with
        ``shown`` and the partners' ``ratio`` - or :data:`SAME_ION_SETTLED` with
        the reading and what settled it (``by``, and the partners' ``ratio``
        where the reading was weighed: settled by the stronger partner, or by
        the second channel of the mode's own reading short of the margin).
    """
    channel = notation_by_id.get(str(row.get("ionization_mechanism_id")))
    if channel is None:
        return None
    others = [
        reading
        for reading in other_readings(row, notation_by_id)
        if element_counts(str(reading.get("assigned_formula") or "")) is not None
        and not carries_label(reading.get("assigned_formula"))
    ]
    if not others:
        return None
    molecules = [
        reading for reading in others if is_molecule(reading.get("assigned_formula"))
    ]
    if not molecules:
        return SAME_ION_SETTLED, {**_named(others[0]), "by": SETTLED_BY_RADICAL}
    weight = {
        id(reading): weighed(row, channel, reading, partners or {})
        for reading in molecules
    }
    # The mode's own reading, on a second channel: a rival the sample shows has
    # to outweigh it by the margin rather than merely fail to lose by it.
    declared = corroborated and channel not in minor_channels

    def doubts_it(reading: dict) -> bool:
        found = weight[id(reading)]
        if found is None:
            # A second channel settles every rival the sample does not show.
            return not corroborated
        if found["decisive"]:
            return False
        return not declared or found["rival_decisive"]

    doubts = [reading for reading in molecules if doubts_it(reading)]
    if not doubts:
        # A reading the sample shows was weighed, and the weighing is what
        # the record can say beyond the tier: the ratio, and whether the
        # stronger partner or the second channel settled it. So such a
        # reading is named before a sharper one the sample does not show.
        settled = sharpest(
            row, [reading for reading in molecules if weight[id(reading)] is not None]
        ) or sharpest(row, molecules)
        found = weight[id(settled)]
        if found is not None and found["decisive"]:
            return SAME_ION_SETTLED, {
                **_named(settled),
                "by": SETTLED_BY_PARTNER,
                "ratio": found["ratio"],
            }
        record = {**_named(settled), "by": SETTLED_BY_SECOND_CHANNEL}
        if found is not None:
            # A rival the sample shows, short of the margin that would doubt
            # the mode's own reading: weighed, and recorded as weighed.
            record["ratio"] = found["ratio"]
        return SAME_ION_SETTLED, record
    rival = sharpest(row, doubts)
    record = _named(rival)
    if corroborated:
        record["shown"] = True
        record["ratio"] = weight[id(rival)]["ratio"]
    return ambiguity_of(row, rival), record


def _named(reading: dict) -> dict:
    """The reading a record names: its neutral and its channel."""
    return {"alternative": reading.get("assigned_formula"), "via": reading["channel"]}


def neutral_counts(formula: str | None) -> dict[str, int] | None:
    """A neutral's element counts, however its formula was written.

    A formula the element counter cannot read is read as its identity is
    (``utils.formula_identity``): a target library holds what a person typed,
    and ``C6H4(CH3)2`` is the xylene a search writes ``C8H10``.

    :return: The counts, or None for a formula nothing can read.
    """
    text = str(formula or "")
    counts = element_counts(text)
    if counts is None:
        try:
            counts = {
                symbol: count
                for symbol, count in parse_composition(text).items()
                if count
            }
        except Exception:  # noqa: BLE001 - an unreadable formula has no counts
            counts = None
    return counts or None


def channels_by_neutral(
    assignments: list[dict],
    notation_by_id: dict[str, str],
    minor_channels: frozenset[str] = frozenset(),
) -> dict[str, dict[str, str | None]]:
    """Which channels each committed neutral was seen through, and how well.

    The one second-channel rule in its corroboration configuration
    (``engine.CORROBORATION_RULE``, which says why it differs from the
    others): any channel the run searched, at any tier, since corroboration
    is counted here and the partner's tier is weighed, not barred.
    Monoisotopic rows only. An isotopologue is its parent's ion measured on a
    second line of the same envelope, not a second channel, so counting it
    would let one observation corroborate itself.

    Keyed on the neutral's identity (``utils.formula_identity``), the one the
    partner gate reads, rather than on its written formula: a curated row
    spells one explicit ("C1H4N2O1") where an untargeted row does
    not ("CH4N2O"), so the same neutral seen through Stage A and Stage B would
    otherwise fail to group. It changes three rows on the gate - urea, seen
    through the carbonate channel and through the curated rows on the bromide
    TOF set, whose corroborated count is 184 where the written key gave 181.

    The tier travels with the channel because this map is also the index the
    partner lookup reads. Built in one pass over the ledger, it answers "what
    else saw this neutral, and how confidently" with a dict read; asking the
    ledger itself per row made the pass quadratic and doubled the run time on
    the dense sets (one TOF set 236 -> 452 s over its six samples). A row's
    tier is read under the mass gate's ceiling
    (``engine.tier_under_ceiling``), the tier that gate's cap leaves it at.

    :param assignments: Every row built for this sample.
    :param notation_by_id: The run's mechanisms, by the id the rows carry.
    :param minor_channels: The run's opportunistic channels, which the rule
        does not count (MAS-1891 measurement); none by default.
    :return: Per normalized neutral, the best tier committed on each channel
        (None where a row carried a tier this module does not rank).
    """
    seen: dict[str, dict[str, str | None]] = {}
    for row in assignments:
        if not CORROBORATION_RULE.is_partner(row, notation_by_id, minor_channels):
            continue
        notation = notation_by_id[str(row.get("ionization_mechanism_id"))]
        by_channel = seen.setdefault(formula_identity(row.get("assigned_formula")), {})
        tier = tier_under_ceiling(row)
        tier = tier if tier in TIER_RANK else None
        if notation not in by_channel or _outranks(tier, by_channel[notation]):
            by_channel[notation] = tier
    return seen


def _outranks(tier: str | None, other: str | None) -> bool:
    """Whether ``tier`` is the stronger of two tiers, unrankable counting last."""
    if tier is None:
        return False
    return other is None or TIER_RANK[tier] > TIER_RANK[other]


def partner_tier(channels: dict[str, str | None], own: str | None) -> str | None:
    """The best tier any channel other than this row's committed the neutral at.

    A partner's own confidence is most of what the corroboration flag is worth -
    measured on the gate, an assigned partner and a candidate one corroborate
    about equally on an Orbitrap while a below-assignability one is weaker, and
    on the TOF sets most partners sit below assignability - so the row records it
    and step 2.4 weighs it rather than counting rows.

    :param channels: This neutral's channels and their best tiers.
    :param own: The channel of the row being described, excluded whole: another
        row of the same neutral through the same channel is the same evidence.
    :return: The strongest partner tier, or None where there is no partner.
    """
    best: str | None = None
    for channel, tier in channels.items():
        if channel != own and _outranks(tier, best):
            best = tier
    return best


def _height(row: dict) -> float:
    """A row's peak height, 0 for one that has none."""
    try:
        height = float(row.get("sample_peak_intensity") or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return height if math.isfinite(height) else 0.0


def partner_heights(
    assignments: list[dict],
    notation_by_id: dict[str, str],
    minor_channels: frozenset[str],
) -> dict[str, list[tuple[str, float]]]:
    """How the sample shows each neutral through the mode's own channels.

    Per neutral, the peak height of every row through which the sample shows
    it (``engine.shows_molecule``): the partner gate's partner and the
    fragment claim's reading shown elsewhere, by the one test. A reading of
    one of these names a molecule the sample itself bears out, which no prior
    sets aside; an opportunistic channel shows nothing on its own.

    :param assignments: Every row built for this sample.
    :param notation_by_id: The run's mechanisms, by the id the rows carry.
    :param minor_channels: The run's opportunistic channels.
    :return: Per neutral (:func:`formula_identity`), each such row's channel and
        height, the channel so that a reading's own can be left out
        (:func:`weighed`).
    """
    heights: dict[str, list[tuple[str, float]]] = {}
    for row in assignments:
        if not shows_molecule(row, notation_by_id, minor_channels):
            continue
        notation = notation_by_id[str(row.get("ionization_mechanism_id"))]
        neutral = formula_identity(row.get("assigned_formula"))
        heights.setdefault(neutral, []).append((notation, _height(row)))
    return heights


def brightest_by_channel(
    assignments: list[dict], notation_by_id: dict[str, str]
) -> dict[str, dict[str, dict]]:
    """The peak each neutral is read at through each channel.

    Per neutral, per channel, the brightest monoisotopic row that commits it at
    candidate or better - the partner gate's bar for a partner
    (:func:`partner_heights`). Another row of the neutral through the same
    channel is that ion again, split or on a shoulder, so one peak per channel
    is read, as the continuity pass reads one batch peak per channel. Of two
    rows as bright, the first is kept.

    :param assignments: Every row built for this sample.
    :param notation_by_id: The run's mechanisms, by the id the rows carry.
    :return: Per neutral (:func:`formula_identity`), per channel, the row.
    """
    brightest: dict[str, dict[str, dict]] = {}
    for row in assignments:
        if (
            not is_committed(row)
            or row.get("role") != ROLE_M0
            or tier_under_ceiling(row) not in (TIER_ASSIGNED, TIER_CANDIDATE)
        ):
            continue
        notation = notation_by_id.get(str(row.get("ionization_mechanism_id")))
        if not notation:
            continue
        by_channel = brightest.setdefault(
            formula_identity(row.get("assigned_formula")), {}
        )
        held = by_channel.get(notation)
        if held is None or _height(row) > _height(held):
            by_channel[notation] = row
    return brightest


def intensity_consistency(
    brightest: dict[str, dict[str, dict]],
) -> tuple[dict[int, list[dict]], dict]:
    """Each neutral's channel ratios, read against the sample's other neutrals'.

    The reading of a pair is recorded on both of its rows: each is one of the
    two peaks the ratio was read off.

    :param brightest: :func:`brightest_by_channel`.
    :return: The records per row (by the row's identity), and what the run
        records of them.
    """
    heights = {
        neutral: {channel: _height(row) for channel, row in channels.items()}
        for neutral, channels in brightest.items()
    }
    readings = channel_ratio_consistency(heights)
    records: dict[int, list[dict]] = {}
    bands = {band: 0 for _, band in RATIO_BANDS}
    for neutral, found in readings.items():
        for reading in found:
            bands[reading.band] += 1
            for channel in reading.pair:
                records.setdefault(id(brightest[neutral][channel]), []).append(
                    reading.as_record()
                )
    summary = {
        "neutrals": len(readings),
        "readings": sum(bands.values()),
        "bands": bands,
        "rows": len(records),
    }
    return records, summary


def _multimer(notation: str) -> int:
    """How many molecules a channel's ion holds; one when nothing reads the
    notation, as the pairing read every channel before multimers."""
    try:
        return parse_mechanism(notation).multimer
    except MechanismNotationError:
        return 1


def in_source_fragments(
    brightest: dict[str, dict[str, dict]],
) -> tuple[dict[int, list[dict]], dict[int, list[dict]], dict]:
    """The pairs of neutrals one channel commits that are one in-source loss apart.

    A neutral less a loss that the same channel also commits may be the
    heavier one's fragment rather than a compound of its own, where its peak
    is the shorter: a fragment's ions are its precursor's, so one taller than
    its precursor would need most of that ion to break up in a soft source,
    and the pair is the spectrum's lattice of related formulas instead. On a
    dense sample that is much of what the loss table finds: of a demo uronium
    sample's 1,230 committed monoisotopic rows, 778 are another's less a loss
    through the same channel, in 55% of those pairs the lighter peak is the
    taller, and 489 rows are left named. A neutral whose formula carries a
    labelled atom, or nothing can read, is in no pair.

    Nor is a pair through a channel whose ion holds more than one molecule,
    ``[2M+H]+``: there the two ions are the loss times the molecule count
    apart, and a dimer that sheds the loss once is ``[2M+H-H2O]+``, not the
    lighter neutral's dimer. The record is display only, so such a channel
    records nothing rather than a gap its ions do not have.

    :param brightest: :func:`brightest_by_channel`.
    :return: Per row (by its identity), the neutrals it may be a fragment of,
        the brightest first; per row, the neutrals that may be its fragments;
        and what the run records of them.
    """
    by_channel: dict[str, dict[str, dict]] = {}
    for neutral, channels in brightest.items():
        for channel, row in channels.items():
            by_channel.setdefault(channel, {})[neutral] = row
    fragment_of: dict[int, list[tuple[float, dict]]] = {}
    fragments: dict[int, list[dict]] = {}
    by_loss: dict[str, int] = {}
    taller = 0
    for channel in sorted(by_channel):
        if _multimer(channel) != 1:
            continue
        rows = by_channel[channel]
        counts = {
            neutral: found
            for neutral, row in rows.items()
            if not carries_label(row.get("assigned_formula"))
            and (found := neutral_counts(row.get("assigned_formula")))
        }
        for pair in in_source_fragment_pairs(counts):
            parent, fragment = rows[pair.parent], rows[pair.fragment]
            parent_height = _height(parent)
            if not _height(fragment) < parent_height:
                taller += 1
                continue
            # Four significant figures, not decimals: a fragment under 5e-5 of
            # its parent would otherwise store 0.
            ratio = float(f"{_height(fragment) / parent_height:.4g}")
            by_loss[pair.loss] = by_loss.get(pair.loss, 0) + 1
            fragment_of.setdefault(id(fragment), []).append(
                (
                    parent_height,
                    {
                        "parent": parent.get("assigned_formula"),
                        "loss": pair.loss,
                        "via": channel,
                        "parent_peak_assignment_id": parent.get("peak_assignment_id"),
                        "height_ratio": ratio,
                    },
                )
            )
            fragments.setdefault(id(parent), []).append(
                {
                    "fragment": fragment.get("assigned_formula"),
                    "loss": pair.loss,
                    "via": channel,
                    "fragment_peak_assignment_id": fragment.get("peak_assignment_id"),
                    "height_ratio": ratio,
                }
            )
    ordered = {
        key: [entry for _, entry in sorted(found, key=lambda item: -item[0])]
        for key, found in fragment_of.items()
    }
    summary = {
        "pairs": sum(by_loss.values()),
        "by_loss": dict(sorted(by_loss.items())),
        "fragment_rows": len(ordered),
        # Neutrals one loss apart whose lighter peak is the taller, or of the
        # same height: no fragment of the heavier.
        "lighter_peak_taller": taller,
    }
    return ordered, fragments, summary


def apply_cross_channel(
    assignments: list[dict],
    *,
    notation_by_id: dict[str, str],
    minor_channels: frozenset[str] = frozenset(),
) -> dict:
    """Record each commit's channels, and cap the readings nothing settled.

    :func:`read_cross_channel` and then :func:`cap_cross_channel`. The
    parameters are :func:`read_cross_channel`'s.

    :return: A JSON-serializable summary for the run's config.
    """
    return cap_cross_channel(
        assignments,
        read_cross_channel(
            assignments, notation_by_id=notation_by_id, minor_channels=minor_channels
        ),
    )


def read_cross_channel(
    assignments: list[dict],
    *,
    notation_by_id: dict[str, str],
    minor_channels: frozenset[str] = frozenset(),
    given_channels: frozenset[str] = frozenset(),
) -> dict:
    """Record each commit's channels, and the readings nothing settled,
    lowering no tier (:func:`cap_cross_channel`).

    Modifies the rows' provenance in place, after both stages have built them:
    which channels a neutral was seen through is a property of the whole
    ledger. Every tier it reads is read under the mass gate's ceiling
    (``engine.tier_under_ceiling``), so what it records is the same before
    and after that gate's cap.

    Every committed monoisotopic row whose ion reads another way records what
    that leaves it (:func:`same_ion_question`): the rival molecule where nothing
    settled it, which :func:`cap_cross_channel` caps at ``candidate``, or what
    settled it. The rival is recorded whether or not the cap lowers the tier -
    a row its evidence already put below says so too - and only the cap counts
    as ``capped``.

    :param assignments: Every row built for this sample, modified in place. A
        row does not count the partners it names (``uncounted_partners``).
    :param notation_by_id: The run's mechanisms, by the id the rows carry.
    :param minor_channels: The run's opportunistic channels. A neutral committed
        through any other channel is one the sample shows
        (:func:`partner_heights`), and a row read through one is the mode's own
        reading of its ion, which a rival the sample shows has to outweigh by
        the margin; none by default, where every channel is the mode's own.
    :param given_channels: The secondary channels the sample's spectrum did
        not open that a batch decision measured on it reads through
        (``ResolvedProfile.given_channels``). A row through one reads the
        whole ledger; any other row reads it without them (:func:`_ledgers`).
    :return: A JSON-serializable summary for the run's config, whose counts
        of capped rows :func:`cap_cross_channel` fills in.
    """
    channels_searched = sorted(set(notation_by_id.values()))
    donors = nitrogen_donating_channels(channels_searched)
    whole, own = _ledgers(assignments, notation_by_id, minor_channels, given_channels)
    summary = {
        "channels": channels_searched,
        "reagent_channels": sorted(donors),
        "min_channels": CHANNELS_FOR_CORROBORATION,
        # How much brighter the row's molecule has to be shown than a rival's
        # the sample also shows for the stronger partner to settle it.
        "partner_margin": PARTNER_MARGIN,
        "committed_m0": 0,
        "neutrals": len(whole.channels),
        "corroborated": 0,
        # Rows whose ion also reads as another molecule that nothing settled,
        # by what the two readings disagree about.
        REASON_AMBIGUOUS_NITROGEN: 0,
        REASON_AMBIGUOUS_ADDUCT: 0,
        "capped": 0,
        # Of the counts above, the rows a reference mirror committed: a list's
        # formula is matched rather than elected, so its reach is a different
        # question from the search's.
        "ambiguous_nitrogen_mirror": 0,
        "ambiguous_adduct_mirror": 0,
        "capped_mirror": 0,
        # Of the rows those count, the ones a second channel corroborates,
        # which it does not settle against a rival the sample also shows.
        "shown_rival": 0,
        # Rows read through the mode's own channel that a second channel
        # settled against the rival they name, which the sample shows too,
        # but not by the margin that would doubt the mode's own reading. A
        # settled row names a weighed rival before one the sample does not
        # show, so this counts every row whose named rival was weighed short
        # of the margin.
        "shown_rival_weighed": 0,
        # Rows whose ion reads another way and that something settled, by what.
        "settled": {
            SETTLED_BY_SECOND_CHANNEL: 0,
            SETTLED_BY_PARTNER: 0,
            SETTLED_BY_RADICAL: 0,
        },
        # Stored as `capped_satellites` on runs written by earlier builds. Only
        # this summary's own log line reads the count back, so a stored run is
        # never translated; a reader of old run configs has to accept both.
        "capped_isotopologues": 0,
        # Whether a channel of this mode donates nitrogen - which is what the
        # nitrogen reason can be about. The same-ion rule itself runs on every
        # sample, whatever this says.
        "reagent_rule_applied": bool(donors),
        # Step 4.16: the neutrals whose channel ratios were read against the
        # sample's, by band, and the in-source fragment pairs, by loss.
        # Recorded, not weighed: neither moves a tier or a probability.
        INTENSITY_CONSISTENCY: whole.consistency_summary,
        IN_SOURCE_FRAGMENTS: whole.fragments_summary,
    }

    for row in assignments:
        if not is_committed(row) or row.get("role") != ROLE_M0:
            continue
        summary["committed_m0"] += 1
        own_channel = notation_by_id.get(str(row.get("ionization_mechanism_id")))
        ledger = _as_the_row_counts(
            whole if own_channel in given_channels else own,
            row,
            assignments,
            minor_channels,
        )
        seen = _with_own_channel(
            ledger.channels.get(formula_identity(row.get("assigned_formula")), {}),
            row,
            own_channel,
        )
        record = _channel_record(row, own_channel, seen, ledger)
        corroborated = record["corroborated"]
        summary["corroborated"] += corroborated
        question = same_ion_question(
            row,
            ledger.notation_by_id,
            corroborated=corroborated,
            partners=ledger.partners,
            minor_channels=minor_channels,
        )
        if question is not None:
            reason, found = question
            if reason == SAME_ION_SETTLED:
                if found["by"] == SETTLED_BY_SECOND_CHANNEL:
                    # The channels that settled it, which is what the row's
                    # reason names.
                    found["through"] = sorted(set(seen) - {own_channel})
                    summary["shown_rival_weighed"] += "ratio" in found
                record[SAME_ION_SETTLED] = found
                summary["settled"][found["by"]] += 1
            else:
                record[reason] = found
                summary[reason] += 1
                summary[f"{reason}_mirror"] += is_reference_mirror_row(row)
                summary["shown_rival"] += bool(found.get("shown"))
        row.setdefault("provenance", {})["cross_channel"] = record
    return summary


class _Ledger(NamedTuple):
    """What :func:`read_cross_channel` reads off the ledger through one set of
    channels, before it records any row."""

    notation_by_id: dict[str, str]
    channels: dict[str, dict[str, str | None]]
    partners: dict[str, list[tuple[str, float]]]
    consistency: dict
    consistency_summary: dict
    fragment_of: dict
    fragments: dict
    fragments_summary: dict


def _as_the_row_counts(
    ledger: _Ledger,
    row: dict,
    assignments: list[dict],
    minor_channels: frozenset[str],
) -> _Ledger:
    """The ledger as a row reads it: its own neutral without the partners the
    row does not count (``uncounted_partners``), and every other neutral, a
    rival's included, as the whole ledger reads it. Step 4.16's readings are
    not weighed, so they stay."""
    left_out = uncounted_ids(row)
    if not left_out:
        return ledger
    neutral = formula_identity(row.get("assigned_formula"))
    counted = [
        other
        for other in assignments
        if formula_identity(other.get("assigned_formula")) == neutral
        and str(other.get("peak_assignment_id")) not in left_out
    ]
    notation_by_id = ledger.notation_by_id
    return ledger._replace(
        channels={
            **ledger.channels,
            neutral: channels_by_neutral(counted, notation_by_id, minor_channels).get(
                neutral, {}
            ),
        },
        partners={
            **ledger.partners,
            neutral: partner_heights(counted, notation_by_id, minor_channels).get(
                neutral, []
            ),
        },
    )


def _with_own_channel(
    seen: dict[str, str | None], row: dict, own_channel: str | None
) -> dict[str, str | None]:
    """A neutral's channels as one of its readings counts them: its partners'
    and its own.

    ``CORROBORATION_RULE`` restricts the partner, never the reading it
    corroborates, as in the three other configurations: a reading through an
    opportunistic channel is corroborated by a strong partner through one of
    the mode's own. At any tier and through any channel, develop's rule, the
    reading's own channel is always there already and this changes nothing.
    """
    if own_channel is None or own_channel in seen:
        return seen
    return {**seen, own_channel: tier_under_ceiling(row)}


def _channel_record(
    row: dict,
    own_channel: str | None,
    seen: dict[str, str | None],
    ledger: _Ledger,
) -> dict:
    """A row's record before its ion's question is asked: the channels its
    neutral was seen through (``seen``), and step 4.16's readings of it."""
    record = {
        "channels": sorted(seen),
        "corroborated": len(seen) >= CHANNELS_FOR_CORROBORATION,
        "partner_tier": partner_tier(seen, own_channel),
    }
    for key, found in (
        (INTENSITY_CONSISTENCY, ledger.consistency),
        (IN_SOURCE_FRAGMENT_OF, ledger.fragment_of),
        (IN_SOURCE_FRAGMENTS, ledger.fragments),
    ):
        if id(row) in found:
            record[key] = found[id(row)]
    return record


def _ledger(
    assignments: list[dict],
    notation_by_id: dict[str, str],
    minor_channels: frozenset[str],
) -> _Ledger:
    """The ledger's channels, partners and step 4.16's two readings, read
    through ``notation_by_id``: a row through any other mechanism is not on it.

    Step 4.16's readings are taken off the ledger before the pass caps a row:
    a cap holds a row at candidate, which is still the bar they read at.
    """
    brightest = brightest_by_channel(assignments, notation_by_id)
    return _Ledger(
        notation_by_id,
        channels_by_neutral(assignments, notation_by_id, minor_channels),
        partner_heights(assignments, notation_by_id, minor_channels),
        *intensity_consistency(brightest),
        *in_source_fragments(brightest),
    )


def _ledgers(
    assignments: list[dict],
    notation_by_id: dict[str, str],
    minor_channels: frozenset[str],
    given_channels: frozenset[str],
) -> tuple[_Ledger, _Ledger]:
    """The whole ledger, and the one a row through the sample's own channels
    reads: without the rows through a given channel (MAS-1039).

    A batch decision measured on a member through a channel only another
    sample opened is judged as that sample's run judges it, so it counts the
    member's own readings of its neutral as its second channels. It is not
    one of the member's: a run of the member never reads it, so it
    corroborates, partners and rivals none of the member's own readings.

    :return: ``(whole, own)``, one ledger twice where nothing is given.
    """
    whole = _ledger(assignments, notation_by_id, minor_channels)
    if not given_channels:
        return whole, whole
    own_notations = {
        mechanism_id: notation
        for mechanism_id, notation in notation_by_id.items()
        if notation not in given_channels
    }
    return whole, _ledger(assignments, own_notations, minor_channels)


def cap_cross_channel(assignments: list[dict], summary: dict | None = None) -> dict:
    """Cap at ``candidate`` every reading :func:`read_cross_channel` found
    nothing settled, and its isotopologues with it, in place.

    Only ever downwards, and it reads nothing but the rows' own records and
    tiers. An isotopologue whose owner another cap already took is left to the
    tiering pass, which holds it with its owner on the record this pass's
    reading left, so the caps leave the same tiers in any order.

    :param assignments: The rows :func:`read_cross_channel` recorded,
        modified in place.
    :param summary: Its summary, whose counts of capped rows this fills in;
        None counts nothing.
    :return: The summary.
    """
    summary = summary if summary is not None else {}
    for key in ("capped", "capped_mirror", "capped_isotopologues"):
        summary.setdefault(key, 0)
    # Owner id -> the reason its cap carried, and whether its rival is one the
    # sample shows, which its isotopologues carry too.
    capped_owners: dict[str, tuple[str, bool]] = {}
    for row in assignments:
        if not is_committed(row) or row.get("role") != ROLE_M0:
            continue
        record = (row.get("provenance") or {}).get("cross_channel")
        if not isinstance(record, dict):
            continue
        reason = next(
            (key for key in AMBIGUITY_REASONS if isinstance(record.get(key), dict)),
            None,
        )
        if reason is None:
            continue
        if _cap(row, record, reason):
            summary["capped"] += 1
            summary["capped_mirror"] += is_reference_mirror_row(row)
            capped_owners[str(row["peak_assignment_id"])] = (
                reason,
                bool(record[reason].get("shown")),
            )

    # An isotopologue is its parent's ion on a second line of one envelope, so it
    # carries the parent's neutral and the parent's doubt. Counted apart because
    # a rule's reach over analytes and its reach over their isotopologues are
    # different numbers and reporting the sum as one hides which it moved.
    for row in assignments:
        if not is_committed(row) or row.get("role") != ROLE_ISO_CHILD:
            continue
        owner_id = str(row.get("owner_peak_assignment_id"))
        if owner_id not in capped_owners:
            continue
        reason, shown = capped_owners[owner_id]
        record = {"inherited_from": owner_id}
        if shown:
            record["shown"] = True
        if _cap(row, record, reason):
            summary["capped_isotopologues"] += 1
        row.setdefault("provenance", {})["cross_channel"] = record
    return summary


def _cap(row: dict, record: dict, reason: str) -> bool:
    """Cap a row at ``candidate``, downwards only, and say so on the row."""
    if TIER_RANK[row["tier"]] <= TIER_RANK[TIER_CANDIDATE]:
        return False
    row["tier"] = TIER_CANDIDATE
    record["capped"] = TIER_CANDIDATE
    record["reason"] = reason
    return True
