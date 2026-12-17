"""Unit tests: which instrument function a TOF file's peaks are detected with
(``instrument_configs.borrow``, MAS-1667).

With no lender, the file's own, as always. With one, the lender's where the
file's own fit failed or its width differs from the lender's by more than 1.3
times at 60, 200 or 400 Th, and the file's own otherwise. Which file lends is
the integration tests' (``integration/api/instrument_configs/
test_instrument_function_lender.py``).
"""

from functools import partial

import numpy as np
import pytest

from mascope_backend.api.new.instrument_configs.borrow import (
    OWN_FIT_FAILED,
    WIDTH_DIFFERS,
    Lender,
    choose_instrument_functions,
    is_lendable,
    width_ratio,
)
from mascope_backend.api.new.instrument_configs.schemas import LenderQueryParams
from mascope_signal.instrument_func.fit import r_tof


#: A TOF's resolution: m / (a m + b), about 4,000 at 200 Th.
_A, _B = 2.0e-4, 0.01


def _lender(a=_A, b=_B) -> Lender:
    return Lender(
        sample_file_id="lender-file",
        filename="TOF-1_2026.11.03-11h52m00s_reagent",
        instrument_function_id="lender-function",
        gap_s=-480.0,
        peakshape={"x": [-1.0, 0.0, 1.0], "y": [0.2, 1.0, 0.2]},
        resolution_function=[a, b],
    )


def _own(scale: float):
    """A fit of the file's own whose widths are ``scale`` times the lender's
    everywhere: both coefficients scaled widen every peak alike."""
    peakshape = {"x": np.array([-2.0, 0.0, 2.0]), "y": np.array([0.1, 1.0, 0.1])}
    return peakshape, partial(r_tof, a=_A * scale, b=_B * scale)


def test_an_own_fit_that_failed_takes_the_lenders():
    chosen = choose_instrument_functions(None, _lender())

    assert chosen.peakshape["x"].tolist() == [-1.0, 0.0, 1.0]
    assert chosen.resolution_function.keywords == {"a": _A, "b": _B}
    assert chosen.borrowed_from == {
        "sample_file_id": "lender-file",
        "filename": "TOF-1_2026.11.03-11h52m00s_reagent",
        "instrument_function_id": "lender-function",
        "gap_s": -480.0,
        "reason": OWN_FIT_FAILED,
        "width_ratio": None,
    }


@pytest.mark.parametrize("scale", [1.5, 1 / 1.5])
def test_an_own_width_1_5_times_off_takes_the_lenders(scale):
    """Wider or narrower: a noise spike fitted as a peak gives a narrower one."""
    chosen = choose_instrument_functions(_own(scale), _lender())

    assert chosen.resolution_function.keywords == {"a": _A, "b": _B}
    assert chosen.borrowed_from["reason"] == WIDTH_DIFFERS
    assert chosen.borrowed_from["width_ratio"] == pytest.approx(1.5)


@pytest.mark.parametrize("scale", [1.1, 1 / 1.1, 1.0])
def test_an_own_width_1_1_times_off_keeps_its_own(scale):
    own = _own(scale)

    chosen = choose_instrument_functions(own, _lender())

    assert chosen.peakshape is own[0]
    assert chosen.resolution_function is own[1]
    assert chosen.borrowed_from is None


def test_no_lender_keeps_the_own_fit_and_has_nothing_to_fall_back_on():
    own = _own(1.5)

    chosen = choose_instrument_functions(own, None)

    assert (chosen.peakshape, chosen.resolution_function) == own
    assert chosen.borrowed_from is None
    with pytest.raises(ValueError):
        choose_instrument_functions(None, None)


@pytest.mark.parametrize(
    ("at", "expected"),
    [
        # the same width at two of the three m/z, 1.5 times off at the third
        (60.0, 1.5),
        (200.0, 1.5),
        (400.0, 1.5),
    ],
)
def test_each_of_the_three_masses_counts(at, expected):
    lent = partial(r_tof, a=_A, b=_B)

    def own(mz):
        mz = np.asarray(mz, dtype=float)
        return np.where(mz == at, lent(mz) / 1.5, lent(mz))

    assert width_ratio(own, lent) == pytest.approx(expected)
    assert choose_instrument_functions(
        ({"x": np.zeros(3), "y": np.zeros(3)}, own), _lender()
    ).borrowed_from["width_ratio"] == pytest.approx(expected)


def test_a_width_off_at_another_mass_is_not_read():
    """Only 60, 200 and 400 Th are compared."""
    lent = partial(r_tof, a=_A, b=_B)

    def own(mz):
        mz = np.asarray(mz, dtype=float)
        return np.where(mz == 100.0, lent(mz) / 3, lent(mz))

    assert width_ratio(own, lent) == pytest.approx(1.0)


@pytest.mark.parametrize(("scale", "borrowed"), [(1.29, False), (1.31, True)])
def test_the_limit_is_1_3_times(scale, borrowed):
    chosen = choose_instrument_functions(_own(scale), _lender())

    assert (chosen.borrowed_from is not None) is borrowed


def test_an_own_resolution_that_is_not_positive_takes_the_lenders():
    """A fit whose resolution is negative at one of the masses gives no width
    to compare: the lender's is used, and no ratio is recorded."""
    own = ({"x": np.zeros(3), "y": np.zeros(3)}, partial(r_tof, a=-1e-3, b=0.1))

    chosen = choose_instrument_functions(own, _lender())

    assert chosen.borrowed_from["reason"] == WIDTH_DIFFERS
    assert chosen.borrowed_from["width_ratio"] is None


def test_a_lender_survives_the_backends_answer():
    lender = _lender()

    assert Lender.from_dict(lender.to_dict()) == lender


@pytest.mark.parametrize(
    ("peakshape", "resolution_function", "lendable"),
    [
        ({"x": [0.0, 1.0], "y": [1.0, 0.5]}, [1e-4, 0.01], True),
        ({"x": [0.0, 1.0], "y": [1.0]}, [1e-4, 0.01], False),
        ({"x": [], "y": []}, [1e-4, 0.01], False),
        ({"x": [0.0], "y": [float("nan")]}, [1e-4, 0.01], False),
        ({"x": [0.0], "y": [1.0]}, [3.0e5], False),  # an Orbitrap's
        ({"x": [0.0], "y": [1.0]}, [1e-4, True], False),
        ({}, [1e-4, 0.01], False),
        (None, [1e-4, 0.01], False),
    ],
)
def test_what_can_be_lent(peakshape, resolution_function, lendable):
    assert is_lendable(peakshape, resolution_function) is lendable


def test_the_lookups_polarity_reads_an_unencoded_plus():
    """A bare ``+`` in a query string arrives as a space."""
    params = LenderQueryParams(
        instrument="TOF-1", polarity=" ", datetime_utc="2026-11-03T12:00:00Z"
    )

    assert params.polarity == "+"
