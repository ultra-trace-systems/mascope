"""The formula-shape caps: what a neutral's composition alone says of it.

Split out of :mod:`tiering`, whose docstring says what each rule asks and
what it was worth on the gate: ``odd_electron``, ``oxygen_free_cluster``,
``polyhalide_cluster``, ``context_prior``, ``nox_skeleton`` and the
implausibility signatures. It reads the vocabulary of :mod:`tier_reasons`.
"""

from __future__ import annotations

import re
from typing import Sequence

from mascope_backend.api.new.peak_assignments.engine import named_by_a_list
from mascope_backend.api.new.peak_assignments.peak_facts import (
    _count_word,
    follows_its_owner,
)
from mascope_backend.api.new.peak_assignments.row_evidence import (
    is_corroborated,
    series_anchor,
)
from mascope_backend.api.new.peak_assignments.row_evidence import (
    provenance_of as _provenance,
)
from mascope_backend.api.new.peak_assignments.row_terms import (
    SOURCE_DATABASE,
    SOURCE_UNTARGETED,
)
from mascope_backend.api.new.peak_assignments.tier_reasons import (
    REASON_CONTEXT_PRIOR,
    REASON_NOX_SKELETON,
    REASON_ODD_ELECTRON,
    REASON_OXYGEN_FREE_CLUSTER,
    REASON_POLYHALIDE_CLUSTER,
    _reason,
)
from mascope_backend.api.new.peak_assignments.uncounted_partners import (
    no_second_channel,
)
from mascope_tools.composition.formula_shape import exempt
from mascope_tools.composition.heuristic_filter import (
    context_skeleton_groups,
    element_counts,
    neutral_is_closed_shell,
    nox_skeletons,
    oxygen_free_cluster,
    polyhalide_cluster,
)
from mascope_tools.composition.implausibility import (
    implausible_signatures,
    skeleton_spared_signatures,
)
from mascope_tools.composition.profiles import (
    PRIOR_ELEMENT,
    PRIOR_ODD_NITROGEN,
    PRIOR_SULFUR,
    ChemistryContext,
)


def odd_electron_reason(row: dict) -> dict | None:
    """A committed neutral that breaks the nitrogen rule names a radical.

    No corroboration rescues one, so no corroboration escape: on the gate the
    reference confirms 0 of 1,794 such rows whether or not a second channel saw
    the neutral, and it commits 629 of its own that this engine never agrees
    with either.

    Every row is asked, a list's and the target library's too: it is a cap on
    the ion, not on the compound's composition (``formula_shape.exempt``,
    decision MAS-979). A list's row used to be spared, on the principle that
    it was matched to an identity somebody authored rather than elected; on
    the gate that spared 12 assigned rows, none of which the reference
    confirms - the dibromide and carbonate reagent ions, trisulfur.

    Fails open on a formula that cannot be parsed, like every other chemistry
    rule here.
    """
    if exempt(REASON_ODD_ELECTRON, list_named=named_by_a_list(row)):
        return None
    formula = row.get("assigned_formula")
    if not formula or neutral_is_closed_shell(str(formula)):
        return None
    return _reason(
        REASON_ODD_ELECTRON,
        f"{formula} is an odd-electron neutral - a radical rather than a "
        "molecule, and the reading that made it was elected over a "
        "closed-shell one rather than measured against it",
        caps=True,
    )


def oxygen_free_cluster_reason(
    row: dict, notation_by_id: dict[str, str]
) -> dict | None:
    """A cluster of an anion that holds on to oxygen, around a neutral with none.

    Nitrate holds on to a neutral by hydrogen bonds from its oxygen-bearing
    groups (``heuristic_filter.OXYGEN_BOUND_ANIONS``), so a reading that puts
    nitrate on a neutral with no oxygen names an ion the source is unlikely to
    make. What was measured on the peak - its mass and its envelope - still fits
    the reading, so the row keeps it at candidate. Refusing the reading in the
    search instead hands the peak to its next one, and on the gate's unlabelled
    nitrate set that is mostly the same ion without its proton, an organic
    nitrate the doubt does not reach: the refusal was measured, and it put more
    such readings at assigned than the cap takes.

    No corroboration lifts it, for the radical rule's reason: the doubt is
    about the ion, and a second channel's reading of the neutral says nothing
    about whether nitrate holds on to it.

    Every row is asked: a cap on the ion, which no list and no target names
    (``formula_shape.exempt``). A target's row used to be spared, as the
    workspace's name for the compound; a target can hold anything (MAS-885).

    :param row: A committed monoisotopic row.
    :param notation_by_id: The run's mechanisms, by the id the rows carry.
    :return: The reason, or None where the reading is not such a cluster.
    """
    if exempt(REASON_OXYGEN_FREE_CLUSTER, list_named=named_by_a_list(row)):
        return None
    formula = row.get("assigned_formula")
    notation = notation_by_id.get(str(row.get("ionization_mechanism_id")))
    if not oxygen_free_cluster(formula, notation):
        return None
    return _reason(
        REASON_OXYGEN_FREE_CLUSTER,
        f"{formula} carries no oxygen, and a {notation} cluster holds on to a "
        "neutral by hydrogen bonds from its oxygen-bearing groups, so the source "
        "is unlikely to make this ion",
        caps=True,
    )


def polyhalide_cluster_reason(row: dict, notation_by_id: dict[str, str]) -> dict | None:
    """A halide attached to a neutral made of halogens only.

    The ion is a polyhalide anion, and a halide source makes those from any
    halogen molecule that reaches it: the air's, which is how a bromide source
    measures I2, IBr and ICl, and its own, from impurities of a halogen supply
    and from species the walls give back
    (``heuristic_filter.polyhalide_cluster``). The mass and the envelope fit
    both origins alike, so the reading is kept at candidate rather than refused:
    only how the peak moves over time can tell the air from the source.

    No corroboration lifts it, for the oxygen-free cluster's reason: the doubt
    is about where the ion came from, and a second channel's reading of the
    neutral does not say.

    Every row is asked, as of the oxygen-free cluster: a cap on the ion
    (``formula_shape.exempt``).

    :param row: A committed monoisotopic row.
    :param notation_by_id: The run's mechanisms, by the id the rows carry.
    :return: The reason, or None where the reading is not such a cluster.
    """
    if exempt(REASON_POLYHALIDE_CLUSTER, list_named=named_by_a_list(row)):
        return None
    formula = row.get("assigned_formula")
    notation = notation_by_id.get(str(row.get("ionization_mechanism_id")))
    if not polyhalide_cluster(formula, notation):
        return None
    return _reason(
        REASON_POLYHALIDE_CLUSTER,
        f"{formula} is made of halogens only, and through {notation} it makes a "
        "polyhalide anion that a halide source also makes from its own halogens, "
        "so the peak cannot say whether it came from the air or from the source",
        caps=True,
    )


#: One part of an isotopologue's label (``"34S"``, ``"13C2"``): its mass number
#: and its element. A label is its parts joined by ``+`` (``"13C+34S"``), and a
#: line merged at the file's resolving power is ``"M+2"``, which names none.
_LABEL_PART = re.compile(r"^(\d+)([A-Z][a-z]?)\d*$")


#: Each element's lightest isotope, whose mass number never names a line.
_LIGHTEST = {"S": 32, "N": 14}


#: How each prior is named in a reason.
_PRIOR_WORDS = {
    PRIOR_SULFUR: "carries sulfur",
    PRIOR_ODD_NITROGEN: "carries two or more nitrogens and fewer than two "
    "oxygens per nitrogen",
}


def names_element(label: str | None, element: str) -> bool:
    """Whether an isotopologue's label names a heavy isotope of ``element``.

    ``"34S"`` and ``"13C+34S"`` name sulfur; ``"13C"`` does not, and neither
    does a line merged at the file's resolving power (``"M+2"``), which holds
    every isotopologue two units up and cannot say which of them it is.

    :param label: The row's ``isotope_label``.
    :param element: An element symbol.
    :return: True where a part of the label is a heavy isotope of it.
    """
    for part in str(label or "").split("+"):
        match = _LABEL_PART.match(part.strip())
        if (
            match
            and match.group(2) == element
            and int(match.group(1)) != _LIGHTEST.get(element)
        ):
            return True
    return False


def context_prior_reason(
    row: dict, lines: Sequence[dict], context: ChemistryContext | None
) -> dict | None:
    """The run's context holds this formula's shape only on corroboration.

    Step 3.6 of the assignment plan: every atmospheric context carries a
    sulfur prior and an odd-nitrogen prior (``profiles.CONTEXT_PRIORS``), and
    a formula meeting one reaches the top tier only where something beyond its
    mass fit saw it. Three things are that: a second channel of the run
    committing the same neutral, a homologous series of the batch, and a line
    of the doubted element's own heavy isotope committed with the row - 34S for
    sulfur, 15N for nitrogen. A 13C line is not: it proves the carbon count,
    which the mass fit had already spent, and is what :func:`lone_peak_reason`
    takes as a second observation. A row a reference list names is not asked:
    a cap on the compound's composition (``formula_shape.exempt``). A row only
    the target library names is, as the search's are.

    Fails open on a row whose channels were never recorded, as the lone-peak
    rule does.

    :param row: A committed monoisotopic row.
    :param lines: Its committed isotopologue rows (:func:`isotope_lines`).
    :param context: The run's chemistry context; None asks nothing.
    :return: The reason, or None where the row meets no prior of the context
        or something corroborates it.
    """
    if context is None or not _asked(REASON_CONTEXT_PRIOR, row):
        return None
    met = context.priors_met(row.get("assigned_formula"))
    if not met:
        return None
    cross_channel = _provenance(row).get("cross_channel")
    if not isinstance(cross_channel, dict) or not isinstance(
        cross_channel.get("channels"), list
    ):
        return None
    if is_corroborated(row) or series_anchor(row) is not None:
        return None
    unseen = [
        prior
        for prior in met
        if not any(
            follows_its_owner(line)
            and names_element(line.get("isotope_label"), PRIOR_ELEMENT[prior])
            for line in lines
        )
    ]
    if not unseen:
        return None
    shapes = " and ".join(_PRIOR_WORDS[prior] for prior in unseen)
    own = " or ".join("34S" if prior == PRIOR_SULFUR else "15N" for prior in unseen)
    return _reason(
        REASON_CONTEXT_PRIOR,
        f"{row.get('assigned_formula')} {shapes}, which the {context.label.lower()} "
        f"context holds only on corroboration: {no_second_channel(row)}, no series "
        f"of its batch anchors it, and no {own} line of its own is committed with it",
        caps=True,
    )


def _asked(rule: str, row: dict) -> bool:
    """Whether a formula-shape cap asks a search or Stage A row (``exempt``)."""
    return row.get("source") in (SOURCE_UNTARGETED, SOURCE_DATABASE) and not exempt(
        rule, list_named=named_by_a_list(row)
    )


def _hill(counts: dict[str, int]) -> str:
    """A formula's counts in Hill order: carbon, hydrogen, then the rest."""
    order = ["C", "H"] if counts.get("C") else []
    order += sorted(element for element in counts if element not in order)
    return "".join(
        f"{element}{counts[element] if counts[element] > 1 else ''}"
        for element in order
        if counts.get(element)
    )


def skeleton_reading(
    formula: str | None, context: ChemistryContext | None
) -> dict | None:
    """How the carbon skeleton of a formula's organonitrate groups changed it.

    Step 3.6's rider: where a run reads the skeleton
    (``profiles.nox_skeleton_applies``), the context's windows and the
    implausibility signatures judge it beside the formula, and a reading
    either one admits only on the skeleton is one the skeleton changed.

    :param formula: The neutral formula.
    :param context: The run's chemistry context.
    :return: ``groups`` (how many groups the windows needed taken off, 0 where
        the formula passed them as it is), ``skeleton`` (the skeleton they
        passed, or None), ``spared`` (the signatures only the skeleton
        spares); None where the skeleton changed nothing.
    """
    counts = element_counts(formula or "")
    if not counts or context is None:
        return None
    groups = context_skeleton_groups(counts, context.ratio_windows()) or 0
    spared = skeleton_spared_signatures(formula)
    if not groups and not spared:
        return None
    skeleton = None
    if groups:
        nitrogen = counts.get("N", 0)
        skeleton = next(
            _hill(reading)
            for reading in nox_skeletons(counts)
            if nitrogen - reading.get("N", 0) == groups
        )
    return {"groups": groups, "skeleton": skeleton, "spared": list(spared)}


def nox_skeleton_reason(
    row: dict, context: ChemistryContext | None, nox_skeleton: bool
) -> dict | None:
    """The row stands on the carbon skeleton of its organonitrate groups.

    An -ONO2 or -NO2 group adds a nitrogen, two oxygens and one
    ring-or-double-bond to its skeleton, so a dinitrate, a trinitrate or a
    nitroaromatic fails windows written for CHO skeletons. Where the run reads
    the skeleton, such a formula is searched, and a row whose outcome the
    skeleton changed - the context's windows admit it only on the skeleton, or
    an implausibility signature is spared only there - is a candidate at most:
    the reading widens what the run commits, not what it stands behind. On
    the reference engine's NOx-chemistry nitrate batch, the 59 rows its own
    skeleton reading admitted were all judged right at that tier.

    Asks the formula search's rows and the target library's; a row a
    reference list names is spared, a cap on the compound's composition
    (``formula_shape.exempt``). The windows grade every formula of the run
    (``ResolvedProfile.graded``), so a target's skeleton changes its outcome
    as a search reading's does.

    :param row: A committed monoisotopic row.
    :param context: The run's chemistry context.
    :param nox_skeleton: Whether the run reads the skeleton.
    :return: The reason, or None where the run does not read it or it changed
        nothing about the row.
    """
    if not nox_skeleton or not _asked(REASON_NOX_SKELETON, row):
        return None
    reading = skeleton_reading(row.get("assigned_formula"), context)
    if reading is None:
        return None
    said = []
    if reading["groups"]:
        groups = reading["groups"]
        said.append(
            f"passes the {context.label.lower()} context's windows only as the "
            f"carbon skeleton of its {_count_word(groups)} organonitrate "
            f"{'group' if groups == 1 else 'groups'}, {reading['skeleton']}"
        )
    if reading["spared"]:
        names = " and ".join(name.replace("_", " ") for name in reading["spared"])
        said.append(f"is spared the {names} signature only on that skeleton")
    return _reason(
        REASON_NOX_SKELETON,
        f"{row.get('assigned_formula')} {', and '.join(said)}: a reading the "
        "skeleton admits is a candidate at most",
        caps=True,
    )


def implausibility_reasons(row: dict, nox_skeleton: bool = False) -> list[dict]:
    """The named shapes of a formula that fits a mass and not a chemistry.

    A row a reference list names is exempt: every signature is a cap on the
    compound's composition, and a list's name is a peer-reviewed identity
    rather than a mass fit (``formula_shape.exempt``). A row only the target
    library names is asked, as the search's are: a target can hold anything
    (MAS-885). The library leaves this check to its caller, because a
    signature is a function of the formula alone and who named it belongs to
    the row. Where the signatures reached Stage A rows on the gate: carbon-free
    on trisulfur and on the bromine of the dibromide reagent ion, which took 7
    assigned rows the reference confirms none of, and the oxygen lattice on
    peroxyacetyl nitrate, a species these sources are built to see.

    With ``nox_skeleton`` (step 3.6) a signature counts only where the carbon
    skeleton of the formula's organonitrate groups carries it too; one only
    the skeleton spares is :func:`nox_skeleton_reason`'s to name.
    """
    list_named = named_by_a_list(row)
    return [
        _reason(
            signature,
            f"{row.get('assigned_formula')} carries the {signature.replace('_', ' ')} "
            "signature of a formula arrived at by mass rather than by chemistry",
            caps=True,
        )
        for signature in implausible_signatures(
            row.get("assigned_formula"), nox_skeleton=nox_skeleton
        )
        if not exempt(signature, list_named=list_named)
    ]
