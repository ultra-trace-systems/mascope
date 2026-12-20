"""The bare numbers an ion-focus trace puts on the wire.

A trace's arrays travel as bytes, which Socket.IO lifts out into binary
attachments, but the two-point markers - the expected height at the target
m/z, the matched peak - are plain lists, and those go through the JSON codec.
A numpy `float64` passes there because it subclasses `float`. A `float32`
does not: the encoder raises `TypeError: Object of type float32 is not JSON
serializable` out of the emit, and the user gets an error instead of a plot.

The profile is held as float32 for transport, so a height read off it is such
a scalar unless it is converted. That is the fall-back for a main isotope with
profile signal in its window but no detected peak there - a target that is
absent from the sample, or matched only far off its expected m/z - and for a
main isotope of a sample with no detected peaks at all, such as a TOF file
whose peak list came out empty.

No DB, file I/O or Socket.IO server: `_process_isotope` is pure.
"""

from types import SimpleNamespace

import numpy as np
import xarray as xr
from colorcet import glasbey_hv as colormap

from mascope_backend.api.controllers.visualization.visualization_controller import (
    COLOR_OFFSET,
    DMZ_ORBI,
    ISOTOPE_INDEX_KEY,
    MATCHED_PEAK_KEY,
    IsotopeContext,
    _css_rgb,
    _process_isotope,
)
from mascope_backend.socket.server import _NanSafeJson
from mascope_match.params import unmatched_isotope_params


MAIN_MZ = 158.97352
SECOND_MZ = 160.96932
RELATIVE_ABUNDANCES = [0.9, 0.045]
# Exactly representable as float32, so the height can be compared with ==.
PROFILE_HEIGHT = 13.5


def _unmatched_isotope(mz: float, relative_abundance: float) -> SimpleNamespace:
    """An isotope with no stored match, as `_fetch_isotopes` rebuilds it."""
    return SimpleNamespace(
        target_isotope_id="isotope",
        mz=mz,
        relative_abundance=relative_abundance,
        **{**unmatched_isotope_params.model_dump(), "sample_peak_mz": mz},
    )


def _profile_bump(center: float, height: float) -> xr.DataArray:
    """A few profile points around `center`, well inside the +-DMZ_ORBI window."""
    mz = center + np.linspace(-0.002, 0.002, 5)
    values = height * np.array([0.1, 0.6, 1.0, 0.6, 0.1])
    return xr.DataArray(values, coords={"mz": mz}, dims="mz", name="sum_signal")


def _context(
    index: int, main_isotope_height: float, *, peaks: bool = True
) -> IsotopeContext:
    """A sample whose only detected peak sits outside both isotope windows,
    or, with ``peaks=False``, a sample with no detected peaks at all."""
    averaged_signal = xr.concat(
        [_profile_bump(MAIN_MZ, PROFILE_HEIGHT), _profile_bump(SECOND_MZ, 2.0)],
        dim="mz",
    )
    detected = [(594.5, MAIN_MZ + 0.014)] if peaks else []
    detected_peaks = xr.DataArray(
        np.array([height for height, _ in detected], dtype=float),
        coords={"mz": np.array([mz for _, mz in detected], dtype=float)},
        dims="mz",
        name="peak_heights",
    )
    return IsotopeContext(
        index=index,
        main_isotope_height=main_isotope_height,
        relative_abundances=RELATIVE_ABUNDANCES,
        averaged_signal=averaged_signal,
        peak_timeseries=detected_peaks,
        mean_peak_heights=detected_peaks,
        peak_min_intensity=0.0,
        mz_tolerance=5.0,
        isotope_ratio_tolerance=0.2,
        dmz=DMZ_ORBI,
    )


def _expected_height(traces: list[dict]) -> float:
    """The top of the red expected-height marker among `traces`."""
    (marker,) = [trace for trace in traces if trace["name"] == "target m/z"]
    return marker["y"][1]


def _encode(traces: list[dict]) -> str:
    """Render traces as an emit does, with the server's own JSON codec.

    Socket.IO takes `bytes` values out as attachments before it encodes, so
    only the rest has to be JSON.
    """
    return _NanSafeJson.dumps(
        [
            {key: value for key, value in trace.items() if not isinstance(value, bytes)}
            for trace in traces
        ]
    )


def test_a_main_isotope_without_a_detected_peak_encodes():
    """The regression as a client would have seen it: the emit raised."""
    main = _unmatched_isotope(MAIN_MZ, RELATIVE_ABUNDANCES[0])

    result = _process_isotope(main, _context(0, 0), None)

    _encode(result.spectrum_traces)
    assert type(result.main_isotope_height) is float
    assert result.main_isotope_height == PROFILE_HEIGHT
    assert _expected_height(result.spectrum_traces) == PROFILE_HEIGHT


def test_the_isotopes_that_follow_scale_an_encodable_height():
    """The main isotope's height is carried into every later isotope's marker."""
    main = _unmatched_isotope(MAIN_MZ, RELATIVE_ABUNDANCES[0])
    second = _unmatched_isotope(SECOND_MZ, RELATIVE_ABUNDANCES[1])
    main_result = _process_isotope(main, _context(0, 0), None)

    result = _process_isotope(
        second, _context(1, main_result.main_isotope_height), None
    )

    _encode(result.spectrum_traces)
    expected = _expected_height(result.spectrum_traces)
    assert type(expected) is float
    assert expected == PROFILE_HEIGHT * (
        RELATIVE_ABUNDANCES[1] / RELATIVE_ABUNDANCES[0]
    )


def test_a_sample_with_no_detected_peaks_falls_back_to_its_profile():
    """A sample whose peak list is empty has no peak heights to read at all.

    The main isotope took its height from `filter_peaks(None)` and raised
    `AttributeError` out of the controller, so the user got an error where
    the profile was there to plot.
    """
    main = _unmatched_isotope(MAIN_MZ, RELATIVE_ABUNDANCES[0])
    second = _unmatched_isotope(SECOND_MZ, RELATIVE_ABUNDANCES[1])

    main_result = _process_isotope(main, _context(0, 0, peaks=False), None)
    result = _process_isotope(
        second, _context(1, main_result.main_isotope_height, peaks=False), None
    )

    assert type(main_result.main_isotope_height) is float
    assert main_result.main_isotope_height == PROFILE_HEIGHT
    for isotope_result in (main_result, result):
        _encode(isotope_result.spectrum_traces)
        assert isotope_result.match_count == 0
        assert isotope_result.timeseries_traces == []


# --- The isotope index a coloured trace carries (#3874) --- #
#
# The backend colours each isotope's traces from one list for both themes, and
# does not know the theme. So each trace it colours from `colormap` also says
# which isotope it belongs to, and the frontend colours it from the list of the
# theme in use. The colour itself stays as it was, for any reader that ignores
# the key.


def _matched_context(index: int, main_isotope_height: float) -> IsotopeContext:
    """A sample whose detected peaks sit on both isotopes, matched within
    tolerance, with a short time series under each."""
    peak_mzs = np.array([MAIN_MZ, SECOND_MZ])
    mean_heights = xr.DataArray(
        np.array([PROFILE_HEIGHT, 2.0]),
        coords={"mz": peak_mzs},
        dims="mz",
        name="peak_heights",
    )
    peak_timeseries = xr.DataArray(
        np.array([[PROFILE_HEIGHT, 2.0], [PROFILE_HEIGHT, 2.0], [12.0, 1.5]]),
        coords={"time": np.array([0.0, 1.0, 2.0]), "mz": peak_mzs},
        dims=("time", "mz"),
        name="peaks",
    )
    averaged_signal = xr.concat(
        [_profile_bump(MAIN_MZ, PROFILE_HEIGHT), _profile_bump(SECOND_MZ, 2.0)],
        dim="mz",
    )
    return IsotopeContext(
        index=index,
        main_isotope_height=main_isotope_height,
        relative_abundances=RELATIVE_ABUNDANCES,
        averaged_signal=averaged_signal,
        peak_timeseries=peak_timeseries,
        mean_peak_heights=mean_heights,
        peak_min_intensity=0.0,
        mz_tolerance=5.0,
        isotope_ratio_tolerance=10.0,
        dmz=DMZ_ORBI,
    )


def _matched_isotope(mz: float, relative_abundance: float) -> SimpleNamespace:
    return SimpleNamespace(
        target_isotope_id=f"isotope-{mz}",
        mz=mz,
        relative_abundance=relative_abundance,
        sample_peak_mz=mz,
        sample_peak_intensity=1.0,
        match_score=0.9,
        match_mz_error=0.1,
        match_abundance_error=0.01,
    )


def _two_matched_isotopes():
    """Both isotopes run through as `emit_isotope_visualization` runs them."""
    main = _process_isotope(
        _matched_isotope(MAIN_MZ, RELATIVE_ABUNDANCES[0]), _matched_context(0, 0), None
    )
    second = _process_isotope(
        _matched_isotope(SECOND_MZ, RELATIVE_ABUNDANCES[1]),
        _matched_context(1, main.main_isotope_height),
        main.sum_timeseries,
    )
    return main, second


def test_each_coloured_trace_carries_its_isotope_index():
    for index, result in enumerate(_two_matched_isotopes()):
        assert result.match_count == 1
        coloured = [
            trace
            for trace in result.spectrum_traces + result.timeseries_traces
            if "fillcolor" in trace
        ]
        # The isotope's profile and its time series.
        assert len(coloured) == 2
        for trace in coloured:
            assert trace[ISOTOPE_INDEX_KEY] == index


def test_the_coloured_traces_keep_the_colour_they_had():
    """Additive: the colour is still `colormap`'s, offset as before."""
    for index, result in enumerate(_two_matched_isotopes()):
        r, g, b = _css_rgb(colormap[index + COLOR_OFFSET])
        (profile,) = [
            trace for trace in result.spectrum_traces if "target_isotope_id" in trace
        ]
        (timeseries,) = result.timeseries_traces
        assert profile["line"]["color"] == f"rgb({r},{g},{b})"
        assert profile["fillcolor"] == f"rgba({r},{g},{b}, .3)"
        assert timeseries["line"]["color"] == f"rgb({r},{g},{b})"
        assert timeseries["fillcolor"] == f"rgba({r},{g},{b},.3)"


def test_only_the_coloured_traces_carry_the_index():
    """The fixed-colour traces (all peaks, target m/z, the highlight) do not:
    the frontend would otherwise colour them as the isotope."""
    for result in _two_matched_isotopes():
        for trace in result.spectrum_traces:
            if "fillcolor" not in trace:
                assert ISOTOPE_INDEX_KEY not in trace


def test_the_matched_peak_highlight_is_marked():
    for result in _two_matched_isotopes():
        highlights = [
            trace for trace in result.spectrum_traces if trace.get(MATCHED_PEAK_KEY)
        ]
        assert len(highlights) == 1
        assert highlights[0]["mode"] == "lines+markers"
        # Still sent as before, for a reader that ignores the key.
        assert highlights[0]["line"]["color"] == "white"
        others = [t for t in result.spectrum_traces if t is not highlights[0]]
        assert all(MATCHED_PEAK_KEY not in trace for trace in others)


def test_the_fixed_colours_are_the_ones_the_frontend_checks():
    """The fixed colours the backend sends besides the highlight.

    The frontend's colors.spec.js measures these against every ground of both
    themes (`backend fixed colours`); a colour added here has to be added there.
    """
    fixed = set()
    for result in _two_matched_isotopes():
        for trace in result.spectrum_traces:
            if "fillcolor" not in trace and not trace.get(MATCHED_PEAK_KEY):
                fixed.add(trace["line"]["color"])
    assert fixed == {"grey", "red"}


def test_the_index_survives_the_wire():
    for result in _two_matched_isotopes():
        _encode(result.spectrum_traces + result.timeseries_traces)
