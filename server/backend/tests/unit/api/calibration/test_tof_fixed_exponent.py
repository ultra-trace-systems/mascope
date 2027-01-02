"""
The TOF calibration node on an instrument whose exponent is fixed (MAS-2006).

The curve of a TOF is ``i = p1 * m**p3 + p2``, and ``p3`` is the
instrument's: a few hundred-thousandths off a square root's 0.5 on some. Set
on the instrument, every fit of its files holds it and fits p1 and p2: the
calibrants are searched for, selected and fitted on that curve, on the square
root's three points from three ions, and the record says which value was held.
Without one nothing changes, which the rest of the TOF tests pin.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import numpy as np
import pytest
import pytest_asyncio
import tof_audit_support as support

import mascope_file.name as m_name
from mascope_backend.api.controllers.calibration import calibration_controller
from mascope_backend.api.controllers.calibration.lib import (
    tof_calibrant_search,
)
from mascope_backend.api.controllers.calibration.lib import (
    tof_calibration_audit as audit,
)
from mascope_backend.api.controllers.calibration.lib.calibration_mz_fit import (
    TOF_CALIBRATION_NODE_VERSION,
    TofCalibrationHandler,
    calibration_quality_issues,
    fit_quality,
    recorded_fixed_p3,
)
from mascope_backend.api.models.calibration.calibration_pydantic_model import (
    MzCalibrationParams,
)
from mascope_backend.db import Instrument
from mascope_backend.db.id import gen_id
from mascope_tofwerk.calibration import tof_to_mass


NODE = "mascope_backend.api.controllers.calibration.lib.calibration_mz_fit"

#: Seven lines of six ions, NO3- at 62 Th to HSO4-.H2SO4 at 195.
SEVEN = support.CALIBRANTS + support.MORE_CALIBRANTS
#: Three lines of three ions: NO3- and its two nitric acid clusters.
THREE = ["NO3", "HN2O6", "H2N3O9"]
#: Two lines of two ions.
TWO = ["NO3", "HN2O6"]

P3 = 0.50003


@pytest.fixture
def filestore(tmp_path, monkeypatch):
    """A filestore of its own, so no test reads or writes a real one."""
    monkeypatch.setattr(m_name.runtime.meta, "filestore", str(tmp_path))
    monkeypatch.setattr(m_name, "_INSTRUMENT_TYPE", {})
    return tmp_path


def _write(filestore, formulas, p3=P3, off=None) -> str:
    """A file with one peak per line, on a curve of this exponent."""
    return support.write_file(
        filestore, support.bent_peaks(formulas, support.bent_axis(p3), off)
    )


def _patched(formulas):
    """The database's answers: the formulas' isotopes, and the instrument's
    resolution function."""
    isotopes = support.isotopes(formulas)
    return (
        patch.object(
            TofCalibrationHandler,
            "_resolve_calibration_isotopes",
            AsyncMock(return_value=isotopes.drop(columns="ion_label")),
        ),
        patch(
            f"{NODE}.read_instrument_functions",
            AsyncMock(return_value=({}, support.resolution)),
        ),
    )


async def _fit(filename, formulas, fixed_p3=P3, model=None) -> TofCalibrationHandler:
    """The node's handler, fitted on the file under the formulas' lines."""
    handler = TofCalibrationHandler(
        filename, support.params(fixed_p3=fixed_p3), model=model
    )
    isotopes, functions = _patched(formulas)
    with isotopes, functions:
        await handler.fit()
    return handler


def _issues(handler) -> list[str]:
    """The codes of what the quality bar finds in the handler's fit."""
    quality = fit_quality(handler.stats, handler.params)
    quality.update(handler.fitted_on)
    return [
        issue["code"] for issue in calibration_quality_issues(quality, handler.filename)
    ]


def _error_at(handler, mz: np.ndarray, p3: float) -> np.ndarray:
    """How far the fit puts an ion of each m/z from it, in ppm, for a file
    on the curve of this exponent."""
    p1, p2, _ = support.bent_axis(p3)
    fit = handler.fit_result
    return (tof_to_mass(p1 * mz**p3 + p2, fit["mode"], fit["par"]) / mz - 1) * 1e6


# --- The axis ---


@pytest.mark.parametrize("p3", [0.49998, 0.50003, 0.500035])
@pytest.mark.asyncio
async def test_the_axis_holds_at_two_and_three_times_the_heaviest_calibrant(
    filestore, p3
):
    """The lines end at 195 Th, each read up to a ppm off its place. On the
    instrument's curve an ion at 390 or 585 Th is read within 4 ppm; on the
    square root it is 9 ppm out or more, which no calibrant shows."""
    rng = np.random.default_rng(2006)
    far = np.array([2.0, 3.0]) * 195.0
    held, root = [], []
    for _ in range(4):
        off = dict(
            zip([62, 79, 81, 97, 125, 188, 195], rng.uniform(-1.0, 1.0, 7), strict=True)
        )
        filename = _write(filestore, SEVEN, p3, off)
        held.append(_error_at(await _fit(filename, SEVEN, p3), far, p3))
        root.append(_error_at(await _fit(filename, SEVEN, None), far, p3))

    assert np.abs(held).max() < 4.0
    assert np.abs(np.median(held, axis=0)).max() < 2.0
    assert np.abs(root)[:, 1].min() > 9.0


@pytest.mark.asyncio
async def test_the_fit_is_a_mode_2_one_with_p3_as_given(filestore):
    """On a file that lies on the curve, p1 and p2 come back with it, and p3
    is the instrument's value to the last bit."""
    filename = _write(filestore, SEVEN)

    handler = await _fit(filename, SEVEN)

    assert handler.warning is None and handler.error is None
    assert handler.fit_result["mode"] == 2
    assert handler.fit_result["par"][2] == P3
    np.testing.assert_allclose(
        handler.fit_result["par"], support.bent_axis(P3), rtol=1e-9
    )
    assert all(
        abs(point["residual_ppm"]) < 1e-3 for point in handler.fitted_on["points"]
    )


@pytest.mark.asyncio
async def test_a_file_off_the_curve_does_not_bend_it(filestore):
    """A file on a square root, an instrument with another exponent: p3 stays
    and the calibrants show the misfit."""
    filename = _write(filestore, SEVEN, p3=0.5)

    handler = await _fit(filename, SEVEN, 0.49997)

    assert handler.fit_result["par"][2] == 0.49997
    assert max(abs(p["residual_ppm"]) for p in handler.fitted_on["points"]) > 1.0


# --- The record ---


@pytest.mark.asyncio
async def test_the_record_says_p3_was_fixed_and_how_well_it_predicts(filestore):
    filename = _write(filestore, SEVEN)

    handler = await _fit(filename, SEVEN)

    model = handler.fitted_on["model"]
    assert model == {
        "mode": 2,
        "equation": "i = p1*m^p3 + p2",
        "compared": model["compared"],
        "fixed_p3": P3,
    }
    root, free, held = model["compared"]
    assert (root["mode"], free["mode"]) == (0, 2)
    assert set(root) == set(free) == {"mode", "held_out_ppm"}
    assert held == {"mode": 2, "fixed_p3": P3, "held_out_ppm": held["held_out_ppm"]}
    # The file lies on the curve: it predicts the ions left out, the square
    # root does not
    assert held["held_out_ppm"] < 1e-3
    assert root["held_out_ppm"] > 1.0
    # A setting of the instrument, not a new node: no other file is due
    assert handler.fitted_on["node_version"] == TOF_CALIBRATION_NODE_VERSION == 4
    assert recorded_fixed_p3(handler.fitted_on) == P3


@pytest.mark.asyncio
async def test_the_error_compared_is_of_the_exponent_held_not_of_a_fitted_one(
    filestore,
):
    """One calibrant 6 ppm off: left out in turn, the ions of a fit that bends
    to it are predicted worse than those of the one that cannot."""
    filename = _write(filestore, SEVEN, off={125: 6.0})

    handler = await _fit(filename, SEVEN)

    _, free, held = handler.fitted_on["model"]["compared"]
    assert free["held_out_ppm"] > 1.2 * held["held_out_ppm"] > 1.0


@pytest.mark.asyncio
async def test_three_ions_are_not_compared_with_it_either(filestore):
    filename = _write(filestore, THREE)

    handler = await _fit(filename, THREE)

    assert handler.fitted_on["model"] == {
        "mode": 2,
        "equation": "i = p1*m^p3 + p2",
        "compared": None,
        "fixed_p3": P3,
    }


@pytest.mark.asyncio
async def test_without_one_the_record_has_no_such_key(filestore):
    filename = _write(filestore, SEVEN)

    handler = await _fit(filename, SEVEN, None)

    model = handler.fitted_on["model"]
    assert set(model) == {"mode", "equation", "compared"}
    assert model["mode"] == 0
    assert [set(entry) for entry in model["compared"]] == [{"mode", "held_out_ppm"}] * 2
    assert recorded_fixed_p3(handler.fitted_on) is None


@pytest.mark.parametrize("model", [0, 2])
@pytest.mark.asyncio
async def test_a_fit_asked_for_in_one_model_holds_nothing(filestore, model):
    """The calibration audit fits a file in the square root or the free
    three-parameter model whatever the instrument's setting."""
    filename = _write(filestore, SEVEN, off={79: 2.0, 125: -2.0})

    alone = await _fit(filename, SEVEN, P3, model=model)
    without = await _fit(filename, SEVEN, None, model=model)

    assert alone.fit_result == without.fit_result
    assert alone.fit_result["mode"] == model
    assert "fixed_p3" not in alone.fitted_on["model"]


@pytest.mark.parametrize(
    ("quality", "p3"),
    [
        ({"model": {"mode": 2, "fixed_p3": 0.50003}}, 0.50003),
        ({"model": {"mode": 2}}, None),
        ({"model": {"mode": 2, "fixed_p3": None}}, None),
        ({"model": {"mode": 2, "fixed_p3": True}}, None),
        ({"model": {"mode": 2, "fixed_p3": "0.5"}}, None),
        ({"model": None}, None),
        ({"model": "i = p1*m^p3 + p2"}, None),
        ({}, None),
        ("not a block", None),
        (None, None),
    ],
)
def test_what_a_record_says_it_held(quality, p3):
    assert recorded_fixed_p3(quality) == p3


# --- Points and ions ---


@pytest.mark.asyncio
async def test_three_points_from_three_ions_are_enough(filestore):
    """Two terms are free, as in the square root: three lines are fitted and
    clear the bar, where the three-parameter model needs four."""
    filename = _write(filestore, THREE)

    handler = await _fit(filename, THREE)
    free = await _fit(filename, THREE, model=2)

    assert handler.fit_result["par"][2] == P3
    assert handler.warning is None
    assert not {"points", "ions"} & set(_issues(handler))
    assert free.fit_result is None
    assert free.warning.startswith("Not enough calibration peaks")


@pytest.mark.asyncio
async def test_two_points_are_not(filestore):
    filename = _write(filestore, TWO)

    handler = await _fit(filename, TWO)

    assert handler.fit_result is None
    assert handler.warning.startswith("Not enough calibration peaks")


def _bar(n_points: int, n_ions: int, **model) -> list[dict]:
    """The points and ions issues of a fit otherwise within the bar."""
    quality = {
        "n_points": n_points,
        "n_ions": n_ions,
        "post_fit_mz_error_ppm": 1.0,
        "model": {"mode": 2, **model},
    }
    return [
        issue
        for issue in calibration_quality_issues(quality, support.FILENAME)
        if issue["code"] in ("points", "ions")
    ]


def test_the_quality_bar_holds_it_to_the_square_roots_counts(filestore):
    assert _bar(3, 3, fixed_p3=P3) == []
    assert [issue["code"] for issue in _bar(3, 3)] == ["points"]
    assert [issue["code"] for issue in _bar(4, 3)] == ["ions"]
    (points,) = _bar(2, 2, fixed_p3=P3)
    assert points == {
        "code": "points",
        "message": (
            "Fitted on 2 calibration points in the fixed-exponent model, which "
            "needs at least 3: one more than the two it fits, so that the points "
            "check each other."
        ),
    }
    (ions,) = _bar(3, 2, fixed_p3=P3)
    assert ions == {
        "code": "ions",
        "message": (
            "All calibration points come from 2 ions (at least 3 needed in the "
            "fixed-exponent model)."
        ),
    }


# --- The search ---


@pytest.mark.asyncio
async def test_the_calibrants_are_found_and_kept_on_the_curve(filestore):
    """A curve that bows further than the residual tolerance from any square
    root: a fit on one drops lines that lie on it, the instrument's curve
    keeps them all."""
    p3 = 0.5002
    filename = _write(filestore, SEVEN, p3)

    handler = await _fit(filename, SEVEN, p3)
    root = await _fit(filename, SEVEN, None)

    assert handler.search["n_lines"] == 7
    assert sum(point["retained"] for point in handler.fitted_on["points"]) == 7
    assert root.search["n_lines"] < 7


def test_the_search_reads_the_axis_of_its_exponent():
    """An exponent far from a square root's: the hypotheses, their refit and
    each line's error are all taken on its axis, or no line would be found."""
    mz = np.array([61.988, 79.999, 124.984, 187.980, 240.755])
    p1, p2, p3 = 12000.0, -20000.0, 0.48
    # A few ppm of scatter, so the refit moves the axis of every two lines, and
    # a tolerance that lets each of those axes find all five
    index = p1 * (mz * (1 + np.array([2, -2, 1, -2, 2]) * 1e-6)) ** p3 + p2
    candidates = tof_calibrant_search.Candidates(
        exact_mz=mz,
        ion=np.arange(5),
        tof=index[:, None],
        intensity=np.ones((5, 1)),
        peak=np.arange(5)[:, None],
        contradicted=np.zeros((5, 1), dtype=bool),
    )
    settings = {
        "reference_p1": p1,
        "tolerance_ppm": 100.0,
        "tight_ppm": 50.0,
        "p1_prior": 0.01,
    }

    found = tof_calibrant_search.search(candidates, **settings, p3=p3)
    root = tof_calibrant_search.search(candidates, **{**settings, "p1_prior": np.inf})

    assert found.peak.tolist() == [0, 1, 2, 3, 4]
    # All five also within the tighter tolerance, which ranks the axes
    (_, _, n_tight, *_), *_ = tof_calibrant_search._score(
        candidates, np.array([p1]), np.array([p2]), 100.0, 50.0, p3
    )
    assert n_tight == 5
    design = np.vstack([mz**p3, np.ones_like(mz)]).T
    (fitted_p1, fitted_p2), *_ = np.linalg.lstsq(design, index, rcond=None)
    assert found.p1 == pytest.approx(fitted_p1, rel=1e-7)
    assert found.p2 == pytest.approx(fitted_p2, rel=1e-7)
    assert root.n_lines < 5


def test_the_slope_the_search_is_held_to_is_the_curves():
    """The slope p1 against ``m**p3`` is not the one against ``sqrt(m)``: the
    prior is taken around the file's own axis read the same way."""
    isotopes = support.isotopes(THREE)
    isotopes = isotopes[isotopes.relative_abundance >= 0.15].reset_index(drop=True)
    for column in ("mz", "tof", "snr", "intensity"):
        isotopes[f"sample_peak_{column}"] = np.nan
    mz = np.sort(isotopes.mz.to_numpy())
    p3 = 0.48
    peaks = {
        "mz": mz,
        "tof": 12000.0 * mz**p3 - 20000.0,
        "snr": np.full(mz.size, 50.0),
        "intensity": np.full(mz.size, 100.0),
    }
    handler = TofCalibrationHandler(support.FILENAME, support.params(fixed_p3=p3))

    matched = handler._match_isotopes(isotopes, peaks)

    assert handler.search["n_lines"] == 3
    assert matched.sample_peak_tof.notna().all()


# --- A curve that leaves the start of the axis without a mass ---


@pytest.mark.asyncio
async def test_an_offset_past_the_first_sample_fails_the_fit(filestore):
    """Mode 2 has no m/z below its offset, where the square root mirrors one.
    An axis with such samples would be stored with holes: no fit, and the
    file keeps the axis it has."""
    filename = _write(filestore, THREE)

    with patch(f"{NODE}._axis_starts_after_its_offset", lambda fit: False):
        handler = await _fit(filename, THREE)
        root = await _fit(filename, THREE, None)

    assert handler.fit_result is None
    assert handler.fitted_on is None
    assert handler.error == (
        "Calibration failed: on the instrument's fixed mass curve (p3) the start "
        "of the axis has no mass"
    )
    # Only such a fit is asked
    assert root.error is None and root.fit_result["mode"] == 0


# --- The calibration of a sample reads the instrument's ---


class _Session:
    """A database session that knows one ionization mode."""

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


async def _calibrate(filename, formulas) -> dict:
    """The fit ``calibration_mz_fit`` answers with for a sample of the file;
    the instrument's row is read from the database."""
    sample = SimpleNamespace(
        sample_item_id="si-1",
        sample_item_name="tof",
        sample_file_id="sf-1",
        filename=filename,
        ionization_mode_id="im-1",
    )
    isotopes, functions = _patched(formulas)
    with (
        isotopes,
        functions,
        patch.object(
            calibration_controller, "fetch_sample", AsyncMock(return_value=sample)
        ),
        patch.object(calibration_controller, "async_session", _Session),
        patch.object(
            calibration_controller,
            "fetch_affected_sample_data",
            AsyncMock(return_value=([], [], [], [])),
        ),
        patch.object(calibration_controller, "derive_token_secret", lambda _: "key"),
    ):
        answer = await calibration_controller.calibration_mz_fit(
            sample_item_id="si-1",
            mz_calibration_params=MzCalibrationParams(refine_window=100),
        )
    return answer["data"]["fit"]


@pytest_asyncio.fixture
async def instruments(async_session_factory):
    """Rows for the test file's instrument and for one named almost alike."""
    name = support.FILENAME.split("_")[0]
    rows = [
        Instrument(instrument_id=gen_id(16), name=name, instrument_type="tof"),
        Instrument(
            instrument_id=gen_id(16),
            name=name.upper(),
            instrument_type="tof",
            tof_fixed_p3=0.4999,
        ),
    ]
    async with async_session_factory() as session:
        session.add_all(rows)
        await session.commit()

    async def fix(p3: float | None) -> None:
        async with async_session_factory() as session:
            row = await session.get(Instrument, rows[0].instrument_id)
            row.tof_fixed_p3 = p3
            await session.commit()

    yield fix
    async with async_session_factory() as session:
        for row in rows:
            await session.delete(await session.get(Instrument, row.instrument_id))
        await session.commit()


@pytest.mark.asyncio
async def test_a_samples_calibration_takes_its_instruments_exponent(
    filestore, instruments
):
    """Set, changed and cleared on the instrument's row, each fit after it
    follows: the value is in the sealed quality block, beside the parameters
    that hold it."""
    filename = _write(filestore, SEVEN, 0.5000125)

    await instruments(None)
    before = await _calibrate(filename, SEVEN)
    await instruments(0.5000125)
    fixed = await _calibrate(filename, SEVEN)
    await instruments(None)
    after = await _calibrate(filename, SEVEN)

    assert before["mode"] == after["mode"] == 0
    assert "fixed_p3" not in before["quality"]["model"]
    assert after["par"] == before["par"]
    # Everything the record says, the seal and all
    assert after["quality"] == before["quality"]
    assert fixed["mode"] == 2
    assert fixed["par"][2] == 0.5000125
    assert fixed["quality"]["model"]["fixed_p3"] == 0.5000125


@pytest.mark.asyncio
async def test_an_instrument_without_a_row_takes_the_square_root(filestore):
    filename = _write(filestore, THREE)

    fit = await _calibrate(filename, THREE)

    assert fit["mode"] == 0


# --- The audit's refit ---


async def _refit(filename, formulas, **update) -> audit.AuditCalibrationHandler:
    handler = audit.AuditCalibrationHandler(
        audit.read_stored_peaks(filename),
        support.params(**update),
        support.isotopes(formulas),
        support.resolution,
        model=None,
    )
    await handler.fit()
    return handler


@pytest.mark.asyncio
async def test_the_audits_node_fit_is_the_nodes(filestore):
    """A dry run and the audit refit through this handler: with the
    exponent among the parameters, it makes the node's fit."""
    filename = _write(filestore, SEVEN, off={79: 2.0, 125: -2.0})

    node = await _fit(filename, SEVEN)
    refit = await _refit(filename, SEVEN, fixed_p3=P3)

    assert refit.fit_result == node.fit_result
    assert refit.fitted_on["model"] == node.fitted_on["model"]
