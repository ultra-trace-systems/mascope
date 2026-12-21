"""
Unit tests for the script that converts stored raw Orbitrap files again.

Which files it takes, how far it goes and what it says are tested here with
stand-ins for the reading and the conversion. Those are tested on a real file
in ``tests/integration/db/test_reconvert_file.py``.
"""

import asyncio
from types import SimpleNamespace

import numpy as np
import pytest
from test_utils import captured_logs

from mascope_backend.db.scripts import reconvert_raw_files as script
from mascope_backend.file_converter.reconvert import (
    BLANK,
    BUSY,
    NO_MS1_SCANS,
    PEAKS,
    Converted,
    Described,
    FileSample,
    LostSample,
    NotConvertible,
    NotFollowed,
    NotPutBack,
    Reading,
)


SAMPLE = FileSample("item-1", "Morning", "batch-1", "Week 1", "+", None)
COPY = FileSample("item-2", "Morning copy", "batch-2", "Week 2", "-", "a stream")
SIBLING = FileSample("item-3", "Evening", "batch-1", "Week 1", "+", None)
LOST = LostSample(COPY, "polarity '-'")


def _reading(file_id="file", samples=(SAMPLE,), lost=(), **changes):
    return Reading(
        **{
            "sample_file_id": file_id,
            "filename": f"name of {file_id}",
            "instrument_function_id": "function",
            "hash_checked": True,
            "calibrated": False,
            "records_ms1": True,
            "stored": Described("+-", [1.0, 2.0], 3.0, ["old one", "old two"]),
            "read": Described("+", [40.0, 500.0], 60.0, ["new"]),
            "fields": {},
            "samples": list(samples),
            "lost": list(lost),
            **changes,
        }
    )


def _convert_all(file_ids, does, limit=None):
    """Run over files whose conversion does what ``does`` says of each: an
    outcome, or an error it raises; :data:`PEAKS` where it says nothing."""
    converted = []

    async def convert(file_id):
        converted.append(file_id)
        done = does.get(file_id, PEAKS)
        if isinstance(done, Exception):
            raise done
        reading = _reading(file_id)
        return Converted(reading, done, reading.samples, reading.lost)

    async def read(file_id):
        pytest.fail("a conversion reads the file itself")

    outcome = asyncio.run(script.convert_all(file_ids, read, convert, limit))
    return outcome, converted


# --- which files ---------------------------------------------------------------


@pytest.fixture
def environment(monkeypatch):
    """Sets the script's variables, and no others of them."""

    def set_to(**values):
        for name in ("SAMPLE_FILE_IDS", "BLANK_CENTROID", "RECONVERT_LIMIT", "DRY_RUN"):
            monkeypatch.delenv(name, raising=False)
        for name, value in values.items():
            monkeypatch.setenv(name, value)

    set_to()
    return set_to


@pytest.mark.parametrize(
    "values",
    [
        {},
        {"SAMPLE_FILE_IDS": " , "},
        {"BLANK_CENTROID": "0"},
        {"SAMPLE_FILE_IDS": "one", "BLANK_CENTROID": "1"},
    ],
    ids=["neither", "no id", "not asked", "both"],
)
def test_the_files_are_named_in_exactly_one_way(environment, monkeypatch, values):
    """A run that guessed would convert files nobody asked for."""
    environment(**values)

    async def not_reached():
        pytest.fail("it got as far as the database")

    monkeypatch.setattr(script, "configure_database_engine", not_reached)

    with pytest.raises(script.BadSelection, match="SAMPLE_FILE_IDS"):
        asyncio.run(script.run())


def test_the_ids_are_taken_once_each_in_their_order(environment):
    environment(SAMPLE_FILE_IDS=" two,one ,,two")

    assert script._file_ids() == ["two", "one"]


@pytest.mark.parametrize("value", ["0", "-1", "ten", "1.5"])
def test_a_limit_that_is_no_bound_is_refused(environment, value):
    environment(RECONVERT_LIMIT=value)

    with pytest.raises(script.BadLimit):
        script._limit()


def test_a_limit_is_optional(environment):
    assert script._limit() is None
    environment(RECONVERT_LIMIT="3")
    assert script._limit() == 3


def _stream(ms_order=1, data_type="c"):
    return {"signature": {"ms_order": ms_order, "data_type": data_type}}


@pytest.mark.parametrize(
    ("streams", "peaks", "is_one"),
    [
        ([_stream()], 0, True),
        ([_stream(data_type="p"), _stream()], 0, True),
        ([_stream()], 5, False),
        ([_stream()], None, False),
        ([_stream(data_type="p")], 0, False),
        # Fragmentation scans store centroids in most files
        ([_stream(ms_order=2)], 0, False),
        (None, 0, False),
    ],
    ids=[
        "blank",
        "beside a profile stream",
        "with peaks",
        "no store",
        "profile",
        "centroid MS2",
        "no census",
    ],
)
def test_the_class_is_an_empty_store_and_a_centroid_ms1_stream(
    monkeypatch, streams, peaks, is_one
):
    def load_array(filename, var):
        assert var == "peak_timeseries"
        if peaks is None:
            raise FileNotFoundError(filename)
        return SimpleNamespace(mz=np.zeros(peaks))

    monkeypatch.setattr(script.m_io, "read_props", lambda _: {"scan_streams": streams})
    monkeypatch.setattr(script.m_io, "load_array", load_array)

    assert script.is_blank_centroid("a file") is is_one


def test_the_files_of_the_class_keep_their_order_past_one_batch(monkeypatch):
    """And one that cannot be read is counted, and stops nothing."""
    monkeypatch.setattr(script, "_LOOK_BATCH", 2)
    files = [(f"id-{n}", f"name-{n}") for n in range(5)]

    def is_one(filename):
        if filename == "name-2":
            raise OSError("cannot open")
        return filename in ("name-0", "name-3", "name-4")

    found = asyncio.run(script.blank_centroid_files(files, is_one))

    assert found == (["id-0", "id-3", "id-4"], 1)


# --- the run -------------------------------------------------------------------


def test_each_file_is_told_apart_and_none_stops_the_run():
    does = {
        "refused": NotConvertible("not one"),
        "failed": OSError("broken"),
        "half": NotPutBack("half done"),
        "after": NotFollowed("rows behind"),
        "blank": BLANK,
        "fragments": NO_MS1_SCANS,
    }

    outcome, converted = _convert_all([*does, "fine"], does)

    assert converted == [*does, "fine"]
    assert outcome.refused == ["refused"]
    assert outcome.failed == ["failed"]
    assert outcome.changed == ["half", "after"]
    assert outcome.blank == ["blank"]
    assert outcome.converted == ["fragments", "fine"]
    assert outcome.left == []


@pytest.mark.parametrize("dry_run", [False, True])
def test_a_file_whose_processing_is_under_way_is_named_as_refused(dry_run):
    """A run refuses it at the claim, a dry run as it reads the row: both
    name it, and why, and go on."""
    busy = NotConvertible(BUSY)

    async def one(file_id):
        if file_id == "busy":
            raise busy
        reading = _reading(file_id)
        return reading if dry_run else Converted(reading, PEAKS, [], [])

    async def not_read(file_id):
        pytest.fail("a conversion reads the file itself")

    with captured_logs("INFO") as records:
        outcome = asyncio.run(
            script.convert_all(
                ["busy", "fine"], one if dry_run else not_read, None if dry_run else one
            )
        )
    messages = [record["message"] for record in records]

    assert outcome.refused == ["busy"]
    assert outcome.converted == ["fine"]
    assert f"[1/2]  busy: refused: {BUSY}" in messages
    assert "unchanged: busy" in _summary(outcome, dry_run=dry_run)


def test_the_limit_counts_only_the_files_converted():
    """Files that are refused, fail or stay blank would otherwise hold back
    the ones after them on every capped run."""
    does = {
        "refused": NotConvertible("not one"),
        "failed": OSError("broken"),
        "blank": BLANK,
    }

    outcome, converted = _convert_all([*does, "one", "two", "three"], does, limit=1)

    assert converted == [*does, "one"]
    assert outcome.left == ["two", "three"]


def test_a_limit_reached_by_the_last_file_leaves_none():
    outcome, _ = _convert_all(["one", "two"], {}, limit=2)

    assert outcome.converted == ["one", "two"]
    assert outcome.left == []


def test_a_dry_run_only_reads():
    read = []

    async def read_one(file_id):
        read.append(file_id)
        samples = [] if file_id == "two" else [SAMPLE, COPY, SIBLING]
        return _reading(file_id, samples, [] if file_id == "two" else [LOST])

    outcome = asyncio.run(
        script.convert_all(["one", "two", "three"], read_one, None, limit=2)
    )

    assert read == ["one", "two"]
    assert outcome.converted == ["one", "two"]
    assert outcome.left == ["three"]
    assert outcome.unsampled == ["two"]
    assert outcome.samples == {"item-1", "item-2", "item-3"}
    assert outcome.batches == {"batch-1", "batch-2"}
    assert outcome.lost == [LOST]


def test_a_failure_is_logged_with_its_cause_below_the_monitoring_level():
    """A run names it again at its end. One not left as it was is an error."""
    does = {"failed": OSError("broken"), "half": NotPutBack("half done")}

    with captured_logs("INFO") as records:
        _convert_all([*does], does)

    (failed,) = [r for r in records if "left as it was: broken" in r["message"]]
    assert failed["level"].name == "INFO"
    assert failed["exception"] is not None
    (half,) = [r for r in records if "not left as it was" in r["message"]]
    assert half["level"].name == "ERROR"
    assert "half done" in half["message"]


# --- the report ----------------------------------------------------------------


def test_the_report_shows_what_is_stored_beside_what_is_read():
    report = "\n".join(script.report_lines(_reading(), [], []))

    assert "polarity: +- stored, + read" in report
    assert "range: [1.0, 2.0] stored, [40.0, 500.0] read" in report
    assert "length: 3.0 s stored, 60.0 s read" in report
    assert "census streams stored: old one; old two" in report
    assert "census streams read: new" in report


def test_the_report_names_every_sample_and_batch_it_touches():
    reading = _reading(samples=[SAMPLE, COPY, SIBLING])

    dry = script.report_lines(reading, reading.samples, [])
    done = script.report_lines(reading, reading.samples, [], PEAKS)

    items, batches = "item-1, item-2, item-3", "batch-1, batch-2"
    assert dry[-2:] == [
        f"    3 sample(s) would have their matches removed: {items}",
        f"    2 batch(es) would be set to rematch: {batches}",
    ]
    assert done[-2:] == [
        f"    3 sample(s) had their matches removed: {items}",
        f"    2 batch(es) were set to rematch: {batches}",
    ]


@pytest.mark.parametrize("outcome", [None, PEAKS], ids=["dry run", "run"])
def test_the_report_says_which_samples_lost_what_they_read(outcome):
    samples = [SAMPLE, COPY, SIBLING]
    lines = script.report_lines(_reading(), samples, [LOST], outcome)

    (line,) = [line for line in lines if "kept as it is" in line]
    assert "sample item-2 ('Morning copy') in batch batch-2 ('Week 2')" in line
    assert "reads polarity '-'" in line
    assert "re-process" not in "\n".join(lines)


def test_the_report_says_a_file_with_no_samples_is_a_persons_to_process():
    report = "\n".join(script.report_lines(_reading(), [], [], PEAKS))

    assert "no samples: re-process it" in report
    assert "rematch" not in report


@pytest.mark.parametrize(
    ("changes", "outcome", "says"),
    [
        ({"calibrated": True}, PEAKS, "m/z calibration, which is kept"),
        ({"hash_checked": False}, PEAKS, "no SHA-256 is stored"),
        ({}, BLANK, "stays blank"),
        ({}, NO_MS1_SCANS, "no MS1 scans"),
        ({"records_ms1": False}, None, "no MS1 scans"),
        ({"instrument_function_id": None}, None, "would be fitted"),
        ({"instrument_function_id": None}, PEAKS, "was fitted"),
    ],
)
def test_the_report_says_what_is_particular_to_a_file(changes, outcome, says):
    plain = "\n".join(script.report_lines(_reading(), [SAMPLE], [], PEAKS))
    report = "\n".join(script.report_lines(_reading(**changes), [SAMPLE], [], outcome))

    assert says in report
    assert says not in plain


def _summary(outcome, dry_run=False, limit=None, listed=False):
    with captured_logs("INFO") as records:
        script._summarise(outcome, dry_run, limit, listed)
    return "\n".join(record["message"] for record in records)


def test_the_summary_names_what_is_left_for_the_operator():
    summary = _summary(
        script.Outcome(
            converted=["c"],
            refused=["r1", "r2"],
            failed=["f"],
            changed=["h1", "h2"],
            unsampled=["u"],
            samples={"item-1"},
            batches={"batch-1"},
            lost=[LOST],
        )
    )

    assert "Converted: 1, still blank: 0, refused: 2, failed: 3" in summary
    assert "matches removed: 1; batches set to rematch: 1" in summary
    assert "Rematch them" in summary
    assert "does not have now: 1" in summary
    assert "to re-process: 1: u" in summary
    assert "unchanged: r1,r2" in summary
    assert "cause above: f" in summary
    assert "SAMPLE_FILE_IDS=h1,h2" in summary


def test_a_dry_run_s_summary_asks_for_no_rematch():
    outcome = script.Outcome(converted=["c"], batches={"batch-1"})

    summary = _summary(outcome, dry_run=True)

    assert "(DRY RUN)" in summary
    assert "Would convert: 1" in summary
    assert "Rematch them" not in summary


@pytest.mark.parametrize(
    ("listed", "dry_run", "says"),
    [
        (False, False, "SAMPLE_FILE_IDS=l1,l2"),
        (True, False, "run this again"),
        # A dry run converts none of the class, so it would list them again
        (True, True, "SAMPLE_FILE_IDS=l1,l2"),
    ],
)
def test_a_capped_run_says_how_to_go_on(listed, dry_run, says):
    outcome = script.Outcome(converted=["c"], left=["l1", "l2"])

    summary = _summary(outcome, dry_run, limit=1, listed=listed)

    assert f"RECONVERT_LIMIT=1 left 2 file(s) for later: {says}" in summary


# --- from the environment to the run -------------------------------------------


@pytest.fixture
def ran(monkeypatch):
    """What the script runs with, in place of the run."""
    seen = SimpleNamespace(runs=[], summaries=[])

    async def configured():
        """No database here."""

    async def convert_all(file_ids, read, convert, limit=None):
        seen.runs.append((file_ids, read, convert, limit))
        return script.Outcome()

    async def orbitrap_files():
        return [("id-1", "one"), ("id-2", "two")]

    monkeypatch.setattr(script, "configure_database_engine", configured)
    monkeypatch.setattr(script, "convert_all", convert_all)
    monkeypatch.setattr(script, "_orbitrap_files", orbitrap_files)
    monkeypatch.setattr(script, "_summarise", lambda *args: seen.summaries.append(args))
    return seen


@pytest.mark.parametrize("dry_run", [True, False])
def test_the_named_files_are_converted_or_only_read(environment, ran, dry_run):
    environment(
        SAMPLE_FILE_IDS="one,two",
        RECONVERT_LIMIT="1",
        **({"DRY_RUN": "1"} if dry_run else {}),
    )

    asyncio.run(script.run())

    convert = None if dry_run else script.reconvert
    assert ran.runs == [(["one", "two"], script.read_again, convert, 1)]
    ((_, *rest),) = ran.summaries
    assert rest == [dry_run, 1, False]


def test_the_class_is_found_among_the_orbitrap_files(environment, ran, monkeypatch):
    environment(BLANK_CENTROID="1")

    async def found(files):
        assert files == [("id-1", "one"), ("id-2", "two")]
        return ["id-2"], 0

    monkeypatch.setattr(script, "blank_centroid_files", found)

    asyncio.run(script.run())

    assert ran.runs == [(["id-2"], script.read_again, script.reconvert, None)]
    ((_, *rest),) = ran.summaries
    assert rest == [False, None, True]


def test_a_class_with_no_file_runs_nothing(environment, ran, monkeypatch):
    environment(BLANK_CENTROID="1")

    async def none(files):
        return [], 0

    monkeypatch.setattr(script, "blank_centroid_files", none)

    asyncio.run(script.run())

    assert ran.runs == []


def test_the_script_logs_as_the_backend_does(monkeypatch):
    """Importing the converter's code configures the process's log as the
    converter's, whose files the running converter writes and rotates."""
    steps = []

    async def run():
        steps.append("run")

    monkeypatch.setattr(script, "run", run)
    monkeypatch.setattr(
        script.runtime.logging, "configure", lambda: steps.append("configure")
    )

    script.main()

    assert steps == ["configure", "run"]
    assert script.runtime.module.name == "backend"
