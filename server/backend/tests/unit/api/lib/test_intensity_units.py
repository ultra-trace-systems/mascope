"""The unit of each intensity the app shows, per instrument type.

The averaged spectrum's units are the documented ones (counts on an
Orbitrap, ions/s on a TOF); the others follow from what the readers and the
peak fit compute (the module's docstring has the derivation).
"""

import pytest

from mascope_backend.api.lib.intensity_units import (
    Quantity,
    intensity_unit,
    intensity_units,
)


ORBITRAP = {
    Quantity.SPECTRUM: "counts",
    Quantity.SPECTRUM_SUM: None,
    Quantity.HEIGHT: "counts",
    Quantity.AREA: "counts·m/z",
    Quantity.INTENSITY: "counts",
    Quantity.INTENSITY_SUM: None,
}
TOF = {
    Quantity.SPECTRUM: "ions/s",
    Quantity.SPECTRUM_SUM: "ions",
    Quantity.HEIGHT: "ions/s",
    Quantity.AREA: "ions/s·ns",
    Quantity.INTENSITY: "ions/s·ns",
    Quantity.INTENSITY_SUM: "ions·ns",
}


@pytest.mark.parametrize(
    ("instrument_type", "quantity", "unit"),
    [("orbi", quantity, unit) for quantity, unit in ORBITRAP.items()]
    + [("tof", quantity, unit) for quantity, unit in TOF.items()],
)
def test_each_quantity_has_its_unit_on_each_instrument(instrument_type, quantity, unit):
    assert intensity_unit(instrument_type, quantity) == unit


def test_the_intensity_is_a_height_on_an_orbitrap_and_an_area_on_a_tof():
    assert intensity_unit("orbi", Quantity.INTENSITY) == intensity_unit(
        "orbi", Quantity.HEIGHT
    )
    assert intensity_unit("tof", Quantity.INTENSITY) == intensity_unit(
        "tof", Quantity.AREA
    )


def test_an_orbitrap_has_no_sum_mode():
    """Its values are counts, not rates, so none is served times a length, and
    the charts offer no Sum for it."""
    units = intensity_units("orbi")
    assert units["spectrum_sum"] is None
    assert units["intensity_sum"] is None


def test_a_quantity_is_also_named_by_its_string():
    assert intensity_unit("tof", "spectrum") == "ions/s"


@pytest.mark.parametrize("instrument_type", [None, "", "other"])
def test_an_instrument_type_with_no_known_unit_has_none(instrument_type):
    assert intensity_unit(instrument_type, Quantity.SPECTRUM) is None
    assert set(intensity_units(instrument_type).values()) == {None}


def test_a_sample_row_carries_every_quantity_by_name():
    assert intensity_units("orbi") == {
        quantity.value: unit for quantity, unit in ORBITRAP.items()
    }
    assert intensity_units("tof") == {
        quantity.value: unit for quantity, unit in TOF.items()
    }
