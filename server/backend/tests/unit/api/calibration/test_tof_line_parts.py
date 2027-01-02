"""
A TOF calibrant line the peak list holds as several peaks is read as one line,
and two ions side by side are still dropped (``tof_line_parts``, MAS-2007).

The rule on its own first, then the node through a whole fit, and the audit
that reproduces the fits made before it.
"""

from unittest.mock import AsyncMock, patch

import numpy as np
import pytest
import tof_audit_support as support

import mascope_file.name as m_name
from mascope_backend.api.controllers.calibration.lib import (
    tof_calibration_audit as audit,
)
from mascope_backend.api.controllers.calibration.lib import tof_line_parts
from mascope_backend.api.controllers.calibration.lib.calibration_mz_fit import (
    OrbiCalibrationHandler,
    TofCalibrationHandler,
)


NODE = "mascope_backend.api.controllers.calibration.lib.calibration_mz_fit"

#: Br3-'s two lines at the abundance floor or above, and Br2-'s three.
BR3 = (np.array([238.7535, 240.7515]), np.array([0.3801, 0.3698]))
BR2 = (np.array([157.8372, 159.8352, 161.8331]), np.array([0.2570, 0.4999, 0.2431]))

#: How far apart the parts of a split line sit, and a part's share, in ppm and
#: as the production files had them.
GAP = 43.0


def _split(line: float, area: float, low_share: float, gap: float = GAP) -> list[tuple]:
    """A line as two peaks whose area-weighted centre is the line itself."""
    return [
        (line, -(1 - low_share) * gap, low_share * area),
        (line, low_share * gap, (1 - low_share) * area),
    ]


def _joined(rows, *ions, **update) -> list[list[float]]:
    """The TOF indices of each line joined among peaks ``(line, ppm, area)``
    or ``(line, ppm, area, snr)``."""
    rows = sorted(rows, key=lambda row: row[0] * (1 + row[1] * 1e-6))
    mz = np.array([row[0] * (1 + row[1] * 1e-6) for row in rows])
    settings = {"window_ppm": 500.0, "tolerance_ppm": 5.0, "snr_threshold": 10.0}
    lines = tof_line_parts.joined_lines(
        mz=mz,
        tof=np.arange(mz.size, dtype=np.float64),
        area=np.array([row[2] for row in rows]),
        snr=np.array([row[3] if len(row) > 3 else 1000.0 for row in rows]),
        overlaps_with_next=np.diff(mz) / mz[:-1] * 1e6 <= 100.0,
        ions=ions,
        **{**settings, **update},
    )
    return [line.tof.tolist() for line in lines]


# --- The rule ---


@pytest.mark.parametrize(
    "formula, expected",
    [
        ("Br3-", True),
        ("Br-", True),
        ("I-", True),
        ("H2BrO-", False),
        ("HNO3Br-", False),
        ("", False),
        (None, False),
        (float("nan"), False),
    ],
)
def test_an_ion_of_one_element_is_told_from_its_formula(formula, expected):
    assert tof_line_parts.one_element(formula) is expected


def test_a_line_divided_differently_in_each_isotope_line_is_joined():
    """As the detector divides them: a third of one line in its lower part,
    four fifths of the other in its."""
    rows = [*_split(BR3[0][0], 380.1, 0.34), *_split(BR3[0][1], 369.8, 0.80)]

    assert _joined(rows, BR3) == [[0, 1], [2, 3]]


def test_a_split_line_beside_a_whole_one_is_joined():
    rows = [*_split(BR3[0][0], 380.1, 0.34), (BR3[0][1], 0.0, 369.8)]

    assert _joined(rows, BR3) == [[0, 1]]


def test_a_line_in_four_parts_is_joined():
    """Each part overlaps the next, and the outermost two sit further apart
    than the overlap filter looks."""
    four = [(BR3[0][0], ppm, 380.1 / 4) for ppm in (-60.0, -20.0, 20.0, 60.0)]
    rows = [*four, (BR3[0][1], 0.0, 369.8)]

    assert _joined(rows, BR3) == [[0, 1, 2, 3]]


def test_the_outermost_parts_bound_what_a_second_ion_could_move():
    """A twentieth of the line's area 120 ppm away moves its centre 6 ppm,
    though over the distance to any nearer part it would be 4 at most."""
    four = [(BR3[0][0], ppm, 380.1 / 0.95 / 4) for ppm in (-60.0, -20.0, 20.0, 60.0)]
    rows = [*four, (BR3[0][1], 0.0, 369.8)]

    assert _joined(rows, BR3) == []


def test_peaks_that_overlap_none_are_no_parts():
    assert _joined([(line, 0.0, 100.0) for line in BR3[0]], BR3) == []


def test_the_files_axis_may_be_off_as_far_as_the_search_looks():
    """The lines are held against each other, not against the file's axis."""

    def off(by):
        rows = [*_split(BR3[0][0], 380.1, 0.34), (BR3[0][1], 0.0, 369.8)]
        return [(line, ppm + by, area) for line, ppm, area in rows]

    assert _joined(off(450.0), BR3) == [[0, 1]]
    assert _joined(off(600.0), BR3) == []


@pytest.mark.parametrize("apart, joined", [(4.0, True), (6.0, False)])
def test_the_lines_sit_at_one_offset(apart, joined):
    rows = [*_split(BR3[0][0], 380.1, 0.34), (BR3[0][1], apart, 369.8)]

    assert _joined(rows, BR3) == ([[0, 1]] if joined else [])


@pytest.mark.parametrize("line", [0, 1])
@pytest.mark.parametrize("share, joined", [(0.11, True), (0.13, False)])
def test_what_is_over_the_pattern_may_not_move_the_centre_past_the_tolerance(
    line, share, joined
):
    """A second ion with this share of a line's area, 43 ppm from Br3-, moves
    the line's centre by 4.7 or 5.6 ppm, whichever of the two lines it is
    under. Centred, so that the offsets agree and the areas alone speak."""
    areas = [380.1, 369.8]
    areas[line] /= 1 - share
    rows = [*_split(BR3[0][0], areas[0], 0.5), *_split(BR3[0][1], areas[1], 0.5)]

    assert _joined(rows, BR3) == ([[0, 1], [2, 3]] if joined else [])


def test_the_distance_between_the_parts_counts():
    """The same excess is no harm between parts 20 ppm apart."""
    areas = [380.1 / (1 - 0.2), 369.8]

    def rows(gap):
        return [*_split(BR3[0][0], areas[0], 0.5, gap), (BR3[0][1], 0.0, areas[1])]

    assert _joined(rows(20.0), BR3) == [[0, 1]]
    assert _joined(rows(GAP), BR3) == []


def test_the_distance_in_the_other_line_counts_too():
    """The excess may be a second ion under the other line, whose parts are
    the further apart."""
    rows = [
        *_split(BR3[0][0], 380.1, 0.5, 20.0),
        *_split(BR3[0][1], 369.8 / (1 - 0.2), 0.5, GAP),
    ]

    assert _joined(rows, BR3) == []


def test_a_line_that_should_show_and_does_not_speaks_against_it():
    """Br2-'s upper line is 0.486 of the middle one, and not there. With the
    middle line in parts at S/N 11 each it would sit at 10.7, above the gate
    of 10. In parts at 10 each it would sit at 9.7, so its absence says
    nothing, and the lower line still decides."""

    def rows(snr):
        parts = [(*part, snr) for part in _split(BR2[0][1], 499.9, 0.5)]
        return [(BR2[0][0], 0.0, 257.0), *parts]

    assert _joined(rows(11.0), BR2) == []
    assert _joined(rows(10.0), BR2) == [[1, 2]]


def test_every_other_line_there_has_to_have_its_area():
    """One outer line of Br2- with the pattern's area does not make up for
    the other with twice it, which may be a second ion's."""
    rows = [(BR2[0][0], 0.0, 257.0), *_split(BR2[0][1], 499.9, 0.34)]

    assert _joined([*rows, (BR2[0][2], 0.0, 243.1)], BR2) == [[1, 2]]
    assert _joined([*rows, (BR2[0][2], 0.0, 486.2)], BR2) == []


@pytest.mark.parametrize("area", [0.0, np.nan])
def test_overlapping_peaks_without_an_area_are_no_line(area):
    """They have no centre, and nothing to hold against the pattern."""
    rows = [*_split(BR3[0][0], area, 0.34), (BR3[0][1], 0.0, 369.8)]

    assert _joined(rows, BR3) == []


def test_at_least_one_other_line_has_to_agree():
    """A weak split line whose other line would not show, and an ion offered
    with one line, are not told from two ions."""
    weak = [(*part, 4.5) for part in _split(BR3[0][0], 380.1, 0.5)]
    iodide = (np.array([126.9050]), np.array([1.0]))

    assert _joined(weak, BR3) == []
    assert _joined(_split(iodide[0][0], 100.0, 0.34), iodide) == []


def test_peaks_beside_no_ion_of_one_element_are_not_joined():
    rows = [*_split(BR3[0][0], 380.1, 0.34), *_split(BR3[0][1], 369.8, 0.80)]

    assert _joined(rows) == []


# --- The peaks with the line in place of its parts ---


def _line(tof, area) -> tof_line_parts.JoinedLine:
    return tof_line_parts.JoinedLine(tof=np.array(tof), area=np.array(area))


def test_the_line_takes_its_parts_place():
    """At their centre by the areas of the sum spectrum, with their summed
    intensity and the S/N of the strongest, and in the order of the m/z."""
    peaks = {
        "mz": np.array([100.0, 200.0, 200.1, 300.0]),
        "tof": np.array([10.0, 20.0, 24.0, 30.0]),
        "snr": np.array([50.0, 40.0, 90.0, 60.0]),
        "intensity": np.array([1.0, 2.0, 5.0, 3.0]),
    }

    together = tof_line_parts.put_together(peaks, [_line([20.0, 24.0], [1.0, 3.0])])

    np.testing.assert_allclose(together["mz"], [100.0, 200.075, 300.0])
    np.testing.assert_allclose(together["tof"], [10.0, 23.0, 30.0])
    np.testing.assert_allclose(together["snr"], [50.0, 90.0, 60.0])
    np.testing.assert_allclose(together["intensity"], [1.0, 7.0, 3.0])


def test_a_part_without_an_intensity_adds_nothing_to_the_line():
    peaks = {"mz": [200.0, 200.1], "tof": [20.0, 24.0], "intensity": [np.nan, 5.0]}

    together = tof_line_parts.put_together(peaks, [_line([20.0, 24.0], [1.0, 3.0])])

    assert together["intensity"].tolist() == [5.0]


def test_a_line_with_a_part_missing_is_left_out_whole():
    """A part read at its own place would be the reading this avoids."""
    peaks = {"mz": np.array([100.0, 200.0]), "tof": np.array([10.0, 20.0])}

    together = tof_line_parts.put_together(peaks, [_line([20.0, 24.0], [1.0, 3.0])])

    assert together["mz"].tolist() == [100.0]


# --- The node ---


@pytest.fixture
def filestore(tmp_path, monkeypatch):
    """A filestore of its own, so no test reads or writes a real one."""
    monkeypatch.setattr(m_name.runtime.meta, "filestore", str(tmp_path))
    monkeypatch.setattr(m_name, "_INSTRUMENT_TYPE", {})
    return tmp_path


#: A TOF's resolving power: one FWHM is 333 ppm, so two peaks overlap as far
#: apart as the filter looks, 100 ppm.
TOF_POWER = 3000.0


def _resolution(mz):
    return np.full_like(np.asarray(mz, dtype=np.float64), TOF_POWER)


def _lines_of(formulas, floor=0.15) -> list[tuple[str, float, float]]:
    """Each calibrant line offered: its ion, exact m/z and abundance."""
    isotopes = support.isotopes(formulas)
    isotopes = isotopes[isotopes.relative_abundance >= floor]
    return list(
        zip(
            isotopes.target_ion_formula,
            isotopes.mz.astype(float),
            isotopes.relative_abundance.astype(float),
        )
    )


def _peaks(formulas, split: dict | None = None) -> list[dict]:
    """A peak per calibrant line, its area its ion's pattern times 1000.

    :param split: The lower part's share of each line held as two peaks, by
        its exact m/z rounded to whole Th
    """
    peaks = []
    for _, mz, abundance in _lines_of(formulas):
        share = (split or {}).get(round(mz))
        rows = (
            [(mz, 0.0, 1000 * abundance)]
            if share is None
            else _split(mz, 1000 * abundance, share)
        )
        peaks += [
            {"mz": mz * (1 + ppm * 1e-6), "area": area, "snr": area}
            for mz, ppm, area in rows
        ]
    return peaks


async def _fit(filestore, peaks, formulas, stored=support.STORED_FIT, **params):
    """The node's own fit of a file with these peaks."""
    filename = support.write_file(filestore, peaks, stored=stored)
    handler = TofCalibrationHandler(filename, support.params(**params))
    isotopes = support.isotopes(formulas).drop(columns="ion_label")
    with (
        patch.object(
            TofCalibrationHandler,
            "_resolve_calibration_isotopes",
            AsyncMock(return_value=isotopes),
        ),
        patch(
            f"{NODE}.read_instrument_functions",
            AsyncMock(return_value=({}, _resolution)),
        ),
    ):
        await handler.fit()
    return handler


def _kept(handler) -> list[int]:
    """The lines the fit kept, by their m/z in whole Th."""
    points = handler.fitted_on["points"]
    return [round(p["target_mz"]) for p in points if p["retained"]]


def _point(handler, mz: int) -> dict:
    (point,) = [p for p in handler.fitted_on["points"] if round(p["target_mz"]) == mz]
    return point


#: Br3- as most of the production files hold it.
SPLIT_BR3 = {239: 0.34, 241: 0.80}


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", [support.STORED_FIT, support.axis_off(200.0)])
async def test_the_fit_keeps_br3_at_the_centre_of_its_parts(filestore, stored):
    """Both lines are kept, each on the axis the whole lines make, whether
    the file's own axis is near or 200 ppm off."""
    handler = await _fit(
        filestore, _peaks(support.BROMIDE, SPLIT_BR3), support.BROMIDE, stored
    )

    assert _kept(handler) == [79, 81, 97, 99, 158, 160, 162, 239, 241]
    np.testing.assert_allclose(
        handler.fit_result["par"], support.TRUE_FIT["par"], rtol=1e-6
    )
    for mz in SPLIT_BR3:
        assert _point(handler, mz)["residual_ppm"] == pytest.approx(0.0, abs=0.1)
    assert handler.fitted_on["span"][1] == pytest.approx(240.7515, abs=1e-3)


@pytest.mark.asyncio
async def test_the_record_says_how_many_parts_a_line_had(filestore):
    """The point has the line's summed intensity, the S/N of its strongest
    part, and no part of itself for a neighbour. A whole line's point has no
    such key, so its record is what it was."""
    handler = await _fit(filestore, _peaks(support.BROMIDE, SPLIT_BR3), support.BROMIDE)

    points = handler.fitted_on["points"]
    assert {round(p["target_mz"]): p["parts"] for p in points if "parts" in p} == {
        239: 2,
        241: 2,
    }
    (line,) = [mz for _, mz, _ in _lines_of(["Br3"]) if round(mz) == 239]
    abundance = dict((round(mz), a) for _, mz, a in _lines_of(["Br3"]))[239]
    point = _point(handler, 239)
    assert point["snr"] == pytest.approx(0.66 * 1000 * abundance, rel=1e-6)
    (stats,) = [s for s in handler.stats if round(s.get("mz", 0)) == 239]
    assert stats["sample_peak_intensity"] == pytest.approx(1000 * abundance, rel=1e-6)
    # The nearest other peak is the next isotope line, 2 Th up
    assert point["neighbour"]["offset_mz"] == pytest.approx(2.0, abs=0.01)
    assert point["neighbour"]["ratio"] == pytest.approx(0.97, abs=0.01)
    assert point["observed_mz"] == pytest.approx(line, rel=10e-6)


@pytest.mark.asyncio
async def test_a_peak_further_off_than_the_overlap_reach_is_no_part(filestore):
    """150 ppm above Br3-'s 238.75 line, inside one FWHM: the overlap filter
    looks no further than 100 ppm, and neither does the line."""
    peaks = _peaks(support.BROMIDE, SPLIT_BR3)
    (line,) = [mz for _, mz, _ in _lines_of(["Br3"]) if round(mz) == 239]
    peaks.append({"mz": line * (1 + 150e-6), "area": 300.0, "snr": 300.0})

    handler = await _fit(filestore, peaks, support.BROMIDE)

    assert _point(handler, 239)["parts"] == 2
    assert _point(handler, 239)["residual_ppm"] == pytest.approx(0.0, abs=0.1)


@pytest.mark.asyncio
async def test_a_peak_under_the_gate_is_no_part(filestore):
    """A flank peak at S/N 5 beside a whole Br3- line was never a candidate,
    and the line is read as it was, though the other line is joined."""
    peaks = _peaks(support.BROMIDE, {241: 0.80})
    (line,) = [mz for _, mz, _ in _lines_of(["Br3"]) if round(mz) == 239]
    peaks.append({"mz": line * (1 - GAP * 1e-6), "area": 5.0, "snr": 5.0})

    handler = await _fit(filestore, peaks, support.BROMIDE)

    assert "parts" not in _point(handler, 239)
    assert _point(handler, 241)["parts"] == 2


@pytest.mark.asyncio
async def test_a_handler_forgets_the_lines_of_its_last_peaks(filestore):
    """Given two overlapping peaks and no calibrants, it drops both and holds
    no line."""
    handler = await _fit(filestore, _peaks(support.BROMIDE, SPLIT_BR3), support.BROMIDE)
    assert len(handler.joined_lines) == 2

    with patch(
        f"{NODE}.read_instrument_functions",
        AsyncMock(return_value=({}, _resolution)),
    ):
        kept = await handler._filter_overlapping_peaks(np.array([100.0, 100.002]))

    assert kept.size == 0
    assert handler.joined_lines == []


#: A bromide set with an adduct that shows bromine's two lines: nitric acid's.
WITH_ADDUCT = [*support.BROMIDE, "HNO3Br"]


@pytest.mark.asyncio
async def test_two_ions_with_one_isotope_pattern_are_both_dropped(filestore):
    """Another bromide adduct 43 ppm from [HNO3+Br]-, on both its lines at
    the same distance and ratio: put together they show bromine's pattern at
    one offset, as the parts of one line would. The ion holds other atoms,
    so the pattern does not tell, and both are dropped."""
    adduct = {142: 0.66, 144: 0.66}

    handler = await _fit(filestore, _peaks(WITH_ADDUCT, adduct), WITH_ADDUCT)

    assert _kept(handler) == [79, 81, 97, 99, 158, 160, 162, 239, 241]
    missing = [round(line["target_mz"]) for line in handler.fitted_on["missing"]]
    assert missing == [142, 144]


@pytest.mark.asyncio
async def test_an_ion_beside_one_line_of_br3_is_dropped_with_it(filestore):
    """An ion a third of Br3-'s 238.75 line, 43 ppm above it. The 240.75 line
    has none beside it and is kept, as it was."""
    peaks = _peaks(support.BROMIDE)
    (line,) = [mz for _, mz, _ in _lines_of(["Br3"]) if round(mz) == 239]
    peaks.append({"mz": line * (1 + GAP * 1e-6), "area": 127.0, "snr": 127.0})

    handler = await _fit(filestore, peaks, support.BROMIDE)

    assert _kept(handler) == [79, 81, 97, 99, 158, 160, 162, 241]
    assert all("parts" not in point for point in handler.fitted_on["points"])


@pytest.mark.asyncio
async def test_a_split_line_of_a_single_line_ion_is_dropped(filestore):
    """NO3- is offered with one line, so nothing says its two peaks are it."""
    handler = await _fit(
        filestore, _peaks(support.CALIBRANTS, {62: 0.34}), support.CALIBRANTS
    )

    assert _kept(handler) == [79, 81, 125, 188]


@pytest.mark.asyncio
async def test_the_tolerance_is_the_tight_share_of_the_fits_own(filestore):
    """An eighth too much area on one Br3- line could move its centre 5.4
    ppm: past the third of the default 15 ppm, within that of 18."""
    peaks = _peaks(support.BROMIDE, {239: 0.5, 241: 0.5})
    for peak in peaks:
        if round(peak["mz"]) == 239:
            peak["area"] /= 1 - 0.125

    default = await _fit(filestore, peaks, support.BROMIDE)
    wider = await _fit(filestore, peaks, support.BROMIDE, mz_error_tolerance=18)

    assert _kept(default) == [79, 81, 97, 99, 158, 160, 162]
    assert _kept(wider) == [79, 81, 97, 99, 158, 160, 162, 239, 241]


@pytest.mark.asyncio
async def test_a_weak_line_is_held_to_the_fits_own_gate(filestore):
    """Br2-'s middle line in two parts at S/N 10.2, one outer line whole at
    10.5, the other missing: at 9.9 it would be under the default gate of 10,
    and above one of 5."""
    peaks = [p for p in _peaks(support.BROMIDE) if not 157 < p["mz"] < 163]
    outer, middle, _ = (mz for _, mz, _ in _lines_of(["Br2"]))
    parts = _split(middle, 499.9, 0.5)
    peaks += [{"mz": outer, "area": 257.0, "snr": 10.5}] + [
        {"mz": line * (1 + ppm * 1e-6), "area": area, "snr": 10.2}
        for line, ppm, area in parts
    ]

    default = await _fit(filestore, peaks, support.BROMIDE)
    lower = await _fit(filestore, peaks, support.BROMIDE, snr_threshold=5.0)

    assert 160 in _kept(default)
    assert 160 not in _kept(lower)


@pytest.mark.asyncio
async def test_an_orbitrap_drops_both_peaks_whatever_the_calibrants():
    """The filter is shared, and only the TOF node joins."""
    line = float(BR3[0][0])
    peaks = np.array([line, line * (1 + GAP * 1e-6), float(BR3[0][1])])
    handler = OrbiCalibrationHandler("f.raw", support.params())
    with patch(
        f"{NODE}.read_instrument_functions",
        AsyncMock(return_value=({}, _resolution)),
    ):
        kept = await handler._filter_overlapping_peaks(
            peaks, None, support.isotopes(support.BROMIDE)
        )

    assert kept.tolist() == [float(BR3[0][1])]


# --- The audit ---


@pytest.mark.asyncio
async def test_the_audit_joins_as_the_node_does_or_drops_as_it_did(filestore):
    """Read only, the audit lands on the node's fit. Asked to drop the parts,
    it makes the fit of node version 4, and of version 2 and older where it
    matches within the refine window."""
    node = await _fit(filestore, _peaks(support.BROMIDE, SPLIT_BR3), support.BROMIDE)
    stored = audit.read_stored_peaks(node.filename)

    async def kept(**kwargs):
        refit = await audit.refit(
            stored,
            support.params(),
            support.isotopes(support.BROMIDE),
            _resolution,
            model=None,
            **kwargs,
        )
        return refit, sorted(round(float(x.split()[-1])) for x in refit.retained)

    refit, lines = await kept()
    assert lines == _kept(node)
    assert refit.fit["par"] == pytest.approx(node.fit_result["par"], rel=1e-9)

    without_br3 = [79, 81, 97, 99, 158, 160, 162]
    assert (await kept(join_parts=False))[1] == without_br3
    assert (await kept(windowed=True))[1] == without_br3
