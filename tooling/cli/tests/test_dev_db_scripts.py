"""
Tests for the development db script runner.

The runner finds the scripts by importing ``mascope_backend.db.scripts``, takes
a ``pg_dump`` before a run and starts the script with ``uv run``. Here
discovery, the prerequisites, the dump and ``subprocess.run`` are all
replaced, so nothing imports a script, reaches Docker or starts ``uv``.
"""

import subprocess

import pytest
import test_prod_db_scripts as prod
from test_prod_db_scripts import (  # noqa: F401  (fixtures, used by name)
    log_records,
    no_host_backend,
    skip_notices,
)
from typer.testing import CliRunner

from mascope_cli.cmd.dev.db import scripts


runner = CliRunner()

_SCRIPT = "prune_peak_assignment_runs"
_MODULE = f"{scripts._SCRIPTS_MODULE}.{_SCRIPT}"


class FakeUv:
    """Stand in for ``subprocess.run``: record each ``uv run`` asked for."""

    def __init__(self):
        self.calls: list[list[str]] = []

    def __call__(self, cmd, check=False, **kwargs):  # noqa: ARG002
        if list(cmd[:4]) != ["uv", "run", "python", "-m"]:
            raise AssertionError(f"unexpected command: {cmd}")
        self.calls.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    @property
    def executed_modules(self) -> list[str]:
        return [cmd[-1] for cmd in self.calls]


@pytest.fixture
def dev_runner(monkeypatch):
    """
    The dev runner with nothing outside the process reachable: one script
    that writes, Docker taken as ready, ``pg_dump`` refused, and ``uv run``
    recorded rather than started.
    """
    monkeypatch.setattr(scripts, "check_prerequisites", lambda _mode: True)
    monkeypatch.setattr(
        scripts,
        "_discover_scripts",
        lambda: {_SCRIPT: scripts._Script(module=_MODULE, writes_nothing=False)},
    )

    def _refuse(*args, **kwargs):  # noqa: ARG001
        raise AssertionError("pg_dump must not run")

    monkeypatch.setattr(scripts, "pg_dump", _refuse)
    uv = FakeUv()
    monkeypatch.setattr(scripts.subprocess, "run", uv)
    return uv


def test_run_skip_backup_under_yes_logs_the_notice_at_info(dev_runner, log_records):  # noqa: F811
    result = runner.invoke(
        scripts.dev_db_scripts_app, ["run", _SCRIPT, "--yes", "--skip-backup"]
    )

    assert result.exit_code == 0, result.output
    assert [lvl for lvl, _ in skip_notices(log_records)] == ["INFO"], log_records
    assert dev_runner.executed_modules == [_MODULE]


def test_run_skip_backup_at_the_terminal_warns_and_runs_once_confirmed(
    dev_runner,
    log_records,  # noqa: F811
):
    result = runner.invoke(
        scripts.dev_db_scripts_app,
        ["run", _SCRIPT, "--skip-backup"],
        input="y\ny\n",
    )

    assert result.exit_code == 0, result.output
    assert "WITHOUT a backup?" in result.output
    assert [lvl for lvl, _ in skip_notices(log_records)] == ["WARNING"], log_records
    assert dev_runner.executed_modules == [_MODULE]


def test_run_skip_backup_at_the_terminal_stops_when_refused(
    dev_runner,
    log_records,  # noqa: F811
):
    result = runner.invoke(
        scripts.dev_db_scripts_app,
        ["run", _SCRIPT, "--skip-backup"],
        input="y\nn\n",
    )

    assert result.exit_code == 1, result.output
    assert "WITHOUT a backup?" in result.output
    assert dev_runner.executed_modules == []


def test_both_runners_log_the_same_skip_backup_notice(
    dev_runner,
    log_records,  # noqa: F811
    no_host_backend,  # noqa: F811
    monkeypatch,
):
    # The block is copied in the two modules; a reworded notice in one of them
    # would otherwise go unseen.
    dev_result = runner.invoke(
        scripts.dev_db_scripts_app, ["run", _SCRIPT, "--yes", "--skip-backup"]
    )
    dev_notices = [msg for _, msg in skip_notices(log_records)]
    log_records.clear()

    # Both modules call the one `subprocess` module, so the prod container
    # replaces the dev stand-in only once the dev run is done.
    monkeypatch.setattr(prod.scripts, "check_prerequisites", lambda _mode: True)
    monkeypatch.setattr(prod.scripts, "pg_dump", scripts.pg_dump)
    container = prod.FakeContainer(names=[_SCRIPT])
    monkeypatch.setattr(prod.scripts.subprocess, "run", container)
    prod_result = runner.invoke(
        prod.scripts.prod_db_scripts_app, ["run", _SCRIPT, "--yes", "--skip-backup"]
    )
    prod_notices = [msg for _, msg in skip_notices(log_records)]

    assert dev_result.exit_code == 0, dev_result.output
    assert prod_result.exit_code == 0, prod_result.output
    assert len(dev_notices) == 1, dev_notices
    assert dev_notices == prod_notices
    assert container.executed_modules == [_MODULE]
