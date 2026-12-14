"""A candidate's isotope lines and labels, and its formula's readings.

Split out of :mod:`finder`: the isotopologue rows a committed candidate's
pattern adds (:func:`process_isotopes`), the ion labels with an isotope
written in, the ionization mechanisms of a search config, a formula's
unsaturation, and the order matches are sorted in.
"""

import re
import warnings
from functools import lru_cache

import pandas as pd
from pyteomics.mass import Composition

from mascope_tools.composition import utils
from mascope_tools.composition.arbitration import CANDIDATE_DENSITY
from mascope_tools.composition.config import UNSATURATION_COEFFICIENTS
from mascope_tools.composition.exceptions import CompositionFinderWarning
from mascope_tools.composition.heuristic_filter import SAME_ION_ALTERNATIVES
from mascope_tools.composition.models import Atom, IonizationMechanism
from mascope_tools.composition.reading_terms import KNOWN_DISPLACED, KNOWN_RIVALS
from mascope_tools.composition.rivals import SCORED_RIVALS


def _ion_charge(notation: str | None) -> int:
    """The size of the charge a candidate's mechanism gives its ion.

    :param notation: The candidate's mechanism.
    :return: ``|z|``; 1 for a notation that cannot be read, which is every
        mechanism the finder read before it searched charges above one.
    """
    if not notation:
        return 1
    try:
        return abs(utils.parse_ionization(notation).charge) or 1
    except Exception:  # noqa: BLE001 - an unreadable mechanism keeps the m/z gap
        return 1


def process_isotopes(
    main_candidate: dict, all_matched_isotopes: list, assigned_mzs: set
) -> tuple:
    """Process and add isotopic pattern results

    :param main_candidate: Most likely composition for the monoisotopic m/z and related data.
    :type main_candidate: dict
    :param all_matched_isotopes: List of matched isotopic patterns.
    :type all_matched_isotopes: list
    :param assigned_mzs: The m/z values that have already been assigned to a composition.
    :type assigned_mzs: set
    :return: A tuple containing:
        - List of results per peak including isotopic variants.
        - Updated set of assigned m/z values.
    :rtype: tuple
    """
    results_per_peak = []
    # Take the first matched isotopic pattern (best scoring)
    matched_isotopes = all_matched_isotopes[0]
    isotope_mzs = matched_isotopes["masses"]
    isotope_labels = matched_isotopes["labels"]
    isotope_pred_mzs = matched_isotopes["predicted_masses"]
    isotope_pred_ints = matched_isotopes["predicted_intensities"]
    isotope_mz_errors = matched_isotopes["mass_errors_ppm"]
    isotope_intensity_errors = matched_isotopes["intensity_errors"]
    if isotope_mzs[0] != 0:
        # Index 0 is the ion's own line, which is what the pattern's intensities
        # are relative to and, for a candidate the composition search proposed,
        # the peak it was enumerated for
        # (`line_model.anchor_on_monoisotopic`). Its label still comes
        # from its own configuration like every other row's, because a caller
        # may hand this function a pattern in any order; what index 0 means to
        # THIS function is the line the rest of the envelope hangs off, and a
        # pattern whose index 0 went unmatched has no envelope to write.
        base_mass = isotope_mzs[0]
        main_candidate["mz"] = base_mass
        main_candidate["observed_mass"] = base_mass
        main_candidate["predicted_mz"] = isotope_pred_mzs[0]
        main_candidate["predicted_intensity"] = isotope_pred_ints[0]
        main_candidate["isotope_label"] = isotope_labels[0]
        main_candidate["mz_error_ppm"] = isotope_mz_errors[0]
        main_candidate["intensity_error"] = isotope_intensity_errors[0]
        results_per_peak.append(main_candidate)
        assigned_mzs.add(base_mass)

        # A line's heavy atoms sit in the neutral, and the ion's mass gap is
        # the m/z gap times its charge: the 13C line of a 2+ ion is half a unit
        # up in m/z and a whole unit up in mass. Through a multimer the row's
        # neutral is one molecule of the ion and takes the gap whole, so the
        # line's neutral is the molecule holding its heavy atoms, as the 13C
        # line of [2M+H]+ is one 13C molecule beside a plain one.
        charge = _ion_charge(main_candidate.get("ionization_mechanism"))
        # Extract and process higher isotopes
        for idx in range(1, len(isotope_mzs)):
            iso_mz = isotope_mzs[idx]
            if iso_mz == 0:
                continue
            if iso_mz in assigned_mzs:
                continue
            iso_result = main_candidate.copy()
            # The same-ion family is a statement about how the ION was read, and
            # the M0 row is where that reading is committed; an isotopologue is
            # owned by it. Restating the family on every child would store the
            # same ambiguity once per isotopologue and invite an inspector to
            # resolve it in a place that cannot act on it.
            iso_result.pop(SAME_ION_ALTERNATIVES, None)
            # And for the same reason, the density: it counts what competed for
            # the peak the ION was elected on. An isotopologue was never searched -
            # it was predicted from the winner and matched - so the parent's
            # count is not a measurement of this line.
            iso_result.pop(CANDIDATE_DENSITY, None)
            iso_result.pop(SCORED_RIVALS, None)
            # A list reading's weighing is about the peak the ion took, as the
            # density is.
            iso_result.pop(KNOWN_DISPLACED, None)
            iso_result.pop(KNOWN_RIVALS, None)
            iso_result["mz"] = iso_mz
            iso_result["observed_mass"] = iso_mz
            iso_result["isotope_label"] = isotope_labels[idx]
            iso_result["predicted_mz"] = isotope_pred_mzs[idx]
            iso_result["predicted_intensity"] = isotope_pred_ints[idx]
            iso_result["mz_error_ppm"] = isotope_mz_errors[idx]
            iso_result["intensity_error"] = isotope_intensity_errors[idx]
            iso_result["neutral_mass"] = iso_result["neutral_mass"] + charge * (
                iso_mz - base_mass
            )
            results_per_peak.append(iso_result)
            assigned_mzs.add(iso_mz)

    return results_per_peak, assigned_mzs


def get_ionization_mech_string_list(ionizations: str) -> list[str]:
    """Get a list of ionizations from the params dictionary."""
    if ionizations:
        return [ionization for ionization in ionizations.split(",")]
    else:
        raise ValueError("No ionization mechanisms provided.")


def get_neutral_mass_and_ionization_mech(
    target_mass: float, ion: str
) -> tuple[float, IonizationMechanism | None]:
    if ion:
        ionization_mech = utils.parse_ionization(ion)
        return ionization_mech.neutral_mass(target_mass), ionization_mech
    return target_mass, None


def get_unsaturation(atoms: list[Atom], counts: list[int]) -> float:
    """Calculate the unsaturation (double bond equivalents) of a molecular formula.

    Warns if an atom's unsaturation coefficient is not supported.

    :param atoms: Iterable of Atom objects representing the elements in the formula.
    :type atoms: list[Atom]
    :param counts: List of counts for each atom in the formula.
    :type counts: list[int]
    :return: Unsaturation value (double bond equivalents).
    :rtype: float
    """
    unsaturation_value = 0
    for i, atom in enumerate(atoms):
        coefficient = UNSATURATION_COEFFICIENTS.get(atom.symbol, 0)
        if atom.symbol not in UNSATURATION_COEFFICIENTS:
            warnings.warn(
                f"Unsaturation coefficient for '{atom.symbol}' not supported, using {coefficient}.",
                CompositionFinderWarning,
            )
        unsaturation_value += coefficient * counts[i]
    return (unsaturation_value + 2) / 2.0


def _formula_sort_key(formula: str) -> tuple[int, int, str]:
    """
    Generate a sorting key for a chemical formula based on atomic composition.
    Priority:
        0: Only C and H
        1: Only C, H, and O
        2: Only C, H, O, and N
        3: All other C-containing
        4: Non-carbon containing
    """
    try:
        atoms = set(Composition(formula=utils.to_pyteomics(formula)))
        if "C" not in atoms:
            return (4, len(atoms), formula)
        if atoms <= {"C", "H"}:
            return (0, len(atoms), formula)
        if atoms <= {"C", "H", "O"}:
            return (1, len(atoms), formula)
        if atoms <= {"C", "H", "O", "N"}:
            return (2, len(atoms), formula)
        return (3, len(atoms), formula)
    except Exception:
        return (5, 0, formula)  # Place invalid formulas at the end


def sort_matches_by_formula(matches: pd.DataFrame) -> pd.DataFrame:
    """Sort a DataFrame of chemical formulae by atomic composition:
    1. C,H only
    2. C,H,O only
    3. C,H,O,N only
    4. Other C-containing
    5. Non-carbon containing
    Within each group, sort by number of atoms, then lexicographically.

    :param matches: Dataframe with matched peaks
    :type matches: pd.DataFrame
    :return: Sorted matches
    :rtype: pd.DataFrame
    """
    sort_keys = matches["formula"].apply(_formula_sort_key)
    return (
        matches.assign(_sort_key=sort_keys)
        .sort_values("_sort_key")
        .drop("_sort_key", axis=1)
        .reset_index(drop=True)
    )


@lru_cache(maxsize=256)
def _parsed_counts(bare_formula: str) -> tuple[tuple[str, int], ...]:
    """A formula's element counts, as pyteomics parses them: kept, since an
    ion's lines are named one after another from the one formula."""
    return tuple(Composition(formula=utils.to_pyteomics(bare_formula)).items())


def replace_atom_with_isotope(ion_formula: str, isotope_label: str) -> str:
    """Replace atoms in ion formula with their corresponding isotopic labels.

    Examples:
        >>> replace_atom_with_isotope("C6H12O6+", "13C2")
        '[13C]2C4H12O6+'
        >>> replace_atom_with_isotope("C10H15N-", "15N")
        '[15N]C10H15-'
        >>> replace_atom_with_isotope("C5H5+", "13C+2H")
        '[13C][2H]C4H4+'
        >>> replace_atom_with_isotope("C3H7O2-", "M0")
        'C3H7O2-'

    :param ion_formula: Formula of the ion, Hill order, with a charge at the end.
    :type ion_formula: str
    :param isotope_label: Label of the isotope to replace, e.g. "13C", "13C+2H", "13C3".
    :type isotope_label: str
    :return: Modified ion formula with isotopes.
    :rtype: str
    """
    if not isinstance(isotope_label, str) or isotope_label in {"M0", "---", ""}:
        return ion_formula

    # Split multiple isotopes if present, wrap each in square brackets
    # e.g. "13C+2H" -> ["[13C]", "[2H]"]
    isotope_labels = [f"[{iso_label}]" for iso_label in isotope_label.split("+")]

    # Separate the charge at the end of the formula, if any: its sign once
    # per charge.
    bare = ion_formula.rstrip("+-")
    ion_charge = ion_formula[len(bare) :]
    ion_formula = bare
    element_counts = dict(_parsed_counts(ion_formula))

    new_formula_parts = []
    for iso in isotope_labels:
        # Match isotope label with optional count, e.g. [13C2]
        element_match = re.match(r"\[(\d+)([A-Z][a-z]*)(\d*)\]", iso)
        if not element_match:
            raise ValueError(f"Invalid isotope label: {iso}.")

        isotope_mass = element_match.group(1)
        isotope_element = element_match.group(2)
        isotope_count_str = element_match.group(3)
        isotope_count = int(isotope_count_str) if isotope_count_str else 1

        # Check if the isotope's element exists in the formula
        if (
            isotope_element not in element_counts
            or element_counts[isotope_element] < isotope_count
        ):
            raise ValueError(
                f"Isotope element not found in the formula: {isotope_element}"
            )

        # Decrement the count of the target element
        element_counts[isotope_element] -= isotope_count

        # Add the isotope label to the formula parts
        new_formula_parts.append(
            f"[{isotope_mass}{isotope_element}]{isotope_count_str}"
        )

    # Rebuild the formula string, in the notation it arrived in: the counting
    # above went through pyteomics, which spells a labelled reagent's atom
    # 'N[15]' where every other layer writes '^N'.
    for element in element_counts.keys():
        count = element_counts[element]
        symbol = utils.from_pyteomics_symbol(element)
        if count == 0:
            continue  # Skip elements with a count of zero
        elif count == 1:
            new_formula_parts.append(symbol)
        else:
            new_formula_parts.append(f"{symbol}{count}")

    # Append the charge and join everything into the final string
    return "".join(new_formula_parts) + ion_charge


def update_ion_with_isotope_label(matches: pd.DataFrame) -> pd.DataFrame:
    """Update ion formulas in the matches DataFrame by replacing atoms with isotopic labels.

    :param matches: Matches DataFrame with 'ion' and 'isotope_label' columns.
    :type matches: pd.DataFrame
    :return: Updated matches DataFrame with modified 'ion' formulas.
    :rtype: DataFrame
    """
    matches = matches.copy()
    modified_ion_labels = []
    for ion, isotope_label in zip(matches["ion"], matches["isotope_label"]):
        try:
            updated_ion = replace_atom_with_isotope(ion, isotope_label)
        except ValueError:
            # If replacement fails, prepend empty brackets to indicate an issue
            updated_ion = f"[]{ion}"
        modified_ion_labels.append(updated_ion)

    matches["ion"] = modified_ion_labels
    return matches
