"""
What a restore checks and saves before it drops the database it replaces.

Every restore drops its target first, so a dump nobody can read, or an app
still writing, used to be found out once the data was gone. These tests drive
`mascope prod db restore`, `mascope dev db restore` and the local half of
`mascope env sync` with `subprocess.run` stubbed to answer as Docker would, and
read off the commands that reached it whether the drop ran, and after what.
"""

import importlib
import os
import shutil
import subprocess

import pytest
from typer.testing import CliRunner

from mascope_cli.cmd.env import _sync
from mascope_cli.pg import admin


prod_db = importlib.import_module("mascope_cli.cmd.prod.db.main")
dev_db = importlib.import_module("mascope_cli.cmd.dev.db.main")
runner = CliRunner()

DATABASE = "mascope_default"
DUMP = f"{DATABASE}_20270101_040000_cron.dump"
BACKEND = "mascope_prod_backend"
FILE_CONVERTER = "mascope_prod_file_converter"

#: One look at the two app containers.
APP = ["inspect", "inspect"]
REPLACE = ["drop", "create", "restore"]
#: What a restore of an existing database runs, in order.
GUARDED = ["check", *APP, "exists", "dump", *APP, *REPLACE]


class FakeDocker:
    """`subprocess.run` for the Docker calls of a restore, each one recorded."""

    def __init__(self, backups):
        self.backups = backups
        self.steps = []
        self.calls = []
        #: Time limit of the last call of each program.
        self.timeouts = {}
        #: Env served by each running app container; None names no env.
        self.running = {}
        self.stopped = {}
        self.inspect_error = None
        self.unreadable = None
        self.list_raises = None
        self.databases = {DATABASE}
        self.lookup_error = None
        self.dump_error = None
        #: Raised by the docker exec client of a dump, which goes on without it.
        self.dump_raises = None
        #: What else happens while the dump is taken.
        self.during_dump = lambda: None
        #: Programs that fail in the container: an exit code, or an exception.
        self.failing = {}

    def __call__(self, cmd, timeout=None, **_kwargs):
        self.calls.append(cmd)
        assert cmd[0] == "docker", cmd
        if cmd[1] == "inspect":
            return self._inspect(cmd)
        inner = cmd[4:] if cmd[2] == "-i" else cmd[3:]
        self.timeouts[inner[0]] = timeout
        return getattr(self, f"_{inner[0]}")(cmd, inner)

    def _done(self, cmd, step=None, code=0, out="", err=""):
        if step:
            self.steps.append(step)
        return subprocess.CompletedProcess(cmd, code, out, err)

    def _inspect(self, cmd):
        name = cmd[-1]
        if self.inspect_error:
            return self._done(cmd, "inspect", 1, err=self.inspect_error)
        for containers, state in ((self.running, "true"), (self.stopped, "false")):
            if name in containers:
                env = containers[name]
                lines = [state, "PATH=/usr/bin"]
                lines += [f"MASCOPE_ENV={env}"] if env else []
                return self._done(cmd, "inspect", out="\n".join(lines) + "\n")
        return self._done(cmd, "inspect", 1, err=f"Error: No such container: {name}")

    def _test(self, cmd, _inner):
        return self._done(cmd)

    def _pg_restore(self, cmd, inner):
        if "--list" not in inner:
            return self._done(cmd, "restore")
        if self.list_raises:
            self.steps.append("check")
            raise self.list_raises
        if self.unreadable:
            return self._done(cmd, "check", 1, err=self.unreadable)
        return self._done(cmd, "check", out="; Archive created at ...\n")

    def _psql(self, cmd, inner):
        sql = inner[-1]
        if "pg_database" in sql:
            if self.lookup_error:
                return self._done(cmd, "exists", 2, err=self.lookup_error)
            found = any(f"datname = '{name}'" in sql for name in self.databases)
            return self._done(cmd, "exists", out="1\n" if found else "")
        # The connections drop_database ends, the readonly role's lookup and
        # the list of databases before the create.
        return self._done(cmd)

    def _pg_dump(self, cmd, inner):
        name = inner[inner.index("--file") + 1].rsplit("/", 1)[-1]
        self.during_dump()
        if self.dump_raises:
            (self.backups / name).write_bytes(b"partial")
            self.steps.append("dump")
            raise self.dump_raises
        if self.dump_error:
            return self._done(cmd, "dump", 1, err=self.dump_error)
        (self.backups / name).write_bytes(b"safety")
        return self._done(cmd, "dump")

    def _chown(self, cmd, _inner):
        return self._done(cmd)

    def _pkill(self, cmd, _inner):
        return self._cleanup(cmd, "stop")

    def _rm(self, cmd, inner):
        done = self._cleanup(cmd, "remove")
        if done.returncode == 0:
            (self.backups / inner[-1].rsplit("/", 1)[-1]).unlink(missing_ok=True)
        return done

    def _cleanup(self, cmd, step):
        outcome = self.failing.get(step, 0)
        if isinstance(outcome, BaseException):
            self.steps.append(step)
            raise outcome
        return self._done(cmd, step, outcome, err=f"{step} refused")

    def _dropdb(self, cmd, _inner):
        return self._done(cmd, "drop")

    def _createdb(self, cmd, _inner):
        return self._done(cmd, "create")

    def of(self, program):
        return [cmd for cmd in self.calls if program in cmd]


@pytest.fixture
def database_root(mascope_home):
    """The home's database directory, with an old enough dump to restore."""
    root = mascope_home / ".runtime" / "database"
    shutil.rmtree(root, ignore_errors=True)
    for directory in ("backups/prod", "backups/dev", "transfer"):
        (root / directory).mkdir(parents=True)
        dump = root / directory / DUMP
        dump.write_bytes(b"dump")
        os.utime(dump, (1_700_000_000, 1_700_000_000))
    yield root
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def staged(database_root):
    return database_root / "transfer" / DUMP


@pytest.fixture
def docker(monkeypatch, database_root):
    """A running Postgres of either mode, with no app container beside it."""
    for module in (prod_db, dev_db):
        monkeypatch.setattr(module, "check_prerequisites", lambda _mode: True)
        monkeypatch.setattr(module, "is_server_ready", lambda _mode: True)
    monkeypatch.setattr(_sync, "is_server_ready", lambda _mode: True)
    fake = FakeDocker(database_root / "backups" / "prod")
    monkeypatch.setattr(admin.subprocess, "run", fake)
    return fake


@pytest.fixture
def said(monkeypatch):
    """What the commands log, as (level, message)."""
    collected = []
    logger = admin.runtime.logger
    for level in ("info", "success", "warning", "error"):
        monkeypatch.setattr(
            logger,
            level,
            lambda message, level=level: collected.append((level.upper(), message)),
        )
    monkeypatch.setattr(
        logger, "log", lambda level, message: collected.append((level, message))
    )
    return collected


def _errors(said):
    return "\n".join(message for level, message in said if level == "ERROR")


def _restore(*args, **kwargs):
    return runner.invoke(prod_db.prod_db_app, ["restore", *args], **kwargs)


def _safety_dumps(docker):
    return [p for p in docker.backups.iterdir() if p.stem.endswith("_pre-restore")]


def test_a_restore_is_checked_and_backed_up_before_the_drop(docker, said):
    result = _restore(DUMP, "--yes")

    assert result.exit_code == 0, result.output
    assert docker.steps == GUARDED
    [safety] = _safety_dumps(docker)
    assert ("SUCCESS", f"Safety dump of '{DATABASE}': {safety}") in said


# --- the archive ----------------------------------------------------------


def test_an_unreadable_dump_is_refused_before_the_drop(docker, said):
    docker.unreadable = "pg_restore: error: input file is too short"

    result = _restore(DUMP, "--yes")

    assert result.exit_code == 1, result.output
    assert docker.steps == ["check"]
    assert f"'{DUMP}' is not a dump pg_restore can read" in _errors(said)
    assert "input file is too short" in _errors(said)


def test_a_listing_that_times_out_is_refused_before_the_drop(docker, said):
    docker.list_raises = subprocess.TimeoutExpired(["docker"], 600)

    result = _restore(DUMP, "--yes")

    assert result.exit_code == 1, result.output
    assert docker.steps == ["check"]
    assert "timed out after 600s" in _errors(said)


def test_a_dump_that_is_not_there_is_not_waited_for(docker, staged):
    staged.unlink()

    with pytest.raises(FileNotFoundError, match=DUMP):
        _sync._restore_local("prod", "default", staged)

    assert docker.calls == []


@pytest.mark.parametrize(
    ("flags", "mount"), [([], "/backups"), (["--transfer"], "/transfer")]
)
def test_the_dump_checked_is_the_dump_restored(docker, flags, mount):
    result = _restore(DUMP, *flags, "--yes")

    assert result.exit_code == 0, result.output
    checked, restored = docker.of("pg_restore")
    assert checked[-2:] == ["--list", f"{mount}/{DUMP}"]
    assert restored[-1] == f"{mount}/{DUMP}"


# --- the running app ------------------------------------------------------


@pytest.mark.parametrize(
    ("up", "named"),
    [
        ([BACKEND], "The backend is running"),
        ([FILE_CONVERTER], "The file converter is running"),
        (
            [BACKEND, FILE_CONVERTER],
            "The backend and the file converter are running",
        ),
    ],
)
def test_a_served_database_is_not_dropped(docker, said, up, named):
    docker.running = {name: "default" for name in up}

    result = _restore(DUMP, "--yes")

    assert result.exit_code == 1, result.output
    assert docker.steps == ["check", "inspect", "inspect"]
    assert f"{named} on '{DATABASE}'" in _errors(said)
    assert "mascope prod docker stop backend file_converter\n" in _errors(said)
    assert "mascope prod up --detach\n" in _errors(said)
    assert _errors(said).endswith(
        f"mascope prod db restore {DUMP} --env default --live"
    )


def test_the_refusal_comes_before_the_question(docker):
    docker.running = {BACKEND: "default"}

    result = _restore(DUMP, input="y\n")

    assert result.exit_code == 1
    assert "Drop and restore" not in result.output


def test_the_way_past_a_refusal_keeps_the_transfer_directory(docker, said):
    docker.running = {BACKEND: "default"}

    _restore(DUMP, "--transfer", "--yes")

    assert _errors(said).endswith("--env default --transfer --live")


def test_live_restores_under_a_running_app_and_warns(docker, said):
    docker.running = {BACKEND: "default"}

    result = _restore(DUMP, "--live", "--yes")

    assert result.exit_code == 0, result.output
    # Warned about once: the second look is for an app nobody knew was up.
    assert docker.steps == ["check", *APP, "exists", "dump", *REPLACE]
    [warning] = [message for level, message in said if level == "WARNING"]
    assert f"The backend is running on '{DATABASE}' (--live)" in warning


def test_an_app_that_serves_another_env_is_no_obstacle(docker):
    docker.running = {BACKEND: "other-site", FILE_CONVERTER: "other-site"}

    result = _restore(DUMP, "--yes")

    assert result.exit_code == 0, result.output
    assert docker.steps == GUARDED


def test_a_stopped_app_is_no_obstacle(docker):
    docker.stopped = {BACKEND: "default", FILE_CONVERTER: "default"}

    result = _restore(DUMP, "--yes")

    assert result.exit_code == 0, result.output
    assert docker.steps == GUARDED


def test_an_app_that_names_no_env_counts_as_serving_the_target(docker):
    docker.running = {BACKEND: None}

    result = _restore(DUMP, "--yes")

    assert result.exit_code == 1
    assert "drop" not in docker.steps


def test_docker_not_answering_is_a_refusal(docker, said):
    docker.inspect_error = "permission denied"

    result = _restore(DUMP, "--yes")

    assert result.exit_code == 1
    assert "drop" not in docker.steps
    assert "permission denied" in _errors(said)


def test_a_docker_that_hangs_is_a_refusal(docker, said, monkeypatch):
    def hang(cmd):
        raise subprocess.TimeoutExpired(cmd, 30)

    monkeypatch.setattr(docker, "_inspect", hang)

    result = _restore(DUMP, "--yes")

    assert result.exit_code == 1
    assert "drop" not in docker.steps
    assert "timed out after 30s" in _errors(said)


def test_an_app_started_during_the_safety_dump_is_a_refusal(docker, said):
    docker.during_dump = lambda: docker.running.update({BACKEND: "default"})

    result = _restore(DUMP, "--transfer", "--yes")

    assert result.exit_code == 1, result.output
    assert docker.steps == ["check", *APP, "exists", "dump", *APP]
    assert f"The backend is running on '{DATABASE}'" in _errors(said)
    assert _errors(said).endswith("--env default --transfer --live")
    # What was dumped is a whole database, and stays.
    assert len(_safety_dumps(docker)) == 1


def test_an_app_started_while_the_question_waits_is_a_refusal(docker, monkeypatch):
    def answer(*_args, **_kwargs):
        docker.running[BACKEND] = "default"
        return True

    monkeypatch.setattr(prod_db.typer, "confirm", answer)

    result = _restore(DUMP, "--skip-backup")

    assert result.exit_code == 1, result.output
    assert docker.steps == ["check", *APP, *APP]


# --- the safety dump ------------------------------------------------------


def test_the_safety_dump_is_of_the_target_with_the_configured_compression(
    docker, monkeypatch
):
    db_cfg = admin.runtime.full_config.backend.database
    monkeypatch.setattr(db_cfg, "dump_compression", "0")

    _restore(DUMP, "--transfer", "--yes")

    [cmd] = docker.of("pg_dump")
    assert cmd[-1] == DATABASE
    assert cmd[cmd.index("--compress") + 1] == "0"
    # In the backups, also for a dump that came through the transfer directory.
    assert cmd[cmd.index("--file") + 1].startswith(f"/backups/{DATABASE}_")


def test_a_failed_safety_dump_stops_the_restore(docker, said):
    docker.dump_error = "No space left on device"

    result = _restore(DUMP, "--yes")

    assert result.exit_code == 1, result.output
    # The cut-short dump is removed: it is what filled the disk.
    assert docker.steps == ["check", "inspect", "inspect", "exists", "dump", "remove"]
    [removed] = docker.of("rm")
    [dumped] = docker.of("pg_dump")
    assert removed[-1] == dumped[dumped.index("--file") + 1]
    assert "No space left on device" in _errors(said)
    assert _errors(said).endswith(
        f"mascope prod db restore {DUMP} --env default --skip-backup"
    )


def test_the_way_past_a_failed_dump_keeps_the_transfer_directory(docker, said):
    docker.dump_error = "No space left on device"

    _restore(DUMP, "--transfer", "--yes")

    assert _errors(said).endswith("--env default --transfer --skip-backup")


def _assert_dump_discarded(docker):
    """This dump was stopped by the path it writes to, and then its file removed."""
    assert docker.steps == ["check", *APP, "exists", "dump", "stop", "remove"]
    [dumped] = docker.of("pg_dump")
    path = dumped[dumped.index("--file") + 1]
    assert docker.of("pkill") == [
        ["docker", "exec", "mascope_prod_postgres", "pkill", "-f", path]
    ]
    assert docker.of("rm") == [
        ["docker", "exec", "mascope_prod_postgres", "rm", "-f", path]
    ]
    assert _safety_dumps(docker) == []
    # An operator who pressed Ctrl-C is waiting for these.
    assert docker.timeouts["pkill"] == docker.timeouts["rm"] == 60


# pkill exits 1 when the dump had already ended: nothing was left to stop.
@pytest.mark.parametrize("stop_code", [0, 1])
def test_a_safety_dump_that_times_out_is_stopped_and_removed(docker, said, stop_code):
    docker.dump_raises = subprocess.TimeoutExpired(["docker"], 7200)
    docker.failing = {"stop": stop_code}

    result = _restore(DUMP, "--yes")

    assert result.exit_code == 1, result.output
    _assert_dump_discarded(docker)
    assert "exceeded the 7200s timeout and was stopped" in _errors(said)
    assert _errors(said).endswith("--env default --skip-backup")


def test_an_interrupted_safety_dump_is_stopped_and_removed(docker, said):
    docker.dump_raises = KeyboardInterrupt()

    result = _restore(DUMP, "--yes")

    # Click ends an interrupted command with 128 + SIGINT, not a traceback.
    assert result.exit_code == 130, result.output
    _assert_dump_discarded(docker)
    assert _errors(said) == (
        f"pg_dump of '{DATABASE}' was interrupted and stopped. "
        "Its partial file was removed."
    )


@pytest.mark.parametrize(
    ("failing", "reason"),
    [
        ({"stop": 2}, "pkill: stop refused"),
        ({"remove": 1}, "rm: remove refused"),
        (
            {"stop": subprocess.TimeoutExpired(["docker"], 60)},
            "pkill timed out after 60s",
        ),
    ],
    ids=["stop", "remove", "hang"],
)
@pytest.mark.parametrize(
    ("raised", "exit_code"),
    [(subprocess.TimeoutExpired(["docker"], 7200), 1), (KeyboardInterrupt(), 130)],
    ids=["timeout", "ctrl-c"],
)
def test_a_dump_that_cannot_be_cleaned_up_is_named(
    docker, said, failing, reason, raised, exit_code
):
    docker.dump_raises = raised
    docker.failing = failing

    result = _restore(DUMP, "--yes")

    assert result.exit_code == exit_code, result.output
    # The file goes even when the stop failed.
    assert docker.steps[-2:] == ["stop", "remove"]
    assert "it may still be running there" in _errors(said)
    assert reason in _errors(said)
    [dumped] = docker.of("pg_dump")
    assert dumped[dumped.index("--file") + 1] in _errors(said)
    assert "was removed" not in _errors(said)


@pytest.mark.parametrize(
    ("flags", "level"), [(["--yes"], "INFO"), ([], "WARNING")], ids=["yes", "asked"]
)
def test_skip_backup_drops_without_a_safety_dump_and_says_so(
    docker, said, flags, level
):
    result = _restore(DUMP, "--skip-backup", *flags, input="y\n")

    assert result.exit_code == 0, result.output
    assert docker.steps == ["check", *APP, *APP, *REPLACE]
    [(logged_at, _)] = [s for s in said if "--skip-backup" in s[1]]
    assert logged_at == level


def test_a_database_that_does_not_exist_needs_no_safety_dump(docker):
    # A longer name that starts with the target's is not the target.
    docker.databases = {f"{DATABASE}_2"}

    result = _restore(DUMP, "--yes")

    assert result.exit_code == 0, result.output
    assert "dump" not in docker.steps
    assert docker.steps[-3:] == ["drop", "create", "restore"]


def test_a_server_that_cannot_be_asked_stops_the_restore(docker, said):
    docker.lookup_error = "the database system is shutting down"

    result = _restore(DUMP, "--yes")

    assert result.exit_code == 1
    assert "drop" not in docker.steps
    assert "shutting down" in _errors(said)


def test_a_declined_prompt_takes_no_dump_and_drops_nothing(docker):
    result = _restore(DUMP, input="n\n")

    assert result.exit_code == 1
    assert f"Drop and restore '{DATABASE}'" in result.output
    assert docker.steps == ["check", "inspect", "inspect"]


def test_the_newest_dump_is_never_a_safety_dump(docker):
    """
    Restoring again without a name after a failed restore would otherwise take
    the database the first restore was to replace.
    """
    (docker.backups / f"{DATABASE}_20270102_090000_pre-restore.dump").write_bytes(b"")

    result = _restore("--yes")

    assert result.exit_code == 0, result.output
    assert docker.of("pg_restore")[-1][-1] == f"/backups/{DUMP}"


def test_a_safety_dump_is_restored_by_name(docker):
    safety = f"{DATABASE}_20270102_090000_pre-restore.dump"
    (docker.backups / safety).write_bytes(b"")

    result = _restore(safety, "--yes")

    assert result.exit_code == 0, result.output
    assert docker.of("pg_restore")[-1][-1] == f"/backups/{safety}"


# --- env sync -------------------------------------------------------------


def test_a_sync_into_prod_is_checked_and_backed_up_before_the_drop(docker, staged):
    _sync._restore_local("prod", "default", staged)

    assert docker.steps == GUARDED
    assert docker.of("pg_restore")[0][-1] == f"/transfer/{DUMP}"
    assert len(_safety_dumps(docker)) == 1


def test_a_sync_into_a_served_env_is_refused(docker, staged):
    docker.running = {BACKEND: "default"}

    with pytest.raises(RuntimeError, match="The backend is running") as refused:
        _sync._restore_local("prod", "default", staged)

    assert "drop" not in docker.steps
    # The staged dump is kept, so the command past the refusal can use it.
    assert str(refused.value).endswith("--env default --transfer --live")


def test_an_app_started_during_a_sync_s_safety_dump_is_a_refusal(docker, staged):
    docker.during_dump = lambda: docker.running.update({FILE_CONVERTER: "default"})

    with pytest.raises(RuntimeError, match="The file converter is running") as refused:
        _sync._restore_local("prod", "default", staged)

    assert docker.steps == ["check", *APP, "exists", "dump", *APP]
    assert str(refused.value).endswith("--env default --transfer --live")


def test_a_sync_that_cannot_back_up_names_the_way_out(docker, staged):
    docker.dump_error = "No space left on device"

    with pytest.raises(RuntimeError) as refused:
        _sync._restore_local("prod", "default", staged)

    assert "drop" not in docker.steps
    assert str(refused.value).endswith("--env default --transfer --skip-backup")


def test_a_sync_into_dev_checks_the_archive_only(docker, staged):
    docker.running = {"mascope_dev_backend": "default"}

    _sync._restore_local("dev", "default", staged)

    assert docker.steps == ["check", "drop", "create", "restore"]


# --- dev ------------------------------------------------------------------


def test_a_dev_restore_checks_the_archive_only(docker, monkeypatch):
    monkeypatch.setattr(dev_db, "create_database", lambda _env: True)

    result = runner.invoke(dev_db.dev_db_app, ["restore", DUMP, "--yes"])

    assert result.exit_code == 0, result.output
    assert docker.steps == ["check", "drop", "restore"]
    assert "mascope_dev_postgres" in docker.of("--list")[0]


@pytest.mark.parametrize(
    ("flags", "mount"), [([], "/backups"), (["--transfer"], "/transfer")]
)
def test_a_dev_restore_refuses_an_unreadable_dump(docker, said, flags, mount):
    docker.unreadable = "pg_restore: error: input file is too short"

    result = runner.invoke(dev_db.dev_db_app, ["restore", DUMP, *flags, "--yes"])

    assert result.exit_code == 1, result.output
    assert docker.steps == ["check"]
    assert docker.of("--list")[0][-1] == f"{mount}/{DUMP}"
    assert "is not a dump pg_restore can read" in _errors(said)
