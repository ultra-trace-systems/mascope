"""
What sits beside a TOF calibrant's peak (``calibrant_neighbours``), on
synthetic peaks: the nearest other peak in FWHM and intensity, and the 13C
line of the peak 1.003355 Th below and the centroid shift it would cause.
And the lines a fit is held to that its record lists no point for
(``lines_missing``).
"""

import numpy as np
import pandas as pd
import pytest

from mascope_backend.api.controllers.calibration.lib import calibrant_neighbours
from mascope_backend.api.controllers.calibration.lib.calibrant_neighbours import (
    C13_SPACING,
    PolarityPeaks,
    carbon_count,
    point_readings,
)
from mascope_backend.api.controllers.calibration.lib.calibration_mz_fit import (
    lines_missing,
)


#: A TOF's resolving power: one FWHM is m / 3000.
POWER = 3000.0

#: A calibrant at 148.144 Th, as C6H18N3O+ on a propylamine TOF.
CALIBRANT = 148.144


def resolution(mz):
    return np.full_like(np.asarray(mz, dtype=np.float64), POWER)


def fwhm(mz: float = CALIBRANT) -> float:
    return mz / POWER


def test_a_neighbour_half_a_fwhm_off_at_a_third_reads_so():
    peaks = PolarityPeaks(
        [CALIBRANT - 3.0, CALIBRANT, CALIBRANT + 0.5 * fwhm()], [10.0, 300.0, 100.0]
    )

    neighbour = point_readings(CALIBRANT, "C6H18N3O+", peaks, resolution)["neighbour"]

    assert neighbour["distance_fwhm"] == pytest.approx(0.5)
    assert neighbour["ratio"] == pytest.approx(0.33, abs=0.005)
    assert neighbour["offset_mz"] == pytest.approx(0.5 * fwhm())
    assert neighbour["mz"] == pytest.approx(CALIBRANT + 0.5 * fwhm())


def test_the_nearest_neighbour_below_reads_a_negative_offset():
    peaks = PolarityPeaks(
        [CALIBRANT - 0.2 * fwhm(), CALIBRANT, CALIBRANT + 0.7 * fwhm()],
        [50.0, 100.0, 900.0],
    )

    neighbour = point_readings(CALIBRANT, "C6H18N3O+", peaks, resolution)["neighbour"]

    assert neighbour["distance_fwhm"] == pytest.approx(0.2)
    assert neighbour["offset_mz"] == pytest.approx(-0.2 * fwhm())
    assert neighbour["ratio"] == pytest.approx(0.5)


#: The peak below: C7H19N2O+, whose 13C line falls 8 mDa above the calibrant.
BELOW = CALIBRANT - C13_SPACING - 0.008


def _expected_shift(n_carbon: int, ratio: float = 5.0) -> float:
    share = ratio * 0.0107 * n_carbon
    return 1e6 * (-0.008) * share / (1 + share) / CALIBRANT


def test_a_collection_line_below_takes_its_carbon_count():
    """Seven carbons, five times the calibrant: the shift the formula
    gives, and no bound."""
    peaks = PolarityPeaks(
        [BELOW, CALIBRANT], [500.0, 100.0], carbons=[(BELOW, "C7H19N2O+")]
    )

    below = point_readings(CALIBRANT, "C6H18N3O+", peaks, resolution)["c13_below"]

    assert below["mz"] == pytest.approx(BELOW)
    assert below["offset_mz"] == pytest.approx(-0.008)
    assert below["distance_fwhm"] == pytest.approx(0.008 / fwhm())
    assert below["ratio"] == pytest.approx(5.0)
    assert (below["n_carbon"], below["bound"]) == (7, False)
    assert below["shift_ppm"] == pytest.approx(_expected_shift(7))
    # About 0.16 FWHM and some 15 ppm: the propylamine TOF's 148 Th point
    assert below["distance_fwhm"] == pytest.approx(0.16, abs=0.01)


def test_the_same_peak_outside_the_collection_is_a_bound():
    peaks = PolarityPeaks([BELOW, CALIBRANT], [500.0, 100.0])

    below = point_readings(CALIBRANT, "C6H18N3O+", peaks, resolution)["c13_below"]

    assert below["bound"] is True
    assert below["n_carbon"] == int(BELOW // 14) == 10
    assert below["shift_ppm"] == pytest.approx(_expected_shift(10))
    assert abs(below["shift_ppm"]) > abs(_expected_shift(7))


def test_a_peak_exactly_1_003355_below_moves_nothing():
    """Its 13C line falls on the calibrant's peak: no centroid shift."""
    below_mz = CALIBRANT - C13_SPACING
    peaks = PolarityPeaks(
        [below_mz, CALIBRANT], [500.0, 100.0], carbons=[(below_mz, "C7H19N2O+")]
    )

    below = point_readings(CALIBRANT, "C6H18N3O+", peaks, resolution)["c13_below"]

    assert below["distance_fwhm"] == pytest.approx(0.0, abs=1e-9)
    assert below["shift_ppm"] == pytest.approx(0.0, abs=1e-9)


def test_a_doubly_charged_calibrant_looks_half_a_dalton_below():
    calibrant = 300.0
    half = calibrant - C13_SPACING / 2
    whole = calibrant - C13_SPACING
    peaks = PolarityPeaks([whole, half, calibrant], [100.0, 100.0, 100.0])

    below = point_readings(calibrant, "C20H40N2O2++", peaks, resolution)["c13_below"]

    assert below["mz"] == pytest.approx(half)
    # The mass the bound counts carbons in is the ion's: twice its m/z
    assert below["n_carbon"] == int(half * 2 // 14)


def test_the_peak_below_is_the_nearest_to_the_place_not_to_the_calibrant():
    """A peak 0.3 Th below the calibrant is its neighbour, not the peak whose
    13C line could fall on it."""
    peaks = PolarityPeaks([BELOW, CALIBRANT - 0.3, CALIBRANT], [100.0, 100.0, 100.0])

    readings = point_readings(CALIBRANT, "C6H18N3O+", peaks, resolution)

    assert readings["neighbour"]["mz"] == pytest.approx(CALIBRANT - 0.3)
    assert readings["c13_below"]["mz"] == pytest.approx(BELOW)


def test_a_lone_peak_reads_nothing():
    peaks = PolarityPeaks([CALIBRANT], [100.0])

    assert point_readings(CALIBRANT, "C6H18N3O+", peaks, resolution) == {
        "neighbour": None,
        "c13_below": None,
    }


def test_a_calibrant_without_an_intensity_has_no_ratio_and_no_shift():
    peaks = PolarityPeaks([BELOW, CALIBRANT], [500.0, np.nan])

    readings = point_readings(CALIBRANT, "C6H18N3O+", peaks, resolution)

    assert readings["neighbour"]["ratio"] is None
    assert readings["c13_below"]["ratio"] is None
    assert readings["c13_below"]["shift_ppm"] is None
    # The distances do not need the intensity
    assert readings["c13_below"]["distance_fwhm"] == pytest.approx(0.008 / fwhm())


def test_the_peaks_are_read_in_any_order():
    peaks = PolarityPeaks(
        [CALIBRANT + 0.5 * fwhm(), CALIBRANT, BELOW],
        [100.0, 300.0, 500.0],
        carbons=[(BELOW, "C7H19N2O+")],
    )

    readings = point_readings(CALIBRANT, "C6H18N3O+", peaks, resolution)

    assert readings["neighbour"]["ratio"] == pytest.approx(1 / 3)
    assert readings["c13_below"]["n_carbon"] == 7


def test_a_carbon_count_is_known_only_for_the_peak_its_line_matched():
    """A line matched to another peak names none of this one's carbons."""
    peaks = PolarityPeaks(
        [BELOW, CALIBRANT],
        [500.0, 100.0],
        carbons=[(BELOW + 1e-4, "C7H19N2O+")],
    )

    below = point_readings(CALIBRANT, "C6H18N3O+", peaks, resolution)["c13_below"]

    assert below["bound"] is True


@pytest.mark.parametrize(
    ("formula", "count"),
    [
        ("C7H19N2O+", 7),
        ("NO3-", 0),
        ("C10H22N2O4++", 10),
        ("CBr-", 1),
        (None, None),
        ("", None),
    ],
)
def test_carbon_count(formula, count):
    assert carbon_count(formula) == count


def test_charge_of():
    assert calibrant_neighbours.charge_of("C10H22N2O4++") == 2
    assert calibrant_neighbours.charge_of("NO3-") == 1
    assert calibrant_neighbours.charge_of(None) == 1


# --- The lines a fit did not get ---


def _isotopes(rows) -> pd.DataFrame:
    return pd.DataFrame(
        rows,
        columns=["mz", "relative_abundance", "target_ion_formula", "optional_anchor"],
    )


def test_a_line_no_point_lists_is_missing_by_its_ion():
    isotopes = _isotopes(
        [
            (61.98837, 1.0, "NO3-", False),
            (62.99, 0.01, "NO3-", False),
            (187.9636, 1.0, "H2N3O9-", False),
        ]
    )

    assert lines_missing(isotopes, [61.98837], [], 0.15) == [
        {"ion": "H2N3O9-", "target_mz": 187.9636, "capped": False}
    ]


def test_a_line_the_cap_left_out_is_marked_so():
    isotopes = _isotopes([(61.98837, 1.0, "NO3-", False), (78.9183, 1.0, "Br-", False)])

    assert lines_missing(isotopes, [78.9183], [61.98837 + 1e-9], 0.15) == [
        {"ion": "NO3-", "target_mz": 61.98837, "capped": True}
    ]


def test_an_optional_anchors_line_is_never_missing():
    isotopes = _isotopes(
        [(61.98837, 1.0, "NO3-", False), (103.0037, 1.0, "C3H3O4-", True)]
    )

    assert lines_missing(isotopes, [61.98837], [], 0.15) == []


def test_a_line_two_ions_offer_is_missing_once_by_the_ion_a_point_would_name():
    # A+ sorts first, but B+ reads the line as its main line: a point of the
    # line would be B+'s (_one_reading_per_peak), so the missing line is too.
    isotopes = _isotopes(
        [
            (96.9601, 0.2, "A+", False),
            (96.9601 + 1e-9, 1.0, "B+", False),
        ]
    )

    (line,) = lines_missing(isotopes, [], [], 0.15)

    assert line["ion"] == "B+"
    assert line["target_mz"] == pytest.approx(96.9601)
    assert line["capped"] is False


def test_an_optional_anchor_can_name_a_line_a_required_ion_holds_the_fit_to():
    isotopes = _isotopes(
        [
            (96.9601, 0.5, "HO4S-", False),
            (96.9601, 1.0, "ZZZ-", True),
        ]
    )

    (line,) = lines_missing(isotopes, [], [], 0.15)

    assert line["ion"] == "ZZZ-"


def test_a_missing_line_takes_the_ion_one_reading_per_peak_keeps():
    from mascope_backend.api.controllers.calibration.lib.calibration_mz_fit import (
        TofCalibrationHandler,
    )

    # Equal abundance: the isotope formula decides, then the ion id, as for
    # a point; the ion formula alone would pick "A+".
    isotopes = pd.DataFrame(
        {
            "mz": [150.0, 150.0, 150.0],
            "relative_abundance": [0.8, 0.8, 0.8],
            "target_ion_formula": ["A+", "B+", "C+"],
            "target_isotope_formula": ["Y", "X", "X"],
            "target_ion_id": [1, 7, 3],
            "optional_anchor": [False, False, False],
        }
    )
    kept = TofCalibrationHandler._one_reading_per_peak(
        isotopes.assign(sample_peak_mz=150.001, match_mz_error=1.0)
    )

    (line,) = lines_missing(isotopes, [], [], 0.15)

    assert line["ion"] == kept["target_ion_formula"].item() == "C+"


def test_a_line_whose_ion_is_unknown_is_missing_without_one():
    isotopes = pd.DataFrame({"mz": [61.98837], "relative_abundance": [1.0]})

    assert lines_missing(isotopes, [], [], 0.15) == [
        {"ion": None, "target_mz": 61.98837, "capped": False}
    ]
