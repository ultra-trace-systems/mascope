"""Shared fixtures for the File Agent tests.

Every request the agent makes reports the service name and version its
process has set on the SDK, and a process that runs an agent sets them with
``identity()`` before it does anything else. A test that exercised a module
without that call would see the SDK's own defaults - a configuration the
agent never runs in. The same call is made here so each test starts from the
agent's real identity.
"""

import contextlib
import ctypes
import functools
import os
import queue
import signal
import subprocess
import sys
import threading
from pathlib import Path

import pytest
import requests

import mascope_sdk
from mascope_file_agent import AgentSettings, identity


@pytest.fixture(autouse=True)
def agent_sdk_identity(monkeypatch):
    # Through monkeypatch first, so that what the call sets is undone after
    # the test: the identity is the SDK's, and outlives any one agent.
    for name in ("SERVICE_NAME", "AGENT_VERSION", "VERIFY_TLS"):
        monkeypatch.setattr(mascope_sdk, name, getattr(mascope_sdk, name))
    identity()


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Fail a test that reaches a network, and keep it from getting there.

    Every test stands in for the server at the function that would ask it, so
    a request that gets as far as a session is one nobody stood in for. It is
    refused as an unreachable server would refuse it, since the code that made
    it may be on a thread where nothing else would be seen, and reported when
    the test ends.
    """
    reached = []

    def refuse(self, method, url, **kwargs):
        reached.append(f"{method} {url}")
        raise requests.exceptions.ConnectionError("a test reached the network")

    monkeypatch.setattr(requests.sessions.Session, "request", refuse)
    yield
    assert not reached, f"reached the network: {sorted(set(reached))}"


@pytest.fixture
def make_settings(tmp_path):
    """Settings an agent can run on, watching the test's own folder."""

    def make(**overrides):
        return AgentSettings(
            **{
                "host": "mascope.example.com",
                "access_token": "tok",
                "source": str(tmp_path),
                "instrument": "Orbi-Lab2",
                **overrides,
            }
        )

    return make


@pytest.fixture
def own_threads():
    """A function: the threads alive now, but for watchdog's shared ones.

    On Linux, the first emitter an observer makes starts a reader of the
    process's one inotify descriptor, with a dispatcher, and both run until
    the process exits whoever made them. They are nobody's to stop.
    """

    def alive():
        return {
            thread
            for thread in threading.enumerate()
            if type(thread).__name__ != "InotifyFD"
            and thread.name != "InotifyFD-Dispatcher"
        }

    return alive


@pytest.fixture
def unopenable():
    """Make a watcher's observer fail to open its folder, as on Windows.

    watchdog 7's Windows observer opens the folder on a reader thread of its
    own, and its emitter's start waits two seconds for that thread. A folder
    the account may not read, or a share that is offline, ends the reader
    and runs the wait out: the emitter's start raises ``queue.Empty``, and the
    observer's start raises it on, as here. The observer's own code around
    the emitter's start is watchdog's, real on every platform.

    Called with a :class:`FileSystemWatcher`, it returns a function that
    lets the folder be opened again.
    """

    def make(file_watcher):
        observer = file_watcher.observer
        emitter_class = observer._emitter_class

        class Unopenable(emitter_class):
            def on_thread_start(self):
                raise queue.Empty

        observer._emitter_class = Unopenable

        def restore():
            observer._emitter_class = emitter_class

        return restore

    return make


@pytest.fixture
def ctrl_c():
    """A real SIGINT for the thread that calls it, with Python's own handler.

    Python acts on a signal where it next looks for one, which here is as
    the call returns. It goes through the C library, because
    ``signal.raise_signal`` acts on it before it returns, and the handler is
    Python's whatever the suite was started with: a run started with
    interrupts ignored has none.
    """
    libc = ctypes.CDLL("ucrtbase" if os.name == "nt" else None)
    before = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        yield functools.partial(getattr(libc, "raise"), int(signal.SIGINT))
    finally:
        signal.signal(signal.SIGINT, before)


@pytest.fixture
def growing():
    """A file another process holds open and writes to, as a context.

    Called with a path, how often to write and the share to open it with
    (``growing_file.py``), it is entered once the file is open, and closes the
    file when it is left.
    """

    @contextlib.contextmanager
    def grow(path, every=0.1, share="write"):
        script = Path(__file__).with_name("growing_file.py")
        with subprocess.Popen(
            [sys.executable, str(script), str(path), str(every), share],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        ) as writer:
            try:
                assert writer.stdout.readline() == "open\n"
                yield writer
            finally:
                writer.stdin.close()
                writer.wait(30)
        assert writer.returncode == 0

    return grow
