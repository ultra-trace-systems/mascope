"""Unit tests for the catch-up at start: files that arrived while stopped.

Hermetic: the SDK upload, the startup credential check, the status
follower's questions and the question of what the server can do are
monkeypatched, so nothing reaches a network. The agents' threads are real,
and watch the test's own folder; the state file is in another.

On POSIX a file's ctime is when it was last changed, which a test cannot set
back, so a test about a file's age has the catch-up read its modification
time alone (``mtime_is_arrival``). ``_arrived`` has tests of its own.
"""

import json
import os
import threading
import time
from queue import Empty
from types import SimpleNamespace

import pytest

from mascope_file_agent import (
    Agent,
    capabilities,
    catch_up,
    credentials,
    status,
    uploader,
    watcher,
)
from mascope_file_agent.state import STATE_FILENAME, UploadRecord
from mascope_file_agent.uploader import FAILED_UPLOADS_DIR
from mascope_file_agent.watcher import FileSystemWatcher
from mascope_file_agent.wizard import CREDENTIAL_OK, CREDENTIAL_REJECTED
from mascope_sdk.exceptions import ValidationError


DAY = 24 * 60 * 60


class RecordingLogger:
    def __init__(self):
        self.lines = []

    def _log(self, level):
        return lambda message: self.lines.append((level, message))

    def __getattr__(self, level):
        if level in ("debug", "info", "warning", "error", "exception"):
            return self._log(level)
        raise AttributeError(level)

    def said(self, level, text):
        return any(lvl == level and text in message for lvl, message in self.lines)


def wait_for(condition, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return condition()


#: A record whose catch-up has looked through the folder before, so that a
#: start catches up rather than recording the folder (``first_look``).
LOOKED = {"version": 1, "first_look": "2027-01-01T00:00:00Z"}


def write_state(path, **fields):
    """Write a state file that has looked before, with ``fields`` in it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**LOOKED, **fields}))


def write(path, data=b"data", age_days=0):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if age_days:
        then = time.time() - age_days * DAY
        os.utime(path, (then, then))
    return str(path)


@pytest.fixture
def folder(tmp_path):
    folder = tmp_path / "watched"
    folder.mkdir()
    return folder


@pytest.fixture
def mtime_is_arrival(monkeypatch):
    monkeypatch.setattr(catch_up, "_arrived", lambda stat: stat.st_mtime)


# ---------------------------------------------------------------------------
# When a file arrived
# ---------------------------------------------------------------------------


def test_a_file_arrived_when_it_was_created_if_that_is_later():
    copied = SimpleNamespace(st_mtime=100.0, st_ctime=50.0, st_birthtime=300.0)
    assert catch_up._arrived(copied) == 300.0


def test_a_file_arrived_when_it_was_written_if_that_is_later():
    written = SimpleNamespace(st_mtime=400.0, st_ctime=50.0, st_birthtime=300.0)
    assert catch_up._arrived(written) == 400.0


def test_without_a_creation_time_the_change_time_stands_in():
    posix = SimpleNamespace(st_mtime=100.0, st_ctime=200.0)
    assert catch_up._arrived(posix) == 200.0


# ---------------------------------------------------------------------------
# The catch-up on its own
# ---------------------------------------------------------------------------


@pytest.fixture
def make_watcher(folder):
    def make(recursive=False, record=None):
        return FileSystemWatcher(
            str(folder),
            "*.raw",
            recursive=recursive,
            logger=RecordingLogger(),
            ignored_folders=(FAILED_UPLOADS_DIR,),
            record=record,
        )

    return make


@pytest.fixture
def record(tmp_path):
    path = tmp_path / STATE_FILENAME
    write_state(path)
    record = UploadRecord(str(path), RecordingLogger(), 7 * DAY)
    record.load()
    return record


def queued(watcher):
    """The files the catch-up handed the watcher, in order."""
    files = []
    while True:
        try:
            fname, callbacks = watcher._seen.get_nowait()
        except Empty:
            return files
        assert callbacks == (hand_to,)
        files.append(fname)


def hand_to(fname):
    pass


def run_catch_up(record, watcher, days=7, limit=1000, stop=lambda: False):
    logger = RecordingLogger()
    count = catch_up.catch_up(record, watcher, hand_to, days, limit, logger, stop)
    return count, logger


def test_files_that_arrived_are_queued_oldest_first(
    mtime_is_arrival, folder, record, make_watcher
):
    newest = write(folder / "c.raw", age_days=1)
    oldest = write(folder / "a.raw", age_days=3)
    middle = write(folder / "b.raw", age_days=2)
    watcher = make_watcher(record=record)

    count, logger = run_catch_up(record, watcher)

    assert queued(watcher) == [oldest, middle, newest]
    assert count == 3
    assert all(record.is_pending(f) for f in (oldest, middle, newest))
    assert logger.said("info", "Catch-up at start: queued 3 files")
    assert logger.said("info", "3 that arrived")


def test_what_the_agent_had_not_finished_with_goes_first(
    mtime_is_arrival, tmp_path, folder, make_watcher
):
    # Older than the look reaches: the pending list is not bounded by age.
    left = write(folder / "left.raw", age_days=30)
    gone = str(folder / "gone.raw")
    new = write(folder / "new.raw", age_days=1)
    path = tmp_path / STATE_FILENAME
    write_state(path, pending=[gone, left])
    record = UploadRecord(str(path), RecordingLogger(), 7 * DAY)
    record.load()
    watcher = make_watcher(record=record)

    count, logger = run_catch_up(record, watcher)

    assert queued(watcher) == [left, new]
    assert not record.is_pending(gone)
    assert logger.said("info", "1 the agent had not finished with")


def test_a_pending_file_that_is_no_file_to_upload_now_is_let_go(
    tmp_path, folder, make_watcher
):
    """The mask or the folder changed while the agent was stopped."""
    elsewhere = write(tmp_path / "other" / "x.raw")
    unmasked = write(folder / "x.txt")
    path = tmp_path / STATE_FILENAME
    write_state(path, pending=[elsewhere, unmasked])
    record = UploadRecord(str(path), RecordingLogger(), 7 * DAY)
    record.load()
    watcher = make_watcher(record=record)

    count, _ = run_catch_up(record, watcher, days=0)

    assert count == 0
    assert queued(watcher) == []
    assert not record.is_pending(elsewhere)
    assert not record.is_pending(unmasked)


def test_a_file_uploaded_as_it_is_now_is_not_queued(folder, record, make_watcher):
    uploaded = write(folder / "a.raw")
    changed = write(folder / "b.raw")
    set_aside = write(folder / "c.raw")
    record.uploaded(uploaded, os.stat(uploaded))
    record.uploaded(changed, os.stat(changed))
    record.set_aside(set_aside, os.stat(set_aside))
    with open(changed, "ab") as file:
        file.write(b"more")
    watcher = make_watcher(record=record)

    run_catch_up(record, watcher)

    assert queued(watcher) == [changed]


def test_a_file_older_than_the_look_is_left(
    mtime_is_arrival, folder, record, make_watcher
):
    write(folder / "old.raw", age_days=8)
    recent = write(folder / "recent.raw", age_days=6)
    watcher = make_watcher(record=record)

    run_catch_up(record, watcher, days=7)

    assert queued(watcher) == [recent]


def test_beyond_the_count_the_newest_are_queued_and_the_rest_named(
    mtime_is_arrival, folder, record, make_watcher
):
    files = [write(folder / f"{n}.raw", age_days=5 - n) for n in range(5)]
    watcher = make_watcher(record=record)

    count, logger = run_catch_up(record, watcher, limit=3)

    assert queued(watcher) == files[2:]
    assert count == 3
    assert not record.is_pending(files[0])
    assert logger.said("warning", "2 more files arrived")
    assert logger.said("warning", "'catch_up_files' (3)")


@pytest.mark.parametrize("days, limit", [(0, 1000), (7, 0)])
def test_either_bound_at_zero_looks_at_nothing(
    folder, record, make_watcher, days, limit
):
    write(folder / "a.raw")
    watcher = make_watcher(record=record)

    count, logger = run_catch_up(record, watcher, days=days, limit=limit)

    assert count == 0
    assert queued(watcher) == []
    assert logger.said("info", "queued 0 files")


def test_only_files_the_watcher_would_report_are_queued(folder, record, make_watcher):
    wanted = write(folder / "a.raw")
    write(folder / "a.txt")
    write(folder / "a.raw.mascope.json")
    write(folder / "sub" / "b.raw")
    write(folder / FAILED_UPLOADS_DIR / "c.raw")
    watcher = make_watcher(record=record)

    run_catch_up(record, watcher)

    assert queued(watcher) == [wanted]


def test_subfolders_are_looked_in_when_they_are_watched(
    mtime_is_arrival, folder, record, make_watcher
):
    top = write(folder / "a.raw", age_days=3)
    deeper = write(folder / "2026" / "12" / "b.raw", age_days=2)
    write(folder / FAILED_UPLOADS_DIR / "c.raw", age_days=1)
    write(folder / "2026" / FAILED_UPLOADS_DIR / "d.raw", age_days=1)
    watcher = make_watcher(recursive=True, record=record)

    run_catch_up(record, watcher)

    assert queued(watcher) == [top, deeper]


def test_the_look_does_not_go_inside_an_ignored_folder(monkeypatch, folder):
    write(folder / FAILED_UPLOADS_DIR / "c.raw")
    opened = []
    scandir = os.scandir

    def recording(path):
        opened.append(os.path.basename(path))
        return scandir(path)

    monkeypatch.setattr(catch_up.os, "scandir", recording)

    catch_up.look(
        str(folder), True, lambda p: True, 0, lambda: False, (FAILED_UPLOADS_DIR,)
    )

    assert FAILED_UPLOADS_DIR not in opened


def test_the_newest_named_subfolders_are_looked_in_first(folder):
    for name in ("2025", "2027", "2026"):
        write(folder / name / "x.raw")

    found, complete = catch_up.look(str(folder), True, lambda p: True, 0, lambda: False)

    assert complete
    assert [os.path.basename(os.path.dirname(p)) for _, p, _ in found] == [
        "2027",
        "2026",
        "2025",
    ]


def test_a_look_that_runs_out_of_time_stops_and_says_so(
    monkeypatch, folder, record, make_watcher
):
    write(folder / "a.raw")
    monkeypatch.setattr(catch_up, "LOOK_TIME_BUDGET", -1)
    watcher = make_watcher(record=record)

    count, logger = run_catch_up(record, watcher)

    assert count == 0
    assert logger.said("warning", "stopped after -1 s")


def test_a_stop_ends_the_look_without_a_warning(folder, record, make_watcher):
    write(folder / "a.raw")
    watcher = make_watcher(record=record)

    count, logger = run_catch_up(record, watcher, stop=lambda: True)

    assert count == 0
    assert not logger.said("warning", "stopped after")


def test_a_file_the_watcher_already_has_is_not_queued_again(
    folder, record, make_watcher
):
    seen = write(folder / "a.raw")
    watcher = make_watcher(record=record)
    watcher.seen(seen)
    watcher._seen.get_nowait()

    count, _ = run_catch_up(record, watcher)

    assert count == 0
    assert queued(watcher) == []


def test_a_file_the_watcher_takes_while_the_catch_up_runs_is_queued_once(
    monkeypatch, folder, record, make_watcher
):
    """Seen by the watcher after the catch-up looked, before it queued."""
    fname = write(folder / "a.raw")
    watcher = make_watcher(record=record)
    monkeypatch.setattr(record, "is_pending", lambda path: False)
    watcher.seen(fname)
    watcher._seen.get_nowait()

    count, logger = run_catch_up(record, watcher)

    assert queued(watcher) == []
    assert count == 0
    assert logger.said("info", "and 0 that arrived")


def test_the_watcher_takes_a_file_once_while_it_is_handled(folder, make_watcher):
    fname = write(folder / "a.raw")
    watcher = make_watcher()

    watcher.seen(fname)
    watcher.seen(fname)

    assert watcher._seen.get_nowait() == (fname, None)
    assert watcher._seen.empty()


def test_a_pending_file_takes_no_place_among_the_newest(
    mtime_is_arrival, folder, record, make_watcher
):
    """The watcher's own file does not count against 'catch_up_files'."""
    older = write(folder / "a.raw", age_days=2)
    handled = write(folder / "b.raw", age_days=1)
    record.add_pending(handled)
    watcher = make_watcher(record=record)

    count, _ = run_catch_up(record, watcher, limit=1)

    assert queued(watcher) == [older]
    assert count == 1


def test_with_no_days_to_look_back_the_folder_is_not_looked_at(
    monkeypatch, folder, record, make_watcher
):
    write(folder / "a.raw")
    monkeypatch.setattr(
        catch_up, "look", lambda *a, **k: pytest.fail("looked at the folder")
    )

    run_catch_up(record, make_watcher(record=record), days=0)


@pytest.mark.parametrize("where", ["ignored", "gone"])
def test_a_file_that_turns_out_no_file_to_upload_is_let_go(
    folder, record, make_watcher, where
):
    """Else the next start would queue it again from the pending list."""
    if where == "ignored":
        fname = write(folder / FAILED_UPLOADS_DIR / "a.raw")
    else:
        fname = str(folder / "gone.raw")
    record.add_pending(fname)
    watcher = make_watcher(record=record)

    watcher.on_filesystem_object_created(fname, (hand_to,))

    assert not record.is_pending(fname)


# ---------------------------------------------------------------------------
# The first look: a record that has not looked before records the folder
# ---------------------------------------------------------------------------


@pytest.fixture
def first_record(tmp_path):
    """A record with no state file: its first look is due."""
    record = UploadRecord(str(tmp_path / STATE_FILENAME), RecordingLogger(), 7 * DAY)
    record.load()
    assert record.first_look_due
    return record


def test_a_first_look_records_every_file_and_queues_none(
    mtime_is_arrival, folder, first_record, make_watcher
):
    files = [write(folder / f"{n}.raw", age_days=n + 1) for n in range(3)]
    old = write(folder / "old.raw", age_days=8)
    watcher = make_watcher(record=first_record)

    # More than catch_up_files: every one is recorded, or the next start
    # would send the rest.
    count, logger = run_catch_up(first_record, watcher, limit=1)

    assert count == 0
    assert queued(watcher) == []
    assert all(first_record.knows(f, os.stat(f)) for f in files)
    assert not any(first_record.is_pending(f) for f in files)
    # Older than the look: no later look reaches it either.
    assert not first_record.knows(old, os.stat(old))
    assert not first_record.first_look_due
    assert logger.said("info", "Catch-up at start: queued 0 files")
    assert logger.said("info", "the 3 files in the watched folder")
    assert logger.said("info", "from the last 7 days were recorded")
    assert not logger.said("warning", "more file")


def test_a_first_look_still_queues_what_the_agent_had_not_finished_with(
    tmp_path, folder, make_watcher
):
    """A record a run wrote before any look, as with a refused credential."""
    left = write(folder / "left.raw")
    new = write(folder / "new.raw")
    path = tmp_path / STATE_FILENAME
    path.write_text(json.dumps({"version": 1, "pending": [left]}))
    record = UploadRecord(str(path), RecordingLogger(), 7 * DAY)
    record.load()
    watcher = make_watcher(record=record)

    count, logger = run_catch_up(record, watcher)

    assert count == 1
    assert queued(watcher) == [left]
    assert record.is_pending(left)
    assert not record.knows(left, os.stat(left))
    assert record.knows(new, os.stat(new))
    assert logger.said("info", "queued 1 file the agent had not finished")
    assert logger.said("info", "the 1 file in the watched folder")


def test_a_first_look_leaves_a_file_the_watcher_has_in_hand(
    folder, first_record, make_watcher
):
    fname = write(folder / "x.raw")
    watcher = make_watcher(record=first_record)
    watcher.seen(fname)
    watcher._seen.get_nowait()

    run_catch_up(first_record, watcher)

    assert first_record.is_pending(fname)
    assert not first_record.knows(fname, os.stat(fname))


def test_a_first_look_a_stop_cuts_short_records_nothing(
    folder, first_record, make_watcher
):
    fname = write(folder / "x.raw")
    watcher = make_watcher(record=first_record)

    count, logger = run_catch_up(first_record, watcher, stop=lambda: True)

    assert count == 0
    assert first_record.first_look_due
    assert not first_record.knows(fname, os.stat(fname))
    assert not logger.said("warning", "stopped after")


def test_a_first_look_that_runs_out_of_time_records_what_it_found(
    monkeypatch, folder, first_record, make_watcher
):
    write(folder / "a.raw")
    monkeypatch.setattr(catch_up, "LOOK_TIME_BUDGET", -1)
    watcher = make_watcher(record=first_record)

    count, logger = run_catch_up(first_record, watcher)

    assert count == 0
    assert queued(watcher) == []
    assert not first_record.first_look_due
    assert logger.said("warning", "stopped after -1 s")
    assert logger.said("warning", "were not recorded, and a later start")


@pytest.mark.parametrize("days, limit", [(0, 1000), (7, 0)])
def test_with_the_catch_up_off_no_first_look_is_made(
    folder, first_record, make_watcher, days, limit
):
    fname = write(folder / "a.raw")
    watcher = make_watcher(record=first_record)

    run_catch_up(first_record, watcher, days=days, limit=limit)

    assert first_record.first_look_due
    assert not first_record.knows(fname, os.stat(fname))


def test_after_an_unreadable_file_the_start_sends_and_counts_as_a_look(
    tmp_path, folder, make_watcher
):
    path = tmp_path / STATE_FILENAME
    path.write_bytes(b"{not json")
    record = UploadRecord(str(path), RecordingLogger(), 7 * DAY)
    record.load()
    fname = write(folder / "x.raw")
    watcher = make_watcher(record=record)

    count, _ = run_catch_up(record, watcher)

    assert count == 1
    assert queued(watcher) == [fname]
    record.flush()
    assert json.loads(path.read_text())["first_look"].endswith("Z")


def test_a_look_a_stop_cuts_short_after_an_unreadable_file_is_no_look(
    tmp_path, folder, make_watcher
):
    path = tmp_path / STATE_FILENAME
    path.write_bytes(b"{not json")
    record = UploadRecord(str(path), RecordingLogger(), 7 * DAY)
    record.load()
    write(folder / "x.raw")
    watcher = make_watcher(record=record)

    run_catch_up(record, watcher, stop=lambda: True)
    # Nothing was queued, and no look was marked: nothing to write.
    writes = []
    record._write = writes.append
    record.flush()

    assert writes == []


def test_a_catch_up_after_a_look_keeps_the_first_time(folder, record, make_watcher):
    watcher = make_watcher(record=record)
    record.add_pending(str(folder / "y.raw"))

    run_catch_up(record, watcher)
    record.flush()

    with open(record.path, encoding="utf-8") as file:
        assert json.load(file)["first_look"] == LOOKED["first_look"]


# ---------------------------------------------------------------------------
# Through the agent
# ---------------------------------------------------------------------------


class Uploads:
    def __init__(self):
        self.calls = []
        self.error = None

    def __call__(self, **kwargs):
        self.calls.append(kwargs["filepath"])
        if self.error is not None:
            raise self.error


@pytest.fixture
def uploads(monkeypatch):
    uploads = Uploads()
    monkeypatch.setattr(uploader, "api_post_file_tus", uploads)
    return uploads


@pytest.fixture
def check(monkeypatch):
    """The answer the server gives the credential check at start."""
    answer = [CREDENTIAL_OK]
    monkeypatch.setattr(
        credentials, "check_credential", lambda host, token, verify: (answer[0], "")
    )
    return answer


@pytest.fixture
def make_agent(monkeypatch, make_settings, uploads, check, folder, tmp_path):
    """Agents that keep their record in the test's folder, stopped after it.

    The record has looked before; a test of a first look deletes it.
    """
    monkeypatch.setattr(watcher, "POLL_INTERVAL", 0.01)
    monkeypatch.setattr(uploader, "POLL_INTERVAL", 0.01)
    monkeypatch.setattr(status.StatusFollower, "poll_due", lambda self: None)
    monkeypatch.setattr(capabilities.ServerCapabilities, "ask", lambda self: {})
    write_state(tmp_path / "data" / STATE_FILENAME)
    state_path = str(tmp_path / "data" / STATE_FILENAME)
    made = []

    def make(state_path=state_path, **settings):
        agent = Agent(
            make_settings(**{"timeout": 0, "source": str(folder), **settings}),
            logger=RecordingLogger(),
            state_path=state_path,
        )
        made.append(agent)
        return agent

    yield make
    for agent in made:
        agent.stop(timeout=10)


def caught_up(agent):
    return wait_for(lambda: agent.logger.said("info", "Catch-up at start:"))


def test_files_that_arrive_while_the_agent_is_stopped_upload_once_each(
    make_agent, uploads, folder
):
    before = write(folder / "before.raw")
    first = make_agent()
    first.start()
    assert caught_up(first)
    assert wait_for(lambda: uploads.calls == [before])
    assert first.stop(timeout=10)

    arrived = [write(folder / f"{name}.raw") for name in ("a", "b", "c")]
    second = make_agent()
    second.start()

    assert caught_up(second)
    assert wait_for(lambda: len(uploads.calls) == 4)
    # Long enough for a second upload of any of them to have begun.
    time.sleep(0.3)
    assert sorted(uploads.calls[1:]) == arrived
    assert uploads.calls.count(before) == 1
    assert second.logger.said("info", "queued 3 files")


def test_a_file_the_agent_stopped_before_uploading_is_uploaded_at_the_next_start(
    make_agent, uploads, folder
):
    fname = write(folder / "x.raw")
    first = make_agent(timeout=3600)
    first.start()
    assert caught_up(first)
    assert first.stop(timeout=10)
    assert not uploads.calls
    assert first.logger.said(
        "warning",
        "x.raw: not uploaded, as the agent is stopping. It stays in "
        "the watched folder, and the agent uploads it when it starts again.",
    )

    second = make_agent(catch_up_days=0)
    second.start()

    assert wait_for(lambda: uploads.calls == [fname])
    assert second.logger.said("info", "1 the agent had not finished with")


def test_without_a_state_file_nothing_is_caught_up(make_agent, uploads, folder):
    write(folder / "x.raw")
    agent = make_agent(state_path=None)
    agent.start()
    agent.uploader.enqueue(str(folder / "y.raw"))

    assert wait_for(lambda: agent.logger.said("warning", "y.raw: not uploaded"))
    time.sleep(0.2)
    assert uploads.calls == []
    assert not agent.logger.said("info", "Catch-up at start:")
    agent.stop(timeout=10)
    assert os.listdir(folder) == ["x.raw"]


def test_a_refused_credential_catches_nothing_up_and_keeps_the_pending_list(
    make_agent, uploads, check, folder, tmp_path
):
    left = write(folder / "left.raw")
    write(folder / "new.raw")
    state_path = tmp_path / "data" / STATE_FILENAME
    write_state(state_path, pending=[left])
    check[0] = CREDENTIAL_REJECTED

    agent = make_agent()
    agent.start()
    assert wait_for(lambda: agent.logger.said("error", "credential was refused"))
    time.sleep(0.2)
    assert agent.stop(timeout=10)

    assert uploads.calls == []
    assert not agent.logger.said("info", "Catch-up at start:")
    assert json.loads(state_path.read_text())["pending"] == [left]


def test_a_file_set_aside_is_not_sent_again_at_the_next_start(
    make_agent, uploads, folder
):
    fname = write(folder / "x.raw")
    uploads.error = ValidationError("refused", status_code=422)
    first = make_agent()
    first.start()
    assert wait_for(lambda: first.logger.said("error", "Gave up on x.raw"))
    assert first.stop(timeout=10)
    assert uploads.calls == [fname]

    uploads.error = None
    second = make_agent()
    second.start()

    assert caught_up(second)
    time.sleep(0.2)
    assert uploads.calls == [fname]
    assert second.logger.said("info", "queued 0 files")


def test_a_folder_of_ten_thousand_old_files_does_not_hold_up_the_start(
    mtime_is_arrival, make_agent, uploads, folder
):
    then = time.time() - 30 * DAY
    for n in range(10_000):
        path = folder / f"old_{n:05}.raw"
        path.write_bytes(b"")
        os.utime(path, (then, then))
    new = write(folder / "new.raw")
    agent = make_agent()

    began = time.monotonic()
    agent.start()
    assert caught_up(agent)
    took = time.monotonic() - began

    assert took < catch_up.LOOK_TIME_BUDGET
    assert agent.logger.said("info", "queued 1 file to upload")
    assert wait_for(lambda: uploads.calls == [new])


def test_a_catch_up_file_is_not_handed_to_the_programs_callbacks(
    make_agent, uploads, folder
):
    fname = write(folder / "x.raw")
    agent = make_agent()
    handed = []
    agent.on_ready(handed.append)
    agent.start()

    assert wait_for(lambda: uploads.calls == [fname])
    assert handed == []


def test_a_file_written_during_its_upload_is_sent_again_at_the_next_start(
    monkeypatch, make_agent, folder
):
    """The record holds the file as it was sent, not as it was after."""
    fname = write(folder / "x.raw")
    calls = []
    written = threading.Event()

    def upload(**kwargs):
        calls.append(kwargs["filepath"])
        if not written.is_set():
            with open(fname, "ab") as file:
                file.write(b"more")
            written.set()

    monkeypatch.setattr(uploader, "api_post_file_tus", upload)
    first = make_agent()
    first.start()
    assert wait_for(lambda: first.logger.said("info", "x.raw succeeded"))
    assert first.stop(timeout=10)

    second = make_agent()
    second.start()

    assert wait_for(lambda: calls == [fname, fname])


def test_the_agent_keeps_one_record_for_its_watcher_and_its_uploader(make_agent):
    """The catch-up and the watcher tell each other's files apart by it."""
    agent = make_agent()

    assert agent.watcher.record is agent.record
    assert agent.uploader.record is agent.record


def test_the_record_is_written_while_the_agent_runs(
    make_agent, uploads, folder, tmp_path
):
    """Not only at the stop: a crash loses at most a second of it."""
    fname = write(folder / "x.raw")
    agent = make_agent()
    agent.start()
    state_path = tmp_path / "data" / STATE_FILENAME

    def uploaded():
        try:
            written = json.loads(state_path.read_text())
        except (OSError, ValueError):
            return False
        return [entry["path"] for entry in written.get("uploaded", ())] == [fname]

    assert wait_for(uploaded)
    assert agent.running


def test_a_file_handed_straight_to_the_uploader_is_pending_until_done(
    make_agent, folder, tmp_path
):
    fname = write(folder / "x.raw")
    agent = make_agent(timeout=3600, catch_up_days=0)
    agent.start()
    assert caught_up(agent)

    agent.uploader.enqueue(fname)
    assert agent.stop(timeout=10)

    written = json.loads((tmp_path / "data" / STATE_FILENAME).read_text())
    assert written["pending"] == [fname]


def test_a_file_gone_when_its_turn_comes_is_let_go(make_agent, folder):
    gone = str(folder / "gone.raw")
    agent = make_agent()
    agent.start()

    agent.uploader.enqueue(gone)

    assert wait_for(lambda: agent.logger.said("warning", "gone.raw: not uploaded"))
    assert not agent.record.is_pending(gone)


def test_a_file_gone_before_it_could_be_set_aside_is_let_go(
    make_agent, uploads, folder
):
    fname = write(folder / "x.raw")

    def refuse_and_lose(**kwargs):
        os.remove(fname)
        raise ValidationError("refused", status_code=422)

    uploads.error = None
    agent = make_agent()
    agent.uploader.upload_sample_file = lambda path: refuse_and_lose()
    agent.start()

    assert wait_for(lambda: agent.logger.said("error", "could not keep a copy"))
    assert not agent.record.is_pending(fname)


def test_the_catch_up_bounds_are_the_agents_settings(
    mtime_is_arrival, make_agent, uploads, folder
):
    write(folder / "old.raw", age_days=3)
    older = write(folder / "a.raw", age_days=1.5)
    newest = write(folder / "b.raw", age_days=1)
    agent = make_agent(catch_up_days=2, catch_up_files=1)
    agent.start()

    assert caught_up(agent)
    assert wait_for(lambda: uploads.calls == [newest])
    time.sleep(0.2)
    assert older not in uploads.calls
    assert agent.logger.said("warning", "1 more file arrived")


def test_a_first_start_with_no_state_file_records_the_folder_and_sends_none(
    make_agent, uploads, folder, tmp_path
):
    """The first start after the upgrade: the folder holds what it sent before."""
    state_path = tmp_path / "data" / STATE_FILENAME
    state_path.unlink()
    before = [write(folder / f"{name}.raw") for name in ("a", "b")]
    first = make_agent()
    first.start()
    assert caught_up(first)
    time.sleep(0.2)
    assert first.stop(timeout=10)

    assert uploads.calls == []
    assert first.logger.said("info", "the 2 files in the watched folder")
    written = json.loads(state_path.read_text())
    assert sorted(e["path"] for e in written["seeded"]) == before
    assert written["first_look"].endswith("Z")

    arrived = write(folder / "c.raw")
    second = make_agent()
    second.start()

    assert caught_up(second)
    assert wait_for(lambda: uploads.calls == [arrived])
    time.sleep(0.2)
    assert uploads.calls == [arrived]
    assert second.logger.said("info", "queued 1 file to upload")


def test_a_first_start_on_an_empty_folder_writes_the_record(
    make_agent, uploads, folder, tmp_path
):
    """Or the next start would look for the first time again, and send nothing
    of what arrived in between."""
    state_path = tmp_path / "data" / STATE_FILENAME
    state_path.unlink()
    first = make_agent()
    first.start()
    assert caught_up(first)
    assert wait_for(state_path.exists)
    assert first.stop(timeout=10)

    arrived = write(folder / "x.raw")
    second = make_agent()
    second.start()

    assert caught_up(second)
    assert wait_for(lambda: uploads.calls == [arrived])


def test_the_start_after_a_refused_credential_records_the_folder(
    make_agent, uploads, check, folder, tmp_path
):
    """The refused start wrote the file but looked at nothing; the pending
    list it kept is still uploaded."""
    state_path = tmp_path / "data" / STATE_FILENAME
    state_path.unlink()
    left = write(folder / "left.raw")
    check[0] = CREDENTIAL_REJECTED
    refused = make_agent(timeout=3600)
    refused.start()
    assert wait_for(lambda: refused.logger.said("error", "credential was refused"))
    refused.uploader.enqueue(left)
    assert refused.stop(timeout=10)
    written = json.loads(state_path.read_text())
    assert written["pending"] == [left]
    assert "first_look" not in written

    before = write(folder / "before.raw")
    check[0] = CREDENTIAL_OK
    accepted = make_agent()
    accepted.start()

    assert caught_up(accepted)
    assert wait_for(lambda: uploads.calls == [left])
    time.sleep(0.2)
    assert before not in uploads.calls
    assert accepted.logger.said("info", "the 1 file in the watched folder")


def test_a_start_whose_state_file_cannot_be_read_sends_what_it_finds(
    make_agent, uploads, folder, tmp_path
):
    (tmp_path / "data" / STATE_FILENAME).write_bytes(b"{not json")
    fname = write(folder / "x.raw")
    agent = make_agent()
    agent.start()

    assert caught_up(agent)
    assert wait_for(lambda: uploads.calls == [fname])
    assert agent.logger.said("warning", "could not be read")
