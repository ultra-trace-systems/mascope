"""Unit tests for the agent's record of its uploads: the state file.

Hermetic: the record is read from and written to the test's own folder.
"""

import json
import os
import threading
import time

import pytest

from mascope_file_agent import state
from mascope_file_agent.state import STATE_FILENAME, UploadRecord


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
        return [m for lvl, m in self.lines if lvl == level and text in m]


DAY = 24 * 60 * 60


@pytest.fixture
def state_path(tmp_path):
    return str(tmp_path / "data" / STATE_FILENAME)


@pytest.fixture
def sample(tmp_path):
    path = tmp_path / "x.raw"
    path.write_bytes(b"data")
    return str(path)


def record_at(path, max_age=7 * DAY):
    record = UploadRecord(path, RecordingLogger(), max_age=max_age)
    record.load()
    return record


def test_a_record_outlives_the_agent_that_wrote_it(tmp_path, state_path, sample):
    other = tmp_path / "y.raw"
    other.write_bytes(b"more")
    waiting = str(tmp_path / "z.raw")
    record = record_at(state_path)
    for path in (sample, str(other), waiting):
        assert record.add_pending(path)
    record.uploaded(sample, os.stat(sample))
    record.set_aside(str(other), os.stat(other))
    record.flush()

    again = record_at(state_path)

    assert again.knows(sample, os.stat(sample))
    assert again.knows(str(other), os.stat(other))
    assert again.previous_pending() == [waiting]
    assert again.is_pending(waiting)
    assert not again.is_pending(sample)


def test_the_file_holds_the_layout_the_module_documents(state_path, sample):
    record = record_at(state_path)
    record.add_pending(sample)
    record.uploaded(sample, os.stat(sample))
    record.add_pending("/data/y.raw")
    record.flush()

    with open(state_path, encoding="utf-8") as file:
        written = json.load(file)

    assert written["version"] == 1
    assert written["pending"] == ["/data/y.raw"]
    assert written["set_aside"] == []
    assert written["seeded"] == []
    assert "first_look" not in written
    (entry,) = written["uploaded"]
    assert entry["path"] == sample
    assert entry["size"] == 4
    assert entry["mtime_ns"] == os.stat(sample).st_mtime_ns
    assert entry["at"].endswith("Z")


def test_a_file_written_again_in_place_is_not_known(state_path, sample):
    record = record_at(state_path)
    record.uploaded(sample, os.stat(sample))

    with open(sample, "ab") as file:
        file.write(b"!")
    assert not record.knows(sample, os.stat(sample))

    # The same size, a later modification time.
    record.uploaded(sample, os.stat(sample))
    later = os.stat(sample).st_mtime + 10
    os.utime(sample, (later, later))
    assert not record.knows(sample, os.stat(sample))


def test_an_upload_with_no_stat_leaves_nothing_known(state_path, sample):
    record = record_at(state_path)
    record.add_pending(sample)
    record.uploaded(sample, None)

    assert not record.is_pending(sample)
    assert not record.knows(sample, os.stat(sample))


def test_a_file_is_pending_once_whatever_its_name_spells(tmp_path, state_path):
    record = record_at(state_path)

    assert record.add_pending(str(tmp_path / "x.raw"))
    assert not record.add_pending(str(tmp_path / "." / "x.raw"))
    record.discard(str(tmp_path / "x.raw"))
    assert record.add_pending(str(tmp_path / "x.raw"))


def test_a_missing_file_is_an_empty_record_with_one_line(state_path):
    record = record_at(state_path)

    assert record.previous_pending() == []
    assert record.first_look_due
    assert record.logger.said("info", "No upload record")
    assert not record.logger.said("warning", "")


def _write_file(state_path, document):
    os.makedirs(os.path.dirname(state_path), exist_ok=True)
    with open(state_path, "w", encoding="utf-8") as file:
        json.dump(document, file)


def test_a_file_written_before_any_look_is_still_due_its_first(state_path):
    """As a run whose credential was refused writes it: no catch-up ran."""
    _write_file(state_path, {"version": 1, "pending": ["/data/x.raw"]})

    record = record_at(state_path)

    assert record.first_look_due
    assert record.previous_pending() == ["/data/x.raw"]


def test_a_look_is_kept_in_the_file(state_path):
    record = record_at(state_path)
    record.looked()
    assert not record.first_look_due
    # Nothing else changed, and the file is written all the same: a first
    # start on an empty folder must not leave the next start a first look.
    record.flush()

    with open(state_path, encoding="utf-8") as file:
        written = json.load(file)
    assert written["first_look"].endswith("Z")
    again = record_at(state_path)
    assert not again.first_look_due

    # Looking again changes nothing, and keeps the first time.
    again.looked()
    writes = []
    again._write = writes.append
    again.flush()
    assert writes == []
    again.add_pending("/data/x.raw")
    again.flush()
    assert writes[0]["first_look"] == written["first_look"]


def test_a_file_that_cannot_be_read_is_due_no_first_look(state_path):
    """The brief's empty record: that start sends what it finds."""
    os.makedirs(os.path.dirname(state_path))
    with open(state_path, "wb") as file:
        file.write(b"{not json")

    assert not record_at(state_path).first_look_due


def test_a_first_look_that_is_not_a_time_is_no_look(state_path):
    _write_file(state_path, {"first_look": 3})

    assert record_at(state_path).first_look_due


def test_a_seeded_file_is_known_as_it_is(state_path, sample):
    record = record_at(state_path)

    assert record.seed(sample, os.stat(sample))
    record.flush()

    with open(state_path, encoding="utf-8") as file:
        (entry,) = json.load(file)["seeded"]
    assert entry["path"] == sample
    assert entry["size"] == 4
    assert entry["mtime_ns"] == os.stat(sample).st_mtime_ns
    assert entry["at"].endswith("Z")
    again = record_at(state_path)
    assert again.knows(sample, os.stat(sample))
    assert not again.is_pending(sample)
    with open(sample, "ab") as file:
        file.write(b"more")
    assert not again.knows(sample, os.stat(sample))


def test_a_file_being_handled_is_not_seeded(state_path, sample):
    """Its upload would be forgotten at a stop before it."""
    record = record_at(state_path)
    record.add_pending(sample)

    assert not record.seed(sample, os.stat(sample))
    assert record.is_pending(sample)
    assert not record.knows(sample, os.stat(sample))


def test_a_file_done_with_is_not_seeded_again(state_path, sample):
    record = record_at(state_path)
    record.set_aside(sample, os.stat(sample))
    record.flush()

    assert not record.seed(sample, os.stat(sample))
    record.flush()
    with open(state_path, encoding="utf-8") as file:
        written = json.load(file)
    assert written["seeded"] == []
    assert [e["path"] for e in written["set_aside"]] == [sample]


def test_an_upload_takes_a_seeded_file_over(state_path, sample):
    record = record_at(state_path)
    record.seed(sample, os.stat(sample))
    record.uploaded(sample, os.stat(sample))
    record.flush()

    with open(state_path, encoding="utf-8") as file:
        written = json.load(file)
    assert written["seeded"] == []
    assert [e["path"] for e in written["uploaded"]] == [sample]


@pytest.mark.parametrize(
    "content", [b"{not json", b"[1, 2]", b"\xff\xfe", b'{"uploaded": "x"}']
)
def test_an_unreadable_file_is_an_empty_record_and_a_warning(state_path, content):
    os.makedirs(os.path.dirname(state_path))
    with open(state_path, "wb") as file:
        file.write(content)

    record = record_at(state_path)

    assert record.previous_pending() == []
    if content.startswith(b'{"'):
        # Parsed, with nothing in it the record can use.
        return
    assert record.logger.said("warning", "could not be read")


def test_entries_that_are_not_entries_are_left_out(state_path, sample):
    os.makedirs(os.path.dirname(state_path))
    stat = os.stat(sample)
    good = {"path": sample, "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
    with open(state_path, "w", encoding="utf-8") as file:
        json.dump(
            {
                "uploaded": [good, {"path": sample}, "x.raw", {"size": 1}],
                "pending": ["/data/y.raw", 3, "", None],
            },
            file,
        )

    record = record_at(state_path)

    assert record.knows(sample, stat)
    assert record.previous_pending() == ["/data/y.raw"]


def test_keys_it_does_not_know_are_kept(state_path):
    os.makedirs(os.path.dirname(state_path))
    with open(state_path, "w", encoding="utf-8") as file:
        json.dump({"last_alive": "2027-01-01T00:00:00Z", "pending": []}, file)
    record = record_at(state_path)
    record.add_pending("/data/x.raw")
    record.flush()

    with open(state_path, encoding="utf-8") as file:
        written = json.load(file)

    assert written["last_alive"] == "2027-01-01T00:00:00Z"
    assert written["pending"] == ["/data/x.raw"]


def test_entries_older_than_the_catch_up_looks_are_dropped(
    monkeypatch, tmp_path, state_path, sample
):
    old = tmp_path / "old.raw"
    old.write_bytes(b"old")
    older = tmp_path / "older.raw"
    older.write_bytes(b"older")
    record = record_at(state_path, max_age=7 * DAY)
    now = time.time()
    monkeypatch.setattr(state, "_utc_now", lambda: _stamp(now - 8 * DAY))
    record.uploaded(str(old), os.stat(old))
    monkeypatch.setattr(state, "_utc_now", lambda: _stamp(now - 6 * DAY))
    record.uploaded(sample, os.stat(sample))
    monkeypatch.setattr(state, "_utc_now", lambda: _stamp(now - 8 * DAY))
    record.seed(str(older), os.stat(older))
    record.flush()

    again = record_at(state_path)

    assert again.knows(sample, os.stat(sample))
    assert not again.knows(str(old), os.stat(old))
    assert not again.knows(str(older), os.stat(older))


def test_with_the_catch_up_off_nothing_is_kept(state_path, sample):
    record = record_at(state_path, max_age=0)
    record.uploaded(sample, os.stat(sample))
    record.flush()

    assert not record_at(state_path).knows(sample, os.stat(sample))


def _stamp(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def test_nothing_is_written_until_something_changed(monkeypatch, state_path):
    record = record_at(state_path)
    writes = []
    monkeypatch.setattr(record, "_write", writes.append)

    record.flush()
    assert writes == []

    record.add_pending("/data/x.raw")
    record.flush()
    record.flush()
    assert len(writes) == 1

    # Already pending: no change.
    record.add_pending("/data/x.raw")
    record.discard("/data/y.raw")
    record.flush()
    assert len(writes) == 1


def test_a_record_kept_in_memory_writes_nothing(tmp_path):
    record = UploadRecord(None, RecordingLogger())
    record.load()
    record.add_pending(str(tmp_path / "x.raw"))
    record.flush()

    assert not record.kept
    assert os.listdir(tmp_path) == []


def test_a_write_that_fails_keeps_the_last_record_whole(
    monkeypatch, state_path, sample
):
    record = record_at(state_path)
    record.add_pending(sample)
    record.flush()
    with open(state_path, "rb") as file:
        before = file.read()

    def refuse(source, target):
        raise OSError("disk full")

    monkeypatch.setattr(state.os, "replace", refuse)
    record.uploaded(sample, os.stat(sample))
    record.flush()
    record.flush()

    with open(state_path, "rb") as file:
        assert file.read() == before
    # No half-written file left beside it.
    assert os.listdir(os.path.dirname(state_path)) == [STATE_FILENAME]
    # Said once, not at every flush.
    assert len(record.logger.said("warning", "Could not write")) == 1

    monkeypatch.undo()
    record.flush()
    assert record_at(state_path).knows(sample, os.stat(sample))
    assert record.logger.said("info", "is written again")


def test_a_locked_state_file_is_replaced_once_it_is_let_go(monkeypatch, state_path):
    """Windows refuses the move while a scanner holds the file open."""
    record = record_at(state_path)
    record.add_pending("/data/x.raw")
    replace = os.replace
    refusals = [PermissionError("locked")] * 2

    def locked(source, target):
        if refusals:
            raise refusals.pop()
        replace(source, target)

    monkeypatch.setattr(state.os, "replace", locked)
    monkeypatch.setattr(state, "_REPLACE_RETRY_DELAY_S", 0)
    record.flush()

    assert record_at(state_path).previous_pending() == ["/data/x.raw"]


def test_a_file_is_in_one_list_only(state_path, sample):
    """Set aside, put back and uploaded: it is an upload now, not a refusal."""
    record = record_at(state_path)
    record.set_aside(sample, os.stat(sample))
    record.uploaded(sample, os.stat(sample))
    record.flush()

    with open(state_path, encoding="utf-8") as file:
        written = json.load(file)

    assert written["set_aside"] == []
    assert [entry["path"] for entry in written["uploaded"]] == [sample]


def test_two_flushes_at_once_leave_the_newer_record(monkeypatch, state_path):
    """The upload loop's flush and the stop's can overlap."""
    record = record_at(state_path)
    written = []
    begun = []
    first_in = threading.Event()
    let_first_go = threading.Event()

    def write(document):
        # Recorded as each write ends, which is the order the file sees.
        begun.append(document)
        if len(begun) == 1:
            first_in.set()
            let_first_go.wait(5)
        written.append(list(document["pending"]))

    monkeypatch.setattr(record, "_write", write)
    record.add_pending("/data/old.raw")
    first = threading.Thread(target=record.flush)
    first.start()
    assert first_in.wait(5)
    record.add_pending("/data/new.raw")
    second = threading.Thread(target=record.flush)
    second.start()
    time.sleep(0.2)
    let_first_go.set()
    first.join(5)
    second.join(5)

    assert written[-1] == ["/data/old.raw", "/data/new.raw"]
