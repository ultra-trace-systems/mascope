"""The unit of each intensity the app shows, per instrument type.

Every route, export and chart that labels an intensity takes the label from
here, so that one place knows the rule. The values are those the readers and
the peak fit produce, never rescaled:

* **The averaged spectrum** is the sum over scans divided by the number of
  scans, never by time (``mascope_signal.compute``). An Orbitrap reads
  counts, and the Tofwerk reader converts each time-of-flight bin from mV to
  ions/s (``mascope_tofwerk.tofwerk.get_conversion_coefficient``). So a point
  is in **counts** on an Orbitrap and in **ions/s** on a TOF, the documented
  units (``docs/user/concepts/tables.md``).
* **A peak height** is the fitted peak's apex on that same spectrum, so it
  takes the spectrum's unit.
* **A peak area** comes from ``mascope_signal.fitting.calculate_peak_area``.
  On an Orbitrap it integrates the peak over m/z: **counts·m/z**. On a TOF it
  sums the fitted peak over its time-of-flight bins, already in ions/s, and
  multiplies by the sample interval, in ns
  (``TofwerkProcessor.sample_interval``): **ions/s·ns**.
* **The intensity** the matching and assignment results sum is a height on an
  Orbitrap and an area on a TOF (``docs/user/concepts/tables.md``, "Which
  number Mascope calls the peak's intensity"), so it takes that unit.
* **The charts' Sum mode** multiplies an averaged value by the sample's length
  in seconds (``ChartSampleSpectrum`` and the batch charts), so its unit is the
  averaged value's times s, written out: on a TOF, ions on a spectrum and
  ions·ns on an intensity. An Orbitrap has **none**: its values are counts, not
  rates, so their product with a time means nothing, and the charts offer the
  mode only where its unit is served.

An instrument type the table does not know (None for a sample whose class was
never recorded) has no unit, nor has a quantity the instrument does not have:
the helper answers None rather than guessing.
"""

from enum import StrEnum


class Quantity(StrEnum):
    """An intensity the app shows, by what it is a reading of."""

    #: A point of the averaged spectrum.
    SPECTRUM = "spectrum"
    #: A point of the averaged spectrum in a chart's Sum mode: times the
    #: sample's length in seconds.
    SPECTRUM_SUM = "spectrum_sum"
    #: A fitted peak's height.
    HEIGHT = "height"
    #: A fitted peak's area.
    AREA = "area"
    #: What the matching and assignment results call a peak's intensity: its
    #: height on an Orbitrap, its area on a TOF.
    INTENSITY = "intensity"
    #: That intensity in a chart's Sum mode: times the sample's length in
    #: seconds.
    INTENSITY_SUM = "intensity_sum"


_ORBITRAP = {
    Quantity.SPECTRUM: "counts",
    Quantity.HEIGHT: "counts",
    Quantity.AREA: "counts·m/z",
}
_ORBITRAP[Quantity.INTENSITY] = _ORBITRAP[Quantity.HEIGHT]

_TOF = {
    Quantity.SPECTRUM: "ions/s",
    Quantity.SPECTRUM_SUM: "ions",
    Quantity.HEIGHT: "ions/s",
    Quantity.AREA: "ions/s·ns",
}
_TOF[Quantity.INTENSITY] = _TOF[Quantity.AREA]
_TOF[Quantity.INTENSITY_SUM] = "ions·ns"

UNITS: dict[str, dict[Quantity, str]] = {"orbi": _ORBITRAP, "tof": _TOF}


def intensity_unit(instrument_type: str | None, quantity: Quantity) -> str | None:
    """The unit of ``quantity`` on an instrument of ``instrument_type``.

    :param instrument_type: ``"orbi"`` or ``"tof"``, as ``sample_file`` records
        it and ``mascope_file.name.get_instrument_type`` returns it
    :param quantity: What the value is a reading of
    :return: The unit, or None for an instrument type with no known unit, and for
        a Sum quantity on an Orbitrap
    """
    return UNITS.get(instrument_type or "", {}).get(Quantity(quantity))


def intensity_units(instrument_type: str | None) -> dict[str, str | None]:
    """Every quantity's unit on an instrument of ``instrument_type``, keyed by
    the quantity's name: the ``intensity_units`` a sample row carries, so a
    client labels whatever it draws of the sample without a rule of its own.

    :param instrument_type: ``"orbi"`` or ``"tof"``, or None
    :return: ``{"spectrum": ..., "spectrum_sum": ..., "height": ..., "area":
        ..., "intensity": ..., "intensity_sum": ...}``, each None where
        :func:`intensity_unit` has none
    """
    return {
        quantity.value: intensity_unit(instrument_type, quantity)
        for quantity in Quantity
    }
