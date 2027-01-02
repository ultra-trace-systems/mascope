"""
Canonical, system-owned ionization chemistries shipped with Mascope.

Every deployment names its chemistries itself, so the same reagent is spelled a
dozen ways across a fleet and nothing can refer to "nitrate" as such. These
rows give each chemistry one identity, stable across servers: ``system_key`` is
the identity, ``ionization_mode_id`` is fixed so the rows read alike wherever
they are inspected, and a mode's mechanisms are what make it that chemistry.

A seeded mode carries no filename token, so nothing routes to it by name. Its
target collections ship where its chemistry has a reagent of its own
(:func:`seeded_collections`): a calibrant collection, the reagent ion and its
own clusters, which a file of the chemistry is calibrated on, and a diagnostic
collection, every ion the reagent makes on its own, which its files are
matched against to watch the source. Both are read off the reagent-ion library
(``mascope_tools.composition.reagents``). Which collections a seeded mode
points at is still the deployment's to set, the one part of it that is: a mode
pointed at a collection of the deployment's keeps it, and a seeded collection
the deployment edits is left as it was edited.

The reagent's ions are the first of the tiers the chemistry-profile proposal
named for a profile's anchors. The second, the ions an environment's spectra
carry in their background, is built for uronium alone, whose scan window can
start above its whole ladder: its calibrants carry the cyclic siloxanes and
caprolactam behind the urea series (``reagents.BACKGROUND_ANCHOR_LISTS``),
read off their reference lists, and a file is fitted on the ones it holds.
The third, a fit on the sample's own assignments (self-consistency), stays
out. Where the first two fall short is known already. Protonation, deprotonation and the two ammonium chemistries have no
reagent in the library and ship without collections. Proton transfer (PTR)
ships its diagnostics alone: its hydronium and hydrates all lie under m/z 74,
too low to fit a TOF on, and no calibrant set of it is authored
(:data:`WITHOUT_CALIBRANTS`). A charge-transfer mode's
reagent is an Orbitrap's EASY-IC beam, whose one ion cannot fit a TOF axis,
which needs three points. The reagents with a cluster series give a TOF those
three and no more, all at the low end of the range: one bad match fails the
fit or keeps the wrong point, and the rest of the range is extrapolated. And a
file whose scan window holds none of its chemistry's anchors is not calibrated
on them.

The mechanisms ship too (:func:`shipped_mechanisms`): every one a shipped mode
declares and every secondary channel an assignment profile can open, so the
chemistry a run searches under is the same on every server, a fresh one
included, rather than whatever an operator happened to create. A mechanism's
identity across servers is its standard adduct notation, which is unique and
has one spelling. Its id is the server's own: fixed where the seed creates the
row, and kept where the server already holds the mechanism, because the ion,
assignment and verification tables reference it and nothing that crosses
servers needs it equal.

Adding, renaming or removing an entry here is safe at any time:
:mod:`mascope_backend.db.admin.ionization.ensure_system_modes` reads this list
at every start and creates what is missing, so a new chemistry arrives with
the release that adds it and needs no migration. An entry given a new key
leaves the old row behind under its old key, to be retired deliberately rather
than by a rewrite of history. An entry given a new name under its key renames
its row, the name it had going into :data:`NAMED_BEFORE`.

Kept secret-free and import-light, like ``roles``: the mechanism list and the
collections are read off the assignment profiles and the reagent-ion library
the first time they are asked for, not on import.
"""

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    from mascope_tools.composition.mechanism_notation import MechanismParts


# (system_key, ionization_mode_id, name, polarity, mechanism names).
#
# The names end in their polarity because deployments use the bare reagent name
# - "Nitrate", "Bromide", "Ambient", "Uronium" are all taken on real servers -
# and a mode name has to stay free for them to use. A name is not unique in the
# database, but ``create_ionization_mode`` refuses a duplicate and reads the row
# with ``scalar_one_or_none``, so two rows sharing one turn a later create into
# a 500. Seeding skips a name already in use rather than adding a second row.
#
# The two electron-transfer chemistries are named for what they are read as,
# an Orbitrap's EASY-IC source, as the assignment profiles name them
# (``EASYIC_NEG`` / ``EASYIC_POS``): "ambient" is the other chemistry declared
# the same way, an APi-TOF's own ambient ions with no reagent, which their
# collections would not fit. Their keys and ids keep the word they were first
# seeded under, since an identity is not renamed.
SYSTEM_MODES: tuple[tuple[str, str, str, str, tuple[str, ...]], ...] = (
    (
        "nitrate",
        "sysNitrate",
        "Nitrate, negative",
        "-",
        ("[M+NO3]-", "[M-H]-"),
    ),
    (
        "nitrate-15n",
        "sysNitrate15N",
        "Nitrate 15N, negative",
        "-",
        ("[M+^NO3]-", "[M-H]-"),
    ),
    (
        "bromide",
        "sysBromide",
        "Bromide, negative",
        "-",
        ("[M+Br]-", "[M-H]-"),
    ),
    (
        "iodide",
        "sysIodide",
        "Iodide, negative",
        "-",
        ("[M+I]-", "[M-H]-"),
    ),
    (
        "deprotonation",
        "sysDeprotonate",
        "Deprotonation, negative",
        "-",
        ("[M-H]-",),
    ),
    (
        "ambient-negative",
        "sysAmbientNeg",
        "Charge transfer (EASY-IC), negative",
        "-",
        ("[M]-.",),
    ),
    (
        "uronium",
        "sysUronium",
        "Uronium, positive",
        "+",
        ("[M+CH4N2O+H]+", "[M+H]+", "[M+NH4]+"),
    ),
    (
        "ammonium",
        "sysAmmonium",
        "Ammonium, positive",
        "+",
        ("[M+NH4]+", "[M+H]+"),
    ),
    (
        "ammonium-15n",
        "sysAmmonium15N",
        "Ammonium 15N, positive",
        "+",
        ("[M+^NH4]+", "[M+H]+"),
    ),
    (
        "protonation",
        "sysProtonate",
        "Protonation, positive",
        "+",
        ("[M+H]+",),
    ),
    (
        "ptr-h3o",
        "sysPtrH3O",
        "PTR (H3O+), positive",
        "+",
        ("[M+H]+", "[M+H-H2O]+", "[M+H+H2O]+"),
    ),
    (
        "ambient-positive",
        "sysAmbientPos",
        "Charge transfer (EASY-IC), positive",
        "+",
        ("[M]+.",),
    ),
)

#: The chemistries whose reagent ions make a diagnostic collection and no
#: calibrant one: a calibrant collection is what a file is calibrated on, so one
#: that cannot fit an axis is worse than none.
WITHOUT_CALIBRANTS: frozenset[str] = frozenset({"ptr-h3o"})

#: The names earlier releases seeded a chemistry's mode under, by its key. The
#: name is the chemistry's, which a deployment cannot change, so a current
#: version still under one of these is given the chemistry's name at the next
#: start (``ensure_system_modes``). A change to a name in
#: :data:`SYSTEM_MODES` adds the name it replaces here.
NAMED_BEFORE: dict[str, frozenset[str]] = {
    "ambient-negative": frozenset({"Ambient, negative"}),
    "ambient-positive": frozenset({"Ambient, positive"}),
}

#: The mechanisms earlier releases declared a chemistry with, by its key. A
#: deployment cannot change a shipped mode's mechanisms, so a current version
#: declaring one of these sets is a release's, and a start brings it onto the
#: chemistry's definition in :data:`SYSTEM_MODES` (``ensure_system_modes``),
#: as a new version where samples are bound under it. A change to the
#: mechanisms there adds the set it replaces here.
#:
#: Uronium, positive gained the ammonium adduct (decision MAS-811): a regular
#: channel of the source, 27 % of the demo dataset's uronium golden rows, which
#: without it are read as nitrogen-bearing neutrals.
DECLARED_BEFORE: dict[str, tuple[frozenset[str], ...]] = {
    "uronium": (frozenset({"[M+CH4N2O+H]+", "[M+H]+"}),),
}

# What a deployment may change on a seeded mode: which target collections it
# points at, the seeded ones or its own, and its labelled reagent's isotopic
# purity, which is the bottle's - one site's 15N nitrate is 98% and another's
# 99%. Everything else is the chemistry's definition.
#
# `instrument` is deliberately not here. The scope filters which modes a file
# name's tokens are matched against, and a seeded mode ships with no token and
# cannot be given one - so scoping one could not change anything, and a
# permission for behaviour that does not exist is worse than none. It belongs
# here on the day a seeded mode can carry a token, with a test.
SYSTEM_MODE_EDITABLE_FIELDS: frozenset[str] = frozenset(
    {"calibration_collection_id", "diagnostic_collection_id", "label_purity"}
)


@dataclass(frozen=True)
class ShippedMechanism:
    """An ionization mechanism Mascope ships.

    :param notation: The mechanism in the standard adduct notation, the ion's
        charge last: ``[M+Br]-`` adds a bromide, ``[M-H]-`` removes a proton and
        leaves an anion, ``[M-H]+`` removes a hydride and leaves a cation, and
        ``[M]+.`` / ``[M]-.`` are electron transfer. Its identity on every
        server; a row stored in the legacy spelling (``+Br-``) is the same
        mechanism.
    :param polarity: The polarity of the ion it makes, read from the notation.
    :param mechanism_id: The id the seed creates the row under on a server that
        holds no row of the mechanism.
    """

    notation: str
    polarity: str
    mechanism_id: str


@lru_cache(maxsize=1)
def shipped_mechanisms() -> tuple[ShippedMechanism, ...]:
    """Every ionization mechanism Mascope ships, ordered by notation.

    The mechanisms the shipped modes declare, and every secondary channel an
    assignment profile can open, read off the profiles' own channel tables
    rather than restated here so that the list cannot drift from them. A run
    searches a channel only where the server holds its mechanism, so a channel
    added to a profile is a mechanism every server creates at its next start.

    :return: The mechanisms, each once.
    :rtype: tuple[ShippedMechanism, ...]
    """
    # Imported here: the composition package pulls in the finder's
    # dependencies, which nothing that only reads the modes needs.
    from mascope_tools.composition.mechanism_notation import (
        mechanism_key,
        parse_mechanism,
    )
    from mascope_tools.composition.profiles import REAGENT_PROFILES
    from mascope_tools.composition.reagents import SECONDARY_CHANNELS

    notations = {
        mechanism_key(mechanism)
        for *_, mechanisms in SYSTEM_MODES
        for mechanism in mechanisms
    }
    notations |= {
        mechanism_key(notation)
        for profile in REAGENT_PROFILES.values()
        for notation in profile.secondary_adducts
    }
    notations |= {
        mechanism_key(channel.notation)
        for channels in SECONDARY_CHANNELS.values()
        for channel in channels
    }
    shipped = []
    for notation in sorted(notations):
        parts = parse_mechanism(notation)
        shipped.append(
            ShippedMechanism(
                notation=notation,
                polarity=parts.polarity,
                mechanism_id=_fixed_mechanism_id(parts),
            )
        )
    return tuple(shipped)


def _fixed_mechanism_id(parts: "MechanismParts") -> str:
    """The id the seed creates a mechanism under.

    ``sys``, whether the moiety is added or lost, the moiety, and the ion's
    polarity: ``[M+Br]-`` is ``sysAddBrNeg``, ``[M-H]+`` is ``sysLossHPos``,
    and electron transfer is an electron, ``E``, so ``[M]+.`` is
    ``sysLossEPos``. A labelled atom's caret reads ``Lab``. Letters and digits
    only, like a generated id, because an id travels in URL paths and query
    strings.

    A mechanism of another shape says it, so that it never takes the id of
    the simple one it extends, and an id of the simple shape reads as before:

    - the molecule count, after ``sys``: ``[2M+H]+`` is ``sys2MAddHPos``;
    - the neutral an adding mechanism loses, after its moiety as ``Ls``:
      ``[M+H-H2O]+`` is ``sysAddHLsH2OPos``. A mechanism that only removes
      names its loss among what it removes, as it did before it had one:
      ``[M-H-H2O]-`` is ``sysLossHH2ONeg``;
    - the size of a charge above one, after the polarity: ``[M+2H]2+`` is
      ``sysAdd2HPos2``.

    A group's multiplier is kept apart from the formula it multiplies, so
    that two waters never read as hydrogen peroxide (:func:`_id_terms`):
    ``[M+H-(H2O)2]+`` is ``sysAddHLs2H2OPos`` and ``[M+H-H2O2]+``
    ``sysAddHLsH2O2Pos``.

    A bracketed isotope opens with ``z`` in place of its bracket, so that its
    mass number never reads as a coefficient or a count: ``[M+[2H]]2+``, a
    deuteron, is ``sysAddz2HPos2`` beside the two protons of ``[M+2H]2+``,
    ``sysAdd2HPos2``, and ``[M+H-[2H]2O]+``, which loses heavy water, is
    ``sysAddHLsz2H2OPos`` beside the two waters of ``[M+H-(H2O)2]+``. The
    letter is ``z`` because no element symbol holds a ``z`` after its capital,
    so it cannot read as part of the symbol before it, and because ``q`` and
    ``x`` already mark a group's ends (:func:`_id_terms`). The digits after a
    ``z`` are a mass number up to the symbol they belong to.

    :param parts: The mechanism, read.
    :return: The id, at most the column's 16 characters for every shipped
        mechanism (pinned by the catalogue's tests).
    """
    moiety = (
        "E"
        if parts.electron_transfer
        else _id_terms(parts.removed_terms or parts.terms)
    )
    if parts.addition and parts.neutral_loss:
        moiety += "Ls" + _id_terms(parts.loss_terms)
    moiety = re.sub(r"[^A-Za-z0-9]", "", moiety.replace("^", "Lab").replace("[", "z"))
    count = f"{parts.multimer}M" if parts.multimer > 1 else ""
    operation = "Add" if parts.addition else "Loss"
    polarity = "Pos" if parts.charge > 0 else "Neg"
    size = str(abs(parts.charge)) if abs(parts.charge) > 1 else ""
    return f"sys{count}{operation}{moiety}{polarity}{size}"


def _id_terms(terms: tuple[str, ...]) -> str:
    """The terms of one join, as an id spells them: each group's multiplier
    apart from its formula, which the id's letters and digits would
    otherwise run together into another formula.

    - A join that is one group alone takes its count in front, as a chemist
      writes it and as ``[M+2H]2+``'s ``2H`` reads already: ``(H2O)2`` is
      ``2H2O``. A join can start with a digit only so, since the parser
      refuses a count on a term, and the count is as short as a group's
      spelling can be, so ``[M+H-(H2O)2]+`` fits the column.
    - Any other group with a count closes with ``x`` and the count, and opens
      with ``q`` unless it opens the join: ``(H2O)2H`` is ``H2Ox2H``,
      ``C(CH3)4H`` is ``CqCH3x4H``. Both ends are marked because either one
      alone lets a formula run into the group: with ``x`` only,
      ``[M+H+(CCH3)4]+`` would read as ``[M+C(CH3)4H]+``, and with the count
      in front, ``[M-H-(H2O)2]-`` as ``[M-(H2OH)2]-``. No element symbol
      holds a ``q`` or an ``x`` after its capital, so neither reads as part
      of one.
    - A group without a count, and a term without a group, read as before,
      which keeps every id the catalogue seeds.

    What the terms do not say is where one ends and the next begins:
    ``[M+C+H2O]+`` and ``[M+CH2O]+`` add the same atoms and share an id, and
    so do ``[M+(H2O)2+H]+`` and ``[M+(H2O)2H]+``. That is on purpose. Two
    spellings that add and remove the same atoms at the same charge are one
    ion, of the same mass for every molecule, and the catalogue ships one
    spelling of it, which the catalogue's tests hold it to. A boundary
    between terms would rename ``[M+CH4N2O+H]+``'s ``sysAddCH4N2OHPos``,
    which every server holds and which fills the column already.

    :param terms: One join of the mechanism's terms, as written.
    :return: The terms spelled, the brackets still in.
    """
    whole = _GROUP.fullmatch(terms[0]) if len(terms) == 1 else None
    if whole is not None and _closing(terms[0], 0) == whole.end(1):
        return whole.group(2) + _id_term(whole.group(1), opens_join=True)
    return "".join(
        _id_term(term, opens_join=index == 0) for index, term in enumerate(terms)
    )


def _id_term(term: str, *, opens_join: bool) -> str:
    """A term spelled as :func:`_id_terms` says: each counted group as
    ``q``, its formula, ``x`` and its count, without the ``q`` when the
    group opens the join.

    :param term: The term, or a group's formula inside it.
    :param opens_join: Whether ``term`` starts where its join does.
    :return: The term spelled, the brackets still in.
    """
    spelled = []
    position = 0
    while position < len(term):
        if term[position] != "(":
            spelled.append(term[position])
            position += 1
            continue
        close = _closing(term, position)
        count = re.match(r"[0-9]*", term[close + 1 :]).group()
        at_start = opens_join and position == 0
        inner = _id_term(term[position + 1 : close], opens_join=at_start)
        if count:
            spelled.append(("" if at_start else "q") + inner + "x" + count)
        else:
            spelled.append(inner)
        position = close + 1 + len(count)
    return "".join(spelled)


#: A term that may be one group alone: what it holds and its count.
_GROUP = re.compile(r"\((.+)\)([0-9]+)")


def _closing(term: str, opening: int) -> int:
    """Where the bracket opening at ``opening`` closes, or the term's end
    when it never does (the parser refuses such a term before an id)."""
    depth = 0
    for position in range(opening, len(term)):
        depth += {"(": 1, ")": -1}.get(term[position], 0)
        if depth == 0:
            return position
    return len(term)


@lru_cache(maxsize=1)
def _shipped_by_notation() -> dict[str, ShippedMechanism]:
    return {mechanism.notation: mechanism for mechanism in shipped_mechanisms()}


def is_shipped_mechanism(notation: str, polarity: str) -> bool:
    """Whether a stored mechanism row is one Mascope ships.

    Its notation, in either spelling, is on the list, and it is stored under
    the polarity that notation makes. A row under the other polarity is a
    broken copy of the mechanism rather than the mechanism: no mode can hold it
    and no run can search it, so it is the deployment's to delete, after which
    the next start creates the mechanism as shipped.

    :param notation: The row's mechanism, in either notation.
    :param polarity: The polarity the row is stored under.
    :return: Whether the row is a shipped mechanism.
    :rtype: bool
    """
    from mascope_tools.composition.mechanism_notation import mechanism_key

    shipped = _shipped_by_notation().get(mechanism_key(notation))
    return shipped is not None and shipped.polarity == polarity


# --- the seeded collections -----------------------------------------------------

#: What a seeded calibrant collection says it is, in the collection's own
#: description, where the person who opens it reads it.
_CALIBRANTS_DESCRIPTION = (
    "Shipped by Mascope: the reagent ion and its own clusters, the m/z anchors "
    "files of this chemistry are calibrated on. Each compound is named for the "
    "ion it stands for. Mascope brings it up to date with each release until it "
    "is edited here; to calibrate on a collection of your own, point the "
    "ionization mode at that one instead."
)
#: The same, for a collection that carries a background tier behind the
#: reagent's series (:func:`seeded_collections`).
_CALIBRANTS_WITH_BACKGROUND_DESCRIPTION = (
    "Shipped by Mascope: the m/z anchors files of this chemistry are "
    "calibrated on. First the reagent ion and its own clusters, each named for "
    "the ion it stands for; then compounds this source's background carries, "
    "each named for itself and read through the mode's mechanisms, for a scan "
    "window that holds none of the reagent's ions. A file is calibrated on the "
    "ones it holds. Mascope brings it up to date with each release until it "
    "is edited here; to calibrate on a collection of your own, point the "
    "ionization mode at that one instead."
)
_DIAGNOSTICS_DESCRIPTION = (
    "Shipped by Mascope: the ions this chemistry's reagent makes on its own, "
    "matched in every file of the chemistry to watch the source. Each compound "
    "is named for the ion it stands for. Mascope brings it up to date with each "
    "release until it is edited here."
)

#: The digests of what earlier releases seeded a collection with
#: (:attr:`SeededCollection.digest`). A collection that still holds one is
#: brought to what this release seeds; one that holds neither that nor the
#: current digest was edited by the deployment and is left as it is. So a
#: change to what a collection seeds - its name, its description, or its
#: compounds, which follow the reagent-ion library - adds the digest the
#: collection had before it here. The catalogue's tests pin the current digest
#: of every collection, so such a change fails them until it does.
SEEDED_BEFORE: frozenset[str] = frozenset(
    {
        # Uronium, positive calibrants: the urea series alone, before its
        # background tier (MAS-521).
        "23abfad0e4bbf4bc",
    }
)


@dataclass(frozen=True)
class SeededCompound:
    """A compound of a seeded collection: one ion of the reagent-ion library,
    written as the neutral its mode's mechanism turns into that ion.

    A collection holds compounds, and a compound becomes ions through every
    mechanism of the mode a file is processed under. So an ion of the library
    is seeded as the neutral one of its mode's mechanisms makes it of: the ion
    less the reagent the mechanism adds, ``"()"`` where the ion is the reagent
    itself.

    :param name: The library's label of the ion it is there for (``"[Br2]-"``),
        which is how the collection says what each compound stands for.
    :param formula: The neutral (``"Br"`` for ``[Br2]-`` under ``[M+Br]-``).
    :param optional_anchor: Whether it is an anchor a file need not hold, a
        compound of a background tier
        (``TargetCompoundInTargetCollection.optional_anchor``).
    """

    name: str
    formula: str
    optional_anchor: bool = False


@dataclass(frozen=True)
class SeededCollection:
    """A target collection Mascope ships for a seeded chemistry.

    :param collection_id: Its fixed id: the mode's own and a suffix, so the
        rows read alike on every server, and so that the seed knows its own
        collection from one the deployment made.
    :param system_key: The chemistry it belongs to.
    :param mode_field: The column of the mode that points at it,
        ``calibration_collection_id`` or ``diagnostic_collection_id``.
    :param name: Its name.
    :param description: Its description.
    :param collection_type: ``CALIBRANTS`` or ``DIAGNOSTICS``.
    :param compounds: Its compounds.
    """

    collection_id: str
    system_key: str
    mode_field: str
    name: str
    description: str
    collection_type: str
    compounds: tuple[SeededCompound, ...]

    @property
    def digest(self) -> str:
        """What the collection holds as the seed writes it, as a short hash."""
        return collection_digest(
            name=self.name,
            description=self.description,
            collection_type=self.collection_type,
            workspace_id=None,
            compounds=(
                (compound.name, compound.formula, compound.optional_anchor)
                for compound in self.compounds
            ),
        )


def collection_digest(
    *,
    name: str | None,
    description: str | None,
    collection_type: str | None,
    workspace_id: str | None,
    compounds: Iterable[tuple[str | None, str, bool]],
) -> str:
    """A collection's content, as a short hash: how the seed tells its own
    collection, as it wrote it, from one the deployment has edited.

    Every field a person can change through the collection editor is in it:
    the name, the description, the type, the workspace it is scoped to, and
    each compound by name and formula, which is also how a compound edited in
    place reads as an edit of every collection holding it. The compounds are
    compared as the library identifies one when a compound is created - by
    name and formula, case and runs of spaces aside - so a seed that reuses a
    compound the library already held does not read as an edit. A compound
    marked an optional anchor carries the mark too, which a compound without
    it does not, so the digest of a collection with no mark is the one it
    had before there were marks.

    :param name: The collection's name.
    :param description: Its description.
    :param collection_type: Its type.
    :param workspace_id: The workspace it is scoped to, None when global.
    :param compounds: ``(name, formula, optional_anchor)`` of each compound
        it holds.
    :return: Sixteen hex digits of the content's SHA-256.
    :rtype: str
    """

    def fold(text: str | None) -> str:
        return " ".join((text or "").lower().split())

    content = {
        "name": name,
        "description": description,
        "type": collection_type,
        "workspace_id": workspace_id,
        "compounds": sorted(
            [fold(name), fold(formula)] + (["optional anchor"] if optional else [])
            for name, formula, optional in compounds
        ),
    }
    encoded = json.dumps(content, sort_keys=True).encode()
    return hashlib.sha256(encoded).hexdigest()[:16]


@lru_cache(maxsize=1)
def seeded_collections() -> tuple[SeededCollection, ...]:
    """The calibrant and diagnostic collection of every seeded chemistry that
    has a reagent of its own, read off the reagent-ion library; the diagnostic
    one alone for a chemistry :data:`WITHOUT_CALIBRANTS` names.

    The calibrants are the reagent's own cluster series: the bare reagent ion
    and its clusters with itself (``[Br]-``, ``[Br2]-``, ``[Br3]-``;
    ``[NO3]-`` and the nitrate core with one and two acids). That gives an
    Orbitrap the one anchor it needs wherever its window holds one, and a TOF
    the three points its fit needs to run and none to spare: one bad match
    fails the fit or keeps the wrong point. The series ends at m/z 188
    (nitrate) to 381 (iodide), so the rest of a TOF's range is extrapolated
    from its low end. The diagnostics are every line of the reagent: the
    series, its hydrates, its oxides and what else the source makes of it
    alone. The air's ions are in neither, being the discharge's rather than
    the reagent's, nor is an isotopic form the library lists beside its ion
    (hydronium's 18O one), which is a line of that ion's own compound.

    Behind the series, a profile with a background tier
    (``reagents.BACKGROUND_ANCHOR_LISTS``, uronium's) carries the compounds of
    its reference lists in its calibrants, each as the neutral the list names,
    so that every mechanism of the mode reads it: a siloxane is fitted on as
    its protonated ion and its urea adduct both. They are a site's background
    rather than every file's, and a file is fitted on the ones it holds: a
    line no peak matches is left out of the fit, as a missing cluster is.

    The chemistry is read off the mode's mechanisms as an Orbitrap's file
    would be (``detect_reagent_profile``). The reagents read the same on any
    instrument, but electron transfer names a reagent only on an Orbitrap,
    where it is the charge-transfer (EASY-IC) beam, whose one ion is the lock
    mass. On a TOF the same mechanisms are an ambient-ion mode with no reagent,
    and that one ion cannot fit a TOF axis, so a TOF file under a
    charge-transfer mode is not calibrated, as it was not before.

    :return: The collections of each seeded chemistry with a reagent,
        calibrants first, in the order of :data:`SYSTEM_MODES`.
    :rtype: tuple[SeededCollection, ...]
    :raises ValueError: An ion of a library cannot be written through its
        mode's mechanisms (pinned against by the catalogue's tests).
    """
    from mascope_tools.composition.profiles import detect_reagent_profile
    from mascope_tools.composition.reagents import (
        KIND_CLUSTER,
        REAGENT_LINE_FAMILIES,
        background_anchor_lists,
        reagent_library,
    )

    seeded = []
    for system_key, mode_id, mode_name, polarity, mechanisms in SYSTEM_MODES:
        profile = detect_reagent_profile(mechanisms, polarity, instrument_type="orbi")
        lines = [
            ion
            for ion in reagent_library(profile.name)
            if ion.family in REAGENT_LINE_FAMILIES and "[" not in ion.formula
        ]
        if not lines:
            continue

        def reagent_compounds(ions) -> tuple[SeededCompound, ...]:
            return tuple(
                SeededCompound(
                    name=ion.label,
                    formula=_neutral(ion.formula, ion.charge, mechanisms),
                )
                for ion in ions
            )

        anchors = reagent_compounds(ion for ion in lines if ion.kind == KIND_CLUSTER)
        background = _background_compounds(
            background_anchor_lists(profile.name), polarity
        )
        for mode_field, suffix, name, collection_type, description, compounds in (
            (
                "calibration_collection_id",
                "Cal",
                f"{mode_name} calibrants",
                "CALIBRANTS",
                _CALIBRANTS_WITH_BACKGROUND_DESCRIPTION
                if background
                else _CALIBRANTS_DESCRIPTION,
                anchors + background,
            ),
            (
                "diagnostic_collection_id",
                "Dia",
                f"{mode_name} reagent ions",
                "DIAGNOSTICS",
                _DIAGNOSTICS_DESCRIPTION,
                reagent_compounds(lines),
            ),
        ):
            if collection_type == "CALIBRANTS" and system_key in WITHOUT_CALIBRANTS:
                continue
            seeded.append(
                SeededCollection(
                    collection_id=f"{mode_id}{suffix}",
                    system_key=system_key,
                    mode_field=mode_field,
                    name=name,
                    description=description,
                    collection_type=collection_type,
                    compounds=compounds,
                )
            )
    return tuple(seeded)


#: A reference list's polarity, as a mode's.
_LIST_POLARITY = {"positive": "+", "negative": "-"}


def _background_compounds(
    list_ids: tuple[str, ...], polarity: str
) -> tuple[SeededCompound, ...]:
    """The compounds of a background tier's reference lists, in list order.

    Each is its list's species as it names it, the neutral, which every
    mechanism of the mode turns into an ion, and an optional anchor: a file
    that does not hold it is held to the reagent's series (decision MAS-1139).

    :param list_ids: The shipped reference lists, by id.
    :param polarity: The mode's polarity, ``"+"`` or ``"-"``.
    :return: The compounds.
    :raises ValueError: A list is not shipped, or was measured in the other
        polarity only (pinned against by the catalogue's tests).
    """
    if not list_ids:
        return ()
    from mascope_reference.seed import catalogue

    shipped = {peak_list.id: peak_list for peak_list in catalogue()}
    compounds = []
    for list_id in list_ids:
        peak_list = shipped.get(list_id)
        if peak_list is None:
            raise ValueError(f"No shipped reference list is named {list_id!r}.")
        if _LIST_POLARITY.get(peak_list.polarity or "both", polarity) != polarity:
            raise ValueError(
                f"The reference list {list_id!r} is {peak_list.polarity}, but "
                f"its compounds would calibrate a mode of polarity {polarity}."
            )
        compounds.extend(
            SeededCompound(
                name=species.name, formula=species.formula, optional_anchor=True
            )
            for species in peak_list.species
        )
    return tuple(compounds)


def seeded_collection_ids() -> frozenset[str]:
    """The ids of every collection the catalogue seeds.

    :return: The ids.
    :rtype: frozenset[str]
    """
    return frozenset(collection.collection_id for collection in seeded_collections())


def _neutral(formula: str, charge: int, mechanisms: tuple[str, ...]) -> str:
    """The neutral one of a mode's mechanisms turns into an ion.

    The mechanisms are tried in the mode's order, which puts the reagent's own
    adduct first, so a reagent's cluster is written as what is clustered on
    the reagent ion: ``[Br3]-`` is ``Br2`` under ``[M+Br]-``, and ``[Br]-``
    itself is ``"()"``, nothing at all under it. The inverse of the target ion
    generator (``target_ions_compute``), which applies neither a removal nor
    an electron transfer to ``"()"``, so neither may yield it here.

    :param formula: The ion's composition, charge excluded.
    :param charge: The ion's charge.
    :param mechanisms: The mode's mechanisms, in the standard notation.
    :return: The neutral in Hill order, or ``"()"``.
    :raises ValueError: No mechanism of the mode makes the ion of anything.
    """
    from mascope_tools.composition.mechanism_notation import parse_mechanism
    from mascope_tools.composition.utils import parse_composition, to_hill_notation

    ion = dict(parse_composition(formula))
    for notation in mechanisms:
        parts = parse_mechanism(notation)
        if parts.charge != charge:
            continue
        neutral = dict(ion)
        if not parts.electron_transfer:
            # Adding a moiety makes the ion, so the neutral is the ion less
            # it; removing one makes it, so the neutral is the ion with it.
            sign = -1 if parts.addition else 1
            for element, count in parse_composition(parts.moiety).items():
                neutral[element] = neutral.get(element, 0) + sign * count
        if parts.neutral_loss:
            # What the ion lost, given back: [M-H-H2O]- is M less H and H2O.
            for element, count in parse_composition(parts.neutral_loss).items():
                neutral[element] = neutral.get(element, 0) + count
        if any(count < 0 or count % parts.multimer for count in neutral.values()):
            continue
        neutral = {
            element: count // parts.multimer
            for element, count in neutral.items()
            if count
        }
        if neutral:
            return to_hill_notation(neutral)
        if parts.addition and not parts.electron_transfer:
            return "()"
    raise ValueError(
        f"No mechanism of {', '.join(mechanisms)} makes the ion {formula} "
        f"(charge {charge:+d}) of a neutral."
    )
