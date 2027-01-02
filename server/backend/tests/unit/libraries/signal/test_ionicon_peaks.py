"""
The peaks of an IoniTOF file are found as any TOF's: by ``TofPeakDetector``, on
the spectra Ionicon's reader gives.

The file is a synthetic one, with a few peaks at known places and of known
sizes. What ``mascope_signal.compute`` reads of such a file is tested with the
library (``libraries/signal/tests/test_ionicon_dispatch.py``).
"""

import shutil
from functools import partial

import numpy as np
import pytest
from ionitof_acquisition import (  # the tests root, on sys.path
    CALIBRATION,
    ionicon_test_support,
    write_ionitof_sample,
)

import mascope_file.io as m_io
import mascope_file.name as m_name
import mascope_signal.peak as m_peak
from mascope_signal.instrument_func.fit import r_tof


ionitof = ionicon_test_support()

FILENAME = "Ptr_2026.01.01-12h00m00s_synthetic"
RESOLUTION = 4000.0
CYCLE_S = 0.5
#: The cycles' reagent: the third and the fourth hold the last peak, which the
#: first two do not.
REAGENT = (0, 0, 1, 1)
PEAKS = (
    ionitof.Peak(37.0284, 5.0e4, RESOLUTION),
    ionitof.Peak(59.0491, 800.0, RESOLUTION),
    ionitof.Peak(137.1325, 600.0, RESOLUTION, reagent=1),
)


@pytest.fixture
def sample(mock_runtime):
    write_ionitof_sample(
        FILENAME,
        cycles=len(REAGENT),
        cycle_ms=CYCLE_S * 1000,
        peaks=PEAKS,
        reagent=REAGENT,
    )
    yield FILENAME
    shutil.rmtree(m_name.parse_path_from_item_filename(FILENAME))


@pytest.fixture
def functions():
    """The peak shape and the resolution the file was written with."""
    x = np.linspace(-10, 10, 101)
    return (
        {"x": x, "y": np.exp(-(x**2) / 2)},
        partial(r_tof, a=1 / RESOLUTION, b=0.0),
    )


def _height(peak):
    """The highest bin of a peak in one cycle [ions/s]."""
    a, _b = CALIBRATION["par"]
    sigma = ionitof.peak_fwhm_bins(peak.mz, a, RESOLUTION) / ionitof.FWHM_PER_SIGMA
    return peak.area / (sigma * np.sqrt(2 * np.pi)) / CYCLE_S


def test_an_ionicon_file_gets_the_tofs_detector(sample, functions):
    detector = m_peak.get_peak_detector(sample, functions)

    assert type(detector) is m_peak.TofPeakDetector


def test_the_written_peaks_are_found_and_stored(sample, functions):
    m_peak.compute_peaks(sample, functions)

    found = m_io.load_peak_data(sample).compute()
    np.testing.assert_allclose(
        found.mz.values, [peak.mz for peak in PEAKS], rtol=5 / 1e6
    )
    np.testing.assert_allclose(
        found.sum_peak_heights.values,
        [cycles * _height(peak) for cycles, peak in zip((4, 4, 2), PEAKS)],
        rtol=0.02,
    )
    np.testing.assert_allclose(found.time.values, [0.0, 0.5, 1.0, 1.5])
    assert set(found.polarity.values) == {"+"}
