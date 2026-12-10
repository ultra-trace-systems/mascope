"""
Tests for the production db script runner.

Everything the runner needs lives in the backend container: the interpreter
path differs between image builds (``/opt/uv/tools`` on current images,
``/root/.local/share/uv/tools`` on legacy ones), and the scripts themselves
are only guaranteed to exist there - the standalone operator CLI ships without
``mascope_backend``. So the runner probes the container at runtime for both,
and these tests drive it with ``subprocess.run`` stubbed to answer as the
container would.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from loguru import logger
from typer.testing import CliRunner

from mascope_cli.cmd.prod.db import scripts
from mascope_cli.pg import script_writes_nothing
from mascope_cli.runtime import runtime


runner = CliRunner()

# Guarded the same way as test_systemd_units.py: repo-root tooling/systemd is
# not present in every checkout or packaged layout, and a missing directory
# should skip rather than fail with an unrelated FileNotFoundError.
SYSTEMD_DIR = Path(__file__).resolve().parents[3] / "tooling" / "systemd"

CONTAINER = "mascope_prod_backend"
CONTAINER_PYTHON = "/opt/uv/tools/mascope/bin/python"

#: A discovered script, for the tests that stand in for a whole discovery.
_HOST_SCRIPT = scripts._Script(module="x.from_host", writes_nothing=False)


def _fake_run(returncode: int, stdout: str):
    """Return a subprocess.run stand-in yielding a fixed CompletedProcess."""

    def _run(cmd, capture_output=False, text=False, check=False):  # noqa: ARG001
        return subprocess.CompletedProcess(cmd, returncode, stdout, "")

    return _run


class FakeContainer:
    """
    Stand in for ``subprocess.run`` against the backend container.

    Answers the runner's three ``docker exec`` calls the way the container
    would: the ``sh -c`` interpreter probe, the ``python -c`` script listing,
    and the ``python -m`` script run. Records every command so a test can
    assert on what would have reached docker.
    """

    def __init__(
        self,
        *,
        python=CONTAINER_PYTHON,
        names=(),
        writes_nothing=(),
        run_exit=0,
        interrupt=False,
        pgrep=None,
    ):
        self.python = python
        self.names = list(names)
        self.writes_nothing = set(writes_nothing)
        self.run_exit = run_exit
        #: Ctrl+C on the host while the script runs: ``subprocess.run`` raises.
        self.interrupt = interrupt
        #: What the ``pgrep`` after an interrupt answers: an exit code, or an
        #: exception to raise in its place.
        self.pgrep = pgrep
        self.calls: list[list[str]] = []

    def __call__(self, cmd, capture_output=False, text=False, check=False, **kwargs):  # noqa: ARG002
        self.calls.append(list(cmd))
        if cmd[:2] != ["docker", "exec"]:
            raise AssertionError(f"unexpected command: {cmd}")
        if "pgrep" in cmd:
            if self.pgrep is None:
                raise AssertionError(f"unexpected pgrep: {cmd}")
            if isinstance(self.pgrep, BaseException):
                raise self.pgrep
            code, stderr = (
                self.pgrep if isinstance(self.pgrep, tuple) else (self.pgrep, "")
            )
            return subprocess.CompletedProcess(cmd, code, "", stderr)
        if "sh" in cmd:
            if self.python is None:
                return subprocess.CompletedProcess(cmd, 1, "", "")
            return subprocess.CompletedProcess(cmd, 0, self.python + "\n", "")
        if "-c" in cmd:
            assert cmd[cmd.index("-c") - 1] == self.python
            return subprocess.CompletedProcess(
                cmd,
                0,
                "".join(f"{n} {n in self.writes_nothing}\n" for n in self.names),
                "",
            )
        if "-m" in cmd:
            if self.interrupt:
                raise KeyboardInterrupt
            return subprocess.CompletedProcess(cmd, self.run_exit, "", "")
        raise AssertionError(f"unexpected command: {cmd}")

    @property
    def executed_modules(self) -> list[str]:
        return [cmd[cmd.index("-m") + 1] for cmd in self.calls if "-m" in cmd]


@pytest.fixture
def no_host_backend(monkeypatch):
    """
    Make the host look like an operator install: no ``mascope_backend``.

    ``None`` in ``sys.modules`` is the import system's "known missing" marker,
    so ``import mascope_backend`` - and ``find_spec`` on anything beneath it -
    raises ModuleNotFoundError exactly as on a host where the package was never
    installed. Cached submodules are dropped too, or ``find_spec`` would hand
    back the cached package without consulting the parent.
    """
    for name in list(sys.modules):
        if name == "mascope_backend" or name.startswith("mascope_backend."):
            monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "mascope_backend", None)


@pytest.fixture
def stack_up(monkeypatch):
    """Pretend Docker and the database config are in place."""
    monkeypatch.setattr(scripts, "check_prerequisites", lambda _mode: True)


@pytest.fixture
def no_backup(monkeypatch):
    """Fail the test if the runner reaches for pg_dump."""

    def _refuse(*args, **kwargs):  # noqa: ARG001
        raise AssertionError("pg_dump must not run")

    monkeypatch.setattr(scripts, "pg_dump", _refuse)


@pytest.fixture
def log_lines():
    """
    Collect the runner's log messages.

    The CLI's terminal sink is bound to the real stdout at configure time, so
    CliRunner's captured output never sees loguru records; a sink of our own
    does.

    Configure first, then add the sink: configuring calls `logger.remove()`,
    which takes every handler with it, and the first CLI command in a process
    is what triggers it - so a sink added before that vanished, and every test
    using this fixture passed in a full run and failed when it was the only
    one.
    """
    runtime.reload_config()
    lines: list[str] = []
    handler = logger.add(
        lambda message: lines.append(message.record["message"]), level="DEBUG"
    )
    yield lines
    logger.remove(handler)


@pytest.fixture
def log_records():
    """
    Collect the runner's log records as ``(level name, message)`` pairs.

    ``log_lines`` with the level kept, for the tests that read at which level
    a notice was logged. Configured before the sink is added, for the reason
    ``log_lines`` gives.
    """
    runtime.reload_config()
    records: list[tuple[str, str]] = []
    handler = logger.add(
        lambda message: records.append(
            (message.record["level"].name, message.record["message"])
        ),
        level="DEBUG",
    )
    yield records
    logger.remove(handler)


#: The start of the notice both runners log for --skip-backup.
SKIP_NOTICE = "Skipping pre-script backup (--skip-backup)."


def skip_notices(records: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """The --skip-backup notices among ``log_records``, level and text."""
    return [(lvl, msg) for lvl, msg in records if msg.startswith(SKIP_NOTICE)]


# --- discovery ------------------------------------------------------------


def test_host_discovery_is_empty_without_the_backend_package(no_host_backend):
    # The original crash: find_spec imports the parent package first, so on an
    # operator install it raised ModuleNotFoundError out of `list` and `run`
    # instead of returning None.
    assert scripts._discover_host_scripts() == {}


def test_container_discovery_asks_the_container_python(monkeypatch):
    container = FakeContainer(
        names=["prune_peak_assignment_runs", "seed_demo"],
        writes_nothing=["seed_demo"],
    )
    monkeypatch.setattr(scripts.subprocess, "run", container)

    found = scripts._discover_container_scripts(CONTAINER, CONTAINER_PYTHON)

    assert found == {
        "prune_peak_assignment_runs": scripts._Script(
            module="mascope_backend.db.scripts.prune_peak_assignment_runs",
            writes_nothing=False,
        ),
        # Not what seed_demo does - it is the only other name here, and what
        # matters is that the flag travels per script rather than per run.
        "seed_demo": scripts._Script(
            module="mascope_backend.db.scripts.seed_demo", writes_nothing=True
        ),
    }
    (cmd,) = container.calls
    assert cmd[:3] == ["docker", "exec", CONTAINER]
    assert cmd[3:5] == [CONTAINER_PYTHON, "-c"]


def test_container_discovery_reports_a_failed_probe_as_unknown(monkeypatch):
    # None, not {}: the caller must be able to tell "could not ask" from "an
    # empty package", because only the former warrants the host fallback.
    monkeypatch.setattr(scripts.subprocess, "run", _fake_run(1, ""))
    assert scripts._discover_container_scripts(CONTAINER, CONTAINER_PYTHON) is None


def test_container_discovery_ignores_noise_on_stdout(monkeypatch):
    # Whatever else ends up on stdout, only a line of exactly a module name
    # and a flag is offered. A line of prose parses as neither, and a name on
    # its own is a line this runner did not print - both are dropped rather
    # than guessed at, since the guess would be a module path to execute.
    monkeypatch.setattr(
        scripts.subprocess,
        "run",
        _fake_run(0, "\nseed_demo False\nnot a module\n  \nlonely_name\n"),
    )
    found = scripts._discover_container_scripts(CONTAINER, CONTAINER_PYTHON)
    assert list(found) == ["seed_demo"]


def test_discovery_prefers_the_container_over_the_host(monkeypatch):
    monkeypatch.setattr(
        scripts.subprocess, "run", FakeContainer(names=["from_container"])
    )
    monkeypatch.setattr(
        scripts, "_discover_host_scripts", lambda: {"from_host": _HOST_SCRIPT}
    )
    assert list(scripts._discover_scripts(CONTAINER, CONTAINER_PYTHON)) == [
        "from_container"
    ]


def test_discovery_falls_back_to_the_host_without_a_container_python(monkeypatch):
    monkeypatch.setattr(
        scripts, "_discover_host_scripts", lambda: {"from_host": _HOST_SCRIPT}
    )
    assert list(scripts._discover_scripts(CONTAINER, None)) == ["from_host"]


def test_the_listing_snippet_lists_the_package_by_file(tmp_path):
    # The snippet runs inside the container, where no other test reaches, so
    # run it here against a synthetic package laid out like the real one: a
    # regular mascope_backend.db with a namespace scripts/ directory (no
    # __init__.py). Modules are listed; a subpackage, a private helper and
    # __pycache__ are not.
    pkg = tmp_path / "mascope_backend"
    (pkg / "db" / "scripts" / "helpers").mkdir(parents=True)
    (pkg / "db" / "scripts" / "__pycache__").mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "db" / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "db" / "scripts" / "helpers" / "__init__.py").write_text(
        "", encoding="utf-8"
    )
    for name in ("prune_peak_assignment_runs", "require_password_change", "_shared"):
        (pkg / "db" / "scripts" / f"{name}.py").write_text(
            "def main():\n    pass\n", encoding="utf-8"
        )
    # One that declares it writes nothing, and one that only talks about it:
    # the runner skips the pre-script dump on the strength of this line, so a
    # docstring or a comment mentioning it must not count.
    (pkg / "db" / "scripts" / "a_report.py").write_text(
        "WRITES_NOTHING = True  # only reads\n\n\ndef main():\n    pass\n",
        encoding="utf-8",
    )
    (pkg / "db" / "scripts" / "talks_about_it.py").write_text(
        '"""Unlike a report, WRITES_NOTHING = True does not hold here."""\n'
        "# WRITES_NOTHING = True\n\n\ndef main():\n    pass\n",
        encoding="utf-8",
    )
    (pkg / "db" / "scripts" / "__pycache__" / "stale.cpython-312.pyc").write_bytes(b"")

    # PYTHONPATH first so the synthetic package shadows the workspace one.
    env = dict(os.environ, PYTHONPATH=str(tmp_path))
    result = subprocess.run(
        [sys.executable, "-c", scripts._LIST_SCRIPTS_SNIPPET],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert [line.split() for line in result.stdout.splitlines()] == [
        ["a_report", "True"],
        ["prune_peak_assignment_runs", "False"],
        ["require_password_change", "False"],
        ["talks_about_it", "False"],
    ]


# --- list / run on an operator install --------------------------------------


def test_list_shows_the_container_scripts_without_a_host_package(
    no_host_backend, monkeypatch, log_lines
):
    container = FakeContainer(
        names=["prune_peak_assignment_runs", "require_password_change"]
    )
    monkeypatch.setattr(scripts.subprocess, "run", container)

    result = runner.invoke(scripts.prod_db_scripts_app, ["list"])

    assert result.exit_code == 0, result.output
    assert "  prune_peak_assignment_runs" in log_lines
    assert "  require_password_change" in log_lines
    # Probe, then listing - both inside the backend container.
    assert [cmd[2] for cmd in container.calls] == [CONTAINER, CONTAINER]


def test_list_fails_clearly_when_the_stack_is_down_on_an_operator_install(
    no_host_backend, monkeypatch, log_lines
):
    monkeypatch.setattr(scripts.subprocess, "run", FakeContainer(python=None))

    result = runner.invoke(scripts.prod_db_scripts_app, ["list"])

    assert result.exit_code == 1
    assert any(CONTAINER in line and "must be running" in line for line in log_lines), (
        log_lines
    )


def test_list_falls_back_to_the_host_install_when_the_stack_is_down(
    monkeypatch, log_lines
):
    # A monorepo install still has something to show - flagged as such, since
    # the host's copy need not match the deployed image.
    monkeypatch.setattr(scripts.subprocess, "run", FakeContainer(python=None))
    monkeypatch.setattr(
        scripts, "_discover_host_scripts", lambda: {"seed_demo": _HOST_SCRIPT}
    )

    result = runner.invoke(scripts.prod_db_scripts_app, ["list"])

    assert result.exit_code == 0, result.output
    assert "  seed_demo" in log_lines
    assert any("not running" in line for line in log_lines), log_lines


def test_run_executes_a_container_script_without_a_host_package(
    no_host_backend, stack_up, no_backup, monkeypatch
):
    # The nightly mascope-assignment-prune unit's exact invocation, on a host
    # with only the operator CLI installed - previously a ModuleNotFoundError
    # on every timer firing.
    container = FakeContainer(names=["prune_peak_assignment_runs"])
    monkeypatch.setattr(scripts.subprocess, "run", container)
    monkeypatch.setenv("MASCOPE_PRUNE_DRY_RUN", "1")

    result = runner.invoke(
        scripts.prod_db_scripts_app,
        ["run", "prune_peak_assignment_runs", "--yes", "--skip-backup"],
    )

    assert result.exit_code == 0, result.output
    assert container.executed_modules == [
        "mascope_backend.db.scripts.prune_peak_assignment_runs"
    ]
    run_cmd = container.calls[-1]
    assert run_cmd[: run_cmd.index(CONTAINER)] == [
        "docker",
        "exec",
        "-e",
        "MASCOPE_PRUNE_DRY_RUN=1",
    ]
    assert run_cmd[run_cmd.index(CONTAINER) + 1] == CONTAINER_PYTHON


def test_run_refuses_an_unknown_script_before_backing_up(
    no_host_backend, stack_up, no_backup, monkeypatch
):
    container = FakeContainer(names=["prune_peak_assignment_runs"])
    monkeypatch.setattr(scripts.subprocess, "run", container)

    result = runner.invoke(
        scripts.prod_db_scripts_app, ["run", "prune_peak_assignmnet_runs", "--yes"]
    )

    assert result.exit_code == 1
    assert container.executed_modules == []


def test_run_fails_before_backing_up_when_the_stack_is_down(
    no_host_backend, stack_up, no_backup, monkeypatch, log_lines
):
    # Previously the backup was taken first and the run failed afterwards.
    container = FakeContainer(python=None)
    monkeypatch.setattr(scripts.subprocess, "run", container)

    result = runner.invoke(
        scripts.prod_db_scripts_app, ["run", "prune_peak_assignment_runs", "--yes"]
    )

    assert result.exit_code == 1
    assert container.executed_modules == []
    assert any("must be running" in line for line in log_lines), log_lines


def test_run_propagates_the_script_exit_code(
    no_host_backend, stack_up, no_backup, monkeypatch
):
    container = FakeContainer(names=["prune_peak_assignment_runs"], run_exit=3)
    monkeypatch.setattr(scripts.subprocess, "run", container)

    result = runner.invoke(
        scripts.prod_db_scripts_app,
        ["run", "prune_peak_assignment_runs", "--yes", "--skip-backup"],
    )

    assert result.exit_code == 3


# --- Ctrl+C during a run ----------------------------------------------------

_PRUNE = "mascope_backend.db.scripts.prune_peak_assignment_runs"

#: Programs that would send a signal into the container: the runner runs
#: none after a Ctrl+C, and names none, since whether one interrupt is safe
#: is each script's own page to say.
_SIGNALLING = ("kill", "pkill", "killall")


def _interrupted_run(monkeypatch, pgrep):
    container = FakeContainer(
        names=["prune_peak_assignment_runs"], interrupt=True, pgrep=pgrep
    )
    monkeypatch.setattr(scripts.subprocess, "run", container)
    result = runner.invoke(
        scripts.prod_db_scripts_app,
        ["run", "prune_peak_assignment_runs", "--yes", "--skip-backup"],
    )
    return container, result


def _assert_sends_no_signal(container, log_lines):
    for cmd in container.calls:
        assert not any(word in cmd for word in _SIGNALLING), cmd
    # The one question asked after the interrupt, and only of that script.
    pgreps = [cmd for cmd in container.calls if "pgrep" in cmd]
    assert pgreps == [["docker", "exec", CONTAINER, "pgrep", "-f", _PRUNE]]
    assert not any("pkill" in line or "kill " in line for line in log_lines)


def test_ctrl_c_says_the_script_still_runs_in_the_container(
    no_host_backend, stack_up, monkeypatch, log_lines
):
    container, result = _interrupted_run(monkeypatch, pgrep=0)

    assert result.exit_code == 130
    (warning,) = [line for line in log_lines if "Ctrl+C" in line]
    assert f"{_PRUNE} is still running in '{CONTAINER}'" in warning
    assert f"docker exec {CONTAINER} pgrep -f {_PRUNE}" in warning
    assert ".backend.log" in warning
    assert "docs/maintaining.md" in warning
    assert "Do not start it again while it runs" in warning
    _assert_sends_no_signal(container, log_lines)


def test_ctrl_c_says_when_the_script_has_ended_already(
    no_host_backend, stack_up, monkeypatch, log_lines
):
    container, result = _interrupted_run(monkeypatch, pgrep=1)

    assert result.exit_code == 130
    (warning,) = [line for line in log_lines if "Ctrl+C" in line]
    assert f"{_PRUNE} has ended in '{CONTAINER}'" in warning
    assert "still running" not in warning
    assert "may still be running" not in warning
    _assert_sends_no_signal(container, log_lines)


@pytest.mark.parametrize(
    "pgrep",
    [
        # docker exits 1 here, as pgrep does on no match: told apart by the
        # daemon's error on stderr (checked against a real docker).
        pytest.param(
            (1, "Error response from daemon: No such container: x\n"),
            id="no such container",
        ),
        pytest.param(125, id="docker exec failed"),
        pytest.param(127, id="no pgrep in the image"),
        pytest.param(subprocess.TimeoutExpired("docker", 10), id="no answer"),
        pytest.param(OSError("no docker"), id="no docker binary"),
        pytest.param(KeyboardInterrupt(), id="a second Ctrl+C"),
    ],
)
def test_ctrl_c_says_the_script_may_still_run_when_the_container_cannot_answer(
    no_host_backend, stack_up, monkeypatch, log_lines, pgrep
):
    container, result = _interrupted_run(monkeypatch, pgrep=pgrep)

    assert result.exit_code == 130
    (warning,) = [line for line in log_lines if "Ctrl+C" in line]
    assert f"{_PRUNE} may still be running in '{CONTAINER}'" in warning
    assert f"docker exec {CONTAINER} pgrep -f {_PRUNE}" in warning
    _assert_sends_no_signal(container, log_lines)


def test_the_pgrep_after_ctrl_c_is_given_a_timeout(monkeypatch):
    # An unanswering container must not hold the prompt the operator has
    # just asked for.
    seen = {}

    def _run(cmd, **kwargs):
        seen.update(kwargs)
        return subprocess.CompletedProcess(cmd, 1, "", "")

    monkeypatch.setattr(scripts.subprocess, "run", _run)
    assert scripts._script_still_runs(CONTAINER, _PRUNE) is False
    assert 0 < seen["timeout"] <= 15


def test_the_operator_page_says_ctrl_c_leaves_a_script_running():
    # The general paragraph where the runner is introduced, which the
    # runner's own warning and the two scripts' sections point to. The CLI
    # suite runs on every PR, docs-only ones included, so the page is read
    # here rather than in a backend test.
    page = Path(__file__).resolve().parents[3] / "docs" / "maintaining.md"
    if not page.is_file():
        pytest.skip("docs/maintaining.md is not in this checkout")
    text = page.read_text(encoding="utf-8")
    heading = text.index("**Ctrl+C ends the command, not the script.**")
    paragraph = text[heading : text.index("\n\n", heading)]
    assert "pgrep -f" in paragraph
    assert ".backend.log" in paragraph
    assert "own section" in paragraph
    assert "pkill" not in paragraph
    # Where the runner is introduced, not somewhere further down the page.
    assert 0 < heading - text.index("shows what the deployed release offers") < 800
    # The two scripts' own warnings stay, and point to it.
    flat = " ".join(text.split())
    assert flat.count('(see "Ctrl+C ends the command, not the script" under') == 2
    assert "**Ctrl+C does not stop a run.**" in flat
    assert "**Ctrl+C does not end a run**" in flat


# --- interpreter resolution -------------------------------------------------


def test_resolves_first_existing_tool_python(monkeypatch):
    # The probe echoes the first candidate that exists in the container.
    monkeypatch.setattr(
        scripts.subprocess,
        "run",
        _fake_run(0, "/opt/uv/tools/mascope/bin/python\n"),
    )
    assert (
        scripts._resolve_container_python("mascope_prod_backend")
        == "/opt/uv/tools/mascope/bin/python"
    )


def test_resolves_path_fallback_interpreter(monkeypatch):
    # When no tool path exists, the probe falls back to a PATH python that can
    # import mascope_backend and prints its resolved location.
    monkeypatch.setattr(
        scripts.subprocess, "run", _fake_run(0, "/usr/local/bin/python\n")
    )
    assert (
        scripts._resolve_container_python("mascope_prod_backend")
        == "/usr/local/bin/python"
    )


def test_returns_none_when_no_interpreter_found(monkeypatch):
    # Probe exits non-zero (nothing found) -> None, so the caller errors clearly.
    monkeypatch.setattr(scripts.subprocess, "run", _fake_run(1, ""))
    assert scripts._resolve_container_python("mascope_prod_backend") is None


def test_returns_none_without_a_docker_binary(monkeypatch):
    # `list` probes before any prerequisite check, so a host without docker
    # must read as "container unreachable", not a traceback.
    def _no_docker(*args, **kwargs):  # noqa: ARG001
        raise FileNotFoundError("docker")

    monkeypatch.setattr(scripts.subprocess, "run", _no_docker)
    assert scripts._resolve_container_python("mascope_prod_backend") is None


def test_uses_the_current_dockerfile_path_first():
    # Guard the ordering: current images (UV_TOOL_DIR=/opt/uv/tools) must be
    # preferred over the legacy /root location.
    assert scripts._PYTHON_CANDIDATES[0] == "/opt/uv/tools/mascope/bin/python"
    assert (
        "/root/.local/share/uv/tools/mascope/bin/python" in scripts._PYTHON_CANDIDATES
    )


def test_every_db_script_exposes_the_entry_point_both_runners_need():
    # `mascope dev db script run` lists only modules with a callable main(),
    # so a script without one is "Unknown script". `mascope prod db script
    # run` finds it anyway - its probe lists the package with pkgutil - then
    # takes a pg_dump and runs `python -m`, which imports the module and exits
    # 0. The operator is told "Script completed" and nothing was done.
    #
    # Checked by source rather than by importing, so this test needs none of
    # the backend's dependencies: `python -m` runs `main()` through the
    # `if __name__ == "__main__"` guard, and the dev runner looks up the
    # attribute, so both spellings have to be there.
    script_dir = (
        Path(__file__).resolve().parents[3]
        / "server"
        / "backend"
        / "src"
        / "mascope_backend"
        / "db"
        / "scripts"
    )
    if not script_dir.is_dir():
        pytest.skip("backend sources not present in this checkout")

    without_main = []
    without_guard = []
    for source in sorted(script_dir.glob("*.py")):
        if source.stem.startswith("_"):
            continue
        text = source.read_text(encoding="utf-8")
        if not re.search(r"^def main\(", text, re.MULTILINE):
            without_main.append(source.name)
        if '__name__ == "__main__"' not in text:
            without_guard.append(source.name)

    assert not without_main, (
        f"{without_main} have no main(), so `mascope dev db script run` "
        "cannot find them"
    )
    assert not without_guard, (
        f"{without_guard} have no __main__ guard, so `mascope prod db script "
        "run` imports them and exits 0 without running anything"
    )


def test_every_env_var_the_db_scripts_read_is_forwarded():
    # The prod runner only passes allowlisted env vars through `docker exec -e`;
    # a var missing from the list is silently unset inside the container. For
    # the prune script that silence is dangerous in both directions: the
    # documented MASCOPE_PRUNE_DRY_RUN=1 recipe would delete for real, and a
    # retention knob an operator sets in /etc/mascope/prune.env would have no
    # effect at all while appearing to.
    #
    # Derived from the scripts rather than hand-listed. The hand-listed version
    # of this test stayed green through two knobs being added without the
    # allowlist following them, because a list that has to be edited alongside
    # the thing it guards is not a guard - it is a second copy.
    #
    # Every SCREAMING_CASE name, not only the MASCOPE_-prefixed ones: five of
    # the thirteen forwarded vars (DRY_RUN, BATCH_SIZE, MIN_DATETIME,
    # UTC_OFFSET_HOURS, ALLOW_MATCHED_LOSS) carry no prefix, so a prefix-only
    # pattern is blind to the majority spelling of exactly what it guards.
    # Anchoring on the env-reading calls keeps that from over-matching: no
    # script reads an unrelated variable (PATH, HOME) through them. A
    # script's own reader counts by its name: any ``_..._env`` helper, which
    # is what every script that has one calls it.
    script_dir = (
        Path(__file__).resolve().parents[3]
        / "server"
        / "backend"
        / "src"
        / "mascope_backend"
        / "db"
        / "scripts"
    )
    if not script_dir.is_dir():
        pytest.skip("backend sources not present in this checkout")

    read_by_scripts = set()
    for source in script_dir.glob("*.py"):
        read_by_scripts.update(
            re.findall(
                r'(?:\b_[a-z_]*env|os\.environ\.get|os\.getenv)\(\s*"([A-Z][A-Z0-9_]*)"',
                source.read_text(encoding="utf-8"),
            )
        )

    assert read_by_scripts, "found no env reads; the pattern above has gone stale"
    missing = sorted(read_by_scripts - set(scripts._FORWARDED_ENV_VARS))
    assert not missing, (
        f"{missing} are read by a db script but not forwarded into the "
        "container, so an operator setting them gets silence"
    )


def test_password_change_env_vars_are_forwarded_into_the_container():
    # Same trap as above, with the same shape of consequence: an unforwarded
    # MASCOPE_REQUIRE_PASSWORD_CHANGE_DRY_RUN arrives unset inside the
    # container, so the documented dry run would require a password change on
    # every account for real. The email list narrows which accounts the undo
    # releases; unset, it would release all of them.
    for var in (
        "MASCOPE_REQUIRE_PASSWORD_CHANGE_DRY_RUN",
        "MASCOPE_CLEAR_PASSWORD_CHANGE_EMAILS",
    ):
        assert var in scripts._FORWARDED_ENV_VARS


def test_the_ms2_store_backfill_runs_in_the_mode_and_bounds_the_operator_set(
    no_host_backend, stack_up, no_backup, monkeypatch
):
    # Unforwarded, MS2_STORE_MODE=run would arrive unset and only count, and
    # an operator's MS2_STORE_LIMIT and MS2_STORE_PAUSE would be dropped: an
    # unbounded run, at the default pace, on a server that is meant to keep
    # serving.
    container = FakeContainer(names=["backfill_ms2_store"])
    monkeypatch.setattr(scripts.subprocess, "run", container)
    settings = {
        "MS2_STORE_MODE": "run",
        "MS2_STORE_LIMIT": "500",
        "MS2_STORE_PAUSE": "5",
        "MS2_STORE_RETRY": "1",
    }
    for var, value in settings.items():
        monkeypatch.setenv(var, value)

    result = runner.invoke(
        scripts.prod_db_scripts_app,
        ["run", "backfill_ms2_store", "--yes", "--skip-backup"],
    )

    assert result.exit_code == 0, result.output
    assert container.executed_modules == [
        "mascope_backend.db.scripts.backfill_ms2_store"
    ]
    run_cmd = container.calls[-1]
    forwarded = run_cmd[: run_cmd.index(CONTAINER)]
    for var, value in settings.items():
        assert f"{var}={value}" in forwarded


def test_skip_backup_warns_an_interactive_operator():
    # A human at the terminal can still abort at the confirmation prompt that
    # prints right after, so the notice is a real warning.
    assert scripts.skip_backup_log_level(False) == "WARNING"


def test_skip_backup_stays_below_warning_when_unattended():
    # Under --yes there is nobody to react, and --skip-backup is a settled
    # configuration choice rather than a moment of risk: the nightly
    # mascope-assignment-prune unit passes it on every firing by design. At
    # WARNING it reached error monitoring, minting an event per server per
    # night that no operator could ever act on.
    assert scripts.skip_backup_log_level(True) == "INFO"


# The two tests above read the helper alone; these run the command, so a
# call site that hands the helper anything but --yes fails here.

_PRUNE_SCRIPT = "prune_peak_assignment_runs"


def test_run_skip_backup_under_yes_logs_the_notice_at_info(
    no_host_backend, stack_up, no_backup, monkeypatch, log_records
):
    container = FakeContainer(names=[_PRUNE_SCRIPT])
    monkeypatch.setattr(scripts.subprocess, "run", container)

    result = runner.invoke(
        scripts.prod_db_scripts_app, ["run", _PRUNE_SCRIPT, "--yes", "--skip-backup"]
    )

    assert result.exit_code == 0, result.output
    assert [lvl for lvl, _ in skip_notices(log_records)] == ["INFO"], log_records
    assert container.executed_modules == [f"{scripts._SCRIPTS_MODULE}.{_PRUNE_SCRIPT}"]


def test_run_skip_backup_at_the_terminal_warns_and_runs_once_confirmed(
    no_host_backend, stack_up, no_backup, monkeypatch, log_records
):
    container = FakeContainer(names=[_PRUNE_SCRIPT])
    monkeypatch.setattr(scripts.subprocess, "run", container)

    result = runner.invoke(
        scripts.prod_db_scripts_app,
        ["run", _PRUNE_SCRIPT, "--skip-backup"],
        input="y\ny\n",
    )

    assert result.exit_code == 0, result.output
    assert "WITHOUT a backup?" in result.output
    assert [lvl for lvl, _ in skip_notices(log_records)] == ["WARNING"], log_records
    assert container.executed_modules == [f"{scripts._SCRIPTS_MODULE}.{_PRUNE_SCRIPT}"]


def test_run_skip_backup_at_the_terminal_stops_when_refused(
    no_host_backend, stack_up, no_backup, monkeypatch, log_records
):
    container = FakeContainer(names=[_PRUNE_SCRIPT])
    monkeypatch.setattr(scripts.subprocess, "run", container)

    result = runner.invoke(
        scripts.prod_db_scripts_app,
        ["run", _PRUNE_SCRIPT, "--skip-backup"],
        input="y\nn\n",
    )

    assert result.exit_code == 1, result.output
    assert "WITHOUT a backup?" in result.output
    assert container.executed_modules == []


@pytest.mark.skipif(
    not SYSTEMD_DIR.is_dir(), reason="repo-root tooling/systemd not available"
)
def test_the_prune_unit_runs_unattended():
    # The level choice above only keeps the timer quiet because the unit
    # passes --yes alongside --skip-backup. If it ever drops --yes, the
    # nightly noise returns - and the run would block on a prompt no one
    # answers.
    unit = (SYSTEMD_DIR / "mascope-assignment-prune.service").read_text(
        encoding="utf-8"
    )
    exec_start = next(
        line for line in unit.splitlines() if line.startswith("ExecStart=")
    )
    assert "--skip-backup" in exec_start
    assert "--yes" in exec_start


# --- a script that writes nothing ------------------------------------------


def test_a_bare_assignment_declares_it_and_a_mention_does_not():
    # The whole mechanism is this one line, read from source rather than by
    # importing the module. A docstring or a commented-out copy must not turn
    # the dump off for a script that writes.
    assert script_writes_nothing("WRITES_NOTHING = True\n")
    assert script_writes_nothing("import os\n\nWRITES_NOTHING = True\n\n\n")
    # Annotated: somebody will say why beside the flag, and a dump taken for a
    # line that reads as a declaration would say nothing about why not.
    assert script_writes_nothing("WRITES_NOTHING = True  # only reads\n")
    assert not script_writes_nothing('"""WRITES_NOTHING = True, one day."""\n')
    assert not script_writes_nothing("# WRITES_NOTHING = True\n")
    assert not script_writes_nothing("    WRITES_NOTHING = True\n")
    assert not script_writes_nothing("WRITES_NOTHING = False\n")
    # Nothing but a comment may follow, now that something may.
    assert not script_writes_nothing("WRITES_NOTHING = Truest\n")
    assert not script_writes_nothing("WRITES_NOTHING = True and later_false\n")


def test_the_snippet_and_the_host_decide_from_the_one_pattern():
    # Two readers of the declaration - this process, and the snippet that runs
    # inside the container - so they are given the same pattern rather than
    # each carrying its own copy of it.
    assert repr(scripts.WRITES_NOTHING_PATTERN) in scripts._LIST_SCRIPTS_SNIPPET


def test_run_takes_no_backup_for_a_script_that_writes_nothing(
    no_host_backend, stack_up, no_backup, monkeypatch, log_lines
):
    # no_backup fails the test if pg_dump is reached: on eight servers, read
    # before and after every change, the dump was the one cost of reading a
    # report often - for a restore point against a change it cannot make.
    container = FakeContainer(
        names=["report_method_binding_disagreements"],
        writes_nothing=["report_method_binding_disagreements"],
    )
    monkeypatch.setattr(scripts.subprocess, "run", container)

    result = runner.invoke(
        scripts.prod_db_scripts_app,
        ["run", "report_method_binding_disagreements", "--yes"],
    )

    assert result.exit_code == 0, result.output
    assert container.executed_modules == [
        "mascope_backend.db.scripts.report_method_binding_disagreements"
    ]
    assert any("declares that it writes nothing" in line for line in log_lines)
    # And not the line that says a restore point is missing, which is what
    # --skip-backup would have printed and is untrue of this script.
    assert not any("No restore point" in line for line in log_lines)


def test_run_still_backs_up_a_script_that_writes(
    no_host_backend, stack_up, monkeypatch, tmp_path
):
    dumped = []

    def _dump(*args, **kwargs):  # noqa: ARG001
        dumped.append(kwargs.get("label"))
        return tmp_path / "dump.sql"

    monkeypatch.setattr(scripts, "pg_dump", _dump)
    monkeypatch.setattr(scripts, "dirs", lambda *args, **kwargs: (tmp_path, "/backups"))
    container = FakeContainer(names=["prune_peak_assignment_runs"])
    monkeypatch.setattr(scripts.subprocess, "run", container)

    result = runner.invoke(
        scripts.prod_db_scripts_app, ["run", "prune_peak_assignment_runs", "--yes"]
    )

    assert result.exit_code == 0, result.output
    assert dumped == ["pre-prune_peak_assignment_runs"]


def test_the_listing_says_which_scripts_write_nothing(
    no_host_backend, stack_up, monkeypatch, log_lines
):
    container = FakeContainer(
        names=["prune_peak_assignment_runs", "report_method_binding_disagreements"],
        writes_nothing=["report_method_binding_disagreements"],
    )
    monkeypatch.setattr(scripts.subprocess, "run", container)

    result = runner.invoke(scripts.prod_db_scripts_app, ["list"])

    assert result.exit_code == 0, result.output
    listed = [line.strip() for line in log_lines if line.startswith("  ")]
    assert listed == [
        "prune_peak_assignment_runs",
        "report_method_binding_disagreements (writes nothing; no backup is taken)",
    ]
