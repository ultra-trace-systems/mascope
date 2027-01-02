import numpy as np
import pytest

from mascope_tools.alignment.calibration import (
    CentroidedSpectrum,
    MassAligner,
    Spectra,
)


# Aligner tests: at this resolution a peak at m/z 200 is 0.002 wide
RESOLUTION = 100_000.0


def _spectrum(mz, resolution=RESOLUTION, intensity=100.0):
    n_points = len(mz)
    return CentroidedSpectrum(
        mz=np.array(mz, dtype=np.float64),
        intensity=np.broadcast_to(np.asarray(intensity, dtype=np.float64), n_points),
        resolution=np.broadcast_to(np.asarray(resolution, dtype=np.float64), n_points),
        signal_to_noise=np.full(n_points, 5.0),
    )


def _spectra(*spectra):
    return Spectra(list(spectra), timestamps=np.arange(len(spectra)))


def test_compute_sum_spectrum_basic():
    """Test the basic functionality of compute_sum_spectrum."""
    n_points = 2
    spectrum1 = CentroidedSpectrum(
        mz=np.array([1, 20], dtype=np.float64),
        intensity=np.ones(n_points, dtype=np.float64) * 100,
        resolution=np.ones(n_points, dtype=np.float64),
        signal_to_noise=np.ones(n_points, dtype=np.float64) * 5,
        peak_id=np.arange(1, n_points + 1, dtype=int),
    )
    spectrum2 = CentroidedSpectrum(
        mz=np.array([2, 21], dtype=np.float64),
        intensity=np.ones(n_points, dtype=np.float64) * 100,
        resolution=np.ones(n_points, dtype=np.float64),
        signal_to_noise=np.ones(n_points, dtype=np.float64) * 5,
        peak_id=np.arange(1, n_points + 1, dtype=int) * 10,
    )

    spectra = Spectra([spectrum1, spectrum2], timestamps=[0, 1])
    sum_spectrum = spectra.compute_sum_spectrum(average=True)

    expected_mz = np.array([1.5, 20.5], dtype=np.float64)
    expected_intensity = np.array([100, 100], dtype=np.float64)
    expected_peak_id = np.array([list([1, 10]), list([2, 20])], dtype=object)

    assert np.array_equal(sum_spectrum.mz, expected_mz), (
        f"{sum_spectrum.mz} m/z values do not match expected {expected_mz}"
    )
    assert np.array_equal(sum_spectrum.intensity, expected_intensity), (
        f"{sum_spectrum.intensity} intensity values do not match expected {expected_intensity}"
    )

    # Peak ID must be compared element-wise due to being arrays of arrays
    for actual, expected in zip(sum_spectrum.peak_id, expected_peak_id):
        assert list(actual) == list(expected), (
            f"{actual} peak ID does not match expected {expected}"
        )


@pytest.mark.parametrize(
    "mz",
    [[200.0], [200.0, 300.0], [200.0, 300.0, 400.0, 500.0, 600.0]],
    ids=["one peak", "two peaks", "many peaks"],
)
def test_mass_aligner_finds_every_shared_peak(mz):
    """Each shared peak is a point with its own resolution, the first included."""
    mz = np.array(mz)
    resolution = RESOLUTION - 100 * np.arange(len(mz))
    aligner = MassAligner(window_factor=1.0)

    points = aligner.fit(
        _spectra(_spectrum(mz - 1e-4, resolution), _spectrum(mz + 1e-4, resolution))
    )

    np.testing.assert_allclose(points, mz, rtol=0, atol=1e-9)
    np.testing.assert_allclose(aligner.points_resolution, resolution)


@pytest.mark.parametrize(
    "shared_mz",
    [[], [300.0], [300.0, 400.0, 500.0, 600.0]],
    ids=["one peak", "two peaks", "many peaks"],
)
def test_mass_aligner_keeps_first_peaks_outside_the_window_apart(shared_mz):
    """First peaks 25 widths apart are two peaks, not one alignment point."""
    points = MassAligner(window_factor=1.0).fit(
        _spectra(_spectrum([200.0, *shared_mz]), _spectrum([200.05, *shared_mz]))
    )

    np.testing.assert_allclose(points, shared_mz)


def test_mass_aligner_reads_the_first_peak_left_by_the_intensity_filter():
    """The first peak's resolution is that of the first peak above the minimum."""
    spectrum = _spectrum(
        [100.0, 200.0, 300.0],
        resolution=[10.0, 90_000.0, 80_000.0],
        intensity=[1.0, 100.0, 100.0],
    )
    aligner = MassAligner(window_factor=1.0, min_peak_intensity=50.0)

    points = aligner.fit(_spectra(spectrum, spectrum))

    np.testing.assert_allclose(points, [200.0, 300.0])
    np.testing.assert_allclose(aligner.points_resolution, [90_000.0, 80_000.0])


def test_mass_aligner_corrects_spectra_of_two_peaks():
    """Two peaks are enough to move both spectra onto the shared masses."""
    aligner = MassAligner(window_factor=1.0)
    spectra = _spectra(_spectrum([199.9999, 299.9999]), _spectrum([200.0001, 300.0001]))

    aligner.fit(spectra)
    aligned = aligner.transform(spectra)

    for spectrum in aligned:
        np.testing.assert_allclose(spectrum.mz, [200.0, 300.0], rtol=0, atol=1e-9)
