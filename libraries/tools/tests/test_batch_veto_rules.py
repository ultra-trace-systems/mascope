"""Tests for the batch's isotope vetoes and its 13C carbon count
(``mascope_tools.composition.batch_vetoes``): rule C, REQ, HIGH and the
label's refutations of a 14N line, as the reference engine defines them."""

import math

import pytest

from mascope_tools.composition.batch_vetoes import (
    C_AGREE,
    C_AMBIGUOUS,
    C_CONTRADICT,
    C_EXEMPT_14N,
    C_SCAN_EDGE,
    CLASS_ORBITRAP,
    CLASS_TOF,
    HIGH_CONSISTENT,
    HIGH_GUARDED,
    HIGH_OFFSETS,
    HIGH_TOO_HIGH,
    LABEL_ABSENT,
    LABEL_CONSISTENT,
    LABEL_EXCESS,
    LABEL_SHADOW,
    R13C,
    REQ_ABSENT,
    REQ_PRESENT,
    SHADOW_DMZ,
    UNTESTABLE,
    CarbonSpectrum,
    HighSpectrum,
    LineSpectrum,
    ShadowReading,
    c13_share,
    carbon_bias,
    carbon_range,
    cluster_neutral,
    cluster_ratio,
    element_fits,
    expected_m2,
    fact_bar,
    high_verdict,
    ion_counts,
    judge_carbon_count,
    line_efficiency,
    range_text,
    read_carbon_count,
    read_high_line,
    read_label_line,
    read_required_line,
    read_shadow,
    reference_ratios,
    required_lines,
    required_verdict,
    shadow_ion,
    veto_bar,
)
from mascope_tools.composition.envelope_tolerance import DEFAULT_TOLERANCE
from mascope_tools.composition.line_model import detect_threshold


R17O = 0.00038 / 0.99757
MZ = 300.0
WIDTH = ((MZ + 1.0) / MZ) ** 1.5


def c13_series(
    carbons=13,
    oxygens=4,
    n=8,
    snr13=10.0,
    asked=13,
    noise=0.0,
    area=True,
    occupied=False,
):
    """A monoisotopic line and its 13C line over ``n`` spectra, the 13C line
    at the share ``carbons`` make (and the 17O share), the line predicted at
    S/N ``snr13`` for an ion of ``asked`` carbons."""
    share = carbons * R13C + oxygens * R17O
    spectra = []
    for i in range(n):
        height = 1e5 * (1 + i)
        wobble = 1.0 + noise * (1 if i % 2 else -1)
        spectra.append(
            CarbonSpectrum(
                height=height,
                line_height=height * share * wobble,
                area=2 * height if area else None,
                line_area=2 * height * share * WIDTH * wobble if area else None,
                snr=snr13 / (asked * R13C) * 1.000001,
                occupied=occupied,
            )
        )
    return spectra


class TestRuleC:
    def test_a_c13_series_at_sn_10_over_8_spectra_reads_13_carbons(self):
        reading = read_carbon_count(c13_series(), "C13H17O4-", MZ)
        count = judge_carbon_count(reading)
        assert (reading.n_used, reading.n_area) == (8, 8)
        assert count.c_area == pytest.approx(13.0, abs=1e-6)
        assert count.c_height == pytest.approx(13.0, abs=1e-6)
        assert count.verdict == C_AGREE and not count.veto
        assert count.fact
        assert 13 in carbon_range(count.c_area, count.c_height)

    def test_a_c15_reading_of_the_c13_series_is_refused(self):
        # The veto's loose bar (max 1.5, 0.25 nC) lets 15 agree; the fact's
        # strict one (max 1, 0.10 nC) and the carbon range refuse it.
        spectra = c13_series(oxygens=2, asked=15)
        count = judge_carbon_count(read_carbon_count(spectra, "C15H21O2-", MZ))
        assert count.c_area == pytest.approx(13.0, abs=1e-6)
        assert count.verdict == C_AGREE
        assert not count.fact
        assert 15 not in carbon_range(count.c_area, count.c_height)
        assert count.to_json()["carbon_range"] == "12-14"

    def test_a_reading_far_off_both_counts_is_contradicted(self):
        spectra = c13_series(oxygens=2, asked=20)
        count = judge_carbon_count(read_carbon_count(spectra, "C20H31O2-", MZ))
        assert count.verdict == C_CONTRADICT and count.veto
        assert not count.fact

    def test_seven_spectra_or_a_dimmer_line_cannot_tell(self):
        few = judge_carbon_count(read_carbon_count(c13_series(n=7), "C13H17O4-", MZ))
        assert (few.verdict, few.reason) == (UNTESTABLE, "few_spectra")
        dim = read_carbon_count(c13_series(snr13=9.9), "C13H17O4-", MZ)
        assert dim.n_used == 0

    def test_a_spectrum_without_its_sn_is_used_only_where_asked(self):
        # Rule C uses no spectrum whose S/N it cannot read; the files' own
        # count (``line_tests.per_file_carbon``) reads the S/N condition
        # only where a file gives one. A dim spectrum is dropped either way.
        spectra = [
            CarbonSpectrum(s.height, s.line_height, s.area, s.line_area, None)
            for s in c13_series(n=3)
        ]
        dim = c13_series(n=1, snr13=9.9)
        assert read_carbon_count(spectra + dim, "C13H17O4-", MZ).n_used == 0
        found = read_carbon_count(spectra + dim, "C13H17O4-", MZ, unknown_snr=True)
        assert found.n_used == 3
        assert found.c_height_raw == pytest.approx(13.0, abs=1e-6)

    def test_a_spectrum_without_its_13c_line_reads_none_there(self):
        spectra = c13_series()
        spectra[0] = CarbonSpectrum(
            height=spectra[0].height, area=spectra[0].area, snr=spectra[0].snr
        )
        reading = read_carbon_count(spectra, "C13H17O4-", MZ)
        assert reading.c_height_raw < 13.0

    def test_the_17o_share_is_taken_off_and_the_area_widened(self):
        reading = read_carbon_count(c13_series(oxygens=4), "C13H17O4-", MZ)
        assert reading.c_area_raw == pytest.approx(13.0, abs=1e-6)
        no_oxygen = read_carbon_count(c13_series(oxygens=4), "C13H17-", MZ)
        assert no_oxygen.c_area_raw == pytest.approx(13 + 4 * R17O / R13C, abs=1e-6)

    def test_ambiguous_where_the_height_agrees_and_the_area_does_not(self):
        spectra = [
            CarbonSpectrum(
                height=s.height,
                line_height=s.line_height,
                area=s.area,
                line_area=s.line_area * 1.5,
                snr=s.snr,
            )
            for s in c13_series()
        ]
        count = judge_carbon_count(read_carbon_count(spectra, "C13H17O4-", MZ))
        assert count.verdict == C_AMBIGUOUS and not count.veto

    def test_too_many_carbons_on_an_occupied_slot_is_untestable(self):
        spectra = c13_series(carbons=20, oxygens=4, occupied=True)
        count = judge_carbon_count(read_carbon_count(spectra, "C13H17O4-", MZ))
        assert (count.verdict, count.reason) == (UNTESTABLE, "occupied")
        free = judge_carbon_count(
            read_carbon_count(c13_series(carbons=20), "C13H17O4-", MZ)
        )
        assert free.verdict == C_CONTRADICT

    def test_the_se_widens_the_veto_bar(self):
        reading = read_carbon_count(c13_series(noise=0.3), "C13H17O4-", MZ)
        assert reading.se_area > 0
        assert veto_bar(13, reading.se_area) == max(3.25, 3 * reading.se_area)
        assert veto_bar(13, None) == 3.25
        assert fact_bar(5) == 1.0 and fact_bar(30) == pytest.approx(3.0)

    def test_the_batch_bias_divides_both_counts(self):
        light = read_carbon_count(c13_series(carbons=14.3), "C13H17O4-", MZ)
        hetero = read_carbon_count(c13_series(carbons=30), "C13H17BrO4-", MZ)
        bias = carbon_bias([light, light, hetero])
        assert bias[0] == pytest.approx(0.1, abs=1e-6)
        count = judge_carbon_count(light, bias)
        assert count.c_area == pytest.approx(13.0, abs=1e-6)
        assert count.c_height == pytest.approx(13.0, abs=1e-6)
        assert carbon_bias([hetero]) == (0.0, 0.0)

    def test_the_bias_counts_heteroatoms_on_the_neutral(self):
        # A bromide adduct of a CHO neutral sets the bias; the ion's Br is the
        # reagent's. A brominated neutral does not.
        adduct = read_carbon_count(
            c13_series(carbons=14.3), "C13H18BrO4-", MZ, "C13H18O4"
        )
        assert adduct.hetero == 0
        assert carbon_bias([adduct])[0] == pytest.approx(0.1, abs=1e-6)
        own = read_carbon_count(
            c13_series(carbons=14.3), "C13H17BrO4-", MZ, "C13H18BrO4"
        )
        assert own.hetero == 1
        assert read_carbon_count(c13_series(), "C13H18BrO4-", MZ).hetero == 1

    def test_the_scan_edge_the_14n_sibling_and_other_lines_are_not_read(self):
        reading = read_carbon_count(c13_series(), "C13H17O4-", MZ)
        assert judge_carbon_count(reading, scan_edge=True).verdict == C_SCAN_EDGE
        assert judge_carbon_count(reading, exempt=True).verdict == C_EXEMPT_14N
        siloxane = read_carbon_count(c13_series(asked=2), "C2H7O3Si4+", MZ)
        assert siloxane.c13_share < 0.5
        assert judge_carbon_count(siloxane).reason == "other_lines"

    def test_no_area_reads_no_count(self):
        reading = read_carbon_count(c13_series(area=False), "C13H17O4-", MZ)
        assert reading.c_area_raw is None
        assert judge_carbon_count(reading).reason == "no_area"

    def test_a_carbon_free_ion_has_no_reading(self):
        assert read_carbon_count(c13_series(), "HNO3Br-", MZ) is None

    @pytest.mark.parametrize(
        "counts, text",
        [([13], "13"), ([11, 12, 13], "11-13"), ([8, 9, 10, 12], "8-10,12")],
    )
    def test_a_range_reads_as_the_reference_prints_it(self, counts, text):
        assert range_text(counts) == text

    def test_13c_share_counts_the_other_plus_one_lines(self):
        assert c13_share({"C": 10}) == 1.0
        assert c13_share({"C": 1, "Si": 4}) < 0.1
        assert c13_share({}) == 0.0


def req_spectra(ratio, present, n=6, snr=1000.0, line_x=1.0, fwhm=None, nearby=()):
    return [
        LineSpectrum(
            parent=1e5,
            parent_snr=snr,
            line=1e5 * ratio * line_x if i in present else None,
            fwhm=fwhm,
            nearby=nearby,
        )
        for i in range(n)
    ]


class TestREQ:
    def test_a_missing_81br_line_along_a_br_reading_is_absent(self):
        (line,) = required_lines("C6H4BrO2-", 250000.0)
        assert line.label == "81Br"
        read = read_required_line(line, req_spectra(line.ratio, present=()))
        assert (read.verdict, read.detectable, read.present) == (REQ_ABSENT, 6, 0)
        assert required_verdict([read]) == REQ_ABSENT

    def test_a_line_present_in_more_than_a_fifth_is_present(self):
        (line,) = required_lines("C6H4BrO2-", 250000.0)
        one = read_required_line(line, req_spectra(line.ratio, present=(0,)))
        assert one.verdict == REQ_ABSENT
        two = read_required_line(line, req_spectra(line.ratio, present=(0, 1)))
        assert two.verdict == REQ_PRESENT
        assert required_verdict([two, one]) == REQ_ABSENT
        assert required_verdict([two]) == REQ_PRESENT

    def test_too_few_detectable_spectra_cannot_tell(self):
        (line,) = required_lines("C6H4ClO2-", 250000.0)
        threshold = detect_threshold(DEFAULT_TOLERANCE)
        dim = read_required_line(
            line, req_spectra(line.ratio, (), snr=0.9 * threshold / line.ratio)
        )
        assert (dim.verdict, dim.detectable) == (UNTESTABLE, 0)
        assert required_verdict([dim]) == UNTESTABLE

    def test_the_efficiency_lowers_what_is_detectable(self):
        (line,) = required_lines("C6H4ClO2-", 250000.0)
        threshold = detect_threshold(DEFAULT_TOLERANCE)
        spectra = req_spectra(line.ratio, (), snr=1.5 * threshold / line.ratio)
        assert read_required_line(line, spectra).verdict == REQ_ABSENT
        assert read_required_line(line, spectra, 0.5).verdict == UNTESTABLE

    def test_a_tof_reads_halogens_over_ten_spectra_at_their_height(self):
        (line,) = required_lines("C6H4BrO2-", None, CLASS_TOF)
        nine = read_required_line(
            line, req_spectra(line.ratio, (), n=9), klass=CLASS_TOF
        )
        assert nine.verdict == UNTESTABLE
        short = req_spectra(line.ratio, range(10), n=10, line_x=0.5)
        assert read_required_line(line, short, klass=CLASS_TOF).verdict == REQ_ABSENT
        full = req_spectra(line.ratio, range(3), n=10)
        assert read_required_line(line, full, klass=CLASS_TOF).verdict == REQ_PRESENT
        assert required_lines("C2H6O4S-", None, CLASS_TOF) == ()

    def test_a_tof_line_blended_into_a_taller_neighbour_tests_nothing(self):
        (line,) = required_lines("C6H4BrO2-", None, CLASS_TOF)
        pred = 1e5 * line.ratio
        fwhm = 0.03
        # A taller line half a FWHM off the 81Br line in ten of twenty spectra.
        taller = req_spectra(line.ratio, (), n=20, fwhm=fwhm)
        taller[:10] = req_spectra(
            line.ratio, (), n=10, fwhm=fwhm, nearby=((0.5 * fwhm, 1.2 * pred),)
        )
        read = read_required_line(line, taller, klass=CLASS_TOF)
        assert (read.blended, read.detectable, read.present) == (10, 20, 0)
        assert read.share == 0.0
        assert read.verdict == REQ_ABSENT  # ten tested, as many as blended
        eleven = read_required_line(line, taller[:9] + taller[10:], klass=CLASS_TOF)
        assert eleven.verdict == REQ_ABSENT
        more = req_spectra(
            line.ratio, (), n=11, fwhm=fwhm, nearby=((0.5 * fwhm, 1.2 * pred),)
        )
        crowded = read_required_line(line, more + taller[10:], klass=CLASS_TOF)
        assert (crowded.blended, crowded.verdict) == (11, UNTESTABLE)
        # Out of reach, or shorter than the prediction: no blend.
        far = req_spectra(
            line.ratio, (), n=10, fwhm=fwhm, nearby=((1.5 * fwhm, 2 * pred),)
        )
        assert read_required_line(line, far, klass=CLASS_TOF).blended == 0
        low = req_spectra(
            line.ratio, (), n=10, fwhm=fwhm, nearby=((0.9 * fwhm, 0.9 * pred),)
        )
        assert read_required_line(line, low, klass=CLASS_TOF).blended == 0
        # Small lines within half a FWHM that sum to 0.6 of it: a split line.
        split = ((-0.4 * fwhm, 0.3 * pred), (0.4 * fwhm, 0.3 * pred))
        parts = req_spectra(line.ratio, (), n=10, fwhm=fwhm, nearby=split)
        assert read_required_line(line, parts, klass=CLASS_TOF).blended == 10
        wide = ((-0.6 * fwhm, 0.3 * pred), (0.4 * fwhm, 0.3 * pred))
        apart = req_spectra(line.ratio, (), n=10, fwhm=fwhm, nearby=wide)
        assert read_required_line(line, apart, klass=CLASS_TOF).blended == 0
        # No width, no blend; and an Orbitrap reads none.
        blind = req_spectra(line.ratio, (), n=10, nearby=((0.0, 2 * pred),))
        assert read_required_line(line, blind, klass=CLASS_TOF).blended == 0
        (orbi,) = required_lines("C6H4BrO2-", 250000.0)
        assert read_required_line(orbi, taller).blended == 0

    def test_blended_samples_leave_the_share_and_the_bar(self):
        (line,) = required_lines("C6H4BrO2-", None, CLASS_TOF)
        pred = 1e5 * line.ratio
        fwhm = 0.03
        blended = req_spectra(line.ratio, (), n=8, fwhm=fwhm, nearby=((0.0, 2 * pred),))
        # Four seen of twelve tested: a third, over the bar; of all twenty
        # detectable, a fifth, under it.
        tested = req_spectra(line.ratio, range(4), n=12, fwhm=fwhm)
        read = read_required_line(line, blended + tested, klass=CLASS_TOF)
        assert (read.detectable, read.blended, read.present) == (20, 8, 4)
        assert read.share == pytest.approx(4 / 12)
        assert read.verdict == REQ_PRESENT
        # A width of nothing reaches nothing.
        flat = req_spectra(line.ratio, (), n=10, fwhm=0.0, nearby=((0.0, 2 * pred),))
        assert read_required_line(line, flat, klass=CLASS_TOF).blended == 0

    def test_a_seen_line_is_never_blended(self):
        (line,) = required_lines("C6H4BrO2-", None, CLASS_TOF)
        pred = 1e5 * line.ratio
        seen = req_spectra(
            line.ratio, range(10), n=10, fwhm=0.03, nearby=((0.0, 2 * pred),)
        )
        read = read_required_line(line, seen, klass=CLASS_TOF)
        assert (read.blended, read.present, read.verdict) == (0, 10, REQ_PRESENT)

    def test_which_lines_are_required(self):
        assert [line.label for line in required_lines("C8H24O4Si4+", 250000.0)] == [
            "29Si",
            "30Si",
        ]
        assert [line.label for line in required_lines("C2H6O4S-", 250000.0)] == ["34S"]
        # With a halogen, its lines alone: their M+2 hides a 34S line's height.
        assert [line.label for line in required_lines("C2H5ClO4S-", 250000.0)] == [
            "37Cl"
        ]
        assert required_lines("C6H10O5-", 250000.0) == ()

    def test_the_batch_reads_how_tall_it_shows_an_element(self):
        (line,) = required_lines("C6H4ClO2-", 250000.0)
        seen = req_spectra(line.ratio, range(6), line_x=0.6)
        cases = [("Cl", line.ratio, seen)] * 3
        assert line_efficiency(cases)["Cl"] == (pytest.approx(0.6), 3)
        assert "Cl" not in line_efficiency(cases[:2])
        floor = req_spectra(line.ratio, range(6), line_x=0.1)
        assert line_efficiency([("Cl", line.ratio, floor)] * 3)["Cl"][0] == 0.25
        rare = req_spectra(line.ratio, (0, 1))
        assert line_efficiency([("Cl", line.ratio, rare)] * 3) == {}


def high_spectra(label, ratio, n=8, present=None, occupied=False, shift_mda=0.0, mz=MZ):
    spacing = HIGH_OFFSETS[label]
    spectra = []
    for i in range(n):
        parent = 1e5 * (1 + i) ** 1.5
        here = present is None or i in present
        spectra.append(
            HighSpectrum(
                parent=parent,
                parent_mz=mz,
                parent_area=2 * parent,
                line=parent * ratio if here else None,
                line_mz=mz + spacing + shift_mda / 1e3 if here else None,
                line_area=2 * parent * ratio if here else None,
                occupied=occupied,
            )
        )
    return spectra


class TestHIGH:
    ION = "C10H15O4-"

    def high(self, label, ratio, **kwargs):
        counts = ion_counts(self.ION)
        klass = kwargs.pop("klass", CLASS_ORBITRAP)
        return read_high_line(
            label,
            high_spectra(label, ratio, **kwargs),
            expected_m2(counts),
            counts,
            klass=klass,
            sign=-1.0,
        )

    def test_a_co_varying_18o_line_three_times_the_m2_is_too_high(self):
        expected = expected_m2(ion_counts(self.ION))
        line = self.high("18O", max(0.25, 3.5 * expected))
        assert line.high and line.r == pytest.approx(1.0)
        assert high_verdict([line])[0] == HIGH_TOO_HIGH

    def test_an_expected_line_is_consistent(self):
        expected = expected_m2(ion_counts(self.ION))
        line = self.high("13C2", expected)
        assert not line.high and not line.guards
        verdict, named = high_verdict([line])
        assert (verdict, named.label) == (HIGH_CONSISTENT, "13C2")

    def test_seven_spectra_or_too_few_holding_it_are_no_line_too_high(self):
        assert not self.high("18O", 0.5, n=7).high
        assert not self.high("18O", 0.5, present=range(4)).high

    def test_a_line_in_under_six_tenths_of_the_spectra_is_not_too_high(self):
        # Eight spectra hold both, enough to read r, but 8 of 14 is short.
        assert self.high("18O", 0.5, n=14, present=range(9)).high
        assert not self.high("18O", 0.5, n=14, present=range(8)).high

    def test_the_slot_the_cap_and_the_alias_guard(self):
        slot = self.high("18O", 0.5, occupied=True)
        assert slot.guards == ("slot",) and not slot.high
        assert high_verdict([slot])[0] == HIGH_GUARDED
        cap = self.high("18O", 4.0)
        assert "cap" in cap.guards
        # 2.0044 Da is nearer the N2/CH2O alias than the 18O spacing.
        alias = self.high("18O", 0.5, shift_mda=0.2)
        assert "alias" in alias.guards
        tof = self.high("18O", 0.5, shift_mda=0.2, klass=CLASS_TOF)
        assert "alias" not in tof.guards

    def test_an_element_no_ion_of_that_mass_can_carry_guards(self):
        bromophenol = 185.94221 + 0.000549  # C6H4BrO2-, the electron added
        assert element_fits(bromophenol, "Br", 1, 5.0, -1.0)
        assert not element_fits(200.0, "Br", 1, 5.0, -1.0)
        assert not element_fits(50.0, "Br", 1, 5.0, -1.0)
        line = self.high("81Br", 1.0, mz=200.0)
        assert "fit" in line.guards and not line.high
        fits = self.high("81Br", 1.0, mz=bromophenol)
        assert "fit" not in fits.guards

    def test_the_expected_m2_counts_each_heavy_element(self):
        assert expected_m2({"Br": 1}) == pytest.approx(0.9728, rel=1e-3)
        assert expected_m2({"C": 2}) == pytest.approx(R13C**2, rel=1e-6)


K = 0.3  # a cluster ratio well above the reagent's impurity (0.0204)


class TestTheLabel:
    def test_a_14n_line_at_3x_the_cluster_ratio_is_in_excess(self):
        pairs = [(1e5 * K * 3, 1e5, K)] * 6
        line = read_label_line(pairs)
        assert line.state == LABEL_EXCESS and line.refuted
        assert line.excess == pytest.approx(3.0)
        assert (line.n_ratio, line.cluster_ratio) == (6, K)
        assert not line.alien  # its partner is in every spectrum

    def test_at_the_cluster_ratio_it_is_consistent(self):
        # 15x the impurity, where ambient 14N puts every cluster.
        line = read_label_line([(1e5 * K, 1e5, K)] * 6)
        assert line.state == LABEL_CONSISTENT and not line.refuted
        assert line.excess == pytest.approx(1.0)

    def test_the_ratio_is_read_spectrum_by_spectrum(self):
        ks = [0.1, 0.2, 0.4, 0.8, 1.6, 3.2]
        line = read_label_line([(1e5 * k, 1e5, k) for k in ks])
        assert line.excess == pytest.approx(1.0)
        assert line.state == LABEL_CONSISTENT

    def test_an_excess_line_whose_partner_is_rare_is_alien(self):
        pairs = [(1e5, 1e5, K)] * 3 + [(1e5, None, K)] * 2
        line = read_label_line(pairs)
        assert line.state == LABEL_EXCESS and line.alien

    def test_a_line_without_its_partner_is_absent_over_ten_spectra(self):
        pairs = [(3e3, None, K)] * 8 + [(3e3, 1e5, K)] * 2
        line = read_label_line(pairs)
        assert line.state == LABEL_ABSENT and line.alien
        short = read_label_line(pairs[:9])
        assert short.state == UNTESTABLE and short.alien

    def test_without_a_cluster_ratio_nothing_is_in_excess(self):
        assert read_label_line([(3e4, 1e5, None)] * 6).state == UNTESTABLE
        two = read_label_line([(3e4, 1e5, K)] * 2 + [(3e4, 1e5, None)] * 4)
        assert (two.n_ratio, two.state) == (2, UNTESTABLE)

    def test_a_shadow_outranks_every_state(self):
        holds = ShadowReading(60, 0.1, 0.05, 0.95, 1.0, 0.2)
        line = read_label_line([(3e4, 1e5, K)] * 6, holds)
        assert line.state == LABEL_SHADOW and line.alien
        loose = ShadowReading(60, 0.1, 0.05, 0.95, 1.0, 0.04)
        assert not loose.holds

    def test_the_shadow_test_reads_its_spectra(self):
        carbons = 11
        spectra = []
        for i in range(60):
            h12 = 1e6 * (1 + (i % 7))
            h13 = h12 * carbons * R13C
            spectra.append((0.1 * h13 * (1.0 + 0.01 * (i % 3)), h13, h12, None))
        shadow = read_shadow(spectra, carbons)
        assert shadow.n == 60 and shadow.holds
        assert shadow.c13 == pytest.approx(1.0)
        assert not read_shadow(spectra[:49], carbons).holds
        assert not read_shadow(spectra, carbons * 3).holds

    def test_the_cluster_ratio_is_the_references_median(self):
        a = reference_ratios(
            {"s0": (2.0, 10.0), "s1": (3.0, 10.0), "s2": (1.0, 10.0)}, 3
        )
        assert a == {"s0": 0.2, "s1": 0.3, "s2": 0.1}
        b = {"s0": 0.4, "s1": 0.1}
        c = {"s0": 0.3}
        assert cluster_ratio([a, b, c]) == pytest.approx(
            {"s0": 0.3, "s1": 0.2, "s2": 0.1}
        )
        assert cluster_ratio([]) == {}

    def test_a_reference_holds_both_lines_and_shows_its_impurity(self):
        three = {"s0": (1.0, 10.0), "s1": (1.0, 10.0), "s2": (1.0, 10.0)}
        assert reference_ratios(three, 3) is not None
        assert reference_ratios(three, 2) is None
        assert reference_ratios(three, None) is None
        two = {**three, "s2": (None, 10.0)}
        assert reference_ratios(two, 5) is None

    def test_only_cho_neutrals_set_the_cluster_ratio(self):
        assert cluster_neutral("C10H16O4")
        assert not cluster_neutral("C10H15NO5")
        assert not cluster_neutral("H2O")
        assert not cluster_neutral(None)

    def test_the_ion_a_14n_line_could_shadow(self):
        assert shadow_ion("C10H16NO7-") == "C11H17O7-"
        assert shadow_ion("C10H16N2O7-") is None
        assert shadow_ion("C10H16O4^NO3-") is None
        assert SHADOW_DMZ * 1e3 == pytest.approx(8.106, abs=1e-3)


def test_ion_counts_reads_natural_atoms():
    assert ion_counts("C10H16O4^NO3-") == {"C": 10, "H": 16, "O": 7, "^N": 1}
    assert ion_counts(None) == {}
    assert math.isclose(R13C, 0.0107 / 0.9893, rel_tol=1e-3)
