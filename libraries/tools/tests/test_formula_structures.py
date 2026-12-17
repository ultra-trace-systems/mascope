"""How many structures a neutral formula permits, by enumeration (level 2c).

The contract's examples (peaky ``v0.11.0b1``, ``docs/EVIDENCE_LEVELS.md``
section 7.2) are the tests: each counts as the contract says.
"""

from __future__ import annotations

import time

import pytest

from mascope_tools.composition import formula_structures as fs
from mascope_tools.composition.formula_structures import (
    MAX_NODES,
    MAX_STRUCTURES,
    StructureCount,
    count_structures,
)


@pytest.mark.parametrize(
    "formula",
    ["H2SO4", "HIO3", "HIO2", "HIO", "HNO3", "CH2O2", "H3N", "H2O2"],
)
def test_the_contracts_single_formulas_permit_one_structure(formula):
    result = count_structures(formula)
    assert result.count == 1
    assert result.single
    assert result.enumerated


@pytest.mark.parametrize(
    ("formula", "count"),
    [
        ("C2HF3O2", 15),  # TFA
        ("CH4O3S", 41),  # MSA
        ("HNO2", 2),  # HONO and the nitro form
        ("INO3", 3),
        ("C2H4O2", 7),  # acetic acid
    ],
)
def test_the_contracts_other_formulas_count_as_it_says(formula, count):
    result = count_structures(formula)
    assert result.count == count
    assert not result.single
    assert not result.peroxide


def test_acetic_acids_seven_are_its_isomers_up_to_stereo():
    """Acetic acid, methyl formate, glycolaldehyde, ethene-1,1-diol,
    ethene-1,2-diol (its E and Z forms one structure), oxiranol and
    1,3-dioxetane: the peroxides 1,2-dioxetane and methyldioxirane are out."""
    assert count_structures("C2H4O2").count == 7


def test_the_no_o_o_rule_keeps_the_peroxide_of_h2so4_out():
    """HOOS(O)OH is a valence-correct isomer of H2SO4; with O-O allowed it
    counts, and the formula is not single."""
    nodes = ("S", "O", "O", "O", "O")
    assert len(fs._structures(nodes, 2, 0, peroxide=False)) == 1
    assert len(fs._structures(nodes, 2, 0, peroxide=True)) > 1


def test_a_peroxide_counts_only_where_nothing_else_exists():
    result = count_structures("H2O2")
    assert result == StructureCount(1, peroxide=True)
    assert result.text == "1 structure (enumeration, a peroxide: none without O-O)"
    # HNO4: peroxynitric acid and its kin, since nothing passes without O-O.
    assert count_structures("HNO4").peroxide
    assert count_structures("HNO4").count > 1
    assert not count_structures("HNO3").peroxide


def test_a_hypervalent_halogen_bonds_only_o_and_f():
    """HIO3 permits H-I(=O)3 by valence alone: the halogen would carry H."""
    assert count_structures("HIO3").count == 1
    nodes = ("I", "O", "O", "O")
    # Iodine bonded to a carbon above valence 1 is out: CH3-I(=O) is not a
    # structure of CH3IO, which is methyl hypoiodite and iodomethanol alone.
    assert count_structures("CH3IO").count == 2
    assert len(fs._structures(nodes, 1, 0, peroxide=False)) == 1


def test_a_hypervalent_halogen_may_carry_fluorine():
    """IF5 and IF7: the halogen at valence 5 or 7 bonds F alone."""
    assert count_structures("F5I").count == 1
    assert count_structures("F7I").count == 1


def test_stereoisomers_are_one_structure():
    """But-2-ene's E and Z forms count once among the C4H8 isomers: but-1-ene,
    but-2-ene, isobutene, cyclobutane, methylcyclopropane."""
    assert count_structures("C4H8").count == 5


def test_the_molecule_is_connected():
    """H4O2 is two waters: no connected structure, and the peroxide H2O2
    leaves two H over."""
    assert count_structures("H4O2").count == 0
    assert count_structures("C2H6").count == 1


def test_bond_orders_run_to_three():
    assert count_structures("C2H2").count == 1  # acetylene
    # HCN; HNC would hold a divalent carbon and a tetravalent nitrogen.
    assert count_structures("CHN").count == 1
    assert count_structures("N2").count == 1


def test_n_p_and_s_take_their_higher_valences():
    assert count_structures("H3O4P").count == 1  # phosphoric acid
    assert count_structures("H5N").count == 1  # NH5, by valence alone
    assert count_structures("H6S").count == 1


def test_a_radical_has_no_structure():
    result = count_structures("HO2")
    assert result.count == 0
    # Nothing passed with O-O bonds either: no peroxide was counted.
    assert not result.peroxide
    assert result.enumerated
    assert not result.single
    assert result.text == "no closed-shell structure (enumeration)"


def test_end_atoms_alone():
    assert count_structures("H2").count == 1
    assert count_structures("FH").count == 1
    assert count_structures("H3").count == 0


def test_seven_non_terminal_atoms_are_not_enumerated():
    result = count_structures("C3H8O4")
    assert MAX_NODES == 6
    assert result.count is None
    assert not result.enumerated
    assert not result.single
    assert result.reason == "7 non-terminal atoms, more than 6"
    assert result.text == "not enumerated: 7 non-terminal atoms, more than 6"
    # Six are enumerated, H and F not counted among them.
    assert count_structures("C2H2O4").count == 6
    assert count_structures("C2F6").count == 1


def test_more_than_fifty_structures_are_not_enumerated():
    assert MAX_STRUCTURES == 50
    assert count_structures("C3H6O3").count == 49
    # Exactly 50 is still enumerated: only more than 50 is not.
    fifty = count_structures("C3H17P3")
    assert fifty.count == 50
    assert fifty.enumerated
    result = count_structures("C6H6")
    assert result.count is None
    assert result.reason == "more than 50 structures"
    assert not result.single


def test_an_element_outside_the_list_is_not_enumerated():
    result = count_structures("Cl2Hg")
    assert result.count is None
    assert result.reason == "an element outside the enumeration (Hg)"
    assert count_structures("ClNa").reason == "an element outside the enumeration (Na)"


@pytest.mark.parametrize("formula", ["H[15N]O3", "H^NO3"])
def test_a_15n_label_changes_no_structure(formula):
    assert count_structures(formula) == count_structures("HNO3")


def test_another_label_is_not_enumerated():
    result = count_structures("[13C]H2O2")
    assert result.count is None
    assert result.reason == "a labelled atom other than 15N ([13C])"


@pytest.mark.parametrize("formula", ["", "C2H(", "c2h4", "C2H4+"])
def test_a_formula_that_does_not_parse_is_not_enumerated(formula):
    result = count_structures(formula)
    assert result.count is None
    assert "does not parse" in result.reason


def test_the_order_of_the_formula_does_not_matter():
    assert count_structures("O4SH2") == count_structures("H2SO4")
    assert count_structures("O2C2H4") == count_structures("C2H4O2")


def test_the_text_names_the_count():
    assert count_structures("C2HF3O2").text == "15 structures (enumeration)"
    assert count_structures("H2SO4").text == "1 structure (enumeration)"


@pytest.mark.parametrize(
    ("formula", "count"),
    [
        ("C6H14", 5),  # the hexanes: every node finished early, then the ends
        ("C4H10", 2),
        ("C3H8O", 3),  # propanols and methyl ethyl ether
        ("CH4O", 1),
        ("C2H6O", 2),
        ("N2O4", 5),
        ("CH2O3", 1),  # carbonic acid: performic acid holds O-O
    ],
)
def test_known_isomer_counts(formula, count):
    assert count_structures(formula).count == count


def test_a_formula_of_no_atoms_is_not_enumerated():
    result = count_structures("C0")
    assert result.count is None
    assert result.reason == "the formula 'C0' holds no atom"
    # An element written with a zero count is not one of its atoms.
    assert count_structures("C0H2O") == count_structures("H2O")


@pytest.mark.parametrize(
    ("formula", "count"),
    [
        ("HClO4", 1),
        ("HBrO3", 1),
        ("ClIO3", 4),
        ("ClOF3", 2),
        ("ClHOF2", 1),  # HO-ClF2: a hypervalent Cl bonds O and carries F
        ("ClFO", 2),  # O=Cl-F, the least O and F a valence of 3 takes, and ClOF
        ("CH2BrClO3", 13),
        ("C2H2BrClO2", 36),
        ("C2H3Br2ClO", 15),
        ("C2H3BrCl2", 3),  # no O: every halogen at valence 1
        ("CH2BrClS", 10),
        ("C2H4BrClSi", 29),
        # An I above valence 1 bonds only O and F: never C, whatever F is left.
        ("CH2F3IO", 1),
    ],
)
def test_halogens_count_as_peaky_counts_them(formula, count):
    """Counts read off peaky's own enumeration at v0.11.0b1. The search bonds
    a halogen above valence 1 only where O and F can make that valence up, so
    these hold the bounds it prunes on to the count."""
    assert count_structures(formula).count == count


@pytest.mark.parametrize(
    "formula",
    ["C2H8Cl3I", "CH6N3SSi", "C2H15INPSi"],
)
def test_a_formula_no_structure_fits_is_counted_none(formula):
    """Odd valences that do not pair up, halogens that cannot reach above
    valence 1, more end atoms than a connected molecule leaves room for."""
    assert count_structures(formula).count == 0


def test_the_search_prunes_what_cannot_fit():
    """Formulas the search must rule out before it places every bond: with no
    prune each takes the search a minute or more (the odd valences of
    CH6N3SSi, the many end atoms of C2H15INPSi, the halogens of C2H8Cl3I that
    cannot reach above valence 1). Asked of the search itself, past the
    cache."""
    start = time.perf_counter()
    for nodes, hydrogens in (
        (("S", "N", "N", "N", "C", "Si"), 6),
        (("I", "P", "N", "C", "C", "Si"), 15),
        (("I", "Cl", "Cl", "Cl", "C", "C"), 8),
    ):
        assert fs._structures(nodes, hydrogens, 0, peroxide=False) == set()
    assert time.perf_counter() - start < 10.0
