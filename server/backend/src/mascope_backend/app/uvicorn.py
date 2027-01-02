"""
Uvicorn server entry point with main process initialization.
"""

import asyncio
import os
import time
from weakref import WeakKeyDictionary

import uvicorn
from uvicorn.config import STARTUP_FAILURE
from uvicorn.supervisors import Multiprocess
from uvicorn.supervisors.multiprocess import Process

from mascope_backend.app.startup import init_main_process
from mascope_backend.runtime import runtime


#: How long a worker may leave the supervisor's question unanswered, in
#: seconds, before it is taken for hung, killed and replaced.
#:
#: A healthy worker is silent for as long as a full garbage collection lasts,
#: which stops all of its threads. Measured on 24 CPUs beside 72 busy loops,
#: with the backend at nice 10: up to 5.4 s while it assigned samples, and up
#: to 29.4 s in the last stage of a batch pass over 81 samples, whose longest
#: collection takes 1 s of CPU time. At equal priority that stage was silent
#: for up to 3.1 s. The collection grows with what the worker holds, so twice
#: the longest leaves room for a batch of twice the size.
WORKER_ANSWER_TIMEOUT_S = 60


class WorkerSupervisor(Multiprocess):
    """uvicorn's supervisor of the workers, which does not wait for an answer
    and logs each worker it replaces.

    uvicorn's waits for each worker in turn, and does nothing else meanwhile:
    a long timeout would hold up a stop, and the replacement of a worker that
    died, by as much. This one looks for the answer in its next rounds, two a
    second. uvicorn also says what became of a worker in its own log alone,
    which ``log_level`` hides in :func:`run`.
    """

    def __init__(self, config: uvicorn.Config, sockets: list) -> None:
        super().__init__(config, sockets)
        #: When each worker that owes an answer was asked.
        self.asked: WeakKeyDictionary[Process, float] = WeakKeyDictionary()

    def keep_subprocess_alive(self) -> None:
        """Replace each worker that died or has not answered in time."""
        if self.should_exit.is_set():
            return
        timeout = self.config.timeout_worker_healthcheck
        for idx, worker in enumerate(self.processes):
            if worker.exitcode is not None:
                reason = f"died with exit code {worker.exitcode}"
            elif self._silence(worker) > timeout:
                reason = f"did not answer for {timeout} s and was killed"
            else:
                continue
            worker.kill()
            worker.join()

            if worker.exitcode == STARTUP_FAILURE:
                # uvicorn's rule: the next one would fail the same way.
                runtime.logger.error(
                    f"Worker {worker.pid} failed to start, so the backend stops."
                )
                self.should_exit.set()
                return

            replacement = Process(self.config, self.sockets)
            replacement.start()
            self.processes[idx] = replacement
            runtime.logger.warning(
                f"Worker {worker.pid} {reason}; worker {replacement.pid} takes "
                f"its place. The requests and runs it was working on are lost."
            )

    def _silence(self, worker: Process) -> float:
        """How long a worker has owed an answer. One that owes none is asked."""
        now = time.monotonic()
        try:
            if worker in self.asked and worker.parent_conn.poll():
                worker.parent_conn.recv()
                del self.asked[worker]
            if worker not in self.asked:
                self.asked[worker] = now
                worker.parent_conn.send(b"ping")
        except (OSError, EOFError):
            pass  # The pipe broke: the worker is dead or will not answer.
        return now - self.asked[worker]


def run():
    """
    Entry point to run Mascope server.

    Initialization flow:
    1. Main process initialization (runs once, always)
       - Database migrations
       - File system cleanup
       - Application state reset
    2. Start uvicorn with configured workers
    3. Each worker runs its own lifespan initialization
       - Redis connection
       - Per-worker application setup

    :raises Exception: If main process initialization fails
    """
    expose = os.environ.get("MASCOPE_DEVHOST")
    host = "0.0.0.0" if (runtime.mode == "prod" or expose) else "localhost"

    # --- Main process initialization ---
    # Run database migrations and cleanup ONCE before starting uvicorn
    asyncio.run(init_main_process())

    workers = runtime.config.get_worker_count()

    if runtime.mode == "dev" and workers > 1:
        runtime.logger.warning(
            f"You are using {workers} uvicorn workers which may cause memory issues on Windows "
            f"due to port-sharing issues on Windows which may lead to occasional http timeouts. "
            f"Consider using a single worker in development."
        )

    # Hot reload only works with single worker
    enable_reload = runtime.mode == "dev" and workers == 1

    runtime.logger.info(
        f"Starting uvicorn at {host}:{runtime.meta.api_port} "
        f"in {runtime.mode} mode with {workers} worker(s)"
    )

    if enable_reload:
        runtime.logger.info("Hot reload: ENABLED")
    elif runtime.mode == "dev":
        runtime.logger.info("Hot reload: DISABLED (multi-worker mode)")

    if expose:
        runtime.logger.warning("Exposing dev server to the network")

    options = {
        "app": "mascope_backend.app.socket_app:sio_app",
        "host": host,
        "port": runtime.meta.api_port,
        "workers": workers,
        "reload": enable_reload,
        "reload_excludes": ["libraries/sdk/**"] if enable_reload else None,
        "log_level": "critical",
        "use_colors": True,
        "timeout_worker_healthcheck": WORKER_ANSWER_TIMEOUT_S,
        # An upload's acquisition record travels in the headers of the
        # request that creates the upload: up to 16 KB of JSON, 22 KB once
        # encoded. By default the parser gives up on a request whose headers
        # have not all arrived within 16 KB, which is how a network delivers
        # ones this long.
        "h11_max_incomplete_event_size": 64 * 1024,
    }
    if workers > 1:
        # What uvicorn.run does for several workers, with our supervisor.
        config = uvicorn.Config(**options)
        WorkerSupervisor(config, sockets=[config.bind_socket()]).run()
    else:
        uvicorn.run(**options)
