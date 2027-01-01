"""A reading's tier, and the one rule a second channel corroborates it by.

The tier a peak's evidence maps onto and the ceiling the mass gate puts over
it (:func:`tier_for_evidence`, :func:`tier_under_ceiling`); the
:class:`SecondChannelRule` with its four configurations, whether the sample
shows a row's molecule (:func:`shows_molecule`), and the cap at candidate on a
reading through a secondary channel that nothing corroborates
(:func:`cap_second_channel`).

Split from ``engine``, which re-exports every name here, so
``from ...engine import PARTNER_RULE`` keeps working. Of its six modules this
one imports none of the others.
"""

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass

import numpy as np

from mascope_backend.api.new.peak_assignments.row_terms import (
    ROLE_ISO_CHILD,
    ROLE_M0,
    SOURCE_DATABASE,
)
from mascope_backend.api.new.peak_assignments.tiers import (
    TIER_ASSIGNED,
    TIER_BELOW_ASSIGNABILITY,
    TIER_CANDIDATE,
    TIER_RANK,
)
from mascope_backend.api.new.peak_assignments.uncounted_partners import counts_a_partner
from mascope_tools.composition.utils import formula_identity


def tier_for_evidence(
    evidence: float | None,
    *,
    candidate_threshold: float,
    assigned_threshold: float,
) -> str:
    """Map a peak's evidence onto a confidence tier.

    Evidence is ``fit x plausibility`` -- the measurement of how well the formula
    explains the observed isotope envelope, weighted by how chemically plausible
    that formula is at all. Tiering on the product rather than on the fit alone is
    what stops a chemically implausible formula from holding the ledger's
    strongest word on mass accuracy: it is already the currency both stages
    arbitrate a contested peak in, so the tier now agrees with the quantity that
    picked the winner in the first place.

    ``fit_score`` remains stored and displayed as the pure measurement; it is just
    no longer what buckets the row.

    The bands are keyword-only. They were positional, in the opposite order to
    their names, and every caller needed a comment saying so - a positional call
    written in band order silently inverted them and tiered a whole run wrong.

    :param evidence: The row's evidence, or None when it has none.
    :param candidate_threshold: Evidence at or above which a row is 'candidate'.
    :param assigned_threshold: Evidence at or above which a row is 'assigned'.
    :return: The tier this evidence earns under these bands.
    """
    if evidence is None or not np.isfinite(evidence) or evidence <= 0:
        return TIER_BELOW_ASSIGNABILITY
    if evidence >= assigned_threshold:
        return TIER_ASSIGNED
    if evidence >= candidate_threshold:
        return TIER_CANDIDATE
    return TIER_BELOW_ASSIGNABILITY


def tier_under_ceiling(row: dict) -> str | None:
    """A row's tier under the ceiling the mass gate measured for its line.

    What the mass gate's cap leaves the row at (``mass_gate.cap_mass_gate``),
    whether or not the cap has run yet. A pass that reads another row's tier
    as a bar - is it a partner, does its envelope predict lines that can take
    a tier - reads it here, so the bar is the same before and after the cap.
    The gate's is the one cap that can take a row under ``candidate``; every
    other cap stops there, so no bar at ``candidate`` reads another cap's work.

    :param row: A ledger row.
    :return: Its tier, or the ceiling where that is lower.
    """
    tier = row.get("tier")
    gate = (row.get("provenance") or {}).get("mass_gate")
    ceiling = gate.get("ceiling") if isinstance(gate, dict) else None
    if (
        tier in TIER_RANK
        and ceiling in TIER_RANK
        and TIER_RANK[ceiling] < TIER_RANK[tier]
    ):
        return ceiling
    return tier


#: The tiers at which a committed row shows its molecule (:func:`shows_molecule`).
SHOWN_TIERS = frozenset({TIER_ASSIGNED, TIER_CANDIDATE})

#: The channels a second channel's partner is read through: the mode's own,
#: the channels the run searched and did not open for itself, since an
#: opportunistic channel shows nothing on its own...
PARTNER_MODE_CHANNELS = "mode"
#: ...or any other channel the run searched, its opportunistic ones included.
PARTNER_ANY_CHANNEL = "any"

#: What a reading's corroboration is recorded as, by what corroborated it.
CORROBORATED_BY_ISOTOPOLOGUE = "isotopologue"
CORROBORATED_BY_LIST = "list"
CORROBORATED_BY_SECOND_CHANNEL = "second_channel"


@dataclass(frozen=True)
class SecondChannelRule:
    """What corroborates a reading through one channel: the one rule.

    A reading is corroborated, first match first, by its own committed
    isotopologue, by a list naming its neutral, or by a partner: a
    monoisotopic row of the same neutral (``utils.formula_identity``) through
    another channel. What lifts it is the rule's parameters, and each use of
    "a second channel" is a configuration of it (:data:`SEARCH_READING_RULE`,
    :data:`LIST_READING_RULE`, :data:`PARTNER_RULE`, :data:`CORROBORATION_RULE`), so the uses
    differ where their configurations say and nowhere else.

    :param isotopologue: Whether the reading's own committed isotopologue
        corroborates it.
    :param listed: Whether a list the sample was read against naming its
        neutral corroborates it.
    :param partner_tiers: The tiers at which a partner counts, read under the
        mass gate's ceiling (:func:`tier_under_ceiling`); None for any tier.
    :param partner_channels: The channels a partner is read through:
        :data:`PARTNER_MODE_CHANNELS` or :data:`PARTNER_ANY_CHANNEL`.
    """

    isotopologue: bool
    listed: bool
    partner_tiers: frozenset[str] | None
    partner_channels: str

    def is_partner(
        self, row: dict, notation_by_id: dict[str, str], minor_channels: frozenset[str]
    ) -> bool:
        """Whether a row is a partner under this rule.

        A monoisotopic row with a formula, through a channel the run searched
        (a channel it cannot name shows nothing), of the rule's channels and
        at one of its tiers.

        :param row: A ledger row.
        :param notation_by_id: The run's mechanisms, by the id the rows carry.
        :param minor_channels: The run's opportunistic channels.
        :return: Whether the row commits its neutral as a partner here.
        """
        if row.get("role") != ROLE_M0 or not row.get("assigned_formula"):
            return False
        channel = notation_by_id.get(str(row.get("ionization_mechanism_id")))
        if channel is None:
            return False
        if self.partner_channels == PARTNER_MODE_CHANNELS and channel in minor_channels:
            return False
        return self.partner_tiers is None or (
            tier_under_ceiling(row) in self.partner_tiers
        )

    def partners(
        self,
        rows: Iterable[dict],
        notation_by_id: dict[str, str],
        minor_channels: frozenset[str],
    ) -> dict[str, frozenset[tuple[str, str]]]:
        """The neutrals this rule's partners commit among ``rows``, each with
        the rows and channels that commit it (:meth:`is_partner`).

        :param rows: Ledger rows.
        :param notation_by_id: The run's mechanisms, by the id the rows carry.
        :param minor_channels: The run's opportunistic channels.
        :return: Per :func:`formula_identity` key, its (mechanism, row) ids.
        """
        found: dict[str, set[tuple[str, str]]] = {}
        for row in rows:
            if self.is_partner(row, notation_by_id, minor_channels):
                found.setdefault(formula_identity(row["assigned_formula"]), set()).add(
                    (
                        str(row["ionization_mechanism_id"]),
                        str(row["peak_assignment_id"]),
                    )
                )
        return {neutral: frozenset(ids) for neutral, ids in found.items()}

    def corroboration(
        self,
        row: dict,
        *,
        partners: Mapping[str, Collection[tuple[str, str]]],
        listed_formulas: frozenset[str] = frozenset(),
        isotopologue: bool = False,
    ) -> str | None:
        """What corroborates a reading under this rule, first match first.

        :param row: The reading's row.
        :param partners: This rule's partners (:meth:`partners`), but for its
            own channel and those it does not count (``uncounted_partners``).
        :param listed_formulas: The neutrals the sample's lists name.
        :param isotopologue: Whether the reading has a committed isotopologue.
        :return: :data:`CORROBORATED_BY_ISOTOPOLOGUE`,
            :data:`CORROBORATED_BY_LIST`, :data:`CORROBORATED_BY_SECOND_CHANNEL`,
            or None where nothing the rule counts corroborates it.
        """
        neutral = formula_identity(row.get("assigned_formula"))
        if self.isotopologue and isotopologue:
            return CORROBORATED_BY_ISOTOPOLOGUE
        if self.listed and neutral in listed_formulas:
            return CORROBORATED_BY_LIST
        if counts_a_partner(row, partners.get(neutral, ())):
            return CORROBORATED_BY_SECOND_CHANNEL
        return None


#: A search's reading through a secondary channel (step 3.4): a list naming
#: the neutral, or the sample showing it through one of the mode's own
#: channels. Its isotopologue is not enough: a 13C line proves the ion's
#: carbon count, never which neutral clustered with the channel's carrier -
#: benzene and methanol read through the carbonate channel reached "assigned"
#: on their isotopologue alone.
SEARCH_READING_RULE = SecondChannelRule(
    isotopologue=False,
    listed=True,
    partner_tiers=SHOWN_TIERS,
    partner_channels=PARTNER_MODE_CHANNELS,
)

#: A list's reading through a channel the run opened (step 3.3f): its own
#: isotopologue, or the sample showing the neutral through one of the mode's
#: own channels. The list is why the reading was made, so it is no
#: corroboration of it; what a search's reading lacks, a name for the
#: neutral, a list's reading has, so its isotopologue does count.
LIST_READING_RULE = SecondChannelRule(
    isotopologue=True,
    listed=False,
    partner_tiers=SHOWN_TIERS,
    partner_channels=PARTNER_MODE_CHANNELS,
)

#: A partner: the sample shows the molecule (:func:`shows_molecule`). What the
#: partner gate stands a gated reading on, the cross-channel pass weighs a
#: rival by, and the fragment claim yields to, and the partner the two
#: configurations above count.
PARTNER_RULE = SecondChannelRule(
    isotopologue=False,
    listed=False,
    partner_tiers=SHOWN_TIERS,
    partner_channels=PARTNER_MODE_CHANNELS,
)

#: The cross-channel pass's corroboration (``cross_channel.channels_by_neutral``):
#: two channels committed the neutral. MEASUREMENT BRANCH (MAS-1891): a partner
#: counts only at candidate or better and through one of the mode's own
#: channels, as in the three configurations above; develop counts one at any
#: tier through any channel the run searched.
#:
#: It differs from the three configurations above on purpose (MAS-1018). They
#: decide whether a reading may stand, so they bar a partner the sample does
#: not show. This one counts: it records which channels saw the neutral, and
#: the best tier on each travels with the count (``cross_channel.partner_tier``),
#: so the partner's tier is weighed rather than barred. The tiering pass reads
#: the count as the escape from its density, lone-peak and context caps.
#: Reading it at :data:`PARTNER_RULE` instead would move results, and is left
#: to be read on a card once the run has one measurement model (MAS-982).
CORROBORATION_RULE = SecondChannelRule(
    isotopologue=False,
    listed=False,
    partner_tiers=SHOWN_TIERS,
    partner_channels=PARTNER_MODE_CHANNELS,
)


def shows_molecule(
    row: dict, notation_by_id: dict[str, str], minor_channels: frozenset[str]
) -> bool:
    """Whether the sample shows this row's molecule through it.

    The one test of "the sample shows this molecule" (:data:`PARTNER_RULE`), which
    the partner gate reads as a partner (:func:`apply_partner_gates`), the
    cross-channel pass as a rival the sample bears out (``cross_channel.
    partner_heights``), the fragment claim as a reading shown elsewhere
    (``reagent_pass.claim_fragments``), and the second-channel cap as a
    reading's partner (:func:`cap_second_channel`). A monoisotopic row that
    commits its neutral at candidate or better, under the mass gate's ceiling
    (:func:`tier_under_ceiling`), through one of the mode's own channels: a
    channel the run searched and did not open for itself. An opportunistic
    channel shows nothing on its own, and neither does a channel the run
    cannot name.

    It is read where the reading changes have settled and before any cap
    (``judging_loop.Judging.judge``): after the mass gate has measured the ledger,
    whose ceiling is the one cap below candidate and is read here, so the
    other caps cannot move the answer.

    :param row: A ledger row.
    :param notation_by_id: The run's mechanisms, by the id the rows carry.
    :param minor_channels: The run's opportunistic channels.
    :return: Whether the row shows its molecule.
    """
    return PARTNER_RULE.is_partner(row, notation_by_id, minor_channels)


def cap_second_channel(
    assignments: list[dict],
    *,
    notation_by_id: dict[str, str],
    minor_channels: frozenset[str],
    opened_channels: frozenset[str] = frozenset(),
    listed_formulas: frozenset[str] = frozenset(),
    search_rule: SecondChannelRule = SEARCH_READING_RULE,
    list_rule: SecondChannelRule = LIST_READING_RULE,
) -> dict:
    """Cap at ``candidate`` each reading through a secondary channel that
    nothing corroborates, in place.

    A secondary channel is searched because the sample's own spectrum shows its
    carrier, not because any neutral it proposes has been demonstrated. So a
    reading through one commits at the ledger's strongest word only when
    something beyond the mass fit says which neutral clustered: the one
    second-channel rule (:class:`SecondChannelRule`), in the configuration for
    the row's kind.

    - **A search's reading**, through any secondary channel
      (:data:`SEARCH_READING_RULE`): a list naming the neutral, or the sample
      showing it through one of the mode's own channels. Its isotopologue is
      recorded (``isotopologue``) and lifts nothing.
    - **A list's reading through a channel the run opened**
      (:data:`LIST_READING_RULE`): its own isotopologue, or the sample showing the
      neutral. A list's reading through a secondary channel the mode declares
      is left as it was: the list was read through it before any channel was
      opened.

    Each reading's partners are its configuration's own: a row of either stage
    its ``partner_tiers`` and ``partner_channels`` admit
    (:meth:`SecondChannelRule.partners`), through a channel other than the
    reading's. Both configurations admit the partner gate's partner today
    (:data:`PARTNER_RULE`, :func:`shows_molecule`). They are read once on the
    ledger the reading changes settled
    (``judging_loop.Judging.judge``): this is a cap of the judging loop, which
    only lowers a tier, after the partner gate has settled every gated ion's
    reading. So the gate neither lifts it nor puts it back, and a reading the
    gate gave the row is judged here as any other. Before it was a cap, a
    search's reading was held at build time against the search's own rows at
    any tier, a list's against Stage A's, and the gate lifted and re-imposed
    the search's for its gated channels: three bars for one question.

    Every judged row records the verdict either way (``minor_channel``), so a
    run says which of its rows leaned on a channel it opened for itself.

    :param assignments: Both stages' rows, modified in place.
    :param notation_by_id: The run's mechanisms, by the id the rows carry.
    :param minor_channels: The run's secondary channels.
    :param opened_channels: The ones the run added to the mode's mechanisms
        (``ResolvedProfile.added_channels``), whose list readings are judged.
    :param listed_formulas: The neutrals the sample's lists name, as
        :func:`formula_identity` keys (:func:`listed_formula_identities`).
    :param search_rule: The configuration a search's reading is judged by.
    :param list_rule: The configuration a list's reading is judged by.
    :return: How many search readings and list readings were judged
        (``read``, ``list_read``), and how many of each the cap lowered
        (``capped``, ``list_capped``).
    """
    summary = {"read": 0, "capped": 0, "list_read": 0, "list_capped": 0}
    minor_ids = {
        mid for mid, notation in notation_by_id.items() if notation in minor_channels
    }
    if not minor_ids:
        return summary
    opened_ids = {mid for mid in minor_ids if notation_by_id[mid] in opened_channels}
    owners_with_children = {
        row["owner_peak_assignment_id"]
        for row in assignments
        if row.get("role") == ROLE_ISO_CHILD and row.get("owner_peak_assignment_id")
    }
    # One pass of the ledger per partner bar, which the two configurations
    # share today.
    partners_by_bar: dict[tuple, dict[str, frozenset[tuple[str, str]]]] = {}
    for rule in (search_rule, list_rule):
        bar = (rule.partner_tiers, rule.partner_channels)
        if bar not in partners_by_bar:
            partners_by_bar[bar] = rule.partners(
                assignments, notation_by_id, minor_channels
            )
    for row in assignments:
        if row.get("role") != ROLE_M0 or not row.get("assigned_formula"):
            continue
        mechanism_id = row.get("ionization_mechanism_id")
        if mechanism_id not in minor_ids:
            continue
        list_row = row.get("source") == SOURCE_DATABASE
        if list_row and mechanism_id not in opened_ids:
            continue
        rule = list_rule if list_row else search_rule
        isotopologue = row.get("peak_assignment_id") in owners_with_children
        corroboration = rule.corroboration(
            row,
            partners=partners_by_bar[(rule.partner_tiers, rule.partner_channels)],
            listed_formulas=listed_formulas,
            isotopologue=isotopologue,
        )
        capped = corroboration is None and row.get("tier") == TIER_ASSIGNED
        verdict: dict = {"corroborated_by": corroboration, "capped": capped}
        if not list_row:
            # The line it has, which does not lift the cap on its own.
            verdict["isotopologue"] = isotopologue
        row.setdefault("provenance", {})["minor_channel"] = verdict
        if capped:
            row["tier"] = TIER_CANDIDATE
        summary["list_read" if list_row else "read"] += 1
        summary["list_capped" if list_row else "capped"] += capped
    return summary
