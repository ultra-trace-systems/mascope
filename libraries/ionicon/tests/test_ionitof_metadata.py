"""
What an IoniTOF file says of its PTR reaction and its instrument
(``mascope_ionicon.metadata``), on both synthetic layouts and on the committed
fixture.

The synthetic writer gives every cycle the same conditions, so the tests that
need more write their own traces over the writer's (:func:`_set_traces`).
"""

import json
from pathlib import Path

import h5py
import numpy as np
import pytest
from ionicon_test_support import (
    ACQUISITION,
    E_N_TD,
    LAYOUTS,
    P_DRIFT_MBAR,
    PRIMARY_IONS,
    REDUCED,
    STRING_DTYPE,
    T_DRIFT_C,
    TRANSMISSION,
    U_DRIFT_V,
    Peak,
    write_ionitof_file,
)

from mascope_ionicon.ionitof import INTENSITIES, TIMES, read_acquisition
from mascope_ionicon.metadata import (
    CONDITIONS,
    MAX_SUMMARY_SEGMENTS,
    Condition,
    ReagentSegment,
    get_acquisition_params,
    get_primary_ions,
    get_reaction_conditions,
    get_reagent_segments,
    get_transmission,
)


FIXTURE = (
    Path(__file__).parent / "test_files" / "zenodo13869976_test3_7_5cycles.h5"
).as_posix()

REACTION = "AddTraces/PTR-Reaction"
INSTRUMENT = "AddTraces/PTR-Instrument"

#: What the brief allows a summary.
SUMMARY_LIMIT_BYTES = 20_000

#: One peak on a short axis: the spectra matter here only for which were written.
PEAKS = (Peak(21.0221, 1000.0, 4000.0),)
SHORT = {"bins": 30_000, "peaks": PEAKS}


def _write(tmp_path, layout=ACQUISITION, **kwargs):
    return write_ionitof_file(tmp_path / "data.h5", layout, **{**SHORT, **kwargs})


def _set_traces(path, group, traces, dtype=np.float32):
    """Replace a group of traces: ``{name: (unit, a value per row)}``."""
    with h5py.File(path, "a") as h5:
        if group in h5:
            del h5[group]
        names, units = list(traces), [unit for unit, _ in traces.values()]
        info = [[text.encode("latin-1") for text in row] for row in (names, units)]
        h5[f"{group}/Info"] = np.array(info, dtype=STRING_DTYPE)
        columns = [values for _, values in traces.values()]
        h5[f"{group}/Data"] = np.array(columns, dtype=dtype).T


def _replace(path, name, data):
    with h5py.File(path, "a") as h5:
        del h5[name]
        if data is not None:
            h5[name] = data


def _set_attrs(path, **attrs):
    with h5py.File(path, "a") as h5:
        for name, value in attrs.items():
            h5.attrs[name] = value


def _read(path, function):
    with h5py.File(path, "r") as h5:
        return function(h5)


def _conditions(path):
    return _read(path, get_reaction_conditions)


def _summary(path):
    summary = _read(path, get_acquisition_params)
    text = json.dumps(summary, allow_nan=False)
    assert json.loads(text) == summary
    assert len(text.encode()) < SUMMARY_LIMIT_BYTES
    return summary


class TestConditions:
    def test_the_acquisition_layout_records_all_of_them(self, tmp_path):
        conditions = _conditions(_write(tmp_path, reagent=[0, 0, 1, 1]))
        found = {
            name: (condition.values.tolist(), condition.unit, condition.source)
            for name, condition in conditions.items()
        }
        assert found == {
            "drift_voltage": ([U_DRIFT_V] * 4, "V", f"{REACTION}: Udrift_Act"),
            "drift_pressure": (
                [np.float32(P_DRIFT_MBAR)] * 4,
                "mbar",
                f"{REACTION}: p-Drift_Act",
            ),
            "drift_temperature": ([T_DRIFT_C] * 4, "°C", f"{REACTION}: T-Drift_Act"),
            "reduced_field": ([E_N_TD] * 4, "Td", f"{REACTION}: E/N_Act"),
            "reagent_index": ([0, 0, 1, 1], "", f"{REACTION}: PrimIon_Act"),
        }

    def test_the_reduced_layout_records_pressure_and_temperature(self, tmp_path):
        """Under names padded with a space, in PTR-Instrument."""
        conditions = _conditions(_write(tmp_path, REDUCED))
        assert list(conditions) == list(CONDITIONS)
        pressure = conditions["drift_pressure"]
        np.testing.assert_array_equal(pressure.values, [np.float32(P_DRIFT_MBAR)] * 4)
        assert (pressure.unit, pressure.source) == (
            "mbar",
            f"{INSTRUMENT}: p-Drift_Act",
        )
        temperature = conditions["drift_temperature"]
        np.testing.assert_array_equal(temperature.values, [T_DRIFT_C] * 4)
        assert temperature.source == f"{INSTRUMENT}: T-Drift_Act"
        for name in ("drift_voltage", "reduced_field", "reagent_index"):
            assert conditions[name] is None

    @pytest.mark.parametrize(
        ("name", "spelling"),
        [
            # File A repeats its conditions in PTR-Instrument under these.
            ("drift_voltage", "Udrift_Act"),
            ("drift_pressure", "p-Drift_Act"),
            ("drift_temperature", "Temp: T-Drift_Act"),
            ("reduced_field", "E/N_Act"),
            ("reagent_index", "PrimIon_Act"),
            # ptairMS looks for these. No real file has confirmed them.
            ("drift_voltage", "Udrift[Act]"),
            ("drift_temperature", "Temp: T-Drift[Act]"),
        ],
    )
    @pytest.mark.parametrize("group", [REACTION, INSTRUMENT])
    def test_every_spelling_is_known_in_both_groups(
        self, tmp_path, group, name, spelling
    ):
        path = _write(tmp_path)
        _replace(path, REACTION, None)
        _replace(path, INSTRUMENT, None)
        _set_traces(
            path,
            group,
            {"Other_Act": ("A", [9, 9, 9, 9]), spelling: ("unit ", [1, 2, 3, 4])},
        )
        conditions = _conditions(path)
        found = conditions.pop(name)
        assert found.values.tolist() == [1, 2, 3, 4]
        assert (found.unit, found.source) == ("unit", f"{group}: {spelling}")
        assert set(conditions.values()) == {None}

    def test_the_reaction_group_comes_first(self, tmp_path):
        path = _write(tmp_path)
        _set_traces(path, INSTRUMENT, {"Udrift_Act": ("V", [1, 1, 1, 1])})
        assert _conditions(path)["drift_voltage"].values.tolist() == [U_DRIFT_V] * 4

    def test_a_trace_without_a_value_is_passed_over(self, tmp_path):
        path = _write(tmp_path)
        _set_traces(path, REACTION, {"Udrift_Act": ("V", [np.nan] * 4)})
        assert _conditions(path)["drift_voltage"] is None
        _set_traces(path, INSTRUMENT, {"Udrift_Act": ("V", [1, 2, 3, 4])})
        voltage = _conditions(path)["drift_voltage"]
        assert voltage.values.tolist() == [1, 2, 3, 4]
        assert voltage.source == f"{INSTRUMENT}: Udrift_Act"

    def test_a_set_value_is_not_a_condition(self, tmp_path):
        path = _write(tmp_path)
        _replace(path, INSTRUMENT, None)
        _set_traces(path, REACTION, {"Udrift_Set": ("V", [600] * 4)})
        assert set(_conditions(path).values()) == {None}

    def test_e_n_is_not_derived(self, tmp_path):
        path = _write(tmp_path)
        _set_traces(
            path,
            REACTION,
            {
                "Udrift_Act": ("V", [600] * 4),
                "p-Drift_Act": ("mbar", [2.3] * 4),
                "T-Drift_Act": ("°C", [80] * 4),
            },
        )
        conditions = _conditions(path)
        assert conditions["reduced_field"] is None
        assert conditions["drift_voltage"] is not None
        assert _summary(path)["conditions"]["reduced_field"] is None

    @pytest.mark.parametrize("broken", ["no traces", "no Data", "no Info"])
    def test_a_missing_table_is_no_error(self, tmp_path, broken):
        path = _write(tmp_path)
        if broken == "no traces":
            _replace(path, "AddTraces", None)
        else:
            for group in (REACTION, INSTRUMENT):
                _replace(path, f"{group}/{broken.removeprefix('no ')}", None)
        assert set(_conditions(path).values()) == {None}
        assert _summary(path)["reagent"] is None

    @pytest.mark.parametrize(
        ("dataset", "shape"),
        [("Info", (2,)), ("Info", (1, 12)), ("Data", (4,)), ("Data", (4, 0))],
    )
    def test_a_table_of_another_shape_is_no_error(self, tmp_path, dataset, shape):
        path = _write(tmp_path)
        _replace(path, INSTRUMENT, None)
        with h5py.File(path, "r") as h5:
            stored = h5[f"{REACTION}/{dataset}"][()]
        _replace(path, f"{REACTION}/{dataset}", np.resize(stored, shape))
        assert set(_conditions(path).values()) == {None}

    def test_whole_numbers_are_read_too(self, tmp_path):
        """And a cycle without one is missing, which no whole number can say."""
        path = _write(tmp_path)
        _set_traces(
            path,
            REACTION,
            {"PrimIon_Act": ("", [0, 0, 1]), "Udrift_Act": ("V", [600] * 3)},
            dtype=np.int32,
        )
        index = _conditions(path)["reagent_index"].values
        np.testing.assert_array_equal(index, [0, 0, 1, np.nan])


class TestCycles:
    """A condition's cycle i is the signal's cycle i."""

    @pytest.mark.parametrize("layout", LAYOUTS)
    def test_rows_never_written_are_left_out(self, tmp_path, layout):
        """Row 1 has no time, and the spectra of the last two are all zero."""
        path = _write(tmp_path, layout, cycles=6)
        pressures = [2, 99, 3, 4, 99, 99]
        for group in (REACTION, INSTRUMENT):
            _set_traces(
                path,
                group,
                {
                    "p-Drift_Act": ("mbar", pressures),
                    "PrimIon_Act": ("Idx", [0, 3, 0, 1, 3, 3]),
                },
            )
        with h5py.File(path, "a") as h5:
            h5[TIMES][1] = 0.0
            h5[INTENSITIES][4:] = 0.0
        conditions = _conditions(path)
        assert conditions["drift_pressure"].values.tolist() == [2, 3, 4]

        summary = _summary(path)
        assert (summary["cycles"], summary["dropped_cycles"]) == (3, 3)
        pressure = summary["conditions"]["drift_pressure"]
        assert [pressure[key] for key in ("median", "min", "max")] == [3, 2, 4]
        # Segments count recorded cycles, not rows of the file.
        assert [
            (segment["first_cycle"], segment["last_cycle"], segment["index"])
            for segment in summary["reagent"]["segments"]
        ] == [(0, 1, 0), (2, 2, 1)]

    def test_traces_shorter_than_the_spectra(self, tmp_path):
        """A cycle a trace was not written for has no value, and neither the
        median nor a segment counts one for it."""
        path = _write(tmp_path, cycles=5)
        _set_traces(
            path,
            REACTION,
            {"Udrift_Act": ("V", [1, 2, 6]), "PrimIon_Act": ("Idx", [0, 0, 0])},
        )
        voltage = _conditions(path)["drift_voltage"].values
        np.testing.assert_array_equal(voltage, [1, 2, 6, np.nan, np.nan])
        summary = _summary(path)
        assert summary["conditions"]["drift_voltage"] == {
            "median": 2.0,
            "min": 1.0,
            "max": 6.0,
            "unit": "V",
            "source": f"{REACTION}: Udrift_Act",
        }
        assert summary["reagent"]["segments"] == [
            {"first_cycle": 0, "last_cycle": 2, "reagent": "H3O+", "index": 0},
            {"first_cycle": 3, "last_cycle": 4, "reagent": None, "index": None},
        ]

    @pytest.mark.parametrize("empty", [0.0, np.nan])
    def test_a_row_of_zeros_was_never_written(self, tmp_path, empty):
        """It is not H3O+ at 0 V. Row 1 has no time, so row 3 is cycle 2. A cycle
        with one zero beside other values keeps it."""
        path = _write(tmp_path, cycles=5)
        _set_traces(
            path,
            REACTION,
            {
                "Udrift_Act": ("V", [500, 9, 0, 0, 600]),
                "PrimIon_Act": ("Idx", [3, 9, 3, 0, 3]),
                "Other_Act": ("", [1, 9, 1, empty, 1]),
            },
        )
        with h5py.File(path, "a") as h5:
            h5[TIMES][1] = 0.0
        voltage = _conditions(path)["drift_voltage"].values
        np.testing.assert_array_equal(voltage, [500, 0, np.nan, 600])
        summary = _summary(path)
        assert summary["conditions"]["drift_voltage"]["median"] == 500.0
        assert summary["reagent"]["segments"] == [
            {"first_cycle": 0, "last_cycle": 1, "reagent": "NO+", "index": 3},
            {"first_cycle": 2, "last_cycle": 2, "reagent": None, "index": None},
            {"first_cycle": 3, "last_cycle": 3, "reagent": "NO+", "index": 3},
        ]

    def test_a_group_of_zeros_is_passed_over(self, tmp_path):
        path = _write(tmp_path)
        zeros = {"Udrift_Act": ("V", [0] * 4), "PrimIon_Act": ("Idx", [0] * 4)}
        _set_traces(path, REACTION, zeros)
        _set_traces(
            path,
            INSTRUMENT,
            {"Udrift_Act": ("V", [600] * 4), "PrimIon_Act": ("Idx", [1] * 4)},
        )
        conditions = _conditions(path)
        for name, value, trace in (
            ("drift_voltage", 600, "Udrift_Act"),
            ("reagent_index", 1, "PrimIon_Act"),
        ):
            assert conditions[name].values.tolist() == [value] * 4
            assert conditions[name].source == f"{INSTRUMENT}: {trace}"

        _set_traces(path, INSTRUMENT, zeros)
        assert set(_conditions(path).values()) == {None}
        assert _summary(path)["reagent"] is None

    def test_an_acquisition_read_before_is_used(self, tmp_path):
        """And not read again: here it is of fewer cycles than the file holds."""
        other = _write(tmp_path, cycles=2)
        acquisition = _read(other, read_acquisition)
        path = _write(tmp_path, cycles=4)
        with h5py.File(path, "r") as h5:
            conditions = get_reaction_conditions(h5, acquisition)
            summary = get_acquisition_params(h5, acquisition)
        assert conditions["drift_voltage"].values.size == 2
        assert summary["cycles"] == 2
        assert summary["reagent"]["segments"][-1]["last_cycle"] == 1


class TestReagentSegments:
    def _segments(self, path):
        with h5py.File(path, "r") as h5:
            return get_reagent_segments(
                get_reaction_conditions(h5)["reagent_index"], get_primary_ions(h5)
            )

    def test_a_switch_and_back(self, tmp_path):
        path = _write(tmp_path, cycles=6, reagent=[0, 0, 1, 1, 1, 0])
        assert self._segments(path) == [
            ReagentSegment(0, 1, "H3O+", 0),
            ReagentSegment(2, 4, "O2+", 1),
            ReagentSegment(5, 5, "H3O+", 0),
        ]
        assert _summary(path)["reagent"] == {
            "source": f"{REACTION}: PrimIon_Act",
            "reagents": [
                {"index": 0, "reagent": "H3O+"},
                {"index": 1, "reagent": "O2+"},
            ],
            "segment_count": 3,
            "segments": [
                {"first_cycle": 0, "last_cycle": 1, "reagent": "H3O+", "index": 0},
                {"first_cycle": 2, "last_cycle": 4, "reagent": "O2+", "index": 1},
                {"first_cycle": 5, "last_cycle": 5, "reagent": "H3O+", "index": 0},
            ],
        }

    def test_one_reagent_is_one_segment(self, tmp_path):
        path = _write(tmp_path, reagent=3)
        assert self._segments(path) == [ReagentSegment(0, 3, "NO+", 3)]

    def test_a_name_goes_by_its_slot_in_the_table(self, tmp_path):
        """Slot 1 is empty, so the table lists NO+ third and keeps it at 3."""
        path = _write(tmp_path, reagent=3)
        with h5py.File(path, "a") as h5:
            h5["PTR-PrimaryIons/Masses_Factors"][1] = 0.0
            h5["PTR-PrimaryIons/Descriptions"][1] = b""
        assert [row["index"] for row in _read(path, get_primary_ions)["rows"]] == [
            0,
            2,
            3,
        ]
        assert self._segments(path) == [ReagentSegment(0, 3, "NO+", 3)]

    def test_not_recorded_is_not_h3o(self, tmp_path):
        path = _write(tmp_path, REDUCED)
        assert self._segments(path) is None
        assert _summary(path)["reagent"] is None

    @pytest.mark.parametrize(
        ("value", "index"), [(7, 7), (-1, -1), (0.5, None), (np.nan, None)]
    )
    def test_an_index_that_names_no_ion_has_no_name(self, tmp_path, value, index):
        """An index below zero does not count from the table's end."""
        path = _write(tmp_path)
        _set_traces(
            path,
            REACTION,
            {
                "PrimIon_Act": ("Idx", [0, value, value, 0]),
                "Udrift_Act": ("V", [600] * 4),
            },
        )
        assert self._segments(path) == [
            ReagentSegment(0, 0, "H3O+", 0),
            ReagentSegment(1, 2, None, index),
            ReagentSegment(3, 3, "H3O+", 0),
        ]

    def test_a_later_tools_table_names_no_reagent(self, tmp_path):
        path = _write(tmp_path)
        _replace(path, "PTR-PrimaryIons", None)
        _write_processed_ions(path, ["NO+"], [30.99], [250.0])
        assert self._segments(path) == [ReagentSegment(0, 3, None, 0)]

    def test_no_table_names_no_reagent(self):
        index = Condition(np.array([0.0, 0.0]), "Idx", "trace")
        assert get_reagent_segments(index, None) == [ReagentSegment(0, 1, None, 0)]

    def test_the_summary_lists_the_first_of_many(self, tmp_path):
        cycles = 3 * MAX_SUMMARY_SEGMENTS
        path = _write(tmp_path, cycles=cycles, reagent=np.arange(cycles) % 2)
        assert len(self._segments(path)) == cycles
        reagent = _summary(path)["reagent"]
        assert reagent["segment_count"] == cycles
        assert len(reagent["segments"]) == MAX_SUMMARY_SEGMENTS
        assert [segment["first_cycle"] for segment in reagent["segments"]] == list(
            range(MAX_SUMMARY_SEGMENTS)
        )

    def test_the_summary_names_a_reagent_past_the_listed_segments(self, tmp_path):
        switches = [0, 3] * MAX_SUMMARY_SEGMENTS
        path = _write(tmp_path, cycles=len(switches) + 1, reagent=[*switches, 1])
        reagent = _summary(path)["reagent"]
        assert {segment["index"] for segment in reagent["segments"]} == {0, 3}
        assert reagent["reagents"] == [
            {"index": 0, "reagent": "H3O+"},
            {"index": 3, "reagent": "NO+"},
            {"index": 1, "reagent": "O2+"},
        ]

    def test_cycles_without_an_index_add_no_reagent(self, tmp_path):
        path = _write(tmp_path)
        _set_traces(
            path,
            REACTION,
            {
                "PrimIon_Act": ("Idx", [0, np.nan, 7, 0.5]),
                "Udrift_Act": ("V", [600] * 4),
            },
        )
        reagent = _summary(path)["reagent"]
        assert reagent["segment_count"] == 4
        assert reagent["reagents"] == [
            {"index": 0, "reagent": "H3O+"},
            {"index": 7, "reagent": None},
        ]

    def test_the_summary_stays_small_whatever_the_trace_holds(self, tmp_path):
        """A trace that counts up is no list of reagents, and is stored as one
        of bounded length."""
        cycles = 3 * MAX_SUMMARY_SEGMENTS
        path = _write(tmp_path, cycles=cycles)
        _set_traces(
            path,
            REACTION,
            {
                "PrimIon_Act": ("Idx", np.arange(cycles)),
                "Udrift_Act": ("V", [600] * cycles),
            },
        )
        reagent = _summary(path)["reagent"]
        assert [row["index"] for row in reagent["reagents"]] == list(
            range(MAX_SUMMARY_SEGMENTS)
        )


def _write_processed_ions(path, names, mz, multiplier):
    with h5py.File(path, "a") as h5:
        group = h5.create_group("PROCESSED/PrimaryIonSettings")
        group["PISettingNames"] = np.array([n.encode() for n in names], STRING_DTYPE)
        group["PISettings"] = np.array([mz, multiplier], dtype=np.float64)


def _write_processed_transmission(path, curves):
    with h5py.File(path, "a") as h5:
        h5["PROCESSED/Transmission/TransmissionData"] = np.array(
            curves, dtype=np.float32
        )


class TestPrimaryIons:
    def test_the_acquisitions_own_table(self, tmp_path):
        """Ten slots, four of them filled."""
        assert _read(_write(tmp_path), get_primary_ions) == {
            "source": "PTR-PrimaryIons",
            "rows": [
                {"index": index, "name": name, "mz": [mz], "multiplier": [factor]}
                for index, (name, mz, factor) in enumerate(PRIMARY_IONS)
            ],
        }

    def test_it_comes_before_a_later_tools(self, tmp_path):
        path = _write(tmp_path)
        _write_processed_ions(path, ["NO+"], [30.99], [250.0])
        assert _read(path, get_primary_ions)["source"] == "PTR-PrimaryIons"

    @pytest.mark.parametrize("raw", ["missing", "empty"])
    def test_a_later_tools_table_when_it_has_none(self, tmp_path, raw):
        path = _write(tmp_path)
        _replace(path, "PTR-PrimaryIons/Descriptions", None)
        _replace(
            path,
            "PTR-PrimaryIons/Masses_Factors",
            None if raw == "missing" else np.zeros((10, 2, 10)),
        )
        assert _read(path, get_primary_ions) is None
        _write_processed_ions(
            path, ["H3O+", "", "NO+"], [21.022, 0, 30.99], [500, 0, 9]
        )
        assert _read(path, get_primary_ions) == {
            "source": "PROCESSED/PrimaryIonSettings",
            "rows": [
                {"index": 0, "name": "H3O+", "mz": [21.022], "multiplier": [500.0]},
                {"index": 2, "name": "NO+", "mz": [30.99], "multiplier": [9.0]},
            ],
        }

    def test_rows_keep_their_index_and_drop_their_empty_slots(self, tmp_path):
        """A row with a name alone stays, since a reagent index can refer to
        it; so does an ion without a name."""
        path = _write(tmp_path)
        pairs = np.zeros((5, 2, 4), dtype=np.float32)
        pairs[1] = [[21.0221, 0, 39.0327, np.nan], [500, 0, 250, 1]]
        pairs[3] = [[30.99, 5, 0, np.inf], [250, np.nan, 7, 1]]
        _replace(path, "PTR-PrimaryIons/Masses_Factors", pairs)
        names = np.array([b"", b"H3O+ ", b"O2+"], dtype=STRING_DTYPE)
        _replace(path, "PTR-PrimaryIons/Descriptions", names)
        assert _read(path, get_primary_ions)["rows"] == [
            {
                "index": 1,
                "name": "H3O+",
                "mz": [21.0221, 39.0327],
                "multiplier": [500.0, 250.0],
            },
            {"index": 2, "name": "O2+", "mz": [], "multiplier": []},
            {"index": 3, "name": None, "mz": [30.99], "multiplier": [250.0]},
        ]

    @pytest.mark.parametrize("shape", [(10, 1, 10), (10, 2)])
    def test_a_table_of_another_shape_is_none(self, tmp_path, shape):
        path = _write(tmp_path)
        _replace(path, "PTR-PrimaryIons/Masses_Factors", np.ones(shape))
        assert _read(path, get_primary_ions) is None


class TestTransmission:
    def test_the_acquisitions_own_curve(self, tmp_path):
        name, mz, transmission = TRANSMISSION
        assert _read(_write(tmp_path), get_transmission) == {
            "source": "PTR-Transmission",
            "rows": [
                {
                    "index": 0,
                    "name": name,
                    "voltage": None,
                    "mz": list(mz),
                    "transmission": list(transmission),
                }
            ],
        }

    def test_empty_curves_and_points_are_dropped(self, tmp_path):
        """The third is file B's: one m/z that transmits nothing. A zero within
        a curve is a value of it."""
        path = _write(tmp_path)
        curves = np.zeros((4, 2, 4), dtype=np.float32)
        curves[1] = [[21, 59, 137, 0], [0, 0.55, 1, 0]]
        curves[2] = [[0, 0, 12, 0], [0, 0, 0, 0]]
        curves[3] = [[21, 0, 0, 0], [0.5, 0, 0, 0]]
        _replace(path, "PTR-Transmission/Masses_Factors", curves)
        _replace(
            path,
            "PTR-Transmission/Descriptions",
            np.array([b"", b"Trans", b"", b""], dtype=STRING_DTYPE),
        )
        with h5py.File(path, "a") as h5:
            h5["PTR-Transmission/Voltages"] = np.array([0, 600.1, 0], dtype=np.float32)
        assert _read(path, get_transmission)["rows"] == [
            {
                "index": 1,
                "name": "Trans",
                "voltage": 600.1,
                "mz": [21.0, 59.0, 137.0],
                "transmission": [0.0, 0.55, 1.0],
            },
            {
                "index": 3,
                "name": None,
                "voltage": None,
                "mz": [21.0],
                "transmission": [0.5],
            },
        ]

    def test_a_voltage_that_is_no_number_is_none(self, tmp_path):
        path = _write(tmp_path)
        with h5py.File(path, "a") as h5:
            h5["PTR-Transmission/Voltages"] = np.array([np.nan], dtype=np.float32)
        assert _summary(path)["transmission"]["rows"][0]["voltage"] is None

    def test_it_comes_before_a_later_tools(self, tmp_path):
        path = _write(tmp_path)
        _write_processed_transmission(path, [[[21], [1]]])
        assert _read(path, get_transmission)["source"] == "PTR-Transmission"

    def test_a_later_tools_curve_when_it_has_none(self, tmp_path):
        path = _write(tmp_path)
        _replace(path, "PTR-Transmission/Masses_Factors", np.zeros((4, 2, 21)))
        assert _read(path, get_transmission) is None
        _write_processed_transmission(path, [[[21, 59], [0.25, 1]], [[12, 0], [0, 0]]])
        assert _read(path, get_transmission) == {
            "source": "PROCESSED/Transmission",
            "rows": [
                {
                    "index": 0,
                    "name": None,
                    "voltage": None,
                    "mz": [21.0, 59.0],
                    "transmission": [0.25, 1.0],
                }
            ],
        }

    @pytest.mark.parametrize("shape", [(4, 1, 21), (4, 2)])
    def test_a_table_of_another_shape_is_none(self, tmp_path, shape):
        path = _write(tmp_path)
        _replace(path, "PTR-Transmission/Masses_Factors", np.ones(shape))
        assert _read(path, get_transmission) is None


class TestSummary:
    def test_of_the_acquisition_layout(self, tmp_path):
        path = _write(tmp_path, start_delay_ns=3000.0, pulsing_period_ns=20_000.0)
        _set_attrs(
            path,
            **{
                "InstSubType": np.array([b"model "], dtype=STRING_DTYPE),
                "InstSerial#": np.array([b"no. 1"], dtype=STRING_DTYPE),
                "PoissonEnabled": np.array([b"True"]),
                "PoissonDeadTime (ns)": np.array([12.0]),
                "AutoCalEnabled": np.array([b"True"]),
                "AutoCalPeriod (s)": np.array([60.0]),
            },
        )
        summary = _summary(path)
        primary_ions = summary.pop("primary_ions")
        transmission = summary.pop("transmission")
        assert primary_ions == _read(path, get_primary_ions)
        assert transmission == _read(path, get_transmission)
        assert summary == {
            "source": "ionitof",
            "layout": "acquisition",
            "instrument": {"type": "IoniTof", "subtype": "model", "serial": "no. 1"},
            "cycles": 4,
            "dropped_cycles": 0,
            "stated_cycle_s": 1.0,
            "cycle_s": 1.0,
            "timebin_width_ps": 100.0,
            "pulsing_period_ns": 20_000.0,
            "start_delay_ns": 3000.0,
            "dead_time_correction": {"applied": True, "dead_time_ns": 12.0},
            "calibration_source": "CALdata/Spectrum",
            "auto_calibration": {"enabled": True, "period_s": 60.0},
            "conditions": {
                name: {
                    "median": value,
                    "min": value,
                    "max": value,
                    "unit": unit,
                    "source": f"{REACTION}: {trace}",
                }
                for name, value, unit, trace in (
                    ("drift_voltage", U_DRIFT_V, "V", "Udrift_Act"),
                    ("drift_pressure", P_DRIFT_MBAR, "mbar", "p-Drift_Act"),
                    ("drift_temperature", T_DRIFT_C, "°C", "T-Drift_Act"),
                    ("reduced_field", E_N_TD, "Td", "E/N_Act"),
                )
            },
            "reagent": {
                "source": f"{REACTION}: PrimIon_Act",
                "reagents": [{"index": 0, "reagent": "H3O+"}],
                "segment_count": 1,
                "segments": [
                    {"first_cycle": 0, "last_cycle": 3, "reagent": "H3O+", "index": 0}
                ],
            },
        }

    def test_of_the_reduced_layout(self, tmp_path):
        summary = _summary(_write(tmp_path, REDUCED))
        assert summary["layout"] == "reduced"
        assert summary["calibration_source"] == "AddTraces/Misc"
        assert summary["start_delay_ns"] is None
        assert summary["instrument"] == {
            "type": "IoniTof",
            "subtype": None,
            "serial": None,
        }
        assert summary["dead_time_correction"] == {
            "applied": None,
            "dead_time_ns": None,
        }
        # The writer's Misc traces have the period and no on/off.
        assert summary["auto_calibration"] == {"enabled": None, "period_s": 5.0}
        for name in ("reagent", "primary_ions", "transmission"):
            assert summary[name] is None

    def test_two_cycle_lengths_that_differ(self, tmp_path):
        """The file says 1 s, and its timestamps are 2 s apart."""
        path = _write(tmp_path, cycle_ms=2000.0)
        _set_attrs(path, **{"Single Spec Duration (ms)": np.array([1000.0])})
        summary = _summary(path)
        assert summary["stated_cycle_s"] == 1.0
        assert summary["cycle_s"] == pytest.approx(2.0)

    def test_a_cycle_length_the_file_does_not_state(self, tmp_path):
        path = _write(tmp_path)
        with h5py.File(path, "a") as h5:
            del h5.attrs["Single Spec Duration (ms)"]
        assert _summary(path)["stated_cycle_s"] is None

    @pytest.mark.parametrize(
        ("stored", "applied"),
        [(b"False", False), (b"true ", True), (b"", None), (b"12", None)],
    )
    def test_dead_time_correction_is_what_the_file_says(
        self, tmp_path, stored, applied
    ):
        path = _write(tmp_path)
        _set_attrs(path, PoissonEnabled=np.array([stored], dtype=STRING_DTYPE))
        assert _summary(path)["dead_time_correction"]["applied"] is applied

    @pytest.mark.parametrize(
        ("group", "prefix"),
        [
            ("AddTraces/DataCollection", "ACQ_SRV_"),
            ("AddTraces/Misc", "Misc.DataCollection.ACQ_SRV_"),
        ],
    )
    @pytest.mark.parametrize("on_off", [0, 1])
    def test_auto_calibration_from_the_traces(self, tmp_path, group, prefix, on_off):
        path = _write(tmp_path)
        assert _summary(path)["auto_calibration"] == {
            "enabled": None,
            "period_s": None,
        }
        _set_traces(
            path,
            group,
            {
                f"{prefix}AutoCalOnOff_Set": ("", [on_off] * 4),
                f"{prefix}AutoCalPeriod_sec_Set": ("", [30] * 4),
            },
        )
        assert _summary(path)["auto_calibration"] == {
            "enabled": bool(on_off),
            "period_s": 30.0,
        }
        # The root's own come first.
        _set_attrs(
            path,
            **{
                "AutoCalEnabled": np.array([b"False" if on_off else b"True"]),
                "AutoCalPeriod (s)": np.array([60.0]),
            },
        )
        assert _summary(path)["auto_calibration"] == {
            "enabled": not on_off,
            "period_s": 60.0,
        }

    def test_auto_calibration_traces_of_zeros_are_settings(self, tmp_path):
        """Off, every 0 s: written, though the whole group is zero."""
        path = _write(tmp_path)
        _set_traces(
            path,
            "AddTraces/DataCollection",
            {
                "ACQ_SRV_AutoCalOnOff_Set": ("", [0] * 4),
                "ACQ_SRV_AutoCalPeriod_sec_Set": ("", [0] * 4),
            },
        )
        assert _summary(path)["auto_calibration"] == {"enabled": False, "period_s": 0.0}


class TestTheFixture:
    """File B, trimmed: a real file of the reduced layout."""

    def test_its_conditions_are_the_stored_ones(self):
        with h5py.File(FIXTURE, "r") as h5:
            conditions = get_reaction_conditions(h5)
            names = [name.decode("latin-1") for name in h5[f"{INSTRUMENT}/Info"][0]]
            data = h5[f"{INSTRUMENT}/Data"][()]
        for name, trace, unit in (
            ("drift_pressure", "p-Drift_Act ", "mbar"),
            ("drift_temperature", "T-Drift_Act ", "°C"),
        ):
            condition = conditions.pop(name)
            stored = data[:, names.index(trace)]
            np.testing.assert_array_equal(condition.values, stored)
            assert condition.unit == unit
            assert condition.source == f"{INSTRUMENT}: {trace.strip()}"
        assert conditions == {
            "drift_voltage": None,
            "reduced_field": None,
            "reagent_index": None,
        }

    def test_its_tables_are_a_later_tools(self):
        primary_ions = _read(FIXTURE, get_primary_ions)
        assert primary_ions["source"] == "PROCESSED/PrimaryIonSettings"
        assert [row["name"] for row in primary_ions["rows"]] == [
            "H3O+",
            "O2+",
            "NH4+",
            "NO+",
        ]
        mz = [row["mz"][0] for row in primary_ions["rows"]]
        np.testing.assert_allclose(mz, [21.022, 33.98, 19.04, 30.99], rtol=1e-7)
        factors = [row["multiplier"] for row in primary_ions["rows"]]
        assert factors == [[500.0], [250.0], [250.0], [250.0]]
        assert _read(FIXTURE, get_transmission) == {
            "source": "PROCESSED/Transmission",
            "rows": [
                {
                    "index": 0,
                    "name": None,
                    "voltage": None,
                    "mz": [21.0, 33.0, 42.0, 59.0, 79.0, 107.0, 121.0, 147.0],
                    "transmission": [0.0025, 0.25, 0.35, 0.55, 0.65, 0.88, 0.95, 1.0],
                }
            ],
        }

    def test_its_summary(self):
        summary = _summary(FIXTURE)
        assert summary["layout"] == "reduced"
        assert summary["cycles"] == 5
        assert summary["stated_cycle_s"] == summary["cycle_s"] == 1.0
        assert summary["timebin_width_ps"] == 100.0
        assert summary["pulsing_period_ns"] == pytest.approx(80_000.0)
        assert summary["start_delay_ns"] == 22_000.0
        assert summary["calibration_source"] == "AddTraces/Misc"
        assert summary["auto_calibration"] == {"enabled": True, "period_s": 5.0}
        assert summary["dead_time_correction"]["applied"] is None
        assert summary["reagent"] is None
        assert summary["conditions"]["drift_pressure"] == {
            "median": 3.493721,
            "min": 3.4933395,
            "max": 3.4941025,
            "unit": "mbar",
            "source": f"{INSTRUMENT}: p-Drift_Act",
        }
