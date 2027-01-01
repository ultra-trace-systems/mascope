"""
The TOF calibration audit: the node's handler on stored data, writing nothing.

The audit is only a yardstick if its refit is the node's fit. So the central
tests run the node's own ``TofCalibrationHandler`` and the audit on the same
file and ask for the same parameters, through each of the node's selection
paths: the exact subset search for five matches or fewer, and the one-pass
residual rule above that. The rest pins what the audit swaps out - every read
that would write, and the database - and the yardsticks it reports with.
"""

from unittest.mock import AsyncMock, patch

import numpy as np
import pytest
import tof_audit_support as support

import mascope_file.name as m_name
from mascope_backend.api.controllers.calibration.lib import (
    tof_calibration_audit as audit,
)
from mascope_backend.api.controllers.calibration.lib.calibration_mz_fit import (
    TofCalibrationHandler,
)
from mascope_backend.db import IonizationMechanism
from mascope_signal.peak import DEFAULT_SAMPLE_INTERVAL_NS
from mascope_tools.composition.utils import composition_mass, parse_composition


NODE = "mascope_backend.api.controllers.calibration.lib.calibration_mz_fit"


@pytest.fixture
def filestore(tmp_path, monkeypatch):
    """A filestore of its own, so no test reads or writes a real one."""
    monkeypatch.setattr(m_name.runtime.meta, "filestore", str(tmp_path))
    # The instrument type is remembered by name, and every test's file has
    # the same name
    monkeypatch.setattr(m_name, "_INSTRUMENT_TYPE", {})
    return tmp_path


async def _node_fit(filename, isotopes, params):
    """What the node's own handler fits the file to."""
    handler = TofCalibrationHandler(filename, params)
    with (
        patch.object(
            TofCalibrationHandler,
            "_resolve_calibration_isotopes",
            AsyncMock(return_value=isotopes.drop(columns="ion_label")),
        ),
        patch(
            f"{NODE}.read_instrument_functions",
            AsyncMock(return_value=({}, support.resolution)),
        ),
    ):
        await handler.fit()
    return handler


async def _audit_fit(filename, isotopes, params, model=0):
    stored = audit.read_stored_peaks(filename)
    return await audit.refit(stored, params, isotopes, support.resolution, model)


# --- The refit is the node's fit ---


#: The lines scattered about the true axis so that the search's axis holds
#: all five within 15 ppm and the fit to all five leaves NO3- outside it.
SCATTERED = {62: -12.0, 79: 8.0, 81: 8.0, 188: -8.0}


@pytest.mark.asyncio
async def test_a_refit_of_five_lines_is_the_node_fit(filestore):
    """Five lines the search holds, scattered so that the fit to all five
    leaves NO3- outside the tolerance: the exact subset search drops it."""
    filename = support.write_file(filestore, support.calibrant_peaks(off=SCATTERED))
    isotopes = support.isotopes()
    params = support.params()

    node = await _node_fit(filename, isotopes, params)
    refit = await _audit_fit(filename, isotopes, params)

    assert node.fit_result is not None
    assert refit.fit["par"] == node.fit_result["par"]
    # The subset search ran: the bad line is out of both
    assert len(refit.readings) == 5
    assert len(refit.retained) == 4
    assert not any(label.startswith("NO3-") for label in refit.retained)


@pytest.mark.asyncio
async def test_a_line_the_search_does_not_find_is_out_of_both(filestore):
    """Five lines, the trimer 40 ppm off the axis the others agree on: the
    search finds no peak of it, node and audit alike, and the fit lands on
    the axis the peaks were placed by."""
    filename = support.write_file(filestore, support.calibrant_peaks(off={188: 40.0}))
    isotopes = support.isotopes()
    params = support.params()

    node = await _node_fit(filename, isotopes, params)
    refit = await _audit_fit(filename, isotopes, params)

    assert refit.fit["par"] == node.fit_result["par"]
    assert len(refit.readings) == 4
    assert not any(label.startswith("H2N3O9-") for label in refit.readings.ion_label)
    good = refit.readings[refit.readings.ion_label.isin(refit.retained)]
    assert np.all(
        np.abs(audit.ppm_error(good.sample_peak_tof, good.mz, refit.fit)) < 1e-6
    )


@pytest.mark.asyncio
async def test_a_refit_of_more_than_five_lines_is_the_node_fit(filestore):
    """Seven lines the search holds, scattered: the one-pass 15 ppm rule
    drops NO3-."""
    formulas = support.CALIBRANTS + support.MORE_CALIBRANTS
    filename = support.write_file(
        filestore,
        support.calibrant_peaks(formulas, off={**SCATTERED, 62: -14.0, 195: -8.0}),
    )
    isotopes = support.isotopes(formulas)
    params = support.params()

    node = await _node_fit(filename, isotopes, params)
    refit = await _audit_fit(filename, isotopes, params)

    assert refit.fit["par"] == node.fit_result["par"]
    assert len(refit.readings) == 7
    assert len(refit.retained) == 6


@pytest.mark.asyncio
async def test_a_refit_of_a_bromide_file_is_the_node_fit(filestore):
    """MAS-1810's bromide file, whose faint Br2- and Br3- peaks the search
    weighs against their ions' other lines: the refit keeps Br- and BrH2O-,
    as the node does. Asked to search as node version 3, without weighing,
    it keeps the faint peaks that version took."""
    filename = support.write_file(
        filestore,
        support.bromide_peaks(support.FADED_BROMIDE),
        stored=support.TRUE_FIT,
    )
    isotopes = support.isotopes(support.BROMIDE)
    params = support.params()
    stored = audit.read_stored_peaks(filename)

    node = await _node_fit(filename, isotopes, params)
    refit = await audit.refit(stored, params, isotopes, support.resolution, None)
    version_3 = await audit.refit(
        stored, params, isotopes, support.resolution, None, mark_contradicted=False
    )

    def labels(retained):
        return sorted(label.split()[0] for label in retained)

    assert refit.fit == node.fit_result
    assert labels(refit.retained) == ["Br-", "Br-", "BrH2O-", "BrH2O-"]
    assert labels(version_3.retained) == ["Br-", "Br-", "Br2-", "Br3-"]


@pytest.mark.asyncio
async def test_a_calibrant_keeps_its_own_peak_beside_a_stronger_one(filestore):
    """A peak twenty times stronger 50 ppm from NO3-.HNO3: outside the 15
    ppm tolerance of the axis the lines agree on, so the line keeps its own
    peak, node and audit alike. Matched within the 100 ppm refine window,
    as the audit reproduces a version-2 fit, the stronger takes the match,
    and the fit then rejects it."""
    peaks = support.calibrant_peaks()
    peaks.append({"mz": 124.984 * (1 + 50e-6), "area": 2000.0})
    filename = support.write_file(filestore, peaks)
    isotopes = support.isotopes()
    params = support.params()

    node = await _node_fit(filename, isotopes, params)
    refit = await _audit_fit(filename, isotopes, params)
    windowed = await audit.refit(
        audit.read_stored_peaks(filename),
        params,
        isotopes,
        support.resolution,
        windowed=True,
    )

    assert refit.fit["par"] == node.fit_result["par"]
    assert len(refit.retained) == 5
    read = {
        label.split()[0]: mz
        for label, mz in zip(refit.readings.ion_label, refit.readings.sample_peak_tof)
    }
    # Its own peak, not the stronger one 2.7 samples further
    assert read["HN2O6-"] == pytest.approx(support.tof_of(124.984), abs=0.01)
    matched = windowed.readings.set_index(
        windowed.readings.ion_label.str.split().str[0]
    )
    assert matched.loc["HN2O6-", "sample_peak_mz"] == pytest.approx(
        124.984 * (1 + 50e-6), rel=1e-5
    )
    assert len(windowed.retained) == 4


@pytest.mark.asyncio
async def test_the_record_tolerance_changes_the_fit_in_both(filestore):
    """A line 20 ppm off is kept at a 30 ppm tolerance and dropped at 15,
    which is what makes the record's own tolerance matter for reproducing a
    fit the node retried at a wider one."""
    filename = support.write_file(filestore, support.calibrant_peaks(off={125: 20.0}))
    isotopes = support.isotopes()

    narrow = await _audit_fit(filename, isotopes, support.params())
    wide = await _audit_fit(filename, isotopes, support.params(mz_error_tolerance=30))
    node_wide = await _node_fit(
        filename, isotopes, support.params(mz_error_tolerance=30)
    )

    assert len(narrow.retained) == 4
    assert len(wide.retained) == 5
    assert wide.fit["par"] == node_wide.fit_result["par"]


# --- What the audit reads, and what it does not ---


@pytest.mark.asyncio
async def test_weak_and_satellite_peaks_are_not_matched(filestore):
    """A load leaves them out; so does the audit."""
    peaks = support.calibrant_peaks()
    peaks.append({"mz": 61.9884 * (1 + 30e-6), "area": 1e6, "satellite": True})
    peaks.append({"mz": 78.9189 * (1 + 30e-6), "area": 1e6, "weak": True})
    filename = support.write_file(filestore, peaks)

    stored = audit.read_stored_peaks(filename)

    assert stored.peaks.mz.size == len(peaks) - 2
    refit = await audit.refit(
        stored, support.params(), support.isotopes(), support.resolution
    )
    assert len(refit.retained) == 5


@pytest.mark.asyncio
async def test_peaks_of_the_other_polarity_are_not_matched(filestore):
    peaks = support.calibrant_peaks()
    peaks.append({"mz": 61.9884 * (1 + 30e-6), "area": 1e6, "polarity": "+"})
    filename = support.write_file(filestore, peaks)

    refit = await _audit_fit(filename, support.isotopes(), support.params())

    assert len(refit.retained) == 5


@pytest.mark.asyncio
async def test_a_candidate_with_no_stored_timeseries_is_ranked_by_its_sum(
    filestore,
):
    """The node would compute and store its timeseries; the audit ranks it by
    the stored sum, and counts it. Matched within the refine window, the
    stronger peak beside a calibrant takes the match, so its sum is what
    decides."""
    peaks = support.calibrant_peaks()
    decoy = 124.984 * (1 + 50e-6)
    peaks.append({"mz": decoy, "area": 1000.0, "computed": False})
    filename = support.write_file(filestore, peaks)
    stored = audit.read_stored_peaks(filename)

    refit = await audit.refit(
        stored, support.params(), support.isotopes(), support.resolution, windowed=True
    )

    matched = refit.readings.set_index(refit.readings.ion_label.str.split().str[0])
    assert matched.loc["HN2O6-", "sample_peak_mz"] == pytest.approx(decoy, rel=1e-5)
    assert len(stored.estimated) == 1


def _with_a_peak_below_nitrate() -> tuple[list[dict], float]:
    """The calibrant peaks and a peak five times NO3-'s, its 13C line 2 mDa
    below NO3-: no line of the collection."""
    nitrate = float(
        support.isotopes(["NO3"]).sort_values("relative_abundance").mz.iloc[-1]
    )
    return [
        *support.calibrant_peaks(),
        {"mz": nitrate - 1.003355 - 0.002, "area": 500.0},
    ], nitrate


@pytest.mark.asyncio
async def test_a_refit_reads_what_sits_beside_each_reading(filestore):
    """The peak below NO3- is its nearest neighbour, and its 13C line's
    shift a bound; the peak below 81Br- is the 79Br- line, of no carbon."""
    peaks, nitrate = _with_a_peak_below_nitrate()
    filename = support.write_file(filestore, peaks)

    refit = await _audit_fit(filename, support.isotopes(), support.params())

    rows = refit.readings.set_index(refit.readings.ion_label.str[:7])
    assert set(audit.NEIGHBOUR_COLUMNS) <= set(refit.readings.columns)
    no3 = rows.loc["NO3- 61"]
    fwhm = nitrate / 30000.0
    assert no3.neighbour_ratio == pytest.approx(5.0)
    assert no3.neighbour_fwhm == pytest.approx((1.003355 + 0.002) / fwhm, rel=1e-3)
    assert no3.c13_ratio == pytest.approx(5.0)
    assert no3.c13_fwhm == pytest.approx(0.002 / fwhm, rel=1e-2)
    assert bool(no3.c13_bound) is True
    assert no3.c13_shift_ppm < 0
    heavy = rows.loc["Br- 80."]
    assert bool(heavy.c13_bound) is False
    assert heavy.c13_shift_ppm == 0.0


@pytest.mark.asyncio
async def test_a_refit_that_does_not_fit_still_reads_beside_its_readings(filestore):
    """NO3- and NO3-.HNO3 are too few lines to fit: they are readings all
    the same, and what sits beside them is read."""
    peaks, _ = _with_a_peak_below_nitrate()
    filename = support.write_file(filestore, peaks)

    refit = await _audit_fit(
        filename, support.isotopes(["NO3", "HN2O6"]), support.params()
    )

    assert refit.fit is None
    no3, _ = refit.readings.sort_values("mz").itertuples()
    assert no3.c13_ratio == pytest.approx(5.0)


@pytest.mark.asyncio
async def test_a_refit_writes_nothing(filestore):
    """On a store a load would add sparsity to, with a candidate whose
    timeseries a fill would compute and store: both of them writes the node
    makes, and neither may happen on a site."""
    peaks = support.calibrant_peaks()
    peaks.append({"mz": 124.984 * (1 + 50e-6), "area": 1.0, "computed": False})
    filename = support.write_file(filestore, peaks, sparsity=False)
    before = support.snapshot(filestore)

    stored = audit.read_stored_peaks(filename)
    refit = await audit.refit(
        stored, support.params(), support.isotopes(), support.resolution
    )

    assert refit.fit is not None
    assert support.snapshot(filestore) == before


@pytest.mark.asyncio
async def test_the_total_ion_current_is_not_read(filestore):
    """On a Tofwerk file it reads every scan, for a share nothing here uses."""
    filename = support.write_file(filestore, support.calibrant_peaks())
    with patch(f"{NODE}.m_compute.get_tic_per_scan", side_effect=AssertionError):
        refit = await _audit_fit(filename, support.isotopes(), support.params())
    assert refit.fit is not None


@pytest.mark.asyncio
async def test_the_overlap_filter_uses_the_resolution_it_is_given(filestore):
    """Two peaks within one FWHM are both dropped, by the function passed in
    rather than one read from the database."""
    peaks = support.calibrant_peaks()
    # 20 ppm is inside one FWHM at the support's resolving power
    peaks.append({"mz": 61.9884 * (1 + 20e-6), "area": 1.0})
    filename = support.write_file(filestore, peaks)

    with patch(f"{NODE}.read_instrument_functions", side_effect=AssertionError):
        refit = await _audit_fit(filename, support.isotopes(), support.params())

    assert not any(label.startswith("NO3-") for label in refit.readings.ion_label)


@pytest.mark.asyncio
async def test_a_file_with_no_peaks_is_not_fitted(filestore):
    filename = support.write_file(filestore, support.calibrant_peaks())
    stored = audit.read_stored_peaks(filename)
    stored.peaks = stored.peaks.isel(mz=[])

    refit = await audit.refit(
        stored, support.params(), support.isotopes(), support.resolution
    )

    assert refit.fit is None
    assert refit.warning == "The sample file has no peaks."


@pytest.mark.asyncio
async def test_a_set_with_no_isotopes_is_not_fitted(filestore):
    filename = support.write_file(filestore, support.calibrant_peaks())

    refit = await _audit_fit(filename, support.isotopes().iloc[0:0], support.params())

    assert refit.fit is None
    assert "no isotopes" in refit.warning


@pytest.mark.asyncio
async def test_a_refit_fits_the_model_it_is_asked_for(filestore):
    """Mode 0 or mode 2 alone, by its number, or the node's own fit; no
    other mode."""
    filename = support.write_file(filestore, support.calibrant_peaks())
    isotopes = support.isotopes()
    params = support.params()

    refits = {
        model: await _audit_fit(filename, isotopes, params, model=model)
        for model in audit.MODELS
    }
    node = await _node_fit(filename, isotopes, params)

    assert audit.MODELS == (0, 2, None)
    assert refits[0].fit["mode"] == 0
    assert refits[2].fit["mode"] == 2
    assert len(refits[2].fit["par"]) == 3
    # The node's own: mode 0, as for every file
    assert refits[None].fit == node.fit_result == refits[0].fit

    with pytest.raises(ValueError, match="cannot be fitted"):
        await _audit_fit(filename, isotopes, params, model=1)


@pytest.mark.asyncio
async def test_a_refit_chooses_as_version_3_only_under_the_gain_rule(filestore):
    """Seven lines on a bent axis, which mode 2 predicts better than mode 0
    by far more than 0.5 ppm: the node's own fit keeps mode 0, and the refit
    under the gain rule keeps mode 2, as node versions 2 and 3 did."""
    formulas = support.CALIBRANTS + support.MORE_CALIBRANTS
    filename = support.write_file(
        filestore, support.bent_peaks(formulas, support.bent_axis(0.49997))
    )
    isotopes = support.isotopes(formulas)
    params = support.params()
    stored = audit.read_stored_peaks(filename)

    node = await _node_fit(filename, isotopes, params)
    own = await audit.refit(stored, params, isotopes, support.resolution, model=None)
    version_3 = await audit.refit(
        stored, params, isotopes, support.resolution, model=None, gain_rule=True
    )

    assert node.fit_result["mode"] == 0
    assert own.fit == node.fit_result
    assert version_3.fit["mode"] == 2
    assert version_3.retained == own.retained
    with pytest.raises(ValueError, match="asked for alone"):
        await audit.refit(
            stored, params, isotopes, support.resolution, model=0, gain_rule=True
        )


@pytest.mark.asyncio
async def test_matching_alone_finds_the_series_by_the_node_rule(filestore):
    """A series member is matched as the node matched calibrants up to
    version 2: the strongest peak in the refine window of where the file's
    axis puts it. The node's search would find no axis here, with one
    member of the two found."""
    peaks = support.calibrant_peaks()
    peaks.append({"mz": 96.9601, "area": 50.0})
    filename = support.write_file(filestore, peaks)
    stored = audit.read_stored_peaks(filename)
    series = audit.series_isotopes(
        {"sulfate": {"core": "HSO4", "unit": "H2SO4", "n": 1, "charge": "-"}}, "-"
    )

    found = await audit.match_only(stored, support.params(), series, support.resolution)

    assert [label.split()[0] for label in found.ion_label] == ["HO4S-"]


# --- Evaluating fits ---


def test_an_error_is_the_fit_m_z_against_the_exact_one():
    mz = 200.0
    tof = support.tof_of(mz * (1 + 5e-6))
    assert audit.ppm_error([tof], [mz], support.TRUE_FIT)[0] == pytest.approx(
        5.0, abs=1e-6
    )


def test_two_fits_differ_by_their_largest_distance_over_the_span():
    tofs = (support.tof_of(60.0), support.tof_of(250.0))
    assert audit.axis_difference_ppm(support.TRUE_FIT, support.TRUE_FIT, tofs) == 0.0
    assert audit.axis_difference_ppm(
        support.STORED_FIT, support.TRUE_FIT, tofs
    ) == pytest.approx(6.0, rel=1e-3)


# --- Sets and series ---


def test_a_set_of_formulas_is_the_isotopes_a_collection_would_hold():
    isotopes = support.isotopes(["Br"])
    kept = isotopes[isotopes.relative_abundance >= 0.15]
    assert sorted(round(mz, 3) for mz in kept.mz) == [78.919, 80.917]
    assert all(label.startswith("Br- ") for label in isotopes.ion_label)
    assert set(isotopes.resolution) == {"LOW"}


def test_a_formula_no_mechanism_ionises_is_refused():
    plus = IonizationMechanism(
        ionization_mechanism_id="h",
        ionization_mechanism="[M-H]-",
        ionization_mechanism_polarity="-",
    )
    with pytest.raises(ValueError, match="makes no ion"):
        audit.isotopes_of(["Br"], [plus])


def test_a_collection_isotope_is_named_by_its_ion():
    isotopes = support.isotopes(["NO3"]).drop(columns="ion_label")
    ion_id = isotopes.target_ion_id.iloc[0]
    named = audit.label_isotopes(isotopes, {ion_id: "NO3-"})
    assert named.ion_label.iloc[0] == "NO3- 61.9884"


def test_a_series_is_the_core_and_its_units():
    assert audit.series_formulas("HSO4", "H2SO4", 2) == [
        ("HO4S", 0),
        ("H3O8S2", 1),
        ("H5O12S3", 2),
    ]


def test_a_series_is_made_of_the_polarity_asked_for():
    series = audit.series_isotopes(audit.DEFAULT_CLUSTER_SERIES, "-")
    main = series.loc[
        series.groupby(["series", "series_n"]).relative_abundance.idxmax()
    ]
    nitrate = main[main.series == "NO3-.(HNO3)n"].sort_values("series_n")
    assert [round(mz, 3) for mz in nitrate.mz] == [
        61.988,
        124.984,
        187.980,
        250.975,
        313.971,
    ]
    assert audit.series_isotopes(audit.DEFAULT_CLUSTER_SERIES, "+").empty


# --- Families ---


def _mechanism(text):
    return IonizationMechanism(
        ionization_mechanism_id=text,
        ionization_mechanism=text,
        ionization_mechanism_polarity=text[-1] if text[-1] in "+-" else text[-2],
    )


def _member(neutral: str, mechanism: str) -> float:
    """The m/z of a CHO neutral's ion under a one-adduct mechanism."""
    (shift, *_) = audit.mechanism_shifts(_mechanism(mechanism))
    return composition_mass(parse_composition(neutral)) + shift


def test_a_family_offset_is_the_distance_to_the_nearest_member():
    family = audit.family_of(_mechanism("[M+NO3]-"), audit.cho_neutral_masses(3))
    # C5H8O4.NO3-: a member, read 10 ppm high
    member = _member("C5H8O4", "[M+NO3]-")
    mz, offsets, windows = family.offsets_ppm(np.array([member * (1 + 10e-6)]), 30.0)
    assert offsets == pytest.approx([10.0], abs=0.1)
    assert mz == pytest.approx([member * (1 + 10e-6)])
    # Its spacing, 36.4 mDa, is 188 ppm at 194 Th: the window is the 30 ppm
    assert windows == pytest.approx([30.0])


def test_a_peak_far_from_every_member_is_left_out():
    family = audit.family_of(_mechanism("[M+NO3]-"), audit.cho_neutral_masses(3))
    member = _member("C5H8O4", "[M+NO3]-")
    _, offsets, _ = family.offsets_ppm(np.array([member * (1 + 50e-6)]), 30.0)
    assert offsets.size == 0


def test_the_window_narrows_to_half_the_member_spacing():
    """At 800 Th members are 36.4 mDa, 45 ppm apart: the window is half that,
    and a peak 25 ppm off one member reads as the next one's, 20 ppm low."""
    family = audit.family_of(_mechanism("[M+NO3]-"), audit.cho_neutral_masses(3))
    member = family.lattice[np.searchsorted(family.lattice, 800.0)]
    spacing = 1e6 * 0.0363855 / member

    near = np.array([member * (1 + 10e-6)])
    _, offsets, windows = family.offsets_ppm(near, 30.0)
    assert offsets == pytest.approx([10.0], abs=0.1)
    assert windows == pytest.approx([spacing / 2], abs=0.01)
    assert spacing / 2 == pytest.approx(22.7, abs=0.1)

    _, offsets, _ = family.offsets_ppm(np.array([member * (1 + 25e-6)]), 30.0)
    assert offsets == pytest.approx([25.0 - spacing], abs=0.1)

    # A smaller share of the spacing leaves the 10 ppm peak out
    assert family.offsets_ppm(near, 30.0, spacing_share=0.2)[1].size == 0


def test_the_spacing_is_to_the_nearest_member_of_either_bromine_line():
    """The 79Br and 81Br lattices interleave: a member of one sits 17.7 mDa
    from a member of the other with two hydrogens fewer."""
    family = audit.family_of(_mechanism("[M+Br]-"), audit.cho_neutral_masses(3))
    near_500 = (family.lattice > 490) & (family.lattice < 510)
    assert family.spacing[near_500].min() == pytest.approx(0.0177, abs=1e-4)
    assert family.spacing.min() > 0


def test_a_member_spacing_is_to_its_nearer_neighbour():
    family = audit.Family(
        mechanism="x", lattice=np.array([100.0, 100.03, 100.1, 101.0])
    )
    assert family.spacing == pytest.approx([0.03, 0.03, 0.07, 0.9])


def test_a_family_offset_is_a_reading_only_where_it_is_peaked():
    peaked = audit.family_spread([-1.0, 0.0, 0.5, 1.0, 2.0] * 2, [20.0] * 10)
    assert peaked["peaked"]
    assert peaked["window_ppm"] == 20.0
    assert peaked["median"] == 0.5
    assert peaked["min_peaks"] == audit.DEFAULT_FAMILY_MIN_PEAKS
    # Spread evenly over +-20 ppm: an IQR of 20, the window's
    flat = audit.family_spread(np.linspace(-20, 20, 41), [20.0] * 41)
    assert flat["iqr"] == pytest.approx(20.0)
    assert not flat["peaked"]
    # The share decides, against the median window
    assert audit.family_spread(
        np.linspace(-20, 20, 41), [10.0] * 20 + [40.0] * 21, peaked_iqr=0.5
    )["peaked"]
    assert not audit.family_spread(
        np.linspace(-20, 20, 41), [40.0] * 41, peaked_iqr=0.4
    )["peaked"]
    # The median window, not the widest: against 100 ppm this would read
    assert not audit.family_spread(
        np.linspace(-20, 20, 41), [10.0] * 21 + [100.0] * 20, peaked_iqr=0.5
    )["peaked"]
    assert audit.family_spread([], []) is None


def test_a_family_offset_of_too_few_peaks_is_no_reading():
    """Two peaks 1.7 ppm apart have a small IQR by chance."""
    few = audit.family_spread([-16.85, -15.15], [30.0] * 2)
    assert few["iqr"] == pytest.approx(0.85)
    assert not few["peaked"]
    assert not audit.family_spread([0.0] * 9, [30.0] * 9)["peaked"]
    assert audit.family_spread([0.0] * 10, [30.0] * 10)["peaked"]
    # Non-finite offsets are not peaks
    assert not audit.family_spread([0.0] * 9 + [np.nan], [30.0] * 10)["peaked"]
    assert audit.family_spread([0.0] * 2, [30.0] * 2, min_peaks=2)["peaked"]


def test_both_bromine_lines_make_a_lattice():
    shifts = audit.mechanism_shifts(_mechanism("[M+Br]-"))
    assert [round(shift, 2) for shift in shifts] == [78.92, 80.92]


def test_a_shift_is_the_mechanism_adduct():
    assert audit.mechanism_shifts(_mechanism("[M+NO3]-")) == [
        pytest.approx(61.98837, abs=1e-5)
    ]
    assert audit.mechanism_shifts(_mechanism("[M-H]-")) == [
        pytest.approx(-1.00728, abs=1e-5)
    ]


@pytest.mark.parametrize(
    ("notation", "shift"),
    [
        ("[2M+H]+", 1.00728),
        ("[2M-H]-", -1.00728),
        ("[M+2H]2+", 2 * 1.00728),
        ("[M-2H]2-", -2 * 1.00728),
    ],
)
def test_a_mechanism_of_two_neutrals_or_two_charges_shifts_its_ion_s_mass(
    notation, shift
):
    # Its m/z is (n * M + shift) / |z|: the shift is in the ion's mass.
    assert audit.mechanism_shifts(_mechanism(notation)) == [
        pytest.approx(shift, abs=1e-5)
    ]


@pytest.mark.parametrize(
    ("notation", "multimer", "charge"),
    [("[2M+H]+", 2, 1), ("[M+2H]2+", 1, 2), ("[2M+2H]2+", 2, 2)],
)
def test_the_family_of_a_dimer_or_a_dication_holds_its_ions(notation, multimer, charge):
    neutrals = audit.cho_neutral_masses(3)
    family = audit.family_of(_mechanism(notation), neutrals)
    glucose = composition_mass(parse_composition("C6H12O6"))
    ion = (multimer * glucose + charge * (1.007276467)) / charge
    assert np.min(np.abs(family.lattice - ion)) < 1e-6


def test_a_neutral_loss_shifts_like_any_other_term():
    assert audit.mechanism_shifts(_mechanism("[M+H-H2O]+")) == [
        pytest.approx(1.00728 - 18.01056, abs=1e-5)
    ]


def test_the_lattice_is_spaced_by_o_against_ch4():
    """Up to three double bonds and rings, members of one nominal mass are
    36.4 mDa apart. Four allows three O-for-CH4 swaps and one C-for-H12 swap
    between two members, 15.3 mDa."""

    def closest_pair(masses):
        masses = masses[(masses > 290) & (masses < 310)]
        return np.min(np.diff(np.sort(masses)))

    assert closest_pair(
        audit.cho_neutral_masses(audit.DEFAULT_FAMILY_DBE_MAX)
    ) == pytest.approx(0.0364, abs=1e-4)
    assert closest_pair(audit.cho_neutral_masses(4)) == pytest.approx(0.0153, abs=1e-4)


# --- Bands and summaries ---


def test_bands_include_below_the_first_edge_and_above_the_last():
    edges = (40.0, 100.0, 500.0)
    assert audit.band_labels(edges) == ["<40", "40-100", "100-500", "500+"]
    assert audit.band_of(
        np.array([30.0, 40.0, 99.9, 100.0, 900.0]), edges
    ).tolist() == [
        0,
        1,
        1,
        2,
        3,
    ]


def test_a_spread_is_median_quartiles_rms_and_count():
    stats = audit.spread([1.0, 2.0, 3.0, 4.0, float("nan")])
    assert stats["median"] == 2.5
    assert stats["iqr"] == pytest.approx(1.5)
    assert stats["n"] == 4
    assert stats["rms"] == pytest.approx(np.sqrt(7.5))
    assert audit.spread([]) is None


def test_the_node_takes_calibrant_shares_of_the_total_ion_current(filestore):
    """What the audit leaves out: the file's mean TIC per scan, times the
    sample interval its peak areas were integrated over."""
    filename = support.write_file(filestore, support.calibrant_peaks())
    handler = TofCalibrationHandler(filename, support.params())
    with patch(
        f"{NODE}.m_compute.get_tic_per_scan",
        return_value=(np.arange(3), np.array([1.0, 2.0, 4.0])),
    ):
        assert handler._total_ion_current() == pytest.approx(
            7.0 / 3 * DEFAULT_SAMPLE_INTERVAL_NS
        )


@pytest.mark.parametrize("windowed, n_readings", [(False, 5), (True, 0)])
@pytest.mark.asyncio
async def test_only_a_windowed_refit_holds_its_lines_to_the_match_score(
    filestore, windowed, n_readings
):
    """The file's axis reads every line 80 ppm high, so each scores at most
    0.2. The node up to its version 2, which a windowed refit reproduces,
    dropped them all at a floor of 0.5; from version 3 a TOF fit holds its
    lines to no match score, and neither does the refit."""
    filename = support.write_file(
        filestore, support.calibrant_peaks(), stored=support.axis_off(80.0)
    )

    refit = await audit.refit(
        audit.read_stored_peaks(filename),
        support.params(match_score_min=0.5),
        support.isotopes(),
        support.resolution,
        windowed=windowed,
    )

    assert len(refit.readings) == n_readings
