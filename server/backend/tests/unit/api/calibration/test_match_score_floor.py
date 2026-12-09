"""
The minimum match score: an Orbitrap fit holds its calibrants to it, a TOF
fit does not.

A line's match score is built from its ``match_mz_error`` on the file's
acquisition axis (``calculate_match_stats``: zero at 100 ppm off). The TOF
node finds a calibrant as far as the search window from where that axis puts
it, so a floor would drop the very lines the search found because the axis
drifted. The TOF fit therefore ignores ``match_score_min``; the score is
still computed and recorded.
"""

from unittest.mock import AsyncMock, patch

import numpy as np
import pandas as pd
import pytest
import tof_audit_support as support
import xarray as xr
from calibration_test_support import get_test_calibration_handler

import mascope_file.name as m_name
from mascope_backend.api.controllers.calibration.lib.calibration_mz_fit import (
    TofCalibrationHandler,
)
from mascope_backend.api.models.calibration.calibration_pydantic_model import (
    CalibrationFitParams,
    MzCalibrationParams,
    OrbiCalibrationParams,
    TofCalibrationParams,
)
from mascope_backend.api.models.calibration.config import calibration_config


NODE = "mascope_backend.api.controllers.calibration.lib.calibration_mz_fit"


# --- TOF: the node on a file whose axis drifted ---


@pytest.fixture
def filestore(tmp_path, monkeypatch):
    """A filestore of its own, so no test reads or writes a real one."""
    monkeypatch.setattr(m_name.runtime.meta, "filestore", str(tmp_path))
    monkeypatch.setattr(m_name, "_INSTRUMENT_TYPE", {})
    return tmp_path


async def _node_fit(filename, params) -> TofCalibrationHandler:
    handler = TofCalibrationHandler(filename, params)
    with (
        patch.object(
            TofCalibrationHandler,
            "_resolve_calibration_isotopes",
            AsyncMock(return_value=support.isotopes().drop(columns="ion_label")),
        ),
        patch(
            f"{NODE}.read_instrument_functions",
            AsyncMock(return_value=({}, support.resolution)),
        ),
    ):
        await handler.fit()
    return handler


def _kept(handler) -> list[dict]:
    """The lines a fit kept: each one's m/z, its peak's and its score."""
    return [
        {
            "mz": row["mz"],
            "sample_peak_mz": row["sample_peak_mz"],
            "match_score": row["match_score"],
        }
        for row in handler.stats
        if "mz" in row
    ]


@pytest.mark.asyncio
async def test_a_tof_fit_ignores_the_minimum_match_score(filestore):
    """The file's axis reads every line 80 ppm high, so each scores at most
    0.2. At a floor of 0.5 the fit keeps the same lines, on the same axis,
    as at 0; the scores are still recorded."""
    filename = support.write_file(
        filestore, support.calibrant_peaks(), stored=support.axis_off(80.0)
    )

    at_zero = await _node_fit(filename, support.params(match_score_min=0.0))
    at_half = await _node_fit(filename, support.params(match_score_min=0.5))

    kept = _kept(at_zero)
    assert [round(line["mz"]) for line in kept] == [62, 79, 81, 125, 188]
    assert all(line["match_score"] <= 0.2 + 1e-9 for line in kept)
    assert _kept(at_half) == kept
    assert at_half.warning == at_zero.warning
    assert at_half.fit_result["mode"] == at_zero.fit_result["mode"]
    np.testing.assert_array_equal(at_half.fit_result["par"], at_zero.fit_result["par"])


@pytest.mark.asyncio
async def test_a_tof_fit_at_the_top_floor_still_fits(filestore):
    """A floor of 1, which no line read off its target reaches, starves no
    TOF fit: the request is accepted and the value is ignored."""
    filename = support.write_file(
        filestore, support.calibrant_peaks(), stored=support.axis_off(80.0)
    )

    handler = await _node_fit(filename, support.params(match_score_min=1.0))

    assert handler.warning != "Not enough calibration peaks"
    assert [round(line["mz"]) for line in _kept(handler)] == [62, 79, 81, 125, 188]


# --- Orbitrap: the floor holds ---


def _peaks(mz_and_height: list[tuple[float, float]]) -> xr.DataArray:
    """Peak heights over three scans, as ``_load_and_filter_peaks`` returns them."""
    mzs = np.array([mz for mz, _ in mz_and_height])
    heights = np.array([height for _, height in mz_and_height])
    return xr.DataArray(
        np.repeat(heights[:, np.newaxis], 3, axis=1),
        dims=("mz", "time"),
        coords={
            "mz": mzs,
            "tof": ("mz", np.zeros(mzs.size)),
            "signal_to_noise": ("mz", np.full(mzs.size, 100.0)),
            "time": np.arange(3.0),
        },
    )


@pytest.mark.parametrize("floor, kept", [(0.0, [100.0, 200.0]), (0.8, [200.0])])
@pytest.mark.asyncio
async def test_an_orbitrap_fit_drops_a_line_under_the_floor(floor, kept):
    """Two ions' main lines, one read on its target (score 1), one 30 ppm
    off (score 0.7, inside the refine window): a floor of 0.8 drops the
    second."""
    isotopes = pd.DataFrame(
        [("ion-a", "C6H13O6+", 100.0, 1.0), ("ion-b", "C12H25O12+", 200.0, 1.0)],
        columns=["target_ion_id", "target_isotope_formula", "mz", "relative_abundance"],
    )
    handler = get_test_calibration_handler("orbitrap", "-")
    handler.params = handler.params.model_copy(update={"match_score_min": floor})
    handler._load_and_filter_peaks = AsyncMock(
        return_value=_peaks([(100.0 * (1 + 30e-6), 900.0), (200.0, 800.0)])
    )

    match_df, good_matches_df = await handler._match_calibration_compounds(isotopes)

    assert match_df["match_score"].tolist() == pytest.approx([0.7, 1.0], abs=1e-6)
    assert good_matches_df["mz"].tolist() == kept


# --- The dialog's read-only search window ---


def test_the_tof_defaults_carry_the_search_window():
    """The TOF defaults name the node's search window, read-only, for the
    calibration dialog; the Orbitrap's, which have the refine window, do not."""
    assert TofCalibrationParams().model_dump()["search_window_ppm"] == (
        calibration_config.TOF_SEARCH_WINDOW_PPM
    )
    assert "search_window_ppm" not in OrbiCalibrationParams().model_dump()


def test_a_request_that_sends_the_search_window_back_is_accepted():
    """The dialog sends its parameters back with the search window in them:
    a fit's parameters do not read it."""
    defaults = TofCalibrationParams().model_dump()

    sent = MzCalibrationParams(**{**defaults, "search_window_ppm": 1.0})
    fit = CalibrationFitParams(**sent.model_dump())

    assert "search_window_ppm" not in sent.model_dump()
    assert "search_window_ppm" not in fit.model_dump()
