"""
The remote shell commands of `mascope env`, run as the remote would run them.

ssh joins its command arguments with spaces and the remote login shell parses
that line again, so a path the CLI sends unquoted is split there. Each test
here routes what ssh would send to a local `sh`, with `PATH` led by stubs:
`bash` drops the `-l` (the box's profile is not the remote's), and `mascope`
prints the remote `MASCOPE_PATH` for `mascope path` and records its operands
one per line otherwise. `test`, `mkdir`, `find`, `ls` and `rm` are the real
ones, acting on a temp "remote home" whose path holds a space, so a split path
shows as a wrong answer or a stray directory.

The `_ownership` commands have their own such tests in `test_env_sync.py`.
"""

import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from mascope_cli.cmd.env import _create, _filter, _paths, _ssh, _sync


pytestmark = pytest.mark.skipif(
    os.name == "nt" or shutil.which("bash") is None,
    reason="runs the remote script under a POSIX sh",
)

_REAL_RUN = subprocess.run

_STUBS = {
    "bash": 'if [ "$1" = -l ]; then shift; fi\nexec "$REAL_BASH" "$@"\n',
    "mascope": (
        'if [ "$1" = path ]; then printf "%s\\n" "$REMOTE_HOME"; exit 0; fi\n'
        'printf "%s\\n" "$@" > "$MASCOPE_LOG"\n'
    ),
}

# A word the remote shell would run, were it to read the path unquoted.
_PROBE = "$(touch probe)"


@pytest.fixture
def remote(monkeypatch, tmp_path):
    """
    A remote whose `MASCOPE_PATH` holds a space, its shell a local `sh`.

    Returns a namespace: `home` (the remote `MASCOPE_PATH`), `env_dir(name)`,
    `mascope()` (the operands of the last other `mascope` call, or `None`),
    `ssh_calls` (each ssh argv) and `cwd`, where the remote shell runs: a
    stray piece of a split path lands there.
    """
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    for name, body in _STUBS.items():
        stub = stubs / name
        stub.write_text("#!/bin/sh\n" + body)
        stub.chmod(0o755)
    home = tmp_path / "remote home" / "mascope"
    home.mkdir(parents=True)
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    log = tmp_path / "mascope.log"
    env = dict(
        os.environ,
        PATH=f"{stubs}{os.pathsep}{os.environ['PATH']}",
        REAL_BASH=shutil.which("bash"),
        REMOTE_HOME=str(home),
        MASCOPE_LOG=str(log),
    )
    state = SimpleNamespace(home=home, cwd=cwd, ssh_calls=[])

    def fake_run(args, **kwargs):
        assert args[0] == "ssh", args
        state.ssh_calls.append(args)
        line = " ".join(args[args.index("user@host") + 1 :])
        return _REAL_RUN(["sh", "-c", line], env=env, cwd=cwd, **kwargs)

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(_ssh, "cygwin_bin", lambda name: name)
    monkeypatch.setattr(_ssh, "get_identity_args", lambda: [])
    state.env_dir = lambda name: home / ".runtime" / "env" / name
    state.mascope = lambda: log.read_text().splitlines() if log.exists() else None
    yield state
    # Nothing a split path would make, and no word of it run.
    assert sorted(p.name for p in cwd.iterdir()) == []


def test_the_script_travels_as_one_word(remote):
    args = _ssh.ssh_bash_args("user@host", "echo 'a  b'", ["-o", "X=1"])

    assert args[:6] == ["ssh", "-o", "X=1", "user@host", "bash", "-l"]
    result = subprocess.run(args, capture_output=True, text=True)
    assert result.stdout == "a  b\n"


def test_the_remote_mascope_path_is_read_whole(remote):
    assert _paths.get_remote_mascope_path("user@host", []) == str(remote.home)


def test_an_env_on_a_spaced_path_reads_as_present(remote):
    remote.env_dir("tof1").mkdir(parents=True)

    assert _paths.env_exists_remote("user@host", "tof1") is True
    assert _paths.env_exists_remote("user@host", "tof2") is False


def test_an_env_check_runs_no_word_of_the_path(remote, monkeypatch):
    monkeypatch.setattr(_paths, "remote_env_dir", lambda *a, **kw: _PROBE)

    assert _paths.env_exists_remote("user@host", "tof1") is False


def test_create_makes_the_env_dir_on_a_spaced_path(remote):
    _create.create_env_remote("user@host", "tof1")

    assert remote.env_dir("tof1").is_dir()
    # `mkdir -p` of the split path would make `<tmp>/remote` beside it.
    assert not (remote.home.parent.parent / "remote").exists()


def test_the_filestore_listing_reads_a_spaced_path(remote):
    filestore = remote.env_dir("tof1") / "filestore"
    (filestore / "instrument X" / "2026.03.01").mkdir(parents=True)
    (filestore / "instrument X" / "2026.03.05").mkdir()

    names = _filter.source_date_dir_names("user@host", "tof1")

    assert names == ["2026.03.01", "2026.03.05"]


def test_the_filestore_listing_follows_a_spaced_symlink_target(remote, tmp_path):
    volume = tmp_path / "data volume" / "filestore"
    (volume / "instrument X" / "2026.03.01").mkdir(parents=True)
    remote.env_dir("tof1").mkdir(parents=True)
    (remote.env_dir("tof1") / "filestore").symlink_to(volume)

    assert _filter.source_date_dir_names("user@host", "tof1") == ["2026.03.01"]


def _transfer_dir(remote) -> Path:
    path = Path(_sync._remote_transfer_dir("user@host", []))
    assert str(path).startswith(str(remote.home))
    return path


def test_pull_finds_the_newest_dump_in_a_spaced_transfer_dir(
    remote, monkeypatch, tmp_path
):
    transfer = _transfer_dir(remote)
    transfer.mkdir(parents=True)
    older = transfer / "mascope_tof1_20260301.dump"
    newer = transfer / "mascope_tof1_20260302.dump"
    other = transfer / "mascope_tof10_20260303.dump"
    for age, path in enumerate([other, newer, older]):
        path.write_text("")
        os.utime(path, (1_000_000 - age, 1_000_000 - age))
    scp = []
    monkeypatch.setattr(
        _sync,
        "_scp",
        lambda args, control_args=None: (
            scp.append(args) or subprocess.CompletedProcess(args, 0)
        ),
    )
    monkeypatch.setattr(_sync, "_local_transfer_dir", lambda: tmp_path / "local")

    local = _sync._scp_pull("user@host", "mascope_tof1")

    assert scp == [[f"user@host:{newer}", str(tmp_path / "local" / newer.name)]]
    assert local == tmp_path / "local" / newer.name


def test_push_makes_a_spaced_transfer_dir(remote, monkeypatch, tmp_path):
    monkeypatch.setattr(
        _sync,
        "_scp",
        lambda args, control_args=None: subprocess.CompletedProcess(args, 0),
    )

    _sync._scp_push("user@host", tmp_path / "mascope_tof1_20260301.dump")

    assert _transfer_dir(remote).is_dir()


def test_the_remote_restore_gets_the_dump_name_as_one_word(remote):
    _sync._restore_remote("user@host", "prod", "tof1", Path("a b.dump"))

    assert remote.mascope() == [
        "prod",
        "db",
        "restore",
        "a b.dump",
        "--env",
        "tof1",
        "--transfer",
        "--yes",
    ]


def test_the_remote_dump_gets_the_env_as_one_word(remote):
    _sync._dump_remote("user@host", "prod", "my env")

    assert remote.mascope()[4:6] == ["--env", "my env"]


@pytest.mark.parametrize("direction", ["pull", "push"])
def test_db_sync_removes_the_remote_dump_on_a_spaced_path(
    remote, monkeypatch, tmp_path, direction
):
    transfer = _transfer_dir(remote)
    transfer.mkdir(parents=True)
    dump = tmp_path / "mascope_tof1_20260301.dump"
    remote_dump = transfer / dump.name
    remote_dump.write_text("")
    for name in ("_dump_remote", "_restore_local", "_cleanup_transfer"):
        monkeypatch.setattr(_sync, name, lambda *a, **kw: None)
    monkeypatch.setattr(_sync, "_restore_remote", lambda *a, **kw: None)
    monkeypatch.setattr(_sync, "_scp_pull", lambda *a, **kw: dump)
    monkeypatch.setattr(_sync, "_scp_push", lambda *a, **kw: None)
    monkeypatch.setattr(_sync, "_dump_local", lambda *a, **kw: dump)

    if direction == "pull":
        _sync.sync_db("user@host:tof1", "prod", "tof1", "dev")
    else:
        _sync.sync_db("tof1", "dev", "user@host:tof1", "prod")

    assert not remote_dump.exists()
