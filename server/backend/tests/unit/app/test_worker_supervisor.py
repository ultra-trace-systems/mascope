"""Tests: a worker that died or hangs is replaced, and the log says so.

uvicorn's supervisor kills a worker that does not answer in time and says so
in its own log alone, which the server hides. ``WorkerSupervisor`` takes its
place: it gives a busy worker longer, and waits for none. The workers here are
real processes of an app that does nothing; the tests run the supervisor's
rounds themselves, not its loop.
"""

import os
import signal
import time

import pytest
import uvicorn
from test_utils import captured_logs
from uvicorn.supervisors.multiprocess import SIGNALS, Process

from mascope_backend.app import uvicorn as launcher


pytestmark = pytest.mark.skipif(os.name == "nt", reason="stops workers with signals")


@pytest.fixture
def supervise(tmp_path, monkeypatch):
    """Starts a supervisor with its workers, which have a minute to answer."""
    (tmp_path / "app_that_does_nothing.py").write_text(
        "async def app(scope, receive, send):\n    pass\n"
    )
    monkeypatch.syspath_prepend(tmp_path)
    # uvicorn's supervisor takes over the process's signals when it is made.
    handlers = {sig: signal.getsignal(sig) for sig in SIGNALS}
    started = []

    def supervise(workers: int, app: str = "app_that_does_nothing:app"):
        config = uvicorn.Config(
            app,
            port=0,
            workers=workers,
            lifespan="off",
            log_level="critical",
            timeout_worker_healthcheck=60,
        )
        supervisor = launcher.WorkerSupervisor(config, [config.bind_socket()])
        started.append(supervisor)
        supervisor.init_processes()
        return supervisor

    yield supervise
    for supervisor in started:
        for worker in supervisor.processes:
            worker.kill()
            worker.join()
        for socket in supervisor.sockets:
            socket.close()
    for sig, handler in handlers.items():
        signal.signal(sig, handler)


def _one_round(supervisor) -> list[tuple[str, str]]:
    """The lines one round of the supervisor logs, each with its level."""
    with captured_logs(level="DEBUG") as records:
        supervisor.keep_subprocess_alive()
    return [
        (record["level"].name, record["message"])
        for record in records
        if record["function"] == "keep_subprocess_alive"
    ]


def _hang(worker: Process) -> None:
    """Stop a worker where it is: it runs no more, and is not dead."""
    os.kill(worker.pid, signal.SIGSTOP)
    os.waitpid(worker.pid, os.WUNTRACED)


def test_a_worker_that_answers_is_left_alone(supervise):
    supervisor = supervise(workers=1)
    (worker,) = supervisor.processes
    # Any answer that is there by the next round is in time.
    supervisor.config.timeout_worker_healthcheck = 0

    for _ in range(3):
        assert _one_round(supervisor) == []
        assert worker.parent_conn.poll(60), "the worker was asked and answers"

    assert supervisor.processes == [worker]


def test_a_worker_that_hangs_is_replaced_and_logged(supervise):
    supervisor = supervise(workers=1)
    (hung,) = supervisor.processes
    supervisor.config.timeout_worker_healthcheck = 0.01
    _hang(hung)

    assert _one_round(supervisor) == [], "it was only asked"
    time.sleep(0.02)
    ((level, message),) = _one_round(supervisor)

    (replacement,) = supervisor.processes
    assert hung.exitcode == -signal.SIGKILL
    assert replacement.ping(timeout=60)
    assert level == "WARNING"
    assert f"Worker {hung.pid} did not answer for 0.01 s and was killed" in message
    assert f"worker {replacement.pid} takes its place" in message


def test_a_worker_whose_pipe_broke_is_replaced(supervise):
    """It cannot be asked any more, which must not end the supervisor."""
    supervisor = supervise(workers=1)
    (worker,) = supervisor.processes
    supervisor.config.timeout_worker_healthcheck = 0.01
    worker.parent_conn.close()

    assert _one_round(supervisor) == []
    time.sleep(0.02)
    ((level, message),) = _one_round(supervisor)

    assert supervisor.processes != [worker]
    assert level == "WARNING"
    assert f"Worker {worker.pid} did not answer" in message


def test_a_worker_that_died_is_replaced_beside_one_that_hangs(supervise):
    """A hung worker's minute holds up neither the others nor a stop."""
    supervisor = supervise(workers=2)
    hung, dead = supervisor.processes
    _hang(hung)
    # The first round only asks. The next one looks for the hung worker's
    # answer, which is where it could wait.
    assert _one_round(supervisor) == []
    os.kill(dead.pid, signal.SIGKILL)
    dead.join()

    began = time.monotonic()
    ((level, message),) = _one_round(supervisor)
    assert time.monotonic() - began < 30

    still_hung, replacement = supervisor.processes
    assert still_hung is hung
    assert replacement.ping(timeout=60)
    assert level == "WARNING"
    assert f"Worker {dead.pid} died with exit code -9" in message


def test_a_worker_that_cannot_start_stops_the_backend_and_is_logged(supervise):
    supervisor = supervise(workers=1, app="no_such_module:app")
    (failed,) = supervisor.processes
    failed.join()

    ((level, message),) = _one_round(supervisor)

    assert supervisor.should_exit.is_set()
    assert supervisor.processes == [failed]
    assert level == "ERROR"
    assert f"Worker {failed.pid} failed to start" in message


def test_the_workers_of_the_backend_get_the_longer_time(started_with):
    config = started_with(workers=4)

    assert config.workers == 4
    assert config.timeout_worker_healthcheck == launcher.WORKER_ANSWER_TIMEOUT_S
