"""Fixtures for the tests of how the server is started."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import uvicorn

from mascope_backend.app import uvicorn as launcher


@pytest.fixture
def started_with(monkeypatch):
    """The uvicorn config ``run`` starts a number of workers with.

    One worker goes through ``uvicorn.run``, several through our supervisor,
    which is what production runs. Neither is started.
    """

    def started_with(workers: int) -> uvicorn.Config:
        started = []
        monkeypatch.setattr(launcher, "init_main_process", MagicMock())
        monkeypatch.setattr(launcher.asyncio, "run", lambda coroutine: None)
        monkeypatch.setattr(launcher.runtime.config, "workers", workers)
        monkeypatch.setattr(uvicorn.Config, "bind_socket", lambda config: None)
        monkeypatch.setattr(
            uvicorn, "run", lambda **options: started.append(uvicorn.Config(**options))
        )
        monkeypatch.setattr(
            launcher,
            "WorkerSupervisor",
            lambda config, sockets: SimpleNamespace(run=lambda: started.append(config)),
        )

        launcher.run()

        (config,) = started
        return config

    return started_with
