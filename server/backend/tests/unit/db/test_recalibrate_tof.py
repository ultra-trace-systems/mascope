"""
The TOF re-calibration runner: its configuration, its ledger, what it decides
for a file, how it gives a file's axes back, its pacing, and the matching
that follows.

The fit and the apply are the node's own (``calibrate_with_retry``), tested
beside it; here they are answered, and the runner is tested around them. The
axes are real stores on disk: what a rollback has to give back bit for bit.
"""

import copy
import json
import os
import subprocess
import sys
from contextlib import ExitStack, asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest
import pytest_asyncio
import xarray as xr
from sqlalchemy import delete, null, select
from test_utils import gen_test_id

import mascope_file.io as m_io
import mascope_file.name as m_name
from mascope_backend.api.controllers.calibration.lib.calibration_mz_fit import (
    TOF_CALIBRATION_NODE_VERSION,
    TofCalibrationHandler,
    calibration_quality_issues,
)
from mascope_backend.api.controllers.sample.files.process import (
    status as process_status,
)
from mascope_backend.api.controllers.sample.files.process.service import (
    CALIBRATION_ITERATIONS,
    CalibrationOutcome,
    calibrate_with_retry,
)
from mascope_backend.api.lib.exceptions.api_exceptions import ApiException
from mascope_backend.api.models.calibration.calibration_pydantic_model import (
    CalibrationFitParams,
)
from mascope_backend.db import (
    Dataset,
    Instrument,
    IonizationMode,
    SampleBatch,
    SampleFile,
    SampleItem,
    TargetCollection,
    TargetCollectionInSampleBatch,
    Workspace,
)
from mascope_backend.db.scripts import recalibrate_tof as script
from mascope_tofwerk.calibration import tof_to_mass


FILENAME = "RecalTof_2026.10.20_12h00m00s_recal"
#: The converter's coefficients: they count samples from the start of the
#: raw file's axis, which the converter cut CUT samples from
CONVERTER = {"mode": 0, "par": [10850.0, -18500.0]}
CUT = 4721
#: A fit the node applied: the same axis read 3 ppm higher
APPLIED = {"mode": 0, "par": [10850.0 * (1 - 1.5e-6), -18500.0 - CUT]}
N_SAMPLES = 3000
TARGET = {
    "collection": {"id": "c1", "isotopes_sha256": "abc"},
    "node_version": TOF_CALIBRATION_NODE_VERSION,
}


@pytest.fixture
def filestore(tmp_path, monkeypatch):
    monkeypatch.setattr(m_name.runtime.meta, "filestore", str(tmp_path))
    monkeypatch.setattr(m_name, "_INSTRUMENT_TYPE", {})
    return tmp_path


@pytest.fixture
def no_env(monkeypatch):
    for name in script.os.environ.copy():
        if name.startswith("TOF_RECAL_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("TOF_RECAL_INSTRUMENT", "TOF H")
    return monkeypatch


def _path(root) -> Path:
    return Path(root) / "RecalTof" / "2026.10.20" / FILENAME


def write_file(
    root,
    record: dict,
    *,
    offset: float = 0.0,
    peaks_on_axis: bool = False,
    zarr_signal: bool = False,
    variants: int = 0,
) -> str:
    """A TOF file on disk whose axes ``record`` gives from ``offset``.

    :param peaks_on_axis: Place the peaks' m/z where they lie on the stored
        axis, as detection does on the converter's, rather than where the
        record puts their TOF index, as an apply does
    :param zarr_signal: A file with no source, whose ``signal`` store an
        apply writes the axis of too
    :param variants: More cached sum signals beside ``sum_signal``
    """
    path = _path(root)
    path.mkdir(parents=True)
    index = np.arange(N_SAMPLES)
    axis = np.asarray(
        tof_to_mass(index + offset, record["mode"], record["par"]), np.float64
    ).astype(np.float32)
    for name in ["sum_signal", *(f"sum_signal_{i:012x}" for i in range(variants))]:
        xr.Dataset({name: ("mz", np.ones(N_SAMPLES))}, coords={"mz": axis}).to_zarr(
            path / f"{name}.zarr", mode="w", consolidated=True
        )
    if zarr_signal:
        xr.Dataset(
            {"signal": (("mz", "time"), np.ones((N_SAMPLES, 2)))},
            coords={"mz": axis, "time": [0.0, 1.0]},
        ).to_zarr(path / "signal.zarr", mode="w", consolidated=True)
    else:
        (path / "data.h5").write_bytes(b"")
    tofs = np.array([500.25, 1200.5, 2400.75])
    if peaks_on_axis:
        mzs = np.interp(tofs, index, axis.astype(np.float64)) * (1 + 1e-12)
    else:
        mzs = np.asarray(
            tof_to_mass(tofs + offset, record["mode"], record["par"]), np.float64
        )
    xr.Dataset(
        {"sum_peak_areas": ("mz", np.ones(3))},
        coords={"mz": mzs, "tof": ("mz", tofs)},
    ).to_zarr(path / "peak_timeseries.zarr", mode="w", consolidated=True)
    with open(path / ".props", "w") as props:
        json.dump(
            {
                "instrument_type": "tof",
                "polarity": "-",
                "mz_calibration": record,
                "range": [float(axis[0]), float(axis[-1])],
            },
            props,
        )
    return FILENAME


def everything(root) -> dict:
    """Every axis and the .props of the file, to compare bit for bit."""
    path = _path(root)
    out = {".props": json.loads((path / ".props").read_text())}
    for store in sorted(path.glob("*.zarr")):
        data = xr.open_zarr(store)
        for name in data.coords:
            out[f"{store.name}:{name}"] = data[name].values
    return out


def assert_same(before: dict, after: dict):
    assert before.keys() == after.keys()
    for key in before:
        if key == ".props":
            assert before[key] == after[key]
        else:
            assert before[key].dtype == after[key].dtype, key
            assert np.array_equal(before[key], after[key]), key


# --- Configuration ---


def test_the_script_can_be_run_and_takes_a_backup():
    from mascope_cli.pg import script_writes_nothing

    assert callable(script.main)
    # A run and a rollback write, so the runner takes a dump before it
    assert not script_writes_nothing(Path(script.__file__).read_text("utf-8"))


def test_the_instrument_is_required(no_env):
    no_env.delenv("TOF_RECAL_INSTRUMENT")
    with pytest.raises(ValueError, match="TOF_RECAL_INSTRUMENT"):
        script.read_config()


def test_the_default_is_a_paced_dry_run_over_every_file(no_env, filestore):
    config = script.read_config()

    assert config.action == script.DRY_RUN
    assert (config.first_day, config.last_day, config.mode) == (None, None, None)
    assert (config.batch_size, config.gap_s, config.backlog) == (25, 60.0, 20)
    assert config.limit == 0 and not config.retry
    assert config.band_edges == script.audit.DEFAULT_BAND_EDGES
    assert config.ledger_dir == str(filestore / "tof_recalibration" / "TOF H")


def test_everything_can_be_set(no_env):
    for name, value in {
        "TOF_RECAL_ACTION": "rollback",
        "TOF_RECAL_ROLLBACK": "batch:3, file:abc",
        "TOF_RECAL_FROM": "2026-04-01",
        "TOF_RECAL_TO": "2026-10-31",
        "TOF_RECAL_MODE": "Nitrate",
        "TOF_RECAL_BATCH": "10",
        "TOF_RECAL_GAP": "5",
        "TOF_RECAL_BACKLOG": "3",
        "TOF_RECAL_LIMIT": "100",
        "TOF_RECAL_RETRY": "1",
        "TOF_RECAL_BANDS": "50,150",
        "TOF_RECAL_LEDGER": "/elsewhere",
        "TOF_RECAL_JSON": "1",
    }.items():
        no_env.setenv(name, value)

    config = script.read_config()

    assert config.action == script.ROLLBACK
    assert config.rollback == ("batch:3", "file:abc")
    assert (str(config.first_day), str(config.last_day)) == ("2026-04-01", "2026-10-31")
    assert config.mode == "Nitrate"
    assert (config.batch_size, config.gap_s, config.backlog, config.limit) == (
        10,
        5.0,
        3,
        100,
    )
    assert config.retry and config.as_json
    assert config.band_edges == (50.0, 150.0)
    assert config.ledger_dir == "/elsewhere"


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"TOF_RECAL_ACTION": "apply"}, "TOF_RECAL_ACTION"),
        ({"TOF_RECAL_ACTION": "rollback"}, "TOF_RECAL_ROLLBACK"),
        ({"TOF_RECAL_ROLLBACK": "batch:1"}, "rollback"),
        ({"TOF_RECAL_ACTION": "rollback", "TOF_RECAL_ROLLBACK": "all"}, "batch"),
        ({"TOF_RECAL_ACTION": "rollback", "TOF_RECAL_ROLLBACK": "batch:x"}, "number"),
        ({"TOF_RECAL_FROM": "2026-10-02", "TOF_RECAL_TO": "2026-10-01"}, "after"),
        ({"TOF_RECAL_BATCH": "0"}, "below"),
        ({"TOF_RECAL_BANDS": "100,50"}, "rise"),
    ],
)
def test_what_cannot_be_read_stops_the_run(no_env, settings, message):
    for name, value in settings.items():
        no_env.setenv(name, value)
    with pytest.raises(ValueError, match=message):
        script.read_config()


# --- The ledger ---


def test_the_ledger_appends_numbered_events_and_reads_them_back(tmp_path):
    ledger = script.Ledger(str(tmp_path), writable=True)
    ledger.write({"event": "apply", "sample_file_id": "f1", "batch": 1})
    ledger.write({"event": "applied", "sample_file_id": "f1", "apply_seq": 1})

    again = script.Ledger(str(tmp_path), writable=True)

    assert [(e["event"], e["seq"]) for e in again.events] == [
        ("apply", 1),
        ("applied", 2),
    ]
    assert again.next_batch() == 2
    assert (tmp_path / script.SNAPSHOTS).is_dir()


def test_a_line_cut_short_is_passed_over_and_the_next_starts_whole(tmp_path):
    ledger = script.Ledger(str(tmp_path), writable=True)
    ledger.write({"event": "apply", "sample_file_id": "f1"})
    with open(ledger.path, "a") as cut:
        cut.write('{"event": "app')

    again = script.Ledger(str(tmp_path), writable=True)
    again.write({"event": "skipped", "sample_file_id": "f2"})

    lines = Path(ledger.path).read_text().splitlines()
    assert [e["event"] for e in again.events] == ["apply", "skipped"]
    assert json.loads(lines[-1])["sample_file_id"] == "f2"


def test_a_dry_run_writes_no_ledger(tmp_path):
    ledger = script.Ledger(str(tmp_path / "ledger"), writable=False)
    with pytest.raises(RuntimeError):
        ledger.write({"event": "apply"})
    assert not (tmp_path / "ledger").exists()


def _ledger(tmp_path, *events) -> script.Ledger:
    ledger = script.Ledger(str(tmp_path), writable=True)
    for event in events:
        ledger.write(dict(event))
    return ledger


def _whole(ledger) -> list[dict]:
    """Every event of the ledger whole, as its file has it."""
    return list(ledger.read_back(ledger.events))


def test_an_outcome_under_the_same_target_settles_a_file(tmp_path):
    other = {**TARGET, "node_version": TOF_CALIBRATION_NODE_VERSION - 1}
    ledger = _ledger(
        tmp_path,
        {"event": "kept", "sample_file_id": "kept", "mode_id": "m", "target": TARGET},
        {"event": "failed", "sample_file_id": "old", "mode_id": "m", "target": other},
        {"event": "skipped", "sample_file_id": "s", "mode_id": "m", "target": TARGET},
        {"event": "error", "sample_file_id": "e", "mode_id": "m", "target": TARGET},
        {"event": "apply", "sample_file_id": "r", "mode_id": "m", "target": TARGET},
        {"event": "rollback", "sample_file_id": "r", "mode_id": "m"},
    )

    settled = ledger.settled({"m": TARGET}.get)

    # An error is tried again; a file failed under an earlier target is
    # offered to the new one; a rolled back file stays as the operator left it
    assert settled == {"kept", "s", "r"}


def test_an_outcome_settles_a_file_only_under_the_exponent_it_was_tried_with(
    tmp_path,
):
    """Setting, changing or clearing the instrument's exponent offers again
    what the ledger settled. An instrument with none keeps what it settled
    before an exponent could be fixed: its target has no such key."""
    fixed = {**TARGET, "fixed_p3": 0.50003}
    ledger = _ledger(
        tmp_path,
        {"event": "kept", "sample_file_id": "root", "mode_id": "m", "target": TARGET},
        {"event": "kept", "sample_file_id": "fixed", "mode_id": "m", "target": fixed},
    )

    assert ledger.settled({"m": TARGET}.get) == {"root"}
    assert ledger.settled({"m": fixed}.get) == {"fixed"}
    assert ledger.settled({"m": {**fixed, "fixed_p3": 0.50001}}.get) == set()


def test_an_apply_no_outcome_followed_is_open(tmp_path):
    ledger = _ledger(
        tmp_path,
        {"event": "apply", "sample_file_id": "done"},
        {"event": "applied", "sample_file_id": "done", "apply_seq": 1},
        {"event": "apply", "sample_file_id": "cut", "before": {"record": 1}},
        {"event": "error", "sample_file_id": "cut", "apply_incomplete": True},
        {"event": "apply", "sample_file_id": "stopped"},
        # A later run's fault, kept or failed fit says nothing of the apply
        {"event": "apply", "sample_file_id": "later"},
        {"event": "error", "sample_file_id": "later", "error": "database down"},
        {"event": "kept", "sample_file_id": "later"},
        {"event": "failed", "sample_file_id": "later"},
        {"event": "apply", "sample_file_id": "back"},
        {"event": "restored", "sample_file_id": "back", "apply_seq": 10},
        {"event": "apply", "sample_file_id": "over"},
        {"event": "superseded", "sample_file_id": "over", "apply_seq": 12},
        {"event": "apply", "sample_file_id": "undone"},
        {"event": "rollback", "sample_file_id": "undone", "apply_seq": 14},
    )

    assert ledger.open_apply("done") is None
    assert ledger.open_apply("cut")["before"] == {"record": 1}
    assert ledger.open_apply("stopped")["seq"] == 5
    assert ledger.open_apply("later")["seq"] == 6
    assert ledger.open_apply("never") is None
    for closed in ("back", "over", "undone"):
        assert ledger.open_apply(closed) is None
    assert {
        file_id: event["seq"] for file_id, event in ledger.open_applies().items()
    } == {"cut": 3, "stopped": 5, "later": 6}


def test_a_file_with_an_open_apply_is_never_settled(tmp_path):
    ledger = _ledger(
        tmp_path,
        {"event": "apply", "sample_file_id": "a", "mode_id": "m", "target": TARGET},
        {"event": "kept", "sample_file_id": "a", "mode_id": "m", "target": TARGET},
        {"event": "apply", "sample_file_id": "b", "mode_id": "m", "target": TARGET},
        {"event": "failed", "sample_file_id": "b", "mode_id": "m", "target": TARGET},
        {"event": "apply", "sample_file_id": "c", "mode_id": "m", "target": TARGET},
        {"event": "kept", "sample_file_id": "c", "mode_id": "m", "target": TARGET},
        {"event": "restored", "sample_file_id": "c", "apply_seq": 5},
    )

    # c's apply was put back, so its kept fit stands
    assert ledger.settled({"m": TARGET}.get) == {"c"}


def test_the_transfer_steps_outcomes_settle_no_file_for_the_refit(tmp_path):
    # A transfer's events carry no target, and a mode without calibrants has
    # none: were they read, None would match None and settle the file for
    # good, so a refit its mode's new collection asks for would never come
    STEP = script.TRANSFER_STEP
    ledger = _ledger(
        tmp_path,
        {"event": "apply", "sample_file_id": "t", "step": STEP, "mode_id": "v1"},
        {"event": "applied", "sample_file_id": "t", "step": STEP, "mode_id": "v1"},
        {"event": "apply", "sample_file_id": "f", "mode_id": "v2", "target": TARGET},
        {"event": "applied", "sample_file_id": "f", "mode_id": "v2", "target": TARGET},
    )

    assert ledger.settled({"v2": TARGET}.get) == {"f"}


def test_a_rollback_takes_each_file_last_completed_apply(tmp_path):
    ledger = _ledger(
        tmp_path,
        {"event": "apply", "sample_file_id": "a", "batch": 1},
        {"event": "applied", "sample_file_id": "a", "apply_seq": 1},
        {"event": "apply", "sample_file_id": "b", "batch": 1},
        {"event": "applied", "sample_file_id": "b", "apply_seq": 3},
        {"event": "apply", "sample_file_id": "a", "batch": 2},
        {"event": "applied", "sample_file_id": "a", "apply_seq": 5},
        {"event": "apply", "sample_file_id": "c", "batch": 2},
        {"event": "rollback", "sample_file_id": "b", "apply_seq": 3},
    )

    batch_1 = script.rollback_events(ledger, ("batch:1",))
    batch_2 = script.rollback_events(ledger, ("batch:2",))
    file_a = script.rollback_events(ledger, ("file:a",))

    # a's last apply was batch 2's; b was rolled back; c never completed
    assert batch_1 == []
    assert [(e["sample_file_id"], e["seq"]) for e in batch_2] == [("a", 5)]
    assert [e["seq"] for e in file_a] == [5]


def test_what_is_left_to_match_and_the_batches_touched(tmp_path):
    ledger = _ledger(
        tmp_path,
        {"event": "apply", "sample_file_id": "a", "batches": ["b1", "b2"]},
        {"event": "applied", "sample_file_id": "a"},
        {"event": "matched", "sample_file_id": "a"},
        {"event": "apply", "sample_file_id": "c", "batches": ["b2"]},
        {"event": "applied", "sample_file_id": "c"},
        {"event": "rollback", "sample_file_id": "d", "batches": ["b3"]},
        {"event": "restored", "sample_file_id": "e", "batches": ["b4"]},
        {"event": "realigned", "sample_file_id": "a", "batches": ["acq1"]},
    )

    # A put-back apply never landed, so its matches were not removed
    assert [e["sample_file_id"] for e in ledger.unmatched()] == ["c", "d"]
    assert ledger.touched_batches() == {"b1", "b2", "b3", "b4", "acq1"}


def test_a_stop_file_asks_the_run_to_stop(tmp_path):
    ledger = script.Ledger(str(tmp_path), writable=True)
    assert not ledger.stop_requested()
    (tmp_path / script.STOP_FILE).touch()
    assert ledger.stop_requested()


#: What an apply event carries that the ledger leaves in its file
HEAVY_PARTS = {
    "before": {"record": {"mode": 0, "par": [1, 2]}, "range": [1, 2], "props": {}},
    "restore": {"offset": 0.0, "kept": []},
    "old": {"mode": 0, "par": [1, 2], "residuals": [["NO3-", 61.99, 0.1, True]]},
    "new": {"mode": 0, "par": [3, 4], "residuals": [["NO3-", 61.99, 0.2, True]]},
    "bands": [{"band": "40-100", "median": 1.5, "min": 1.0, "max": 2.0}],
}


def test_the_ledger_holds_its_events_without_their_records(tmp_path):
    """A run over tens of thousands of files holds every event of the
    ledger; the records, plans and bands stay in the file until a file is
    acted on, and are read back from it whole."""
    target = copy.deepcopy(TARGET)
    ledger = _ledger(
        tmp_path,
        {"event": "apply", "sample_file_id": "a", "batch": 1, "batches": ["b1"]}
        | {"mode_id": "mode-1", "target": target, "mode": "Nitrate"}
        | HEAVY_PARTS,
        {"event": "superseded", "sample_file_id": "x", "record": {"mode": 0}},
        {"event": "applied", "sample_file_id": "a", "apply_seq": 1}
        | {"mode_id": "mode-1", "target": target},
        {"event": "apply", "sample_file_id": "b", "batch": 1} | HEAVY_PARTS,
    )
    target["node_version"] = 0
    again = script.Ledger(str(tmp_path), writable=False)

    for held in (ledger, again):
        assert all(set(e) <= {*script.HELD, script.LINE_AT} for e in held.events)
        assert {
            key: held.events[0][key] for key in ("mode_id", "batch", "batches")
        } == {
            "mode_id": "mode-1",
            "batch": 1,
            "batches": ["b1"],
        }
        # A value many events repeat is held once, as it was written
        assert held.events[0]["mode_id"] is held.events[2]["mode_id"]
        assert held.events[0]["target"] is held.events[2]["target"]
        assert held.events[0]["target"] == TARGET
        assert held.events[2]["apply_seq"] == 1
        assert [e["seq"] for e in held.of_file("a")] == [1, 3]
        whole = list(held.read_back(held.events))
        assert [e["seq"] for e in whole] == [1, 2, 3, 4]
        assert {key: whole[0][key] for key in HEAVY_PARTS} == HEAVY_PARTS
        assert whole[1]["record"] == {"mode": 0}
        assert script.LINE_AT not in whole[0]
        # What answers for one file is whole
        assert held.last_applied("a")["before"] == HEAVY_PARTS["before"]
        assert held.open_apply("b")["new"] == HEAVY_PARTS["new"]
        assert held.touched_batches() == {"b1"}
        assert held.whole(None) is None


def test_each_event_is_read_back_from_its_own_line(tmp_path):
    ledger = _ledger(tmp_path, {"event": "apply", "sample_file_id": "a", "new": [1]})
    with open(ledger.path, "a") as cut:
        cut.write("7\n" + '{"event": "app')

    again = script.Ledger(str(tmp_path), writable=True)
    written = again.write({"event": "apply", "sample_file_id": "b", "new": [2]})
    third = script.Ledger(str(tmp_path), writable=False)

    # A line that is no event is passed over as one cut short is
    assert [e["sample_file_id"] for e in again.events] == ["a", "b"]
    assert again.whole(again.events[-1])["seq"] == written["seq"]
    assert [e["new"] for e in third.read_back(third.events)] == [[1], [2]]


# --- One at a time ---


def test_a_run_holds_the_ledger_alone_until_it_ends(tmp_path):
    directory = str(tmp_path / "ledger")

    with script.hold_ledger(directory, "run"):
        with pytest.raises(
            script.LedgerHeld, match=r"\(run, process \d+, since [^)]+\)\..*STOP"
        ):
            with script.hold_ledger(directory, "rollback"):
                pytest.fail("held twice")
    with pytest.raises(ZeroDivisionError):
        with script.hold_ledger(directory, "rollback"):
            assert (
                (tmp_path / "ledger" / script.LOCK_FILE)
                .read_text()
                .startswith("rollback, process ")
            )
            1 / 0

    # Let go when it ends, whichever way
    with script.hold_ledger(directory, "run"):
        pass


def _refusal(directory, holder_action, refused=script.RUN):
    with script.hold_ledger(directory, holder_action):
        with pytest.raises(script.LedgerHeld) as held:
            with script.hold_ledger(directory, refused):
                pytest.fail("held twice")
    return str(held.value)


def test_a_refusal_by_a_run_says_to_remove_stop_before_starting_again(tmp_path):
    """A run started while ``STOP`` is still there refits nothing, after a
    full pre-script dump unless it is given ``--skip-backup``."""
    message = _refusal(str(tmp_path / "ledger"), script.RUN)

    assert "create the file STOP" in message
    assert "remove STOP, then start this again with --skip-backup" in message
    assert "rollback does not heed STOP" not in message


def test_a_rollback_refused_by_a_run_keeps_its_dump(tmp_path):
    """Only a run going on after a ``STOP`` skips the pre-script dump: a
    rollback keeps its restore point, and "refits nothing" is a run's."""
    message = _refusal(str(tmp_path / "ledger"), script.RUN, script.ROLLBACK)

    assert "create the file STOP" in message
    assert message.endswith("remove STOP, then start this again.")
    assert "--skip-backup" not in message
    assert "refits nothing" not in message


def test_a_refusal_by_a_rollback_says_to_wait_it_out(tmp_path):
    """A rollback does not check ``STOP`` between its files."""
    message = _refusal(str(tmp_path / "ledger"), script.ROLLBACK)

    assert "(rollback, process " in message
    assert "A rollback does not heed STOP" in message
    assert "Wait for it to end, then start this again." in message
    assert "create the file STOP" not in message


def test_a_refusal_by_a_holder_it_cannot_name_gives_both_ways():
    message = script._held_message("/ledger", "", script.RUN)

    assert "holds the ledger in /ledger. One goes on" in message
    assert "remove STOP, then start this again" in message
    assert "A rollback does not heed STOP" in message


#: A process that holds a lock on the file it is given until it is killed
_HOLD = """
import fcntl, sys, time
handle = open(sys.argv[1], "a+")
fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
print("held", flush=True)
time.sleep(120)
"""


@pytest.mark.skipif(os.name == "nt", reason="flock is the lock off Windows")
def test_a_run_in_another_process_holds_the_ledger_until_it_dies(tmp_path):
    """As one left in the backend container by an operator's Ctrl+C does:
    and when it is killed, nothing stale is left to clear."""
    directory = tmp_path / "ledger"
    directory.mkdir()
    holder = subprocess.Popen(
        [sys.executable, "-c", _HOLD, str(directory / script.LOCK_FILE)],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout.readline().strip() == "held"
        with pytest.raises(script.LedgerHeld):
            with script.hold_ledger(str(directory), "run"):
                pytest.fail("held twice")
    finally:
        holder.kill()
        holder.wait()

    with script.hold_ledger(str(directory), "run"):
        pass


@pytest.mark.parametrize("action", [script.RUN, script.ROLLBACK])
@pytest.mark.asyncio
async def test_a_run_or_rollback_is_refused_while_another_holds_the_ledger(
    tmp_path, action
):
    config = _run_config(
        tmp_path,
        action=action,
        rollback=("batch:1",) if action == script.ROLLBACK else (),
    )
    start = script.run_rollback if action == script.ROLLBACK else script.run_runner
    probed = []

    async def reconcile(ledger):
        # Its own lock, held while it goes on
        with pytest.raises(script.LedgerHeld):
            with script.hold_ledger(ledger.directory, "run"):
                pass
        probed.append(True)
        return script.Counter()

    select = AsyncMock(return_value=[])
    with (
        patch.object(script, "reconcile", reconcile),
        patch.object(script, "select_candidates", select),
        patch.object(script, "_targets", AsyncMock(return_value={})),
        patch.object(script, "settle", AsyncMock(return_value={})),
    ):
        with script.hold_ledger(config.ledger_dir, "run"):
            with pytest.raises(script.LedgerHeld):
                await start(config)
        # Refused before it read anything
        assert probed == [] and select.await_count == 0

        await start(config)

    assert probed == [True]
    # And let go when it ended
    with script.hold_ledger(config.ledger_dir, "run"):
        pass


@pytest.mark.asyncio
async def test_a_dry_run_reads_beside_a_run(tmp_path):
    config = _run_config(tmp_path, action=script.DRY_RUN)
    with (
        patch.object(script, "select_candidates", AsyncMock(return_value=[])),
        patch.object(script, "_targets", AsyncMock(return_value={})),
    ):
        with script.hold_ledger(config.ledger_dir, "run"):
            report = await script.run_runner(config)

    assert report.action == script.DRY_RUN
    # It took no lock of its own, so the run's still says who holds it
    lock = tmp_path / "ledger" / script.LOCK_FILE
    assert lock.read_text().startswith("run, process ")


def test_a_refused_run_says_why_and_ends_without_a_traceback(monkeypatch):
    async def refused():
        raise script.LedgerHeld("held by another run")

    logger = MagicMock()
    monkeypatch.setattr(script, "run", refused)
    monkeypatch.setattr(script, "runtime", SimpleNamespace(logger=logger))
    with pytest.raises(SystemExit) as ended:
        script.main()

    assert ended.value.code == 1
    logger.error.assert_called_once_with("held by another run")
    logger.exception.assert_not_called()


# --- The target and the record ---


@pytest.mark.parametrize(
    ("record", "on"),
    [
        ({"status": "ok", "quality": TARGET}, True),
        ({"status": "poor", "quality": TARGET}, True),
        ({"status": "failed", "quality": TARGET}, False),
        ({"status": "ok", "quality": {**TARGET, "node_version": 1}}, False),
        (
            {
                "status": "ok",
                "quality": {
                    **TARGET,
                    "collection": {"id": "c1", "isotopes_sha256": "x"},
                },
            },
            False,
        ),
        ({"status": "ok", "quality": {"n_points": 4}}, False),
        ({"mode": 0, "par": [1, 2], "verified": True}, False),
        (None, False),
    ],
)
def test_a_record_is_on_target_only_fitted_by_this_node_from_the_collection_now(
    record, on
):
    assert script.on_target(record, TARGET) is on


def _held(fixed_p3=None, **update) -> dict:
    """An applied record on :data:`TARGET` whose fit held this exponent."""
    model = {"mode": 0 if fixed_p3 is None else 2, "equation": "..."}
    if fixed_p3 is not None:
        model["fixed_p3"] = fixed_p3
    return {"status": "ok", "quality": {**TARGET, "model": model}, **update}


@pytest.mark.parametrize(
    ("record", "fixed_p3", "on"),
    [
        pytest.param(_held(0.50003), 0.50003, True, id="held the value"),
        pytest.param(_held(), 0.50003, False, id="set since"),
        pytest.param(_held(0.50001), 0.50003, False, id="changed since"),
        pytest.param(_held(0.50003), None, False, id="cleared since"),
        pytest.param(_held(), None, True, id="never set"),
        pytest.param(
            {"status": "ok", "quality": TARGET}, None, True, id="names no model"
        ),
        pytest.param(
            {"status": "ok", "quality": TARGET}, 0.50003, False, id="no model, set"
        ),
    ],
)
def test_a_record_is_on_target_only_on_the_curve_its_instrument_has_now(
    record, fixed_p3, on
):
    """A changed exponent makes the instrument's files due again; an
    instrument without one has none made due. Told alike from the whole
    record and from what the selection keeps of it."""
    target = TARGET if fixed_p3 is None else {**TARGET, "fixed_p3": fixed_p3}

    assert script.on_target(record, target) is on
    assert script.on_target(script.record_summary(record), target) is on


def test_the_ledgers_compact_record_says_which_exponent_was_held():
    fixed = script._compact({"mode": 2, "par": [1.0, 2.0, 0.50003], **_held(0.50003)})
    root = script._compact({"mode": 0, "par": [1.0, 2.0], **_held()})

    assert fixed["fixed_p3"] == 0.50003
    assert "fixed_p3" not in root


@pytest.mark.parametrize(
    ("record", "status"),
    [
        ({"status": "ok"}, "ok"),
        ({"status": "unfitted", "mode": 0, "par": []}, "unfitted"),
        ({"mode": 0, "par": [], "verified": True}, "legacy"),
        ({"mode": 0, "par": []}, "unfitted"),
        (None, "none"),
    ],
)
def test_the_kinds_of_record(record, status):
    assert script.record_status(record) == status


# --- The axes before ---


def test_an_applied_fit_gives_its_axes_back_alone(filestore):
    write_file(filestore, APPLIED)

    plan, kept = script.restore_plan(FILENAME, APPLIED)

    assert plan == {"offset": 0.0, "kept": []}
    assert kept == {}


def test_the_converter_axes_are_its_record_from_where_the_cut_ended(filestore):
    write_file(filestore, CONVERTER, offset=CUT, peaks_on_axis=True)

    plan, kept = script.restore_plan(FILENAME, CONVERTER)

    # The axes from the record, but the peaks where detection found them
    assert plan == {"offset": float(CUT), "kept": ["peak_timeseries"]}
    assert set(kept) == {"peak_timeseries"}


def test_axes_no_record_gives_back_are_kept(filestore):
    write_file(filestore, APPLIED, zarr_signal=True)

    plan, kept = script.restore_plan(FILENAME, {"mode": 0, "par": [10000.0, -1.0]})

    assert plan["offset"] is None
    assert set(kept) == {"sum_signal", "signal", "peak_timeseries"}


def test_a_record_with_no_inverse_is_tried_at_the_start_only(filestore):
    write_file(filestore, APPLIED)

    plan, _ = script.restore_plan(FILENAME, {"mode": 5, "par": [1e-6, 0.01, 1.0]})

    assert plan["offset"] is None


@pytest.mark.parametrize(
    ("record", "offset", "options"),
    [
        (APPLIED, 0.0, {}),
        (CONVERTER, CUT, {"peaks_on_axis": True}),
        (APPLIED, 0.0, {"zarr_signal": True, "variants": 2}),
        (CONVERTER, CUT, {"zarr_signal": True, "peaks_on_axis": True}),
    ],
    ids=["applied fit", "converter", "signal and cached sums", "converter, signal"],
)
@pytest.mark.asyncio
async def test_a_rollback_gives_every_axis_and_the_props_back_bit_for_bit(
    filestore, tmp_path, record, offset, options
):
    write_file(filestore, record, offset=offset, **options)
    original = everything(filestore)
    props = script._props_before(FILENAME)
    plan, kept = script.restore_plan(FILENAME, props["mz_calibration"])
    ledger = script.Ledger(str(tmp_path / "ledger"), writable=True)
    if kept:
        plan["snapshot"] = script._snapshot_path(ledger, "f1")
        script.write_snapshot(ledger.directory, plan["snapshot"], kept)

    await TofCalibrationHandler(FILENAME).apply(
        {"mode": 0, "par": [10850.0 * (1 + 2e-5), -18500.0], "quality": {}}
    )
    assert not np.array_equal(
        everything(filestore)["sum_signal.zarr:mz"], original["sum_signal.zarr:mz"]
    )

    if plan.get("snapshot"):
        with np.load(os.path.join(ledger.directory, plan["snapshot"])) as arrays:
            kept = {name: arrays[name] for name in arrays.files}
    await script.RestoreHandler(FILENAME, {"props": props}, plan, kept).apply({})

    assert_same(original, everything(filestore))


@pytest.mark.asyncio
async def test_a_props_key_the_file_lacked_is_taken_out_again(filestore):
    write_file(filestore, APPLIED)
    path = _path(filestore) / ".props"
    props = json.loads(path.read_text())
    del props["range"]
    path.write_text(json.dumps(props))
    before = script._props_before(FILENAME)
    plan, kept = script.restore_plan(FILENAME, APPLIED)

    await TofCalibrationHandler(FILENAME).apply({"mode": 0, "par": [10851.0, -1.0]})
    assert "range" in m_io.read_props(FILENAME)
    await script.RestoreHandler(FILENAME, {"props": before}, plan, kept).apply({})

    assert m_io.read_props(FILENAME) == props


#: The record of a file whose axes it does not give from any offset: every
#: axis is kept beside the ledger
NO_OFFSET = {"mode": 0, "par": [10851.0, -18000.0]}


def _write_unfitting(root) -> None:
    write_file(root, APPLIED)
    path = _path(root) / ".props"
    props = json.loads(path.read_text())
    props["mz_calibration"] = NO_OFFSET
    path.write_text(json.dumps(props))


def _add_cache(root, name="sum_signal_00000000abcd", size=None) -> None:
    """A cached sum signal on the file's axis as it is now, as a time window
    of the file leaves one."""
    axis = xr.open_zarr(_path(root) / "sum_signal.zarr")["mz"].values
    if size is not None:
        axis = axis[:size]
    xr.Dataset({name: ("mz", np.ones(axis.size))}, coords={"mz": axis}).to_zarr(
        _path(root) / f"{name}.zarr", mode="w", consolidated=True
    )


async def _apply_then_plan(filestore, ledger_dir):
    """The file's plan and kept arrays, as the ledger keeps them, and an
    apply of another fit after."""
    props = script._props_before(FILENAME)
    plan, kept = script.restore_plan(FILENAME, props["mz_calibration"])
    await TofCalibrationHandler(FILENAME).apply(
        {"mode": 0, "par": [10850.0 * (1 + 2e-5), -18500.0], "quality": {}}
    )
    return {"props": props}, plan, kept


@pytest.mark.parametrize("offset", [True, False], ids=["offset", "no offset"])
@pytest.mark.asyncio
async def test_a_cache_made_after_the_apply_goes_back_to_the_files_old_axis(
    filestore, tmp_path, offset
):
    if offset:
        write_file(filestore, CONVERTER, offset=CUT, peaks_on_axis=True)
    else:
        _write_unfitting(filestore)
    original = everything(filestore)
    before, plan, kept = await _apply_then_plan(filestore, tmp_path)
    assert (plan["offset"] is not None) == offset
    _add_cache(filestore)

    await script.RestoreHandler(FILENAME, before, plan, kept).apply({})

    after = everything(filestore)
    cache = after.pop("sum_signal_00000000abcd.zarr:mz")
    assert_same(original, after)
    assert np.array_equal(cache, original["sum_signal.zarr:mz"])


@pytest.mark.parametrize(
    "size", [N_SAMPLES - 10, 3], ids=["part of the axis", "as many as the peaks"]
)
@pytest.mark.asyncio
async def test_a_store_no_axis_can_be_decided_for_leaves_the_file_as_it_is(
    filestore, tmp_path, size
):
    _write_unfitting(filestore)
    before, plan, kept = await _apply_then_plan(filestore, tmp_path)
    # A cache no kept axis is the size of: the peaks' m/z are no axis
    _add_cache(filestore, size=size)
    applied = everything(filestore)

    with pytest.raises(script.CannotRestore, match="sum_signal_00000000abcd"):
        await script.RestoreHandler(FILENAME, before, plan, kept).apply({})

    assert_same(applied, everything(filestore))


@pytest.mark.asyncio
async def test_a_new_store_is_not_given_one_of_two_kept_axes_that_disagree(
    filestore, tmp_path
):
    _write_unfitting(filestore)
    _add_cache(filestore, "sum_signal_000000000001")
    before, plan, kept = await _apply_then_plan(filestore, tmp_path)
    kept["sum_signal_000000000001"] = kept["sum_signal"] * np.float32(1.5)
    _add_cache(filestore)

    with pytest.raises(script.CannotRestore, match="sum_signal_00000000abcd"):
        script.restore_axes(FILENAME, before, plan, kept)


@pytest.mark.parametrize(
    ("one", "other", "same"),
    [
        ({"mode": 0, "par": [1.0]}, {"mode": 0, "par": [1.0], "status": "ok"}, True),
        ({"mode": 0, "par": [1.0]}, {"mode": 0, "par": [1.5]}, False),
        ({"mode": 0, "par": [1.0]}, {"mode": 2, "par": [1.0]}, False),
        # A failure marker the node made where there was no record
        (None, {"status": "failed", "verified": False}, True),
        (None, {"mode": 0, "par": [1.0]}, False),
        # A refit to the parameters the file had, stamped by the target
        (
            {"mode": 0, "par": [1.0], "quality": {**TARGET, "n_points": 5}},
            {"mode": 0, "par": [1.0], "quality": {**TARGET, "collection": "old"}},
            False,
        ),
        (
            {"mode": 0, "par": [1.0], "quality": TARGET},
            {"mode": 0, "par": [1.0], "quality": {**TARGET, "node_version": 1}},
            False,
        ),
        # The ledger's compact record of an applied one
        (
            {"mode": 0, "par": [1.0], "status": "ok", "quality": TARGET},
            script._compact({"mode": 0, "par": [1.0], "quality": TARGET}),
            True,
        ),
    ],
)
def test_two_records_are_the_same_fit_by_their_parameters_and_stamp(one, other, same):
    assert script._same_fit(one, other) is same
    assert script._same_fit(other, one) is same


def test_peaks_stored_after_the_apply_with_no_offset_cannot_be_restored(filestore):
    _write_unfitting(filestore)
    plan, kept = script.restore_plan(FILENAME, NO_OFFSET)
    del kept["peak_timeseries"]

    with pytest.raises(script.CannotRestore, match="peaks"):
        script.restore_axes(FILENAME, {"props": {}}, plan, kept)


# --- The axis change per band ---


def test_a_fit_that_reads_the_axis_higher_moves_every_band_by_as_much():
    old_fit = {"mode": 0, "par": [10850.0, -18500.0]}
    # sqrt(m) scaled by 1 - 1.5e-6 reads every m/z 3 ppm higher
    new_fit = {"mode": 0, "par": [10850.0 * (1 - 1.5e-6), -18500.0]}

    bands = script.axis_change(
        lambda index: script._formula(index, old_fit), new_fit, 400_000, (100.0, 300.0)
    )

    assert [band["band"] for band in bands] == ["<100", "100-300", "300+"]
    for band in bands:
        assert band["median"] == pytest.approx(3.0, abs=1e-3)
        assert band["min"] == pytest.approx(3.0, abs=1e-3)


def test_a_band_the_axis_does_not_reach_is_left_out():
    fit = {"mode": 0, "par": [10850.0, -18500.0]}
    bands = script.axis_change(
        lambda index: script._formula(index, fit), fit, 3000, (40.0, 100.0)
    )
    assert [band["band"] for band in bands] == ["<40"]
    assert script.axis_change(lambda index: index, fit, 0, (40.0,)) == []


# --- One file, run ---


def _candidate(record=None, **update) -> script.Candidate:
    values = {
        "sample_file_id": "f1",
        "filename": FILENAME,
        "acquired": datetime(2026, 10, 20, 12, tzinfo=UTC),
        "record": record,
        "range": [10.0, 300.0],
        "instrument_function_id": "if1",
        "samples": (
            {
                "sample_item_id": "s1",
                "sample_item_name": "s1",
                "mode_id": "m1",
                "mode_name": "Nitrate",
                "collection_id": "c1",
            },
        ),
    }
    return script.Candidate(**{**values, **update})


def _target() -> script.ModeTarget:
    return script.ModeTarget(
        mode=SimpleNamespace(ionization_mode_id="m1", ionization_mode_name="Nitrate"),
        params=None,
        isotopes=None,
        target=TARGET,
    )


#: A fit as the node hands it to ``before_apply``
FIT_OK = {"mode": 0, "par": list(APPLIED["par"]), "quality": {"n_points": 5}}


def _row(
    record, range_=(10.0, 300.0), processing_status=None, updated=None, detail=None
):
    """A sample file's row as ``_file_state`` reads it."""
    return SimpleNamespace(
        mz_calibration=record,
        range=list(range_),
        processing_status=processing_status,
        processing_detail=detail,
        processing_updated_utc=updated,
    )


def _node(fit, stored, outcome=None, issues=(), turn=None, batches=None, old_issues=()):
    """``calibrate_with_retry`` as it runs: the fit offered to the hook, the
    record the database then holds, and the outcome.

    :param fit: A fit, or a list of them: one per attempt, as when an apply
        fails with a status the node retries on
    :param stored: The record the database holds after the node
    :param issues: The quality issues of every fit, or a function of a fit's
        quality that answers them; None for today's bar, of the fits and the
        old record alike
    :param old_issues: The quality issues today's bar finds in the file's old
        record: of any quality block that is not one of the fits'
    :param turn: The file's row when its turn comes
    :param batches: ``_other_batches`` as it answers
    """
    seen = {"offered": []}
    fits = fit if isinstance(fit, list) else [fit]

    async def calibrate(sample, sample_file_id, process_id, before_apply):
        seen["sample"], seen["process_id"] = sample, process_id
        if fits[0] is None:
            return outcome or CalibrationOutcome(verified=False, reason="no peaks")
        for attempt in fits:
            seen["applied"] = await before_apply(attempt)
            seen["offered"].append(seen["applied"])
            if not seen["applied"]:
                return CalibrationOutcome(
                    verified=False, reason="withheld", withheld=True
                )
        return outcome or CalibrationOutcome(verified=True)

    rows = [turn, _row(stored)]

    def quality_issues(quality, filename):
        if issues is None:
            return calibration_quality_issues(quality, filename)
        if not any(quality is (attempt or {}).get("quality") for attempt in fits):
            codes = old_issues
        else:
            codes = issues(quality) if callable(issues) else issues
        return [{"code": code} for code in codes]

    async def file_state(sample_file_id):
        return rows.pop(0) if len(rows) > 1 else rows[0]

    return (
        patch.object(script, "calibrate_with_retry", calibrate),
        patch.object(script, "calibration_quality_issues", quality_issues),
        patch.object(script, "_file_state", file_state),
        patch.object(
            script,
            "_other_batches",
            batches or AsyncMock(return_value={"b9": "rematch"}),
        ),
        patch.object(script, "_assignment_runs", AsyncMock(return_value=["run1"])),
        seen,
    )


_TURN = object()


async def _run_file(tmp_path, candidate, fit, stored, turn=_TURN, ledger=None, **node):
    ledger = ledger or script.Ledger(str(tmp_path / "ledger"), writable=True)
    if turn is _TURN:
        turn = _row(candidate.record, candidate.range)
    *patches, seen = _node(fit, stored, turn=turn, **node)
    with patches[0], patches[1], patches[2], patches[3], patches[4]:
        outcome = await script.run_file(
            candidate, _target(), ledger, 7, script.audit.DEFAULT_BAND_EDGES
        )
    return outcome, ledger, seen


@pytest.mark.asyncio
async def test_a_poor_fit_never_replaces_an_ok_record(filestore, tmp_path):
    write_file(filestore, APPLIED)
    old = {**APPLIED, "status": "ok", "verified": True, "quality": {}}

    outcome, ledger, seen = await _run_file(
        tmp_path, _candidate(old), FIT_OK, old, issues=("residual",)
    )

    assert outcome.kind == "kept"
    assert seen["applied"] is False
    (event,) = _whole(ledger)
    assert event["event"] == "kept"
    assert event["old"]["status"] == "ok"
    assert event["new"]["status"] == "poor"
    assert event["issues"] == ["residual"]
    assert event["target"] == TARGET


@pytest.mark.parametrize(
    ("old_span", "kind"), [([62.0, 188.0], "poor"), ([41.0, 400.0], "kept")]
)
@pytest.mark.asyncio
async def test_an_extrapolated_fit_replaces_an_ok_record_as_extrapolated(
    filestore, tmp_path, old_span, kind
):
    """An ok record on the same set reaches the file's peaks as far: the fit
    replaces it, poor on ``extrapolated``. One on a wider set does not."""
    write_file(filestore, APPLIED)
    old = {**APPLIED, "status": "ok", "verified": True, "quality": {"span": old_span}}
    fit = {**FIT_OK, "quality": {**FIT_OK["quality"], **REACHING}}
    stored = {**fit, "status": "poor", "verified": True}

    outcome, ledger, seen = await _run_file(
        tmp_path, _candidate(old), fit, stored, issues=("extrapolated",)
    )

    assert outcome.kind == kind
    assert seen["applied"] is (kind == "poor")
    events = [e["event"] for e in _whole(ledger)]
    assert events == (["apply", "applied"] if kind == "poor" else ["kept"])


@pytest.mark.parametrize("old_status", ["poor", "legacy", "unfitted", "failed"])
@pytest.mark.asyncio
async def test_a_poor_fit_replaces_any_other_record(filestore, tmp_path, old_status):
    write_file(filestore, APPLIED)
    old = {
        "poor": {**APPLIED, "status": "poor", "verified": True},
        "legacy": {**APPLIED, "verified": True},
        "unfitted": {**CONVERTER, "status": "unfitted"},
        "failed": {**CONVERTER, "status": "failed", "verified": False},
    }[old_status]
    stored = {**FIT_OK, "status": "poor", "verified": True}

    outcome, ledger, seen = await _run_file(
        tmp_path, _candidate(old), FIT_OK, stored, issues=("residual",)
    )

    assert seen["applied"] is True
    assert outcome.kind == "poor"
    assert [e["event"] for e in _whole(ledger)] == ["apply", "applied"]


@pytest.mark.asyncio
async def test_the_ledger_has_what_the_file_had_before_the_apply(filestore, tmp_path):
    write_file(filestore, APPLIED)
    old = {**APPLIED, "verified": True}
    stored = {**FIT_OK, "status": "ok", "verified": True}

    outcome, ledger, seen = await _run_file(tmp_path, _candidate(old), FIT_OK, stored)

    apply, applied = _whole(ledger)
    assert outcome.kind == "ok"
    assert apply["event"] == "apply" and apply["batch"] == 7
    assert apply["before"] == {
        "record": old,
        "range": [10.0, 300.0],
        "props": script._props_before(FILENAME),
        "processing": {"status": None, "detail": None, "updated_utc": None},
    }
    assert apply["restore"] == {"offset": 0.0, "kept": []}
    assert apply["old"]["status"] == "legacy"
    assert apply["new"]["par"] == FIT_OK["par"]
    assert apply["batches"] == ["b9"]
    assert apply["assignment_runs"] == ["run1"]
    assert [band["band"] for band in apply["bands"]]
    assert applied["apply_seq"] == apply["seq"]
    assert (applied["status"], applied["verified"]) == ("ok", True)
    # The node runs on the file's calibrating sample, in a process of its own
    assert seen["sample"]["sample_item_id"] == "s1"
    assert seen["process_id"]


@pytest.mark.asyncio
async def test_a_converter_file_keeps_its_peaks_beside_the_ledger(filestore, tmp_path):
    write_file(filestore, CONVERTER, offset=CUT, peaks_on_axis=True)
    stored = {**FIT_OK, "status": "ok", "verified": True}

    _, ledger, _ = await _run_file(
        tmp_path, _candidate({**CONVERTER, "status": "unfitted"}), FIT_OK, stored
    )

    plan = _whole(ledger)[0]["restore"]
    assert plan["offset"] == CUT
    assert plan["snapshot"] == os.path.join(script.SNAPSHOTS, "f1.1.npz")
    with np.load(os.path.join(ledger.directory, plan["snapshot"])) as kept:
        assert kept.files == ["peak_timeseries"]


#: A second attempt's fit, when the node retried after an apply that failed
FIT_AGAIN = {"mode": 0, "par": [10850.0 * (1 - 1e-6), -18500.0 - CUT], "quality": {}}


@pytest.mark.asyncio
async def test_a_retried_apply_keeps_what_the_file_had_before_the_first(
    filestore, tmp_path
):
    write_file(filestore, CONVERTER, offset=CUT, peaks_on_axis=True)
    old = {**CONVERTER, "status": "unfitted"}
    stored = {**FIT_AGAIN, "status": "ok", "verified": True}
    batches = AsyncMock(
        side_effect=[{"b1": "recalibrate", "b2": "ready"}, {"b1": "processing"}]
    )

    outcome, ledger, seen = await _run_file(
        tmp_path, _candidate(old), [FIT_OK, FIT_AGAIN], stored, batches=batches
    )

    first, second, applied = _whole(ledger)
    assert seen["offered"] == [True, True]
    assert outcome.kind == "ok"
    assert (first["event"], second["event"], applied["event"]) == (
        "apply",
        "apply",
        "applied",
    )
    # The first attempt's apply may have written the axes: the second keeps
    # what the file had before the first, and the batch it held still waits
    # on its recalibration
    assert second["before"] == first["before"]
    assert second["restore"] == first["restore"]
    assert second["recalibrate"] == ["b1"]
    assert applied["apply_seq"] == second["seq"]
    assert ledger.open_apply("f1") is None


def _second_attempt(quality):
    if quality.get("poor"):
        return ["residual"]
    if quality.get("unreadable"):
        raise OSError("disk full")
    return []


@pytest.mark.parametrize(
    ("second", "events", "error"),
    [
        ({"poor": True}, ["apply", "kept", "error"], "withheld"),
        ({"unreadable": True}, ["apply", "error"], "OSError: disk full"),
    ],
    ids=["kept", "the runner failing"],
)
@pytest.mark.asyncio
async def test_an_attempt_after_an_apply_that_did_not_land_puts_the_file_back(
    filestore, tmp_path, second, events, error
):
    write_file(filestore, APPLIED)
    old = {"mode": 0, "par": [10849.0, -18000.0], "status": "ok", "verified": True}
    close = AsyncMock(return_value="restored")

    with patch.object(script, "close_open_apply", close):
        outcome, ledger, seen = await _run_file(
            tmp_path,
            _candidate(old),
            [FIT_OK, {**FIT_AGAIN, "quality": second}],
            old,
            issues=_second_attempt,
            outcome=CalibrationOutcome(verified=False, reason="lock", fault=True),
        )

    assert seen["offered"] == [True, False]
    assert [e["event"] for e in _whole(ledger)] == events
    assert _whole(ledger)[-1]["apply_incomplete"] is True
    assert _whole(ledger)[-1]["error"] == error
    assert outcome.kind == "error"
    close.assert_awaited_once()
    assert close.await_args.args[0]["seq"] == 1


@pytest.mark.asyncio
async def test_a_fit_that_fails_is_listed_and_the_record_left_to_the_node(
    filestore, tmp_path
):
    write_file(filestore, APPLIED)
    old = {**APPLIED, "status": "ok", "verified": True}

    outcome, ledger, _ = await _run_file(tmp_path, _candidate(old), None, old)

    assert outcome.kind == "failed"
    (event,) = _whole(ledger)
    assert (event["event"], event["reason"], event["record"]) == (
        "failed",
        "no peaks",
        "ok",
    )


@pytest.mark.asyncio
async def test_a_fault_is_an_error_the_next_run_tries_again(filestore, tmp_path):
    write_file(filestore, APPLIED)
    fault = CalibrationOutcome(verified=False, reason="database down", fault=True)

    outcome, ledger, _ = await _run_file(
        tmp_path, _candidate(None), None, None, outcome=fault
    )

    assert outcome.kind == "error"
    assert _whole(ledger)[0]["event"] == "error"
    assert ledger.settled({"m1": TARGET}.get) == set()


@pytest.mark.asyncio
async def test_an_apply_that_did_not_land_is_put_back_at_once(filestore, tmp_path):
    write_file(filestore, APPLIED)
    # The record the apply failed to replace: other parameters than the fit's
    old = {"mode": 0, "par": [10849.0, -18000.0], "verified": True}
    close = AsyncMock(return_value="restored")

    with patch.object(script, "close_open_apply", close):
        outcome, ledger, _ = await _run_file(
            tmp_path,
            _candidate(old),
            FIT_OK,
            old,
            outcome=CalibrationOutcome(verified=False, reason="lock", fault=True),
        )

    assert outcome.kind == "error"
    assert [e["event"] for e in _whole(ledger)] == ["apply", "error"]
    assert _whole(ledger)[1]["apply_incomplete"] is True
    assert _whole(ledger)[1]["error"] == "lock"
    close.assert_awaited_once()
    # The apply as written, whole: closing it reads what the file had
    closed = close.await_args.args[0]
    assert closed["seq"] == _whole(ledger)[0]["seq"]
    assert closed["before"] == _whole(ledger)[0]["before"]


@pytest.mark.asyncio
async def test_an_apply_that_did_not_land_is_told_by_its_stamp_too(filestore, tmp_path):
    """A refit from the same peaks and calibrants gives the parameters the
    file had: only the stamp of what it was fitted from is new."""
    write_file(filestore, APPLIED)
    old = {**APPLIED, "status": "ok", "verified": True}
    old["quality"] = {**TARGET, "collection": {"id": "c1", "isotopes_sha256": "old"}}
    refit = {**APPLIED, "quality": {**TARGET, "n_points": 5}}
    close = AsyncMock(return_value="restored")

    with patch.object(script, "close_open_apply", close):
        outcome, ledger, _ = await _run_file(
            tmp_path,
            _candidate(old),
            refit,
            old,
            outcome=CalibrationOutcome(verified=False, reason="lock", fault=True),
        )

    assert outcome.kind == "error"
    assert [e["event"] for e in _whole(ledger)] == ["apply", "error"]
    close.assert_awaited_once()


@pytest.mark.asyncio
async def test_an_apply_that_cannot_be_put_back_is_left_to_the_next_run(
    filestore, tmp_path
):
    write_file(filestore, APPLIED)
    old = {"mode": 0, "par": [10849.0, -18000.0], "verified": True}
    close = AsyncMock(side_effect=OSError("disk full"))

    with patch.object(script, "close_open_apply", close):
        outcome, ledger, _ = await _run_file(
            tmp_path,
            _candidate(old),
            FIT_OK,
            old,
            outcome=CalibrationOutcome(verified=False, reason="lock", fault=True),
        )

    assert outcome.kind == "error"
    assert [e["event"] for e in _whole(ledger)] == ["apply", "error", "error"]
    assert _whole(ledger)[2]["open_apply"] == 1
    assert ledger.open_apply("f1")["seq"] == 1


@pytest.mark.parametrize("status", ["ok", "poor"])
@pytest.mark.asyncio
async def test_a_fault_after_the_record_landed_finishes_the_apply(
    filestore, tmp_path, status
):
    """The node's match removal or its batches' status failing after it wrote
    the record: what the apply left undone is done now, as for a run cut off
    there, and the file is applied."""
    write_file(filestore, APPLIED)
    old = {**APPLIED, "verified": True}
    stored = {**FIT_OK, "status": status, "verified": True}
    # The node held the batches at processing and never let them go
    stack, mocks = _controllers(
        _Row(sample_file_id="f1", filename=FILENAME, mz_calibration=stored, range=[]),
        [
            ("a1", "ACQUISITION", "ready"),
            ("b1", "ANALYSIS", "processing"),
            ("b2", "ANALYSIS", "processing"),
        ],
    )
    with stack:
        outcome, ledger, _ = await _run_file(
            tmp_path,
            _candidate(old),
            FIT_OK,
            stored,
            outcome=CalibrationOutcome(
                verified=False, reason="statement timeout", fault=True
            ),
            batches=AsyncMock(return_value={"b1": "ready", "b2": "recalibrate"}),
            issues=("residual",) if status == "poor" else (),
        )

    assert outcome.kind == status
    assert outcome.detail == {"error": "statement timeout"}
    apply, error, applied = _whole(ledger)
    assert (error["event"], error["apply_incomplete"]) == ("error", True)
    assert (applied["event"], applied["apply_seq"]) == ("applied", apply["seq"])
    assert _removed(mocks) == [("s1", True), ("s2", True)]
    assert _statuses(mocks) == [
        ("recalibrate", ["b2"], False),
        ("rematch", ["b1", "b2"], True),
    ]
    assert mocks["update_sample_file"].await_count == 0
    # Matched by the run's settle, undone by a rollback, not offered again
    assert ledger.open_apply("f1") is None
    assert [e["sample_file_id"] for e in ledger.unmatched()] == ["f1"]
    assert script.rollback_events(ledger, ("file:f1",)) == [apply]
    assert ledger.settled({"m1": TARGET}.get) == {"f1"}


@pytest.mark.parametrize("fails", ["restore_plan", "write_snapshot", "_other_batches"])
@pytest.mark.asyncio
async def test_the_runner_failing_before_an_apply_is_its_own_error(
    filestore, tmp_path, fails
):
    """Not the file's calibration failing: the node never hears of it, so it
    logs no error and leaves no failure marker over the converter's record."""
    write_file(filestore, CONVERTER, offset=CUT, peaks_on_axis=True)
    old = {**CONVERTER, "status": "unfitted"}

    failing = AsyncMock(side_effect=OSError("disk full"))
    with patch.object(script, fails, side_effect=OSError("disk full")):
        outcome, ledger, seen = await _run_file(
            tmp_path,
            _candidate(old),
            FIT_OK,
            old,
            batches=failing if fails == "_other_batches" else None,
        )

    # The fit is withheld, so the node applies and records nothing
    assert seen["applied"] is False
    assert outcome.kind == "error"
    (event,) = _whole(ledger)
    assert event["event"] == "error"
    assert event["error"] == "OSError: disk full"
    assert "apply_incomplete" not in event
    # Tried again by the next run
    assert ledger.settled({"m1": TARGET}.get) == set()
    assert ledger.open_apply("f1") is None


@pytest.mark.asyncio
async def test_the_file_is_read_again_at_its_turn(filestore, tmp_path):
    write_file(filestore, APPLIED)
    # Chosen on its converter record; calibrated by a person since
    chosen = _candidate({**CONVERTER, "status": "unfitted"}, range=[1.0, 2.0])
    now = {**APPLIED, "status": "ok", "verified": True, "quality": {}}

    outcome, ledger, _ = await _run_file(
        tmp_path,
        chosen,
        FIT_OK,
        now,
        turn=_row(now, (11.0, 299.0)),
        issues=("residual",),
    )

    # The ok rule judges what the file holds now
    assert outcome.kind == "kept"
    assert _whole(ledger)[0]["old"]["status"] == "ok"

    stored = {**FIT_OK, "status": "ok", "verified": True}
    outcome, ledger, _ = await _run_file(
        tmp_path / "again",
        chosen,
        FIT_OK,
        stored,
        turn=_row(now, (11.0, 299.0)),
    )

    # And the ledger records it as what the file had before
    assert outcome.kind == "ok"
    assert _whole(ledger)[0]["before"]["record"] == now
    assert _whole(ledger)[0]["before"]["range"] == [11.0, 299.0]


@pytest.mark.asyncio
async def test_a_file_put_on_target_since_it_was_chosen_is_left(tmp_path):
    on_target = {"status": "ok", "verified": True, "quality": TARGET}

    outcome, ledger, seen = await _run_file(
        tmp_path, _candidate(None), FIT_OK, on_target, turn=_row(on_target)
    )

    assert outcome.kind == "on target already"
    assert "sample" not in seen
    assert _whole(ledger) == []


@pytest.mark.asyncio
async def test_a_file_gone_since_it_was_chosen_is_left(tmp_path):
    outcome, ledger, seen = await _run_file(
        tmp_path, _candidate(None), FIT_OK, None, turn=None
    )

    assert outcome.kind == "gone"
    assert "sample" not in seen
    assert _whole(ledger) == []


@pytest.mark.asyncio
async def test_a_file_the_ingest_took_up_since_it_was_chosen_is_left(tmp_path):
    busy = _row(None, processing_status="calibrated", updated=datetime.now(UTC))

    outcome, ledger, seen = await _run_file(
        tmp_path, _candidate(None), FIT_OK, None, turn=busy
    )

    # With no outcome in the ledger, a later run offers it again
    assert outcome.kind == script.BEING_PROCESSED
    assert "sample" not in seen
    assert _whole(ledger) == []


# --- Which files a run takes ---


_NOW = datetime(2026, 11, 21, 12, tzinfo=UTC)


@pytest.mark.parametrize(
    ("status", "updated", "processing"),
    [
        *[
            (str(stage), _NOW - timedelta(minutes=5), True)
            for stage in script.IN_PROGRESS
        ],
        ("calibrated", _NOW - script.STALLED_AFTER, True),
        ("calibrated", _NOW - script.STALLED_AFTER - timedelta(seconds=1), False),
        ("queued", None, False),
        ("done", _NOW, False),
        ("failed", _NOW, False),
        ("needs_chemistry", _NOW, False),
        (None, _NOW, False),
    ],
)
def test_a_file_is_being_processed_while_in_progress_and_not_stalled(
    status, updated, processing
):
    assert script.being_processed(status, updated, _NOW) is processing


@pytest.mark.asyncio
async def test_a_file_the_ingest_is_processing_is_left_to_it(tmp_path):
    now = datetime.now(UTC)
    stalled = now - script.STALLED_AFTER - timedelta(hours=1)
    candidates = [
        _candidate(
            sample_file_id="busy", processing_status="queued", processing_updated=now
        ),
        _candidate(
            sample_file_id="stalled",
            processing_status="queued",
            processing_updated=stalled,
        ),
        _candidate(
            sample_file_id="done", processing_status="done", processing_updated=now
        ),
    ]

    report, done, _ = await _runner(tmp_path, candidates)

    assert [name for name, _ in done] == ["stalled", "done"]
    assert report.counts[script.BEING_PROCESSED] == 1
    # No outcome in the ledger: a later run offers it again
    assert script.Ledger(str(tmp_path / "ledger"), writable=False).of_file("busy") == []


@pytest.mark.asyncio
async def test_the_report_has_the_bands_and_runs_of_its_own_applies(tmp_path):
    earlier = {
        "event": "apply",
        "sample_file_id": "z",
        "batch": 1,
        "bands": [{"band": "40-100", "median": 9.0}],
        "assignment_runs": ["r0"],
    }

    report, _, _ = await _runner(
        tmp_path,
        [_candidate(sample_file_id="a"), _candidate(sample_file_id="b")],
        ledger_events=[earlier],
        write=lambda candidate: {
            "event": "apply",
            "sample_file_id": candidate.sample_file_id,
            "bands": [
                {
                    "band": "40-100",
                    "median": {"a": 1.5, "b": 2.5}[candidate.sample_file_id],
                }
            ],
            "assignment_runs": ["r1", "r2"],
        },
    )

    # Read back from the ledger's file: an earlier run's are not this one's
    assert report.batches == [2]
    assert dict(report.bands) == {"40-100": [1.5, 2.5]}
    assert report.assignment_runs == 4


def _run_config(tmp_path, **update) -> script.Config:
    values = {
        "action": script.RUN,
        "instrument": "TOF H",
        "first_day": None,
        "last_day": None,
        "mode": None,
        "batch_size": 2,
        "gap_s": 0.0,
        "backlog": 20,
        "limit": 0,
        "retry": False,
        "rollback": (),
        "band_edges": script.audit.DEFAULT_BAND_EDGES,
        "ledger_dir": str(tmp_path / "ledger"),
        "as_json": False,
    }
    return script.Config(**{**values, **update})


def _samples(*collections):
    return tuple(
        {
            "sample_item_id": f"s{i}",
            "sample_item_name": f"s{i}",
            "mode_id": "m1" if collection else "m0",
            "mode_name": "x",
            "collection_id": collection,
        }
        for i, collection in enumerate(collections)
    )


async def _runner(
    tmp_path,
    candidates,
    config=None,
    ledger_events=(),
    stop_after=0,
    not_ready=None,
    reconciled=None,
    write=None,
    plans=None,
    outcomes=None,
    backlog=None,
):
    """A run over the candidates, each file's turn answered ``ok``, and each
    file of the transfer step's ``transferred from two files``.

    :param write: What each file's turn writes in the ledger, by the file
    :param plans: What the transfer step's selection plans for a file, by its
        id; :data:`script.TO_TRANSFER` for any other
    :param outcomes: What a refit's turn answers, by the file's id
    :param backlog: What the backlog guard reads, in turn; 0 after
    """
    config = config or _run_config(tmp_path)
    if ledger_events:
        _ledger(tmp_path / "ledger", *ledger_events)
    done = []

    def turn(candidate, ledger, batch):
        done.append((candidate.sample_file_id, batch))
        if write:
            ledger.write({**write(candidate), "batch": batch})
        turns = [entry for entry in done if entry[0] != "backlog"]
        if stop_after and ledger is not None and len(turns) == stop_after:
            Path(ledger.directory, script.STOP_FILE).touch()

    async def run_one(candidate, target, ledger, batch, config):
        turn(candidate, ledger, batch)
        return script.Outcome((outcomes or {}).get(candidate.sample_file_id, "ok"))

    async def lend_one(candidate, judge, ledger, batch, config):
        turn(candidate, ledger, batch)
        return script.Outcome("transferred from two files")

    async def dry_lend(candidate, judge, config, report):
        turn(candidate, None, "dry")
        return script.Outcome("would transfer from one file")

    async def plan(stored, judge, read_offsets):
        assert read_offsets is False
        return script.TransferPlan(
            (plans or {}).get(stored.sample_file_id, script.TO_TRANSFER)
        )

    readings = list(backlog or [])

    async def in_progress():
        done.append(("backlog", readings[0] if readings else 0))
        return readings.pop(0) if readings else 0

    settle = AsyncMock(return_value={"files": 0, "left_at_rematch": []})
    reconcile = AsyncMock(return_value=reconciled or script.Counter())
    with (
        patch.object(script, "reconcile", reconcile),
        patch.object(script, "select_candidates", AsyncMock(return_value=candidates)),
        patch.object(script, "_targets", AsyncMock(return_value={"m1": _target()})),
        patch.object(script, "_run_one", run_one),
        patch.object(script, "_run_transfer_one", lend_one),
        patch.object(script, "dry_transfer", dry_lend),
        patch.object(script, "plan_step_transfer", plan),
        patch.object(
            script,
            "_file_state",
            AsyncMock(side_effect=lambda i: SimpleNamespace(sample_file_id=i)),
        ),
        patch.object(script, "settle", settle),
        patch.object(script, "fresh_in_progress", in_progress),
        patch.object(script, "BACKLOG_POLL_S", 0.0),
        patch.object(
            script, "_refit_ready", lambda filename: (not_ready or {}).get(filename)
        ),
    ):
        report = await script.run_runner(config)
    settle.reconcile = reconcile
    done[:] = [entry for entry in done if entry[0] != "backlog" or backlog]
    return report, done, settle


@pytest.mark.asyncio
async def test_a_run_takes_the_files_ingest_calibrates_in_batches(tmp_path):
    candidates = [
        _candidate(sample_file_id="a"),
        _candidate(
            sample_file_id="ontarget", record={"status": "ok", "quality": TARGET}
        ),
        _candidate(sample_file_id="nocal", samples=_samples(None)),
        _candidate(sample_file_id="two", samples=_samples("c1", "c1")),
        _candidate(sample_file_id="blank", instrument_function_id=None),
        _candidate(sample_file_id="nosample", samples=()),
        _candidate(sample_file_id="b"),
        _candidate(sample_file_id="c"),
    ]

    report, done, settle = await _runner(tmp_path, candidates)

    # The file of a mode without calibrants follows, in a batch of its own
    assert done == [("a", 1), ("b", 1), ("c", 2), ("nocal", 3)]
    assert report.counts["on target already"] == 1
    assert report.transfer == {"transferred from two files": 1}
    assert report.counts["not fitted by ingest: more than one sample to calibrate"] == 1
    assert report.counts["not fitted by ingest: a blank: no instrument functions"] == 1
    assert report.counts["not fitted by ingest: no sample"] == 1
    # What a stopped run left first, then after each batch, the transfer's too
    assert settle.await_count == 4


@pytest.mark.asyncio
async def test_a_restarted_run_takes_up_where_the_ledger_left_off(tmp_path):
    candidates = [_candidate(sample_file_id=name) for name in ("a", "b", "c")]
    events = [
        {"event": "kept", "sample_file_id": "a", "mode_id": "m1", "target": TARGET},
        {"event": "error", "sample_file_id": "b", "mode_id": "m1", "target": TARGET},
        {"event": "skipped", "sample_file_id": "c", "batch": 4, "mode_id": "m1"},
    ]

    report, done, _ = await _runner(tmp_path, candidates, ledger_events=events)

    # c's skip was under no target, so it is offered again; a's is settled
    assert [name for name, _ in done] == ["b", "c"]
    assert {batch for _, batch in done} == {5}
    assert report.counts["in the ledger already"] == 1


@pytest.mark.asyncio
async def test_a_run_first_closes_what_an_earlier_run_left_open(tmp_path):
    candidates = [_candidate(sample_file_id=name) for name in ("a", "b")]
    events = [{"event": "apply", "sample_file_id": "b", "mode_id": "m1"}]

    report, done, settle = await _runner(
        tmp_path,
        candidates,
        ledger_events=events,
        reconciled=script.Counter({"left open": 1}),
    )

    settle.reconcile.assert_awaited_once()
    assert report.reconciled == {"left open": 1}
    assert report.as_dict()["reconciled"] == {"left open": 1}
    # One it could not close is not run over
    assert done == [("a", 1)]
    assert report.counts["an apply left open"] == 1


@pytest.mark.asyncio
async def test_reconciling_comes_before_the_first_settle(tmp_path):
    calls = []
    reconcile = AsyncMock(side_effect=lambda ledger: calls.append("reconcile") or {})
    settle = AsyncMock(
        side_effect=lambda config, ledger: calls.append("settle") or {"files": 0}
    )
    with (
        patch.object(script, "reconcile", reconcile),
        patch.object(script, "settle", settle),
        patch.object(script, "select_candidates", AsyncMock(return_value=[])),
        patch.object(script, "_targets", AsyncMock(return_value={})),
    ):
        await script.run_runner(_run_config(tmp_path))

    assert calls == ["reconcile", "settle"]


@pytest.mark.asyncio
async def test_a_rollback_first_closes_what_a_run_left_open(tmp_path):
    _ledger(
        tmp_path / "ledger",
        {"event": "apply", "sample_file_id": "a", "batch": 1},
    )

    async def reconcile(ledger):
        # The apply had landed: closed as applied
        ledger.write({"event": "applied", "sample_file_id": "a", "apply_seq": 1})
        return script.Counter({"applied": 1})

    rollback = AsyncMock(return_value=script.Outcome("rolled_back"))
    with (
        patch.object(script, "reconcile", reconcile),
        patch.object(script, "rollback_file", rollback),
        patch.object(script, "settle", AsyncMock(return_value={})),
    ):
        report = await script.run_rollback(
            _run_config(tmp_path, action=script.ROLLBACK, rollback=("batch:1",))
        )

    assert [c.args[0]["seq"] for c in rollback.await_args_list] == [1]
    assert report.reconciled == {"applied": 1}
    assert report.counts == {"rolled_back": 1}


@pytest.mark.asyncio
async def test_retry_offers_again_what_the_ledger_settled(tmp_path):
    candidates = [_candidate(sample_file_id="a")]
    events = [
        {"event": "kept", "sample_file_id": "a", "mode_id": "m1", "target": TARGET}
    ]

    _, done, _ = await _runner(
        tmp_path,
        candidates,
        config=_run_config(tmp_path, retry=True),
        ledger_events=events,
    )

    assert done == [("a", 1)]


@pytest.mark.asyncio
async def test_a_stop_file_ends_the_run_at_the_next_file(tmp_path):
    candidates = [_candidate(sample_file_id=name) for name in "abcde"]

    report, done, settle = await _runner(tmp_path, candidates, stop_after=3)

    assert [name for name, _ in done] == ["a", "b", "c"]
    assert report.counts["stopped"] == 1
    # The batch it stopped in is matched before it ends
    assert settle.await_count == 3


@pytest.mark.asyncio
async def test_a_run_started_with_stop_there_says_so(tmp_path, monkeypatch):
    candidates = [_candidate(sample_file_id=name) for name in "ab"]
    (tmp_path / "ledger").mkdir()
    (tmp_path / "ledger" / script.STOP_FILE).touch()
    logger = MagicMock()
    monkeypatch.setattr(script, "runtime", SimpleNamespace(logger=logger))

    report, done, settle = await _runner(tmp_path, candidates)

    assert done == [] and report.counts["stopped"] == 1
    (warned,) = logger.warning.call_args_list
    assert "this run will match what an earlier one left" in warned.args[0]
    assert "Remove STOP and start it again" in warned.args[0]
    # It still closes and matches what the earlier run left
    settle.reconcile.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_run_without_stop_does_not_warn(tmp_path, monkeypatch):
    logger = MagicMock()
    monkeypatch.setattr(script, "runtime", SimpleNamespace(logger=logger))

    report, done, _ = await _runner(tmp_path, [_candidate(sample_file_id="a")])

    assert done == [("a", 1)]
    logger.warning.assert_not_called()


@pytest.mark.parametrize("action", [script.DRY_RUN, script.RUN])
@pytest.mark.parametrize("fixed_p3", [0.50003, None])
@pytest.mark.asyncio
async def test_a_run_says_which_exponent_its_fits_hold(
    tmp_path, monkeypatch, action, fixed_p3
):
    """Once, before its first file: whether the operator's value is the one
    the run took, in a dry run already. Nothing on an instrument without."""
    target = _target()
    empty = script.ModeTarget(
        mode=SimpleNamespace(ionization_mode_id="m2", ionization_mode_name="Empty"),
        params=None,
        isotopes=None,
        target=None,
    )
    if fixed_p3 is not None:
        target.target = {**TARGET, "fixed_p3": fixed_p3}
    logger = MagicMock()
    monkeypatch.setattr(script, "runtime", SimpleNamespace(logger=logger))
    with (
        patch.object(script, "reconcile", AsyncMock(return_value=script.Counter())),
        patch.object(script, "select_candidates", AsyncMock(return_value=[])),
        patch.object(
            script,
            "_targets",
            AsyncMock(return_value={"m1": target, "m2": empty, "m3": target}),
        ),
        patch.object(script, "settle", AsyncMock(return_value=_CLEAN_SETTLE)),
        patch.object(script, "fresh_in_progress", AsyncMock(return_value=0)),
    ):
        await script.run_runner(_run_config(tmp_path, action=action))

    said = [
        call.args[0]
        for call in logger.info.call_args_list
        if "exponent is" in call.args[0]
    ]
    assert said == (
        []
        if fixed_p3 is None
        else ["  The instrument's exponent is fixed: every fit holds p3 = 0.50003."]
    )


@pytest.mark.asyncio
async def test_the_limit_leaves_the_rest_for_a_later_run(tmp_path):
    candidates = [_candidate(sample_file_id=name) for name in "abc"]

    report, done, _ = await _runner(
        tmp_path, candidates, config=_run_config(tmp_path, limit=2)
    )

    assert [name for name, _ in done] == ["a", "b"]
    assert report.counts["left for a later run"] == 1


@pytest.mark.asyncio
async def test_a_dry_run_reads_and_writes_nothing(tmp_path):
    candidates = [_candidate(sample_file_id="a")]
    read = AsyncMock(return_value=script.Outcome("would apply ok"))
    with (
        patch.object(script, "select_candidates", AsyncMock(return_value=candidates)),
        patch.object(script, "_targets", AsyncMock(return_value={"m1": _target()})),
        patch.object(script, "_dry_one", read),
        patch.object(script, "settle", AsyncMock()) as settle,
        patch.object(script, "fresh_in_progress", AsyncMock(return_value=0)),
        patch.object(script, "_refit_ready", lambda filename: None),
    ):
        report = await script.run_runner(_run_config(tmp_path, action=script.DRY_RUN))

    assert report.counts["would apply ok"] == 1
    settle.assert_not_awaited()
    assert not (tmp_path / "ledger").exists()


@pytest.mark.asyncio
async def test_a_dry_run_with_stop_there_gives_no_run_warning(tmp_path, monkeypatch):
    """A dry run matches nothing an earlier run left, so the run's warning
    about ``STOP`` is not its to give."""
    (tmp_path / "ledger").mkdir()
    (tmp_path / "ledger" / script.STOP_FILE).touch()
    logger = MagicMock()
    monkeypatch.setattr(script, "runtime", SimpleNamespace(logger=logger))
    candidates = [_candidate(sample_file_id="a")]
    with (
        patch.object(script, "select_candidates", AsyncMock(return_value=candidates)),
        patch.object(script, "_targets", AsyncMock(return_value={"m1": _target()})),
        patch.object(
            script, "_dry_one", AsyncMock(return_value=script.Outcome("would apply"))
        ),
        patch.object(script, "settle", AsyncMock()),
        patch.object(script, "fresh_in_progress", AsyncMock(return_value=0)),
        patch.object(script, "_refit_ready", lambda filename: None),
    ):
        await script.run_runner(_run_config(tmp_path, action=script.DRY_RUN))

    logger.warning.assert_not_called()


@pytest.mark.asyncio
async def test_a_file_without_stores_is_listed_and_takes_no_turn(tmp_path):
    candidates = [
        _candidate(sample_file_id="gone", filename="Gone_2026.10.20_12h00m00s_x"),
        _candidate(sample_file_id="ready"),
    ]

    report, done, _ = await _runner(
        tmp_path, candidates, not_ready={"Gone_2026.10.20_12h00m00s_x": "no directory"}
    )

    assert done == [("ready", 1)]
    assert report.counts["not refit-ready: no directory"] == 1
    events = script.Ledger(str(tmp_path / "ledger"), writable=False).events
    assert [(e["event"], e["sample_file_id"], e["target"]) for e in events] == [
        ("skipped", "gone", TARGET)
    ]


#: A record of each kind, as a file in the database holds it, newest first:
#: ``null`` is SQL NULL, ``None`` JSON null
RECORDS = {
    "on target": {
        "mode": 0,
        "par": [10850.0, -18500.0],
        "status": "ok",
        "verified": True,
        "quality": {**TARGET, "points": [{"ion": "NO3-", "residual_ppm": 0.1}]},
    },
    "an older node's": {
        "status": "poor",
        "quality": {**TARGET, "node_version": TOF_CALIBRATION_NODE_VERSION - 1},
    },
    "failed": {"status": "failed", "quality": TARGET},
    "legacy": {"mode": 0, "par": [1.0, 2.0], "verified": True},
    "legacy, verified null": {"mode": 0, "par": [1.0, 2.0], "verified": None},
    "the converter's": {"mode": 0, "par": [1.0, 2.0]},
    "a quality not a block": {"status": "ok", "quality": "x"},
    "json null": None,
    "sql null": null,
    "not an object": [1.0, 2.0],
}


@pytest_asyncio.fixture
async def recal_site(async_session_factory):
    """An instrument's TOF files in an acquisition batch, in a mode with a
    calibration collection: one for each kind of record, one a day, and
    three of them in progress, two of those for minutes and one for days."""
    now = datetime.now(UTC)
    processing = {
        "legacy": ("queued", now - timedelta(minutes=3)),
        "the converter's": ("calibrated", now - timedelta(minutes=1)),
        "failed": ("bound", now - script.STALLED_AFTER - timedelta(hours=1)),
        "on target": ("done", now),
    }
    async with _site(async_session_factory, RECORDS, processing) as site:
        yield site


@asynccontextmanager
async def _site(async_session_factory, records, processing=None, filename=None):
    """An instrument's TOF files in an acquisition batch, in a mode with a
    calibration collection, one a day for each of ``records``, newest first.

    :param processing: Each file's processing status and its time, by key
    :param filename: A function of the instrument and the day that names the
        day's file
    """
    processing = processing or {}
    instrument = f"RecalTof{gen_test_id()[:6]}"
    workspace_id, dataset_id, batch_id = gen_test_id(), gen_test_id(), gen_test_id()
    collection_id, mode_id = gen_test_id(), gen_test_id()
    async with async_session_factory() as session:
        session.add_all(
            [
                Workspace(
                    workspace_id=workspace_id,
                    workspace_name=f"recal {workspace_id}",
                    workspace_status="active",
                ),
                TargetCollection(
                    target_collection_id=collection_id,
                    target_collection_name=f"recal calibrants {collection_id}",
                    target_collection_type="CALIBRATION",
                ),
            ]
        )
        await session.flush()
        session.add_all(
            [
                Dataset(
                    dataset_id=dataset_id,
                    workspace_id=workspace_id,
                    dataset_name="recal",
                    dataset_type="ACQUISITION",
                    instrument=instrument,
                ),
                IonizationMode(
                    ionization_mode_id=mode_id,
                    ionization_mode_name=f"Nitrate {mode_id}",
                    ionization_mode_polarity="-",
                    ionization_mechanism_ids=[],
                    calibration_collection_id=collection_id,
                ),
            ]
        )
        await session.flush()
        session.add(
            SampleBatch(
                sample_batch_id=batch_id,
                dataset_id=dataset_id,
                sample_batch_name="recal",
                sample_batch_type="ACQUISITION",
                status="ready",
                polarity="-",
            )
        )
        await session.flush()
        files = {}
        for day, (key, record) in enumerate(reversed(records.items()), 1):
            status, updated = processing.get(key, (None, None))
            sample_file = SampleFile(
                sample_file_id=gen_test_id(),
                filename=(
                    filename(instrument, day)
                    if filename
                    else f"{instrument}_2026.10.{day:02d}_12h00m00s_{day}"
                ),
                instrument=instrument,
                instrument_type="tof",
                datetime=datetime(2026, 10, day, 12),
                datetime_utc=datetime(2026, 10, day, 12, tzinfo=UTC),
                length=1.0,
                range=[10.0, 500.0],
                polarity="-",
                mz_calibration=null() if record is null else record,
                processing_status=status,
                processing_updated_utc=updated,
            )
            session.add(sample_file)
            await session.flush()
            session.add(
                SampleItem(
                    sample_item_id=gen_test_id(),
                    sample_batch_id=batch_id,
                    sample_file_id=sample_file.sample_file_id,
                    sample_item_name=key,
                    sample_item_type="ACQUISITION",
                    ionization_mode_id=mode_id,
                )
            )
            files[key] = sample_file.sample_file_id
        await session.commit()

    try:
        yield {"instrument": instrument, "files": files, "mode_id": mode_id}
    finally:
        async with async_session_factory() as session:
            await session.execute(
                delete(SampleItem).where(SampleItem.sample_batch_id == batch_id)
            )
            await session.execute(
                delete(SampleFile).where(SampleFile.instrument == instrument)
            )
            await session.execute(
                delete(SampleBatch).where(SampleBatch.sample_batch_id == batch_id)
            )
            await session.execute(
                delete(IonizationMode).where(
                    IonizationMode.ionization_mode_id == mode_id
                )
            )
            await session.execute(
                delete(Dataset).where(Dataset.dataset_id == dataset_id)
            )
            await session.execute(
                delete(TargetCollection).where(
                    TargetCollection.target_collection_id == collection_id
                )
            )
            await session.execute(
                delete(Workspace).where(Workspace.workspace_id == workspace_id)
            )
            await session.commit()


@pytest.mark.asyncio
async def test_the_selection_reads_of_a_record_what_choosing_the_file_needs(
    recal_site, tmp_path, monkeypatch
):
    """Not the record itself, with its calibrant lines, for every file of the
    instrument: only what tells whether it is on target and what kind it is,
    as the whole record tells it. Read a few rows at a time."""
    files = recal_site["files"]
    monkeypatch.setattr(script, "SELECT_ROWS", 3)

    candidates = await script.select_candidates(
        _run_config(tmp_path, instrument=recal_site["instrument"])
    )

    assert [c.sample_file_id for c in candidates] == [files[key] for key in RECORDS]
    for candidate, (key, whole) in zip(candidates, RECORDS.items(), strict=True):
        whole = None if whole is null else whole
        summary = candidate.record
        assert script.record_status(summary) == script.record_status(whole), key
        assert script.on_target(summary, TARGET) == script.on_target(whole, TARGET), key
        assert summary is None or set(summary) <= {"status", "verified", "quality"}
        assert candidate.samples[0]["mode_id"] == recal_site["mode_id"]
    by_key = dict(zip(RECORDS, candidates, strict=True))
    assert by_key["on target"].record == {
        "status": "ok",
        "verified": True,
        "quality": {
            "collection": TARGET["collection"],
            "node_version": TARGET["node_version"],
        },
    }
    assert by_key["on target"].range == [10.0, 500.0]
    # What the ingest is doing to each, for the run to leave it the files it has
    busy = {
        key
        for key, c in by_key.items()
        if script.being_processed(c.processing_status, c.processing_updated)
    }
    assert busy == {"legacy", "the converter's"}
    assert by_key["failed"].processing_status == "bound"


def test_what_a_refit_reads(filestore):
    assert script._refit_ready(FILENAME) == "no directory"
    write_file(filestore, APPLIED)
    assert script._refit_ready(FILENAME) is None
    (_path(filestore) / "peak_timeseries.zarr").rename(_path(filestore) / "gone")
    assert script._refit_ready(FILENAME) == "no peak store"
    (_path(filestore) / ".props").unlink()
    assert script._refit_ready(FILENAME) == "no .props"


# --- The dry run ---


def _dry_target():
    return script.ModeTarget(
        mode=SimpleNamespace(
            ionization_mode_id="m1",
            ionization_mode_name="Nitrate",
            ionization_mode_polarity="-",
        ),
        params=CalibrationFitParams(refine_window=20, mz_error_tolerance=15.0),
        isotopes="the collection's isotopes",
        target=TARGET,
    )


def _audit(answers: list[str]):
    """The audit's handler, answering each attempt in turn: ``ok``, ``warn``
    (a fit with a warning) or ``error`` (no fit)."""
    seen = []

    def handler(stored, params, isotopes, resolution, model):
        made = SimpleNamespace(
            fit_result=None,
            warning=None,
            error=None,
            stats={"n": 5},
            fitted_on={"n_points": 4},
        )

        async def fit():
            seen.append((params.mz_error_tolerance, params.refine_window, model))
            answer = answers[len(seen) - 1]
            if answer != "error":
                made.fit_result = {"mode": 0, "par": [1.0, float(len(seen))], "x": 0}
            if answer == "warn":
                made.warning = "few calibrants"
            if answer == "error":
                made.error = "no calibrants"

        made.fit = fit
        return made

    return handler, seen


def _dry_patches(handler):
    stack = ExitStack()
    stack.enter_context(
        patch.object(script.audit, "read_stored_peaks", lambda filename: "peaks")
    )
    stack.enter_context(
        patch.object(
            script,
            "read_instrument_functions",
            AsyncMock(return_value=(None, "resolution")),
        )
    )
    stack.enter_context(patch.object(script.audit, "AuditCalibrationHandler", handler))
    stack.enter_context(
        patch.object(
            script,
            "fit_quality",
            lambda stats, params: {"tolerance": params.mz_error_tolerance},
        )
    )
    stack.enter_context(
        patch.object(script, "calibration_quality_issues", lambda q, f: [])
    )
    return stack


#: A file whose name says Orbitrap: the dry run's loop makes ingest's attempts
#: for whatever file it is handed (``calibration_attempts``).
ORBI_FILENAME = "RecalOrbi_2026.10.20_12h00m00s_recal"


@pytest.mark.asyncio
async def test_a_dry_fit_of_a_tof_file_makes_one_attempt_as_ingest_does():
    """At the mode's own tolerance: a wider one would only let a wrong peak
    pass as a calibrant. A fit with a warning is no fit, as at ingest."""
    handler, seen = _audit(["warn", "ok"])
    target = _dry_target()
    with _dry_patches(handler):
        result = await script.dry_fit(_candidate(), target)

    # 15 ppm, the node's own model
    assert seen == [(15.0, 20, None)]
    assert result.attempts == 1
    assert result.fit is None
    assert result.reason == "few calibrants"


@pytest.mark.asyncio
async def test_a_dry_fit_of_a_tof_file_that_fits_at_once():
    handler, seen = _audit(["ok"])
    target = _dry_target()
    with _dry_patches(handler):
        result = await script.dry_fit(_candidate(), target)

    assert seen == [(15.0, 20, None)]
    assert result.attempts == 1
    assert result.fit == {"mode": 0, "par": [1.0, 1.0]}
    assert result.quality == {"tolerance": 15.0, "n_points": 4}
    assert (result.issues, result.reason) == ([], None)


@pytest.mark.asyncio
async def test_a_dry_fit_widens_as_ingest_does_where_ingest_retries():
    """The loop widens between attempts where ingest's does, an Orbitrap
    file's, until a fit has no warning."""
    handler, seen = _audit(["warn", "error", "ok"])
    target = _dry_target()
    with _dry_patches(handler):
        result = await script.dry_fit(_candidate(filename=ORBI_FILENAME), target)

    # 15, 30, 60 ppm, the refine window kept wider; the node's own model
    assert seen == [(15.0, 20, None), (30.0, 31, None), (60.0, 61, None)]
    assert result.attempts == 3
    assert result.fit == {"mode": 0, "par": [1.0, 3.0]}
    assert result.quality == {"tolerance": 60.0, "n_points": 4}
    assert (result.issues, result.reason) == ([], None)
    # The mode's parameters are the next file's too: left as they were
    assert target.params.mz_error_tolerance == 15.0


@pytest.mark.asyncio
async def test_a_dry_fit_that_never_comes_clean_would_fail():
    handler, seen = _audit(["error"] * (CALIBRATION_ITERATIONS - 1) + ["warn"])
    with _dry_patches(handler):
        result = await script.dry_fit(_candidate(filename=ORBI_FILENAME), _dry_target())

    assert len(seen) == CALIBRATION_ITERATIONS
    assert seen[-1][0] == 15.0 * 2 ** (CALIBRATION_ITERATIONS - 1)
    assert result.fit is None
    assert (result.reason, result.attempts) == (
        "few calibrants",
        CALIBRATION_ITERATIONS,
    )


@pytest.mark.parametrize(
    ("filename", "attempts"),
    [(FILENAME, 1), (ORBI_FILENAME, CALIBRATION_ITERATIONS)],
    ids=["tof", "orbitrap"],
)
@pytest.mark.asyncio
async def test_the_dry_run_and_ingest_make_the_same_attempts(filename, attempts):
    """Each attempt at the same tolerance, for a file that never fits."""
    handler, dry = _audit(["error"] * CALIBRATION_ITERATIONS)
    with _dry_patches(handler):
        result = await script.dry_fit(_candidate(filename=filename), _dry_target())

    calls = []

    async def calibrate(**kwargs):
        calls.append(kwargs["mz_calibration_params"].mz_error_tolerance)
        raise ApiException("m/z fitting warning: no calibrants", {}, 200)

    svc = "mascope_backend.api.controllers.sample.files.process.service"
    with (
        patch(f"{svc}.calibration_mz_calibrate_sample", calibrate),
        patch(f"{svc}._record_calibration_failure", AsyncMock()),
        patch(f"{svc}.emit_user_notification", AsyncMock()),
    ):
        await calibrate_with_retry(
            {"sample_item_id": "s1", "sample_item_name": "s1", "filename": filename},
            sample_file_id="f1",
        )

    assert result.attempts == len(dry) == len(calls) == attempts
    # Both double from their own first tolerance, once between two attempts
    assert [t / dry[0][0] for t, *_ in dry] == [c / calls[0] for c in calls]


def _dry(fit=True, issues=(), quality=None):
    if not fit:
        return script.DryFit(None, None, [], "no calibrants", 7)
    return script.DryFit(
        fit={"mode": 0, "par": list(APPLIED["par"])},
        quality=quality or {},
        issues=[{"code": code} for code in issues],
        reason=None,
        attempts=2,
    )


OK_RECORD = {**APPLIED, "status": "ok", "verified": True}

#: A fit on a 62-188 Th set in a file with strong peaks to 544 Th: 1.6 widths
#: past its top, so ``extrapolated``
REACHING = {"span": [62.0, 188.0], "strong_peaks": {"span": [50.0, 544.0]}}
#: An ok record on that set, and one on a set to 400 Th, which reaches the
#: same peaks 0.24 widths past
OK_ON_SET = {**OK_RECORD, "quality": {"span": [62.0, 188.0]}}
OK_WIDER = {**OK_RECORD, "quality": {"span": [41.0, 400.0]}}


@pytest.mark.parametrize(
    ("issues", "old", "counted"),
    [
        (["extrapolated"], OK_RECORD, []),
        (["extrapolated"], OK_ON_SET, []),
        (["extrapolated", "residual"], OK_ON_SET, ["residual"]),
        (["extrapolated"], OK_WIDER, ["extrapolated"]),
        (["residual"], OK_WIDER, ["residual"]),
        ([], OK_WIDER, []),
    ],
    ids=["no span", "same set", "other issue", "wider set", "residual", "none"],
)
def test_an_ok_record_is_weighed_alike_on_extrapolation(
    filestore, issues, old, counted
):
    """Extrapolation counts against a fit only where the old record clears it
    on the same strong peaks: the calibrant set decides it, not the fit."""
    write_file(filestore, APPLIED)
    found = script.issues_against_ok(
        [{"code": code} for code in issues], REACHING, old, FILENAME
    )

    assert [issue["code"] for issue in found] == counted


#: Quality blocks on today's TOF bar: a 7 ppm limit, three ions in mode 0
CLEARS = {"post_fit_mz_error_ppm": 3.0, "n_points": 6, "n_ions": 4}
TWO_IONS = {**CLEARS, "n_points": 4, "n_ions": 2}
AT_7_5 = {**CLEARS, "post_fit_mz_error_ppm": 7.5}
AT_8_5 = {**CLEARS, "post_fit_mz_error_ppm": 8.5}
#: A block from before the residual was recorded
NO_RESIDUAL = {"n_points": 6, "n_ions": 4}
#: An ok record on a set to 400 Th whose own strong peaks reach 2,000 Th:
#: extrapolated on its own peaks, not on the fit's (:data:`REACHING`)
WIDER_OWN_REACH = {
    **CLEARS,
    "span": [41.0, 400.0],
    "strong_peaks": {"span": [50.0, 2000.0]},
}


@pytest.mark.parametrize(
    ("old_quality", "fit_quality", "held", "old_issues"),
    [
        (TWO_IONS, TWO_IONS, [], ["ions"]),
        (AT_8_5, AT_7_5, [], ["residual"]),
        (CLEARS, AT_7_5, ["residual"], []),
        (AT_8_5, TWO_IONS, ["ions"], ["residual"]),
        (None, AT_7_5, ["residual"], ["no_quality"]),
        (NO_RESIDUAL, AT_7_5, ["residual"], ["residual_unknown"]),
        ({"n_points": 4, "n_ions": 2}, TWO_IONS, ["ions"], None),
        (WIDER_OWN_REACH, {**AT_7_5, **REACHING}, ["residual", "extrapolated"], []),
    ],
    ids=[
        "two ions both",
        "8.5 then 7.5 ppm",
        "old clears",
        "ions against residual",
        "no quality",
        "residual unknown",
        "unjudged on two ions",
        "extrapolation on the fit's peaks",
    ],
)
def test_an_ok_record_is_weighed_by_todays_bar(
    filestore, old_quality, fit_quality, held, old_issues
):
    """MAS-1197: a fit is held back from replacing an ok record only for an
    issue today's bar does not find in the record too. A record it cannot
    judge keeps the rule from before: any issue but extrapolated holds."""
    write_file(filestore, APPLIED)
    old = {**OK_RECORD, "quality": old_quality}
    issues = calibration_quality_issues(fit_quality, FILENAME)

    found, raised = script.weigh_against_record(issues, fit_quality, old, FILENAME)

    assert [issue["code"] for issue in found] == held
    if old_issues is not None:
        assert [issue["code"] for issue in raised] == old_issues
    assert found == script.issues_against_ok(issues, fit_quality, old, FILENAME)


@pytest.mark.parametrize("status", ["poor", "legacy", "none"])
def test_only_an_ok_record_holds_a_fit_back(filestore, status):
    write_file(filestore, APPLIED)
    old = {
        "poor": {**APPLIED, "status": "poor", "verified": True, "quality": CLEARS},
        "legacy": {**APPLIED, "verified": True, "quality": CLEARS},
        "none": None,
    }[status]
    issues = calibration_quality_issues(AT_8_5, FILENAME)

    assert script.weigh_against_record(issues, AT_8_5, old, FILENAME) == ([], [])


@pytest.mark.parametrize(
    ("old_quality", "fit_quality", "kept"),
    [
        ({**CLEARS, "span": [41.0, 400.0]}, {**CLEARS, **REACHING}, True),
        (TWO_IONS, TWO_IONS, False),
        (AT_8_5, AT_7_5, False),
        (CLEARS, AT_7_5, True),
    ],
    ids=["wider set", "two ions both", "8.5 then 7.5 ppm", "old clears"],
)
@pytest.mark.asyncio
async def test_a_run_and_a_dry_run_judge_a_file_alike(
    async_session_factory, filestore, tmp_path, old_quality, fit_quality, kept
):
    """The candidate as the selection builds it, which holds only the
    record's summary: the dry run reads the whole record at the file's turn,
    as the run does, and weighs the fit against it alike."""
    write_file(filestore, APPLIED)
    old = {**OK_RECORD, "quality": old_quality}
    fit = {**FIT_OK, "quality": fit_quality}
    issues = calibration_quality_issues(fit_quality, FILENAME)
    async with _site(
        async_session_factory, {"ok": old}, filename=lambda *_: FILENAME
    ) as site:
        config = _run_config(tmp_path, instrument=site["instrument"])
        (candidate,) = await script.select_candidates(config)
        assert "span" not in candidate.record["quality"]

        report = script.Report(action=script.DRY_RUN, instrument="TOF H")
        dry = script.DryFit(
            fit={"mode": 0, "par": list(APPLIED["par"])},
            quality=fit_quality,
            issues=issues,
            reason=None,
            attempts=1,
        )
        with (
            patch.object(script, "dry_fit", AsyncMock(return_value=dry)),
            patch.object(script, "_assignment_runs", AsyncMock(return_value=[])),
        ):
            said = await script._dry_one(candidate, _target(), config, report)

    stored = {**fit, "status": "poor" if issues else "ok", "verified": True}
    outcome, ledger, seen = await _run_file(
        tmp_path, candidate, fit, stored, turn=_row(old), issues=None
    )

    assert (said.kind == "would keep its ok record") is kept
    assert (outcome.kind == "kept") is kept
    assert seen["applied"] is not kept
    (entry,) = report.files
    if kept:
        (event,) = _whole(ledger)
        assert event["held_by"] == entry["held_by"]
        assert event["old_issues"] == entry["old_issues"]
        assert event["issues"] == [issue["code"] for issue in issues]


@pytest.mark.asyncio
async def test_a_kept_event_names_what_held_the_fit_back(filestore, tmp_path):
    write_file(filestore, APPLIED)
    old = {**OK_RECORD, "quality": AT_8_5}
    fit = {**FIT_OK, "quality": TWO_IONS}

    outcome, ledger, _ = await _run_file(
        tmp_path, _candidate(old), fit, old, issues=None
    )

    assert outcome.kind == "kept"
    (event,) = _whole(ledger)
    assert (event["issues"], event["held_by"], event["old_issues"]) == (
        ["ions"],
        ["ions"],
        ["residual"],
    )


@pytest.mark.asyncio
async def test_a_dry_run_counts_the_ok_records_todays_bar_flags(filestore, tmp_path):
    """Before an instrument's run, its dry run says how many stored ok records
    no longer hold a fit back, and for what; and how many it cannot judge."""
    write_file(filestore, APPLIED)
    report = script.Report(action=script.DRY_RUN, instrument="TOF H")
    records = [
        {**OK_RECORD, "quality": TWO_IONS},
        {**OK_RECORD, "quality": {**TWO_IONS, "post_fit_mz_error_ppm": 8.5}},
        {**OK_RECORD, "quality": CLEARS},
        {**OK_RECORD, "quality": NO_RESIDUAL},
        {**APPLIED, "status": "poor", "verified": True, "quality": TWO_IONS},
    ]
    for record in records:
        dry = script.DryFit(
            fit={"mode": 0, "par": list(APPLIED["par"])},
            quality=CLEARS,
            issues=[],
            reason=None,
            attempts=1,
        )
        with (
            patch.object(script, "dry_fit", AsyncMock(return_value=dry)),
            patch.object(script, "_assignment_runs", AsyncMock(return_value=[])),
            patch.object(script, "_file_state", AsyncMock(return_value=_row(record))),
        ):
            await script._dry_one(
                _candidate(script.record_summary(record)),
                _target(),
                _run_config(tmp_path),
                report,
            )

    assert [entry.get("old_issues") for entry in report.files] == [
        ["ions"],
        ["residual", "ions"],
        [],
        ["residual_unknown"],
        None,
    ]
    assert report.as_dict()["ok_flagged"] == {
        "files": 2,
        "issues": {"ions": 2, "residual": 1},
        "unjudged": 1,
    }
    lines = _logged(report)
    at = lines.index(
        "  stored ok records today's quality bar flags: 2; a fit with the same "
        "issue replaces one"
    )
    assert lines[at + 1 : at + 4] == [
        "    ions: 2",
        "    residual: 1",
        "  stored ok records whose quality cannot be judged: 1; any issue of a "
        "fit keeps one",
    ]


@pytest.mark.asyncio
async def test_a_file_gone_at_its_turn_is_not_fitted_in_a_dry_run(tmp_path):
    report = script.Report(action=script.DRY_RUN, instrument="TOF H")
    fit = AsyncMock()
    with (
        patch.object(script, "dry_fit", fit),
        patch.object(script, "_file_state", AsyncMock(return_value=None)),
    ):
        result = await script._dry_one(
            _candidate(script.record_summary(OK_RECORD)),
            _target(),
            _run_config(tmp_path),
            report,
        )

    assert result.kind == report.files[0]["outcome"] == "gone"
    fit.assert_not_awaited()


def test_a_report_with_no_ok_record_flagged_says_nothing_of_them():
    lines = _logged(script.Report(action=script.DRY_RUN, instrument="x"))
    assert not any("stored ok records" in line for line in lines)


@pytest.mark.parametrize(
    ("old", "dry", "outcome"),
    [
        (OK_RECORD, _dry(issues=("residual",)), "would keep its ok record"),
        (OK_RECORD, _dry(), "would apply ok"),
        ({**CONVERTER, "status": "unfitted"}, _dry(issues=("residual",)), None),
        (OK_RECORD, _dry(fit=False), "would fail"),
        (
            OK_ON_SET,
            _dry(issues=("extrapolated",), quality=REACHING),
            "would apply poor",
        ),
        (
            OK_WIDER,
            _dry(issues=("extrapolated",), quality=REACHING),
            "would keep its ok record",
        ),
    ],
    ids=["keep", "apply ok", "apply poor", "fail", "alike", "extrapolated"],
)
@pytest.mark.asyncio
async def test_what_a_dry_run_says_of_a_file(filestore, tmp_path, old, dry, outcome):
    outcome = outcome or "would apply poor"
    write_file(filestore, APPLIED)
    report = script.Report(action=script.DRY_RUN, instrument="TOF H")
    with (
        patch.object(script, "dry_fit", AsyncMock(return_value=dry)),
        patch.object(script, "_assignment_runs", AsyncMock(return_value=["r1", "r2"])),
        patch.object(script, "_file_state", AsyncMock(return_value=_row(old))),
    ):
        result = await script._dry_one(
            _candidate(script.record_summary(old)),
            _target(),
            _run_config(tmp_path),
            report,
        )

    (entry,) = report.files
    assert result.kind == entry["outcome"] == outcome
    applies = outcome.startswith("would apply")
    # Only a fit it would apply moves the axis, and meets the assignment runs
    assert bool(entry.get("bands")) == applies
    assert bool(report.bands) == applies
    assert report.assignment_runs == (2 if applies else 0)
    # What the dry run judges the batches waiting on a recalibration by
    assert report.would_refit == ({"f1": "m1"} if applies else {})
    if outcome == "would keep its ok record":
        assert entry["issues"] == [issue["code"] for issue in dry.issues]
        assert entry["held_by"] == entry["issues"]
    if outcome == "would fail":
        assert entry["reason"] == "no calibrants"
    else:
        assert entry["new"] == dry.fit and entry["attempts"] == 2


@pytest.mark.asyncio
async def test_a_file_a_dry_run_cannot_read_is_an_error(tmp_path):
    report = script.Report(action=script.DRY_RUN, instrument="TOF H")
    with (
        patch.object(script, "dry_fit", AsyncMock(side_effect=OSError("gone"))),
        patch.object(script, "_file_state", AsyncMock(return_value=_row(None))),
    ):
        result = await script._dry_one(
            _candidate(), _target(), _run_config(tmp_path), report
        )

    assert result.kind == "error"
    assert report.files[0]["error"] == "OSError"


# --- Pacing ---


@pytest.mark.asyncio
async def test_the_backlog_guard_holds_while_the_ingest_is_busy(tmp_path):
    ledger = script.Ledger(str(tmp_path), writable=True)
    sleep = AsyncMock()
    counts = AsyncMock(side_effect=[25, 21, 20])
    with patch.object(script, "fresh_in_progress", counts):
        held = await script.hold_for_backlog(_run_config(tmp_path), ledger, sleep=sleep)

    assert held is True
    assert sleep.await_count == 2


@pytest.mark.asyncio
async def test_a_stop_ends_a_hold(tmp_path):
    ledger = script.Ledger(str(tmp_path), writable=True)
    (tmp_path / script.STOP_FILE).touch()
    with patch.object(script, "fresh_in_progress", AsyncMock(return_value=99)):
        held = await script.hold_for_backlog(
            _run_config(tmp_path), ledger, sleep=AsyncMock()
        )
    assert held is False


# --- Matching what was applied ---


@pytest.mark.asyncio
async def test_settling_matches_the_files_and_rematches_the_batches(tmp_path):
    ledger = _ledger(
        tmp_path,
        {"event": "apply", "sample_file_id": "ok", "batches": ["b1", "b2"]},
        {"event": "applied", "sample_file_id": "ok"},
        {"event": "apply", "sample_file_id": "below", "batches": ["b2"]},
        {"event": "applied", "sample_file_id": "below"},
    )
    records = {
        "ok": {"status": "ok", "verified": True},
        "below": {"status": "poor", "verified": False},
    }
    at_rematch = [["b1"], []]
    match = AsyncMock()
    rematch = AsyncMock(return_value={"status": "success"})
    with (
        patch.object(
            script,
            "_file_state",
            AsyncMock(
                side_effect=lambda i: SimpleNamespace(
                    mz_calibration=records[i], **NO_STATUS
                )
            ),
        ),
        patch.object(
            script,
            "_acquisition_samples",
            AsyncMock(side_effect=lambda i: [f"{i}-s1", f"{i}-s2"]),
        ),
        patch.object(
            script,
            "_batches_at_rematch",
            AsyncMock(side_effect=lambda ids: at_rematch.pop(0)),
        ),
        patch.object(script, "match_compute_sample", match),
        patch.object(script, "rematch_batch", rematch),
        patch.object(script, "fresh_in_progress", AsyncMock(return_value=0)),
    ):
        result = await script.settle(_run_config(tmp_path), ledger)

    # The unverified file's samples are left unmatched, as ingest leaves them
    assert [c.kwargs["sample_item_id"] for c in match.await_args_list] == [
        "ok-s1",
        "ok-s2",
    ]
    assert all(c.kwargs["process_id"] for c in match.await_args_list)
    rematch.assert_awaited_once()
    assert rematch.await_args.kwargs["sample_batch_id"] == "b1"
    assert rematch.await_args.kwargs["full_remove"] is False
    assert rematch.await_args.kwargs["process_id"]
    assert result["left_at_rematch"] == []
    assert result["files"] == 2 and result["samples"] == 2
    assert ledger.unmatched() == []
    matched = [e for e in _whole(ledger) if e["event"] == "matched"]
    assert matched[1]["unverified"] is True


@pytest.mark.asyncio
async def test_settling_realigns_the_acquisition_batches_before_matching(tmp_path):
    """A batch whose collections changed is set to ``rematch``, recorded, and
    rematched with the batches the applies touched; one that did not change
    is left alone."""
    ledger = _ledger(
        tmp_path,
        {"event": "apply", "sample_file_id": "f", "batches": ["b1"]},
        {"event": "applied", "sample_file_id": "f"},
    )
    calls = []
    status = AsyncMock(side_effect=lambda **kw: calls.append(("status", kw)))
    with (
        patch.object(
            script,
            "_file_state",
            AsyncMock(
                return_value=SimpleNamespace(
                    mz_calibration={"status": "ok", "verified": True}, **NO_STATUS
                )
            ),
        ),
        patch.object(
            script, "_acquisition_batches", AsyncMock(return_value=["a1", "a2"])
        ),
        patch.object(
            script,
            "bring_batch_collections_current",
            AsyncMock(side_effect=lambda b: calls.append(("align", b)) or b == "a1"),
        ),
        patch.object(script, "update_sample_batch_status", status),
        patch.object(script, "_acquisition_samples", AsyncMock(return_value=["s1"])),
        patch.object(
            script,
            "match_compute_sample",
            AsyncMock(
                side_effect=lambda **kw: calls.append(("match", kw["sample_item_id"]))
            ),
        ),
        patch.object(
            script,
            "_batches_at_rematch",
            AsyncMock(side_effect=lambda ids: sorted(ids)),
        ),
        patch.object(
            script, "rematch_batch", AsyncMock(return_value={"status": "success"})
        ) as rematch,
        patch.object(script, "fresh_in_progress", AsyncMock(return_value=0)),
    ):
        await script.settle(_run_config(tmp_path), ledger)

    # Aligned, then flagged, before the file's samples are matched
    assert [c[0] for c in calls] == ["align", "align", "status", "match"]
    assert calls[2][1] == {
        "sample_batch_ids": ["a1"],
        "status": "rematch",
        "independent_transaction": True,
        "never_lower": True,
    }
    realigned = [e for e in _whole(ledger) if e["event"] == "realigned"]
    assert realigned == [{**realigned[0], "batches": ["a1"], "failed": {}}]
    assert realigned[0]["sample_file_id"] == "f"
    assert sorted(c.kwargs["sample_batch_id"] for c in rematch.await_args_list) == [
        "a1",
        "b1",
    ]


@pytest.mark.asyncio
async def test_a_batch_that_cannot_be_realigned_is_recorded_and_the_file_matched(
    tmp_path,
):
    ledger = _ledger(tmp_path, {"event": "applied", "sample_file_id": "f"})
    with (
        patch.object(
            script,
            "_file_state",
            AsyncMock(
                return_value=SimpleNamespace(
                    mz_calibration={"status": "ok", "verified": True}, **NO_STATUS
                )
            ),
        ),
        patch.object(script, "_acquisition_batches", AsyncMock(return_value=["a1"])),
        patch.object(
            script,
            "bring_batch_collections_current",
            AsyncMock(side_effect=RuntimeError("locked")),
        ),
        patch.object(script, "update_sample_batch_status", AsyncMock()) as status,
        patch.object(script, "_acquisition_samples", AsyncMock(return_value=["s1"])),
        patch.object(script, "match_compute_sample", AsyncMock()) as match,
        patch.object(script, "_batches_at_rematch", AsyncMock(return_value=[])),
        patch.object(script, "fresh_in_progress", AsyncMock(return_value=0)),
    ):
        await script.settle(_run_config(tmp_path), ledger)

    status.assert_not_awaited()
    match.assert_awaited_once()
    realigned = [e for e in _whole(ledger) if e["event"] == "realigned"]
    assert realigned[0]["batches"] == []
    assert realigned[0]["failed"] == {"a1": "RuntimeError: locked"}


@pytest.mark.asyncio
async def test_settling_counts_each_kind_of_failure_apart(tmp_path):
    """A sample match that raises, a realignment that raises, and rematches
    that raise or end other than ready each show in their own count; only
    the rematches that ended ready count as rematched."""
    ledger = _ledger(
        tmp_path,
        {"event": "apply", "sample_file_id": "f", "batches": ["r1", "r2", "r3"]},
        {"event": "applied", "sample_file_id": "f"},
    )
    rematched = {
        "a2": {"status": "success"},
        "r1": RuntimeError("deadlock"),
        "r2": {"status": "partial"},
        "r3": {"status": "skipped"},
    }

    async def rematch(**kw):
        outcome = rematched[kw["sample_batch_id"]]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    async def match(**kw):
        if kw["sample_item_id"] == "s1":
            raise ValueError("no peaks")

    warnings = []
    with (
        patch.object(
            script,
            "_file_state",
            AsyncMock(
                return_value=SimpleNamespace(
                    mz_calibration={"status": "ok", "verified": True}, **NO_STATUS
                )
            ),
        ),
        patch.object(
            script, "_acquisition_batches", AsyncMock(return_value=["a1", "a2"])
        ),
        patch.object(
            script,
            "bring_batch_collections_current",
            AsyncMock(
                side_effect=lambda b: (
                    (_ for _ in ()).throw(KeyError("mode")) if b == "a1" else True
                )
            ),
        ),
        patch.object(script, "update_sample_batch_status", AsyncMock()),
        patch.object(
            script, "_acquisition_samples", AsyncMock(return_value=["s1", "s2"])
        ),
        patch.object(script, "match_compute_sample", match),
        patch.object(
            script,
            "_batches_at_rematch",
            AsyncMock(side_effect=lambda ids: sorted(ids)),
        ),
        patch.object(script, "rematch_batch", rematch),
        patch.object(script, "fresh_in_progress", AsyncMock(return_value=0)),
        patch.object(script.runtime.logger, "warning", warnings.append),
    ):
        result = await script.settle(_run_config(tmp_path), ledger)

    assert result["samples"] == 1 and result["failed"] == 1
    assert result["realign_failed"] == 1
    assert result["batches"] == 2  # a2 success, r3 skipped
    assert result["rematch_failed"] == 2  # r1 raised, r2 partial
    # One warning, naming the batch and the error's type
    assert len(warnings) == 1
    assert "a1" in warnings[0] and "KeyError" in warnings[0]
    statuses = {
        e["sample_batch_id"]: e["status"]
        for e in _whole(ledger)
        if e["event"] == "rematched"
    }
    assert statuses == {
        "a2": "success",
        "r1": "raised RuntimeError",
        "r2": "partial",
        "r3": "skipped",
    }


@pytest.mark.asyncio
async def test_a_clean_settle_reports_no_failures(tmp_path):
    ledger = _ledger(tmp_path, {"event": "applied", "sample_file_id": "f"})
    with (
        patch.object(
            script,
            "_file_state",
            AsyncMock(
                return_value=SimpleNamespace(
                    mz_calibration={"status": "ok", "verified": True}, **NO_STATUS
                )
            ),
        ),
        patch.object(script, "_acquisition_batches", AsyncMock(return_value=[])),
        patch.object(script, "_acquisition_samples", AsyncMock(return_value=["s1"])),
        patch.object(script, "match_compute_sample", AsyncMock()),
        patch.object(script, "_batches_at_rematch", AsyncMock(return_value=[])),
        patch.object(script, "fresh_in_progress", AsyncMock(return_value=0)),
    ):
        result = await script.settle(_run_config(tmp_path), ledger)

    assert result == {
        "failed": 0,
        "realign_failed": 0,
        "rematch_failed": 0,
        "files": 1,
        "samples": 1,
        "left_at_rematch": [],
        # Present when no batch waited on a recalibration, so the JSON says so
        "recalibrations_satisfied": 0,
        "left_at_recalibrate": [],
    }


def test_a_runs_settles_sum_their_failures():
    first = {
        "files": 2,
        "samples": 3,
        "batches": 1,
        "failed": 1,
        "realign_failed": 0,
        "rematch_failed": 2,
        "left_at_rematch": ["b1"],
    }
    second = {
        "files": 1,
        "samples": 1,
        "batches": 0,
        "failed": 0,
        "realign_failed": 1,
        "rematch_failed": 1,
        "left_at_rematch": [],
    }
    merged = script._merge_settle(script._merge_settle(None, first), second)
    assert merged == {
        "files": 3,
        "samples": 4,
        "batches": 1,
        "failed": 1,
        "realign_failed": 1,
        "rematch_failed": 3,
        "left_at_rematch": [],
    }
    report = script.Report(action="apply", instrument="x", settle=merged)
    assert report.as_dict()["settle"]["rematch_failed"] == 3


def _logged(report) -> list[str]:
    lines = []
    with patch.object(script.runtime.logger, "info", lines.append):
        script.log_report(report)
    return lines


_CLEAN_SETTLE = {
    "files": 2,
    "samples": 5,
    "batches": 1,
    "failed": 0,
    "realign_failed": 0,
    "rematch_failed": 0,
    "left_at_rematch": [],
}


def test_a_clean_runs_summary_reads_as_before():
    lines = _logged(
        script.Report(action=script.ROLLBACK, instrument="x", settle=_CLEAN_SETTLE)
    )
    assert lines[-2:] == [
        "  Matched 5 acquisition sample(s) of 2 file(s); rematched 1 batch(es); "
        "0 touched batch(es) still at rematch",
        "=" * 80,
    ]


def test_the_summary_prints_each_failure_count_that_is_not_zero():
    settle = {
        **_CLEAN_SETTLE,
        "failed": 2,
        "rematch_failed": 1,
        "left_at_rematch": ["b1"],
    }
    lines = _logged(
        script.Report(action=script.ROLLBACK, instrument="x", settle=settle)
    )
    at = lines.index(
        "  Matched 5 acquisition sample(s) of 2 file(s); rematched 1 batch(es); "
        "1 touched batch(es) still at rematch: b1"
    )
    assert lines[at + 1 :] == [
        "    acquisition sample(s) whose match raised: 2",
        "    batch rematch(es) that raised or did not succeed: 1",
        "    The ledger names them: under failed in its matched and realigned "
        "events, and by the status of its rematched events",
        "=" * 80,
    ]
    realign = _logged(
        script.Report(
            action=script.ROLLBACK,
            instrument="x",
            settle={**_CLEAN_SETTLE, "realign_failed": 3},
        )
    )
    assert (
        "    acquisition batch(es) not given their modes' current collections: 3"
        in realign
    )


@pytest_asyncio.fixture
async def swapped_mode(async_session_factory):
    """An acquisition batch made under a mode's first version, with that
    version's calibration collection, and a second version since that names
    another one. The file's sample is under the second version, where the
    apply moved it."""
    ids = {
        key: gen_test_id()
        for key in (
            "workspace",
            "dataset",
            "batch",
            "old",
            "new",
            "v1",
            "v2",
            "file",
            "item",
        )
    }
    async with async_session_factory() as session:
        session.add_all(
            [
                Workspace(
                    workspace_id=ids["workspace"],
                    workspace_name=f"recal {ids['workspace']}",
                    workspace_status="active",
                ),
                *(
                    TargetCollection(
                        target_collection_id=ids[key],
                        target_collection_name=f"recal {key} {ids[key]}",
                        target_collection_type="CALIBRATION",
                    )
                    for key in ("old", "new")
                ),
            ]
        )
        await session.flush()
        session.add(
            Dataset(
                dataset_id=ids["dataset"],
                workspace_id=ids["workspace"],
                dataset_name="recal",
                dataset_type="ACQUISITION",
            )
        )
        session.add(
            IonizationMode(
                ionization_mode_id=ids["v1"],
                ionization_mode_name=f"Nitrate {ids['v1']}",
                ionization_mode_polarity="-",
                ionization_mechanism_ids=[],
                calibration_collection_id=ids["old"],
                version=1,
                is_active=False,
            )
        )
        await session.flush()
        session.add(
            IonizationMode(
                ionization_mode_id=ids["v2"],
                ionization_mode_name=f"Nitrate {ids['v1']}",
                ionization_mode_polarity="-",
                ionization_mechanism_ids=[],
                calibration_collection_id=ids["new"],
                version=2,
                is_active=True,
                supersedes_id=ids["v1"],
            )
        )
        session.add(
            SampleBatch(
                sample_batch_id=ids["batch"],
                dataset_id=ids["dataset"],
                sample_batch_name="recal",
                sample_batch_type="ACQUISITION",
                status="ready",
                polarity="-",
            )
        )
        session.add(
            SampleFile(
                sample_file_id=ids["file"],
                filename=f"RecalTof_2026.10.01_12h00m00s_{ids['file']}",
                instrument="RecalTof",
                instrument_type="tof",
                datetime=datetime(2026, 10, 1, 12),
                datetime_utc=datetime(2026, 10, 1, 12, tzinfo=UTC),
                length=1.0,
                range=[10.0, 500.0],
                polarity="-",
            )
        )
        await session.flush()
        session.add_all(
            [
                TargetCollectionInSampleBatch(
                    sample_batch_id=ids["batch"], target_collection_id=ids["old"]
                ),
                SampleItem(
                    sample_item_id=ids["item"],
                    sample_batch_id=ids["batch"],
                    sample_file_id=ids["file"],
                    sample_item_name="recal",
                    sample_item_type="ACQUISITION",
                    ionization_mode_id=ids["v2"],
                ),
            ]
        )
        await session.commit()

    yield ids

    async with async_session_factory() as session:
        await session.execute(
            delete(SampleItem).where(SampleItem.sample_batch_id == ids["batch"])
        )
        await session.execute(
            delete(TargetCollectionInSampleBatch).where(
                TargetCollectionInSampleBatch.sample_batch_id == ids["batch"]
            )
        )
        await session.execute(
            delete(SampleFile).where(SampleFile.sample_file_id == ids["file"])
        )
        await session.execute(
            delete(SampleBatch).where(SampleBatch.sample_batch_id == ids["batch"])
        )
        await session.execute(
            delete(IonizationMode).where(IonizationMode.ionization_mode_id == ids["v2"])
        )
        await session.execute(
            delete(IonizationMode).where(IonizationMode.ionization_mode_id == ids["v1"])
        )
        await session.execute(
            delete(Dataset).where(Dataset.dataset_id == ids["dataset"])
        )
        await session.execute(
            delete(TargetCollection).where(
                TargetCollection.target_collection_id.in_([ids["old"], ids["new"]])
            )
        )
        await session.execute(
            delete(Workspace).where(Workspace.workspace_id == ids["workspace"])
        )
        await session.commit()


async def _batch_collections(session_factory, sample_batch_id) -> set[str]:
    async with session_factory() as session:
        return set(
            (
                await session.execute(
                    select(TargetCollectionInSampleBatch.target_collection_id).where(
                        TargetCollectionInSampleBatch.sample_batch_id == sample_batch_id
                    )
                )
            )
            .scalars()
            .all()
        )


@pytest.mark.asyncio
async def test_a_file_is_matched_against_its_modes_current_collections(
    swapped_mode, async_session_factory, tmp_path
):
    """The batch's old collection is swapped for the current version's before
    the file's sample is matched, and the batch waits for and gets a rematch
    for its other samples, as ingest does when it files into it."""
    ids = swapped_mode
    ledger = _ledger(tmp_path, {"event": "applied", "sample_file_id": ids["file"]})
    seen = {}

    async def match(**kwargs):
        seen[kwargs["sample_item_id"]] = await _batch_collections(
            async_session_factory, ids["batch"]
        )

    with (
        patch.object(
            script,
            "_file_state",
            AsyncMock(
                return_value=SimpleNamespace(
                    mz_calibration={"status": "ok", "verified": True}, **NO_STATUS
                )
            ),
        ),
        patch.object(script, "match_compute_sample", AsyncMock(side_effect=match)),
        patch.object(
            script, "rematch_batch", AsyncMock(return_value={"status": "success"})
        ) as rematch,
        patch.object(script, "fresh_in_progress", AsyncMock(return_value=0)),
    ):
        await script.settle(_run_config(tmp_path), ledger)

    assert seen == {ids["item"]: {ids["new"]}}
    assert rematch.await_args.kwargs["sample_batch_id"] == ids["batch"]
    async with async_session_factory() as session:
        batch = await session.get(SampleBatch, ids["batch"])
        assert batch.status == "rematch"
    assert ledger.touched_batches() == {ids["batch"]}


@pytest.mark.asyncio
async def test_a_batch_already_current_is_neither_flagged_nor_rematched(
    swapped_mode, async_session_factory, tmp_path
):
    ids = swapped_mode
    async with async_session_factory() as session:
        await session.execute(
            delete(TargetCollectionInSampleBatch).where(
                TargetCollectionInSampleBatch.sample_batch_id == ids["batch"]
            )
        )
        session.add(
            TargetCollectionInSampleBatch(
                sample_batch_id=ids["batch"], target_collection_id=ids["new"]
            )
        )
        await session.commit()
    ledger = _ledger(tmp_path, {"event": "applied", "sample_file_id": ids["file"]})
    with (
        patch.object(
            script,
            "_file_state",
            AsyncMock(
                return_value=SimpleNamespace(
                    mz_calibration={"status": "ok", "verified": True}, **NO_STATUS
                )
            ),
        ),
        patch.object(script, "match_compute_sample", AsyncMock()) as match,
        patch.object(script, "rematch_batch", AsyncMock()) as rematch,
        patch.object(script, "fresh_in_progress", AsyncMock(return_value=0)),
    ):
        await script.settle(_run_config(tmp_path), ledger)

    match.assert_awaited_once()
    rematch.assert_not_awaited()
    async with async_session_factory() as session:
        assert (await session.get(SampleBatch, ids["batch"])).status == "ready"
    assert not [e for e in _whole(ledger) if e["event"] == "realigned"]


@pytest.mark.asyncio
async def test_a_batch_still_at_rematch_is_reported(tmp_path):
    ledger = _ledger(
        tmp_path, {"event": "rollback", "sample_file_id": "x", "batches": ["b1"]}
    )
    with (
        patch.object(script, "_file_state", AsyncMock(return_value=None)),
        patch.object(script, "_batches_at_rematch", AsyncMock(return_value=["b1"])),
        patch.object(
            script, "rematch_batch", AsyncMock(return_value={"status": "locked"})
        ),
        patch.object(script, "fresh_in_progress", AsyncMock(return_value=0)),
    ):
        result = await script.settle(_run_config(tmp_path), ledger)

    assert result["left_at_rematch"] == ["b1"]
    assert _whole(ledger)[-1] == {**_whole(ledger)[-1], "status": "locked"}


# --- Rollback ---


class _Row(SimpleNamespace):
    """A sample file's row, as the controllers fetch and save it."""

    def to_dict(self):
        return {
            "filename": self.filename,
            "instrument": "TOF H",
            "datetime": datetime(2026, 10, 20, 12),
            "datetime_utc": datetime(2026, 10, 20, 12, tzinfo=UTC),
            "length": 60.0,
            "range": self.range,
            "mz_calibration": self.mz_calibration,
        }


def _write_status(row, status, detail, updated) -> bool:
    """A processing status written to the row, as the database takes it."""
    row.processing_status, row.processing_detail = status, detail
    row.processing_updated_utc = updated
    return True


def _controllers(row, batches):
    """The controllers a rollback and a put-back call, answered: the file's
    row, its samples s1 and s2, and its batches as ``(id, type, status)``;
    and the writers of its processing status, which write to the row."""
    affected = SimpleNamespace(
        affected_samples=[SimpleNamespace(sample_item_id=i) for i in ("s1", "s2")],
        affected_sample_batches=[
            SimpleNamespace(sample_batch_id=i, sample_batch_type=kind, status=status)
            for i, kind, status in batches
        ],
    )
    mocks = {
        "fetch_sample_file": AsyncMock(return_value=row),
        "_file_state": AsyncMock(return_value=row),
        "fetch_affected_sample_data": AsyncMock(return_value=affected),
        "update_sample_batch_status": AsyncMock(),
        "update_sample_file": AsyncMock(),
        "match_remove_sample": AsyncMock(),
        "record_processing_status": AsyncMock(
            side_effect=lambda i, status, detail: _write_status(
                row, status.value, detail, datetime.now(UTC)
            )
        ),
        "restore_processing_status": AsyncMock(
            side_effect=lambda i, status, detail, updated: _write_status(
                row, status, detail, updated
            )
        ),
    }
    stack = ExitStack()
    for name, mock in mocks.items():
        stack.enter_context(patch.object(script, name, mock))
    return stack, mocks


def _statuses(mocks) -> list[tuple]:
    return [
        (
            call.kwargs["status"],
            call.kwargs["sample_batch_ids"],
            call.kwargs.get("never_lower", False),
        )
        for call in mocks["update_sample_batch_status"].await_args_list
    ]


def _saved(mocks):
    (call,) = mocks["update_sample_file"].await_args_list
    return call.args[1]


def _removed(mocks) -> list[tuple]:
    return [
        (call.kwargs["sample_item_id"], call.kwargs["full_remove"])
        for call in mocks["match_remove_sample"].await_args_list
    ]


#: The record the converter left, and the fit a run applied over it
OLD = {**CONVERTER, "status": "unfitted"}
NEW_FIT = {"mode": 0, "par": [10850.0 * (1 + 2e-5), -18500.0 - CUT]}


async def _apply_event(
    filestore, ledger, converter=True, record=None, processing=None, **update
) -> tuple[dict, dict]:
    """The ledger's apply event for a file, as a run writes it, then the
    apply's writes to the file's axes and ``.props``.

    :param converter: A file on the converter's record, whose peaks the
        ledger keeps; else one on an applied fit, which keeps nothing
    :param record: The database record before, if not the file's own
    :param processing: The processing status before, as a run records it;
        None for an event of a runner that recorded none
    :return: The event, and every axis and the ``.props`` of the file before
    """
    if converter:
        write_file(filestore, CONVERTER, offset=CUT, peaks_on_axis=True)
    else:
        write_file(filestore, APPLIED)
    original = everything(filestore)
    props = script._props_before(FILENAME)
    plan, kept = script.restore_plan(FILENAME, props["mz_calibration"])
    if kept:
        plan["snapshot"] = script._snapshot_path(ledger, "f1")
        script.write_snapshot(ledger.directory, plan["snapshot"], kept)
    assert bool(kept) == converter
    if record is None:
        record = OLD if converter else {**APPLIED, "status": "ok", "verified": True}
    before = {"record": record, "range": [10.0, 300.0], "props": props}
    if processing is not None:
        before["processing"] = processing
    event = ledger.write(
        {
            "event": "apply",
            "sample_file_id": "f1",
            "batch": 3,
            "mode_id": "m1",
            "target": TARGET,
            "before": before,
            "restore": plan,
            "new": script._compact({**NEW_FIT, "status": "ok"}),
            "batches": ["b1", "b2"],
            "recalibrate": [],
            **update,
        }
    )
    await TofCalibrationHandler(FILENAME).apply({**NEW_FIT, "quality": {}})
    return event, original


@pytest.mark.parametrize("converter", [True, False], ids=["converter", "applied"])
@pytest.mark.asyncio
async def test_a_rollback_writes_back_the_record_and_rebuilds_the_matches(
    filestore, tmp_path, converter
):
    ledger = script.Ledger(str(tmp_path / "ledger"), writable=True)
    event, original = await _apply_event(filestore, ledger, converter=converter)
    row = _Row(
        sample_file_id="f1",
        filename=FILENAME,
        mz_calibration={**NEW_FIT, "status": "ok", "verified": True},
        range=[10.1, 300.2],
    )
    stack, mocks = _controllers(
        row,
        [
            ("a1", "ACQUISITION", "ready"),
            ("b1", "ANALYSIS", "ready"),
            ("b2", "ANALYSIS", "recalibrate"),
        ],
    )
    with stack:
        outcome = await script.rollback_file(event, ledger)

    assert outcome.kind == "rolled_back"
    assert_same(original, everything(filestore))
    saved = _saved(mocks)
    assert saved.mz_calibration == event["before"]["record"]
    assert saved.range == [10.0, 300.0]
    # Every sample loses the matches made on the axis taken back
    assert _removed(mocks) == [("s1", True), ("s2", True)]
    # Held while it writes; a pending recalibration kept; never lowered
    assert _statuses(mocks) == [
        ("processing", ["b1", "b2"], False),
        ("recalibrate", ["b2"], False),
        ("rematch", ["b1", "b2"], True),
    ]
    rollback = _whole(ledger)[-1]
    assert rollback["event"] == "rollback"
    assert (rollback["apply_seq"], rollback["of_batch"]) == (event["seq"], 3)
    assert rollback["batches"] == ["b1", "b2"]
    assert [e["sample_file_id"] for e in ledger.unmatched()] == ["f1"]


@pytest.mark.asyncio
async def test_a_rollback_that_cannot_give_the_axes_back_touches_nothing(
    filestore, tmp_path
):
    ledger = script.Ledger(str(tmp_path / "ledger"), writable=True)
    event, _ = await _apply_event(filestore, ledger)
    row = _Row(
        sample_file_id="f1",
        filename=FILENAME,
        mz_calibration={**NEW_FIT, "status": "ok"},
        range=[10.1, 300.2],
    )
    stack, mocks = _controllers(row, [("b1", "ANALYSIS", "ready")])
    with (
        stack,
        patch.object(
            script, "restore_axes", side_effect=script.CannotRestore("no axis")
        ),
    ):
        outcome = await script.rollback_file(event, ledger)

    assert outcome.kind == "refused"
    assert _whole(ledger)[-1]["event"] == "rollback_refused"
    assert _whole(ledger)[-1]["reason"] == "no axis"
    assert mocks["update_sample_batch_status"].await_count == 0
    assert mocks["update_sample_file"].await_count == 0


@pytest.mark.asyncio
async def test_a_record_changed_since_the_apply_is_not_rolled_back(tmp_path):
    ledger = _ledger(
        tmp_path,
        {
            "event": "apply",
            "sample_file_id": "f1",
            "before": {"record": {"mode": 0, "par": [5, 6]}},
            "new": {"mode": 0, "par": [1, 2]},
        },
    )
    changed = SimpleNamespace(
        filename=FILENAME, mz_calibration={"mode": 0, "par": [3, 4]}
    )
    with patch.object(script, "fetch_sample_file", AsyncMock(return_value=changed)):
        outcome = await script.rollback_file(_whole(ledger)[0], ledger)

    assert outcome.kind == "refused"
    assert _whole(ledger)[-1]["event"] == "rollback_refused"


def _applied_file(ledger, event):
    """The file's row after the apply the event records, and the ledger's
    ``applied`` for it."""
    ledger.write(
        {
            "event": "applied",
            "sample_file_id": "f1",
            "apply_seq": event["seq"],
            "mode_id": "m1",
            "target": TARGET,
        }
    )
    return _Row(
        sample_file_id="f1",
        filename=FILENAME,
        mz_calibration={**NEW_FIT, "status": "ok", "verified": True},
        range=[10.1, 300.2],
        **NO_STATUS,
    )


#: An analysis batch, and one that waits on a recalibration
_BATCHES = [("b1", "ANALYSIS", "ready"), ("b2", "ANALYSIS", "recalibrate")]
#: How a rollback leaves them: held, then the pending one kept
_HELD_AND_LET_GO = [
    ("processing", ["b1", "b2"], False),
    ("recalibrate", ["b2"], False),
    ("rematch", ["b1", "b2"], True),
]


@pytest.mark.parametrize("fails", ["axes", "record"])
@pytest.mark.asyncio
async def test_a_rollback_that_fails_writing_back_lets_the_batches_go(
    filestore, tmp_path, fails
):
    ledger = script.Ledger(str(tmp_path / "ledger"), writable=True)
    event, _ = await _apply_event(filestore, ledger)
    stack, mocks = _controllers(_applied_file(ledger, event), _BATCHES)
    with (
        stack,
        patch.object(
            script.RestoreHandler,
            "apply",
            AsyncMock(side_effect=OSError("disk full") if fails == "axes" else None),
        ),
    ):
        if fails == "record":
            mocks["update_sample_file"].side_effect = OSError("connection lost")
        with pytest.raises(OSError):
            await script.rollback_file(event, ledger)

    assert _statuses(mocks) == _HELD_AND_LET_GO
    assert _removed(mocks) == []
    assert _whole(ledger)[-1]["event"] == "applied"


@pytest.mark.asyncio
async def test_a_rollback_cut_off_after_its_record_is_finished_by_the_next(
    filestore, tmp_path
):
    """The first rollback wrote the old record back, then failed removing the
    matches: the same rollback again finishes it."""
    ledger = script.Ledger(str(tmp_path / "ledger"), writable=True)
    event, original = await _apply_event(filestore, ledger)
    row = _applied_file(ledger, event)
    stack, mocks = _controllers(row, _BATCHES)
    with stack:
        mocks["match_remove_sample"].side_effect = [None, OSError("connection lost")]
        with pytest.raises(OSError):
            await script.rollback_file(event, ledger)
        # The database holds the old record; the ledger still says applied
        assert row.mz_calibration == event["before"]["record"]
        assert script.rollback_events(ledger, ("file:f1",)) == [event]

        mocks["match_remove_sample"].side_effect = None
        outcome = await script.rollback_file(event, ledger)

    assert outcome.kind == "rolled_back"
    assert_same(original, everything(filestore))
    assert row.mz_calibration == event["before"]["record"]
    assert _removed(mocks) == [("s1", True), ("s2", True)] * 2
    assert _statuses(mocks) == _HELD_AND_LET_GO * 2
    assert _whole(ledger)[-1]["event"] == "rollback"
    assert [e["sample_file_id"] for e in ledger.unmatched()] == ["f1"]
    assert script.rollback_events(ledger, ("file:f1",)) == []


# --- An apply a run left open ---


@pytest.mark.asyncio
async def test_an_apply_that_landed_before_the_run_was_cut_off_is_finished(
    filestore, tmp_path
):
    ledger = script.Ledger(str(tmp_path / "ledger"), writable=True)
    event, _ = await _apply_event(filestore, ledger, recalibrate=["b2"])
    row = _Row(
        sample_file_id="f1",
        filename=FILENAME,
        mz_calibration={**NEW_FIT, "status": "ok", "verified": True},
        range=[10.1, 300.2],
    )
    # Cut off during the match removal: its batches still at processing
    stack, mocks = _controllers(
        row,
        [
            ("a1", "ACQUISITION", "ready"),
            ("b1", "ANALYSIS", "processing"),
            ("b2", "ANALYSIS", "processing"),
        ],
    )
    with stack:
        closed = await script.close_open_apply(event, ledger)

    assert closed == "applied"
    applied = _whole(ledger)[-1]
    assert applied["event"] == "applied" and applied["reconciled"] is True
    assert (applied["apply_seq"], applied["status"]) == (event["seq"], "ok")
    # What the apply left undone after its record is done
    assert _removed(mocks) == [("s1", True), ("s2", True)]
    assert _statuses(mocks) == [
        ("recalibrate", ["b2"], False),
        ("rematch", ["b1", "b2"], True),
    ]
    assert mocks["update_sample_file"].await_count == 0
    # Matched by the next settle, undone by a rollback, settled for the run
    assert ledger.open_apply("f1") is None
    assert [e["sample_file_id"] for e in ledger.unmatched()] == ["f1"]
    assert script.rollback_events(ledger, ("file:f1",)) == [event]
    assert ledger.settled({"m1": TARGET}.get) == {"f1"}


@pytest.mark.asyncio
async def test_an_apply_that_did_not_land_is_put_back_and_offered_again(
    filestore, tmp_path
):
    ledger = script.Ledger(str(tmp_path / "ledger"), writable=True)
    event, original = await _apply_event(filestore, ledger, recalibrate=["b2"])
    # The node's failure marker over the converter's record, which keeps
    # its parameters
    marker = {**CONVERTER, "status": "failed", "verified": False, "error": "x"}
    row = _Row(
        sample_file_id="f1", filename=FILENAME, mz_calibration=marker, range=[1, 2]
    )
    # Both held at processing by the apply; b2 waited on a recalibration
    stack, mocks = _controllers(
        row, [("b1", "ANALYSIS", "processing"), ("b2", "ANALYSIS", "processing")]
    )
    with stack:
        closed = await script.close_open_apply(event, ledger)

    assert closed == "restored"
    assert_same(original, everything(filestore))
    saved = _saved(mocks)
    assert (saved.mz_calibration, saved.range) == (OLD, [10.0, 300.0])
    # The matches are on the axes put back: kept
    assert _removed(mocks) == []
    assert _statuses(mocks) == [
        ("processing", ["b1", "b2"], False),
        ("recalibrate", ["b2"], False),
        ("rematch", ["b1", "b2"], True),
    ]
    restored = _whole(ledger)[-1]
    assert (restored["event"], restored["apply_seq"]) == ("restored", event["seq"])
    assert ledger.open_apply("f1") is None
    assert ledger.unmatched() == []
    assert ledger.settled({"m1": TARGET}.get) == set()
    assert "b1" in ledger.touched_batches()


@pytest.mark.asyncio
async def test_a_refit_to_the_old_parameters_that_did_not_land_is_put_back(
    filestore, tmp_path
):
    ledger = script.Ledger(str(tmp_path / "ledger"), writable=True)
    old = {**APPLIED, "status": "ok", "verified": True}
    old["quality"] = {**TARGET, "collection": {"id": "c1", "isotopes_sha256": "old"}}
    # The refit's parameters are the old ones; only its stamp is the target's
    refit = script._compact({**APPLIED, "status": "ok", "quality": TARGET})
    event, original = await _apply_event(
        filestore, ledger, converter=False, record=old, new=refit
    )
    row = _Row(sample_file_id="f1", filename=FILENAME, mz_calibration=old, range=[])
    stack, mocks = _controllers(row, [("b1", "ANALYSIS", "processing")])
    with stack:
        closed = await script.close_open_apply(event, ledger)

    assert closed == "restored"
    assert_same(original, everything(filestore))
    assert _saved(mocks).mz_calibration == old


@pytest.mark.parametrize(
    ("row", "reason"),
    [
        (
            _Row(
                sample_file_id="f1",
                filename=FILENAME,
                mz_calibration={"mode": 2, "par": [1, 2, 0.5], "status": "ok"},
                range=[1, 2],
            ),
            "another apply replaced the record since",
        ),
        (None, "the file is gone"),
    ],
    ids=["applied over", "gone"],
)
@pytest.mark.asyncio
async def test_an_apply_another_rewrote_over_is_superseded(
    filestore, tmp_path, row, reason
):
    ledger = script.Ledger(str(tmp_path / "ledger"), writable=True)
    event, _ = await _apply_event(filestore, ledger)
    stack, mocks = _controllers(row, [("b1", "ANALYSIS", "ready")])
    with stack:
        closed = await script.close_open_apply(event, ledger)

    assert closed == "superseded"
    assert _whole(ledger)[-1]["reason"] == reason
    assert ledger.open_apply("f1") is None
    assert mocks["update_sample_batch_status"].await_count == 0
    assert mocks["update_sample_file"].await_count == 0


@pytest.mark.asyncio
async def test_an_apply_whose_axes_cannot_be_put_back_is_left_open(filestore, tmp_path):
    ledger = script.Ledger(str(tmp_path / "ledger"), writable=True)
    event, _ = await _apply_event(filestore, ledger)
    row = _Row(sample_file_id="f1", filename=FILENAME, mz_calibration=OLD, range=[])
    stack, mocks = _controllers(row, [("b1", "ANALYSIS", "processing")])
    with (
        stack,
        patch.object(
            script, "restore_axes", side_effect=script.CannotRestore("no axis")
        ),
    ):
        closed = await script.close_open_apply(event, ledger)

    assert closed == "left open"
    assert _whole(ledger)[-1]["event"] == "restore_refused"
    assert ledger.open_apply("f1")["seq"] == event["seq"]
    assert mocks["update_sample_batch_status"].await_count == 0


@pytest.mark.asyncio
async def test_reconciling_closes_each_open_apply_and_goes_on_past_a_failure(
    tmp_path,
):
    ledger = _ledger(
        tmp_path,
        {"event": "apply", "sample_file_id": "a", "before": {"record": "a's"}},
        {"event": "apply", "sample_file_id": "b"},
        {"event": "applied", "sample_file_id": "b", "apply_seq": 2},
        {"event": "apply", "sample_file_id": "c", "before": {"record": "c's"}},
    )

    async def close(event, ledger):
        if event["sample_file_id"] == "a":
            raise OSError("database down")
        return "restored"

    with patch.object(script, "close_open_apply", side_effect=close) as closing:
        counts = await script.reconcile(ledger)

    # Each whole, as closing it reads what the file had before
    assert [c.args[0]["before"] for c in closing.await_args_list] == [
        {"record": "a's"},
        {"record": "c's"},
    ]
    assert counts == {"left open": 1, "restored": 1}
    assert _whole(ledger)[-1]["open_apply"] == 1
    assert _whole(ledger)[-1]["error"] == "OSError: database down"


@pytest.mark.parametrize("action", [script.DRY_RUN, script.ROLLBACK])
@pytest.mark.asyncio
async def test_the_whole_run_is_for_nobody(no_env, action):
    """Thousands of files calibrated for no user must not each file a
    monitoring event for a notification nobody could read."""
    from mascope_backend.socket.notifications import service as notifications

    no_env.setenv("TOF_RECAL_ACTION", action)
    if action == script.ROLLBACK:
        no_env.setenv("TOF_RECAL_ROLLBACK", "batch:1")
    seen = []

    async def runner(config):
        seen.append(notifications._without_audience.get())
        return script.Report(action=config.action, instrument=config.instrument)

    with (
        patch.object(script, "configure_database_engine", AsyncMock()),
        patch.object(script, "run_runner", runner),
        patch.object(script, "run_rollback", runner),
    ):
        await script.run()

    assert seen == [True]
    assert notifications._without_audience.get() is False


@pytest.mark.parametrize(
    ("record", "source"),
    [
        (
            {
                **OK_RECORD,
                "acquisition_axis": {**CONVERTER, "raw_index_offset": 0},
            },
            "record",
        ),
        (
            {
                **OK_RECORD,
                "quality": {
                    "points": [
                        {"target_mz": 61.9884, "observed_mz": 61.9934, "retained": True}
                    ]
                },
            },
            "kept offsets",
        ),
        (OK_RECORD, "none"),
    ],
    ids=["its record has it", "no raw file", "nothing to keep"],
)
@pytest.mark.asyncio
async def test_a_dry_run_says_where_the_record_would_keep_the_axis_from(
    filestore, tmp_path, record, source
):
    """MAS-937: the apply stamps what the record keeps of the acquisition
    axis, and the dry run says from where, read from the file's whole record
    as the apply would read it."""
    write_file(filestore, APPLIED)
    report = script.Report(action=script.DRY_RUN, instrument="TOF H")
    with (
        patch.object(script, "dry_fit", AsyncMock(return_value=_dry())),
        patch.object(script, "_assignment_runs", AsyncMock(return_value=[])),
        patch.object(script, "_file_state", AsyncMock(return_value=_row(record))),
    ):
        await script._dry_one(
            _candidate(script.record_summary(record)),
            _target(),
            _run_config(tmp_path),
            report,
        )

    (entry,) = report.files
    assert entry["acquisition"] == source
    assert report.acquisition == {source: 1}
    assert report.as_dict()["acquisition"] == {source: 1}


# --- The transfer step ---

#: The centre of the file of a mode without calibrants
T0 = datetime(2026, 10, 20, 12, tzinfo=UTC)
#: A file of a mode without calibrants, as the selection reads it
AMBIENT = (
    {
        "sample_item_id": "s-amb",
        "sample_item_name": "s-amb",
        "mode_id": "m-amb",
        "mode_name": "Ambient",
        "collection_id": None,
    },
)


def _lender(sample_file_id: str, minutes: float) -> script.tof_transfer.Source:
    """A fitted neighbour, ``minutes`` after the file: its axis reads 20 ppm
    lower than the converter's at the file, and half a ppm higher for each
    minute after it."""
    return script.tof_transfer.Source(
        sample_file_id=sample_file_id,
        filename=f"Lender_2026.10.20_12h00m00s_{sample_file_id}",
        centre=T0 + timedelta(minutes=minutes),
        mode=0,
        par=[10850.0 * (1 + 2e-5 - minutes * 0.5e-6), -18500.0 - CUT],
    )


def _transfer_row(record=OLD, **update) -> _Row:
    """The file's row, a minute long, centred on :data:`T0`."""
    values = {
        "sample_file_id": "t1",
        "filename": FILENAME,
        "mz_calibration": copy.deepcopy(record),
        "range": [10.0, 300.0],
        "polarity": "-",
        "datetime_utc": T0 - timedelta(seconds=30),
        "length": 60.0,
        "processing_status": None,
        "processing_detail": None,
        "processing_updated_utc": None,
    }
    return _Row(**{**values, **update})


class _Judge:
    """A :class:`script.SourceJudge` that knows which neighbours are on
    target, and their records."""

    def __init__(self, on_target=(), records=None):
        self.on_target = set(on_target)
        self.records = records or {}
        self.asked = []

    async def lending(self, sources):
        self.asked.append([source.sample_file_id for source in sources])
        return (
            [source for source in sources if source.sample_file_id in self.on_target],
            dict(self.records),
        )


def _neighbours(sources, offsets=None):
    """The transfer's reading of the neighbours, answered: the sources within
    the window, and each file's raw index offset (``CUT`` unless given)."""
    found = AsyncMock(return_value=list(sources))
    read = MagicMock(side_effect=lambda filename: (offsets or {}).get(filename, CUT))
    stack = ExitStack()
    stack.enter_context(patch.object(script.tof_transfer, "candidate_sources", found))
    stack.enter_context(patch.object(script.tof_transfer, "raw_index_offset", read))
    return stack, found, read


TWO = [_lender("before", -10), _lender("after", 10)]
#: What the two give a file halfway between them
LENT = [10850.0 * (1 + 2e-5), -18500.0 - CUT]


@pytest.mark.parametrize(
    "record, polarity, reason",
    [
        (
            {**APPLIED, "status": "ok", "verified": True, "quality": {}},
            "-",
            "it holds a fit of its own, which a transfer does not replace",
        ),
        (
            {"status": "failed", "verified": False},
            "-",
            "its own m/z calibration failed, and a transfer does not stand in "
            "for a failed fit",
        ),
        (None, "-", "it has no calibration record to transfer one over"),
        (OLD, "+-", "its scans are of both polarities, and a transfer is of one"),
    ],
    ids=["own fit", "failed fit", "no record", "both polarities"],
)
@pytest.mark.asyncio
async def test_a_file_that_cannot_take_a_transfer_says_why(record, polarity, reason):
    stack, found, _ = _neighbours(TWO)
    with stack:
        plan = await script.plan_step_transfer(
            _transfer_row(record, polarity=polarity), _Judge({"before"}), True
        )

    assert plan.outcome == script.CANNOT_TAKE + reason
    assert plan.record is None
    found.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_file_with_no_fitted_neighbour_within_the_window_is_left():
    stack, found, read = _neighbours([])
    judge = _Judge()
    with stack:
        plan = await script.plan_step_transfer(_transfer_row(), judge, True)

    assert plan.outcome == script.NO_NEIGHBOUR
    # The transfer's own window, 30 minutes
    assert found.await_args.args[1] == 1800.0
    assert judge.asked == []
    read.assert_not_called()


@pytest.mark.asyncio
async def test_neighbours_not_on_target_lend_nothing():
    stack, _, read = _neighbours(TWO)
    with stack:
        plan = await script.plan_step_transfer(_transfer_row(), _Judge(), True)

    assert plan.outcome == script.NEIGHBOURS_OFF_TARGET
    assert plan.record is None and plan.sources == ()
    read.assert_not_called()


@pytest.mark.asyncio
async def test_two_neighbours_on_target_are_interpolated_in_time():
    stack, _, read = _neighbours(TWO)
    with stack:
        plan = await script.plan_step_transfer(
            _transfer_row(), _Judge({"before", "after"}), True
        )

    assert plan.outcome == script.TO_TRANSFER
    assert [source.sample_file_id for source in plan.sources] == ["before", "after"]
    record = plan.record
    assert record["status"] == "transferred" and record["verified"] is True
    lent = record["transfer"]["sources"]
    assert [(s["sample_file_id"], s["gap_s"], s["weight"]) for s in lent] == [
        ("before", -600.0, 0.5),
        ("after", 600.0, 0.5),
    ]
    assert record["par"] == pytest.approx(LENT)
    assert [c.args[0] for c in read.call_args_list] == [
        FILENAME,
        TWO[0].filename,
        TWO[1].filename,
    ]


@pytest.mark.asyncio
async def test_a_nearer_neighbour_not_on_target_gives_way_to_one_that_is():
    """The nearest file before is not on target: the one before it lends,
    with the one after, and the nearer one lends nothing."""
    sources = [_lender("far before", -20), _lender("near before", -5), TWO[1]]
    stack, _, _ = _neighbours(sources)
    with stack:
        plan = await script.plan_step_transfer(
            _transfer_row(), _Judge({"far before", "after"}), True
        )

    lent = plan.record["transfer"]["sources"]
    assert [s["sample_file_id"] for s in lent] == ["far before", "after"]
    assert [s["weight"] for s in lent] == pytest.approx([1 / 3, 2 / 3])


@pytest.mark.asyncio
async def test_one_neighbour_on_target_lends_alone():
    stack, _, _ = _neighbours(TWO)
    with stack:
        plan = await script.plan_step_transfer(_transfer_row(), _Judge({"after"}), True)

    assert [s["sample_file_id"] for s in plan.record["transfer"]["sources"]] == [
        "after"
    ]
    assert plan.record["par"] == TWO[1].par


@pytest.mark.asyncio
async def test_a_selection_plan_reads_no_raw_axis():
    stack, _, read = _neighbours(TWO)
    with stack:
        plan = await script.plan_step_transfer(
            _transfer_row(), _Judge({"before", "after"}), False
        )

    assert plan.outcome == script.TO_TRANSFER
    assert len(plan.sources) == 2 and plan.record is None
    read.assert_not_called()


@pytest.mark.parametrize(
    "unreadable, whose",
    [(FILENAME, "its"), (TWO[1].filename, "a lending file's")],
    ids=["the file", "a neighbour"],
)
@pytest.mark.parametrize("how", ["no .h5", "raises"])
@pytest.mark.asyncio
async def test_a_raw_axis_that_cannot_be_read_takes_no_transfer(unreadable, whose, how):
    def offset(filename):
        if filename != unreadable:
            return CUT
        if how == "raises":
            raise OSError("truncated")
        return None

    stack, _, read = _neighbours(TWO)
    read.side_effect = offset
    with stack:
        plan = await script.plan_step_transfer(
            _transfer_row(), _Judge({"before", "after"}), True
        )

    assert plan.record is None
    why = {
        "no .h5": "no Tofwerk .h5, or a stored axis longer than the raw one",
        "raises": "the read raised OSError",
    }[how]
    assert plan.outcome == (
        script.CANNOT_TAKE + f"{whose} raw TOF axis cannot be read ({why})"
    )


def _at(minutes: float) -> str:
    return (T0 + timedelta(minutes=minutes)).isoformat()


@pytest.mark.parametrize(
    "named, made, lenders_fitted, on",
    [
        (["before", "after"], _at(60), {"before": _at(30), "after": _at(30)}, True),
        (["before", "after"], _at(60), {"before": _at(30), "after": None}, True),
        (["before", "after"], _at(60), {"before": _at(30), "after": _at(90)}, False),
        (["before"], _at(60), {"before": _at(30), "after": _at(30)}, False),
        (["after", "before"], _at(60), {"before": _at(30), "after": _at(30)}, False),
        (["before", "after"], None, {"before": _at(30), "after": _at(30)}, False),
    ],
    ids=[
        "the same sources, after their fits",
        "a source that does not say when",
        "a source refit since",
        "one source, two now",
        "another order",
        "a record that does not say when",
    ],
)
def test_a_transferred_record_is_on_target_from_the_same_sources_after_them(
    named, made, lenders_fitted, on
):
    record = {
        "mode": 0,
        "par": [1.0, 2.0],
        "status": "transferred",
        "verified": True,
        "transfer": {"sources": [{"sample_file_id": i} for i in named]},
    }
    if made is not None:
        record["fitted_at"] = made
    records = {
        key: ({"fitted_at": at} if at else {}) for key, at in lenders_fitted.items()
    }

    assert script.transfer_on_target(record, TWO, records) is on
    # Only a transfer is: a fit of the same parameters is not
    assert not script.transfer_on_target({**record, "status": "ok"}, TWO, records)


@pytest.mark.asyncio
async def test_a_second_run_finds_the_transfer_it_made_on_target():
    lenders = {"before": {"fitted_at": _at(-30)}, "after": {"fitted_at": _at(-30)}}
    stack, _, _ = _neighbours(TWO)
    with stack:
        first = await script.plan_step_transfer(
            _transfer_row(), _Judge({"before", "after"}, lenders), True
        )
        made = {**first.record, "fitted_at": _at(0)}
        again = await script.plan_step_transfer(
            _transfer_row(made), _Judge({"before", "after"}, lenders), False
        )
        # A neighbour refit since makes it one to do again
        lenders["after"] = {"fitted_at": _at(5)}
        refit_since = await script.plan_step_transfer(
            _transfer_row(made), _Judge({"before", "after"}, lenders), False
        )

    assert again.outcome == script.ON_TARGET
    assert refit_since.outcome == script.TO_TRANSFER


@pytest.mark.asyncio
async def test_an_ingest_transfer_from_one_side_is_redone_from_both():
    """At ingest the later neighbour had not arrived (MAS-1121)."""
    one_sided = {
        "mode": 0,
        "par": TWO[0].par,
        "status": "transferred",
        "verified": True,
        "fitted_at": _at(1),
        "transfer": {"sources": [{"sample_file_id": "before"}]},
    }
    stack, _, _ = _neighbours(TWO)
    with stack:
        plan = await script.plan_step_transfer(
            _transfer_row(one_sided), _Judge({"before", "after"}), True
        )

    assert plan.outcome == script.TO_TRANSFER
    assert len(plan.record["transfer"]["sources"]) == 2


#: A neighbour's record fitted to the target, and one by an older node
ON = {
    "mode": 0,
    "par": [10850.0, -18500.0],
    "status": "ok",
    "verified": True,
    "quality": dict(TARGET),
}
OFF = {**ON, "quality": {**TARGET, "node_version": TOF_CALIBRATION_NODE_VERSION - 1}}


@pytest_asyncio.fixture
async def transfer_site(async_session_factory):
    """An instrument's TOF files around three files of a mode without
    calibrants, one a day at noon, and their neighbours in a mode with a
    calibration collection, by their minutes from noon."""
    instrument = f"TransTof{gen_test_id()[:6]}"
    ids = {
        key: gen_test_id()
        for key in ("workspace", "dataset", "batch", "analysis", "coll")
    }
    modes = {"nitrate": gen_test_id(), "ambient": gen_test_id()}
    layout = {
        "t1": (1, 0, "ambient", OLD),
        "on before": (1, -10, "nitrate", ON),
        "off after": (1, 10, "nitrate", OFF),
        "an ambient fit": (1, 5, "ambient", ON),
        "on, too far": (1, 45, "nitrate", ON),
        "t2": (2, 0, "ambient", OLD),
        "off only": (2, 5, "nitrate", OFF),
        "two to calibrate": (2, -3, "nitrate", ON),
        "t3": (3, 0, "ambient", OLD),
        "on, 31 min": (3, 31, "nitrate", ON),
    }
    async with async_session_factory() as session:
        session.add_all(
            [
                Workspace(
                    workspace_id=ids["workspace"],
                    workspace_name=f"transfer {ids['workspace']}",
                    workspace_status="active",
                ),
                TargetCollection(
                    target_collection_id=ids["coll"],
                    target_collection_name=f"transfer calibrants {ids['coll']}",
                    target_collection_type="CALIBRATION",
                ),
            ]
        )
        await session.flush()
        session.add(
            Dataset(
                dataset_id=ids["dataset"],
                workspace_id=ids["workspace"],
                dataset_name="transfer",
                dataset_type="ACQUISITION",
                instrument=instrument,
            )
        )
        for key, mode_id in modes.items():
            session.add(
                IonizationMode(
                    ionization_mode_id=mode_id,
                    ionization_mode_name=f"{key} {mode_id}",
                    ionization_mode_polarity="-",
                    ionization_mechanism_ids=[],
                    calibration_collection_id=ids["coll"] if key == "nitrate" else None,
                )
            )
        await session.flush()
        session.add(
            SampleBatch(
                sample_batch_id=ids["batch"],
                dataset_id=ids["dataset"],
                sample_batch_name="transfer",
                sample_batch_type="ACQUISITION",
                status="ready",
                polarity="-",
            )
        )
        await session.flush()
        files = {}
        for number, (key, (day, minutes, mode, record)) in enumerate(layout.items()):
            at = datetime(2026, 10, day, 12, tzinfo=UTC) + timedelta(minutes=minutes)
            sample_file = SampleFile(
                sample_file_id=gen_test_id(),
                filename=f"{instrument}_2026.10.{day:02d}_12h00m00s_{number}",
                instrument=instrument,
                instrument_type="tof",
                datetime=at.replace(tzinfo=None),
                datetime_utc=at,
                length=1.0,
                range=[10.0, 500.0],
                polarity="-",
                mz_calibration=record,
            )
            session.add(sample_file)
            await session.flush()
            session.add(
                SampleItem(
                    sample_item_id=gen_test_id(),
                    sample_batch_id=ids["batch"],
                    sample_file_id=sample_file.sample_file_id,
                    sample_item_name=key,
                    sample_item_type="ACQUISITION",
                    ionization_mode_id=modes[mode],
                )
            )
            files[key] = sample_file.sample_file_id
        # A second acquisition sample to calibrate: ingest fits no such file,
        # so its record lends nothing
        session.add(
            SampleItem(
                sample_item_id=gen_test_id(),
                sample_batch_id=ids["batch"],
                sample_file_id=files["two to calibrate"],
                sample_item_name="two to calibrate, second",
                sample_item_type="ACQUISITION",
                ionization_mode_id=modes["nitrate"],
            )
        )
        # A sample of a fitted file in an analysis batch: the file is still
        # fitted in its one acquisition sample's mode
        session.add(
            SampleBatch(
                sample_batch_id=ids["analysis"],
                dataset_id=ids["dataset"],
                sample_batch_name="transfer analysis",
                sample_batch_type="ANALYSIS",
                status="ready",
                polarity="-",
            )
        )
        await session.flush()
        session.add(
            SampleItem(
                sample_item_id=gen_test_id(),
                sample_batch_id=ids["analysis"],
                sample_file_id=files["on before"],
                sample_item_name="on before, analysed",
                sample_item_type="ANALYSIS",
                ionization_mode_id=modes["nitrate"],
            )
        )
        await session.commit()

    yield {"files": files, "modes": modes}

    async with async_session_factory() as session:
        batches = [ids["batch"], ids["analysis"]]
        await session.execute(
            delete(SampleItem).where(SampleItem.sample_batch_id.in_(batches))
        )
        await session.execute(
            delete(SampleFile).where(SampleFile.instrument == instrument)
        )
        await session.execute(
            delete(SampleBatch).where(SampleBatch.sample_batch_id.in_(batches))
        )
        await session.execute(
            delete(IonizationMode).where(
                IonizationMode.ionization_mode_id.in_(list(modes.values()))
            )
        )
        await session.execute(
            delete(Dataset).where(Dataset.dataset_id == ids["dataset"])
        )
        await session.execute(
            delete(TargetCollection).where(
                TargetCollection.target_collection_id == ids["coll"]
            )
        )
        await session.execute(
            delete(Workspace).where(Workspace.workspace_id == ids["workspace"])
        )
        await session.commit()


@pytest.mark.asyncio
async def test_only_neighbours_on_target_within_the_window_lend(transfer_site):
    """Read from the database: the transfer's own sources within 30 minutes,
    and of those the ones fitted by this node from their mode's collection as
    it is now. A file of a mode the node does not fit lends nothing, even
    with a record that clears the bar."""
    files = transfer_site["files"]
    name_of = {file_id: key for key, file_id in files.items()}
    target = script.ModeTarget(mode=None, params=None, isotopes=None, target=TARGET)
    judge = script.SourceJudge({transfer_site["modes"]["nitrate"]: target})

    plans = {}
    for key in ("t1", "t2", "t3"):
        row = await script._file_state(files[key])
        plans[key] = await script.plan_step_transfer(row, judge, False)
        if key == "t1":
            near = await script.tof_transfer.candidate_sources(row, 1800.0)
            lending, records = await judge.lending(near)

    assert {name_of[s.sample_file_id] for s in near} == {
        "on before",
        "off after",
        "an ambient fit",
    }
    assert [name_of[s.sample_file_id] for s in lending] == ["on before"]
    assert records[files["off after"]]["quality"]["node_version"] == (
        TOF_CALIBRATION_NODE_VERSION - 1
    )
    assert plans["t1"].outcome == script.TO_TRANSFER
    assert [name_of[s.sample_file_id] for s in plans["t1"].sources] == ["on before"]
    assert plans["t2"].outcome == script.NEIGHBOURS_OFF_TARGET
    assert plans["t3"].outcome == script.NO_NEIGHBOUR


@pytest.mark.asyncio
async def test_a_neighbours_mode_target_is_prepared_once_when_first_needed(
    transfer_site,
):
    files = transfer_site["files"]
    target = script.ModeTarget(mode=None, params=None, isotopes=None, target=TARGET)
    prepare = AsyncMock(return_value=target)
    judge = script.SourceJudge({})
    row = await script._file_state(files["t1"])
    with patch.object(script, "prepare_target", prepare):
        first = await script.plan_step_transfer(row, judge, False)
        second = await script.plan_step_transfer(row, judge, False)

    assert first.outcome == second.outcome == script.TO_TRANSFER
    prepare.assert_awaited_once()
    assert prepare.await_args.args[0] == transfer_site["modes"]["nitrate"]


async def _transfer(
    filestore, tmp_path, fail=None, stored=None, landed=False, processing=None
):
    """The step's turn for a file on the converter's record, its two
    neighbours on target: the apply answered by the node's handler, which
    writes the axes and the ``.props``, and the record then stored.

    :param fail: Raise this after the axes are written, before the record
    :param landed: Raise ``fail`` after the record instead
    :param stored: What the database holds after the apply, if not the record
    :param processing: The row's processing status, detail and time
    :return: The outcome, the ledger, the file's row, everything of the file
        before, and the applies asked for
    """
    write_file(filestore, CONVERTER, offset=CUT, peaks_on_axis=True)
    original = everything(filestore)
    row = _transfer_row(**(processing or {}))
    ledger = script.Ledger(str(tmp_path / "ledger"), writable=True)
    applied = []

    async def apply(fit, filename, transferred, independent_transaction, process_id):
        applied.append((filename, transferred, independent_transaction))
        await TofCalibrationHandler(filename).apply(fit)
        if fail and not landed:
            raise RuntimeError(fail)
        row.mz_calibration = stored or {**fit, "fitted_at": _at(1)}
        if fail:
            raise RuntimeError(fail)

    neighbours, _, _ = _neighbours(TWO)
    controllers, _ = _controllers(
        row, [("a1", "ACQUISITION", "ready"), ("b1", "ANALYSIS", "ready")]
    )
    with (
        neighbours,
        controllers,
        patch.object(script, "calibration_mz_apply", apply),
        patch.object(
            script,
            "_other_batches",
            AsyncMock(return_value={"b1": "ready", "b2": "recalibrate"}),
        ),
        patch.object(script, "_assignment_runs", AsyncMock(return_value=["r1"])),
    ):
        outcome = await script.run_transfer(
            _candidate(sample_file_id="t1", samples=AMBIENT),
            _Judge({"before", "after"}),
            ledger,
            4,
            script.audit.DEFAULT_BAND_EDGES,
        )
    return outcome, ledger, row, original, applied


@pytest.mark.asyncio
async def test_a_transfer_is_applied_with_the_ledger_written_first(filestore, tmp_path):
    outcome, ledger, row, original, applied = await _transfer(filestore, tmp_path)

    assert outcome.kind == "transferred from two files"
    # Applied as calibration_mz_transfer applies one
    assert applied == [(FILENAME, True, False)]
    apply, done = _whole(ledger)
    assert (apply["event"], done["event"]) == ("apply", "applied")
    assert apply["step"] == done["step"] == script.TRANSFER_STEP
    assert (apply["batch"], apply["mode_id"], apply["mode"]) == (4, "m-amb", "Ambient")
    # The record before, its .props and the axes it cannot give back
    assert apply["before"]["record"] == OLD
    assert apply["before"]["range"] == [10.0, 300.0]
    assert apply["before"]["props"] == {
        key: original[".props"][key] for key in ("mz_calibration", "range")
    }
    assert apply["restore"]["snapshot"]
    assert (tmp_path / "ledger" / apply["restore"]["snapshot"]).exists()
    # The transferred parameters, the source files and the time gaps
    assert apply["new"]["par"] == row.mz_calibration["par"]
    assert apply["new"]["status"] == "transferred"
    assert [
        (s["sample_file_id"], s["gap_s"]) for s in apply["transfer"]["sources"]
    ] == [("before", -600.0), ("after", 600.0)]
    assert apply["bands"]
    assert (apply["batches"], apply["recalibrate"]) == (["b1", "b2"], ["b2"])
    assert apply["assignment_runs"] == ["r1"]
    assert (done["apply_seq"], done["status"], done["verified"]) == (
        apply["seq"],
        "transferred",
        True,
    )
    # Settled as a refit is: its samples matched, its batches rematched
    assert [e["sample_file_id"] for e in ledger.unmatched()] == ["t1"]
    assert ledger.touched_batches() == {"b1", "b2"}


@pytest.mark.asyncio
async def test_a_rollback_puts_a_transferred_file_back_bit_for_bit(filestore, tmp_path):
    _, ledger, row, original, _ = await _transfer(filestore, tmp_path)
    assert not np.array_equal(
        everything(filestore)["sum_signal.zarr:mz"], original["sum_signal.zarr:mz"]
    )

    (event,) = script.rollback_events(ledger, ("batch:4",))
    assert script.rollback_events(ledger, ("file:t1",)) == [event]
    stack, mocks = _controllers(
        row, [("a1", "ACQUISITION", "ready"), ("b1", "ANALYSIS", "ready")]
    )
    with stack:
        outcome = await script.rollback_file(event, ledger)

    assert outcome.kind == "rolled_back"
    assert_same(original, everything(filestore))
    assert _saved(mocks).mz_calibration == OLD
    assert _removed(mocks) == [("s1", True), ("s2", True)]
    # The step leaves it until a retry
    assert ledger.rolled_back() == {"t1"}


@pytest.mark.asyncio
async def test_a_transfer_that_did_not_land_is_put_back_at_once(filestore, tmp_path):
    outcome, ledger, row, original, _ = await _transfer(
        filestore, tmp_path, fail="cut off"
    )

    assert outcome.kind == "error"
    assert [e["event"] for e in _whole(ledger)] == ["apply", "error", "restored"]
    assert _whole(ledger)[1]["error"] == "RuntimeError: cut off"
    assert _whole(ledger)[1]["apply_incomplete"] is True
    assert_same(original, everything(filestore))
    assert row.mz_calibration == OLD
    assert ledger.open_applies() == {}


@pytest.mark.asyncio
async def test_a_transfer_whose_record_is_not_the_files_after_is_closed(
    filestore, tmp_path
):
    """The apply raised nothing, but another write over the record came
    between: the apply is closed by what the record holds."""
    other = {**APPLIED, "status": "ok", "verified": True, "quality": dict(TARGET)}
    outcome, ledger, _, _, _ = await _transfer(filestore, tmp_path, stored=other)

    assert outcome.kind == "error"
    events = _whole(ledger)
    assert [e["event"] for e in events] == ["apply", "error", "superseded"]
    assert "not the file's after the apply" in events[1]["error"]


@pytest.mark.asyncio
async def test_a_file_the_ingest_took_up_since_it_was_chosen_takes_no_transfer(
    tmp_path,
):
    row = _transfer_row(
        processing_status="queued", processing_updated_utc=datetime.now(UTC)
    )
    ledger = script.Ledger(str(tmp_path / "ledger"), writable=True)
    plan = AsyncMock()
    with (
        patch.object(script, "_file_state", AsyncMock(return_value=row)),
        patch.object(script, "plan_step_transfer", plan),
    ):
        outcome = await script.run_transfer(
            _candidate(sample_file_id="t1", samples=AMBIENT), _Judge(), ledger, 1, ()
        )

    assert outcome.kind == script.BEING_PROCESSED
    plan.assert_not_awaited()
    assert ledger.events == []


@pytest.mark.asyncio
async def test_a_file_left_at_its_turn_writes_nothing(tmp_path):
    ledger = script.Ledger(str(tmp_path / "ledger"), writable=True)
    stack, _, _ = _neighbours([])
    with (
        stack,
        patch.object(script, "_file_state", AsyncMock(return_value=_transfer_row())),
    ):
        outcome = await script.run_transfer(
            _candidate(sample_file_id="t1", samples=AMBIENT), _Judge(), ledger, 1, ()
        )

    assert outcome.kind == script.NO_NEIGHBOUR
    assert ledger.events == []


@pytest.mark.asyncio
async def test_a_transfer_that_raises_before_its_apply_is_its_error(tmp_path):
    ledger = script.Ledger(str(tmp_path / "ledger"), writable=True)
    with patch.object(
        script, "run_transfer", AsyncMock(side_effect=OSError("no store"))
    ):
        outcome = await script._run_transfer_one(
            _candidate(sample_file_id="t1"), _Judge(), ledger, 2, _run_config(tmp_path)
        )

    assert outcome.kind == "error"
    (event,) = _whole(ledger)
    assert (event["event"], event["step"], event["batch"]) == (
        "error",
        script.TRANSFER_STEP,
        2,
    )
    assert event["error"] == "OSError: no store"
    assert event["apply_incomplete"] is False


@pytest.mark.asyncio
async def test_a_dry_transfer_plans_in_full_and_writes_nothing(filestore, tmp_path):
    write_file(filestore, CONVERTER, offset=CUT, peaks_on_axis=True)
    original = everything(filestore)
    report = script.Report(action=script.DRY_RUN, instrument="TOF H")
    stack, _, _ = _neighbours(TWO)
    with (
        stack,
        patch.object(script, "_file_state", AsyncMock(return_value=_transfer_row())),
        patch.object(script, "_assignment_runs", AsyncMock(return_value=["r1", "r2"])),
    ):
        outcome = await script.dry_transfer(
            _candidate(sample_file_id="t1", samples=AMBIENT, record=OLD),
            _Judge({"before", "after"}),
            _run_config(tmp_path, action=script.DRY_RUN),
            report,
        )

    assert outcome.kind == "would transfer from two files"
    (entry,) = report.files
    assert (entry["step"], entry["mode"], entry["old"]) == (
        script.TRANSFER_STEP,
        "Ambient",
        "unfitted",
    )
    assert [(s["sample_file_id"], s["gap_s"]) for s in entry["sources"]] == [
        ("before", -600.0),
        ("after", 600.0),
    ]
    assert entry["new"]["par"] == pytest.approx(LENT)
    assert entry["bands"] and dict(report.transfer_bands)
    assert not report.bands
    assert report.assignment_runs == 2
    assert_same(original, everything(filestore))
    assert not (tmp_path / "ledger").exists()


@pytest.mark.parametrize(
    "sources, judge, outcome",
    [
        ([], _Judge(), script.NO_NEIGHBOUR),
        (TWO, _Judge({"after"}), "would transfer from one file"),
    ],
)
@pytest.mark.asyncio
async def test_what_a_dry_transfer_says_of_a_file(tmp_path, sources, judge, outcome):
    report = script.Report(action=script.DRY_RUN, instrument="TOF H")
    stack, _, _ = _neighbours(sources)
    with (
        stack,
        patch.object(script, "_file_state", AsyncMock(return_value=_transfer_row())),
        patch.object(
            script, "restore_plan", MagicMock(return_value=({"offset": 0}, {}))
        ),
        patch.object(script, "old_axis", MagicMock(return_value=(None, 0))),
        patch.object(script.m_io, "read_props", MagicMock(return_value={})),
        patch.object(script, "_assignment_runs", AsyncMock(return_value=[])),
    ):
        result = await script.dry_transfer(
            _candidate(sample_file_id="t1", samples=AMBIENT),
            judge,
            _run_config(tmp_path, action=script.DRY_RUN),
            report,
        )

    assert result.kind == outcome
    assert report.files[0]["outcome"] == outcome


@pytest.mark.asyncio
async def test_a_file_a_dry_transfer_cannot_read_is_an_error(tmp_path):
    report = script.Report(action=script.DRY_RUN, instrument="TOF H")
    with patch.object(script, "_file_state", AsyncMock(side_effect=OSError("x"))):
        outcome = await script.dry_transfer(
            _candidate(sample_file_id="t1", samples=AMBIENT),
            _Judge(),
            _run_config(tmp_path, action=script.DRY_RUN),
            report,
        )

    assert outcome.kind == "error"
    assert report.files == [
        {
            "sample_file_id": "t1",
            "acquired": "2026-10-20T12:00:00+00:00",
            "step": script.TRANSFER_STEP,
            "mode": "Ambient",
            "old": "none",
            "outcome": "error",
            "error": "OSError",
        }
    ]


def test_a_file_whose_last_outcome_is_a_rollback_is_rolled_back(tmp_path):
    ledger = _ledger(
        tmp_path,
        {"event": "apply", "sample_file_id": "a"},
        {"event": "applied", "sample_file_id": "a", "apply_seq": 1},
        {"event": "rollback", "sample_file_id": "a", "apply_seq": 1},
        {"event": "apply", "sample_file_id": "b"},
        {"event": "applied", "sample_file_id": "b", "apply_seq": 4},
        {"event": "rollback", "sample_file_id": "b", "apply_seq": 4},
        {"event": "apply", "sample_file_id": "b"},
        {"event": "apply", "sample_file_id": "c"},
        {"event": "applied", "sample_file_id": "c", "apply_seq": 8},
        {"event": "rollback", "sample_file_id": "c", "apply_seq": 8},
        {"event": "apply", "sample_file_id": "c"},
        {"event": "applied", "sample_file_id": "c", "apply_seq": 11},
    )

    # b has an apply open since, c was applied again
    assert ledger.rolled_back() == {"a"}


def _ambient(sample_file_id, **update) -> script.Candidate:
    return _candidate(sample_file_id=sample_file_id, samples=AMBIENT, **update)


@pytest.mark.asyncio
async def test_a_dry_run_counts_each_kind_of_the_step_and_writes_nothing(tmp_path):
    own = script.CANNOT_TAKE + "it holds a fit of its own"
    candidates = [
        _ambient("two"),
        _ambient("none"),
        _ambient("off"),
        _ambient("own fit"),
        _ambient("done"),
        _ambient("blank", instrument_function_id=None),
        _ambient(
            "busy", processing_status="queued", processing_updated=datetime.now(UTC)
        ),
    ]
    plans = {
        "none": script.NO_NEIGHBOUR,
        "off": script.NEIGHBOURS_OFF_TARGET,
        "own fit": own,
        "done": script.ON_TARGET,
    }

    report, done, settle = await _runner(
        tmp_path,
        candidates,
        config=_run_config(tmp_path, action=script.DRY_RUN),
        plans=plans,
    )

    assert done == [("two", "dry")]
    assert report.transfer == {
        "would transfer from one file": 1,
        script.NO_NEIGHBOUR: 1,
        script.NEIGHBOURS_OFF_TARGET: 1,
        own: 1,
        script.ON_TARGET: 1,
        script.CANNOT_TAKE + "a blank, with no instrument functions": 1,
        script.BEING_PROCESSED: 1,
    }
    assert report.counts == {}
    assert {e["sample_file_id"]: e["outcome"] for e in report.files} == {
        "none": script.NO_NEIGHBOUR,
        "off": script.NEIGHBOURS_OFF_TARGET,
        "own fit": own,
        "done": script.ON_TARGET,
        "blank": script.CANNOT_TAKE + "a blank, with no instrument functions",
        "busy": script.BEING_PROCESSED,
    }
    assert all(e["step"] == script.TRANSFER_STEP for e in report.files)
    out = report.as_dict()
    assert "no_calibrants" not in out
    assert out["transfer"] == {
        "counts": dict(report.transfer),
        "waits_for": 0,
        "bands": {},
    }
    json.dumps(out)
    settle.assert_not_awaited()
    assert not (tmp_path / "ledger").exists()


@pytest.mark.asyncio
async def test_a_run_transfers_newest_first_after_the_refit_and_settles(tmp_path):
    candidates = [
        _ambient("t-new"),
        _candidate(sample_file_id="a"),
        _ambient("t-mid"),
        _ambient("t-old"),
    ]

    report, done, settle = await _runner(
        tmp_path, candidates, config=_run_config(tmp_path, batch_size=2)
    )

    assert done == [("a", 1), ("t-new", 2), ("t-mid", 2), ("t-old", 3)]
    assert report.transfer == {"transferred from two files": 3}
    assert report.batches == [1, 2, 3]
    # What an earlier run left, then each batch, the step's included
    assert settle.await_count == 4
    assert report.transfer_waits_for == 0


@pytest.mark.parametrize(
    "setting, refits",
    [
        ("a limit", 2),
        ("an error", 1),
        ("a stop", 2),
        ("an open apply", 2),
    ],
)
@pytest.mark.asyncio
async def test_the_step_waits_while_a_fittable_file_is_still_to_refit(
    tmp_path, setting, refits
):
    candidates = [_candidate(sample_file_id=name) for name in "ab"[:refits]]
    candidates += [_ambient("t1"), _ambient("t2")]
    options = {
        "a limit": {"config": _run_config(tmp_path, limit=1)},
        "an error": {"outcomes": {"a": "error"}},
        "a stop": {"stop_after": 1},
        "an open apply": {
            "ledger_events": [
                {"event": "apply", "sample_file_id": "b", "mode_id": "m1"}
            ]
        },
    }[setting]

    report, done, _ = await _runner(tmp_path, candidates, **options)

    assert [name for name, _ in done] == ["a"]
    assert report.transfer == {script.WAITING: 2}
    assert report.transfer_waits_for == 1
    assert report.as_dict()["transfer"]["waits_for"] == 1


@pytest.mark.asyncio
async def test_a_file_the_ingest_is_refitting_does_not_hold_the_step(tmp_path):
    candidates = [
        _candidate(
            sample_file_id="busy",
            processing_status="queued",
            processing_updated=datetime.now(UTC),
        ),
        _ambient("t1"),
    ]

    report, done, _ = await _runner(tmp_path, candidates)

    assert done == [("t1", 1)]
    assert report.counts[script.BEING_PROCESSED] == 1
    assert report.transfer_waits_for == 0


@pytest.mark.asyncio
async def test_a_dry_run_plans_the_step_and_says_what_it_waits_for(tmp_path):
    candidates = [_candidate(sample_file_id="a"), _ambient("t1")]
    read = AsyncMock(return_value=script.Outcome("would apply ok"))
    with patch.object(script, "_dry_one", read):
        report, done, _ = await _runner(
            tmp_path, candidates, config=_run_config(tmp_path, action=script.DRY_RUN)
        )

    read.assert_awaited_once()
    assert done == [("t1", "dry")]
    assert report.transfer == {"would transfer from one file": 1}
    assert report.transfer_waits_for == 1


@pytest.mark.asyncio
async def test_the_limit_counts_the_files_of_both_steps(tmp_path):
    candidates = [_candidate(sample_file_id="a"), _ambient("t1"), _ambient("t2")]

    report, done, _ = await _runner(
        tmp_path, candidates, config=_run_config(tmp_path, limit=2)
    )

    assert [name for name, _ in done] == ["a", "t1"]
    assert report.transfer["left for a later run"] == 1


@pytest.mark.asyncio
async def test_a_stop_file_holds_the_step_at_the_next_file(tmp_path):
    report, done, settle = await _runner(
        tmp_path, [_ambient(name) for name in ("t1", "t2", "t3")], stop_after=1
    )

    assert done == [("t1", 1)]
    assert report.counts["stopped"] == 1
    assert report.transfer == {"transferred from two files": 1}
    # The batch it stopped in is settled
    assert settle.await_count == 2


@pytest.mark.asyncio
async def test_the_backlog_guard_holds_the_step(tmp_path):
    _, done, _ = await _runner(tmp_path, [_ambient("t1")], backlog=[50, 30, 0])

    assert done == [("backlog", 50), ("backlog", 30), ("backlog", 0), ("t1", 1)]


@pytest.mark.parametrize("refit", [True, False])
@pytest.mark.asyncio
async def test_the_gap_comes_between_the_refit_and_the_step(tmp_path, refit):
    candidates = [_candidate(sample_file_id="a")] if refit else []
    pause = AsyncMock(return_value=True)
    with patch.object(script, "pause", pause):
        _, done, _ = await _runner(
            tmp_path, [*candidates, _ambient("t1")], config=_run_config(tmp_path)
        )

    assert pause.await_count == (1 if refit else 0)
    assert done[-1] == ("t1", 2 if refit else 1)


@pytest.mark.asyncio
async def test_a_stop_in_the_gap_before_the_step_ends_the_run(tmp_path):
    with patch.object(script, "pause", AsyncMock(return_value=False)):
        report, done, _ = await _runner(
            tmp_path, [_candidate(sample_file_id="a"), _ambient("t1")]
        )

    assert done == [("a", 1)]
    assert report.counts["stopped"] == 1
    assert report.transfer == {}


@pytest.mark.parametrize("retry", [False, True])
@pytest.mark.asyncio
async def test_the_step_leaves_a_rolled_back_or_open_file_but_on_a_retry(
    tmp_path, retry
):
    events = [
        {"event": "apply", "sample_file_id": "back", "step": "transfer"},
        {"event": "applied", "sample_file_id": "back", "apply_seq": 1},
        {"event": "rollback", "sample_file_id": "back", "apply_seq": 1},
        {"event": "apply", "sample_file_id": "open", "step": "transfer"},
    ]
    candidates = [_ambient("back"), _ambient("open"), _ambient("new")]

    report, done, _ = await _runner(
        tmp_path,
        candidates,
        config=_run_config(tmp_path, retry=retry),
        ledger_events=events,
    )

    assert [name for name, _ in done] == (["back", "new"] if retry else ["new"])
    assert report.transfer["an apply left open"] == 1
    assert report.transfer[script.ROLLED_BACK] == (0 if retry else 1)
    # An open apply of the step's own does not hold the step back
    assert report.transfer_waits_for == 0


@pytest.mark.asyncio
async def test_the_step_takes_the_files_of_the_mode_asked_for(tmp_path):
    zero = ({**AMBIENT[0], "mode_id": "m-zero", "mode_name": "Zero"},)
    candidates = [_ambient("t-amb"), _candidate(sample_file_id="t-zero", samples=zero)]

    _, done, _ = await _runner(
        tmp_path, candidates, config=_run_config(tmp_path, mode="Zero")
    )

    assert done == [("t-zero", 1)]


@pytest.mark.asyncio
async def test_a_runs_report_keeps_the_steps_axis_changes_apart(tmp_path):
    report, _, _ = await _runner(
        tmp_path,
        [_candidate(sample_file_id="a"), _ambient("t1")],
        write=lambda candidate: {
            "event": "apply",
            "sample_file_id": candidate.sample_file_id,
            **({"step": "transfer"} if candidate.sample_file_id == "t1" else {}),
            "bands": [
                {
                    "band": "40-100",
                    "median": 2.0 if candidate.sample_file_id == "t1" else 1.0,
                }
            ],
            "assignment_runs": ["r"],
        },
    )

    assert dict(report.bands) == {"40-100": [1.0]}
    assert dict(report.transfer_bands) == {"40-100": [2.0]}
    assert report.assignment_runs == 2


def test_the_summary_reports_the_step_and_no_longer_a_wait_for_transfer():
    report = script.Report(action=script.RUN, instrument="x")
    report.transfer.update({"transferred from two files": 3, script.NO_NEIGHBOUR: 1})
    report.transfer_bands["40-100"] = [90.0, 110.0]

    lines = _logged(report)

    assert not any("left for calibration transfer" in line for line in lines)
    at = lines.index("  The transfer step, files in modes without calibrants:")
    assert lines[at + 1 : at + 3] == [
        f"    {script.NO_NEIGHBOUR}: 1",
        "    transferred from two files: 3",
    ]
    assert lines[at + 3].startswith("    Axis change per band, ppm")
    assert lines[at + 4].strip().startswith("40-100: +100.00")


@pytest.mark.parametrize(
    "action, says",
    [
        (script.RUN, "    held back: 2 fittable file(s) of the selection"),
        (script.DRY_RUN, "    planned on the neighbours as they are now: a run"),
    ],
)
def test_the_summary_says_what_the_step_waits_for(action, says):
    report = script.Report(action=action, instrument="x", transfer_waits_for=2)
    report.transfer[script.WAITING] = 4

    lines = _logged(report)

    assert any(line.startswith(says) for line in lines)
    assert f"    {script.WAITING}: 4" in lines


@pytest.mark.asyncio
async def test_a_transfer_that_raised_after_its_record_landed_is_finished(
    filestore, tmp_path
):
    """Its tail - the matches removed, the batches at rematch - is done,
    and the transfer counts as made."""
    outcome, ledger, row, _, _ = await _transfer(
        filestore, tmp_path, fail="in the tail", landed=True
    )

    assert outcome.kind == "transferred from two files"
    assert outcome.detail == {"error": "RuntimeError: in the tail"}
    events = _whole(ledger)
    assert [e["event"] for e in events] == ["apply", "error", "applied"]
    assert events[2]["reconciled"] is True
    assert events[2]["step"] == script.TRANSFER_STEP
    assert row.mz_calibration["status"] == "transferred"
    # The refit still owes the file a fit once its mode gets a collection
    assert "t1" not in ledger.settled(lambda mode_id: None)


def test_a_transferred_record_that_names_no_sources_is_not_on_target():
    record = {"status": "transferred", "fitted_at": _at(60), "transfer": {}}

    assert not script.transfer_on_target(record, TWO, {})
    assert not script.transfer_on_target({**record, "transfer": None}, TWO, {})


@pytest.mark.asyncio
async def test_a_file_gone_or_unplannable_at_the_selection_is_counted(tmp_path):
    report = script.Report(action=script.RUN, instrument="TOF H")
    ledger = script.Ledger(str(tmp_path / "ledger"), writable=True)

    async def state(sample_file_id):
        return None if sample_file_id == "gone" else SimpleNamespace()

    with (
        patch.object(script, "_file_state", state),
        patch.object(
            script, "plan_step_transfer", AsyncMock(side_effect=RuntimeError("x"))
        ),
    ):
        chosen = await script.choose_transfers(
            [_ambient("gone"), _ambient("raises")],
            _Judge(),
            ledger,
            {},
            _run_config(tmp_path),
            report,
        )

    assert chosen == []
    assert report.transfer == {"gone": 1, "error": 1}
    # A run lists no file: its ledger is the record
    assert report.files == []


@pytest.mark.asyncio
async def test_a_dry_run_with_stop_there_plans_no_transfer(tmp_path):
    (tmp_path / "ledger").mkdir()
    (tmp_path / "ledger" / script.STOP_FILE).touch()

    report, done, _ = await _runner(
        tmp_path,
        [_candidate(sample_file_id="a"), _ambient("t0"), _ambient("t1")],
        config=_run_config(tmp_path, action=script.DRY_RUN),
        plans={"t0": script.NO_NEIGHBOUR},
    )

    assert done == []
    assert report.transfer == {}


@pytest.mark.asyncio
async def test_a_dry_runs_error_is_one_file_it_waits_for(tmp_path):
    read = AsyncMock(return_value=script.Outcome("error"))
    with patch.object(script, "_dry_one", read):
        report, _, _ = await _runner(
            tmp_path,
            [_candidate(sample_file_id="a"), _ambient("t1")],
            config=_run_config(tmp_path, action=script.DRY_RUN),
        )

    assert report.counts == {"error": 1}
    assert report.transfer_waits_for == 1


# --- Batches that waited on a recalibration ---

#: The record a refit of the pass left on a file, and the ledger's compact
#: copy of it
FITTED = {**NEW_FIT, "status": "ok", "verified": True, "quality": dict(TARGET)}


@asynccontextmanager
async def _waiting(async_session_factory, layout):
    """Three TOF files F1, F2 and F3, each holding :data:`FITTED`, and
    analysis batches of their samples.

    The modes: ``nitrate`` in its second version, whose first version
    ``nitrate v1`` is superseded, and ``other``, on the same calibration
    collection.

    :param layout: Each batch's status and samples, as ``(file, mode)``, by
        the batch's name; and its type, when not ``ANALYSIS``.
    """
    instrument = f"WaitTof{gen_test_id()[:6]}"
    ids = {key: gen_test_id() for key in ("workspace", "dataset", "coll")}
    modes = {key: gen_test_id() for key in ("nitrate v1", "nitrate", "other")}
    files = {key: gen_test_id() for key in ("F1", "F2", "F3")}
    batches = {name: gen_test_id() for name in layout}
    async with async_session_factory() as session:
        session.add_all(
            [
                Workspace(
                    workspace_id=ids["workspace"],
                    workspace_name=f"waiting {ids['workspace']}",
                    workspace_status="active",
                ),
                TargetCollection(
                    target_collection_id=ids["coll"],
                    target_collection_name=f"waiting calibrants {ids['coll']}",
                    target_collection_type="CALIBRATION",
                ),
            ]
        )
        await session.flush()
        session.add(
            Dataset(
                dataset_id=ids["dataset"],
                workspace_id=ids["workspace"],
                dataset_name="waiting",
                dataset_type="ACQUISITION",
                instrument=instrument,
            )
        )
        session.add(
            IonizationMode(
                ionization_mode_id=modes["nitrate v1"],
                ionization_mode_name=f"Nitrate {modes['nitrate v1']}",
                ionization_mode_polarity="-",
                ionization_mechanism_ids=[],
                calibration_collection_id=ids["coll"],
                version=1,
                is_active=False,
            )
        )
        await session.flush()
        session.add_all(
            [
                IonizationMode(
                    ionization_mode_id=modes["nitrate"],
                    ionization_mode_name=f"Nitrate {modes['nitrate v1']}",
                    ionization_mode_polarity="-",
                    ionization_mechanism_ids=[],
                    calibration_collection_id=ids["coll"],
                    version=2,
                    is_active=True,
                    supersedes_id=modes["nitrate v1"],
                ),
                IonizationMode(
                    ionization_mode_id=modes["other"],
                    ionization_mode_name=f"Other {modes['other']}",
                    ionization_mode_polarity="-",
                    ionization_mechanism_ids=[],
                    calibration_collection_id=ids["coll"],
                ),
            ]
        )
        for day, (key, file_id) in enumerate(files.items(), 1):
            session.add(
                SampleFile(
                    sample_file_id=file_id,
                    filename=f"{instrument}_2026.10.{day:02d}_12h00m00s_{key}",
                    instrument=instrument,
                    instrument_type="tof",
                    datetime=datetime(2026, 10, day, 12),
                    datetime_utc=datetime(2026, 10, day, 12, tzinfo=UTC),
                    length=1.0,
                    range=[10.0, 500.0],
                    polarity="-",
                    mz_calibration=FITTED,
                )
            )
        for name, (status, _, *kind) in layout.items():
            session.add(
                SampleBatch(
                    sample_batch_id=batches[name],
                    dataset_id=ids["dataset"],
                    sample_batch_name=f"waiting {name}",
                    sample_batch_type=kind[0] if kind else "ANALYSIS",
                    status=status,
                    polarity="-",
                )
            )
        await session.flush()
        for name, (_, samples, *_) in layout.items():
            for file_key, mode_key in samples:
                session.add(
                    SampleItem(
                        sample_item_id=gen_test_id(),
                        sample_batch_id=batches[name],
                        sample_file_id=files[file_key],
                        sample_item_name=f"{name} {file_key}",
                        sample_item_type="ANALYSIS",
                        ionization_mode_id=modes[mode_key],
                    )
                )
        await session.commit()

    try:
        yield {
            "files": files,
            "modes": modes,
            "batches": batches,
            "coll": ids["coll"],
            "factory": async_session_factory,
        }
    finally:
        async with async_session_factory() as session:
            await session.execute(
                delete(SampleItem).where(
                    SampleItem.sample_batch_id.in_(list(batches.values()))
                )
            )
            await session.execute(
                delete(SampleBatch).where(
                    SampleBatch.sample_batch_id.in_(list(batches.values()))
                )
            )
            await session.execute(
                delete(SampleFile).where(SampleFile.instrument == instrument)
            )
            for key in ("nitrate", "other", "nitrate v1"):
                await session.execute(
                    delete(IonizationMode).where(
                        IonizationMode.ionization_mode_id == modes[key]
                    )
                )
            await session.execute(
                delete(Dataset).where(Dataset.dataset_id == ids["dataset"])
            )
            await session.execute(
                delete(TargetCollection).where(
                    TargetCollection.target_collection_id == ids["coll"]
                )
            )
            await session.execute(
                delete(Workspace).where(Workspace.workspace_id == ids["workspace"])
            )
            await session.commit()


#: B waits on a recalibration and holds F1 and F2; C holds F1 and is at
#: ``rematch``, where the apply of F1 left it
_B_AND_C = {
    "B": ("recalibrate", [("F1", "nitrate"), ("F2", "nitrate")]),
    "C": ("rematch", [("F1", "nitrate")]),
}


def _refit(site, file_key, *, anchors=(), mode="nitrate", **update) -> list[dict]:
    """A file's refit as a run records it: the apply, naming every batch of
    the site and those at ``recalibrate``, its outcome, and its samples
    matched."""
    file_id = site["files"][file_key]
    return [
        {
            "event": "apply",
            "sample_file_id": file_id,
            "batch": 1,
            "mode_id": site["modes"][mode],
            "target": TARGET,
            "new": script._compact(FITTED),
            "batches": sorted(site["batches"].values()),
            "recalibrate": [site["batches"]["B"]],
            "anchors": None if anchors is None else list(anchors),
            **update,
        },
        {
            "event": "applied",
            "sample_file_id": file_id,
            "mode_id": site["modes"][mode],
            "target": TARGET,
            **{key: update[key] for key in ("step",) if key in update},
        },
        {"event": "matched", "sample_file_id": file_id},
    ]


def _pass(directory, *events) -> script.Ledger:
    """A ledger of the events, each ``applied`` naming the file's last apply
    (``apply_seq``), as a run writes it."""
    ledger = script.Ledger(str(directory), writable=True)
    last = {}
    for event in events:
        event = dict(event)
        if event["event"] == "applied":
            event.setdefault("apply_seq", last.get(event["sample_file_id"]))
        written = ledger.write(event)
        if written["event"] == "apply":
            last[written["sample_file_id"]] = written["seq"]
    return ledger


def _mode_target(target=TARGET, anchors=()) -> script.ModeTarget:
    return script.ModeTarget(
        mode=None, params=None, isotopes=None, target=target, anchors=list(anchors)
    )


async def _settle_waiting(tmp_path, ledger, target=None):
    """Settle the ledger, each mode's target as :func:`_mode_target` gives it
    unless ``target`` says otherwise, the rematches answered ``success``."""
    rematch = AsyncMock(return_value={"status": "success"})
    prepare = AsyncMock(return_value=target or _mode_target())
    with (
        patch.object(script, "prepare_target", prepare),
        patch.object(script, "rematch_batch", rematch),
        patch.object(script, "fresh_in_progress", AsyncMock(return_value=0)),
    ):
        result = await script.settle(_run_config(tmp_path), ledger)
    result["rematched"] = [c.kwargs["sample_batch_id"] for c in rematch.await_args_list]
    result["prepared"] = prepare
    return result


async def _statuses_of(site) -> dict[str, str]:
    async with site["factory"]() as session:
        return {
            name: (await session.get(SampleBatch, batch_id)).status
            for name, batch_id in site["batches"].items()
        }


@pytest.mark.asyncio
async def test_a_batch_whose_every_file_the_pass_refit_is_rematched(
    async_session_factory, tmp_path
):
    async with _waiting(async_session_factory, _B_AND_C) as site:
        b, c = site["batches"]["B"], site["batches"]["C"]
        ledger = _pass(tmp_path, *_refit(site, "F1"), *_refit(site, "F2"))

        result = await _settle_waiting(tmp_path, ledger)

        # B owes no recalibration: it is rematched with C, which was not
        # waiting on one and is rematched as before
        assert sorted(result["rematched"]) == sorted([b, c])
        assert (await _statuses_of(site))["B"] == "rematch"
        assert result["recalibrations_satisfied"] == 1
        assert result["left_at_recalibrate"] == []
        (lowered,) = [e for e in _whole(ledger) if e["event"] == "lowered"]
        assert lowered["batches"] == [b]
        assert ledger.lowered_after(0) == {b}
        # The target is read at the mode's current version, once
        result["prepared"].assert_awaited_once()
        assert result["prepared"].await_args.args[0] == site["modes"]["nitrate"]


def _f3(site, story) -> list[dict]:
    """What the ledger holds of F3, by what the pass did to it."""
    file_id = site["files"]["F3"]
    base = {"sample_file_id": file_id, "mode_id": site["modes"]["nitrate"]}
    refit = _refit(site, "F3")
    return {
        "kept": [{"event": "kept", **base, "target": TARGET}],
        "skipped": [{"event": "skipped", **base, "target": TARGET}],
        "on target already": [],
        "transferred": _refit(site, "F3", step=script.TRANSFER_STEP),
        "open": [refit[0]],
        "applied, then a later apply left open": [*refit, refit[0]],
        "rolled back": [*refit, {"event": "rollback", **base, "apply_seq": 1}],
        "applied": refit,
        "closed by a later run": [refit[0], {**refit[1], "reconciled": True}],
        "applied before this change": _refit(site, "F3", anchors=None),
        "fitted in a mode gone since": _refit(site, "F3", mode_id=gen_test_id()),
    }[story]


@pytest.mark.parametrize(
    ("story", "satisfied"),
    [
        ("kept", False),
        ("skipped", False),
        ("on target already", False),
        ("transferred", False),
        ("open", False),
        ("applied, then a later apply left open", False),
        ("rolled back", False),
        # Recorded no anchors: the fit cannot be told to be on today's bar
        ("applied before this change", False),
        ("fitted in a mode gone since", False),
        ("applied", True),
        ("closed by a later run", True),
    ],
)
@pytest.mark.asyncio
async def test_a_file_the_pass_did_not_refit_keeps_its_batch_waiting(
    async_session_factory, tmp_path, story, satisfied
):
    layout = {
        "B": (
            "recalibrate",
            [("F1", "nitrate"), ("F2", "nitrate"), ("F3", "nitrate")],
        ),
        # Not waiting on a recalibration: neither judged nor named
        "C": ("ready", [("F1", "nitrate"), ("F3", "nitrate")]),
    }
    async with _waiting(async_session_factory, layout) as site:
        b = site["batches"]["B"]
        ledger = _pass(
            tmp_path, *_refit(site, "F1"), *_refit(site, "F2"), *_f3(site, story)
        )

        result = await _settle_waiting(tmp_path, ledger)

        statuses = await _statuses_of(site)
        status = statuses["B"]
        assert statuses["C"] == "ready"
        if satisfied:
            assert (status, result["rematched"]) == ("rematch", [b])
            assert result["left_at_recalibrate"] == []
        else:
            assert (status, result["rematched"]) == ("recalibrate", [])
            assert result["recalibrations_satisfied"] == 0
            assert result["left_at_recalibrate"] == [
                {"sample_batch_id": b, "refitted": 2, "files": 3}
            ]
            assert not [e for e in _whole(ledger) if e["event"] == "lowered"]


@pytest.mark.parametrize(
    ("story", "left"),
    [
        # B reads F1 in another mode than the one it was fitted in
        ("another mode", [{"refitted": 1, "files": 2}]),
        # Its sample of F1 still under the mode's first version: the rematch
        # moves it onto the second, which F1 was fitted in
        ("an earlier version of the mode", []),
        # A file with a sample of no mode
        ("a sample of no mode", [{"refitted": 1, "files": 2}]),
        # B holds two samples of F1, one in the mode F1 was fitted in
        ("a second sample in another mode", [{"refitted": 1, "files": 2}]),
    ],
)
@pytest.mark.asyncio
async def test_a_file_counts_only_in_the_mode_it_was_fitted_in(
    async_session_factory, tmp_path, story, left
):
    mode = {
        "another mode": "other",
        "an earlier version of the mode": "nitrate v1",
        "a sample of no mode": None,
        "a second sample in another mode": "nitrate",
    }[story]
    layout = {"B": ("recalibrate", [("F1", "nitrate"), ("F2", "nitrate")])}
    async with _waiting(async_session_factory, layout) as site:
        b = site["batches"]["B"]
        async with async_session_factory() as session:
            (item,) = (
                await session.execute(
                    select(SampleItem).where(
                        SampleItem.sample_batch_id == b,
                        SampleItem.sample_file_id == site["files"]["F1"],
                    )
                )
            ).scalars()
            item.ionization_mode_id = site["modes"][mode] if mode else None
            if story == "a second sample in another mode":
                session.add(
                    SampleItem(
                        sample_item_id=gen_test_id(),
                        sample_batch_id=b,
                        sample_file_id=site["files"]["F1"],
                        sample_item_name="B F1, other",
                        sample_item_type="ANALYSIS",
                        ionization_mode_id=site["modes"]["other"],
                    )
                )
            await session.commit()
        ledger = _pass(tmp_path, *_refit(site, "F1"), *_refit(site, "F2"))

        result = await _settle_waiting(tmp_path, ledger)

        assert result["left_at_recalibrate"] == [
            {"sample_batch_id": b, **entry} for entry in left
        ]
        expected = "recalibrate" if left else "rematch"
        assert (await _statuses_of(site))["B"] == expected


@pytest.mark.parametrize(
    "change",
    [
        "the collection's isotopes",
        "the optional anchors",
        "the record, by another apply",
        "the node version",
        "an unreadable target",
    ],
)
@pytest.mark.asyncio
async def test_a_collection_edited_since_the_fit_keeps_the_batch_waiting(
    async_session_factory, tmp_path, change
):
    layout = {"B": ("recalibrate", [("F1", "nitrate"), ("F2", "nitrate")])}
    async with _waiting(async_session_factory, layout) as site:
        ledger = _pass(tmp_path, *_refit(site, "F1"), *_refit(site, "F2"))
        target = _mode_target()
        if change == "the collection's isotopes":
            target = _mode_target(
                {**TARGET, "collection": {"id": "c1", "isotopes_sha256": "new"}}
            )
        elif change == "the optional anchors":
            target = _mode_target(anchors=["a new anchor"])
        elif change == "the node version":
            target = _mode_target(
                {**TARGET, "node_version": TOF_CALIBRATION_NODE_VERSION + 1}
            )
        elif change == "the record, by another apply":
            async with async_session_factory() as session:
                stored = await session.get(SampleFile, site["files"]["F1"])
                stored.mz_calibration = {**FITTED, "par": [1.0, 2.0]}
                await session.commit()
        prepare = AsyncMock(side_effect=OSError("collection unreadable"))
        with ExitStack() as stack:
            if change == "an unreadable target":
                stack.enter_context(patch.object(script, "prepare_target", prepare))
                stack.enter_context(patch.object(script, "rematch_batch", AsyncMock()))
                stack.enter_context(
                    patch.object(script, "fresh_in_progress", AsyncMock(return_value=0))
                )
                result = await script.settle(_run_config(tmp_path), ledger)
            else:
                result = await _settle_waiting(tmp_path, ledger, target)

        assert (await _statuses_of(site))["B"] == "recalibrate"
        assert result["recalibrations_satisfied"] == 0
        # Named only while one of its files still counts as re-fitted
        named = [{"sample_batch_id": site["batches"]["B"], "refitted": 1, "files": 2}]
        expected = named if change == "the record, by another apply" else []
        assert result["left_at_recalibrate"] == expected


@pytest.mark.parametrize("first", ["the fitted mode", "another mode"])
def test_a_file_counts_only_when_each_of_its_samples_is_in_the_fitted_mode(first):
    """In whichever order the batch's samples are read."""
    samples = [("F1", "m1"), ("F1", "m2")]
    if first == "another mode":
        samples.reverse()
    waiting = {"B": [*samples, ("F2", "m1")]}

    done, left = script.judge_waiting(waiting, {"F1": "m1", "F2": "m1"})

    assert done == []
    assert left == [{"sample_batch_id": "B", "refitted": 1, "files": 2}]
    assert script.judge_waiting({"B": [("F2", "m1")]}, {"F2": "m1"}) == (["B"], [])


@pytest.mark.asyncio
async def test_a_batch_moved_off_recalibrate_meanwhile_is_left_alone(
    async_session_factory, tmp_path
):
    """Read at ``recalibrate``, then taken by a person's run before the write:
    the write is only over ``recalibrate``."""
    layout = {"B": ("processing", [("F1", "nitrate"), ("F2", "nitrate")])}
    async with _waiting(async_session_factory, layout) as site:
        b = site["batches"]["B"]
        ledger = _pass(tmp_path, *_refit(site, "F1"), *_refit(site, "F2"))
        files = site["files"]
        read = {b: [(files["F1"], site["modes"]["nitrate"])] * 1}
        read[b].append((files["F2"], site["modes"]["nitrate"]))
        with patch.object(script, "_waiting_samples", AsyncMock(return_value=read)):
            result = await _settle_waiting(tmp_path, ledger)

        assert (await _statuses_of(site))["B"] == "processing"
        assert result["recalibrations_satisfied"] == 0
        assert not [e for e in _whole(ledger) if e["event"] == "lowered"]


@pytest.mark.asyncio
async def test_a_batch_waiting_on_files_the_pass_never_touched_is_not_named(
    async_session_factory, tmp_path
):
    """Only the batches that hold a file the pass applied a fit to are
    judged, and named only when one of their files counts."""
    layout = {
        "B": ("recalibrate", [("F1", "nitrate")]),
        "D": ("recalibrate", [("F3", "nitrate")]),
    }
    async with _waiting(async_session_factory, layout) as site:
        apply = _refit(site, "F1")
        apply[0]["batches"] = [site["batches"]["B"]]
        ledger = _pass(tmp_path, *apply)

        result = await _settle_waiting(tmp_path, ledger)

        statuses = await _statuses_of(site)
        assert (statuses["B"], statuses["D"]) == ("rematch", "recalibrate")
        assert result["left_at_recalibrate"] == []


@pytest.mark.parametrize(
    ("f3", "would_satisfy", "would_leave"),
    [
        # F3 the dry run would keep: B would wait on it
        (None, 0, [{"refitted": 2, "files": 3}]),
        # F3 a dry run would refit too
        ("would refit", 1, []),
        # F3 an earlier run of the ledger re-fitted
        ("in the ledger", 1, []),
    ],
)
@pytest.mark.asyncio
async def test_a_dry_run_says_which_waiting_batches_a_run_would_satisfy(
    async_session_factory, tmp_path, f3, would_satisfy, would_leave
):
    layout = {
        "B": (
            "recalibrate",
            [("F1", "nitrate"), ("F2", "nitrate"), ("F3", "nitrate")],
        ),
        "C": ("ready", [("F1", "nitrate")]),
        # The file's own batch: not one a recalibration of it leaves waiting
        "A": ("recalibrate", [("F1", "nitrate")], "ACQUISITION"),
    }
    async with _waiting(async_session_factory, layout) as site:
        files, nitrate = site["files"], site["modes"]["nitrate"]
        if f3 == "in the ledger":
            _pass(tmp_path / "ledger", *_refit(site, "F3"))
        ledger = script.Ledger(str(tmp_path / "ledger"), writable=False)
        would_refit = {files["F1"]: nitrate, files["F2"]: nitrate}
        if f3 == "would refit":
            would_refit[files["F3"]] = nitrate
        before = list(ledger.events)

        with patch.object(
            script, "prepare_target", AsyncMock(return_value=_mode_target())
        ):
            plan = await script.dry_pending(ledger, would_refit)

        b = site["batches"]["B"]
        assert plan == {
            "batches": 1,
            "would_satisfy": would_satisfy,
            "would_leave": [{"sample_batch_id": b, **e} for e in would_leave],
        }
        # It writes nothing
        statuses = await _statuses_of(site)
        assert (statuses["B"], statuses["C"]) == ("recalibrate", "ready")
        assert statuses["A"] == "recalibrate"
        assert script.Ledger(str(tmp_path / "ledger"), writable=False).events == (
            before
        )


@pytest.mark.asyncio
async def test_a_dry_run_judges_the_files_it_would_apply_a_fit_to(tmp_path):
    candidates = [_candidate(sample_file_id="a"), _candidate(sample_file_id="b")]
    outcomes = {"a": "would apply ok", "b": "would keep its ok record"}

    async def read(candidate, target, config, report):
        if outcomes[candidate.sample_file_id] == "would apply ok":
            report.would_refit[candidate.sample_file_id] = "m1"
        return script.Outcome(outcomes[candidate.sample_file_id])

    plan = {"batches": 2, "would_satisfy": 1, "would_leave": []}
    with (
        patch.object(script, "select_candidates", AsyncMock(return_value=candidates)),
        patch.object(script, "_targets", AsyncMock(return_value={"m1": _target()})),
        patch.object(script, "_dry_one", read),
        patch.object(script, "dry_pending", AsyncMock(return_value=plan)) as pending,
        patch.object(script, "fresh_in_progress", AsyncMock(return_value=0)),
        patch.object(script, "_refit_ready", lambda filename: None),
    ):
        report = await script.run_runner(_run_config(tmp_path, action=script.DRY_RUN))

    assert pending.await_args.args[1] == {"a": "m1"}
    assert report.recalibrate == plan
    assert report.as_dict()["recalibrate"] == plan


def test_the_summary_names_the_batches_left_waiting():
    settle = {
        **_CLEAN_SETTLE,
        "recalibrations_satisfied": 1,
        "left_at_recalibrate": [
            {"sample_batch_id": "b1", "refitted": 2, "files": 3},
            {"sample_batch_id": "b2", "refitted": 0, "files": 1},
        ],
    }
    lines = _logged(script.Report(action=script.RUN, instrument="x", settle=settle))
    assert lines[-2:] == [
        "  Satisfied 1 pending recalibration(s); 2 batch(es) still at recalibrate "
        "hold a file the pass re-fitted: b1 (2 of 3 files), b2 (0 of 1 files)",
        "=" * 80,
    ]
    none_left = _logged(
        script.Report(
            action=script.RUN,
            instrument="x",
            settle={**_CLEAN_SETTLE, "left_at_recalibrate": []},
        )
    )
    assert none_left[-2] == (
        "  Satisfied 0 pending recalibration(s); 0 batch(es) still at recalibrate "
        "hold a file the pass re-fitted"
    )


def test_the_dry_runs_summary_says_what_a_run_would_do_to_waiting_batches():
    report = script.Report(
        action=script.DRY_RUN,
        instrument="x",
        recalibrate={
            "batches": 3,
            "would_satisfy": 2,
            "would_leave": [{"sample_batch_id": "b1", "refitted": 2, "files": 3}],
        },
    )
    assert (
        "  analysis batches at recalibrate holding a file it would refit: 3; a run "
        "would satisfy 2 and leave 1: b1 (2 of 3 files)"
    ) in _logged(report)
    # A run's summary has no such line
    assert not [
        line
        for line in _logged(script.Report(action=script.RUN, instrument="x"))
        if "would refit" in line
    ]


def test_a_runs_settles_keep_the_last_batches_left_waiting():
    first = {"recalibrations_satisfied": 2, "left_at_recalibrate": [{"b": 1}]}
    second = {"recalibrations_satisfied": 1, "left_at_recalibrate": []}
    merged = script._merge_settle(script._merge_settle(None, first), second)
    assert merged == {"recalibrations_satisfied": 3, "left_at_recalibrate": []}


@pytest.mark.asyncio
async def test_a_target_records_the_collections_optional_anchors(
    async_session_factory,
):
    async with _waiting(async_session_factory, {}) as site:
        anchors = AsyncMock(return_value=["a1", "a2"])
        with (
            patch.object(script, "optional_anchor_ids", anchors),
            patch.object(
                script,
                "_collection_isotopes",
                AsyncMock(side_effect=[object(), None]),
            ),
            patch.object(script, "calibration_isotopes_sha256", lambda i: "sha"),
            patch.object(
                script,
                "calibration_params_factory",
                lambda filename: SimpleNamespace(model_dump=dict),
            ),
            patch.object(script, "CalibrationFitParams", lambda **params: params),
        ):
            fitted = await script.prepare_target(site["modes"]["nitrate"], "f")
            none = await script.prepare_target(site["modes"]["nitrate"], "f")

    assert fitted.anchors == ["a1", "a2"]
    anchors.assert_awaited_once_with(site["coll"])
    # A mode whose collection offers nothing has nothing to fit against
    assert (none.target, none.anchors) == (None, None)


@pytest.mark.asyncio
async def test_a_target_holds_the_exponent_of_the_files_instrument(
    async_session_factory, filestore
):
    """Read from the instrument's row as the run prepares its modes: in the
    parameters each fit is made with, and in the target a file is due under.
    Without a value the target is as it was before there could be one."""
    instrument = Instrument(
        instrument_id=gen_test_id(),
        name=f"RecalTof{gen_test_id()[:6]}",
        instrument_type="tof",
        tof_fixed_p3=0.50003,
    )
    filename = f"{instrument.name}_2026.10.20_12h00m00s_x"
    path = filestore / instrument.name / "2026.10.20" / filename
    path.mkdir(parents=True)
    (path / ".props").write_text(json.dumps({"instrument_type": "tof"}))
    async with async_session_factory() as session:
        session.add(instrument)
        await session.commit()
    try:
        async with _waiting(async_session_factory, {}) as site:
            with (
                patch.object(
                    script, "_collection_isotopes", AsyncMock(return_value=object())
                ),
                patch.object(script, "calibration_isotopes_sha256", lambda i: "sha"),
            ):
                mode_id = site["modes"]["nitrate"]
                fixed = await script.prepare_target(mode_id, filename)
                async with async_session_factory() as session:
                    row = await session.get(Instrument, instrument.instrument_id)
                    row.tof_fixed_p3 = None
                    await session.commit()
                root = await script.prepare_target(mode_id, filename)
    finally:
        async with async_session_factory() as session:
            await session.execute(
                delete(Instrument).where(
                    Instrument.instrument_id == instrument.instrument_id
                )
            )
            await session.commit()

    assert fixed.params.fixed_p3 == fixed.target["fixed_p3"] == 0.50003
    assert root.params.fixed_p3 is None
    assert root.target == {
        "collection": {"id": site["coll"], "isotopes_sha256": "sha"},
        "node_version": TOF_CALIBRATION_NODE_VERSION,
    }
    assert fixed.target == {**root.target, "fixed_p3": 0.50003}


@pytest.mark.asyncio
async def test_an_apply_records_the_anchors_its_target_was_prepared_with(
    filestore, tmp_path
):
    write_file(filestore, APPLIED)
    stored = {**FIT_OK, "status": "ok", "verified": True}
    target = _target()
    target.anchors = ["a1"]
    ledger = script.Ledger(str(tmp_path / "ledger"), writable=True)
    candidate = _candidate({**APPLIED, "verified": True})
    *patches, _ = _node(FIT_OK, stored, turn=_row(candidate.record, candidate.range))
    with ExitStack() as stack:
        for each in patches:
            stack.enter_context(each)
        await script.run_file(
            candidate, target, ledger, 7, script.audit.DEFAULT_BAND_EDGES
        )

    assert _whole(ledger)[0]["anchors"] == ["a1"]


@pytest.mark.asyncio
async def test_a_rollback_gives_a_lowered_batch_its_recalibration_back(
    filestore, tmp_path
):
    """b2 waited on a recalibration, the pass satisfied it and settle
    rematched it, so it reads ``ready``. Rolling the file back takes the fit
    back: b2 owes the recalibration again. b1, lowered before the apply,
    owes nothing for it."""
    ledger = script.Ledger(str(tmp_path / "ledger"), writable=True)
    ledger.write({"event": "lowered", "batches": ["b1"]})
    event, _ = await _apply_event(filestore, ledger, recalibrate=["b2"])
    row = _applied_file(ledger, event)
    ledger.write({"event": "lowered", "batches": ["b2", "b9"]})
    stack, mocks = _controllers(
        row, [("b1", "ANALYSIS", "ready"), ("b2", "ANALYSIS", "ready")]
    )
    with stack:
        outcome = await script.rollback_file(event, ledger)

    assert outcome.kind == "rolled_back"
    assert _statuses(mocks) == [
        ("processing", ["b1", "b2"], False),
        ("recalibrate", ["b2"], False),
        ("rematch", ["b1", "b2"], True),
    ]
    assert _whole(ledger)[-1]["recalibrate_again"] == ["b2"]


@pytest.mark.asyncio
async def test_an_apply_put_back_gives_no_lowered_batch_a_recalibration(
    filestore, tmp_path
):
    """A put-back restores what the file had before an apply that never
    landed, so a batch lowered since owes nothing for it."""
    ledger = script.Ledger(str(tmp_path / "ledger"), writable=True)
    event, _ = await _apply_event(filestore, ledger)
    ledger.write({"event": "lowered", "batches": ["b2"]})
    row = _Row(
        sample_file_id="f1",
        filename=FILENAME,
        mz_calibration=copy.deepcopy(event["before"]["record"]),
        range=[10.0, 300.0],
    )
    stack, mocks = _controllers(
        row, [("b1", "ANALYSIS", "ready"), ("b2", "ANALYSIS", "ready")]
    )
    with stack:
        assert await script.close_open_apply(event, ledger) == "restored"

    assert [status for status, _, _ in _statuses(mocks)] == ["processing", "rematch"]


# --- The processing status of a file the runner calibrated ---

#: What ingest left on a file it could not calibrate: a mode without
#: calibrants, before calibration transfer existed
NOT_MZ = (
    "Not m/z calibrated: its mode has no calibration collection. Matching needs "
    "a verified m/z calibration. Matching and peak assignment were skipped."
)
AT_INGEST = datetime(2026, 10, 20, 13, tzinfo=UTC)
FAILED_AT_INGEST = {
    "processing_status": "calibration_failed",
    "processing_detail": NOT_MZ,
    "processing_updated_utc": AT_INGEST,
}
NO_STATUS = {
    "processing_status": None,
    "processing_detail": None,
    "processing_updated_utc": None,
}


async def _settle(tmp_path, ledger, row, samples=("s1",), match=None):
    """:func:`script.settle` over the ledger, the file's row answered, its
    acquisition samples ``samples``, and its processing status written to
    the row.

    :return: The settle's counts, and the mocks (:func:`_controllers`)
    """
    stack, mocks = _controllers(row, [])
    with (
        stack,
        patch.object(script, "realign_acquisition_batches", AsyncMock(return_value={})),
        patch.object(
            script, "_acquisition_samples", AsyncMock(return_value=list(samples))
        ),
        patch.object(script, "match_compute_sample", match or AsyncMock()),
        patch.object(script, "satisfy_pending", AsyncMock(return_value=(0, []))),
        patch.object(script, "_batches_at_rematch", AsyncMock(return_value=[])),
        patch.object(script, "fresh_in_progress", AsyncMock(return_value=0)),
    ):
        result = await script.settle(_run_config(tmp_path), ledger)
    return result, mocks


def _written(mocks) -> list[str]:
    """The statuses :func:`script.settle` wrote, in turn."""
    return [
        call.args[1].value for call in mocks["record_processing_status"].await_args_list
    ]


def _matched(ledger) -> dict:
    (matched,) = [e for e in _whole(ledger) if e["event"] == "matched"]
    return matched


def _rollback(ledger, row) -> tuple[dict, ExitStack, dict]:
    """What a rollback of the file's last apply needs: the apply event, and
    the controllers answered (:func:`_controllers`)."""
    (event,) = script.rollback_events(ledger, (f"file:{row.sample_file_id}",))
    stack, mocks = _controllers(row, [("b1", "ANALYSIS", "ready")])
    return event, stack, mocks


@pytest.mark.parametrize(
    "processing", [FAILED_AT_INGEST, NO_STATUS], ids=["failed", "none"]
)
@pytest.mark.asyncio
async def test_a_transferred_file_reads_done_and_a_rollback_gives_its_status_back(
    filestore, tmp_path, processing
):
    """A file ingest left uncalibrated reads ``done`` with the transfer's note
    once the transfer step and the settle ran; the rollback gives it what it
    had, none included."""
    _, ledger, row, _, _ = await _transfer(filestore, tmp_path, processing=processing)
    (apply,) = [e for e in _whole(ledger) if e["event"] == "apply"]
    assert apply["before"]["processing"] == {
        "status": processing["processing_status"],
        "detail": processing["processing_detail"],
        "updated_utc": processing["processing_updated_utc"]
        and processing["processing_updated_utc"].isoformat(),
    }

    await _settle(tmp_path, ledger, row)

    note = script.tof_transfer.transfer_note(row.mz_calibration)
    assert note.startswith("m/z calibration transferred from two neighbouring")
    assert row.processing_status == "done"
    assert row.processing_detail == (f"Matched 1 sample. {note} {script.RECALIBRATED}")
    assert _matched(ledger)["processing"] == {
        "status": "done",
        "detail": row.processing_detail,
    }
    assert _matched(ledger)["apply_seq"] == apply["seq"]

    event, stack, mocks = _rollback(ledger, row)
    with stack:
        outcome = await script.rollback_file(event, ledger)

    assert outcome.kind == "rolled_back"
    assert row.processing_status == processing["processing_status"]
    assert row.processing_detail == processing["processing_detail"]
    assert row.processing_updated_utc == processing["processing_updated_utc"]
    rollback = _whole(ledger)[-1]
    assert rollback["processing"] == {"put_back": apply["before"]["processing"]}
    mocks["record_processing_status"].assert_not_awaited()
    # The rollback's own settle matches the file again and writes nothing
    _, again = await _settle(tmp_path, ledger, row)
    again["record_processing_status"].assert_not_awaited()
    assert row.processing_status == processing["processing_status"]


@pytest.mark.asyncio
async def test_a_refitted_file_reads_done_after_the_settle(filestore, tmp_path):
    write_file(filestore, CONVERTER, offset=CUT, peaks_on_axis=True)
    old = {**CONVERTER, "status": "unfitted"}
    stored = {**FIT_OK, "status": "ok", "verified": True}
    turn = _row(old, processing_status="calibration_failed", detail=NOT_MZ)
    turn.processing_updated_utc = AT_INGEST

    outcome, ledger, _ = await _run_file(
        tmp_path, _candidate(old), FIT_OK, stored, turn
    )
    row = _Row(
        sample_file_id="f1",
        filename=FILENAME,
        mz_calibration=stored,
        range=[10.0, 300.0],
        **FAILED_AT_INGEST,
    )
    await _settle(tmp_path, ledger, row, samples=("s1", "s2"))

    assert outcome.kind == "ok"
    apply = _whole(ledger)[0]
    assert apply["before"]["processing"] == {
        "status": "calibration_failed",
        "detail": NOT_MZ,
        "updated_utc": AT_INGEST.isoformat(),
    }
    assert row.processing_status == "done"
    assert row.processing_detail == f"Matched 2 samples. {script.RECALIBRATED}"

    event, stack, _ = _rollback(ledger, row)
    with stack:
        await script.rollback_file(event, ledger)

    assert (row.processing_status, row.processing_detail) == (
        "calibration_failed",
        NOT_MZ,
    )
    assert row.processing_updated_utc == AT_INGEST


#: A refit below the quality bar, as the node records it
POOR = {
    **FIT_OK,
    "status": "poor",
    "quality_issues": [
        {"code": "residual", "message": "The fit's residual is 6.1 ppm."}
    ],
}


@pytest.mark.parametrize(
    ("verified", "status", "detail", "matched"),
    [
        (
            False,
            "calibration_failed",
            "The m/z calibration is below the quality bar: The fit's residual "
            "is 6.1 ppm. Matching and peak assignment were skipped.",
            [],
        ),
        (
            True,
            "done",
            "Matched 1 sample. The m/z calibration is below the quality bar: "
            "The fit's residual is 6.1 ppm.",
            ["s1"],
        ),
    ],
    ids=["unverified", "verified"],
)
@pytest.mark.asyncio
async def test_a_refit_below_the_bar_reads_as_ingest_would_end_its_run(
    tmp_path, verified, status, detail, matched
):
    ledger = _ledger(
        tmp_path,
        {"event": "apply", "sample_file_id": "f1", "before": {}},
        {"event": "applied", "sample_file_id": "f1", "apply_seq": 1},
    )
    row = _Row(
        sample_file_id="f1",
        filename=FILENAME,
        mz_calibration={**POOR, "verified": verified},
        **FAILED_AT_INGEST,
    )

    _, mocks = await _settle(tmp_path, ledger, row)

    assert row.processing_status == status
    assert row.processing_detail == f"{detail} {script.RECALIBRATED}"
    assert _matched(ledger)["matched"] == matched
    assert _written(mocks) == [status]


@pytest.mark.asyncio
async def test_a_file_whose_samples_match_raises_reads_failed(tmp_path):
    ledger = _ledger(
        tmp_path,
        {"event": "apply", "sample_file_id": "f1", "before": {}},
        {"event": "applied", "sample_file_id": "f1", "apply_seq": 1},
    )
    row = _Row(
        sample_file_id="f1",
        filename=FILENAME,
        mz_calibration={**FIT_OK, "status": "ok", "verified": True},
        **FAILED_AT_INGEST,
    )

    async def match(**kw):
        if kw["sample_item_id"] == "s1":
            raise ValueError("no peaks")

    result, _ = await _settle(tmp_path, ledger, row, samples=("s1", "s2"), match=match)

    assert result["failed"] == 1
    assert row.processing_status == "failed"
    assert row.processing_detail == (
        "The m/z calibration was applied, but matching failed for 1 of its 2 "
        f"samples: ValueError: no peaks. {script.RECALIBRATED}"
    )
    assert _matched(ledger)["processing"]["status"] == "failed"


@pytest.mark.asyncio
async def test_a_file_gone_or_rolled_back_gets_no_status_from_the_settle(tmp_path):
    ledger = _ledger(
        tmp_path,
        {"event": "applied", "sample_file_id": "gone"},
        {"event": "rollback", "sample_file_id": "f1", "apply_seq": 1},
    )
    row = _Row(
        sample_file_id="f1",
        filename=FILENAME,
        mz_calibration={**FIT_OK, "status": "ok", "verified": True},
        **FAILED_AT_INGEST,
    )
    stack, mocks = _controllers(row, [])
    mocks["_file_state"].side_effect = lambda i: None if i == "gone" else row
    with (
        stack,
        patch.object(script, "realign_acquisition_batches", AsyncMock(return_value={})),
        patch.object(script, "_acquisition_samples", AsyncMock(return_value=["s1"])),
        patch.object(script, "match_compute_sample", AsyncMock()) as match,
        patch.object(script, "satisfy_pending", AsyncMock(return_value=(0, []))),
        patch.object(script, "_batches_at_rematch", AsyncMock(return_value=[])),
        patch.object(script, "fresh_in_progress", AsyncMock(return_value=0)),
    ):
        await script.settle(_run_config(tmp_path), ledger)

    # The rolled-back file is matched again, and keeps the status it was given
    match.assert_awaited_once()
    mocks["record_processing_status"].assert_not_awaited()
    assert row.processing_status == "calibration_failed"
    assert all("processing" not in e for e in _whole(ledger))


def _claimed(stalled: bool) -> dict:
    """A row ingest claimed after the apply (a reprocess from the Raw files
    view), the claim fresh or stalled."""
    now = datetime.now(UTC)
    return {
        "processing_status": "queued",
        "processing_detail": None,
        "processing_updated_utc": (
            now - script.STALLED_AFTER - timedelta(hours=1) if stalled else now
        ),
    }


@pytest.mark.parametrize("stalled", [False, True], ids=["fresh", "stalled"])
@pytest.mark.asyncio
async def test_a_file_ingest_claimed_since_its_apply_keeps_its_status(
    tmp_path, stalled
):
    """A file ingest is processing at the settle keeps the live run's status,
    which a finished one would release; the ledger says why, and a rollback
    then leaves the row too. A stalled claim has no run behind it."""
    before = {"status": "calibration_failed", "detail": NOT_MZ, "updated_utc": None}
    ledger = _ledger(
        tmp_path,
        {"event": "apply", "sample_file_id": "f1", "before": {"processing": before}},
        {"event": "applied", "sample_file_id": "f1", "apply_seq": 1},
    )
    claimed = _claimed(stalled)
    row = _Row(
        sample_file_id="f1",
        filename=FILENAME,
        mz_calibration={**FIT_OK, "status": "ok", "verified": True},
        **claimed,
    )

    _, mocks = await _settle(tmp_path, ledger, row)

    matched = _matched(ledger)
    if stalled:
        assert _written(mocks) == ["done"]
        assert "processing_left" not in matched
        return
    mocks["record_processing_status"].assert_not_awaited()
    assert (row.processing_status, row.processing_updated_utc) == (
        "queued",
        claimed["processing_updated_utc"],
    )
    assert matched["processing_left"] == script.BEING_PROCESSED
    assert "processing" not in matched

    (apply,) = [e for e in _whole(ledger) if e["event"] == "apply"]
    stack, mocks = _controllers(row, [])
    with stack:
        processing = await script.put_back_processing(apply, ledger)

    assert processing == {"left": script.NO_PROCESSING_WRITTEN}
    mocks["restore_processing_status"].assert_not_awaited()
    assert row.processing_status == "queued"


@pytest.mark.parametrize("stalled", [False, True], ids=["fresh", "stalled"])
@pytest.mark.asyncio
async def test_a_rollback_leaves_the_status_of_a_file_ingest_is_processing(
    tmp_path, stalled
):
    """The settle wrote a status, and ingest claimed the file since: the
    rollback leaves the live run's status, which it would otherwise
    overwrite and release. A stalled claim is written over."""
    before = {"status": "calibration_failed", "detail": NOT_MZ, "updated_utc": None}
    ledger = _ledger(
        tmp_path,
        {"event": "apply", "sample_file_id": "f1", "before": {"processing": before}},
        {"event": "applied", "sample_file_id": "f1", "apply_seq": 1},
        {
            "event": "matched",
            "sample_file_id": "f1",
            "apply_seq": 1,
            "processing": {"status": "done", "detail": None},
        },
    )
    row = _Row(sample_file_id="f1", filename=FILENAME, **_claimed(stalled))
    (apply,) = [e for e in _whole(ledger) if e["event"] == "apply"]
    stack, mocks = _controllers(row, [])
    with stack:
        processing = await script.put_back_processing(apply, ledger)

    if stalled:
        assert processing == {"put_back": before}
        assert row.processing_status == "calibration_failed"
        return
    assert processing == {"left": script.BEING_PROCESSED}
    mocks["restore_processing_status"].assert_not_awaited()
    assert row.processing_status == "queued"


@pytest.mark.parametrize(
    "record",
    [
        None,
        {**FIT_OK, "status": "ok", "verified": True},
        {**POOR, "verified": True},
        {**POOR, "verified": False},
        {**CONVERTER, "status": "failed", "verified": False, "error": "no peaks"},
        {**CONVERTER, "status": "unfitted"},
    ],
)
@pytest.mark.parametrize("failed", [{}, {"s1": "ValueError: no peaks"}])
@pytest.mark.parametrize("matched", [0, 1])
def test_the_runner_writes_no_status_in_progress(record, failed, matched):
    """One in progress would make the runner's own guards read the file as
    the live ingest's."""
    status, detail = script.recalibrated_outcome(record, 1, matched, failed)

    assert status not in script.IN_PROGRESS
    assert detail.endswith(script.RECALIBRATED)


@pytest.mark.asyncio
async def test_a_rollback_of_an_apply_from_an_earlier_runner_leaves_the_status(
    filestore, tmp_path
):
    """Its ``before`` holds no processing status: the one the settle wrote
    stays, and the ledger says why."""
    ledger = script.Ledger(str(tmp_path / "ledger"), writable=True)
    event, _ = await _apply_event(filestore, ledger)
    row = _applied_file(ledger, event)
    row.processing_status, row.processing_detail = "done", "Matched 1 sample."
    ledger.write(
        {
            "event": "matched",
            "sample_file_id": "f1",
            "apply_seq": event["seq"],
            "processing": {"status": "done", "detail": "Matched 1 sample."},
        }
    )
    stack, mocks = _controllers(row, _BATCHES)
    with stack:
        outcome = await script.rollback_file(event, ledger)

    assert outcome.kind == "rolled_back"
    mocks["restore_processing_status"].assert_not_awaited()
    assert row.processing_status == "done"
    assert _whole(ledger)[-1]["processing"] == {"left": script.NO_PROCESSING_BEFORE}


@pytest.mark.asyncio
async def test_a_rollback_before_any_settle_leaves_the_status(filestore, tmp_path):
    """The runner wrote no status over the file's: it still holds its own."""
    ledger = script.Ledger(str(tmp_path / "ledger"), writable=True)
    before = {"status": "calibration_failed", "detail": NOT_MZ, "updated_utc": None}
    event, _ = await _apply_event(filestore, ledger, processing=before)
    row = _applied_file(ledger, event)
    # The settle of an earlier apply of the file wrote one: not this apply's
    ledger.write(
        {
            "event": "matched",
            "sample_file_id": "f1",
            "apply_seq": 0,
            "processing": {"status": "done", "detail": None},
        }
    )
    row.processing_status, row.processing_detail = "calibration_failed", NOT_MZ
    stack, mocks = _controllers(row, _BATCHES)
    with stack:
        await script.rollback_file(event, ledger)

    mocks["restore_processing_status"].assert_not_awaited()
    assert _whole(ledger)[-1]["processing"] == {"left": script.NO_PROCESSING_WRITTEN}


@pytest.mark.asyncio
async def test_a_status_that_cannot_be_written_back_is_said_so(filestore, tmp_path):
    ledger = script.Ledger(str(tmp_path / "ledger"), writable=True)
    before = {"status": None, "detail": None, "updated_utc": None}
    event, _ = await _apply_event(filestore, ledger, processing=before)
    row = _applied_file(ledger, event)
    ledger.write(
        {
            "event": "matched",
            "sample_file_id": "f1",
            "apply_seq": event["seq"],
            "processing": {"status": "done", "detail": None},
        }
    )
    stack, mocks = _controllers(row, _BATCHES)
    mocks["restore_processing_status"].side_effect = None
    mocks["restore_processing_status"].return_value = False
    with stack:
        await script.rollback_file(event, ledger)

    assert mocks["restore_processing_status"].await_args.args == (
        "f1",
        None,
        None,
        None,
    )
    assert _whole(ledger)[-1]["processing"] == {"left": script.PROCESSING_NOT_WRITTEN}


@pytest.mark.asyncio
async def test_an_apply_put_back_before_it_landed_writes_no_status(filestore, tmp_path):
    """No status was written for an apply that never landed: putting it back
    (``close_open_apply``) has none to give back."""
    ledger = script.Ledger(str(tmp_path / "ledger"), writable=True)
    before = {"status": "calibration_failed", "detail": NOT_MZ, "updated_utc": None}
    event, _ = await _apply_event(filestore, ledger, processing=before)
    row = _Row(
        sample_file_id="f1",
        filename=FILENAME,
        mz_calibration=copy.deepcopy(OLD),
        range=[10.0, 300.0],
        **FAILED_AT_INGEST,
    )
    stack, mocks = _controllers(row, _BATCHES)
    with stack:
        assert await script.close_open_apply(event, ledger) == "restored"

    mocks["record_processing_status"].assert_not_awaited()
    mocks["restore_processing_status"].assert_not_awaited()
    assert (row.processing_status, row.processing_detail) == (
        "calibration_failed",
        NOT_MZ,
    )


@pytest.mark.parametrize(
    "processing",
    [("calibration_failed", NOT_MZ, AT_INGEST), (None, None, None)],
    ids=["failed", "none"],
)
@pytest.mark.asyncio
async def test_the_status_is_written_to_the_row_and_back(
    async_session_factory, tmp_path, processing
):
    """Through the database: the settle's status reaches the file's row and
    its instrument's room, and the rollback's write-back gives the row its
    status, detail and time again."""
    status, detail, updated = processing
    record = {**FIT_OK, "status": "ok", "verified": True}
    async with _site(async_session_factory, {"f": record}) as site:
        sample_file_id = site["files"]["f"]
        async with async_session_factory() as session:
            row = await session.get(SampleFile, sample_file_id)
            row.processing_status, row.processing_detail = status, detail
            row.processing_updated_utc = updated
            await session.commit()
        ledger = script.Ledger(str(tmp_path / "ledger"), writable=True)
        before = script._processing_before(await script._file_state(sample_file_id))
        ledger.write(
            {
                "event": "apply",
                "sample_file_id": sample_file_id,
                "before": {"processing": before},
            }
        )
        ledger.write(
            {"event": "applied", "sample_file_id": sample_file_id, "apply_seq": 1}
        )
        # As a rollback reads it: back from the ledger's file
        apply = _whole(ledger)[0]
        emit = AsyncMock()
        keep = AsyncMock(wraps=process_status.keep_processing_outcome)
        with (
            patch.object(
                script, "realign_acquisition_batches", AsyncMock(return_value={})
            ),
            patch.object(script, "match_compute_sample", AsyncMock()),
            patch.object(script, "satisfy_pending", AsyncMock(return_value=(0, []))),
            patch.object(script, "_batches_at_rematch", AsyncMock(return_value=[])),
            patch.object(script, "fresh_in_progress", AsyncMock(return_value=0)),
            patch.object(process_status, "emit_record_updated", emit),
            patch.object(process_status, "keep_processing_outcome", keep),
        ):
            await script.settle(_run_config(tmp_path), ledger)
            settled = await script._file_state(sample_file_id)
            processing = await script.put_back_processing(apply, ledger)
            restored = await script._file_state(sample_file_id)
            # A file gone is not written
            gone = await process_status.restore_processing_status(
                gen_test_id(), status, detail, updated
            )

    assert settled.processing_status == "done"
    assert settled.processing_detail == f"Matched 1 sample. {script.RECALIBRATED}"
    assert processing == {
        "put_back": {
            "status": status,
            "detail": detail,
            "updated_utc": updated and updated.isoformat(),
        }
    }
    assert (
        restored.processing_status,
        restored.processing_detail,
        restored.processing_updated_utc,
    ) == (status, detail, updated)
    rooms = {call.kwargs["room"] for call in emit.await_args_list}
    assert rooms == {site["instrument"]} and emit.await_count == 2
    # Both writes keep or settle the instrument's notifications
    assert [call.args[2] for call in keep.await_args_list] == [
        script.ProcessingStatus.DONE,
        status and script.ProcessingStatus(status),
    ]
    assert gone is False


def test_a_done_detail_names_the_ranges_on_a_neighbours_calibration():
    """As ingest's does: which scan range runs on a neighbour's calibration."""
    record = {
        **FIT_OK,
        "status": "ok",
        "verified": True,
        "quality": {
            "segments": [
                {"label": "40-138", "source": "anchors"},
                {"label": "132-460", "source": "borrowed", "origin": "40-138"},
            ]
        },
    }

    status, detail = script.recalibrated_outcome(record, 1, 1, {})

    assert status == script.ProcessingStatus.DONE
    assert detail == (
        "Matched 1 sample. 132-460 has no fit of its own: given the calibration "
        f"of 40-138 as it is. {script.RECALIBRATED}"
    )
