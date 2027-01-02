"""
Tests: the ionization mechanisms Mascope ships.

A run searches a channel only where the server holds its mechanism, so the
list of shipped mechanisms is what makes the chemistry a run searches under
the same on every server. It has to name every mechanism a shipped mode
declares and every channel a profile can open, and nothing else - so it is
read off those tables, and pinned here against them read independently.
"""

import re
from collections import Counter

import pytest

from mascope_backend.db import IonizationMechanism
from mascope_backend.ionization_catalogue import (
    DECLARED_BEFORE,
    SYSTEM_MODES,
    is_shipped_mechanism,
    shipped_mechanisms,
)
from mascope_tools.composition.mechanism_notation import (
    legacy_notation,
    parse_mechanism,
)
from mascope_tools.composition.profiles import (
    REAGENT_PROFILES,
    detect_reagent_profile,
)
from mascope_tools.composition.reagents import SECONDARY_CHANNELS
from mascope_tools.composition.utils import parse_formula_tokens


#: The ids the seed creates rows under. Fixed, so a row reads the same on every
#: server that the seed created it on; a mechanism a later channel adds
#: extends this rather than changing it.
FIXED_IDS = {
    "[M]+.": "sysLossEPos",
    "[M]-.": "sysAddENeg",
    "[M+H]+": "sysAddHPos",
    "[M-H]-": "sysLossHNeg",
    "[M-H]+": "sysLossHPos",
    "[M+NO3]-": "sysAddNO3Neg",
    "[M+^NO3]-": "sysAddLabNO3Neg",
    "[M+Br]-": "sysAddBrNeg",
    "[M+I]-": "sysAddINeg",
    "[M+NH4]+": "sysAddNH4Pos",
    "[M+^NH4]+": "sysAddLabNH4Pos",
    "[M+CH4N2O+H]+": "sysAddCH4N2OHPos",
    "[M+CO3]-": "sysAddCO3Neg",
    "[M+HCOO]-": "sysAddHCOONeg",
    "[M+Br2]-": "sysAddBr2Neg",
    "[M+I2]-": "sysAddI2Neg",
    "[M+Na]+": "sysAddNaPos",
    "[M+K]+": "sysAddKPos",
    "[M+H-H2O]+": "sysAddHLsH2OPos",
    "[M+H+H2O]+": "sysAddHH2OPos",
}

#: Those of them the legacy notation cannot say: it writes no neutral loss.
WITHOUT_A_LEGACY_SPELLING = {"[M+H-H2O]+"}


#: What each shipped mode declares. Written out, so that a change to a
#: chemistry's mechanisms reads as a change to what every server searches
#: under it, and needs its earlier set in DECLARED_BEFORE.
DECLARED = {
    "nitrate": ("[M+NO3]-", "[M-H]-"),
    "nitrate-15n": ("[M+^NO3]-", "[M-H]-"),
    "bromide": ("[M+Br]-", "[M-H]-"),
    "iodide": ("[M+I]-", "[M-H]-"),
    "deprotonation": ("[M-H]-",),
    "ambient-negative": ("[M]-.",),
    # The ammonium adduct since decision MAS-811: a regular channel of the
    # source, which without it reads its ions as nitrogen-bearing neutrals.
    "uronium": ("[M+CH4N2O+H]+", "[M+H]+", "[M+NH4]+"),
    "ammonium": ("[M+NH4]+", "[M+H]+"),
    "ammonium-15n": ("[M+^NH4]+", "[M+H]+"),
    "protonation": ("[M+H]+",),
    "ptr-h3o": ("[M+H]+", "[M+H-H2O]+", "[M+H+H2O]+"),
    "ambient-positive": ("[M]+.",),
}


def test_what_each_shipped_mode_declares():
    """The reagent's own adduct first: a seeded collection writes each of its
    ions through the first mechanism that makes it."""
    assert {key: mechanisms for key, *_, mechanisms in SYSTEM_MODES} == DECLARED


@pytest.mark.parametrize("instrument_type", ["tof", "orbi"])
def test_the_ptr_modes_mechanisms_are_the_ptr_profiles_alone(instrument_type):
    """The mode is read as its profile by its mechanisms, and no other shipped
    mode is: protonation alone stays the electrospray preset."""
    named = {
        key
        for key, _, _, polarity, mechanisms in SYSTEM_MODES
        if detect_reagent_profile(mechanisms, polarity, instrument_type).name
        == "PTR_H3O"
    }

    assert named == {"ptr-h3o"}


def test_a_definition_declared_before_is_an_earlier_one_of_its_chemistry():
    """A current definition among the earlier ones would read as the one to
    replace; one of another chemistry's key would redefine nothing."""
    polarity = {key: polarity for key, _, _, polarity, _ in SYSTEM_MODES}
    shipped = {m.notation: m.polarity for m in shipped_mechanisms()}

    assert set(DECLARED_BEFORE) <= set(DECLARED)
    for key, earlier in DECLARED_BEFORE.items():
        for mechanisms in earlier:
            assert mechanisms != frozenset(DECLARED[key])
            assert {shipped[m] for m in mechanisms} == {polarity[key]}
    assert DECLARED_BEFORE["uronium"] == (frozenset({"[M+CH4N2O+H]+", "[M+H]+"}),)


def _modes_and_channels() -> set[str]:
    """The union the list stands for, read from the tables as they are."""
    return (
        {mechanism for *_, mechanisms in SYSTEM_MODES for mechanism in mechanisms}
        | {
            notation
            for profile in REAGENT_PROFILES.values()
            for notation in profile.secondary_adducts
        }
        | {
            channel.notation
            for channels in SECONDARY_CHANNELS.values()
            for channel in channels
        }
    )


def test_the_list_is_the_modes_mechanisms_and_the_profiles_channels():
    shipped = [mechanism.notation for mechanism in shipped_mechanisms()]

    assert len(shipped) == len(set(shipped))
    assert set(shipped) == _modes_and_channels()


def test_the_list_holds_every_mechanism_a_shipped_mode_or_a_channel_needs():
    """Named, so that dropping one from a profile or a mode reads as a change
    to what every server searches, not as a count moving."""
    shipped = {mechanism.notation for mechanism in shipped_mechanisms()}

    assert set(FIXED_IDS) <= shipped


@pytest.mark.parametrize(
    "mechanism", shipped_mechanisms(), ids=lambda mechanism: mechanism.notation
)
def test_the_polarity_is_the_charge_the_notation_ends_in(mechanism):
    """``[M-H]-`` is an anion and ``[M-H]+`` a cation: the sign after the
    brackets, not the one inside them."""
    charge = mechanism.notation.rstrip(".")[-1]

    assert mechanism.polarity == charge


@pytest.mark.parametrize(
    "mechanism", shipped_mechanisms(), ids=lambda mechanism: mechanism.notation
)
def test_the_fixed_id_fits_the_column_and_a_url(mechanism):
    column = IonizationMechanism.__table__.c.ionization_mechanism_id.type.length

    assert len(mechanism.mechanism_id) <= column
    assert re.fullmatch(r"sys[A-Za-z0-9]+", mechanism.mechanism_id)


def test_every_fixed_id_is_its_own():
    ids = [mechanism.mechanism_id for mechanism in shipped_mechanisms()]

    assert len(ids) == len(set(ids))


def _atoms(formula: str) -> Counter:
    """A formula's atoms, its groups multiplied out, each bracketed isotope
    and caret label a symbol of its own: ``(H2O)2[2H]`` is ``H4 O2 [2H]1``."""
    atoms = Counter()
    rest = formula
    while "(" in rest:
        opening = rest.index("(")
        depth = 0
        for close in range(opening, len(rest)):
            depth += {"(": 1, ")": -1}.get(rest[close], 0)
            if depth == 0:
                break
        count = re.match(r"[0-9]*", rest[close + 1 :]).group()
        atoms.update(parse_formula_tokens(rest[:opening]))
        for symbol, number in _atoms(rest[opening + 1 : close]).items():
            atoms[symbol] += number * int(count or 1)
        rest = rest[close + 1 + len(count) :]
    atoms.update(parse_formula_tokens(rest))
    return atoms


def _ion(notation: str) -> tuple:
    """What a mechanism makes of a molecule, whichever terms spell it: the
    atoms it adds (positive) and removes (negative), its charge and its
    molecule count."""
    parts = parse_mechanism(notation)
    change = Counter()
    for symbol, number in _atoms(parts.moiety).items():
        change[symbol] += number if parts.addition else -number
    for symbol, number in _atoms(parts.neutral_loss).items():
        change[symbol] -= number
    atoms = frozenset((symbol, n) for symbol, n in change.items() if n)
    return atoms, parts.charge, parts.multimer


def _assert_one_spelling_each(notations) -> None:
    by_ion: dict[tuple, str] = {}
    for notation in sorted(notations):
        ion = _ion(notation)
        assert ion not in by_ion, (
            f"{by_ion.get(ion)} and {notation} add and remove the same atoms at "
            "the same charge: one ion, which takes one seed id. Ship one of "
            "the two spellings."
        )
        by_ion[ion] = notation


def test_one_ion_ships_one_spelling():
    """Two spellings of one ion would share a seed id (``[M+C+H2O]+`` and
    ``[M+CH2O]+``), which the id builder leaves shared on purpose: the
    catalogue ships one of them."""
    _assert_one_spelling_each(m.notation for m in shipped_mechanisms())


@pytest.mark.parametrize(
    ("shipped", "second"),
    [
        ("[M+CH4N2O+H]+", "[M+CH5N2O]+"),
        ("[M-H]-", "[M+H-H2]-"),
        ("[M+NH4]+", "[M+NH3+H]+"),
        ("[M+^NH4]+", "[M+^NH3+H]+"),
    ],
)
def test_a_second_spelling_of_a_shipped_ion_is_refused(shipped, second):
    notations = [m.notation for m in shipped_mechanisms()] + [second]

    with pytest.raises(AssertionError) as refused:
        _assert_one_spelling_each(notations)

    assert shipped in str(refused.value)
    assert second in str(refused.value)


@pytest.mark.parametrize(
    "other",
    # An isotope and a caret label are atoms of their own, not the element.
    ["[M+[2H]]+", "[M+[15N]H4]+", "[M+N^H4]+", "[M+NH3+[2H]]+"],
)
def test_an_isotope_or_a_label_is_another_ion(other):
    _assert_one_spelling_each(["[M+H]+", "[M+NH4]+", "[M+^NH4]+", other])


@pytest.mark.parametrize(
    "spellings",
    # A group counts its atoms as many times as its multiplier says.
    [["[M+(H2O)2+H]+", "[M+H5O2]+"], ["[M+(H2O)2+H]+", "[M+(H2O)2H]+"]],
)
def test_a_group_spells_the_atoms_it_counts(spellings):
    with pytest.raises(AssertionError) as refused:
        _assert_one_spelling_each(spellings)

    for notation in spellings:
        assert notation in str(refused.value)


@pytest.mark.parametrize(
    "apart",
    [
        # Another molecule count is another ion.
        ["[M+H]+", "[2M+H]+"],
        # A group's count is atoms of its own: one water lost, or two.
        ["[M+H-H2O]+", "[M+H-(H2O)2]+"],
    ],
)
def test_another_molecule_count_or_group_count_is_another_ion(apart):
    _assert_one_spelling_each(apart)


@pytest.mark.parametrize(("notation", "mechanism_id"), sorted(FIXED_IDS.items()))
def test_the_fixed_ids(notation, mechanism_id):
    by_notation = {m.notation: m.mechanism_id for m in shipped_mechanisms()}

    assert by_notation[notation] == mechanism_id


@pytest.mark.parametrize("notation", sorted(FIXED_IDS))
def test_a_row_in_either_spelling_under_its_polarity_is_shipped(notation):
    """A mechanism with a neutral loss has the one spelling."""
    polarity = notation.rstrip(".")[-1]

    assert is_shipped_mechanism(notation, polarity)
    if notation not in WITHOUT_A_LEGACY_SPELLING:
        assert is_shipped_mechanism(legacy_notation(notation), polarity)


@pytest.mark.parametrize(
    ("notation", "polarity"),
    [
        # A shipped notation stored under the other polarity: a broken copy.
        ("[M+Br]-", "+"),
        ("-H-", "-"),  # legacy for [M-H]+, a cation
        # Not shipped at all.
        ("[M+Cl]-", "-"),
        ("[M+H]+ (a free-text label)", "+"),
    ],
)
def test_anything_else_is_not(notation, polarity):
    assert not is_shipped_mechanism(notation, polarity)


@pytest.mark.parametrize(
    ("notation", "fixed_id"),
    [("[M-H-H2O]-", "sysLossHH2ONeg"), ("[M-CO2-H]-", "sysLossCO2HNeg")],
)
def test_a_removing_mechanism_s_id_names_its_loss_too(notation, fixed_id):
    # It reads its proton apart from its loss now, and its id is still made
    # of every term it removes, as before.
    from mascope_backend.ionization_catalogue import _fixed_mechanism_id
    from mascope_tools.composition.mechanism_notation import parse_mechanism

    assert _fixed_mechanism_id(parse_mechanism(notation)) == fixed_id


#: Mechanisms of the shapes the shipped modes and channels hold few of, and the
#: ids each is, or would be, seeded under: apart from the simple mechanism it
#: extends, and from every other id :data:`FIXED_IDS` pins.
SHAPED_IDS = {
    "[2M+H]+": "sys2MAddHPos",
    "[3M+H]+": "sys3MAddHPos",
    "[2M-H]-": "sys2MLossHNeg",
    "[2M]+.": "sys2MLossEPos",
    "[M+H-H2O]+": "sysAddHLsH2OPos",
    "[M+Na-H2O]+": "sysAddNaLsH2OPos",
    "[M+2H]2+": "sysAdd2HPos2",
    # A deuteron is not two protons: an isotope's mass number is no count.
    "[M+[2H]]2+": "sysAddz2HPos2",
    "[M-2H]2-": "sysLoss2HNeg2",
    "[M-H-H2O]-": "sysLossHH2ONeg",
    # Two waters are not hydrogen peroxide, lost, added or removed.
    "[M+H-(H2O)2]+": "sysAddHLs2H2OPos",
    "[M+H-H2O2]+": "sysAddHLsH2O2Pos",
    "[M+(H2O)2H]+": "sysAddH2Ox2HPos",
    "[M+H2O2H]+": "sysAddH2O2HPos",
    "[M+(H2OH)2]+": "sysAdd2H2OHPos",
    "[M-H-(H2O)2]-": "sysLossH2Ox2HNeg",
    "[M-(H2OH)2]-": "sysLoss2H2OHNeg",
    "[M-H-H2O2]-": "sysLossHH2O2Neg",
    # A formula before a group does not run into it.
    "[M+H+(CCH3)4]+": "sysAddCCH3x4HPos",
}


@pytest.mark.parametrize(("notation", "fixed_id"), sorted(SHAPED_IDS.items()))
def test_the_id_says_the_molecule_count_the_loss_and_the_charge(notation, fixed_id):
    from mascope_backend.ionization_catalogue import _fixed_mechanism_id
    from mascope_tools.composition.mechanism_notation import parse_mechanism

    assert _fixed_mechanism_id(parse_mechanism(notation)) == fixed_id


def test_no_shape_takes_another_mechanism_s_id():
    """``[M+H-H2O]+`` and ``[2M+H]+`` used to be seeded as ``sysAddHPos``,
    the id of ``[M+H]+``, ``[M+H-(H2O)2]+`` as ``sysAddHLsH2O2Pos``, the id
    of ``[M+H-H2O2]+``, and ``[M+[2H]]2+`` as ``sysAdd2HPos2``, the id of
    ``[M+2H]2+``."""
    from mascope_backend.ionization_catalogue import _fixed_mechanism_id
    from mascope_tools.composition.mechanism_notation import parse_mechanism

    notations = sorted(set(FIXED_IDS) | set(SHAPED_IDS))
    ids = [_fixed_mechanism_id(parse_mechanism(notation)) for notation in notations]

    assert len(ids) == len(set(ids))


@pytest.mark.parametrize(
    ("one", "other"),
    [
        # A count in front would run into the term after the group.
        ("[M+(H2O)2+H]+", "[M+(H2OH)2]+"),
        ("[M-H-(H2O)2]-", "[M-(H2OH)2]-"),
        ("[M+H-(H2O)2-NH3]+", "[M+H-(H2ONH3)2]+"),
        # An x alone would let the formula before a group run into it.
        ("[M+H+(CCH3)4]+", "[M+C(CH3)4H]+"),
        ("[M+((CH3)2CO)2H]+", "[M+(CH3)2(CO)2H]+"),
        # Heavy water lost is not two waters: an isotope's mass number is no
        # count. 17 characters, one over the column, so not a shape.
        ("[M+H-[2H]2O]+", "[M+H-(H2O)2]+"),
    ],
)
def test_mechanisms_of_other_masses_take_other_ids(one, other):
    """Pairs too long for :data:`SHAPED_IDS`, or that share an id with one
    there by adding the same atoms in other terms (``[M+(H2O)2+H]+`` and
    ``[M+(H2O)2H]+``, as ``[M+C+H2O]+`` and ``[M+CH2O]+`` do).

    Two such spellings share their id on purpose: they add the same atoms at
    the same charge, so they are one ion of one mass, and the catalogue ships
    one spelling of it (:func:`test_one_ion_ships_one_spelling`). Only
    mechanisms of other masses must take other ids."""
    from mascope_backend.ionization_catalogue import _fixed_mechanism_id
    from mascope_tools.composition.mechanism_notation import parse_mechanism

    assert _fixed_mechanism_id(parse_mechanism(one)) != _fixed_mechanism_id(
        parse_mechanism(other)
    )


@pytest.mark.parametrize(
    ("terms", "spelled"),
    [
        (("H2O",), "H2O"),
        (("H", "H2O"), "HH2O"),
        (("(CH4N2O)H",), "CH4N2OH"),
        # One group alone: its count in front.
        (("(H2O)2",), "2H2O"),
        (("(H2O)12",), "12H2O"),
        (("((CH3)2CO)2",), "2CH3x2CO"),
        # Any other group: q, its formula, x and its count; no q at the start.
        (("(H2O)2", "H"), "H2Ox2H"),
        (("H", "(H2O)2"), "HqH2Ox2"),
        (("(H2O)2H",), "H2Ox2H"),
        (("C(CH3)4",), "CqCH3x4"),
        (("(CH3)2(CO)2",), "CH3x2qCOx2"),
        (("((CH3)2CO)2", "H"), "CH3x2COx2H"),
        (("(C(CH3)3)2H",), "CqCH3x3x2H"),
        (("H", "((CH3)2CO)2"), "HqqCH3x2COx2"),
    ],
)
def test_a_group_s_multiplier_stands_apart_from_its_formula(terms, spelled):
    from mascope_backend.ionization_catalogue import _id_terms

    assert _id_terms(terms) == spelled


@pytest.mark.parametrize("notation", sorted(SHAPED_IDS))
def test_a_shaped_id_fits_the_column_and_a_url(notation):
    """Each shape fits the column as the shipped ids do. A mechanism with two
    of them on top of a species can pass it (``[2M+H-H2O]+`` would be 17
    characters): the shipped mechanisms' own test refuses such a one the day
    it is shipped, before a seed could write it."""
    from mascope_backend.ionization_catalogue import _fixed_mechanism_id
    from mascope_tools.composition.mechanism_notation import parse_mechanism

    column = IonizationMechanism.__table__.c.ionization_mechanism_id.type.length
    fixed_id = _fixed_mechanism_id(parse_mechanism(notation))

    assert len(fixed_id) <= column
    assert re.fullmatch(r"sys[A-Za-z0-9]+", fixed_id)


@pytest.mark.parametrize(
    ("ion", "charge", "mechanisms", "neutral"),
    [
        # The loss is given back with the proton.
        ("C6H9O5", -1, ("[M-H-H2O]-",), "C6H12O6"),
        ("C6H11O5", 1, ("[M+H-H2O]+",), "C6H12O6"),
        # A dimer's ion is two of one neutral; an ion that is not passes on.
        ("C12H25O12", 1, ("[2M+H]+",), "C6H12O6"),
        ("C13H25O12", 1, ("[2M+H]+", "[M+H]+"), "C13H24O12"),
        # A dication is read only at its own charge.
        ("C6H14O6", 2, ("[M+H]+", "[M+2H]2+"), "C6H12O6"),
    ],
)
def test_the_neutral_of_a_reagent_ion_through_any_shape(
    ion, charge, mechanisms, neutral
):
    from mascope_backend.ionization_catalogue import _neutral

    assert _neutral(ion, charge, mechanisms) == neutral
