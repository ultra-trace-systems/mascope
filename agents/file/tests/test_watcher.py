"""Unit tests for the watcher wiring and failed_uploads exclusion in the agent.

Hermetic: the agent is built and not started, and the wait between two looks
at a file is patched out. Only the tests of the watcher's start, at the end,
start an observer, on the test's own folder.
"""

import errno
import os
import subprocess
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

    assert agent.watcher._seen.get(timeout=5) == (str(tmp_path / "x.raw"), None)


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

    assert agent.watcher._seen.get(timeout=5) == (str(tmp_path / "x.raw"), None)


def test_a_file_in_a_subfolder_is_taken_when_subfolders_are_watched(
    make_agent, tmp_path
):
    """The mask names files, and a file deeper down has a longer path."""
    agent = make_agent(recursive=True)
    deeper = tmp_path / "run1" / "x.raw"

    agent.watcher.handler.dispatch(FileCreatedEvent(str(deeper)))

    assert agent.watcher._seen.get(timeout=5) == (str(deeper), None)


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


# The test a complete file passes, a rename onto its own name, and the two
# reasons it can be refused for.


def _refusal(code, winerror=None):
    """What os.rename raises: with Windows' own code there, without elsewhere."""
    error = PermissionError(code, "refused")
    if winerror is not None:
        error.winerror = winerror
    return error


class WaitLog(StubLogger):
    """The errors and debug lines of a wait."""

    def __init__(self):
        self.errors = []
        self.debugs = []

    def error(self, message):
        self.errors.append(message)

    def debug(self, message):
        self.debugs.append(message)


@pytest.fixture
def waiting(monkeypatch, tmp_path):
    """A watcher whose renames are refused in turn, then allowed."""
    monkeypatch.setattr(watcher, "POLL_INTERVAL", 0)

    def make(*refusals):
        left = list(refusals)
        rename = os.rename

        def refused(source, target):
            if left:
                raise left.pop(0)
            rename(source, target)

        monkeypatch.setattr(os, "rename", refused)
        ready = []
        file_watcher = watcher.FileSystemWatcher(
            str(tmp_path), "*.raw", on_ready=[ready.append], logger=WaitLog()
        )
        return file_watcher, ready, left

    return make


@pytest.mark.parametrize(
    "denied",
    [
        # Windows gives a file in use the same errno: its own code decides.
        pytest.param((errno.EACCES, 5), id="windows"),
        pytest.param((errno.EACCES,), id="posix-eacces"),
        pytest.param((errno.EPERM,), id="posix-eperm"),
    ],
)
def test_a_folder_the_agent_may_not_rename_in_is_one_error_and_a_wait(
    waiting, tmp_path, denied
):
    """Said once, naming the folder and the right; a later grant heals it."""
    file_watcher, ready, left = waiting(*[_refusal(*denied) for _ in range(3)])
    sample = tmp_path / "day1" / "x.raw"
    sample.parent.mkdir()
    sample.write_text("data")

    file_watcher.on_filesystem_object_created(str(sample))

    assert left == []
    assert ready == [str(sample)]
    assert len(file_watcher.logger.errors) == 1
    message = file_watcher.logger.errors[0]
    assert message.startswith("x.raw: not uploaded yet")
    assert f"may not rename files in {sample.parent} (" in message
    assert "Modify right" in message


def test_each_file_refused_has_an_error_of_its_own(waiting, tmp_path):
    file_watcher, _, left = waiting()
    for name in ("x.raw", "y.raw"):
        left[:] = [_refusal(errno.EACCES, 5)]
        (tmp_path / name).write_text("data")
        file_watcher.on_filesystem_object_created(str(tmp_path / name))

    assert [e.split(":")[0] for e in file_watcher.logger.errors] == ["x.raw", "y.raw"]


def test_a_file_in_use_is_waited_for_without_an_error(waiting, tmp_path):
    file_watcher, ready, left = waiting(*[_refusal(errno.EACCES, 32) for _ in range(3)])
    sample = tmp_path / "x.raw"
    sample.write_text("data")

    file_watcher.on_filesystem_object_created(str(sample))

    assert left == []
    assert ready == [str(sample)]
    assert file_watcher.logger.errors == []
    assert file_watcher.logger.debugs == [f"File {sample} is not ready"] * 3


def test_a_refusal_after_a_file_in_use_is_still_said(waiting, tmp_path):
    """The right can go, or show as missing, only once the writer is done."""
    file_watcher, ready, _ = waiting(
        _refusal(errno.EACCES, 32), _refusal(errno.EACCES, 5)
    )
    sample = tmp_path / "x.raw"
    sample.write_text("data")

    file_watcher.on_filesystem_object_created(str(sample))

    assert ready == [str(sample)]
    assert len(file_watcher.logger.errors) == 1


def test_a_stop_ends_the_wait_on_a_refused_file(waiting, tmp_path):
    file_watcher, ready, _ = waiting(*[_refusal(errno.EACCES, 5) for _ in range(3)])
    dropped = []
    file_watcher.on_dropped = dropped.append
    sample = tmp_path / "x.raw"
    sample.write_text("data")
    file_watcher.logger.error = lambda message: file_watcher.shutdown_event.set()

    file_watcher.on_filesystem_object_created(str(sample))

    assert ready == []
    assert dropped == [str(sample)]


@pytest.mark.skipif(os.name != "nt", reason="an ACL of Windows' own")
def test_windows_refuses_a_rename_without_the_right_as_access_denied(waiting, tmp_path):
    """The real case: a folder the account may read and write but not rename in.

    A deny entry for the test's own account on deleting, which is the right a
    rename needs, on the folder and what is in it. Taking it away is the grant
    that heals the wait.
    """
    folder = tmp_path / "denied"
    folder.mkdir()
    account = os.environ["USERNAME"]
    subprocess.run(
        ["icacls", str(folder), "/deny", f"{account}:(OI)(CI)(DE,DC)"],
        check=True,
        capture_output=True,
    )

    def grant():
        subprocess.run(
            ["icacls", str(folder), "/remove:d", account, "/T"],
            check=True,
            capture_output=True,
        )

    try:
        sample = folder / "x.raw"
        sample.write_text("data")
        with pytest.raises(PermissionError) as e:
            os.rename(sample, sample)
        assert e.value.winerror == watcher.ERROR_ACCESS_DENIED
        assert sample.read_text() == "data"

        file_watcher, ready, _ = waiting()
        said = []

        def error(message):
            said.append(message)
            grant()

        file_watcher.logger.error = error
        file_watcher.on_filesystem_object_created(str(sample))

        assert len(said) == 1
        assert str(folder) in said[0]
        assert ready == [str(sample)]
    finally:
        grant()


@pytest.mark.skipif(os.name != "nt", reason="only Windows refuses the rename")
def test_windows_refuses_a_rename_of_an_open_file_as_in_use(waiting, tmp_path):
    """The real case of a writer: it holds the file open, then closes it."""
    sample = tmp_path / "x.raw"
    file_watcher, ready, _ = waiting()
    with open(sample, "w") as writer:
        writer.write("data")
        writer.flush()
        with pytest.raises(PermissionError) as e:
            os.rename(sample, sample)
        assert e.value.winerror == 32

        said = []

        def debug(message):
            said.append(message)
            writer.close()

        file_watcher.logger.debug = debug
        file_watcher.on_filesystem_object_created(str(sample))

    assert said == [f"File {sample} is not ready"]
    assert file_watcher.logger.errors == []
    assert ready == [str(sample)]


@pytest.mark.skipif(os.name != "nt", reason="only Windows has share modes")
@pytest.mark.parametrize("share", ["none", "read", "write"])
def test_windows_refuses_a_rename_whatever_the_writer_shares_but_deleting(
    growing, tmp_path, share
):
    """Another program's open file, shared for reading or for writing too.

    A rename needs the right to delete, so the file is in use to it unless the
    program that holds it shares that as well, which hardly any does.
    """
    sample = tmp_path / "x.h5"
    with growing(sample, share=share):
        with pytest.raises(PermissionError) as e:
            os.rename(sample, sample)
        assert e.value.winerror == 32
    os.rename(sample, sample)


@pytest.mark.skipif(os.name != "nt", reason="only Windows has share modes")
def test_windows_renames_an_open_file_shared_for_deleting(growing, tmp_path):
    """The one share the watcher does not see: the uploader's wait holds it."""
    sample = tmp_path / "x.h5"
    with growing(sample, share="delete"):
        os.rename(sample, sample)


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
def test_a_failed_start_leaves_no_thread_behind(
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
        unopenable(file_watcher)

    with pytest.raises(OSError):
        file_watcher.start()

    assert file_watcher.stop(timeout=5)
    assert file_watcher.observer.ident is None
    assert own_threads() <= before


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
