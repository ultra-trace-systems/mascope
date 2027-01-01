"""
The TOF node's two models: it keeps mode 0, and compares mode 2 beside it.

The node selects its calibrants under mode 0 as it always did - the 15 ppm
residual rule, the exact subset search for five matches or fewer - and then
fits Tofwerk's three-parameter mode 2, ``i = p1*m^p3 + p2``, to the
calibrants it kept as well. It reads each model at each calibrant ion left
out of its fit, in turn, on four ions or more: the two lines of a bromide
ion read the axis at one place, and one left in would hold it where the
other is read. The record keeps both models' held-out errors.

Since node version 4 (MAS-1805) the node keeps mode 0 for every file,
however the two compare. Versions 2 and 3 kept mode 2 where its held-out
error was the lower by more than 0.5 ppm (MAS-181): a choice made file by
file on the calibrants alone, which put files minutes apart on axes tens of
ppm apart above them. The calibration audit still chooses that way to
reproduce their records (``gain_rule``), and its rule is tested here too.

A fit in one model alone, as the audit asks for, selects its calibrants
under that model too, and a model never takes as few calibrants as it has
parameters: it would fit them exactly, and the subset search, which keeps
the set that agrees with itself best, would keep any such set.

The files are the audit's synthetic TOF file (``tof_audit_support``), with
the peaks on a mode-2 axis bent away from a square root by as much as a
TOF's axis bends across its calibrants: a few ppm.
"""

import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import numpy as np
import pandas as pd
import pytest
import tof_audit_support as support
import xarray as xr

import mascope_file.io as m_io
import mascope_file.name as m_name
from mascope_backend.api.controllers.calibration.lib import calibration_mz_fit
from mascope_backend.api.controllers.calibration.lib import (
    tof_calibration_audit as audit,
)
from mascope_backend.api.controllers.calibration.lib.calibration_mz_fit import (
    TOF_CALIBRATION_NODE_VERSION,
    TofCalibrationHandler,
)
from mascope_backend.db.scripts import recalibrate_tof
from mascope_tofwerk.calibration import mz_calibrate, tof_to_mass


NODE = "mascope_backend.api.controllers.calibration.lib.calibration_mz_fit"

#: Seven lines of six ions: the five below, HSO4- at 97 Th and HSO4-.H2SO4
#: at 195.
SEVEN = support.CALIBRANTS + support.MORE_CALIBRANTS
#: Five lines of four ions: NO3- at 62 Th, Br- at 79 and 81, NO3-.HNO3 at
#: 125 and NO3-.(HNO3)2 at 188.
FIVE = support.CALIBRANTS
#: Four lines of three ions: the five less the trimer at 188 Th.
FOUR = ["NO3", "HN2O6", "Br"]
#: Three lines of three ions: the nitrate series alone.
THREE = ["NO3", "HN2O6", "H2N3O9"]
#: Four lines of four ions, as a nitrate mode's calibrants: NO3- at 61.99
#: Th, NO3-.H2O at 80.00, NO3-.HNO3 at 124.98 and NO3-.(HNO3)2 at 187.98.
NITRATE = ["NO3", "H2NO4", "HN2O6", "H2N3O9"]

#: A bend that mode 0 leaves as a bow of about 3 ppm across the lines, and
#: misses each of the seven by 2.3 ppm on average when fitted on the other
#: ions.
BENT = 0.49997
#: A bend too slight for mode 2 to gain 0.5 ppm on the seven: 0.4.
SLIGHT = 0.499995


@pytest.fixture
def filestore(tmp_path, monkeypatch):
    """A filestore of its own, so no test reads or writes a real one."""
    monkeypatch.setattr(m_name.runtime.meta, "filestore", str(tmp_path))
    monkeypatch.setattr(m_name, "_INSTRUMENT_TYPE", {})
    return tmp_path


def lines(formulas) -> np.ndarray:
    """The exact m/z of the formulas' lines above the abundance floor."""
    isotopes = support.isotopes(formulas)
    return np.sort(isotopes[isotopes.relative_abundance >= 0.15].mz.to_numpy())


def _write(filestore, formulas, axis=None, off=None) -> str:
    """A file with one peak per line, each at the TOF index ``axis`` gives it.

    :param axis: Mode-2 parameters; the support's square-root axis if None
    :param off: How far some peaks sit off that axis, ppm, by whole Th
    """
    return support.write_file(filestore, support.bent_peaks(formulas, axis, off))


async def _fit(filename, formulas, model=None) -> TofCalibrationHandler:
    """The node's handler, fitted on the file under the formulas' lines."""
    handler = TofCalibrationHandler(filename, support.params(), model=model)
    isotopes = support.isotopes(formulas)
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


async def _fit_as_version_3(filename, formulas) -> audit.AuditCalibrationHandler:
    """The audit's handler, fitted on the file as node version 3 fitted it:
    the node's own fit, the model chosen by the gain rule."""
    handler = audit.AuditCalibrationHandler(
        audit.read_stored_peaks(filename),
        support.params(),
        support.isotopes(formulas),
        support.resolution,
        model=None,
        gain_rule=True,
    )
    await handler.fit()
    return handler


def _held_out(handler) -> dict[int, float | None]:
    return {
        entry["mode"]: entry["held_out_ppm"]
        for entry in handler.fitted_on["model"]["compared"]
    }


def _rows(handler) -> list[dict]:
    """The handler's per-calibrant stats, less the summary row."""
    *rows, summary = handler.stats
    assert "mz" not in summary
    return rows


#: The columns of a line's reading and its residual under the fit.
READ = ["mz", "sample_peak_tof", "calibration_mz", "calibration_mz_error"]


def _same_fit(handler, alone) -> None:
    """Two fits of one file alike: parameters, and every line's reading
    and residual (the isotopes' ids are new with each fit)."""
    assert handler.fit_result == alone.fit_result
    pd.testing.assert_frame_equal(
        pd.DataFrame(handler.stats)[READ], pd.DataFrame(alone.stats)[READ]
    )


# --- The node keeps mode 0 ---


@pytest.mark.asyncio
async def test_a_bent_axis_keeps_mode_0_and_records_both_errors(filestore):
    """Mode 2 predicts the seven lines of a bent axis far better than mode 0
    does, and the node keeps mode 0 all the same: the fit mode 0 alone
    makes, with both models' held-out errors in the record."""
    filename = _write(filestore, SEVEN, support.bent_axis(BENT))

    handler = await _fit(filename, SEVEN)
    alone = await _fit(filename, SEVEN, model=0)

    assert handler.warning is None
    assert handler.fit_result["mode"] == 0
    _same_fit(handler, alone)
    assert len(_rows(handler)) == 7
    # Mode 0's bow across the lines
    assert max(abs(row["calibration_mz_error"]) for row in _rows(handler)) > 1.0
    model = handler.fitted_on["model"]
    assert model == {
        "mode": 0,
        "equation": "i = p1*sqrt(m) + p2",
        "compared": model["compared"],
    }
    held_out = _held_out(handler)
    assert list(held_out) == [0, 2]
    assert held_out[0] == pytest.approx(2.29, abs=0.01)
    assert held_out[2] < 1e-3
    assert handler.fitted_on["node_version"] == TOF_CALIBRATION_NODE_VERSION == 4


#: A nitrate file of one instrument, as its mode-0 fit read it: each line's
#: residual in ppm, by its m/z to whole Th. Mode 2 misses each ion, fitted on
#: the other three, by 7.0 ppm on average, and mode 0 by 11.8: nodes of
#: version 2 and 3 fitted the file in mode 2, beside neighbours they fitted
#: in mode 0.
NITRATE_RESIDUALS = {62: 7.9, 80: -4.9, 125: -5.1, 188: 2.9}


@pytest.mark.asyncio
async def test_a_file_mode_2_predicts_better_is_fitted_in_mode_0(filestore):
    filename = _write(filestore, NITRATE, off=NITRATE_RESIDUALS)

    handler = await _fit(filename, NITRATE)
    version_3 = await _fit_as_version_3(filename, NITRATE)

    assert handler.warning is None
    assert handler.fit_result["mode"] == 0
    assert handler.fitted_on["model"]["mode"] == 0
    residuals = {
        round(point["target_mz"]): point["residual_ppm"]
        for point in handler.fitted_on["points"]
    }
    assert residuals == pytest.approx(NITRATE_RESIDUALS, abs=0.1)
    assert all(point["retained"] for point in handler.fitted_on["points"])
    held_out = _held_out(handler)
    assert held_out[0] == pytest.approx(11.8, abs=0.05)
    assert held_out[2] == pytest.approx(7.0, abs=0.05)
    # Version 3 kept the curve
    assert version_3.fit_result["mode"] == 2
    assert version_3.model_comparison == handler.model_comparison


@pytest.mark.asyncio
async def test_a_square_root_axis_keeps_mode_0(filestore):
    """Mode 2 predicts the lines of a square-root axis no better."""
    filename = _write(filestore, SEVEN)

    handler = await _fit(filename, SEVEN)
    alone = await _fit(filename, SEVEN, model=0)

    assert handler.fit_result["mode"] == 0
    _same_fit(handler, alone)
    held_out = _held_out(handler)
    assert held_out[0] < 1e-3
    assert held_out[2] < 1e-3
    assert handler.fitted_on["model"]["mode"] == 0


@pytest.mark.asyncio
async def test_four_ions_are_enough_to_compare(filestore):
    filename = _write(filestore, FIVE, support.bent_axis(BENT))

    handler = await _fit(filename, FIVE)

    assert len(_rows(handler)) == 5
    assert handler.fit_result["mode"] == 0
    held_out = _held_out(handler)
    assert held_out[0] > 2.0
    assert held_out[2] < 1e-3


@pytest.mark.parametrize(
    "formulas", [FOUR, THREE], ids=["four lines of three ions", "three lines"]
)
@pytest.mark.asyncio
async def test_three_ions_are_not_compared(filestore, formulas):
    """Left one ion out of three, mode 2 would have its three parameters to
    fit at two places on the axis: the record compares nothing, however bent
    the axis."""
    filename = _write(filestore, formulas, support.bent_axis(BENT))

    handler = await _fit(filename, formulas)

    assert len(_rows(handler)) == len(lines(formulas))
    assert handler.fit_result["mode"] == 0
    assert handler.fitted_on["model"]["compared"] is None
    assert "min_gain_ppm" not in handler.fitted_on["model"]


#: Five bromide ions, Br-.(H2O)n for n = 0 to 4: ten lines in pairs 2 Th
#: apart.
BROMIDE = ["Br", "H2OBr", "H4O2Br", "H6O3Br", "H8O4Br"]


@pytest.mark.asyncio
async def test_an_ion_is_held_out_with_both_its_lines(filestore):
    """Bromide ions on a square-root axis, each read a few ppm off as a
    scatter of peaks reads. Leaving out one line of a pair would read the
    axis where its partner, still fitted, holds it, and mode 2 would seem to
    predict the pair better than it does: held out by the line, it gains
    more than version 3's 0.5 ppm here. Held out by the ion, it predicts
    them worse than mode 0, and version 3 kept mode 0 too."""
    off = {}
    for formula, ppm in zip(BROMIDE, [-2.7, -0.9, 2.6, 1.7, 0.3]):
        for mz in lines([formula]):
            off[round(mz)] = ppm
    filename = _write(filestore, BROMIDE, off=off)

    handler = await _fit(filename, BROMIDE)
    version_3 = await _fit_as_version_3(filename, BROMIDE)

    assert len(_rows(handler)) == 10
    held_out = _held_out(handler)
    assert held_out[2] > held_out[0]
    assert handler.fit_result["mode"] == 0
    assert version_3.fit_result == handler.fit_result

    retained = pd.DataFrame(_rows(handler))
    by_line = retained.assign(target_ion_id=[f"line-{i}" for i in range(10)])
    line_held_out = {mode: handler._held_out_error(by_line, mode) for mode in (0, 2)}
    assert line_held_out[0] - line_held_out[2] > audit.GAIN_RULE_MIN_GAIN_PPM


@pytest.mark.parametrize(
    "failing_mode, held_out_fit, every",
    [(2, False, True), (2, True, True), (2, True, False), (0, True, True)],
    ids=[
        "mode 2 on them all",
        "mode 2 held out",
        "one mode 2 held out",
        "mode 0 held out",
    ],
)
@pytest.mark.asyncio
async def test_a_fit_that_fails_costs_the_comparison_only(
    filestore, failing_mode, held_out_fit, every
):
    """A least-squares failure in the comparison costs the model its
    held-out error, not the file its fit: mode 0's, made before it, stays.
    One held-out fit that fails is enough: the model is not judged on the
    ions whose fits did not fail."""
    filename = _write(filestore, FIVE, support.bent_axis(BENT))
    alone = await _fit(filename, FIVE, model=0)
    calls = []
    failed = []

    def fit(tof, mz, exact, mode=0):
        calls.append(mode)
        # Every fit of all five lines comes before the held-out ones
        failing = mode == failing_mode and (len(tof) < 5) == held_out_fit
        if failing and (every or not failed):
            failed.append(len(tof))
            raise ValueError("Calibration failed: no convergence")
        return mz_calibrate(tof, mz, exact, mode=mode)

    with patch(f"{NODE}.mz_calibrate", fit):
        handler = await _fit(filename, FIVE)

    assert 2 in calls
    assert handler.error is None
    assert handler.fit_result == alone.fit_result
    held_out = _held_out(handler)
    assert held_out[failing_mode] is None
    other = 0 if failing_mode == 2 else 2
    assert held_out[other] == (
        pytest.approx(3.64, abs=0.01) if other == 0 else pytest.approx(0, abs=1e-3)
    )


def test_a_held_out_line_read_at_no_mass_fails_the_model():
    """A fit whose offset lies past a held-out line's index reads it at no
    mass: the model has no held-out error, rather than a NaN one."""
    mz = np.array([41.039, 59.073, 86.096, 148.144, 228.196])
    retained = _calibrants([2832.0, -150.0, 0.4995], mz)
    handler = TofCalibrationHandler("file", support.params())
    beyond = {"mode": 2, "par": [2832.0, 1e9, 0.4995]}

    with patch.object(handler, "_fit_matches", return_value=(beyond, {})):
        assert handler._held_out_error(retained, 2) is None
    assert handler._held_out_error(retained, 2) < 1e-3


def _calibrants(axis: list[float], mz: np.ndarray) -> pd.DataFrame:
    """Matched calibrants on a mode-2 axis, as the selection hands them on."""
    p1, p2, p3 = axis
    return pd.DataFrame(
        {
            "mz": mz,
            "sample_peak_mz": mz,
            "sample_peak_tof": p1 * mz**p3 + p2,
            "target_ion_id": [f"ion-{i}" for i in range(mz.size)],
        }
    )


def _no_file_as_version_3() -> audit.AuditCalibrationHandler:
    """The audit's handler under the gain rule, for a call that reads no
    file."""
    stored = audit.StoredPeaks(
        filename="file", peaks=xr.Dataset(), scan_times=np.array([])
    )
    return audit.AuditCalibrationHandler(
        stored,
        support.params(),
        support.isotopes(),
        support.resolution,
        model=None,
        gain_rule=True,
    )


@pytest.mark.parametrize(
    "offset, version_3_kept", [(-150.0, 2), (150.0, 0)], ids=["before", "past"]
)
def test_mode_2_has_an_error_only_where_the_axis_starts_after_its_offset(
    offset, version_3_kept
):
    """An offset p2 past index 0 leaves the first samples of the axis with
    no mass under mode 2: such a fit has no held-out error, and version 3
    did not keep it, however it compared. The node keeps mode 0 either
    way."""
    mz = np.array([41.039, 59.073, 86.096, 148.144, 228.196])
    axis = [2832.0, offset, 0.4995]
    retained = _calibrants(axis, mz)
    node = TofCalibrationHandler("file", support.params())
    version_3 = _no_file_as_version_3()
    mode0, _ = node._fit_matches(retained)

    fit, chosen, compared = node._choose_model(mode0, retained)
    kept, kept_chosen, kept_compared = version_3._choose_model(mode0, retained)

    assert fit is mode0
    assert chosen is retained
    held_out = {entry["mode"]: entry["held_out_ppm"] for entry in compared}
    assert held_out[0] > 1.0
    assert (held_out[2] is None) == (offset > 0)
    assert kept_compared == compared
    assert kept["mode"] == version_3_kept
    if version_3_kept == 2:
        assert kept_chosen.calibration_mz_error.abs().max() < 1e-3
    else:
        assert kept_chosen is retained


@pytest.mark.parametrize(
    "par, whole",
    [
        ([2832.0, -1.0, 0.5], True),
        ([2832.0, 0.0, 0.5], False),
        ([-2832.0, -1.0, 0.5], False),
        ([2832.0, -1.0, 0.0], False),
    ],
    ids=["offset before index 0", "offset at it", "p1 negative", "p3 zero"],
)
def test_a_mode_2_axis_starts_after_its_offset(par, whole):
    assert calibration_mz_fit._axis_starts_after_its_offset({"par": par}) is whole


# --- Node versions 2 and 3's choice, as the audit reproduces it ---


@pytest.mark.asyncio
async def test_version_3_fitted_a_bent_axis_in_mode_2(filestore):
    axis = support.bent_axis(BENT)
    filename = _write(filestore, SEVEN, axis)

    version_3 = await _fit_as_version_3(filename, SEVEN)
    node = await _fit(filename, SEVEN)

    assert version_3.warning is None
    assert version_3.fit_result["mode"] == 2
    np.testing.assert_allclose(version_3.fit_result["par"], axis, rtol=1e-6)
    # Its own residuals are the stats, not mode 0's
    rows = _rows(version_3)
    assert len(rows) == 7
    assert max(abs(row["calibration_mz_error"]) for row in rows) < 1e-3
    assert abs(version_3.stats[-1]["calibration_mz_error"]) < 1e-3
    assert max(abs(p["residual_ppm"]) for p in version_3.fitted_on["points"]) < 1e-3
    assert version_3.fitted_on["model"]["mode"] == 2
    assert version_3.fitted_on["model"]["equation"] == "i = p1*m^p3 + p2"
    # Chosen on the comparison the node records
    assert version_3.model_comparison == node.model_comparison


@pytest.mark.asyncio
async def test_version_3_kept_mode_2_only_for_more_than_the_gain(filestore):
    filename = _write(filestore, SEVEN, support.bent_axis(BENT))
    held_out = _held_out(await _fit(filename, SEVEN))
    gain = held_out[0] - held_out[2]
    assert audit.GAIN_RULE_MIN_GAIN_PPM == 0.5

    with patch.object(audit, "GAIN_RULE_MIN_GAIN_PPM", gain - 0.01):
        assert (await _fit_as_version_3(filename, SEVEN)).fit_result["mode"] == 2
    with patch.object(audit, "GAIN_RULE_MIN_GAIN_PPM", gain):
        assert (await _fit_as_version_3(filename, SEVEN)).fit_result["mode"] == 0
    with patch.object(audit, "GAIN_RULE_MIN_GAIN_PPM", gain + 0.01):
        kept = await _fit_as_version_3(filename, SEVEN)
    assert kept.fit_result["mode"] == 0
    # Compared all the same
    assert _held_out(kept) == held_out


@pytest.mark.asyncio
async def test_version_3_kept_mode_0_on_a_slight_bend(filestore):
    """Mode 2 would gain 0.4 ppm on these seven lines: less than 0.5."""
    filename = _write(filestore, SEVEN, support.bent_axis(SLIGHT))

    version_3 = await _fit_as_version_3(filename, SEVEN)

    held_out = _held_out(version_3)
    assert 0.3 < held_out[0] - held_out[2] < audit.GAIN_RULE_MIN_GAIN_PPM
    assert version_3.fit_result["mode"] == 0


@pytest.mark.asyncio
async def test_version_3_compared_on_four_ions(filestore):
    filename = _write(filestore, FIVE, support.bent_axis(BENT))

    version_3 = await _fit_as_version_3(filename, FIVE)

    assert len(_rows(version_3)) == 5
    assert version_3.fit_result["mode"] == 2


@pytest.mark.asyncio
async def test_version_3_fitted_mode_2_to_the_calibrants_mode_0_selects(filestore):
    """HSO4-.H2SO4 at 195 Th 40 ppm off: the search finds no peak of it on
    the axis the other six lines agree on under mode 0, and mode 2 is fitted
    and compared on those six."""
    filename = _write(filestore, SEVEN, support.bent_axis(BENT), off={195: 40.0})

    version_3 = await _fit_as_version_3(filename, SEVEN)

    assert version_3.fit_result["mode"] == 2
    rows = _rows(version_3)
    assert [round(row["mz"]) for row in rows] == [62, 79, 81, 97, 125, 188]
    points = version_3.fitted_on["points"]
    assert [point["retained"] for point in points] == [True] * 6
    np.testing.assert_allclose(
        version_3.fit_result["par"],
        mz_calibrate(
            [row["sample_peak_tof"] for row in rows],
            [row["sample_peak_mz"] for row in rows],
            [row["mz"] for row in rows],
            mode=2,
        )[0]["par"],
        rtol=1e-12,
    )


@pytest.mark.parametrize("model", [0, 2])
def test_the_gain_rule_chooses_only_the_node_own_model(model):
    stored = audit.StoredPeaks(
        filename="file", peaks=xr.Dataset(), scan_times=np.array([])
    )
    with pytest.raises(ValueError, match=f"mode {model} was asked for alone"):
        audit.AuditCalibrationHandler(
            stored,
            support.params(),
            support.isotopes(),
            support.resolution,
            model=model,
            gain_rule=True,
        )


# --- A fit in one model alone ---


@pytest.mark.asyncio
async def test_mode_2_alone_selects_under_mode_2(filestore):
    """Five lines on a bent axis, one 40 ppm off: the search leaves it out,
    and mode 2 alone keeps the four, which it fits exactly."""
    axis = support.bent_axis(BENT)
    filename = _write(filestore, FIVE, axis, off={125: 40.0})

    handler = await _fit(filename, FIVE, model=2)

    assert handler.fit_result["mode"] == 2
    assert [round(row["mz"]) for row in _rows(handler)] == [62, 79, 81, 188]
    np.testing.assert_allclose(handler.fit_result["par"], axis, rtol=1e-6)
    # Nothing compared: the model was asked for
    assert handler.fitted_on["model"]["compared"] is None


@pytest.mark.asyncio
async def test_mode_2_alone_never_keeps_an_exact_three_point_fit(filestore):
    """Four lines, one 40 ppm off: the search finds the other three. Mode 2
    fits any three exactly, so they would agree with each other perfectly
    whatever peaks they sat on. A mode-2 fit takes four calibrants at least,
    so it fits nothing, where mode 0 keeps the three that agree."""
    filename = _write(filestore, FOUR, support.bent_axis(BENT), off={81: 40.0})

    alone = await _fit(filename, FOUR, model=2)
    node = await _fit(filename, FOUR)
    with patch.dict(calibration_mz_fit.TOF_MINIMUM_CALIBRATION_POINTS, {2: 3}):
        exact = await _fit(filename, FOUR, model=2)

    assert alone.fit_result is None
    assert alone.warning == "Not enough calibration peaks"
    assert node.fit_result["mode"] == 0
    assert [round(row["mz"]) for row in _rows(node)] == [62, 79, 125]
    assert node.fitted_on["model"]["compared"] is None
    # What the minimum keeps out: three lines fitted exactly
    assert exact.fit_result["mode"] == 2
    assert len(_rows(exact)) == 3
    assert max(abs(row["calibration_mz_error"]) for row in _rows(exact)) < 1e-6


@pytest.mark.asyncio
async def test_mode_2_alone_needs_four_calibrants(filestore):
    filename = _write(filestore, THREE, support.bent_axis(BENT))

    alone = await _fit(filename, THREE, model=2)

    assert alone.fit_result is None
    assert alone.warning == "Not enough calibration peaks"


def test_each_model_takes_one_calibrant_more_than_its_parameters():
    assert calibration_mz_fit.TOF_MINIMUM_CALIBRATION_POINTS == {0: 3, 2: 4}
    node = TofCalibrationHandler("file", support.params())
    alone = TofCalibrationHandler("file", support.params(), model=2)
    assert node._minimum_calibration_points == 3
    assert alone._minimum_calibration_points == 4
    assert list(node._candidate_subset_sizes(5)) == [4, 3]
    assert list(alone._candidate_subset_sizes(5)) == [4]
    assert list(alone._candidate_subset_sizes(4)) == []


def test_a_model_the_node_does_not_fit_is_refused():
    with pytest.raises(ValueError, match="Model 5 cannot be fitted; fittable: 0, 2"):
        TofCalibrationHandler("file", support.params(), model=5)


# --- A mode-2 record on the file ---


def _applicable(filestore, filename: str = support.FILENAME) -> str:
    """The bent file of :data:`SEVEN`, with the scan periods a sum signal is
    read with, as a converted TofDaq file has them."""
    support.write_file(
        filestore,
        support.bent_peaks(SEVEN, support.bent_axis(BENT)),
        filename=filename,
    )
    periods = xr.Dataset(
        {"signal_period": ("time", np.ones(support.N_SCANS))},
        coords={"time": np.arange(support.N_SCANS, dtype=np.float64)},
    )
    periods.to_zarr(
        os.path.join(
            m_name.parse_path_from_item_filename(filename), "signal_period.zarr"
        ),
        mode="w",
        consolidated=True,
    )
    return filename


def _on_disk(filename) -> dict:
    """What an apply writes: the record and range in ``.props``, and the m/z
    of the signal's axis and of the stored peaks."""
    props = m_io.read_props(filename)
    return {
        "record": props["mz_calibration"],
        "range": list(props["range"]),
        "axis": m_io.load_coord(filename, "signal", "mz"),
        "peaks": m_io.load_coord(filename, "peak_timeseries", "mz"),
    }


@pytest.mark.asyncio
async def test_a_mode_2_record_applies_and_a_mode_0_one_takes_it_back(filestore):
    """A TOF fit is absolute: the axis is recomputed from the TOF index on
    every apply, whatever the model. A mode-2 record, as node version 3
    fitted the file, sets the axis it says, once or twice alike, and a
    mode-0 record applied after it sets the axis it would have set had mode
    2 never been applied."""
    filename = _applicable(filestore)
    fresh = _applicable(filestore, "AuditTof_2026.10.20_13h00m00s_fresh")
    mode2 = (await _fit_as_version_3(filename, SEVEN)).fit_result
    assert mode2["mode"] == 2
    mode0 = (await _fit(filename, SEVEN, model=0)).fit_result
    tofs = m_io.load_coord(filename, "peak_timeseries", "tof")
    n_samples = m_io.load_coord(filename, "signal", "mz").size

    await TofCalibrationHandler(filename).apply(mode2)
    once = _on_disk(filename)
    await TofCalibrationHandler(filename).apply(mode2)
    twice = _on_disk(filename)

    axis = tof_to_mass(np.arange(n_samples), 2, mode2["par"])
    assert np.all(np.isfinite(axis)) and np.all(np.diff(axis) > 0)
    np.testing.assert_array_equal(once["axis"], axis)
    np.testing.assert_array_equal(once["peaks"], tof_to_mass(tofs, 2, mode2["par"]))
    assert once["range"] == [axis[0], axis[-1]]
    assert once["record"] == mode2
    for key in ("axis", "peaks"):
        np.testing.assert_array_equal(twice[key], once[key])
    assert twice["range"] == once["range"]
    # The peaks sit where the bent axis put them
    np.testing.assert_allclose(sorted(once["peaks"]), lines(SEVEN), rtol=1e-9)

    await TofCalibrationHandler(filename).apply(mode0)
    await TofCalibrationHandler(fresh).apply(mode0)
    back, direct = _on_disk(filename), _on_disk(fresh)
    for key in ("axis", "peaks"):
        np.testing.assert_array_equal(back[key], direct[key])
    assert back["range"] == direct["range"]
    assert back["record"] == mode0


#: The collection a fit's record names, as the re-calibration's target does.
COLLECTION = {"id": "collection", "isotopes_sha256": "abc"}


@pytest.mark.asyncio
async def test_a_version_3_curve_is_off_target_and_refitted_in_mode_0(filestore):
    """The record a version-3 node stored for the bent file, in mode 2, is
    off the re-calibration's target by its node version alone, and the
    refit the run would apply is mode 0's, stamped with this version, with
    both models compared."""
    filename = _applicable(filestore)
    version_3 = await _fit_as_version_3(filename, SEVEN)
    record = {
        **version_3.fit_result,
        "status": "ok",
        "verified": True,
        "quality": {"collection": COLLECTION, "node_version": 3},
    }
    target = {"collection": COLLECTION, "node_version": TOF_CALIBRATION_NODE_VERSION}
    assert record["mode"] == 2
    assert not recalibrate_tof.on_target(record, target)
    assert recalibrate_tof.on_target(
        {**record, "quality": {**record["quality"], "node_version": 4}}, target
    )

    mode = recalibrate_tof.ModeTarget(
        mode=SimpleNamespace(ionization_mode_polarity="-"),
        params=support.params(),
        isotopes=support.isotopes(SEVEN),
        target=target,
    )
    candidate = SimpleNamespace(filename=filename)
    with patch.object(
        recalibrate_tof,
        "read_instrument_functions",
        AsyncMock(return_value=({}, support.resolution)),
    ):
        refit = await recalibrate_tof.dry_fit(candidate, mode)

    alone = await _fit(filename, SEVEN, model=0)
    assert refit.fit == {"mode": 0, "par": alone.fit_result["par"]}
    assert refit.quality["node_version"] == TOF_CALIBRATION_NODE_VERSION
    assert refit.quality["model"]["mode"] == 0
    assert refit.quality["model"]["compared"] == version_3.model_comparison
