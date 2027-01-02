"""
Hermetic test environment for the Mascope CLI suite.

``mascope_cli`` creates its Runtime singleton on first use, not at import
(``mascope_cli.runtime``): the first command or fixture that touches it reads
``MASCOPE_PATH``, loads the ``*.mascope.toml`` layers from that path, and
persists mode/env state to ``.runtime/state.json``. To keep this suite
hermetic — runnable without a configured shell, and without clobbering a
developer's real ``.runtime/state.json`` — this conftest builds a throwaway
runtime home from the repo's real config layers and points ``MASCOPE_PATH``
at it before anything can create the Runtime.

The suite needs no Docker, Postgres, or network; commands that shell out are
tested against a mocked ``lib.run`` / ``subprocess.run``.
"""

import atexit
import os
import shutil
import tempfile
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[3]


def _make_home() -> Path:
    """Build a disposable MASCOPE_PATH home from the repo's config layers.

    With the compose files too, as `mascope init` leaves a home: the home is
    no checkout, so `prod up` and `prod update` take it for a wheel install's
    and bring its files to the CLI's bundled copies first, which these mirror
    (test_package_data.py), so that leaves them as they are.
    """
    home = Path(tempfile.mkdtemp(prefix="mascope-cli-tests-"))
    for name in (
        "base.mascope.toml",
        "dev.mascope.toml",
        "prod.mascope.toml",
        "docker-compose.yaml",
        "docker-compose.demo.yaml",
        "docker-compose.dev.yaml",
    ):
        shutil.copy(REPO_ROOT / name, home / name)
    (home / ".runtime" / "env" / "default").mkdir(parents=True)
    atexit.register(shutil.rmtree, home, ignore_errors=True)
    return home


TEST_HOME = _make_home()
os.environ["MASCOPE_PATH"] = str(TEST_HOME)

# Imported only after MASCOPE_PATH points at the temp home — the Runtime
# singleton resolves its config against whatever the env var says right now.
import pytest  # noqa: E402

from mascope_cli.runtime import runtime  # noqa: E402


@pytest.fixture
def mascope_home() -> Path:
    """The temp MASCOPE_PATH home directory backing the CLI singleton."""
    return TEST_HOME


@pytest.fixture(autouse=True)
def healthy_containers(monkeypatch):
    """
    Every container reads healthy, with no docker asked.

    An update waits for the stack's health, and a test that stubs only compose
    would otherwise inspect whatever containers the machine has. A test about
    the health itself stubs its own answers over these.
    """
    from mascope_cli.cmd.prod import auto_update

    monkeypatch.setattr(auto_update, "health_status", lambda container: "healthy")
    monkeypatch.setattr(auto_update, "lacks_healthcheck", lambda container: False)


@pytest.fixture(autouse=True)
def no_github(monkeypatch):
    """
    Every release GitHub is asked for has no assets, with no request sent.

    An update to a release asks for its manifest. A test about the manifest
    stubs its own answers over this.
    """
    from mascope_cli.cmd.prod import auto_update

    monkeypatch.setattr(auto_update, "_http_get_json", lambda url, **k: {"assets": []})


@pytest.fixture
def cli_runner():
    from typer.testing import CliRunner

    return CliRunner()


@pytest.fixture
def fix_commands():
    """
    Split an ownership fix the way a shell does: a function of the fix that
    returns each command's operands, each a path, keyed by the command:
    ``chown``, ``chown -R`` (both to the image's uid), ``chmod u+r`` and
    ``chmod u+rwx``, and ``mkdir -p`` (a missing filestore, made first), every
    one run with sudo and each at most once. A command the fix does not run is
    absent.
    """
    import shlex

    from mascope_cli.cmd import init as init_cmd

    def split(fix):
        uid = str(init_cmd.IMAGE_UID)
        commands = [[]]
        for word in shlex.split(fix):
            if word == "&&":
                commands.append([])
            else:
                commands[-1].append(word)
        known = {
            ("sudo", "chown", uid): "chown",
            ("sudo", "chown", "-R", uid): "chown -R",
            ("sudo", "mkdir", "-p"): "mkdir -p",
            ("sudo", "chmod", "u+r"): "chmod u+r",
            ("sudo", "chmod", "u+rwx"): "chmod u+rwx",
        }
        operands = {}
        for command in commands:
            head = next((h for h in known if tuple(command[: len(h)]) == h), None)
            assert head is not None, command
            assert known[head] not in operands, fix
            operands[known[head]] = command[len(head) :]
            assert operands[known[head]], command
        return operands

    return split


@pytest.fixture
def warning_fix():
    """
    The fix command an ownership warning names, in the parentheses that
    open with sudo: a function of the warning. Test paths hold no parentheses.
    """
    import re

    def fix(warning):
        found = re.findall(r"\((sudo [^()]*)\)", warning)
        assert len(found) == 1, warning
        return found[0]

    return fix


@pytest.fixture
def split_fix(fix_commands):
    """
    Split an ownership fix of paths another uid owns: a function of the fix
    that returns ``(chown operands, chown -R operands)``, asserting it gives
    every path to the image's uid and runs no ``chmod``.
    """

    def split(fix):
        operands = fix_commands(fix)
        assert set(operands) <= {"chown", "chown -R"}, fix
        return operands.get("chown", []), operands.get("chown -R", [])

    return split


@pytest.fixture
def open_umask():
    """
    The common 022 umask for one test, put back after it.

    A file created at this umask without a mode of its own comes out 0644,
    readable by everyone, so a test of a file's mode cannot pass only because
    the runner happened to have a tighter umask.
    """
    previous = os.umask(0o022)
    yield
    os.umask(previous)


@pytest.fixture(autouse=True)
def _reset_cli_state(monkeypatch):
    """
    Isolate tests from the process-level state the CLI mutates.

    The entrypoint callback writes env vars, and commands persist mode/env
    to the singleton's state.json (e.g. ``mascope test run`` sets the active
    mode to "test"). Start each test clean and undo any drift afterwards.

    The demo group's callback also writes ``MASCOPE_ENV`` and the singleton's
    ``env.name``; ``delenv`` on a variable that is not set records nothing to
    undo, so both are put back here by hand, or every later test would
    resolve the demo env.
    """
    env_vars = (
        "MASCOPE_VERSION",
        "_MASCOPE_VERSION_PINNED",
        "MASCOPE_LOGLEVEL",
        "MASCOPE_LOGGREP",
        "MASCOPE_ENV",
        "MASCOPE_API_PORT",
        "MASCOPE_FRONTEND_PORT",
        "MASCOPE_INSTANCE",
    )
    for var in env_vars:
        monkeypatch.delenv(var, raising=False)
    env_name = runtime.env.name

    yield

    for var in env_vars:
        os.environ.pop(var, None)
    # A wheel install's deployed-release record (TEST_HOME is no checkout):
    # one test's `prod update --version` would pick the next test's release.
    (TEST_HOME / ".runtime" / "deployed-release.json").unlink(missing_ok=True)
    runtime.env.name = env_name
    runtime.state.mode = "dev"
    runtime.state.env = "default"
    runtime.state.override("mode", None)
    runtime.state.override("env", None)
    runtime.reload_config()
