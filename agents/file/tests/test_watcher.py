"""Unit tests for the watcher wiring and failed_uploads exclusion in the agent.

Hermetic: the agent is built and not started, and the wait between two looks
at a file is patched out. Only the tests of the watcher's start, at the end,
start an observer, on the test's own folder.
"""

import os
import subprocess
import time
from queue import Empty

import pytest
from watchdog.events import FileCreatedEvent, FileMovedEvent

from mascope_file_agent import Agent, watcher


class StubLogger:
    def error(self, message):
        pass

    def warning(self, message):
        pass

    def info(self, message):
        pass

    def debug(self, message):
        pass


@pytest.fixture
def make_agent(monkeypatch, make_settings):
    monkeypatch.setattr(watcher, "POLL_INTERVAL", 0)

    def make(**settings):
        return Agent(make_settings(**settings), logger=StubLogger())

    return make


def test_recursive_flag_reaches_the_watcher(make_agent):
    agent = make_agent(recursive=True)
    assert agent.watcher.recursive is True
    # and the default stays non-recursive
    assert make_agent().watcher.recursive is False


def test_file_in_subfolder_is_queued(make_agent, tmp_path):
    agent = make_agent(recursive=True)
    sample = tmp_path / "day1" / "x.raw"
    sample.parent.mkdir()
    sample.write_text("data")

    agent.watcher.on_filesystem_object_created(str(sample))

    assert agent.uploader.jobs.get(timeout=5) == str(sample)


def test_file_in_failed_uploads_is_ignored(make_agent, tmp_path):
    # failed_uploads holds copies of files that already failed; picking
    # them up under recursive watching would loop them forever
    agent = make_agent(recursive=True)
    failed = tmp_path / "failed_uploads" / "x.raw"
    failed.parent.mkdir()
    failed.write_text("data")

    agent.watcher.on_filesystem_object_created(str(failed))

    with pytest.raises(Empty):
        agent.uploader.jobs.get(timeout=0.2)


def _moved(source, target):
    return FileMovedEvent(str(source), str(target))


def test_a_file_renamed_to_a_watched_name_is_taken(make_agent, tmp_path):
    """Acquisition software that writes x.tmp and renames it x.raw when done."""
    agent = make_agent()

    agent.watcher.handler.dispatch(_moved(tmp_path / "x.tmp", tmp_path / "x.raw"))

    assert agent.watcher._seen.get(timeout=5) == str(tmp_path / "x.raw")


def test_a_file_renamed_away_from_the_mask_is_left_alone(make_agent, tmp_path):
    """The observer reports a move when either name matches the mask.

    Taken under its new name, x.raw.bak would be refused for its extension and
    copied to failed_uploads, as though the agent had tried to upload it.
    """
    agent = make_agent()

    agent.watcher.handler.dispatch(_moved(tmp_path / "x.raw", tmp_path / "x.raw.bak"))

    with pytest.raises(Empty):
        agent.watcher._seen.get(timeout=0.2)


def test_a_move_is_judged_by_its_new_name_alone(make_agent, tmp_path):
    """A file that was once named as a record is taken under a data file's name.

    Watchdog drops a move when either name is ignored, unless told otherwise.
    """
    agent = make_agent()

    agent.watcher.handler.dispatch(
        _moved(tmp_path / "x.raw.mascope.json", tmp_path / "x.raw")
    )

    assert agent.watcher._seen.get(timeout=5) == str(tmp_path / "x.raw")


def test_a_file_in_a_subfolder_is_taken_when_subfolders_are_watched(
    make_agent, tmp_path
):
    """The mask names files, and a file deeper down has a longer path."""
    agent = make_agent(recursive=True)
    deeper = tmp_path / "run1" / "x.raw"

    agent.watcher.handler.dispatch(FileCreatedEvent(str(deeper)))

    assert agent.watcher._seen.get(timeout=5) == str(deeper)


def test_a_file_gone_before_it_is_complete_is_a_line_not_a_traceback(
    make_agent, tmp_path
):
    """Renamed or deleted within the second the watcher gives it to settle.

    It used to surface as "Unexpected error handling filesystem event" with a
    traceback, for the most ordinary thing acquisition software does.
    """
    agent = make_agent()
    said = []
    agent.logger.warning = said.append
    agent.logger.exception = pytest.fail

    agent.watcher.on_filesystem_object_created(str(tmp_path / "x.raw"))

    assert len(said) == 1
    assert said[0].startswith(
        "x.raw: not uploaded, as it was gone before it was complete"
    )
    with pytest.raises(Empty):
        agent.uploader.jobs.get(timeout=0.2)


# The tests below start the watcher itself: a real observer, on the test's own
# folder, whose emitter is told to fail as watchdog 7's Windows one does.


def _watched(path):
    return watcher.FileSystemWatcher(str(path), "*.raw", logger=StubLogger())


def test_a_folder_the_observer_cannot_open_is_named_in_the_error(tmp_path, unopenable):
    """watchdog 7 says only queue.Empty, two seconds after the open failed."""
    file_watcher = _watched(tmp_path)
    unopenable(file_watcher)

    with pytest.raises(OSError, match="The watched folder could not be opened") as e:
        file_watcher.start()

    message = str(e.value)
    assert str(tmp_path) in message
    assert "the account the agent runs as may read the folder" in message
    assert "the share is reachable" in message
    assert isinstance(e.value.__cause__, Empty)
    assert not file_watcher._watching


@pytest.mark.parametrize("failure", ["missing", "unopenable"])
def test_a_failed_start_leaves_no_thread_and_can_be_started_again(
    tmp_path, unopenable, own_threads, failure
):
    """Both failures leave the watcher as they found it: stop() has no wait."""
    folder = tmp_path / "watched"
    folder.mkdir()
    file_watcher = _watched(folder)
    before = own_threads()
    if failure == "missing":
        folder.rmdir()
    else:
        restore = unopenable(file_watcher)

    with pytest.raises(OSError):
        file_watcher.start()

    assert file_watcher.stop(timeout=5)
    assert file_watcher.observer.ident is None
    assert own_threads() <= before

    # The folder can be opened again: a second start watches it.
    if failure == "missing":
        folder.mkdir()
    else:
        restore()
    file_watcher.start()
    try:
        assert file_watcher._watching
        assert file_watcher.observer.is_alive()
    finally:
        assert file_watcher.stop(timeout=5)
    assert _wait_for(lambda: own_threads() <= before)


@pytest.mark.skipif(os.name != "nt", reason="an ACL of Windows' own")
@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_folder_the_account_may_not_list_is_named_in_the_error(tmp_path):
    """The real case: watchdog's reader thread is refused the folder.

    A deny entry for the test's own account on listing the folder, which is
    the right watchdog opens it for. The folder is still there to os.path.isdir,
    so the observer is what fails. The reader thread's traceback goes to
    threading's hook, which pytest reports as a warning.
    """
    folder = tmp_path / "denied"
    folder.mkdir()
    account = os.environ["USERNAME"]
    subprocess.run(
        ["icacls", str(folder), "/deny", f"{account}:(RD)"],
        check=True,
        capture_output=True,
    )
    try:
        file_watcher = _watched(folder)
        with pytest.raises(OSError, match="could not be opened") as e:
            file_watcher.start()
        assert str(folder) in str(e.value)
        assert isinstance(e.value.__cause__, Empty)
        assert file_watcher.stop(timeout=5)
    finally:
        subprocess.run(
            ["icacls", str(folder), "/remove:d", account],
            check=True,
            capture_output=True,
        )


def _wait_for(condition, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return condition()
