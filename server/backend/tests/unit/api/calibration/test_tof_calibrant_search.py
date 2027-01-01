"""
The TOF node's search for its calibrants: the axis most calibrant ions agree on.

First the search alone, on candidates built by hand (``tof_calibrant_search``);
then the node on a sample file on disk (``tof_audit_support``), where each of
the search's numbers - the window, the candidates per line, the slope prior,
the tight tolerance - decides one case.
"""

from unittest.mock import AsyncMock, patch

import numpy as np
import pandas as pd
import pytest
import tof_audit_support as support

import mascope_file.name as m_name
from mascope_backend.api.controllers.calibration.lib import (
    tof_calibrant_search as search,
)
from mascope_backend.api.controllers.calibration.lib import (
    tof_calibration_audit as audit,
)
from mascope_backend.api.controllers.calibration.lib.calibration_mz_fit import (
    TofCalibrationHandler,
    calibration_quality_issues,
    fit_quality,
)
from mascope_backend.api.models.calibration.config import calibration_config


NODE = "mascope_backend.api.controllers.calibration.lib.calibration_mz_fit"

P1, P2 = support.TRUE_FIT["par"]


def _tof(mz, ppm=0.0):
    """The TOF index the true axis gives an m/z read ``ppm`` off."""
    return P1 * np.sqrt(np.asarray(mz, dtype=np.float64) * (1 + ppm * 1e-6)) + P2


def _candidates(lines, ions, offsets, intensities=None, contradicted=()):
    """Candidates by hand: per line, one per offset (ppm off the line).

    :param contradicted: The (line, column) of each candidate marked as
        contradicted by another line of its ion.
    """
    width = max(len(row) for row in offsets)
    tof = np.full((len(lines), width), np.nan)
    intensity = np.full((len(lines), width), np.nan)
    peak = np.full((len(lines), width), -1)
    number = 0
    for row, (mz, line_offsets) in enumerate(zip(lines, offsets)):
        for column, ppm in enumerate(line_offsets):
            tof[row, column] = _tof(mz, ppm)
            intensity[row, column] = (
                100.0 if intensities is None else intensities[row][column]
            )
            peak[row, column] = number
            number += 1
    marked = np.zeros(tof.shape, dtype=bool)
    for row, column in contradicted:
        marked[row, column] = True
    return search.Candidates(
        exact_mz=np.asarray(lines, dtype=np.float64),
        ion=np.asarray(ions),
        tof=tof,
        intensity=intensity,
        peak=peak,
        contradicted=marked,
    )


def _search(candidates, **update):
    kwargs = {
        "reference_p1": P1,
        "tolerance_ppm": 15.0,
        "tight_ppm": 5.0,
        "p1_prior": calibration_config.TOF_SEARCH_P1_PRIOR,
    }
    return search.search(candidates, **{**kwargs, **update})


LINES = [61.9884, 78.9189, 80.9168, 124.984, 187.9797]
IONS = [0, 1, 1, 2, 3]


# --- The search alone ---


def test_the_axis_is_the_one_every_ion_agrees_on():
    """Each line has its own peak and a neighbour on either side, 150 to 400
    ppm off and no two lines' alike: the axis through the lines' own peaks
    holds all four ions, and is the true one."""
    offsets = [
        [-300.0, 0.0, 250.0],
        [-200.0, 0.0, 350.0],
        [-350.0, 0.0, 150.0],
        [-250.0, 0.0, 300.0],
        [-150.0, 0.0, 400.0],
    ]
    candidates = _candidates(LINES, IONS, offsets)

    found = _search(candidates)

    assert (found.n_ions, found.n_lines) == (4, 5)
    assert found.p1 == pytest.approx(P1, rel=1e-12)
    assert found.p2 == pytest.approx(P2, rel=1e-12)
    np.testing.assert_array_equal(found.peak, candidates.peak[:, 1])


def test_one_ion_or_none_makes_no_axis():
    """Two lines of one ion: no pair of two ions, no hypothesis."""
    one_ion = _candidates(LINES[1:3], [1, 1], [[0.0], [0.0]])

    assert _search(one_ion) is None


def test_a_slope_past_the_prior_is_no_hypothesis():
    """The file's own slope 0.5 % off the true one is inside the prior of
    1 %, 2 % off is outside it."""
    candidates = _candidates(LINES, IONS, [[0.0]] * len(LINES))

    assert _search(candidates, reference_p1=P1 * 1.005) is not None
    assert _search(candidates, reference_p1=P1 * 1.02) is None


def test_ions_count_before_intensity():
    """Four ions on the true axis, faint; three on another 400 ppm off,
    each a hundred times brighter: the four win."""
    offsets = [[0.0, 400.0]] * 4 + [[0.0]]
    intensities = [[1.0, 100.0]] * 4 + [[1.0]]
    candidates = _candidates(LINES, IONS, offsets, intensities)

    found = _search(candidates)

    assert found.n_ions == 4
    np.testing.assert_array_equal(found.peak, candidates.peak[:, 0])


def test_lines_of_one_ion_count_once():
    """Two ions offer two lines each, as Br- does at 79 and 81 Th. The true
    axis, faint, holds three ions on one line each; another 400 ppm off, a
    hundred times brighter, holds both lines of the two ions: four lines but
    two ions. The three ions win; counted by lines, the four would."""
    ions = [0, 1, 1, 2, 2]
    offsets = [[0.0], [0.0, 400.0], [400.0], [0.0, 400.0], [400.0]]
    intensities = [[1.0], [1.0, 100.0], [100.0], [1.0, 100.0], [100.0]]
    candidates = _candidates(LINES, ions, offsets, intensities)

    found = _search(candidates)

    assert (found.n_ions, found.n_lines) == (3, 3)
    assert found.p1 == pytest.approx(P1, rel=1e-12)
    true_peaks = candidates.peak[[0, 1, 3], 0]
    np.testing.assert_array_equal(
        found.peak, [true_peaks[0], true_peaks[1], -1, true_peaks[2], -1]
    )


def test_ions_held_tight_count_before_intensity():
    """The true axis holds four ions, all on it; another 400 ppm off holds
    four too, but scattered by 10 ppm, and a hundred times brighter. At the
    residual tolerance the two tie; within 5 ppm only the true one holds
    them, and it wins. With the tight tolerance as wide as the other, the
    brighter one would."""
    scatter = [10.0, -10.0, -10.0, 10.0, -10.0]
    offsets = [[0.0, 400.0 + ppm] for ppm in scatter]
    intensities = [[1.0, 100.0]] * len(LINES)
    candidates = _candidates(LINES, IONS, offsets, intensities)

    tight = _search(candidates)
    loose = _search(candidates, tight_ppm=15.0)

    np.testing.assert_array_equal(tight.peak, candidates.peak[:, 0])
    np.testing.assert_array_equal(loose.peak, candidates.peak[:, 1])


def test_equal_axes_are_told_apart_by_intensity():
    """Two axes 400 ppm apart, each holding every ion within 1 ppm: the
    brighter wins, whichever it is."""
    offsets = [[0.0, 400.0]] * len(LINES)
    for bright, column in (([100.0, 1.0], 0), ([1.0, 100.0], 1)):
        candidates = _candidates(LINES, IONS, offsets, [bright] * len(LINES))
        found = _search(candidates)
        np.testing.assert_array_equal(found.peak, candidates.peak[:, column])


def test_a_line_takes_its_most_intense_candidate_within_the_tolerance():
    """Two peaks of the trimer within 15 ppm of the axis, the fainter on it:
    the trimer takes the brighter."""
    offsets = [[0.0]] * 4 + [[0.0, 8.0]]
    intensities = [[100.0]] * 4 + [[10.0, 50.0]]
    candidates = _candidates(LINES, IONS, offsets, intensities)

    found = _search(candidates)

    assert found.peak[-1] == candidates.peak[-1, 1]


def test_a_brighter_peak_past_the_tolerance_is_not_taken():
    """NO3-.HNO3, between the other lines, has its own peak on the axis and
    one a hundred times brighter 40 ppm off, which no axis holding the others
    reaches: it keeps its own."""
    offsets = [[0.0]] * 3 + [[0.0, 40.0]] + [[0.0]]
    intensities = [[100.0]] * 3 + [[10.0, 1000.0]] + [[100.0]]
    candidates = _candidates(LINES, IONS, offsets, intensities)

    found = _search(candidates)

    assert found.peak[3] == candidates.peak[3, 0]
    assert found.n_lines == 5


def test_the_axis_is_refitted_to_the_lines_it_found():
    """The lines scatter by up to 12 ppm about the true axis. No axis
    through two of them holds all five within 15 ppm, but one refitted by
    least squares to the four lines it holds does."""
    scatter = [-12.0, 8.0, 8.0, 0.0, -8.0]
    candidates = _candidates(LINES, IONS, [[ppm] for ppm in scatter])

    found = _search(candidates)

    assert (found.n_ions, found.n_lines) == (4, 5)


def test_a_peak_before_the_offset_is_no_reading():
    """Mode 0 squares the flight time, so an index below the offset p2 maps
    to a mass too, mirrored; it is not a reading of the line."""
    candidates = _candidates(LINES, IONS, [[0.0]] * len(LINES))
    mirrored = 2 * P2 - candidates.tof[0, 0]
    candidates.tof[0, 0] = mirrored

    found = _search(candidates)

    assert found.peak[0] == -1
    assert found.n_lines == 4


def test_axes_tied_on_ions_and_intensity_take_the_smaller_residual():
    """Two axes 400 ppm apart, each holding every ion within 5 ppm, the
    lines of equal intensity: the one its lines sit closer to wins, though
    the other is met first."""
    scatter = [3.0, -3.0, -3.0, 3.0, -3.0]
    offsets = [[400.0 + ppm, 0.0] for ppm in scatter]
    candidates = _candidates(LINES, IONS, offsets)

    found = _search(candidates)

    np.testing.assert_array_equal(found.peak, candidates.peak[:, 1])


def test_the_hypotheses_are_scored_in_chunks_alike():
    """Scored a few at a time or all at once, the winner is the same."""
    offsets = [
        [-300.0, 0.0, 250.0],
        [-200.0, 0.0, 350.0],
        [-350.0, 0.0, 150.0],
        [-250.0, 0.0, 300.0],
        [-150.0, 0.0, 400.0],
    ]
    candidates = _candidates(LINES, IONS, offsets)
    whole = _search(candidates)

    with patch.object(search, "_CHUNK", 7):
        chunked = _search(candidates)

    np.testing.assert_array_equal(chunked.peak, whole.peak)
    assert (chunked.p1, chunked.p2) == (whole.p1, whole.p2)


# --- A candidate its ion's other lines contradict ---

#: Br2-'s three lines and their relative abundances; one more line, NO3-'s,
#: of an ion of its own.
BR2 = [157.837225, 159.835177, 161.833129]
BR2_ABUNDANCE = [0.256946, 0.499905, 0.243149]


def _contradicted(candidate_mz, candidate_snr, peak_mz, **update):
    """Which candidates of Br2-'s three lines and NO3-'s one are
    contradicted, at the node's tolerance and S/N gate.

    :param candidate_mz: Per line, each candidate's m/z (NaN for none).
    :param candidate_snr: Per line, each candidate's S/N.
    :param peak_mz: Every peak the search was given.
    """
    kwargs = {"tolerance_ppm": 15.0, "snr_threshold": 10.0}
    return search.contradicted(
        exact_mz=np.array(BR2 + [61.9884]),
        ion=np.array([0, 0, 0, 1]),
        abundance=np.array(BR2_ABUNDANCE + [1.0]),
        candidate_mz=np.asarray(candidate_mz, dtype=np.float64),
        candidate_snr=np.asarray(candidate_snr, dtype=np.float64),
        peak_mz=np.asarray(peak_mz, dtype=np.float64),
        **{**kwargs, **update},
    )


def _at(line: float, ppm: float) -> float:
    return line * (1 + ppm * 1e-6)


def test_a_candidate_whose_other_line_is_missing_is_contradicted():
    """Br2-'s 159.835 line at S/N 169, 495 ppm off, as in MAS-1810's file:
    its 157.837 line, half as abundant, should show at S/N 87 at the same
    offset, and no peak is there; the 161.833 line has no peak at all. The
    candidate is contradicted, and so is the 157.837 line's candidate at 206
    ppm, S/N 16, whose 159.835 line should show at S/N 31."""
    candidate_mz = [
        [_at(BR2[0], 206.4)],
        [_at(BR2[1], 495.2)],
        [np.nan],
        [_at(61.9884, 0.0)],
    ]
    snr = [[16.0], [169.0], [np.nan], [500.0]]
    peaks = [row[0] for row in candidate_mz if np.isfinite(row[0])]

    marked = _contradicted(candidate_mz, snr, peaks)

    np.testing.assert_array_equal(marked[:, 0], [True, True, False, False])


def test_an_other_line_within_the_tolerance_of_the_same_offset_clears_it():
    """Br2-'s middle line 300 ppm off, the outer two 14 ppm further, within
    the 15 ppm tolerance of its offset: none is contradicted. Moved to 16 ppm
    further, each outer line is contradicted by the middle one, and the
    middle one by both."""
    for apart, expected in ((14.0, False), (16.0, True)):
        candidate_mz = [
            [_at(BR2[0], 300.0 + apart)],
            [_at(BR2[1], 300.0)],
            [_at(BR2[2], 300.0 + apart)],
            [np.nan],
        ]
        peaks = [row[0] for row in candidate_mz[:3]]

        marked = _contradicted(candidate_mz, [[200.0]] * 3 + [[np.nan]], peaks)

        np.testing.assert_array_equal(marked[:3, 0], [expected] * 3)


def test_the_other_line_is_read_among_every_peak_the_search_was_given():
    """The 157.837 and 161.833 lines' peaks are no candidates of theirs, but
    the search was given them: the 159.835 line's candidate is clear."""
    candidate_mz = [[np.nan], [_at(BR2[1], 100.0)], [np.nan], [np.nan]]
    peaks = [_at(BR2[1], 100.0), _at(BR2[0], 100.0), _at(BR2[2], 100.0)]

    marked = _contradicted(candidate_mz, [[np.nan], [300.0], [np.nan], [np.nan]], peaks)
    assert not marked[1, 0]

    marked = _contradicted(
        candidate_mz, [[np.nan], [300.0], [np.nan], [np.nan]], peaks[:1]
    )
    assert marked[1, 0]


def test_an_other_line_below_the_s_n_gate_contradicts_nothing():
    """A 159.835 candidate alone: at S/N 19 its 157.837 line would show at
    S/N 9.8, below the gate of 10, and its 161.833 line at 9.2, so neither is
    looked for. At S/N 20 the 157.837 line would show at 10.3, and its
    absence contradicts the candidate."""
    candidate_mz = [[np.nan], [_at(BR2[1], 50.0)], [np.nan], [np.nan]]
    for snr, expected in ((19.0, False), (20.0, True)):
        marked = _contradicted(
            candidate_mz,
            [[np.nan], [snr], [np.nan], [np.nan]],
            [_at(BR2[1], 50.0)],
        )
        assert marked[1, 0] is np.bool_(expected), snr


def test_the_tolerance_and_the_gate_are_the_ones_given():
    """The outer lines 16 ppm from the middle one's offset are within a 20
    ppm tolerance; a candidate at S/N 20 contradicts nothing at a gate of
    11."""
    candidate_mz = [
        [_at(BR2[0], 316.0)],
        [_at(BR2[1], 300.0)],
        [_at(BR2[2], 316.0)],
        [np.nan],
    ]
    peaks = [row[0] for row in candidate_mz[:3]]
    snr = [[200.0]] * 3 + [[np.nan]]

    assert not _contradicted(candidate_mz, snr, peaks, tolerance_ppm=20.0).any()

    alone = [[np.nan], [_at(BR2[1], 50.0)], [np.nan], [np.nan]]
    alone_snr = [[np.nan], [20.0], [np.nan], [np.nan]]
    peak = [_at(BR2[1], 50.0)]
    assert _contradicted(alone, alone_snr, peak)[1, 0]
    assert not _contradicted(alone, alone_snr, peak, snr_threshold=11.0)[1, 0]
    # At least the gate: a line that would show right at it is looked for
    at_the_gate = 20.0 * BR2_ABUNDANCE[0] / BR2_ABUNDANCE[1]
    assert _contradicted(alone, alone_snr, peak, snr_threshold=at_the_gate)[1, 0]


def test_an_ion_of_one_line_is_never_contradicted():
    """NO3-, one line offered, at S/N 10,000 with nothing else anywhere."""
    candidate_mz = [[np.nan], [np.nan], [np.nan], [_at(61.9884, 200.0)]]
    snr = [[np.nan], [np.nan], [np.nan], [1e4]]

    marked = _contradicted(candidate_mz, snr, [candidate_mz[3][0]])

    assert not marked.any()


def test_ions_held_uncontradicted_count_before_the_ions_held():
    """The true axis holds three ions, faint; another 400 ppm off holds
    four, a hundred times brighter, but the candidates of three of them are
    contradicted. The true axis holds three uncontradicted ions, the other
    one, and the true axis wins. With nothing marked, as node version 3
    counted, the four would."""
    ions = [0, 1, 1, 2, 3]
    offsets = [[0.0, 400.0]] * 4 + [[400.0]]
    intensities = [[1.0, 100.0]] * 4 + [[100.0]]
    marked = [(0, 1), (1, 1), (2, 1), (3, 1)]
    candidates = _candidates(LINES, ions, offsets, intensities, marked)
    unmarked = _candidates(LINES, ions, offsets, intensities)

    found = _search(candidates)
    as_before = _search(unmarked)

    assert (found.n_ions, found.n_uncontradicted_ions) == (3, 3)
    np.testing.assert_array_equal(found.peak, [*candidates.peak[:4, 0], -1])
    assert (as_before.n_ions, as_before.n_uncontradicted_ions) == (4, 4)
    np.testing.assert_array_equal(
        as_before.peak, [*unmarked.peak[:4, 1], unmarked.peak[4, 0]]
    )


def test_as_many_uncontradicted_ions_are_told_apart_by_all_the_ions_held():
    """Both axes hold two ions uncontradicted; the one 400 ppm off, a
    hundred times fainter, also holds a contradicted third. It wins, and
    takes that line too: a contradicted candidate is taken on the winning
    axis."""
    ions = [0, 1, 1, 2, 3]
    offsets = [[0.0, 400.0]] * 3 + [[400.0], []]
    intensities = [[100.0, 1.0]] * 3 + [[1.0], []]
    candidates = _candidates(LINES, ions, offsets, intensities, [(3, 0)])

    found = _search(candidates)

    assert (found.n_ions, found.n_uncontradicted_ions) == (3, 2)
    np.testing.assert_array_equal(
        found.peak, [*candidates.peak[:3, 1], candidates.peak[3, 0], -1]
    )


def test_an_ion_is_held_uncontradicted_by_any_candidate_within_the_tolerance():
    """The trimer has two candidates on the axis, the brighter contradicted:
    the ion counts as held uncontradicted, and the line takes the brighter."""
    offsets = [[0.0]] * 4 + [[0.0, 8.0]]
    intensities = [[100.0]] * 4 + [[10.0, 50.0]]
    candidates = _candidates(LINES, IONS, offsets, intensities, [(4, 1)])

    found = _search(candidates)

    assert (found.n_ions, found.n_uncontradicted_ions) == (4, 4)
    assert found.peak[-1] == candidates.peak[-1, 1]


# --- The node on a file ---


@pytest.fixture
def filestore(tmp_path, monkeypatch):
    """A filestore of its own, so no test reads or writes a real one."""
    monkeypatch.setattr(m_name.runtime.meta, "filestore", str(tmp_path))
    monkeypatch.setattr(m_name, "_INSTRUMENT_TYPE", {})
    return tmp_path


async def _node_fit(
    filename, isotopes, resolution=support.resolution
) -> TofCalibrationHandler:
    handler = TofCalibrationHandler(filename, support.params())
    with (
        patch.object(
            TofCalibrationHandler,
            "_resolve_calibration_isotopes",
            AsyncMock(return_value=isotopes.drop(columns="ion_label")),
        ),
        patch(
            f"{NODE}.read_instrument_functions",
            AsyncMock(return_value=({}, resolution)),
        ),
    ):
        await handler.fit()
    return handler


def _kept(handler) -> list[int]:
    """The lines a fit kept, by their m/z rounded to whole Th."""
    return [round(row["mz"]) for row in handler.stats if "mz" in row]


@pytest.mark.parametrize(
    "off, found", [(450.0, True), (-450.0, True), (550.0, False), (-550.0, False)]
)
@pytest.mark.asyncio
async def test_the_search_window_reaches_five_hundred_ppm(filestore, off, found):
    """The file's axis read 450 ppm off: every line's own peak is inside
    the 500 ppm search window, and the fit lands on the true axis. At 550
    ppm none is."""
    filename = support.write_file(
        filestore, support.calibrant_peaks(), stored=support.axis_off(off)
    )

    handler = await _node_fit(filename, support.isotopes())

    if found:
        assert _kept(handler) == [62, 79, 81, 125, 188]
        assert handler.fitted_on["search"]["window_ppm"] == 500.0
    else:
        assert handler.fit_result is None
        assert handler.warning == "Not enough calibration peaks"


@pytest.mark.parametrize("off, window", [(240.0, 250.0), (260.0, 500.0)])
@pytest.mark.asyncio
async def test_the_search_looks_within_250_ppm_first(filestore, off, window):
    """The file's axis read 240 ppm off: the search finds the calibrants
    within 250 ppm and looks no further. At 260 ppm it finds none there and
    looks to 500 ppm; the fit is the same."""
    filename = support.write_file(
        filestore, support.calibrant_peaks(), stored=support.axis_off(off)
    )

    handler = await _node_fit(filename, support.isotopes())

    assert _kept(handler) == [62, 79, 81, 125, 188]
    assert handler.fitted_on["search"] == {
        "window_ppm": window,
        "n_lines": 5,
        "n_ions": 4,
    }


def _true_errors(handler) -> np.ndarray:
    """How far from the true axis each line the fit kept sits, in ppm."""
    kept = [row for row in handler.stats if "mz" in row]
    return audit.ppm_error(
        [row["sample_peak_tof"] for row in kept],
        [row["mz"] for row in kept],
        support.TRUE_FIT,
    )


@pytest.mark.asyncio
async def test_three_ions_agreeing_near_the_file_s_axis_keep_the_search_there(
    filestore,
):
    """Three ions agree within 250 ppm, faint, on the true axis; NO3-.(HNO3)2
    has no peak there. 400 ppm off, all four agree, a hundred times brighter:
    so many peaks sit that far off, the drifting TOF's files showed, that
    some agree by chance. The search stays with the three."""
    peaks = [
        peak
        for peak in _decoys([0.0, 0.0, 0.0, 0.0, 0.0], off=400.0)
        if not (round(peak["mz"]) == 188 and peak["area"] == 1.0)
    ]
    filename = support.write_file(filestore, peaks)

    handler = await _node_fit(filename, support.isotopes())

    assert _kept(handler) == [62, 79, 81, 125]
    assert np.max(np.abs(_true_errors(handler))) < 1e-6
    assert handler.fitted_on["search"] == {
        "window_ppm": 250.0,
        "n_lines": 4,
        "n_ions": 3,
    }


@pytest.mark.asyncio
async def test_two_ions_agreeing_near_the_file_s_axis_are_no_consensus(filestore):
    """The file's axis reads 400 ppm off the true one, and two peaks, of NO3-
    and NO3-.HNO3, sit where it puts their lines: two ions always make an
    axis. The search looks to 500 ppm, where all four ions agree on the true
    axis, and the fit is made there."""
    # Placed by their m/z, as the file is written in the order of the peaks'
    near = [
        {"mz": peak["mz"] * (1 - 400e-6), "area": 100.0}
        for peak in support.calibrant_peaks()
        if round(peak["mz"]) in (62, 125)
    ]
    filename = support.write_file(
        filestore,
        support.calibrant_peaks() + near,
        stored=support.axis_off(400.0),
    )

    handler = await _node_fit(filename, support.isotopes())

    assert _kept(handler) == [62, 79, 81, 125, 188]
    assert np.max(np.abs(_true_errors(handler))) < 1e-6
    assert handler.fitted_on["search"] == {
        "window_ppm": 500.0,
        "n_lines": 5,
        "n_ions": 4,
    }


@pytest.mark.asyncio
async def test_an_axis_further_off_holding_no_more_ions_is_not_taken(filestore):
    """NO3- and NO3-.HNO3 alone have peaks on the true axis, faint, and as
    many a hundred times brighter 400 ppm off. Two ions are no consensus, so
    the search looks to 500 ppm, but the brighter pair holds no more ions
    than the near one, and the search keeps the near pair, too few to fit."""
    lines = [
        peak["mz"]
        for peak in support.calibrant_peaks()
        if round(peak["mz"]) in (62, 125)
    ]
    peaks = [{"mz": mz, "area": 1.0} for mz in lines] + [
        {"mz": mz, "ppm": 400.0, "area": 100.0} for mz in lines
    ]
    filename = support.write_file(filestore, peaks)
    stored = audit.read_stored_peaks(filename)

    refit = await audit.refit(
        stored, support.params(), support.isotopes(), support.resolution
    )

    assert refit.fit is None
    readings = refit.readings
    assert sorted(round(mz) for mz in readings.mz) == [62, 125]
    errors = audit.ppm_error(readings.sample_peak_tof, readings.mz, support.TRUE_FIT)
    assert np.max(np.abs(errors)) < 1e-6


def _crowded(n_brighter: int) -> list[dict]:
    """The calibrant lines, NO3-.HNO3's with brighter peaks beside it, each
    60 ppm from the next: apart by more than a peak's width, inside its
    search window."""
    peaks = support.calibrant_peaks()
    steps = [60.0, -60.0, 120.0, -120.0, 180.0, -180.0, 240.0, -240.0, 300.0]
    peaks += [
        {"mz": 124.984 * (1 + step * 1e-6), "area": 1000.0}
        for step in steps[:n_brighter]
    ]
    return peaks


@pytest.mark.parametrize("n_brighter, kept", [(7, True), (8, False)])
@pytest.mark.asyncio
async def test_a_line_has_eight_candidates(filestore, n_brighter, kept):
    """Seven brighter peaks in NO3-.HNO3's window leave its own peak the
    eighth candidate, and it is matched; eight leave it out of the eight,
    and the line goes unmatched while the others fit."""
    filename = support.write_file(filestore, _crowded(n_brighter))

    handler = await _node_fit(filename, support.isotopes())

    assert (125 in _kept(handler)) is kept
    assert {62, 79, 81, 188} <= set(_kept(handler))


def _broad(mz):
    """A resolving power of 3,000, a TOF's: one FWHM is 333 ppm, three times
    the overlap filter's reach."""
    return np.full_like(np.asarray(mz, dtype=np.float64), 3000.0)


def _beside(apart_ppm: float) -> list[dict]:
    """The calibrant lines, NO3-.HNO3's with a peak as strong this far off."""
    return support.calibrant_peaks() + [{"mz": 124.984 * (1 + apart_ppm * 1e-6)}]


@pytest.mark.parametrize("apart_ppm, kept", [(200.0, True), (60.0, False)])
@pytest.mark.asyncio
async def test_a_neighbour_overlaps_a_calibrant_within_a_hundred_ppm(
    filestore, apart_ppm, kept
):
    """Peaks 333 ppm wide: a neighbour 200 ppm from NO3-.HNO3 is within one
    width of it and inside its search window, but further than the overlap
    filter looks, and the line is fitted, as when the refine window kept the
    neighbour out of sight. One 60 ppm off overlaps it, and both go."""
    filename = support.write_file(filestore, _beside(apart_ppm))

    handler = await _node_fit(filename, support.isotopes(), resolution=_broad)

    assert (125 in _kept(handler)) is kept
    assert {62, 79, 81, 188} <= set(_kept(handler))


@pytest.mark.asyncio
async def test_a_version_2_refit_looks_a_peak_width_for_a_neighbour(filestore):
    """The file's axis reads 75 ppm high and a neighbour sits 150 ppm below
    NO3-.HNO3: both inside its refine window, 333 ppm wide. The audit
    reproducing a version-2 fit drops both, as that node did; searching, it
    looks no further than 100 ppm and keeps the line."""
    filename = support.write_file(
        filestore, _beside(-150.0), stored=support.axis_off(75.0)
    )
    stored = audit.read_stored_peaks(filename)
    params = support.params()
    isotopes = support.isotopes()

    searched = await audit.refit(stored, params, isotopes, _broad)
    windowed = await audit.refit(stored, params, isotopes, _broad, windowed=True)

    def lines(refit):
        return {round(mz) for mz in refit.readings.mz}

    assert lines(searched) == {62, 79, 81, 125, 188}
    assert lines(windowed) == {62, 79, 81, 188}


@pytest.mark.asyncio
async def test_the_axis_need_not_hold_the_reagent_ion(filestore):
    """NO3-, the reagent and much the brightest line, sits 40 ppm off the
    axis its three other ions agree on. A rule that the axis must hold the
    reagent ion would take an axis through NO3- holding fewer ions; the
    search takes the three and leaves NO3- unmatched."""
    peaks = support.calibrant_peaks(off={62: 40.0})
    peaks[0]["area"] = 1e5
    filename = support.write_file(filestore, peaks)

    handler = await _node_fit(filename, support.isotopes())

    assert _kept(handler) == [79, 81, 125, 188]
    assert [round(p["target_mz"]) for p in handler.fitted_on["points"]] == [
        79,
        81,
        125,
        188,
    ]
    assert handler.fitted_on["search"] == {
        "window_ppm": 250.0,
        "n_lines": 4,
        "n_ions": 3,
    }


def _decoys(scatter: list[float], off: float = 150.0) -> list[dict]:
    """The calibrant lines, faint, and beside each a peak a hundred times
    brighter on an axis ``off`` ppm off, scattered about it by ``scatter``."""
    peaks = [{**peak, "area": 1.0} for peak in support.calibrant_peaks()]
    decoys = [
        {"mz": peak["mz"], "ppm": off + ppm, "area": 100.0}
        for peak, ppm in zip(peaks, scatter)
    ]
    return peaks + decoys


@pytest.mark.asyncio
async def test_the_node_tells_tied_axes_apart_within_a_third_of_the_tolerance(
    filestore,
):
    """Both axes hold all four ions within 15 ppm: the brighter one 150 ppm
    off, its lines scattered by 7 ppm, and the true one. Within 5 ppm, a
    third of the tolerance, only the true one holds them, and the fit is
    made on its lines. Within 10 ppm both would, and the brighter would win."""
    filename = support.write_file(filestore, _decoys([7.0, -7.0, -7.0, 7.0, -7.0]))

    handler = await _node_fit(filename, support.isotopes())

    errors = audit.ppm_error(
        [row["sample_peak_tof"] for row in handler.stats if "mz" in row],
        [row["mz"] for row in handler.stats if "mz" in row],
        support.TRUE_FIT,
    )
    assert np.max(np.abs(errors)) < 1e-6
    assert _kept(handler) == [62, 79, 81, 125, 188]


@pytest.mark.asyncio
async def test_the_search_reads_the_axis_the_file_carries(filestore):
    """The search is handed the slope of the file's own axis, the residual
    tolerance, a third of it for the tight pass, and the slope prior."""
    filename = support.write_file(
        filestore, support.calibrant_peaks(), stored=support.axis_off(300.0)
    )
    seen = {}
    real = search.search

    def spy(candidates, **kwargs):
        seen.update(kwargs)
        return real(candidates, **kwargs)

    with patch.object(search, "search", spy):
        await _node_fit(filename, support.isotopes())

    assert seen["reference_p1"] == pytest.approx(
        support.axis_off(300.0)["par"][0], rel=1e-9
    )
    assert seen["tolerance_ppm"] == 15.0
    assert seen["tight_ppm"] == pytest.approx(5.0)
    assert seen["p1_prior"] == 0.01


@pytest.mark.asyncio
async def test_an_ion_offered_twice_is_one_ion(filestore):
    """NO3- offered under a second ion id, as an ion reached through two
    mechanisms is: one line, of one ion, by its formula."""
    filename = support.write_file(filestore, support.calibrant_peaks())
    isotopes = support.isotopes()
    nitrate = isotopes[isotopes.target_ion_formula == "NO3-"]
    twice = pd.concat(
        [isotopes, nitrate.assign(target_ion_id="another-ion")], ignore_index=True
    )

    handler = await _node_fit(filename, twice)

    assert handler.fitted_on["search"] == {
        "window_ppm": 250.0,
        "n_lines": 5,
        "n_ions": 4,
    }


@pytest.mark.asyncio
async def test_a_line_below_the_abundance_floor_is_no_line_of_the_search(filestore):
    """An ion whose one line is below the abundance floor, 300 ppm from
    NO3-.HNO3, with a peak on it: the fit never takes such a line, so the
    search does not count it."""
    isotopes = support.isotopes()
    faint = isotopes[isotopes.target_ion_formula == "HN2O6-"].iloc[[0]]
    faint = faint.assign(
        target_ion_id="faint-ion",
        target_isotope_id="faint-isotope",
        target_ion_formula="Faint-",
        target_isotope_formula="Faint",
        mz=faint.mz * (1 + 300e-6),
        relative_abundance=0.1,
        ion_label="Faint- 125.0465",
    )
    peaks = support.calibrant_peaks()
    peaks.append({"mz": float(faint.mz.iloc[0]), "area": 100.0})
    filename = support.write_file(filestore, peaks)

    handler = await _node_fit(filename, pd.concat([isotopes, faint]))

    assert handler.fitted_on["search"] == {
        "window_ppm": 250.0,
        "n_lines": 5,
        "n_ions": 4,
    }


@pytest.mark.asyncio
async def test_a_minor_line_brings_no_peak_to_read(filestore):
    """A peak beside a minor line of NO3-.HNO3 alone, whose timeseries the
    store does not hold: the search never reads it, where the match within
    the refine window of node version 2 read every line's window, and the
    audit, reproducing it, ranks such a peak by its stored sum."""
    isotopes = support.isotopes()
    minor = isotopes[
        (isotopes.target_ion_formula == "HN2O6-")
        & (
            isotopes.relative_abundance
            < calibration_config.DEFAULT_ISOTOPE_ABUNDANCE_MIN
        )
    ].mz.iloc[0]
    peaks = support.calibrant_peaks()
    peaks.append({"mz": float(minor) * (1 + 20e-6), "area": 5.0, "computed": False})
    filename = support.write_file(filestore, peaks)
    counts = {}
    for windowed in (False, True):
        stored = audit.read_stored_peaks(filename)
        refit = await audit.refit(
            stored, support.params(), isotopes, support.resolution, windowed=windowed
        )
        assert refit.fit is not None
        counts[windowed] = len(stored.estimated)

    assert counts == {False: 0, True: 1}


# --- The node on a bromide file whose Br2- and Br3- have gone ---


async def _bromide_fit(filestore, rows, **params) -> TofCalibrationHandler:
    """The node's fit of a bromide file, its axis read as ``rows`` say."""
    filename = support.write_file(
        filestore, support.bromide_peaks(rows), stored=support.TRUE_FIT
    )
    handler = TofCalibrationHandler(filename, support.params(**params))
    isotopes = support.isotopes(support.BROMIDE)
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


async def _version_3_search(filename) -> audit.AuditCalibrationHandler:
    """The file fitted as node version 3 searched, nothing marked."""
    handler = audit.AuditCalibrationHandler(
        audit.read_stored_peaks(filename),
        support.params(),
        support.isotopes(support.BROMIDE),
        support.resolution,
        model=None,
        mark_contradicted=False,
    )
    await handler.fit()
    return handler


def _issue_codes(handler) -> list[str]:
    """The quality bar's issues with the fit, as its record would hold it."""
    quality = fit_quality(handler.stats, handler.params)
    quality.update(handler.fitted_on)
    return [
        issue["code"] for issue in calibration_quality_issues(quality, handler.filename)
    ]


@pytest.mark.asyncio
async def test_faint_peaks_taken_for_br2_and_br3_do_not_outnumber_br_and_brh2o(
    filestore,
):
    """MAS-1810's file. Br- and BrH2O- agree on an axis within 250 ppm, two
    ions. In the 500 ppm window Br- and faint peaks of Br2- and Br3- agree on
    another: three ions, which node version 3 took. Their other lines are
    missing at their offsets, so the right axis holds two uncontradicted
    ions, the other one, and the node keeps the four lines of Br- and
    BrH2O-. A fit on two ions is `poor`, with an `ions` issue: rightly so."""
    handler = await _bromide_fit(filestore, support.FADED_BROMIDE)

    assert _kept(handler) == [79, 81, 97, 99]
    assert handler.fitted_on["search"] == {
        "window_ppm": 250.0,
        "n_lines": 4,
        "n_ions": 2,
    }
    assert "ions" in _issue_codes(handler)

    before = await _version_3_search(handler.filename)
    assert _kept(before) == [79, 81, 160, 241]
    assert before.search == {"window_ppm": 500.0, "n_lines": 4, "n_ions": 3}


@pytest.mark.asyncio
async def test_a_good_bromide_file_keeps_its_contradicted_br2_line(filestore):
    """Br2-'s 157.837 line at S/N 401 with no 159.835 line beside it is
    contradicted, but sits on the axis Br- and BrH2O- agree on: it counts
    toward the three ions that settle the 250 ppm window, and is taken. All
    five lines are kept, as node version 3 kept them."""
    handler = await _bromide_fit(filestore, support.GOOD_BROMIDE)

    assert _kept(handler) == [79, 81, 97, 99, 158]
    assert handler.fitted_on["search"] == {
        "window_ppm": 250.0,
        "n_lines": 5,
        "n_ions": 3,
    }
    before = await _version_3_search(handler.filename)
    assert _kept(before) == _kept(handler)


#: Three ions, both lines each, agreeing on an axis 406 ppm off the file's.
FAR_AXIS = [
    (line, 406.0, 100.0, 50.0)
    for line in (78.919, 80.917, 96.929, 98.927, 238.754, 240.751)
]


@pytest.mark.asyncio
async def test_a_contradicted_ion_counts_toward_settling_the_250_ppm_window(
    filestore,
):
    """The good file, and three ions agreeing on an axis 406 ppm off, none
    contradicted. Within 250 ppm, Br-, BrH2O- and the contradicted Br2- make
    three ions, which settle the window: the far axis is never looked for.
    Counted without the contradicted Br2-, two ions would not, and in the
    500 ppm window the far axis, three uncontradicted ions, would win."""
    handler = await _bromide_fit(filestore, support.GOOD_BROMIDE + FAR_AXIS)

    assert _kept(handler) == [79, 81, 97, 99, 158]
    assert handler.fitted_on["search"]["window_ppm"] == 250.0


@pytest.mark.asyncio
async def test_a_wider_axis_with_no_more_uncontradicted_ions_is_not_taken(
    filestore,
):
    """MAS-1810's file with Br3-'s 238.754 line on the axis Br- and the faint
    peaks agree on, so that Br3- is uncontradicted there: that axis holds Br-
    and Br3- uncontradicted and Br2- contradicted, and wins the 500 ppm
    window over Br- and BrH2O-, which hold as many uncontradicted ions and
    fewer in all. It does not replace them: it holds no more ions
    uncontradicted. Node version 3 took it, for its three ions."""
    rows = support.FADED_BROMIDE + [(238.754, 351.6, 1.5, 70.0)]

    handler = await _bromide_fit(filestore, rows)

    assert _kept(handler) == [79, 81, 97, 99]
    assert handler.fitted_on["search"]["window_ppm"] == 250.0
    before = await _version_3_search(handler.filename)
    assert _kept(before) == [79, 81, 160, 239, 241]


@pytest.mark.asyncio
async def test_a_candidate_is_weighed_against_every_peak_the_search_was_given(
    filestore,
):
    """Eight brighter peaks crowd Br-'s 80.917 line, so its own peak is no
    candidate of it, but the search was given it: the 78.919 line's own
    candidate is not contradicted. The eight are: the 78.919 line has no
    peak at their offsets."""
    steps = [60.0, -60.0, 120.0, -120.0, 180.0, -180.0, 240.0, -240.0]
    peaks = support.calibrant_peaks() + [
        {"mz": 80.9168 * (1 + step * 1e-6), "area": 1000.0} for step in steps
    ]
    filename = support.write_file(filestore, peaks)
    seen = []
    real = search.search

    def spy(candidates, **kwargs):
        seen.append(candidates)
        return real(candidates, **kwargs)

    with patch.object(search, "search", spy):
        await _node_fit(filename, support.isotopes())

    near = seen[0]
    bromide = np.flatnonzero(np.round(near.exact_mz) == 79)[0]
    own = np.nanargmin(np.abs(near.tof[bromide] - support.tof_of(78.9189)))
    assert not near.contradicted[bromide, own]
    crowding = np.flatnonzero(np.round(near.exact_mz) == 81)[0]
    assert near.contradicted[crowding].sum() == len(steps)


@pytest.mark.asyncio
async def test_a_candidate_is_weighed_by_its_lines_abundances(filestore):
    """Two peaks by Br2-'s 159.835 line, and none by its other two lines. At
    S/N 19 the 157.837 line, half as abundant, would show at 9.8, below the
    gate, and the 161.833 line at 9.2: the peak is not contradicted. At S/N
    20 the 157.837 line would show at 10.3, and the peak is."""
    rows = support.GOOD_BROMIDE[:4] + [
        (159.835, 20.0, 1.0, 19.0),
        (159.835, 120.0, 1.0, 20.0),
    ]
    seen = []
    real = search.search

    def spy(candidates, **kwargs):
        seen.append(candidates)
        return real(candidates, **kwargs)

    with patch.object(search, "search", spy):
        await _bromide_fit(filestore, rows)

    near = seen[0]
    line = np.flatnonzero(np.round(near.exact_mz) == 160)[0]
    by_offset = np.argsort(near.tof[line])
    np.testing.assert_array_equal(near.contradicted[line, by_offset[:2]], [False, True])


@pytest.mark.asyncio
async def test_a_wider_axis_with_more_uncontradicted_ions_replaces_the_near_one(
    filestore,
):
    """The file's axis reads 400 ppm off, where BrH2O- and Br3- agree, bright,
    both lines each: two ions, neither contradicted. Near the file's axis,
    faint peaks by both Br- lines and by Br2-'s 157.837 line agree: two ions,
    but Br2-'s 159.835 line is missing, so one of them is contradicted. Two
    ions do not settle the near window, and the far axis holds more ions
    uncontradicted, two against one: it is taken."""
    near = [(line, 50.0, 5.0, 30.0) for line in (78.919, 80.917, 157.837)]
    far = [(line, 400.0, 1000.0, 500.0) for line in (96.929, 98.927, 238.754, 240.751)]

    handler = await _bromide_fit(filestore, near + far)

    assert _kept(handler) == [97, 99, 239, 241]
    assert handler.fitted_on["search"] == {
        "window_ppm": 500.0,
        "n_lines": 4,
        "n_ions": 2,
    }


@pytest.mark.asyncio
async def test_the_contradiction_reads_the_fit_s_tolerance_and_s_n_gate(filestore):
    """The candidates are weighed with the residual tolerance and the S/N
    gate the fit was given."""
    seen = {}
    real = search.contradicted

    def spy(*args, **kwargs):
        seen.update(kwargs)
        return real(*args, **kwargs)

    with patch.object(search, "contradicted", spy):
        await _bromide_fit(
            filestore, support.GOOD_BROMIDE, mz_error_tolerance=12.0, snr_threshold=8.0
        )

    assert (seen["tolerance_ppm"], seen["snr_threshold"]) == (12.0, 8.0)


#: Five ions of one line each: NO3-, its two clusters, HSO4- and HSO4-.H2SO4.
SINGLE_LINE = ["NO3", "HN2O6", "H2N3O9", "HSO4", "H3S2O8"]


def _single_line_decoys(off: float, scatter: list[float]) -> list[dict]:
    """The single-line set's lines, faint, and beside each a peak a hundred
    times brighter ``off`` ppm off, scattered about it by ``scatter``."""
    peaks = [
        {**peak, "area": 1.0, "snr": 20.0}
        for peak in support.calibrant_peaks(SINGLE_LINE)
    ]
    return peaks + [
        {"mz": peak["mz"] * (1 + (off + ppm) * 1e-6), "area": 100.0}
        for peak, ppm in zip(peaks, scatter)
    ]


@pytest.mark.parametrize(
    "off, scatter",
    [
        pytest.param(150.0, [7.0, -7.0, -7.0, 7.0, -7.0], id="tied, 150 ppm"),
        pytest.param(400.0, [0.0, 0.0, 0.0, 0.0, 0.0], id="brighter, 400 ppm"),
        pytest.param(-300.0, [40.0, 0.0, -40.0, 0.0, 30.0], id="scattered"),
    ],
)
@pytest.mark.asyncio
async def test_a_set_of_single_line_ions_is_searched_as_version_3_searched(
    filestore, off, scatter
):
    """No candidate of a one-line ion is contradicted, so the search, the
    matches and the fit are version 3's."""
    support.write_file(filestore, _single_line_decoys(off, scatter))
    stored = audit.read_stored_peaks(support.FILENAME)
    isotopes = support.isotopes(SINGLE_LINE)
    marks = []
    real = search.contradicted

    def spy(*args, **kwargs):
        marks.append(real(*args, **kwargs))
        return marks[-1]

    with patch.object(search, "contradicted", spy):
        now = await audit.refit(
            stored, support.params(), isotopes, support.resolution, model=None
        )
    before = await audit.refit(
        stored,
        support.params(),
        isotopes,
        support.resolution,
        model=None,
        mark_contradicted=False,
    )

    assert marks and not any(mark.any() for mark in marks)
    assert now.fit is not None
    assert now.fit == before.fit
    pd.testing.assert_frame_equal(now.readings, before.readings)


@pytest.mark.parametrize(
    "off, window", [(245.0, 250.0), (380.0, 500.0), (475.0, 500.0)]
)
@pytest.mark.asyncio
async def test_a_drifted_bromide_axis_is_still_found(filestore, off, window):
    """Every bromide line at the abundance floor has its peak, the file's
    axis read 245 ppm off, the largest drift seen, or 380 and 475 ppm: no
    line contradicts another, and all nine are found and kept."""
    peaks = [
        {"mz": peak["mz"], "snr": 50.0}
        for peak in support.calibrant_peaks(support.BROMIDE)
    ]
    filename = support.write_file(filestore, peaks, stored=support.axis_off(off))

    handler = await _node_fit(filename, support.isotopes(support.BROMIDE))

    assert _kept(handler) == [79, 81, 97, 99, 158, 160, 162, 239, 241]
    assert handler.fitted_on["search"] == {
        "window_ppm": window,
        "n_lines": 9,
        "n_ions": 4,
    }
