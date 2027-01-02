"""
What an IoniTOF file says of its PTR reaction: the drift tube's conditions, the
reagent ion, the primary-ion and transmission tables, and the instrument.

A value the file does not record is None here, never a default and never an
error: an E/N is not derived from the drift voltage, the pressure and the
temperature, since the length of the drift tube is not in the file, and a reagent
the file does not name is not taken to be H3O+.

Only IoniTOF's tables are read: ``AddTraces/<group>/Data`` with its two-row
``Info`` of names and units. What IoniTOF calls a value differs between its
generations, so each is looked up by every name it is known by
(:data:`SPELLINGS`). The functions that take one quantity each
(:data:`CONDITIONS`) are where another file format would be added.

Everything per cycle is lined up with the reader's recorded cycles
(:attr:`mascope_ionicon.ionitof.Acquisition.rows`): cycle ``i`` here is cycle
``i`` of the signal. The format is the one ``docs/dev/ptr_tof_support.md``
records in section 2.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass

import h5py
import numpy as np

from mascope_ionicon.ionitof import Acquisition, _number, _text, read_acquisition


#: The groups of ``AddTraces`` that hold the reaction's conditions, in the order
#: they are looked in. The acquisition layout repeats in ``PTR-Instrument`` what
#: is in ``PTR-Reaction``; the reduced layout has ``PTR-Instrument`` alone.
CONDITION_GROUPS = ("AddTraces/PTR-Reaction", "AddTraces/PTR-Instrument")

#: The names each condition is known by, without the spaces IoniTOF pads some
#: with. Only measured values (``Act``): a set value is what was asked for, and
#: is often zero where nothing was.
SPELLINGS: dict[str, tuple[str, ...]] = {
    "drift_voltage": (
        "Udrift_Act",
        # In ptairMS's list of names, for a 2022 instrument. No file seen has it.
        "Udrift[Act]",
    ),
    "drift_pressure": ("p-Drift_Act",),
    "drift_temperature": (
        "T-Drift_Act",
        # The acquisition layout's name for it in PTR-Instrument.
        "Temp: T-Drift_Act",
        # In ptairMS's list of names, for a 2022 instrument. No file seen has it.
        "Temp: T-Drift[Act]",
    ),
    "reduced_field": ("E/N_Act",),
    "reagent_index": ("PrimIon_Act",),
}

PRIMARY_IONS = "PTR-PrimaryIons"
PROCESSED_PRIMARY_IONS = "PROCESSED/PrimaryIonSettings"
TRANSMISSION = "PTR-Transmission"
PROCESSED_TRANSMISSION = "PROCESSED/Transmission"

#: Where IoniTOF keeps its auto-calibration settings as traces: the group, and
#: what the names start with there. The acquisition layout, then the reduced one.
ACQUISITION_SERVER_TRACES = (
    ("AddTraces/DataCollection", "ACQ_SRV_"),
    ("AddTraces/Misc", "Misc.DataCollection.ACQ_SRV_"),
)

#: How many reagent segments the summary lists, and how many reagents at most.
#: An instrument that switches reagents every few seconds makes thousands of
#: segments a day, and the summary is stored with the file's properties.
MAX_SUMMARY_SEGMENTS = 100


@dataclass(frozen=True)
class Condition:
    """
    One condition of the reaction over a file.

    :param values: Its value in each recorded cycle, NaN in one it was not
        written for: a cycle past the end of the traces, or one whose traces are
        all zero.
    :param unit: The unit as the file states it, empty when it states none. The
        values are not converted.
    :param source: The trace it was read from, as ``<group>: <name>``.
    """

    values: np.ndarray
    unit: str
    source: str


@dataclass(frozen=True)
class ReagentSegment:
    """
    Cycles in a row that were measured with one reagent ion.

    :param first_cycle: The first of them, counted in recorded cycles from zero.
    :param last_cycle: The last of them, itself included.
    :param reagent: The reagent ion's name, or None when the file has no name
        for its index.
    :param index: The reagent's index as the file records it, or None for cycles
        it was not written for.
    """

    first_cycle: int
    last_cycle: int
    reagent: str | None
    index: int | None


def get_drift_voltage(h5_file, rows: np.ndarray) -> Condition | None:
    """The voltage over the drift tube, or None when the file has none.

    :param h5_file: An open IoniTOF file.
    :param rows: The row of each recorded cycle in the file's datasets.
    """
    return _condition(h5_file, rows, SPELLINGS["drift_voltage"])


def get_drift_pressure(h5_file, rows: np.ndarray) -> Condition | None:
    """The pressure in the drift tube, as :func:`get_drift_voltage`."""
    return _condition(h5_file, rows, SPELLINGS["drift_pressure"])


def get_drift_temperature(h5_file, rows: np.ndarray) -> Condition | None:
    """The temperature of the drift tube, as :func:`get_drift_voltage`."""
    return _condition(h5_file, rows, SPELLINGS["drift_temperature"])


def get_reduced_field(h5_file, rows: np.ndarray) -> Condition | None:
    """The reduced electric field E/N, as :func:`get_drift_voltage`. Only as the
    file records it: it is not derived from the other conditions."""
    return _condition(h5_file, rows, SPELLINGS["reduced_field"])


def get_reagent_index(h5_file, rows: np.ndarray) -> Condition | None:
    """The index of the reagent ion, counted from zero in the table of primary
    ions, as :func:`get_drift_voltage`."""
    return _condition(h5_file, rows, SPELLINGS["reagent_index"])


#: The conditions by Mascope's name for each, and what reads it.
CONDITIONS: dict[str, Callable[[h5py.File, np.ndarray], Condition | None]] = {
    "drift_voltage": get_drift_voltage,
    "drift_pressure": get_drift_pressure,
    "drift_temperature": get_drift_temperature,
    "reduced_field": get_reduced_field,
    "reagent_index": get_reagent_index,
}


def get_reaction_conditions(
    h5_file, acquisition: Acquisition | None = None
) -> dict[str, Condition | None]:
    """
    The conditions of the PTR reaction in each recorded cycle.

    :param h5_file: An open IoniTOF file (``mascope_tofwerk.tofwerk.open_h5_file``).
    :param acquisition: What the reader says of the file, when it has been asked
        already.
    :return: Every name of :data:`CONDITIONS`, with None for a condition the
        file does not record.
    """
    if acquisition is None:
        acquisition = read_acquisition(h5_file)
    return {name: read(h5_file, acquisition.rows) for name, read in CONDITIONS.items()}


def get_primary_ions(h5_file) -> dict | None:
    """
    The primary ions an IoniTOF file lists: what each is measured on, and the
    factor from that signal back to the primary ion. H3O+ is measured on
    H3(18)O+, at m/z 21.022 times 500.

    The acquisition's own table is taken before the one a later tool wrote.

    :param h5_file: An open IoniTOF file.
    :return: ``source``, the group it came from, and ``rows``: each with the
        ``index`` a reagent index refers to, the ``name`` (None when it has
        none), and the lists ``mz`` and ``multiplier``. Rows with neither a name
        nor an ion are left out. None when the file lists no primary ion.
    """
    names = _values(h5_file, f"{PRIMARY_IONS}/Descriptions", 1)
    # Primary ions x (m/z, multiplier) x ions each is measured on.
    pairs = _values(h5_file, f"{PRIMARY_IONS}/Masses_Factors", 3)
    rows = _primary_ion_rows(names, pairs)
    if rows:
        return {"source": PRIMARY_IONS, "rows": rows}
    names = _values(h5_file, f"{PROCESSED_PRIMARY_IONS}/PISettingNames", 1)
    # (m/z, multiplier) x primary ions: each is measured on one ion.
    settings = _values(h5_file, f"{PROCESSED_PRIMARY_IONS}/PISettings", 2)
    pairs = None if settings is None else settings.T[:, :, np.newaxis]
    rows = _primary_ion_rows(names, pairs)
    return {"source": PROCESSED_PRIMARY_IONS, "rows": rows} if rows else None


def get_transmission(h5_file) -> dict | None:
    """
    The transmission curves an IoniTOF file lists: how well the instrument
    transmits an ion, by m/z, relative to the best.

    The acquisition's own table is taken before the one a later tool wrote.

    :param h5_file: An open IoniTOF file.
    :return: ``source``, the group it came from, and ``rows``: each curve with
        its ``index`` in the file, its ``name`` and its ``voltage`` (None when it
        has none), and the lists ``mz`` and ``transmission``. Curves that
        transmit nothing at any m/z are left out. None when no curve is left.
    """
    # Curves x (m/z, transmission) x points, in both.
    rows = _transmission_rows(
        _values(h5_file, f"{TRANSMISSION}/Descriptions", 1),
        _values(h5_file, f"{TRANSMISSION}/Masses_Factors", 3),
        _values(h5_file, f"{TRANSMISSION}/Voltages", 1),
    )
    if rows:
        return {"source": TRANSMISSION, "rows": rows}
    curves = _values(h5_file, f"{PROCESSED_TRANSMISSION}/TransmissionData", 3)
    rows = _transmission_rows(None, curves, None)
    return {"source": PROCESSED_TRANSMISSION, "rows": rows} if rows else None


def get_reagent_segments(
    reagent_index: Condition | None, primary_ions: dict | None
) -> list[ReagentSegment] | None:
    """
    A file's cycles cut where its reagent ion changes.

    :param reagent_index: The reagent index of each cycle
        (:func:`get_reagent_index`).
    :param primary_ions: The table it is an index into
        (:func:`get_primary_ions`). Only the acquisition's own names a reagent: a
        later tool's table has an order of its own.
    :return: The segments in the order of the cycles, or None when the file does
        not record its reagent.
    """
    if reagent_index is None:
        return None
    names = {}
    if primary_ions is not None and primary_ions["source"] == PRIMARY_IONS:
        names = {row["index"]: row["name"] for row in primary_ions["rows"]}
    # An index that is not a whole number is no index. NaN is not one either.
    indices = [
        int(value) if float(value).is_integer() else None
        for value in reagent_index.values
    ]
    first = [i for i in range(len(indices)) if i == 0 or indices[i] != indices[i - 1]]
    last = [i - 1 for i in first[1:]] + [len(indices) - 1]
    return [
        ReagentSegment(start, stop, names.get(indices[start]), indices[start])
        for start, stop in zip(first, last, strict=True)
    ]


def get_acquisition_params(h5_file, acquisition: Acquisition | None = None) -> dict:
    """
    A summary of an IoniTOF file's acquisition, for
    ``SampleFileProps.acquisition_params``.

    It holds only what JSON has, and None for what the file does not record. Its
    size does not grow with the file.

    ``stated_cycle_s`` is the length the file gives its cycles, and ``cycle_s``
    the one the reader divides by (``Acquisition.cycle_s``), so a file where the
    two differ shows it. ``pulsing_period_ns`` includes ``start_delay_ns``.

    ``dead_time_correction`` is what was done at acquisition. A correction a
    later tool made is not in it.

    ``reagent`` lists at most :data:`MAX_SUMMARY_SEGMENTS` segments, the first
    ones, beside how many the file has. :func:`get_reagent_segments` gives all.
    Its ``reagents`` name each reagent of the whole file once, in the order they
    came in, those past the listed segments included. Cycles the reagent was not
    recorded for add none.

    :param h5_file: An open IoniTOF file (``mascope_tofwerk.tofwerk.open_h5_file``).
    :param acquisition: What the reader says of the file, when it has been asked
        already.
    """
    if acquisition is None:
        acquisition = read_acquisition(h5_file)
    attrs = h5_file.attrs
    conditions = get_reaction_conditions(h5_file, acquisition)
    reagent_index = conditions.pop("reagent_index")
    primary_ions = get_primary_ions(h5_file)
    stated_ms = _number(attrs.get("Single Spec Duration (ms)"))
    return {
        "source": "ionitof",
        "layout": acquisition.layout,
        "instrument": {
            "type": _name(attrs.get("InstrumentType")),
            "subtype": _name(attrs.get("InstSubType")),
            "serial": _name(attrs.get("InstSerial#")),
        },
        "cycles": int(acquisition.rows.size),
        "dropped_cycles": int(acquisition.dropped),
        "stated_cycle_s": None if stated_ms is None else stated_ms / 1000.0,
        "cycle_s": acquisition.cycle_s,
        "timebin_width_ps": acquisition.timebin_width_ps,
        "pulsing_period_ns": _number(attrs.get("Pulsing Period (ns)")),
        "start_delay_ns": _number(attrs.get("Start Delay (ns)")),
        "dead_time_correction": {
            "applied": _flag(attrs.get("PoissonEnabled")),
            "dead_time_ns": _number(attrs.get("PoissonDeadTime (ns)")),
        },
        "calibration_source": acquisition.calibration.source,
        "auto_calibration": _auto_calibration(h5_file, acquisition.rows),
        "conditions": {
            name: _condition_summary(condition)
            for name, condition in conditions.items()
        },
        "reagent": _reagent_summary(reagent_index, primary_ions),
        "primary_ions": primary_ions,
        "transmission": get_transmission(h5_file),
    }


def _condition(
    h5_file,
    rows: np.ndarray,
    spellings: Iterable[str],
    groups: Iterable[str] = CONDITION_GROUPS,
    zero_rows_written: bool = False,
) -> Condition | None:
    """
    A trace under the first of its names that holds a value in a recorded cycle,
    group by group, or None when none does.

    A row of a group that holds nothing but zeros and NaN was never written, and
    has no value: a drift tube in use is not at 0 V and 0 mbar, and the zero in the
    reagent's column would read as H3O+. A zero beside other values is a value.

    :param zero_rows_written: Take such a row as written all the same, for a
        group whose traces can all be zero.
    """
    for group in groups:
        info = _values(h5_file, f"{group}/Info", 2)
        data = h5_file.get(f"{group}/Data")
        if info is None or info.shape[0] < 2:
            continue
        if not isinstance(data, h5py.Dataset) or data.ndim != 2:
            continue
        data = data[()]
        # The traces can be shorter than the spectra in an aborted file.
        written = rows < data.shape[0]
        if not zero_rows_written:
            filled = (np.isfinite(data) & (data != 0)).any(axis=1)
            written[written] = filled[rows[written]]
        names, units = [[_text(text).strip() for text in row] for row in info[:2]]
        for name in spellings:
            if name not in names or names.index(name) >= data.shape[1]:
                continue
            column = names.index(name)
            # A float type that holds the stored one: NaN marks a missing value.
            dtype = np.promote_types(data.dtype, np.float32)
            values = np.full(rows.size, np.nan, dtype=dtype)
            values[written] = data[rows[written], column]
            if np.isfinite(values).any():
                return Condition(values, units[column], f"{group}: {name}")
    return None


def _values(h5_file, path: str, ndim: int) -> np.ndarray | None:
    """A dataset of the given number of dimensions, read, or None."""
    dataset = h5_file.get(path)
    if not isinstance(dataset, h5py.Dataset) or dataset.ndim != ndim:
        return None
    return dataset[()]


def _name(value) -> str | None:
    """A text without its padding, None when it is missing or empty."""
    return _text(value).strip() or None


def _flag(value) -> bool | None:
    """An attribute that IoniTOF writes as the word True or False, None when it
    is missing or anything else."""
    return {"true": True, "false": False}.get(_text(value).strip().lower())


def _decimal(value) -> float:
    """
    A stored number as a float with the digits it was stored with.

    Most of IoniTOF's numbers are float32. 21.0221 is stored as one, and would
    come back as 21.022100448608398.
    """
    return float(str(value))


def _named(names: np.ndarray | None, index: int) -> str | None:
    """The name at an index of a list that may be missing or shorter."""
    return _name(names[index]) if names is not None and index < len(names) else None


def _points(pair: np.ndarray) -> tuple[list[float], list[float]]:
    """The m/z and the factors of one row of a table, without its empty slots."""
    mz, factor = pair[0], pair[1]
    used = np.isfinite(mz) & np.isfinite(factor) & (mz > 0)
    return [_decimal(m) for m in mz[used]], [_decimal(f) for f in factor[used]]


def _primary_ion_rows(names: np.ndarray | None, pairs: np.ndarray | None) -> list[dict]:
    """The rows of a table of primary ions that hold a name or an ion."""
    if pairs is None or pairs.shape[1] < 2:
        return []
    rows = []
    for index, pair in enumerate(pairs):
        name = _named(names, index)
        mz, multiplier = _points(pair)
        if name or mz:
            rows.append(
                {"index": index, "name": name, "mz": mz, "multiplier": multiplier}
            )
    return rows


def _transmission_rows(
    names: np.ndarray | None, curves: np.ndarray | None, voltages: np.ndarray | None
) -> list[dict]:
    """The curves of a transmission table that transmit at some m/z."""
    if curves is None or curves.shape[1] < 2:
        return []
    rows = []
    for index, curve in enumerate(curves):
        mz, transmission = _points(curve)
        # File B's second curve is one m/z that transmits nothing: a slip of
        # whoever filled in the table.
        if not any(value > 0 for value in transmission):
            continue
        voltage = None
        if voltages is not None and index < len(voltages):
            voltage = _number(_decimal(voltages[index]))
        rows.append(
            {
                "index": index,
                "name": _named(names, index),
                "voltage": voltage,
                "mz": mz,
                "transmission": transmission,
            }
        )
    return rows


def _condition_summary(condition: Condition | None) -> dict | None:
    """A condition's median and range over the cycles it was written for."""
    if condition is None:
        return None
    values = condition.values[np.isfinite(condition.values)]
    return {
        "median": _decimal(np.median(values)),
        "min": _decimal(values.min()),
        "max": _decimal(values.max()),
        "unit": condition.unit,
        "source": condition.source,
    }


def _reagent_summary(
    reagent_index: Condition | None, primary_ions: dict | None
) -> dict | None:
    """The reagents and their segments for the summary, None when the file
    records none."""
    segments = get_reagent_segments(reagent_index, primary_ions)
    if segments is None:
        return None
    reagents = {
        segment.index: segment.reagent
        for segment in segments
        if segment.index is not None
    }
    return {
        "source": reagent_index.source,
        "reagents": [
            {"index": index, "reagent": reagent}
            for index, reagent in list(reagents.items())[:MAX_SUMMARY_SEGMENTS]
        ],
        "segment_count": len(segments),
        "segments": [
            {
                "first_cycle": segment.first_cycle,
                "last_cycle": segment.last_cycle,
                "reagent": segment.reagent,
                "index": segment.index,
            }
            for segment in segments[:MAX_SUMMARY_SEGMENTS]
        ],
    }


def _auto_calibration(h5_file, rows: np.ndarray) -> dict:
    """Whether IoniTOF calibrated again while it acquired, and how often: from
    the root attributes, or from the traces where the root has none."""

    def trace(name: str) -> float | None:
        for group, prefix in ACQUISITION_SERVER_TRACES:
            # Off, and a period of zero, are settings.
            found = _condition(
                h5_file, rows, [prefix + name], [group], zero_rows_written=True
            )
            if found is not None:
                return _condition_summary(found)["median"]
        return None

    enabled = _flag(h5_file.attrs.get("AutoCalEnabled"))
    if enabled is None:
        on_off = trace("AutoCalOnOff_Set")
        enabled = None if on_off is None else on_off > 0
    period_s = _number(h5_file.attrs.get("AutoCalPeriod (s)"))
    if period_s is None:
        period_s = trace("AutoCalPeriod_sec_Set")
    return {"enabled": enabled, "period_s": period_s}
