"""
A TOF file is fitted at its own m/z error tolerance only (MAS-1765).

On a TOF the tolerance is also how closely the calibrants must agree on one
axis: the calibrant search counts the ions within it of each axis, and the
residual rule drops a line further off. The automatic calibration used to
retry a file with too few calibrants at twice the tolerance, up to 960 ppm,
and at 120 ppm a peak that is no calibrant's passed as the third ion of a
fit. Since the search covers a drifted axis by itself (node version 3), a
retry could only do that.

These tests run the node itself on a sample file on disk
(``tof_audit_support``): through ingest's loop (``calibrate_with_retry``,
the calibration controller and the node, with the database and the apply
stubbed), and through the TOF re-calibration's dry run (``dry_fit``, with
the audit's read-only handler).
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import tof_audit_support as support

import mascope_file.name as m_name
from mascope_backend.api.controllers.calibration.lib import (
    tof_calibration_audit as audit,
)
from mascope_backend.api.controllers.calibration.lib.calibration_mz_fit import (
    TofCalibrationHandler,
)
from mascope_backend.api.controllers.sample.files.process.service import (
    calibrate_with_retry,
)
from mascope_backend.api.controllers.sample.lib.fetch_affected_sample_data import (
    AffectedSampleData,
)
from mascope_backend.db.scripts import recalibrate_tof as script


_CTRL = "mascope_backend.api.controllers.calibration.calibration_controller"
_SVC = "mascope_backend.api.controllers.sample.files.process.service"
NODE = "mascope_backend.api.controllers.calibration.lib.calibration_mz_fit"

#: The mode's set: NO3-, NO3-.HNO3 and a doubly 15N-labelled HO6[15N]2- at
#: m/z 126.978, which a file recorded without the labelled reagent lacks.
LABELLED_SET = ["NO3", "HN2O6", "HO6^N2"]


@pytest.fixture
def filestore(tmp_path, monkeypatch):
    """A filestore of its own, so no test reads or writes a real one."""
    monkeypatch.setattr(m_name.runtime.meta, "filestore", str(tmp_path))
    monkeypatch.setattr(m_name, "_INSTRUMENT_TYPE", {})
    return tmp_path


def _line(isotopes, formula: str) -> float:
    """The m/z of an ion's main line."""
    ion = isotopes[isotopes.target_ion_formula == formula]
    return float(ion.loc[ion.relative_abundance.idxmax(), "mz"])


def _unlabelled_file(filestore) -> str:
    """The case seen on an internal TOF: NO3- read 3.5 ppm high and
    NO3-.HNO3 2.2 ppm low by the file's own axis, and no labelled line, but
    a fainter peak of something else 101 ppm above where it would be."""
    isotopes = support.isotopes(LABELLED_SET)
    peaks = [
        {"mz": _line(isotopes, "NO3-"), "ppm": 3.5, "snr": 80.0},
        {"mz": _line(isotopes, "HN2O6-"), "ppm": -2.2, "snr": 80.0},
        {
            "mz": _line(isotopes, "HO6^N2-"),
            "ppm": 101.3,
            "snr": 20.0,
            "area": 20.0,
        },
    ]
    return support.write_file(filestore, peaks, stored=support.TRUE_FIT)


def _drifted_file(filestore) -> str:
    """Three ions on their own lines, and the file's axis 245 ppm off: more
    than the tolerance, inside the search's first 250 ppm."""
    return support.write_file(
        filestore,
        support.calibrant_peaks(["NO3", "HN2O6", "H2N3O9"]),
        stored=support.axis_off(245.0),
    )


class _Session:
    """A database session that knows the sample's ionization mode."""

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, _model, _key):
        return SimpleNamespace(
            ionization_mode_id="im-1",
            calibration_collection_id="collection",
            ionization_mechanism_ids=[support.RADICAL_ANION.ionization_mechanism_id],
            ionization_mode_polarity="-",
        )


async def _ingest(filename: str, isotopes):
    """Calibrate a file as the pipeline does, with the node on the file.

    The calibration controller and the node run as they are; the database
    reads, the notifications and the apply are stubbed. Returns the
    outcome, the apply, the failure recorder, the user notifier and the
    tolerance of each attempt the node made.
    """
    sample = SimpleNamespace(
        sample_item_id="si-1",
        sample_item_name="sample 1",
        sample_file_id="sf-1",
        filename=filename,
        instrument=m_name.get_instrument_name(filename),
        ionization_mode_id="im-1",
    )
    tolerances = []
    node_fit = TofCalibrationHandler.fit

    async def fit(handler):
        tolerances.append(handler.params.mz_error_tolerance)
        await node_fit(handler)

    apply = AsyncMock()
    recorder = AsyncMock()
    notifier = AsyncMock()
    with (
        patch(f"{_CTRL}.move_to_current_versions", AsyncMock()),
        patch(f"{_CTRL}.fetch_sample", AsyncMock(return_value=sample)),
        patch(
            f"{_CTRL}.fetch_affected_sample_data",
            AsyncMock(return_value=AffectedSampleData(["si-1"], ["sb-1"], [], [])),
        ),
        patch(f"{_CTRL}.async_session", _Session),
        patch(f"{_CTRL}.send_progress_user_notification", AsyncMock()),
        patch(f"{_CTRL}.calibration_mz_apply", apply),
        patch("mascope_backend.api.lib.api_features.handle_notifications", AsyncMock()),
        patch.object(
            TofCalibrationHandler,
            "_resolve_calibration_isotopes",
            AsyncMock(return_value=isotopes.drop(columns="ion_label")),
        ),
        patch(
            f"{NODE}.read_instrument_functions",
            AsyncMock(return_value=({}, support.resolution)),
        ),
        patch.object(TofCalibrationHandler, "fit", fit),
        patch(f"{_SVC}._record_calibration_failure", recorder),
        patch(f"{_SVC}.emit_user_notification", notifier),
    ):
        outcome = await calibrate_with_retry(
            sample={
                "sample_item_id": "si-1",
                "sample_item_name": "sample 1",
                "filename": filename,
            },
            sample_file_id="sf-1",
            user_id=1,
            process_id="pipeline",
        )
    return SimpleNamespace(
        outcome=outcome,
        apply=apply,
        recorder=recorder,
        notifier=notifier,
        tolerances=tolerances,
    )


@pytest.mark.asyncio
async def test_a_wrong_peak_does_not_pass_as_the_missing_third_calibrant(filestore):
    """Two of the three ions a mode-0 fit needs, at 15 ppm: not enough
    calibration peaks, and nothing is applied. Widened to 120 ppm, the peak
    near the labelled line used to pass as it, and the fit moved the axis by
    tens of ppm on a peak that is no calibrant's."""
    filename = _unlabelled_file(filestore)
    before = support.snapshot(filestore)

    seen = await _ingest(filename, support.isotopes(LABELLED_SET))

    assert seen.tolerances == [15.0]
    seen.apply.assert_not_awaited()
    assert seen.outcome.verified is False
    assert seen.outcome.fault is False
    assert seen.outcome.reason == (
        "The m/z calibration failed: Not enough calibration peaks."
    )
    # The failure is recorded once, at the tolerance the file was fitted at
    seen.recorder.assert_awaited_once()
    assert seen.recorder.await_args.kwargs == {
        "attempts": 1,
        "mz_error_tolerance": 15.0,
    }
    # The file keeps the axis it has: nothing of it was written
    assert support.snapshot(filestore) == before
    # One report, which claims no attempts and no wider tolerance
    seen.notifier.assert_awaited_once()
    message = seen.notifier.await_args.args[0].message
    assert "Not enough calibration peaks" in message
    assert "after" not in message
    assert "widened" not in message


@pytest.mark.asyncio
async def test_a_drifted_axis_is_fitted_at_the_first_attempt(filestore):
    """The search covers the drift, not the tolerance: three true calibrants
    on an axis 245 ppm off are found and fitted at 15 ppm."""
    filename = _drifted_file(filestore)

    seen = await _ingest(filename, support.isotopes(["NO3", "HN2O6", "H2N3O9"]))

    assert seen.tolerances == [15.0]
    seen.apply.assert_awaited_once()
    fit = seen.apply.await_args.kwargs["fit"]
    assert fit["quality"]["mz_error_tolerance"] == 15.0
    assert fit["quality"]["n_ions"] == 3
    assert fit["quality"]["search"]["window_ppm"] == 250.0
    assert fit["par"][0] == pytest.approx(support.TRUE_FIT["par"][0], rel=1e-9)
    seen.recorder.assert_not_awaited()


def _dry_target(isotopes) -> script.ModeTarget:
    return script.ModeTarget(
        mode=SimpleNamespace(
            ionization_mode_id="im-1",
            ionization_mode_name="Nitrate",
            ionization_mode_polarity="-",
        ),
        params=support.params(),
        isotopes=isotopes,
        target={"collection": {"id": "collection"}},
    )


def _dry_candidate(filename: str) -> script.Candidate:
    return script.Candidate(
        sample_file_id="sf-1",
        filename=filename,
        acquired=None,
        record=None,
        range=[10.0, 300.0],
        instrument_function_id="if-1",
        samples=(),
    )


async def _dry_fit(filename: str, isotopes) -> script.DryFit:
    """The re-calibration's dry run of the file, with the audit's handler."""
    tolerances = []
    audit_fit = audit.AuditCalibrationHandler.fit

    async def fit(handler):
        tolerances.append(handler.params.mz_error_tolerance)
        await audit_fit(handler)

    with (
        patch.object(
            script,
            "read_instrument_functions",
            AsyncMock(return_value=({}, support.resolution)),
        ),
        patch.object(audit.AuditCalibrationHandler, "fit", fit),
    ):
        result = await script.dry_fit(
            _dry_candidate(filename), _dry_target(isotopes.drop(columns="ion_label"))
        )
    result.tolerances = tolerances
    return result


@pytest.mark.asyncio
async def test_the_dry_run_does_not_take_the_wrong_peak_either(filestore):
    filename = _unlabelled_file(filestore)

    result = await _dry_fit(filename, support.isotopes(LABELLED_SET))

    assert result.tolerances == [15.0]
    assert (result.fit, result.attempts) == (None, 1)
    assert result.reason == "Not enough calibration peaks"


@pytest.mark.asyncio
async def test_the_dry_run_fits_a_drifted_axis_at_the_first_attempt(filestore):
    filename = _drifted_file(filestore)

    result = await _dry_fit(filename, support.isotopes(["NO3", "HN2O6", "H2N3O9"]))

    assert result.tolerances == [15.0]
    assert result.attempts == 1
    assert result.quality["mz_error_tolerance"] == 15.0
    assert result.quality["n_ions"] == 3
    assert result.fit["par"][0] == pytest.approx(support.TRUE_FIT["par"][0], rel=1e-9)
