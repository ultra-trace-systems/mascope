"""Whether a neutral or an ion holds an odd number of electrons (MAS-1987)."""

from __future__ import annotations

import pytest

from mascope_tools.composition.electrons import has_odd_electron
from mascope_tools.composition.utils import (
    combine_formula_and_ionization,
    parse_ionization,
)


@pytest.mark.parametrize(
    "formula, odd",
    [
        # Neutrals: HO2, NO2 and a peroxy radical, and two molecules.
        ("HO2", True),
        ("NO2", True),
        ("C10H17O5", True),
        ("C10H16O4", False),
        ("NH3", False),
        # Ions: the charge counts, and each of two.
        ("NO3-", False),
        ("C6H13O6+", False),
        ("C10H22N2O4++", False),
        ("C10H21N2O4++", True),
        ("C16H10+", True),
        # The anion of iodine, whose neutral is a molecule.
        ("I2-", True),
        # A labelled atom is its element's.
        ("^NO3-", False),
        ("C10H15O4^NO3-", True),
        ("[15N]O3-", False),
        # Nothing read.
        ("", None),
        (None, None),
        ("-", None),
        ("C10H16Xx", None),
    ],
)
def test_an_odd_count_of_electrons(formula, odd):
    assert has_odd_electron(formula) is odd


@pytest.mark.parametrize(
    "notation, radical_ion",
    [
        ("[M+Br]-", True),
        ("[M-H]-", True),
        ("[M+NO3]-", True),
        ("[M+H]+", True),
        ("[M+NH4]+", True),
        # An alkali metal's electron leaves with its charge.
        ("[M+Na]+", True),
        ("[M+K]+", True),
        # The channels that bring an odd electron of their own.
        ("[M+Br2]-", False),
        ("[M+I2]-", False),
        ("[M+O2]-", False),
        ("[M]-.", False),
        # Two radicals in one ion.
        ("[2M+H]+", False),
    ],
)
def test_the_ion_of_a_radical_and_of_a_molecule_through_a_channel(
    notation, radical_ion
):
    channel = parse_ionization(notation)
    ion = combine_formula_and_ionization("C10H17O5", channel)
    assert has_odd_electron(ion) is radical_ion
    # A molecule's is the other one, but for two of them.
    molecule = combine_formula_and_ionization("C10H16O5", channel)
    assert has_odd_electron(molecule) is (
        False if notation.startswith("[2M") else not radical_ion
    )
