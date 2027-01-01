"""
A writer of synthetic IoniTOF files for the mascope_ionicon tests.

No IoniTOF file can be committed beyond a small trimmed fixture, so the tests
write the layouts on demand, as the TOFWERK tests write TofDaq files. The
writer follows the format as ``docs/dev/ptr_tof_support.md`` records it
(section 2), in its two layouts (section 2.6):

* ``ACQUISITION``: what the older-generation PTR-TOF of file A writes.
* ``REDUCED``: what the Zenodo files hold (file B): the acquisition's own
  calibration in ``AddTraces/Misc``, and a later tool's under ``PROCESSED``.

Both carry what the reader takes: the spectra, a calibration per cycle, the
cycle times and the root attributes. Where the note is silent on a detail of
the reduced layout, the writer follows file B itself (Zenodo record 13869976,
CC-BY-4.0, read with h5py). What neither gives is this writer's choice and is
marked "the writer's choice" below: a reader must not rely on it as IoniTOF's.

A plain module rather than conftest.py content, so the tests can import it:
`from conftest import ...` binds to whichever conftest pytest loaded last,
which in a run spanning several test directories is another directory's.
"""

import math
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import h5py
import numpy as np


ACQUISITION = "acquisition"
REDUCED = "reduced"
LAYOUTS = (ACQUISITION, REDUCED)

#: Seconds from the LabVIEW epoch, 1904-01-01 UTC, to the Unix epoch.
LABVIEW_TO_UNIX_S = 2_082_844_800

#: Every string IoniTOF writes is fixed-length bytes in latin-1 (file B: S256).
STRING_DTYPE = "S256"
STRING_ENCODING = "latin-1"

#: FWHM of a Gaussian in units of its standard deviation.
FWHM_PER_SIGMA = 2.0 * math.sqrt(2.0 * math.log(2.0))

#: How far from its centre a peak is drawn, in standard deviations.
PEAK_HALF_WINDOW_SIGMA = 8.0

#: The primary ions by index, as ``(name, m/z, multiplier)``: the ion each is
#: measured on and the factor back to the primary ion. H3O+ on H3(18)O+ at
#: 21.0221 x 500 is file A's (the note, section 2.3); the other three, and the
#: order, are file B's ``PROCESSED/PrimaryIonSettings``. A reagent index is an
#: index into this table, counted from zero: the writer's choice, as the note
#: does not say where IoniTOF's ``PrimIon`` index starts.
PRIMARY_IONS = (
    ("H3O+", 21.0221, 500.0),
    ("O2+", 33.98, 250.0),
    ("NH4+", 19.04, 250.0),
    ("NO+", 30.99, 250.0),
)

#: Slots of ``PTR-PrimaryIons``: primary ions, and ions each (file A: 10 x 10).
PRIMARY_ION_SLOTS = 10

#: One transmission curve, as ``(name, m/z, relative transmission)``: the
#: writer's choice, shaped as file B's ``PROCESSED/Transmission`` is.
TRANSMISSION = (
    "synthetic",
    (21.0, 33.0, 42.0, 59.0, 79.0, 107.0, 137.0, 181.0),
    (0.05, 0.3, 0.4, 0.6, 0.7, 0.9, 1.0, 1.0),
)

#: Drift-tube conditions, the same in every cycle. Consistent with each other
#: for a 9.2 cm drift tube (600 V at 2.3 mbar and 80 C is about 138 Td), but
#: the writer's choice.
U_DRIFT_V = 600.0
P_DRIFT_MBAR = 2.3
T_DRIFT_C = 80.0
E_N_TD = 138.0

#: How long before the file the instrument control started, for the reduced
#: layout's ``IC_StartTime``: the writer's choice.
IC_LEAD_S = 3600.0

DEFAULT_START = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
DEFAULT_CALIBRATION = (10_000.0, -20_000.0)
DEFAULT_BINS = 110_000


@dataclass(frozen=True)
class Peak:
    """A Gaussian peak in the time domain.

    :param mz: Its m/z; its centre sits at bin ``a * sqrt(mz) + b``.
    :param area: Its counts in one cycle, summed over its bins.
    :param resolution: ``m / FWHM``, with the FWHM in m/z.
    :param reagent: Only in the cycles of this reagent index, or in every cycle
        when None.
    """

    mz: float
    area: float
    resolution: float
    reagent: int | None = None


DEFAULT_PEAKS = (
    Peak(21.0221, 2.0e4, 4000.0),  # H3(18)O+
    Peak(37.0284, 5.0e4, 4000.0),  # (H2O)H3O+
    Peak(59.0491, 800.0, 4000.0),  # acetone H+
    Peak(137.1325, 150.0, 4000.0),  # monoterpene H+
)
DEFAULT_CALIBRANTS = (21.0221, 59.0491, 137.1325)


def peak_centre(mz, a, b):
    """The bin a calibration ``bin = a * sqrt(m) + b`` puts ``mz`` at, counted
    from zero with bin ``i`` centred on ``i``."""
    return a * math.sqrt(mz) + b


def peak_fwhm_bins(mz, a, resolution):
    """A peak's FWHM in bins: ``m / R`` in m/z, times ``d(bin)/dm``."""
    return a * math.sqrt(mz) / (2.0 * resolution)


def to_labview(moment):
    """Seconds from the LabVIEW epoch to an aware datetime."""
    return moment.timestamp() + LABVIEW_TO_UNIX_S


def write_ionitof_file(
    path,
    layout=ACQUISITION,
    *,
    cycles=4,
    bins=DEFAULT_BINS,
    timebin_width_ps=100.0,
    calibration=DEFAULT_CALIBRATION,
    peaks=DEFAULT_PEAKS,
    reagent=0,
    calibrants=DEFAULT_CALIBRANTS,
    start=DEFAULT_START,
    first_cycle=0,
    cycle_ms=1000.0,
    utc_offset_s=7200.0,
    pulsing_period_ns=None,
    start_delay_ns=None,
    cal_spectrum=True,
    misc_calibration=True,
    processed=True,
    processed_calibration=None,
):
    """Write a synthetic IoniTOF file.

    :param path: Where to write it.
    :param layout: ``ACQUISITION`` or ``REDUCED``.
    :param cycles: How many cycles (spectra) it holds.
    :param bins: Time bins per spectrum.
    :param timebin_width_ps: The TDC bin width.
    :param calibration: ``(a, b)`` of ``bin = a * sqrt(m) + b``: one pair for
        every cycle, or one per cycle, which makes calibration steps. The peaks
        sit where it puts them.
    :param peaks: The :class:`Peak` s each cycle holds; the rest of a spectrum
        is zero.
    :param reagent: The reagent index, an index into :data:`PRIMARY_IONS`: one
        for every cycle, or one per cycle, which makes reagent switches. The
        acquisition layout records it as ``PrimIon``; the reduced layout has no
        such trace, so there it only chooses the peaks.
    :param calibrants: The m/z of the calibration points, listed with their
        bins under the first cycle's calibration.
    :param start: The first cycle's time, an aware datetime.
    :param first_cycle: The first cycle's absolute number.
    :param cycle_ms: One cycle's length.
    :param utc_offset_s: The root ``UTC_Offset``: local time = UTC + offset.
    :param pulsing_period_ns: The extraction period; by default the axis's
        length, ``bins * timebin_width_ps``, after the start delay, as file B's
        is.
    :param start_delay_ns: The root ``Start Delay (ns)``, the part of the
        extraction period before the first bin; no such attribute when None.
    :param cal_spectrum: Acquisition layout: whether ``CALdata/Spectrum`` holds
        the calibration, or is there without a row.
    :param misc_calibration: Reduced layout: whether ``AddTraces/Misc`` holds
        the calibration, as IoniTOF writes it.
    :param processed: Reduced layout: whether a tool has been over the file, and
        left a ``PROCESSED`` group.
    :param processed_calibration: Reduced layout: the calibration under
        ``PROCESSED``, one pair or one per cycle, when it is another than
        ``calibration``.
    :return: The path.
    """
    if layout not in LAYOUTS:
        raise ValueError(f"layout must be one of {LAYOUTS}, not {layout!r}")
    if cycles < 1 or bins < 1:
        raise ValueError("a file holds at least one cycle of one bin")
    if start.tzinfo is None:
        raise ValueError("start must be an aware datetime")

    # The peaks are placed by the calibration as the file stores it: file B
    # keeps its parameters in float32, which moves a peak by hundredths of a
    # bin from where the float64 pair would put it.
    calibration_dtype = np.float64 if layout == ACQUISITION else np.float32
    per_cycle_calibration = _per_cycle(
        np.asarray(calibration, dtype=calibration_dtype), cycles, "calibration", 1
    )
    if per_cycle_calibration.shape[1:] != (2,):
        raise ValueError("a calibration is a pair (a, b)")
    per_cycle_reagent = _per_cycle(np.asarray(reagent), cycles, "reagent", 0)
    if not np.issubdtype(per_cycle_reagent.dtype, np.integer):
        raise ValueError("a reagent index is an integer")
    for index in np.unique(per_cycle_reagent):
        if not 0 <= index < len(PRIMARY_IONS):
            raise ValueError(f"reagent index {index} names no primary ion")
    per_cycle_processed = per_cycle_calibration
    if processed_calibration is not None:
        per_cycle_processed = _per_cycle(
            np.asarray(processed_calibration, dtype=np.float32),
            cycles,
            "processed_calibration",
            1,
        )
    if pulsing_period_ns is None:
        pulsing_period_ns = (start_delay_ns or 0.0) + bins * timebin_width_ps / 1000.0

    cycle_s = cycle_ms / 1000.0
    start_labview = to_labview(start)
    offsets = np.arange(cycles, dtype=np.float64) * cycle_s

    with h5py.File(path, "w") as h5:
        _set_scalar(h5.attrs, "InstrumentType", "IoniTof")
        _set_scalar(h5.attrs, "Timebin width (ps)", timebin_width_ps)
        _set_scalar(h5.attrs, "Pulsing Period (ns)", pulsing_period_ns)
        _set_scalar(h5.attrs, "Single Spec Duration (ms)", cycle_ms)
        _set_scalar(h5.attrs, "UTC_Offset", utc_offset_s)
        if start_delay_ns is not None:
            _set_scalar(h5.attrs, "Start Delay (ns)", start_delay_ns)

        spec = h5.create_group("SPECdata")
        intensities = spec.create_dataset(
            "Intensities",
            shape=(cycles, bins),
            dtype=np.float32,
            chunks=(1, bins),
            compression="gzip",
            compression_opts=2,
        )
        for cycle in range(cycles):
            a, b = per_cycle_calibration[cycle].astype(np.float64)
            in_cycle = [
                peak
                for peak in peaks
                if peak.reagent is None or peak.reagent == per_cycle_reagent[cycle]
            ]
            intensities[cycle] = _spectrum(bins, a, b, in_cycle).astype(np.float32)

        first_a, first_b = per_cycle_calibration[0].astype(np.float64)
        points = np.array(
            [(mz, peak_centre(mz, first_a, first_b)) for mz in calibrants],
            dtype=np.float64,
        ).reshape(-1, 2)

        if layout == ACQUISITION:
            _set_scalar(h5.attrs, "FileCreatedTime_UTC", start_labview)
            # Relative cycle, absolute cycle, LabVIEW seconds, relative seconds.
            cycle_numbers = np.arange(cycles, dtype=np.float64)
            spec.create_dataset(
                "Times",
                data=np.column_stack(
                    [
                        cycle_numbers,
                        first_cycle + cycle_numbers,
                        start_labview + offsets,
                        offsets,
                    ]
                ),
            )
            cal = h5.create_group("CALdata")
            cal.create_dataset(
                "Spectrum",
                data=per_cycle_calibration if cal_spectrum else np.empty((0, 2)),
            )
            cal.create_dataset("Mapping", data=points)
            _write_acquisition_traces(h5, cycles, per_cycle_reagent)
            _write_primary_ions(h5)
            _write_transmission(h5)
        else:
            ic_start = start_labview - IC_LEAD_S
            _set_scalar(h5.attrs, "IC_StartTime", ic_start)
            # Absolute cycle, LabVIEW seconds, seconds since IC_StartTime.
            spec.create_dataset(
                "Times",
                data=np.column_stack(
                    [
                        first_cycle + np.arange(cycles, dtype=np.float64),
                        start_labview + offsets,
                        start_labview - ic_start + offsets,
                    ]
                ),
            )
            if processed:
                mass_cal = h5.create_group("PROCESSED/MassCalibration")
                mass_cal.create_dataset("ParametersData", data=per_cycle_processed)
                mass_cal.create_dataset("ParametersInfo", data=_strings(["a", "b"]))
                mass_cal.create_dataset("SettingsData", data=points.astype(np.float32))
                mass_cal.create_dataset(
                    "SettingsInfo", data=_strings(["Mass", "Timebin"])
                )
            _write_reduced_traces(h5, cycles)
            if misc_calibration:
                _write_misc_traces(h5, cycles, per_cycle_calibration, cycle_ms)
    return Path(path)


def _per_cycle(values, cycles, name, item_ndim):
    """``values`` for every cycle: one item repeated, or one per cycle."""
    if values.ndim == item_ndim:
        return np.broadcast_to(values, (cycles, *values.shape)).copy()
    if values.ndim == item_ndim + 1 and values.shape[0] == cycles:
        return values.copy()
    raise ValueError(f"{name} takes one value for every cycle or one per cycle")


def _spectrum(bins, a, b, peaks):
    """One cycle's counts per bin: each peak a Gaussian in the time domain,
    integrated over each bin so that its bins add up to its area."""
    spectrum = np.zeros(bins, dtype=np.float64)
    erf = np.vectorize(math.erf)
    for peak in peaks:
        centre = peak_centre(peak.mz, a, b)
        sigma = peak_fwhm_bins(peak.mz, a, peak.resolution) / FWHM_PER_SIGMA
        low = math.floor(centre - PEAK_HALF_WINDOW_SIGMA * sigma)
        high = math.ceil(centre + PEAK_HALF_WINDOW_SIGMA * sigma)
        if low < 0 or high >= bins:
            raise ValueError(
                f"the peak at m/z {peak.mz} runs off the axis: bins {low} to "
                f"{high} of {bins}"
            )
        # Bin i covers [i - 0.5, i + 0.5).
        edges = np.arange(low, high + 2, dtype=np.float64) - 0.5
        cdf = 0.5 * (1.0 + erf((edges - centre) / (sigma * math.sqrt(2.0))))
        spectrum[low : high + 1] += peak.area * np.diff(cdf)
    return spectrum


def _strings(values):
    """Strings as IoniTOF stores them."""
    return np.array([value.encode(STRING_ENCODING) for value in values]).astype(
        STRING_DTYPE
    )


def _set_scalar(attrs, name, value):
    """A root attribute: a one-element array, a string as fixed-length bytes."""
    if isinstance(value, str):
        attrs[name] = _strings([value])
    else:
        attrs[name] = np.array([value], dtype=np.float64)


def _write_traces(group, columns, cycles):
    """``Data`` (cycles x n, float32) and ``Info`` (2 x n: names, units).

    :param columns: ``(name, unit, value per cycle)`` of each trace; a value
        is a number for every cycle or one per cycle.
    """
    data = np.empty((cycles, len(columns)), dtype=np.float32)
    for index, (_, _, values) in enumerate(columns):
        data[:, index] = np.broadcast_to(np.asarray(values, dtype=np.float32), cycles)
    group.create_dataset("Data", data=data)
    group.create_dataset(
        "Info",
        data=np.stack(
            [
                _strings([name for name, _, _ in columns]),
                _strings([unit for _, unit, _ in columns]),
            ]
        ),
    )


def _set_act(name, unit, values):
    """A trace as the acquisition layout pairs it: its set value and its actual
    one. Both the same here, and both with the unit: the writer's choice."""
    return [(f"{name}_Set", unit, values), (f"{name}_Act", unit, values)]


def _write_acquisition_traces(h5, cycles, per_cycle_reagent):
    """``AddTraces/PTR-Reaction`` and ``PTR-Instrument`` as file A has them.

    The ``PTR-Reaction`` names are those the note lists (section 2.6). The note
    names none of file A's ``PTR-Instrument`` traces: the two here are
    placeholders, one with a unit padded with spaces as the note says IoniTOF
    sometimes writes them (section 2.4).
    """
    reaction = [
        *_set_act("Udrift", "V", U_DRIFT_V),
        *_set_act("p-Drift", "mbar", P_DRIFT_MBAR),
        *_set_act("T-Drift", "°C", T_DRIFT_C),
        *_set_act("E/N", "Td", E_N_TD),
        *_set_act("PrimIon", "", per_cycle_reagent),
        *_set_act("TransSet", "", 0.0),
    ]
    instrument = [
        *_set_act("FC inlet", "sccm   ", 100.0),
        *_set_act("T-Inlet", "°C", T_DRIFT_C),
    ]
    _write_traces(h5.create_group("AddTraces/PTR-Reaction"), reaction, cycles)
    _write_traces(h5.create_group("AddTraces/PTR-Instrument"), instrument, cycles)


def _write_reduced_traces(h5, cycles):
    """``AddTraces/PTR-Instrument`` as file B has it, a few of its 83 traces.

    The names are file B's, with its quirks: an actual value with a unit has a
    trailing space in its name, a set value has no unit, and the drift
    pressure's set value is a controller's. No drift voltage, E/N or primary
    ion index: file B has none.
    """
    instrument = [
        ("p-Drift_Act ", "mbar", P_DRIFT_MBAR),
        ("DPS_Pdrift_Ctrl_Val", "", P_DRIFT_MBAR),
        ("FUS_DC_UInlet_Act ", "V", 110.0),
        ("FUS_DC_UInlet_Set", "", 110.0),
        ("T-Drift_Act ", "°C", T_DRIFT_C),
        ("T-Drift_Set", "", T_DRIFT_C),
    ]
    _write_traces(h5.create_group("AddTraces/PTR-Instrument"), instrument, cycles)


def _write_misc_traces(h5, cycles, per_cycle_calibration, cycle_ms):
    """``AddTraces/Misc`` as file B has it, a few of its 56 traces: what the
    acquisition was calibrated with in each cycle, among other values. The
    names are file B's, the trailing space of an actual value with a unit
    included; the two calibration traces have neither."""
    prefix = "Misc.DataCollection.ACQ_SRV"
    misc = [
        (f"{prefix}_SpecTime_ms_Set", "", cycle_ms),
        (f"{prefix}_MassCal_a_Act", "", per_cycle_calibration[:, 0]),
        (f"{prefix}_MassCal_b_Act", "", per_cycle_calibration[:, 1]),
        (f"{prefix}_AutoCalPeriod_sec_Set", "", 5.0),
        ("Misc.TOFSupply.TPS_Lens1_Act ", "V", 7.6),
    ]
    _write_traces(h5.create_group("AddTraces/Misc"), misc, cycles)


def _write_primary_ions(h5):
    """``PTR-PrimaryIons``: ``Descriptions`` (10 names) and ``Masses_Factors``
    (10 x 2 x 10: per primary ion, a row of m/z and a row of multipliers)."""
    names = [name for name, _, _ in PRIMARY_IONS]
    names += [""] * (PRIMARY_ION_SLOTS - len(names))
    masses_factors = np.zeros(
        (PRIMARY_ION_SLOTS, 2, PRIMARY_ION_SLOTS), dtype=np.float64
    )
    for index, (_, mz, multiplier) in enumerate(PRIMARY_IONS):
        masses_factors[index, 0, 0] = mz
        masses_factors[index, 1, 0] = multiplier
    group = h5.create_group("PTR-PrimaryIons")
    group.create_dataset("Descriptions", data=_strings(names))
    group.create_dataset("Masses_Factors", data=masses_factors)


def _write_transmission(h5):
    """``PTR-Transmission``: ``Descriptions`` (one name per curve) and
    ``Masses_Factors`` (curves x 2 x points: a row of m/z and a row of relative
    transmission). The note does not give the shapes; these are file B's
    ``PROCESSED/Transmission``, with one curve."""
    name, masses, factors = TRANSMISSION
    group = h5.create_group("PTR-Transmission")
    group.create_dataset("Descriptions", data=_strings([name]))
    group.create_dataset(
        "Masses_Factors", data=np.array([[masses, factors]], dtype=np.float64)
    )


def read_strings(dataset):
    """A string dataset or attribute as str, decoded as IoniTOF encodes it."""
    return [value.decode(STRING_ENCODING) for value in np.asarray(dataset).ravel()]
