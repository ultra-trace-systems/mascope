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
import shlex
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


def test_create_makes_the_envs_data_dirs_in_one_call(remote):
    # The stack mounts them: one missing at the first start is made by
    # Docker, owned by root, where the backend image cannot write.
    _create.create_env_remote("user@host", "tof1")

    assert (remote.env_dir("tof1") / "filestore").is_dir()
    assert (remote.env_dir("tof1") / "logs").is_dir()
    assert len([c for c in remote.ssh_calls if "mkdir" in " ".join(c)]) == 1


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


@pytest.fixture
def rsync_calls(monkeypatch):
    """The argv of each rsync run, as `lib.run` would split it; none is run."""
    calls = []

    def fake_run(command, **kwargs):
        calls.append(shlex.split(command))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(_sync.lib, "run", fake_run)
    monkeypatch.setattr(_sync, "get_identity_args", lambda: [])
    return calls


@pytest.fixture(params=["posix", "cygwin"])
def to_local(request, monkeypatch):
    """
    Drive one branch of the local operand, return the operand a path gives.

    On Linux `cygwin_bin` returns the bare name and a POSIX path has nothing
    to convert, so the Cygwin branch marks its conversion with a prefix.
    """
    cygwin = request.param == "cygwin"
    monkeypatch.setattr(_sync, "_on_windows", lambda: cygwin)
    if not cygwin:
        return str
    monkeypatch.setattr(_sync, "_to_cygwin_path", lambda path: f"/cygdrive/c{path}")
    return lambda path: f"/cygdrive/c{path}"


_DUMP_ARGS = [
    "rsync",
    "--partial",
    "--progress",
    "--protect-args",
    "-e",
    "ssh -o ServerAliveInterval=30 -o ServerAliveCountMax=6",
]


def test_pull_finds_the_newest_dump_in_a_spaced_transfer_dir(
    remote, rsync_calls, to_local, monkeypatch, tmp_path
):
    transfer = _transfer_dir(remote)
    transfer.mkdir(parents=True)
    older = transfer / "mascope_tof1_20260301.dump"
    newer = transfer / "mascope_tof1_20260302.dump"
    other = transfer / "mascope_tof10_20260303.dump"
    for age, path in enumerate([other, newer, older]):
        path.write_text("")
        os.utime(path, (1_000_000 - age, 1_000_000 - age))
    local_dir = tmp_path / "local transfer"
    monkeypatch.setattr(_sync, "_local_transfer_dir", lambda: local_dir)

    local = _sync._pull_dump("user@host", "mascope_tof1")

    assert rsync_calls == [
        [*_DUMP_ARGS, f"user@host:{newer}", to_local(str(local_dir / newer.name))]
    ]
    assert local == local_dir / newer.name


def test_push_sends_the_dump_into_a_spaced_transfer_dir(
    remote, rsync_calls, to_local, tmp_path
):
    dump = tmp_path / "local transfer" / "mascope_tof1_20260301.dump"

    _sync._push_dump("user@host", dump)

    transfer = _transfer_dir(remote)
    assert transfer.is_dir()
    assert rsync_calls == [
        [*_DUMP_ARGS, to_local(str(dump)), f"user@host:{transfer}/{dump.name}"]
    ]


@pytest.mark.parametrize("failing", ["pull", "push"])
def test_a_failed_dump_transfer_names_rsync(remote, monkeypatch, tmp_path, failing):
    transfer = _transfer_dir(remote)
    transfer.mkdir(parents=True)
    (transfer / "mascope_tof1_20260301.dump").write_text("")
    monkeypatch.setattr(
        _sync.lib, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 23)
    )
    monkeypatch.setattr(_sync, "_local_transfer_dir", lambda: tmp_path / "local")

    with pytest.raises(RuntimeError, match=f"rsync failed {failing}ing"):
        if failing == "pull":
            _sync._pull_dump("user@host", "mascope_tof1")
        else:
            _sync._push_dump("user@host", tmp_path / "mascope_tof1_20260302.dump")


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
    monkeypatch.setattr(_sync, "_pull_dump", lambda *a, **kw: dump)
    monkeypatch.setattr(_sync, "_push_dump", lambda *a, **kw: None)
    monkeypatch.setattr(_sync, "_dump_local", lambda *a, **kw: dump)

    if direction == "pull":
        _sync.sync_db("user@host:tof1", "prod", "tof1", "dev")
    else:
        _sync.sync_db("tof1", "dev", "user@host:tof1", "prod")

    assert not remote_dump.exists()


# --- A real rsync over a stub ssh ---
#
# The `remote` fixture above stands in for `subprocess.run`; these tests run
# the real rsync instead, its `-e ssh` a stub on `PATH` that drops ssh's own
# options and the host and runs the rest under a local `sh`, joined with
# spaces, as sshd hands a command line to the login shell. The receiving
# `rsync --server` is the real one too, so a path the remote shell splits
# makes the transfer fail or land elsewhere.
#
# rsync 3.2.4 and later backslash-escape what they send to the remote shell,
# which keeps a path whole even without `--protect-args`. `RSYNC_OLD_ARGS=1`
# turns that off, so the "old" case shows what rsync before 3.2.4 does:
# there, only `--protect-args` keeps the path whole.
#
# The stub records the arguments it was started with, one per line, in
# `SSH_LOG`, so a test can see how rsync split its `-e` command.

_SSH_STUB = """\
printf '%s\\n' "$@" > "$SSH_LOG"
while [ $# -gt 0 ]; do
  case "$1" in host|user@host) shift; break ;; esac
  shift
done
cd "$REMOTE_CWD" && exec sh -c "$*"
"""


@pytest.fixture(params=["new", "old"])
def ssh_remote(request, monkeypatch, tmp_path):
    """
    A remote reached by a real rsync, its `MASCOPE_PATH` holding a space.

    Returns a namespace: `home` (the remote `MASCOPE_PATH`), `env_dir(name)`,
    `cwd`, where the remote shell runs: a stray piece of a split path lands
    there, and `ssh_args()`, the arguments rsync started ssh with last.
    """
    if shutil.which("rsync") is None:
        pytest.skip("needs rsync on PATH")
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    for name, body in {"ssh": _SSH_STUB, "bash": _STUBS["bash"]}.items():
        stub = stubs / name
        stub.write_text("#!/bin/sh\n" + body)
        stub.chmod(0o755)
    home = tmp_path / "remote home" / "mascope"
    home.mkdir(parents=True)
    cwd = tmp_path / "remote cwd"
    cwd.mkdir()
    # Looked up before the stubs lead `PATH`, or the bash stub would run itself.
    monkeypatch.setenv("REAL_BASH", shutil.which("bash"))
    monkeypatch.setenv("PATH", f"{stubs}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("REMOTE_CWD", str(cwd))
    ssh_log = tmp_path / "ssh args"
    monkeypatch.setenv("SSH_LOG", str(ssh_log))
    monkeypatch.setenv("RSYNC_OLD_ARGS", "1" if request.param == "old" else "0")
    monkeypatch.delenv("RSYNC_PROTECT_ARGS", raising=False)
    monkeypatch.setattr(_sync, "_on_windows", lambda: False)
    monkeypatch.setattr(_sync, "get_identity_args", lambda: [])
    monkeypatch.setattr(_ssh, "cygwin_bin", lambda name: name)
    monkeypatch.setattr(_ssh, "get_identity_args", lambda: [])
    monkeypatch.setattr(_sync, "get_remote_mascope_path", lambda *a, **kw: str(home))
    monkeypatch.setattr(_sync, "check_after_sync", lambda *a, **kw: None)
    state = SimpleNamespace(
        home=home,
        cwd=cwd,
        env_dir=lambda name: home / ".runtime" / "env" / name,
        ssh_args=lambda: ssh_log.read_text().splitlines(),
    )
    yield state
    assert sorted(p.name for p in cwd.iterdir()) == []


@pytest.fixture
def local_env(mascope_home):
    """A local env whose path holds a space, removed afterwards."""
    env_dir = mascope_home / ".runtime" / "env" / "local env"
    env_dir.mkdir(parents=True)
    yield env_dir
    shutil.rmtree(env_dir, ignore_errors=True)


_SAMPLE = Path("filestore") / "instrument X" / "2026.03.01" / "sample a.raw"


def test_a_real_rsync_pushes_the_filestore_to_a_spaced_path(ssh_remote, local_env):
    (local_env / _SAMPLE).parent.mkdir(parents=True)
    (local_env / _SAMPLE).write_text("data")
    # `env sync` creates a missing target env before it syncs.
    ssh_remote.env_dir("tof1").mkdir(parents=True)

    _sync.sync_filestore("local env", "user@host:tof1")

    assert (ssh_remote.env_dir("tof1") / _SAMPLE).read_text() == "data"


def test_a_real_rsync_pulls_the_filestore_from_a_spaced_path(ssh_remote, local_env):
    source = ssh_remote.env_dir("tof1") / _SAMPLE
    source.parent.mkdir(parents=True)
    source.write_text("data")

    _sync.sync_filestore("user@host:tof1", "local env")

    assert (local_env / _SAMPLE).read_text() == "data"


def test_a_real_rsync_pushes_a_dump_to_a_spaced_path(ssh_remote, tmp_path):
    dump = tmp_path / "local transfer" / "mascope_tof1_20260301.dump"
    dump.parent.mkdir()
    dump.write_text("dump")

    _sync._push_dump("user@host", dump)

    transfer = Path(_sync._remote_transfer_dir("user@host", []))
    assert (transfer / dump.name).read_text() == "dump"


def test_a_real_rsync_pulls_a_dump_from_a_spaced_path(
    ssh_remote, monkeypatch, tmp_path
):
    transfer = Path(_sync._remote_transfer_dir("user@host", []))
    transfer.mkdir(parents=True)
    (transfer / "mascope_tof1_20260301.dump").write_text("dump")
    local_dir = tmp_path / "local transfer"
    monkeypatch.setattr(_sync, "_local_transfer_dir", lambda: local_dir)

    local = _sync._pull_dump("user@host", "mascope_tof1")

    assert local.read_text() == "dump"


@pytest.mark.parametrize(
    "key_path",
    [Path("home dir", ".ssh", "mascope sync"), Path(".ssh", "o'brien\"s_key")],
    ids=["space", "quotes"],
)
def test_a_real_rsync_hands_ssh_its_spaced_words_whole(
    ssh_remote, local_env, monkeypatch, tmp_path, key_path
):
    # rsync splits its `-e` command on spaces itself, and reads quotes in it;
    # each word that holds a space or a quote must reach ssh as one argument,
    # as it was written. The quotes case has no space: its quotes alone
    # would otherwise be read as quoting.
    identity = str(tmp_path / key_path)
    socket = f"{tmp_path}/temp dir/mascope_mux_user@host"
    control = ["-o", _ssh._control_path_option(socket)]
    monkeypatch.setattr(_sync, "get_identity_args", lambda: ["-i", identity])
    (local_env / _SAMPLE).parent.mkdir(parents=True)
    (local_env / _SAMPLE).write_text("data")
    ssh_remote.env_dir("tof1").mkdir(parents=True)

    _sync.sync_filestore("local env", "user@host:tof1", control_args=control)

    assert (ssh_remote.env_dir("tof1") / _SAMPLE).read_text() == "data"
    expected = ["-i", identity, *_sync._KEEPALIVE, *control]
    assert ssh_remote.ssh_args()[: len(expected)] == expected


@pytest.mark.parametrize(
    ("word", "quoted"),
    [("-o", "-o"), ("C:\\bin\\ssh", "C:\\bin\\ssh"), ("", "''"), ("a'b", "'a''b'")],
)
def test_an_rsh_word_is_quoted_only_when_rsync_would_split_or_drop_it(word, quoted):
    # A backslash is an ordinary character to rsync; an empty word would
    # vanish between two spaces.
    assert _sync._rsh_word(word) == quoted


def test_a_cygwin_ssh_on_a_spaced_path_is_one_word_of_the_rsh(rsync_calls, monkeypatch):
    # The Windows branch builds the same `-e` string around Cygwin's ssh.
    ssh_bin = "C:\\cygwin dir\\bin\\ssh.exe"
    monkeypatch.setattr(_sync, "_on_windows", lambda: True)
    monkeypatch.setattr(
        _sync, "cygwin_bin", lambda name: ssh_bin if name == "ssh" else name
    )

    _sync._rsync(["-a"], "/cygdrive/c/src/", "user@host:/dest/")

    (argv,) = rsync_calls
    rsh = argv[argv.index("-e") + 1]
    assert rsh.startswith(f"'{ssh_bin}' -o ServerAliveInterval=30 ")


def _ssh_reads(option: str, keyword: str) -> str:
    """
    The value the real ssh reads for `keyword` from one `-o` option.

    `ssh -G` parses its options and prints its configuration without
    connecting; `-F /dev/null` keeps the box's own config out.
    """
    result = _REAL_RUN(
        ["ssh", "-G", "-F", "/dev/null", "-o", option, "user@host"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    prefix = f"{keyword} "
    (line,) = [ln for ln in result.stdout.splitlines() if ln.startswith(prefix)]
    return line[len(prefix) :]


@pytest.mark.skipif(shutil.which("ssh") is None, reason="needs OpenSSH's ssh")
@pytest.mark.parametrize(
    "temp_name", ["temp dir", 'a"b\\c d'], ids=["space", "quote-backslash"]
)
def test_ssh_reads_the_whole_control_path_of_a_spaced_temp_dir(
    monkeypatch, tmp_path, temp_name
):
    # ssh splits the value of `-o` on whitespace itself: an unquoted
    # ControlPath under a spaced temp dir is refused, and the ControlMaster
    # never opens. Every `-o ControlPath` SshMux writes - the master, the
    # control args of each later call and the exit - must read back whole.
    temp_dir = tmp_path / temp_name
    calls = []

    def fake_run(args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(_ssh.tempfile, "gettempdir", lambda: str(temp_dir))
    monkeypatch.setattr(_ssh.subprocess, "run", fake_run)
    monkeypatch.setattr(_ssh, "get_identity_args", lambda: [])
    socket = f"{temp_dir}/mascope_mux_user_host"

    with _ssh.SshMux("user@host") as control:
        pass

    master, exit_call = calls
    for args in (master, control, exit_call):
        options = [args[i + 1] for i, a in enumerate(args) if a == "-o"]
        (path_option,) = [o for o in options if o.startswith("ControlPath=")]
        assert _ssh_reads(path_option, "controlpath") == socket


def test_the_cygwin_key_check_finds_a_key_under_a_spaced_home(monkeypatch, tmp_path):
    # On Windows the key's existence is asked of Cygwin's bash, which reads
    # the command as a shell line: a home with a space split the path, `test`
    # failed and the dedicated key was skipped. Here a local bash stands in
    # for Cygwin's, the key under a home whose path holds a space.
    key = tmp_path / "home" / "John Doe" / ".ssh" / "mascope_sync"
    key.parent.mkdir(parents=True)
    key.write_text("key")
    real_bash = shutil.which("bash")

    def fake_run(args, **kwargs):
        script = args[-1]
        if script == "echo ~/.ssh/mascope_sync":
            return subprocess.CompletedProcess(args, 0, stdout=f"{key}\n")
        return _REAL_RUN([real_bash, "-c", script], **kwargs)

    monkeypatch.setattr(_ssh, "os", SimpleNamespace(name="nt", path=os.path))
    monkeypatch.setattr(_ssh, "cygwin_bin", lambda name: name)
    monkeypatch.setattr(_ssh.subprocess, "run", fake_run)
    # No Windows copy of the key to fall back on.
    monkeypatch.setenv("HOME", str(tmp_path / "windows home"))

    assert _ssh.get_identity_args() == ["-i", str(key)]
