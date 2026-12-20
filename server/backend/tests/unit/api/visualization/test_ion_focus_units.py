"""The unit each ion-focus trace is served in.

The spectrum figure draws the averaged spectrum and the peak heights on it; the
time-series figure draws each scan's intensity, a height on an Orbitrap and an
area on a TOF. Each trace names its own unit, from the sample's instrument type
(``mascope_backend.api.lib.intensity_units``), and the time series' sum names
the same unit as the series it sums.

No DB, file I/O or Socket.IO server: the loader and the emit are stubbed.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import numpy as np
import pytest
import xarray as xr

from mascope_backend.api.controllers.visualization import (
    visualization_controller as controller,
)


_MOD = "mascope_backend.api.controllers.visualization.visualization_controller"

MZS = [100.0, 101.0]
TIMES = [0.0, 1.0, 2.0]


def _isotope(mz: float, relative_abundance: float) -> SimpleNamespace:
    """An isotope matched to the detected peak at its own m/z."""
    return SimpleNamespace(
        target_isotope_id=f"isotope-{mz}",
        mz=mz,
        relative_abundance=relative_abundance,
        sample_peak_mz=mz,
        sample_peak_intensity=10.0,
        match_score=0.9,
        match_mz_error=0.1,
        match_abundance_error=0.01,
    )


def _loaded():
    """What the loader reads for the sample: a time series per detected peak,
    each peak's mean height, and the averaged profile around both."""
    peak_timeseries = xr.DataArray(
        np.ones((len(MZS), len(TIMES))),
        coords={"mz": MZS, "time": TIMES},
        dims=("mz", "time"),
    )
    mean_peak_heights = xr.DataArray([10.0, 5.0], coords={"mz": MZS}, dims="mz")
    profile_mz = np.concatenate([np.linspace(mz - 0.2, mz + 0.2, 5) for mz in MZS])
    averaged_signal = xr.DataArray(
        np.full(profile_mz.size, 3.0), coords={"mz": profile_mz}, dims="mz"
    )
    return peak_timeseries, mean_peak_heights, averaged_signal


async def _emitted(instrument_type: str) -> dict[str, list[dict]]:
    """The traces the visualization emits, by event."""
    emit = AsyncMock()
    with (
        patch(
            f"{_MOD}._load_peaks_and_averaged_signal", AsyncMock(return_value=_loaded())
        ),
        patch(f"{_MOD}.get_instrument_type", return_value=instrument_type),
        patch(f"{_MOD}.sio.emit", emit),
    ):
        await controller.emit_isotope_visualization(
            SimpleNamespace(filename="file"),
            [_isotope(MZS[0], 1.0), _isotope(MZS[1], 0.5)],
            peak_min_intensity=0.0,
            mz_tolerance=5.0,
            isotope_ratio_tolerance=0.5,
            user_id=1,
            sid="sid",
        )
    return {call.args[0]: call.args[1]["data"] for call in emit.await_args_list}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("instrument_type", "spectrum", "height", "intensity"),
    [("orbi", "counts", "counts", "counts"), ("tof", "ions/s", "ions/s", "ions/s·ns")],
)
async def test_each_trace_names_the_unit_of_what_it_draws(
    instrument_type, spectrum, height, intensity
):
    traces = await _emitted(instrument_type)

    spectra = traces["visualization_signal_sum_spectrum"]
    # Per isotope: its averaged profile, then the peak sticks, the matched peak
    # and the expected height, all on that profile
    profiles = [trace for trace in spectra if "target_isotope_id" in trace]
    assert profiles and {trace["unit"] for trace in profiles} == {spectrum}
    heights = [trace for trace in spectra if "target_isotope_id" not in trace]
    assert heights and {trace["unit"] for trace in heights} == {height}

    timeseries = traces["visualization_signal_timeseries"]
    # Two matched isotopes, and their sum
    assert [trace["name"] for trace in timeseries][-1] == "sum"
    assert len(timeseries) == 3
    assert {trace["unit"] for trace in timeseries} == {intensity}


@pytest.mark.asyncio
async def test_an_instrument_with_no_known_unit_names_none():
    traces = await _emitted("other")

    every = (
        traces["visualization_signal_sum_spectrum"]
        + traces["visualization_signal_timeseries"]
    )
    assert every and all(trace["unit"] is None for trace in every)
