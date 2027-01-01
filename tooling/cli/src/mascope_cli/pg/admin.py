"""
PostgreSQL administration utilities via Docker.

Low-level operations executed inside the PostgreSQL container via `docker exec`.
These functions have no dependency on SQLAlchemy, psycopg2, or application models —
they shell out to PostgreSQL client tools bundled with the container image.

Design constraints:
- Dump/restore operations require the container to have a directory mounted as a
  host bind mount. The default mount point is `/backups`, but this can be
  overridden via `mount` for alternative directories (e.g. `/transfer`
  for cross-server sync staging)
- All functions raise RuntimeError on failure with stderr included — callers decide
  whether to abort or warn. A Ctrl-C is not a failure to decide on: `pg_dump` and
  `pg_restore` stop what they left in the container, log it and let the interrupt
  through.
- No application runtime context is accepted as parameters — callers resolve
  container names, paths, and credentials from config before calling.
"""

import os
import re
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path

from mascope_cli.runtime import runtime


#: How a maintenance script declares that it only reads: this exact line, at
#: module level.
#:
#: A pre-script dump is a restore point for a change. A script that makes no
#: change has nothing to restore from, and a report is read before and after
#: every change an operator makes - so the dump would be paid per reading, on
#: every server, for nothing. ``--skip-backup`` covers it only by telling the
#: operator that "no restore point will exist if this script corrupts data",
#: which is not true of a script that writes nothing.
#:
#: Matched as an assignment of its own, so a mention in a docstring, a
#: comment or a test does not count: the name has to open the line, which no
#: commented out copy does. A trailing comment is allowed, because somebody
#: will annotate the flag and a dump taken for a line that reads as a
#: declaration would say nothing about why - and because, between the name
#: opening the line and a comment closing it, there is nothing else a
#: formatted module can put there.
#:
#: One pattern, shared with the snippet the production runner sends into the
#: backend container, so the host and the container cannot come to disagree
#: about what a declaration looks like.
WRITES_NOTHING_PATTERN = r"^WRITES_NOTHING = True[ \t]*(#.*)?$"


def script_writes_nothing(source: str) -> bool:
    """
    Whether a maintenance script declares that it only reads.

    Decided from the source rather than by importing the module: the runners
    ask about every script they list, and importing one to ask a question is
    both slower and a side effect none of them asked for.

    :param source: The script module's source.
    :type source: str
    :return: True when the module declares ``WRITES_NOTHING = True``.
    :rtype: bool
    """
    return re.search(WRITES_NOTHING_PATTERN, source, re.MULTILINE) is not None


# --- Internal helpers ---


def _docker_exec(
    container: str,
    cmd: list[str],
    stdin_input: str = None,
    timeout: int | None = 600,
) -> subprocess.CompletedProcess:
    """
    Execute a command inside a running Docker container.

    :param container: Container name or ID.
    :type container: str
    :param cmd: Command and arguments to run inside the container.
    :type cmd: list[str]
    :param stdin_input: Optional string to pass to stdin (enables -i flag automatically).
    :type stdin_input: str | None
    :param timeout: Maximum seconds to wait for the command. Default: 600
                    (10 min). Pass a larger value for dump/restore of large
                    databases on slow disks, or `None` for no limit. On a
                    timeout only the `docker exec` client is killed: Docker
                    leaves the command running inside the container.
    :type timeout: int | None
    :return: CompletedProcess with stdout, stderr, returncode.
    :raises subprocess.TimeoutExpired: If the command exceeds `timeout`.
    """
    docker_cmd = ["docker", "exec"]
    if stdin_input is not None:
        docker_cmd.append("-i")
    docker_cmd += [container] + cmd

    return subprocess.run(
        docker_cmd,
        input=stdin_input,
        capture_output=True,
        text=True,
        check=False,  # callers handle returncode with context-specific errors
        timeout=timeout,
    )


def _wait_for_dump_in_container(
    container: str,
    container_path: str,
    timeout: int = 60,
) -> bool:
    """
    Poll until a dump file is visible inside the container.

    Docker on Windows uses a virtual filesystem layer (WSL2/VirtioFS)
    that can introduce a short delay between a file appearing on the host
    bind-mount and becoming visible inside the container. This function polls
    via `docker exec test -f` to confirm the file is accessible from the
    container's perspective.

    :param container: PostgreSQL container name.
    :type container: str
    :param container_path: Absolute path to the dump file inside the container
                           (e.g. `/transfer/mascope_tof1_20260325_120000_sync.dump`).
    :type container_path: str
    :param timeout: Maximum seconds to wait before giving up. Default: 60.
    :type timeout: int
    :return: `True` if the file becomes visible within `timeout` seconds,
             `False` otherwise.
    :rtype: bool
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = _docker_exec(container, ["test", "-f", container_path])
        if result.returncode == 0:
            return True
        time.sleep(1)
    return False


def _dump_path_in_container(container: str, dump_file: Path, mount: str) -> str:
    """
    Path of a dump inside the container, once the container sees it.

    :param container: PostgreSQL container name.
    :type container: str
    :param dump_file: Host path to the `.dump` file, in the directory mounted
                      as `mount`.
    :type dump_file: Path
    :param mount: Mount point of that directory inside the container.
    :type mount: str
    :return: Absolute path of the dump inside the container.
    :rtype: str
    :raises FileNotFoundError: If `dump_file` does not exist on the host.
    :raises RuntimeError: If the container does not see it within 60s.
    """
    if not dump_file.exists():
        raise FileNotFoundError(f"Dump file not found: {dump_file}")

    container_path = f"{mount}/{dump_file.name}"

    if not _wait_for_dump_in_container(container, container_path):
        raise RuntimeError(
            f"Dump file '{dump_file.name}' is not visible inside container "
            f"'{container}' at '{container_path}' after 60s. "
            f"Verify that the transfer directory is correctly bind-mounted as '{mount}'."
        )
    return container_path


# --- Exceptions ---


class DatabaseExistsError(Exception):
    """
    Raised when the target database already exists.

    Separated from RuntimeError so CLI callers can handle the
    "overwrite existing database" case with an explicit confirmation
    prompt rather than treating it as an unrecoverable failure.

    :param database: Name of the already-existing target database.
    :type database: str
    """

    def __init__(self, database: str) -> None:
        self.database = database
        super().__init__(f"Target database '{database}' already exists.")


# --- Public API functions ---


def skip_backup_log_level(unattended: bool) -> str:
    """
    Log level for the notice that a script is running without a pre-backup.

    An interactive operator gets WARNING: it prints beside the extra
    confirmation prompt, while there is still a chance to back out. An
    unattended run (``--yes``) gets INFO instead - nobody is at the terminal
    to react, and there the flag is a settled configuration choice rather than
    a moment of risk. The nightly ``mascope-assignment-prune`` unit passes
    ``--yes --skip-backup`` on every firing by design, so warning would mint
    an error-monitoring event per server per night that no one can act on.

    :param unattended: True when the run was started with ``--yes``.
    :return: Loguru level name for the notice.
    :rtype: str
    """
    return "INFO" if unattended else "WARNING"


def pg_dump(
    container: str,
    user: str,
    database: str,
    target_dir: Path,
    mount: str,
    label: str = "",
    timeout: int = 7200,
    compression: str = "",
) -> Path:
    """
    Create a compressed custom-format dump of a PostgreSQL database.

    Uses `pg_dump -Fc` (custom format): compressed, supports parallel restore
    via `pg_restore -j`, and allows selective table restore. Superior to plain
    SQL dumps for operational backups.

    The dump is written to `{mount}/<filename>` inside the container, which
    must be bind-mounted from `target_dir` on the host. The returned path
    points to the file on the host.

    A dump that ends early leaves no file behind: a partial one can still list
    its contents, so it would pass for a dump until somebody restores it. On
    `timeout` and on Ctrl-C `pg_dump` is stopped inside the container first,
    where Docker would leave it running.

    Filename format: `{database}_{timestamp}_{label}.dump`
    or `{database}_{timestamp}.dump` when label is empty.

    :param container: PostgreSQL container name (e.g. `mascope_prod_postgres`).
    :type container: str
    :param user: PostgreSQL user with read access to the database.
    :type user: str
    :param database: Name of the database to dump.
    :type database: str
    :param target_dir: Host directory bind-mounted as `mount` in the container.
                       Created automatically if it does not exist.
    :type target_dir: Path
    :param mount: Mount point inside the container corresponding to `target_dir`
                  on the host (e.g. `/backups` or `/transfer`).
    :type mount: str
    :param label: Optional descriptive label embedded in the filename
                  (e.g. `"pre-migration"`, `"manual"`). Sanitized to
                  alphanumeric + hyphens before use.
    :type label: str
    :param timeout: Maximum seconds to allow pg_dump to run. Default: 7200
                    (2 hours) — dumps of large databases on slow disks can
                    take far longer than the generic 10 min ceiling.
    :type timeout: int
    :param compression: Value passed to `pg_dump --compress`: a level
                        (`"0"`..`"9"`) or method:level (`"zstd:1"`, PG16+).
                        Empty string uses pg_dump's default. `"0"` skips the
                        single-core gzip stage (much faster on large
                        databases) at the cost of a larger dump file.
    :type compression: str
    :raises RuntimeError: If pg_dump exits non-zero, exceeds `timeout`, or the
                          output file is not found on the host after the dump
                          completes.
    :raises KeyboardInterrupt: Re-raised on Ctrl-C, after the dump inside the
                               container has been stopped and its file removed
                               (or that failed) and an error saying so has
                               been logged.
    :return: Absolute path to the created `.dump` file on the host.
    :rtype: Path
    """
    target_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_label = "".join(c if c.isalnum() or c == "-" else "-" for c in label).strip(
        "-"
    )
    name_parts = (
        [database, timestamp, safe_label] if safe_label else [database, timestamp]
    )
    filename = "_".join(name_parts) + ".dump"
    container_path = f"{mount}/{filename}"

    dump_args = [
        "pg_dump",
        "--username",
        user,
        "--format",
        "custom",  # -Fc equivalent, explicit for readability
        "--no-password",
    ]
    if compression:
        dump_args += ["--compress", compression]
    dump_args += [
        "--file",
        container_path,
        database,  # positional: database name last
    ]

    try:
        result = _docker_exec(
            container,
            dump_args,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as e:
        _discard_running_dump(container, database, container_path)
        raise RuntimeError(
            f"pg_dump for database '{database}' exceeded the {timeout}s timeout "
            f"and was stopped. "
            f"For very large databases, increase the timeout or skip the backup."
        ) from e
    except KeyboardInterrupt:
        # Passed on for the reason pg_restore gives: a caller that goes on past
        # a RuntimeError must not go on past this.
        try:
            _discard_running_dump(container, database, container_path)
        except RuntimeError as discard_failed:
            runtime.logger.error(str(discard_failed))
        else:
            runtime.logger.error(
                f"pg_dump of '{database}' was interrupted and stopped. "
                "Its partial file was removed."
            )
        raise

    if result.returncode != 0:
        # What it wrote is no dump, and on a full disk it is what filled it.
        _docker_exec(container, ["rm", "-f", container_path])
        raise RuntimeError(
            f"pg_dump failed for database '{database}'.\n"
            f"stderr: {result.stderr.strip()}"
        )

    host_path = target_dir / filename
    if not host_path.exists():
        raise RuntimeError(
            f"pg_dump reported success but output file not found on host: {host_path}\n"
            f"Verify that '{target_dir}' is correctly bind-mounted as '{mount}' in '{container}'."
        )

    # Files written via `docker exec` are owned by the container's root user.
    # Chown back to the host user so the CLI can delete/prune them without sudo.
    # Only needed on Linux — on Windows rsync creates the file directly as the
    # current user so no chown is required.
    if os.name != "nt":
        uid, gid = os.getuid(), os.getgid()
        _docker_exec(
            container,
            ["chown", f"{uid}:{gid}", container_path],
        )

    return host_path


def _discard_running_dump(container: str, database: str, container_path: str) -> None:
    """
    Stop a `pg_dump` its `docker exec` client has left running, and drop its file.

    Matched by the path it writes to, which is on its command line and on no
    other dump's: one the backup cron is taking of the same database goes on.
    The file is removed even if the stop failed, so that what is left has no
    name to be restored by.

    :param container: PostgreSQL container name.
    :type container: str
    :param database: Database being dumped, for the message of a failure.
    :type database: str
    :param container_path: Path inside the container the dump is written to.
    :type container_path: str
    :raises RuntimeError: If the dump could not be stopped or its file could
                          not be removed.
    :rtype: None
    """
    failures = []
    # pkill exits 1 when nothing matches: the dump had just ended by itself.
    for cmd, passes in (
        (["pkill", "-f", container_path], (0, 1)),
        (["rm", "-f", container_path], (0,)),
    ):
        try:
            result = _docker_exec(container, cmd, timeout=60)
        except subprocess.TimeoutExpired:
            failures.append(f"{cmd[0]} timed out after 60s")
            continue
        if result.returncode not in passes:
            failures.append(f"{cmd[0]}: {result.stderr.strip()}")
    if failures:
        raise RuntimeError(
            f"pg_dump of '{database}' ended early, and cleaning up after it in "
            f"'{container}' failed: it may still be running there. Do not "
            f"restore '{container_path}', which is incomplete: delete it.\n"
            f"stderr: {'; '.join(failures)}"
        )


def check_archive(container: str, dump_file: Path, mount: str) -> None:
    """
    Check that `pg_restore` can read a dump, before anything is dropped for it.

    Lists the archive's contents (`pg_restore --list`) inside the container,
    so the version that will restore the dump is the one that reads it. That
    refuses an empty file, a file that is no custom-format archive, one whose
    table of contents is cut short, and one in a format newer than this
    `pg_restore`. It reads the table of contents only: table data damaged or
    missing after it is not noticed here.

    :param container: PostgreSQL container name.
    :type container: str
    :param dump_file: Host path to the `.dump` file. Must reside in the
                      directory mounted as `mount` in the container.
    :type dump_file: Path
    :param mount: Mount point inside the container of the dump's directory.
    :type mount: str
    :raises FileNotFoundError: If `dump_file` does not exist on the host.
    :raises RuntimeError: If the dump cannot be read.
    :rtype: None
    """
    container_path = _dump_path_in_container(container, dump_file, mount)
    try:
        result = _docker_exec(container, ["pg_restore", "--list", container_path])
        failure = result.stderr.strip() if result.returncode != 0 else None
    except subprocess.TimeoutExpired as e:
        failure = f"timed out after {e.timeout}s"
    if failure is not None:
        raise RuntimeError(
            f"'{dump_file.name}' is not a dump pg_restore can read. "
            f"Nothing was dropped.\nstderr: {failure}"
        )


def database_exists(container: str, user: str, database: str) -> bool:
    """
    Whether the server has a database of exactly this name.

    :param container: PostgreSQL container name.
    :type container: str
    :param user: PostgreSQL user to connect as.
    :type user: str
    :param database: Name of the database to look for.
    :type database: str
    :return: `True` if it exists.
    :rtype: bool
    :raises RuntimeError: If the server could not be asked.
    """
    result = _docker_exec(
        container,
        [
            "psql",
            "--username",
            user,
            "--dbname",
            "postgres",
            "--no-password",
            "--tuples-only",
            "--no-align",
            "--command",
            f"SELECT 1 FROM pg_database WHERE datname = '{database}';",
        ],
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Could not look for database '{database}'.\n"
            f"stderr: {result.stderr.strip()}"
        )
    return result.stdout.strip() == "1"


def pg_restore(
    container: str,
    user: str,
    database: str,
    dump_file: Path,
    mount: str,
    jobs: int = 1,
    timeout: int | None = None,
) -> None:
    """
    Restore a PostgreSQL database from a custom-format dump.

    The target database must already exist and be empty. This function does
    not create or drop the database — use `create_database` / `drop_database`
    before calling this.

    Uses `--no-owner` and `--no-acl` to strip ownership and privilege grants
    from the dump. This makes restores portable across environments regardless
    of role configuration.

    The dump file must reside in the directory bind-mounted as `mount` in
    the container — only `dump_file.name` is used to build the container
    path. Before invoking pg_restore, waits up to 60s for the file to become
    visible inside the container view.

    The restore has no time limit by default: it is the operation the operator
    is waiting for, and a limit would only turn a slow restore of a large
    database into a failed one. When it does end early - on `timeout`, or on
    Ctrl-C - killing the `docker exec` client is not enough, because Docker
    leaves `pg_restore` running inside the container. Its connections to
    `database` are terminated first, so it stops, and the error then says the
    database is incomplete.

    :param container: PostgreSQL container name (e.g. `mascope_prod_postgres`).
    :type container: str
    :param user: PostgreSQL user with write access to `database`.
    :type user: str
    :param database: Name of the target database to restore into (must be empty).
    :type database: str
    :param dump_file: Host path to the `.dump` file. Must reside in the
                      directory mounted as `mount` in the container.
    :type dump_file: Path
    :param mount: Mount point inside the container corresponding to the directory
                  containing `dump_file` on the host (e.g. `/backups` or `/transfer`).
    :type mount: str
    :param jobs: Number of parallel jobs (`pg_restore --jobs`). Loads the data
                 and builds the indexes in parallel; needs a seekable archive,
                 which `pg_dump` writes with `--file`. Default: 1.
    :type jobs: int
    :param timeout: Maximum seconds to allow pg_restore to run, or `None` (the
                    default) for no limit.
    :type timeout: int | None
    :raises FileNotFoundError: If `dump_file` does not exist on the host.
    :raises RuntimeError: If pg_restore exits non-zero or exceeds `timeout`.
                          After a timeout the restore inside the container
                          has been stopped and `database` is incomplete.
    :raises KeyboardInterrupt: Re-raised on Ctrl-C, after the restore inside
                               the container has been stopped (or the stop
                               failed) and an error saying `database` is
                               incomplete has been logged.
    :rtype: None
    """
    container_path = _dump_path_in_container(container, dump_file, mount)

    restore_args = [
        "pg_restore",
        "--username",
        user,
        "--dbname",
        database,
        "--no-owner",  # strip ownership — portability across envs
        "--no-acl",  # strip GRANT/REVOKE — same reason
        "--exit-on-error",  # fail fast: partial restores are worse than no restore
        "--no-password",
    ]
    if jobs > 1:
        restore_args += ["--jobs", str(jobs)]
    restore_args.append(container_path)

    try:
        result = _docker_exec(container, restore_args, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        _stop_restore(container, user, database)
        raise RuntimeError(
            f"pg_restore into '{database}' exceeded the {timeout}s timeout and "
            f"was stopped. '{database}' is incomplete: restore it again."
        ) from e
    except KeyboardInterrupt:
        # The interrupt goes on up, so the command ends as the operator asked:
        # turned into a RuntimeError, it would be caught by callers that go on
        # to their next stage (`env sync` would start the filestore sync).
        # Click reports only "Aborted!", so what was left is said here.
        try:
            _stop_restore(container, user, database)
        except RuntimeError as stop_failed:
            runtime.logger.error(str(stop_failed))
        else:
            runtime.logger.error(
                f"pg_restore into '{database}' was interrupted and stopped. "
                f"'{database}' is incomplete: restore it again."
            )
        raise

    if result.returncode != 0:
        raise RuntimeError(
            f"pg_restore failed for database '{database}' from '{dump_file.name}'.\n"
            f"stderr: {result.stderr.strip()}"
        )


def _stop_restore(container: str, user: str, database: str) -> None:
    """
    Stop a `pg_restore` that its `docker exec` client has left running.

    Docker does not stop a process started with `docker exec` when the client
    goes away, so after a timeout or a Ctrl-C `pg_restore` would go on
    loading into `database` with nobody reading its exit status. Terminating
    its connections ends it: `--exit-on-error` makes it exit on the lost
    connection, and parallel workers end with their leader. Matched by the
    `application_name` pg_restore connects with, so nothing else connected
    to the database is touched.

    :param container: PostgreSQL container name.
    :type container: str
    :param user: PostgreSQL user that ran the restore.
    :type user: str
    :param database: Database the restore was loading into.
    :type database: str
    :raises RuntimeError: If the connections could not be terminated: the
                          restore may then still be running in the container.
    :rtype: None
    """
    terminate_sql = (
        "SELECT pg_terminate_backend(pid) "
        "FROM pg_stat_activity "
        f"WHERE datname = '{database}' AND application_name = 'pg_restore' "
        "AND pid <> pg_backend_pid();"
    )
    try:
        result = _docker_exec(
            container,
            [
                "psql",
                "--username",
                user,
                "--dbname",
                "postgres",
                "--no-password",
                "--command",
                terminate_sql,
            ],
            timeout=60,
        )
        failure = result.stderr.strip() if result.returncode != 0 else None
    except subprocess.TimeoutExpired:
        failure = "timed out after 60s"
    if failure is not None:
        raise RuntimeError(
            f"pg_restore into '{database}' ended early, and stopping it in "
            f"'{container}' failed: it may still be running there. "
            f"'{database}' is incomplete. Terminate its connections "
            f"(application_name 'pg_restore') before restoring again.\n"
            f"stderr: {failure}"
        )


def drop_database(
    container: str,
    user: str,
    database: str,
) -> None:
    """
    Terminate all active connections to a database, then drop it.

    PostgreSQL refuses to drop a database with active connections — terminating
    first is mandatory. Uses `pg_terminate_backend` scoped to the target
    database, excluding the current backend process.

    :param container: PostgreSQL container name.
    :type container: str
    :param user: PostgreSQL superuser or owner of `database`.
    :type user: str
    :param database: Name of the database to drop.
    :type database: str
    :raises RuntimeError: If terminating connections or dropping the database fails.
    :rtype: None
    """
    terminate_sql = (
        "SELECT pg_terminate_backend(pid) "
        "FROM pg_stat_activity "
        f"WHERE datname = '{database}' AND pid <> pg_backend_pid();"
    )
    result = _docker_exec(
        container,
        [
            "psql",
            "--username",
            user,
            "--dbname",
            "postgres",  # connect to default admin db
            "--no-password",
            "--command",
            terminate_sql,
        ],
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Failed to terminate connections to '{database}'.\n"
            f"stderr: {result.stderr.strip()}"
        )

    result = _docker_exec(
        container,
        [
            "dropdb",
            "--username",
            user,
            "--no-password",
            "--if-exists",
            database,
        ],
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"dropdb failed for database '{database}'.\nstderr: {result.stderr.strip()}"
        )


def create_database(
    container: str,
    user: str,
    database: str,
) -> None:
    """
    Create an empty PostgreSQL database inside the container.

    Intended for use in production context where the PostgreSQL port is not
    exposed to the host, making direct psycopg2 connections impossible.
    For development, prefer the psycopg2-based `create_database()` in
    `cmd/dev/postgres.py` which provides idempotency checking.

    This function is NOT idempotent — it will raise if the database already
    exists. Check existence before calling if needed.

    :param container: PostgreSQL container name.
    :type container: str
    :param user: PostgreSQL superuser or user with CREATEDB privilege.
    :type user: str
    :param database: Name of the database to create.
    :type database: str
    :raises RuntimeError: If createdb exits non-zero (including if database exists).
    """
    result = _docker_exec(
        container,
        [
            "createdb",
            "--username",
            user,
            "--no-password",
            database,
        ],
    )

    if result.returncode != 0:
        raise RuntimeError(
            f"createdb failed for database '{database}'.\n"
            f"stderr: {result.stderr.strip()}"
        )


#: The fleet's read-only role (`tooling/fleet`, role `postgres_readonly`).
#: Audits and prod jobs connect as it.
READONLY_ROLE = "mascope_readonly"


def grant_readonly_role(
    container: str,
    user: str,
    database: str,
    role: str = READONLY_ROLE,
) -> bool:
    """
    Give the fleet's read-only role its grants in `database`, when the cluster has the role.

    The role is cluster-wide, but its grants live in each database. A database
    that was dropped and restored with `pg_restore --no-acl`, or created for a
    new env, holds none, and a job connecting as the role reads nothing. This
    issues what the fleet role's `readonly_role.py` grants there: CONNECT on
    the database, USAGE on each schema, SELECT on every table and view, and
    default privileges so that tables and schemas `user` creates later are
    readable too. All are grants: nothing is taken from the role, which a
    restored database cannot have given it in the first place.

    A cluster without the role (any dev or demo stack, a server the fleet
    has not converged) is left as it is.

    :param container: PostgreSQL container name.
    :type container: str
    :param user: The app's role: a superuser, and the owner of the tables.
    :type user: str
    :param database: The database to grant in.
    :type database: str
    :param role: The read-only role's name.
    :type role: str
    :return: Whether the role exists, and so was granted.
    :rtype: bool
    :raises RuntimeError: If reading the role or a grant fails.
    """
    result = _docker_exec(
        container,
        [
            "psql",
            "--username",
            user,
            "--dbname",
            "postgres",
            "--no-password",
            "--tuples-only",
            "--no-align",
            "--command",
            f"SELECT 1 FROM pg_roles WHERE rolname = '{role}';",
        ],
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Failed to look for the role '{role}'.\nstderr: {result.stderr.strip()}"
        )
    if result.stdout.strip() != "1":
        return False

    # The default privileges go in first, as in readonly_role.py: a table made
    # after them is theirs, one made before is the bulk grant's.
    grants = (
        f'GRANT CONNECT ON DATABASE "{database}" TO "{role}";\n'
        f'ALTER DEFAULT PRIVILEGES FOR ROLE "{user}" GRANT SELECT ON TABLES TO "{role}";\n'
        f'ALTER DEFAULT PRIVILEGES FOR ROLE "{user}" GRANT USAGE ON SCHEMAS TO "{role}";\n'
        "DO $$\n"
        "DECLARE s text;\n"
        "BEGIN\n"
        "  FOR s IN SELECT nspname FROM pg_namespace\n"
        "    WHERE nspname !~ '^pg_' AND nspname <> 'information_schema'\n"
        "  LOOP\n"
        f"    EXECUTE format('GRANT USAGE ON SCHEMA %I TO %I', s, '{role}');\n"
        f"    EXECUTE format('GRANT SELECT ON ALL TABLES IN SCHEMA %I TO %I', s, '{role}');\n"
        "  END LOOP;\n"
        "END $$;\n"
    )
    result = _docker_exec(
        container,
        [
            "psql",
            "--username",
            user,
            "--dbname",
            database,
            "--no-password",
            "--quiet",
            "--set",
            "ON_ERROR_STOP=1",
        ],
        stdin_input=grants,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Failed to grant '{role}' read access to '{database}'.\n"
            f"stderr: {result.stderr.strip()}"
        )
    return True


def clone_database(
    container: str,
    user: str,
    source_db: str,
    target_db: str,
) -> None:
    """
    Clone a PostgreSQL database server-side.

    This is a block-level copy performed entirely inside PostgreSQL — no data
    is serialized or leaves the server. Orders of magnitude faster than
    dump + restore for large databases.

    Checks before cloning:
    1. Source database exists — raises `RuntimeError` if not.
    2. Target database does not exist — raises `DatabaseExistsError`
       if it does, allowing the caller to prompt for confirmation and drop it
       before retrying.
    3. No active connections to source — PostgreSQL enforces this at the SQL
       level, but we check early to provide actionable error message.

    :param container: PostgreSQL container name.
    :type container: str
    :param user: PostgreSQL superuser or user with CREATEDB privilege.
    :type user: str
    :param source_db: Name of the existing database to use as template.
    :type source_db: str
    :param target_db: Name of the new database to create.
    :type target_db: str
    :raises RuntimeError: If the source database does not exist, active
                          connections to `source_db` prevent cloning,
                          or the SQL statement fails for any other reason.
    :raises DatabaseExistsError: If `target_db` already exists on the server.
    :rtype: None
    """
    # --- Verify source database exists ---
    exists_sql = f"SELECT 1 FROM pg_database WHERE datname = '{source_db}';"
    result = _docker_exec(
        container,
        [
            "psql",
            "--username",
            user,
            "--dbname",
            "postgres",
            "--no-password",
            "--tuples-only",
            "--command",
            exists_sql,
        ],
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Failed to query pg_database for '{source_db}'.\n"
            f"stderr: {result.stderr.strip()}"
        )
    if "1" not in result.stdout:
        raise RuntimeError(f"Source database '{source_db}' does not exist.")

    # --- Check target db does not already exist ---
    target_exists_sql = f"SELECT 1 FROM pg_database WHERE datname = '{target_db}';"
    result = _docker_exec(
        container,
        [
            "psql",
            "--username",
            user,
            "--dbname",
            "postgres",
            "--no-password",
            "--tuples-only",
            "--command",
            target_exists_sql,
        ],
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Failed to query pg_database for target '{target_db}'.\n"
            f"stderr: {result.stderr.strip()}"
        )
    if "1" in result.stdout:
        raise DatabaseExistsError(target_db)

    # --- Check for active connections ---
    check_sql = (
        "SELECT count(*) FROM pg_stat_activity "
        f"WHERE datname = '{source_db}' AND pid <> pg_backend_pid();"
    )
    result = _docker_exec(
        container,
        [
            "psql",
            "--username",
            user,
            "--dbname",
            "postgres",
            "--no-password",
            "--tuples-only",  # suppress headers — we only want the count value
            "--command",
            check_sql,
        ],
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Failed to check active connections on '{source_db}'.\n"
            f"stderr: {result.stderr.strip()}"
        )

    count = int(result.stdout.strip() or "0")
    if count > 0:
        raise RuntimeError(
            f"Cannot clone '{source_db}': {count} active connection(s) exist.\n"
            f"Disconnect all clients from '{source_db}' before cloning."
        )

    # --- Clone target database ---
    clone_sql = f'CREATE DATABASE "{target_db}" TEMPLATE "{source_db}";'
    result = _docker_exec(
        container,
        [
            "psql",
            "--username",
            user,
            "--dbname",
            "postgres",
            "--no-password",
            "--command",
            clone_sql,
        ],
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Failed to clone '{source_db}' → '{target_db}'.\n"
            f"stderr: {result.stderr.strip()}"
        )


def list_dumps(
    target_dir: Path,
    db_name_filter: str = None,
) -> list[Path]:
    """
    List `.dump` files in a backup directory, sorted newest first.

    When `db_name_filter` is provided, only files belonging to that exact
    database are returned. Matching is anchored to the timestamp separator
    (`_YYYYMMDD_HHMMSS`)

    Expected filename formats (produced by :func:`pg_dump`)::
        {database}_{YYYYMMDD}_{HHMMSS}.dump
        {database}_{YYYYMMDD}_{HHMMSS}_{label}.dump

    :param target_dir: Directory to search for dump files.
    :type target_dir: Path
    :param db_name_filter: If provided, only return files whose database name
                           matches this string exactly
    :type db_name_filter: str | None
    :return: List of `.dump` file paths, newest first. Empty list if
             directory does not exist or contains no matching files.
    :rtype: list[Path]
    """
    if not target_dir.exists():
        return []

    files = sorted(
        target_dir.glob("*.dump"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )

    if db_name_filter:
        pattern = re.compile(rf"^{re.escape(db_name_filter)}_\d{{8}}_\d{{6}}[_.]")
        files = [f for f in files if pattern.match(f.name)]

    return files


def purge_old_dumps(
    target_dir: Path,
    db_name: str,
    retention_days: int,
) -> list[Path]:
    """
    Delete dump files older than `retention_days` for a given database.

    Only files matching `db_name` prefix are considered — other databases'
    dumps in the same directory are not touched.

    Works for both `backups/` and `transfer/` directories.

    :param target_dir: Directory containing dump files.
    :type target_dir: Path
    :param db_name: Database name prefix to filter files for purging.
    :type db_name: str
    :param retention_days: Files older than this many days are deleted.
    :type retention_days: int
    :return: List of deleted file paths.
    :rtype: list[Path]
    """
    cutoff = datetime.now() - timedelta(days=retention_days)
    deleted = []

    for f in list_dumps(target_dir, db_name_filter=db_name):
        if datetime.fromtimestamp(f.stat().st_mtime) < cutoff:
            f.unlink()
            deleted.append(f)

    return deleted
