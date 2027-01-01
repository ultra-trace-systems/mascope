"""
Every database command exits 1 when its prerequisite check fails (MAS-1868).

``check_prerequisites`` returns False when no database is configured or when
``docker info`` does not answer. The commands used to ``return`` on that, so a
caller that reads the exit code, such as ``tooling/backup-cron.sh`` or the
assignment-prune timer's unit, saw success with nothing done. Each command is
run here with the Docker probe answering "not running" and every subprocess
refused, so a command that carried on past the check would fail differently.
"""

import subprocess

import pytest
from typer.testing import CliRunner

from mascope_cli.cmd.dev.db.main import dev_db_app
from mascope_cli.cmd.prod.db.main import prod_db_app
from mascope_cli.pg import utils as pg_utils
from mascope_cli.runtime import runtime


runner = CliRunner()

# (app, argv): one entry per `if not check_prerequisites(_MODE)` site.
COMMANDS = [
    pytest.param(prod_db_app, ["status"], id="prod-status"),
    pytest.param(prod_db_app, ["create"], id="prod-create"),
    pytest.param(prod_db_app, ["drop", "--yes"], id="prod-drop"),
    pytest.param(prod_db_app, ["restore", "--yes"], id="prod-restore"),
    pytest.param(prod_db_app, ["backup", "create"], id="prod-backup-create"),
    pytest.param(prod_db_app, ["script", "run", "any", "--yes"], id="prod-script-run"),
    pytest.param(dev_db_app, ["status"], id="dev-status"),
    pytest.param(dev_db_app, ["logs"], id="dev-logs"),
    pytest.param(dev_db_app, ["cli"], id="dev-cli"),
    pytest.param(dev_db_app, ["create"], id="dev-create"),
    pytest.param(dev_db_app, ["drop", "--yes"], id="dev-drop"),
    pytest.param(dev_db_app, ["restore", "--yes"], id="dev-restore"),
    pytest.param(dev_db_app, ["clone", "other", "--yes"], id="dev-clone"),
    pytest.param(dev_db_app, ["script", "run", "any", "--yes"], id="dev-script-run"),
]


def _refuse(*args, **kwargs):
    raise AssertionError(f"ran a subprocess after a failed check: {args!r}")


@pytest.fixture
def docker_down(monkeypatch):
    monkeypatch.setattr(pg_utils, "is_docker_running", lambda: False)
    monkeypatch.setattr(subprocess, "run", _refuse)
    monkeypatch.setattr(subprocess, "Popen", _refuse)
    monkeypatch.setattr(subprocess, "call", _refuse)
    monkeypatch.setattr(subprocess, "check_call", _refuse)
    monkeypatch.setattr(subprocess, "check_output", _refuse)


@pytest.mark.parametrize(("app", "argv"), COMMANDS)
def test_command_exits_1_when_docker_does_not_answer(docker_down, app, argv):
    result = runner.invoke(app, argv)

    assert result.exit_code == 1, result.output
    # A clean typer.Exit, not the AssertionError of a subprocess it went on to.
    assert not isinstance(result.exception, AssertionError), result.exception


def test_command_exits_1_when_no_database_is_configured(docker_down, monkeypatch):
    monkeypatch.setattr(runtime.full_config.backend, "database", None)

    result = runner.invoke(prod_db_app, ["backup", "create"])

    assert result.exit_code == 1, result.output
    assert not isinstance(result.exception, AssertionError), result.exception


def test_every_site_has_a_case():
    """A new `if not check_prerequisites` site needs a row in COMMANDS."""
    from pathlib import Path

    src = Path(pg_utils.__file__).resolve().parents[1] / "cmd"
    sites = sum(
        path.read_text(encoding="utf-8").count("if not check_prerequisites(")
        for path in src.rglob("*.py")
    )
    assert sites == len(COMMANDS)
