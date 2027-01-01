"""
What stands between a restore and the database it drops.

Every restore drops its target first, so the checks here run before that:
`check_restore` refuses a dump `pg_restore` cannot read and, in prod, a
database the running app serves; `take_safety_dump` then dumps the prod
database about to go; `check_app_stopped` looks at the app once more, as the
prompt and the dump can take hours. `mascope prod db restore`, `mascope dev db
restore` and `mascope env sync` share them.

Design constraints, as in `pg.utils`: no Typer imports, `mode` is explicit,
and a refusal is a `RuntimeError` whose message says what to do about it.
"""

import shlex
import subprocess
from pathlib import Path

from mascope_cli.pg.admin import check_archive, database_exists, pg_dump
from mascope_cli.pg.utils import dirs
from mascope_cli.runtime import runtime


#: Label of a safety dump, the end of its filename.
SAFETY_DUMP_LABEL = "pre-restore"

#: Stops what writes to the database and leaves Postgres up, which a restore
#: needs: `mascope prod down` would stop that too.
STOP_APP_COMMAND = "mascope prod docker stop backend file_converter"


def is_safety_dump(dump_file: Path) -> bool:
    """
    Whether a dump is one `take_safety_dump` made.

    A restore told no dump takes the newest one. These are left out of that:
    the newest after a failed restore is the database that restore was to
    replace, and after a second one it is what the first left half-loaded.

    :param dump_file: Path of a dump.
    :type dump_file: Path
    :rtype: bool
    """
    return dump_file.stem.endswith(f"_{SAFETY_DUMP_LABEL}")


def _serves(container: str, database: str) -> bool:
    """
    Whether an app container is up and uses a database.

    The container's own environment names the env it serves: the active env of
    the CLI may have been switched since the stack was started. A container
    that does not name one is taken to serve `database`.

    :param container: Name of the backend or the file converter container.
    :type container: str
    :param database: The database about to be dropped.
    :type database: str
    :rtype: bool
    :raises RuntimeError: If Docker could not be asked.
    """
    try:
        result = subprocess.run(
            [
                "docker",
                "inspect",
                "--type",
                "container",
                "--format",
                "{{.State.Running}}{{range .Config.Env}}{{println}}{{.}}{{end}}",
                container,
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(
            f"Could not tell whether '{container}' is running: docker inspect "
            f"timed out after {e.timeout}s. Nothing was dropped."
        ) from e
    if result.returncode != 0:
        if "no such" in result.stderr.lower():
            return False
        raise RuntimeError(
            f"Could not tell whether '{container}' is running. Nothing was "
            f"dropped.\nstderr: {result.stderr.strip()}"
        )

    running, *env = result.stdout.splitlines()
    # A container in a restart loop reads as running too: it comes back up.
    if running != "true":
        return False
    served = dict(line.split("=", 1) for line in env if "=" in line).get("MASCOPE_ENV")
    if not served:
        return True
    db_cfg = runtime.full_config.backend.database
    return db_cfg.get_postgres_database_name(served) == database


def _restore_command(env: str, dump_file: Path, transfer: bool, flag: str) -> str:
    """The `prod db restore` call that restores this dump past one check."""
    args = ["mascope", "prod", "db", "restore", dump_file.name, "--env", env]
    if transfer:
        args.append("--transfer")
    return shlex.join([*args, flag])


def check_restore(
    mode: str,
    env: str,
    dump_file: Path,
    transfer: bool = False,
    live: bool = False,
) -> None:
    """
    Refuse a restore that should not drop its target. Changes nothing.

    In both modes the dump must be one `pg_restore` can read. In prod the app
    must not be running on the target (`check_app_stopped`).

    :param mode: Mode of the server to restore into, `"dev"` or `"prod"`.
    :type mode: str
    :param env: Environment whose database is to be replaced.
    :type env: str
    :param dump_file: Host path of the dump to restore.
    :type dump_file: Path
    :param transfer: Whether the dump is in the transfer directory.
    :type transfer: bool
    :param live: Restore although the app runs on the target.
    :type live: bool
    :raises FileNotFoundError: If `dump_file` does not exist on the host.
    :raises RuntimeError: If the restore is refused, or a check could not run.
    :rtype: None
    """
    db_cfg = runtime.full_config.backend.database
    container = db_cfg.get_postgres_container_name(mode=mode)
    _, mount = dirs(transfer, mode)
    check_archive(container, dump_file, mount)
    check_app_stopped(mode, env, dump_file, transfer=transfer, live=live)


def check_app_stopped(
    mode: str,
    env: str,
    dump_file: Path,
    transfer: bool = False,
    live: bool = False,
) -> None:
    """
    Refuse to drop a prod database the app is running on.

    The app would write into the database while it loads. Called twice: by
    `check_restore`, before the operator is asked and a dump is taken, and
    right before the drop, as the app may have been started since - by the
    update timer, for one.

    :param mode: Mode of the server to restore into, `"dev"` or `"prod"`.
    :type mode: str
    :param env: Environment whose database is to be replaced.
    :type env: str
    :param dump_file: The dump to be restored, for the message of a refusal.
    :type dump_file: Path
    :param transfer: Whether that dump is in the transfer directory.
    :type transfer: bool
    :param live: Warn about a running app instead of refusing.
    :type live: bool
    :raises RuntimeError: If the app runs on the target, or Docker could not
                          be asked.
    :rtype: None
    """
    if mode != "prod":
        return

    db_cfg = runtime.full_config.backend.database
    database = db_cfg.get_postgres_database_name(env)
    services = {
        "backend": runtime.full_config.backend.get_backend_container_name(mode),
        "file converter": (
            runtime.full_config.file_converter.get_file_converter_container_name(mode)
        ),
    }
    up = [name for name, app in services.items() if _serves(app, database)]
    if not up:
        return
    running = f"The {' and the '.join(up)} {'are' if len(up) > 1 else 'is'} running"
    if live:
        runtime.logger.warning(
            f"{running} on '{database}' (--live). What the app writes during the "
            "restore can end up in the restored database or be lost."
        )
        return
    raise RuntimeError(
        f"{running} on '{database}'. Nothing was dropped.\n"
        f"Stop the app first, then restore: {STOP_APP_COMMAND}\n"
        "Start it again afterwards: mascope prod up --detach\n"
        "To restore with the app running: "
        f"{_restore_command(env, dump_file, transfer, '--live')}"
    )


def take_safety_dump(
    mode: str, env: str, dump_file: Path, transfer: bool = False
) -> None:
    """
    Dump the prod database a restore is about to drop, into the backups.

    A dev database gets none, and neither does one that does not exist yet.

    :param mode: Mode of the server to restore into, `"dev"` or `"prod"`.
    :type mode: str
    :param env: Environment whose database is about to be dropped.
    :type env: str
    :param dump_file: The dump to be restored, for the message of a failure.
    :type dump_file: Path
    :param transfer: Whether that dump is in the transfer directory.
    :type transfer: bool
    :raises RuntimeError: If the dump failed. The database is untouched then.
    :rtype: None
    """
    if mode != "prod":
        return
    db_cfg = runtime.full_config.backend.database
    container = db_cfg.get_postgres_container_name(mode=mode)
    database = db_cfg.get_postgres_database_name(env)
    if not database_exists(container, db_cfg.user, database):
        runtime.logger.info(f"No '{database}' yet, so no safety dump is taken")
        return

    target_dir, mount = dirs(False, mode)
    runtime.logger.info(f"Dumping '{database}' before it is dropped...")
    try:
        path = pg_dump(
            container,
            db_cfg.user,
            database,
            target_dir,
            mount,
            label=SAFETY_DUMP_LABEL,
            compression=db_cfg.dump_compression,
        )
    except RuntimeError as e:
        raise RuntimeError(
            f"The safety dump of '{database}' failed. Nothing was dropped.\n{e}\n"
            "To restore without one, when the disk has no room for it: "
            f"{_restore_command(env, dump_file, transfer, '--skip-backup')}"
        ) from e
    runtime.logger.success(f"Safety dump of '{database}': {path}")
