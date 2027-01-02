"""
Production database script runner.

Discovers and executes maintenance scripts from
`mascope_backend.db.scripts.*` inside the production backend container,
with automatic pre-execution backup - except for a script that declares
`WRITES_NOTHING = True`, which has nothing to restore from.

Discovery happens inside the container as well. The standalone operator CLI
(`uv tool install mascope-cli`) ships without `mascope_backend`, so there is
nothing to discover on the host - and even on a monorepo install the
container's copy is the one the script will run in, so it is the one that
should be listed. The host install is consulted only when the container
cannot be asked.

Scripts are data-manipulation entry points — see `mascope_backend.db.admin`
for the distinction from Alembic schema migrations.
"""

import importlib
import importlib.util
import os
import subprocess
from pathlib import Path
from typing import Annotated, NamedTuple

import typer

from mascope_cli.pg import (
    WRITES_NOTHING_PATTERN,
    check_prerequisites,
    dirs,
    pg_dump,
    script_writes_nothing,
    skip_backup_log_level,
)
from mascope_cli.runtime import runtime


prod_db_scripts_app = typer.Typer()

_MODE = "prod"
_SCRIPTS_MODULE = "mascope_backend.db.scripts"

# Candidate paths to the mascope uv-tool Python inside the backend container.
# The install location depends on how the image was built:
#   - /opt/uv/tools: current Dockerfile (UV_TOOL_DIR=/opt/uv/tools), also used by
#     db-init.sh, demo-init.sh and the reproducibility test.
#   - /root/.local/share/uv/tools: legacy images built before UV_TOOL_DIR was set.
# The interpreter is resolved at runtime (see _resolve_container_python) instead
# of hardcoding one, so the runner works regardless of which image is deployed.
_PYTHON_CANDIDATES = [
    "/opt/uv/tools/mascope/bin/python",
    "/root/.local/share/uv/tools/mascope/bin/python",
]

# Environment variables forwarded from the host into the backend container
# when running scripts via `docker exec -e`. A script env var missing from
# this list is silently unset inside the container - the documented
# MASCOPE_PRUNE_DRY_RUN=1 recipe would delete for real - so every variable a
# script reads must be listed here.
_FORWARDED_ENV_VARS = [
    "MIN_DATETIME",
    "UTC_OFFSET_HOURS",
    "ALLOW_MATCHED_LOSS",
    "DRY_RUN",
    "BATCH_SIZE",
    # prune_peak_assignment_runs
    "MASCOPE_PRUNE_DRY_RUN",
    "MASCOPE_PRUNE_KEEP_PER_SAMPLE",
    "MASCOPE_PRUNE_KEEP_PER_SAMPLE_TOTAL",
    "MASCOPE_PRUNE_KEEP_FAILED_HOURS",
    "MASCOPE_PRUNE_KEEP_RUNNING_HOURS",
    "MASCOPE_PRUNE_KEEP_IMPORTING_HOURS",
    # require_password_change
    "MASCOPE_REQUIRE_PASSWORD_CHANGE_DRY_RUN",
    # clear_password_change_requirement
    "MASCOPE_CLEAR_PASSWORD_CHANGE_EMAILS",
    # backfill_scan_stream_census
    "CENSUS_LIMIT",
    "CENSUS_RETRY",
    # backfill_ms2_store
    "MS2_STORE_MODE",
    "MS2_STORE_LIMIT",
    "MS2_STORE_PAUSE",
    "MS2_STORE_RETRY",
    # backfill_axis_fingerprint
    "AXF_LIMIT",
    "AXF_RETRY",
    # reaggregate_ratio_gated_intensity
    "REAGGREGATE_BATCHES",
    # reflag_orbitrap_weak_peaks, reflag_tof_weak_peaks
    "REFLAG_LIMIT",
    "REFLAG_RETRY",
    # rebuild_stale_peak_stores
    "REBUILD_LIMIT",
    "FILL_SCAN_COUNTS",
    # reconvert_raw_files
    "SAMPLE_FILE_IDS",
    "BLANK_CENTROID",
    "RECONVERT_LIMIT",
    # report_method_binding_disagreements
    "BINDING_REPORT_FILES",
    "BINDING_REPORT_PER_KEY",
    # report_stitch_overlaps
    "STITCH_REPORT_FILES",
    # audit_tof_calibration
    "TOF_AUDIT_INSTRUMENT",
    "TOF_AUDIT_FROM",
    "TOF_AUDIT_TO",
    "TOF_AUDIT_PER_DAY",
    "TOF_AUDIT_MODE",
    "TOF_AUDIT_SETS",
    "TOF_AUDIT_MODELS",
    "TOF_AUDIT_BANDS",
    "TOF_AUDIT_FAMILIES",
    "TOF_AUDIT_SERIES",
    "TOF_AUDIT_FAMILY_SNR",
    "TOF_AUDIT_FAMILY_WINDOW_PPM",
    "TOF_AUDIT_FAMILY_WINDOW_SPACING",
    "TOF_AUDIT_FAMILY_PEAKED_IQR",
    "TOF_AUDIT_FAMILY_MIN_PEAKS",
    "TOF_AUDIT_FAMILY_DBE_MAX",
    "TOF_AUDIT_JSON",
    # rebuild_tof_target_isotopes
    "REBUILD_TOF_SCOPE",
    "REBUILD_TOF_COLLECTIONS",
    # recalibrate_tof
    "TOF_RECAL_INSTRUMENT",
    "TOF_RECAL_ACTION",
    "TOF_RECAL_FROM",
    "TOF_RECAL_TO",
    "TOF_RECAL_MODE",
    "TOF_RECAL_BATCH",
    "TOF_RECAL_GAP",
    "TOF_RECAL_BACKLOG",
    "TOF_RECAL_LIMIT",
    "TOF_RECAL_RETRY",
    "TOF_RECAL_ROLLBACK",
    "TOF_RECAL_BANDS",
    "TOF_RECAL_LEDGER",
    "TOF_RECAL_JSON",
    # set_tof_mass_curve
    "TOF_CURVE_INSTRUMENT",
    "TOF_CURVE_P3",
    # redetect_tof_borrowed_peaks
    "TOF_REDETECT_INSTRUMENT",
    "TOF_REDETECT_MODES",
    "TOF_REDETECT_ACTION",
    "TOF_REDETECT_LIMIT",
    "TOF_REDETECT_GAP",
    "TOF_REDETECT_BACKLOG",
    "TOF_REDETECT_SAMPLE",
    "TOF_REDETECT_DIR",
    # fix_guessed_datetime_utc
    "MASCOPE_FIX_GUESSED_UTC_ZONE",
    "MASCOPE_FIX_GUESSED_UTC_INSTRUMENT",
    "MASCOPE_FIX_GUESSED_UTC_CREATED_MIN",
    "MASCOPE_FIX_GUESSED_UTC_CREATED_MAX",
    "MASCOPE_FIX_GUESSED_UTC_APPLY",
]

# Runs inside the backend container (`<container_python> -c ...`) and prints
# one script name per line. It lists the package by file instead of importing
# each module, so the probe has no import side effects and cannot be broken
# by one script's imports. Every module in the package is an entry point by
# convention (`python -m` with a main()); subpackages and `_private` helpers
# are not scripts.
#: Each line is a name and whether that script declares it writes nothing,
#: read from the module's source without importing it - the same decision
#: :func:`~mascope_cli.pg.script_writes_nothing` makes on the host, from the
#: one pattern both are given.
_LIST_SCRIPTS_SNIPPET = "\n".join(
    [
        "import pathlib",
        "import pkgutil",
        "import re",
        f"import {_SCRIPTS_MODULE} as scripts",
        f"pattern = {WRITES_NOTHING_PATTERN!r}",
        "for module in pkgutil.iter_modules(scripts.__path__):",
        "    if module.ispkg or module.name.startswith('_'):",
        "        continue",
        "    source = ''",
        "    try:",
        "        source = (",
        "            pathlib.Path(module.module_finder.path) / (module.name + '.py')",
        "        ).read_text(encoding='utf-8')",
        "    except OSError:",
        "        pass",
        "    print(module.name, bool(re.search(pattern, source, re.M)))",
    ]
)


class _Script(NamedTuple):
    """A maintenance script as the runner needs it: what to run, and whether
    running it can change anything."""

    module: str
    writes_nothing: bool


def _discover_container_scripts(
    container: str, container_python: str
) -> dict[str, _Script] | None:
    """
    List the maintenance scripts shipped in the backend container.

    :param container: Backend container name.
    :type container: str
    :param container_python: Interpreter inside the container, as resolved by
        :func:`_resolve_container_python`.
    :type container_python: str
    :return: Mapping of CLI name to what the runner needs, or ``None`` when
        the container could not be asked (the exec failed, or the package is
        not importable there) - distinct from a package with no scripts in it.
    :rtype: dict[str, _Script] | None
    """
    result = subprocess.run(
        ["docker", "exec", container, container_python, "-c", _LIST_SCRIPTS_SNIPPET],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        detail = result.stderr.strip().splitlines()
        runtime.logger.warning(
            f"Could not list scripts inside '{container}' "
            f"(exit {result.returncode}): {detail[-1] if detail else 'no output'}"
        )
        return None

    # Strictly a name and a flag. Whatever else reaches stdout - a
    # warning from an import, a blank line - does not parse, and is dropped
    # rather than being offered as a module path.
    found = {}
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) != 2 or not parts[0].isidentifier():
            continue
        if parts[1] not in ("True", "False"):
            continue
        found[parts[0]] = _Script(
            module=f"{_SCRIPTS_MODULE}.{parts[0]}",
            writes_nothing=parts[1] == "True",
        )
    return found


def _discover_host_scripts() -> dict[str, _Script]:
    """
    Discover scripts from the host's own ``mascope_backend`` install.

    Only a monorepo install has the package; the standalone operator CLI does
    not, and gets an empty mapping here. Scans the package directory for .py
    files (excluding __init__) that expose a main() callable.

    :return: Mapping of CLI name to what the runner needs.
    :rtype: dict[str, _Script]
    """
    try:
        spec = importlib.util.find_spec(_SCRIPTS_MODULE)
    except ModuleNotFoundError:
        # find_spec imports the parent package first, so a host without
        # mascope_backend raises here rather than returning None.
        return {}
    if spec is None or spec.submodule_search_locations is None:
        return {}

    scripts_dir = Path(next(iter(spec.submodule_search_locations)))
    result = {}

    for path in sorted(scripts_dir.glob("*.py")):
        if path.stem == "__init__":
            continue
        module_path = f"{_SCRIPTS_MODULE}.{path.stem}"
        try:
            mod = importlib.import_module(module_path)
            if callable(getattr(mod, "main", None)):
                result[path.stem] = _Script(
                    module=module_path,
                    writes_nothing=script_writes_nothing(
                        path.read_text(encoding="utf-8")
                    ),
                )
        except Exception as e:
            # Broken import - skip the script, but leave a breadcrumb so it
            # doesn't silently vanish from `db script list`.
            runtime.logger.debug(f"Skipping script module '{module_path}': {e}")

    return result


def _discover_scripts(
    container: str, container_python: str | None
) -> dict[str, _Script]:
    """
    Discover the available scripts, asking the backend container first.

    :param container: Backend container name.
    :type container: str
    :param container_python: Interpreter inside the container, or ``None``
        when none could be resolved (the container is down), in which case the
        host install is consulted instead.
    :type container_python: str | None
    :return: Mapping of CLI name to what the runner needs; empty when neither
        the container nor the host could provide one.
    :rtype: dict[str, _Script]
    """
    if container_python is not None:
        found = _discover_container_scripts(container, container_python)
        if found is not None:
            return found
        runtime.logger.warning("Falling back to the host install's scripts.")
    return _discover_host_scripts()


def _resolve_container_python(container: str) -> str | None:
    """
    Resolve the mascope uv-tool Python inside the backend container.

    Probes the known uv-tool locations (which differ between current and legacy
    images) and falls back to any ``python``/``python3`` on PATH that can import
    ``mascope_backend``. Returns the resolved interpreter path, or ``None`` if
    none is found (e.g. the container is not the mascope backend, or is not
    running).

    :param container: Backend container name.
    :type container: str
    :return: Path to a usable interpreter inside the container, or None.
    :rtype: str | None
    """
    # A single shell probe: first existing tool Python wins; else the first
    # PATH python that can import the package. Prints the chosen path and exits 0.
    candidates = " ".join(f'"{p}"' for p in _PYTHON_CANDIDATES)
    probe = (
        f"for p in {candidates}; do "
        '  if [ -x "$p" ]; then echo "$p"; exit 0; fi; '
        "done; "
        "for p in python python3; do "
        '  if "$p" -c "import mascope_backend" >/dev/null 2>&1; then '
        '    command -v "$p"; exit 0; '
        "  fi; "
        "done; "
        "exit 1"
    )
    try:
        result = subprocess.run(
            ["docker", "exec", container, "sh", "-c", probe],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        # No docker binary on this host: same outcome as a stopped container.
        return None
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    return lines[-1] if result.returncode == 0 and lines else None


def _no_container_python_message(container: str) -> str:
    """Explain a failed interpreter lookup, and what to do about it."""
    return (
        f"Could not find a mascope Python in container '{container}'. "
        "Scripts are discovered and run inside the backend container, so the "
        "stack must be running (`mascope prod up --detach`) and the container "
        "must be built from the mascope image "
        f"(looked for {', '.join(_PYTHON_CANDIDATES)} and python/python3 on PATH)."
    )


#: How long the runner waits for the container to say whether an interrupted
#: script still runs. Short: the operator has just asked to leave.
_PGREP_TIMEOUT_S = 10


def _script_still_runs(container: str, module: str) -> bool | None:
    """
    Ask the backend container whether a script still runs, with one ``pgrep``.

    :param container: Backend container name.
    :type container: str
    :param module: The script's module path, as given to ``python -m``.
    :type module: str
    :return: ``True`` when it runs, ``False`` when it has ended, ``None`` when
        the container could not be asked (no docker, a stopped or missing
        container, no ``pgrep`` in it, no answer in time, a second Ctrl+C).
    :rtype: bool | None
    """
    try:
        result = subprocess.run(
            ["docker", "exec", container, "pgrep", "-f", module],
            capture_output=True,
            text=True,
            timeout=_PGREP_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired, KeyboardInterrupt):
        return None
    # pgrep: 0 a process matched, 1 none did, silently. `docker exec` also
    # exits 1 when the container is missing or stopped, with the daemon's
    # error on stderr, so a 1 with something on stderr answers nothing; as
    # does any other code (pgrep's own errors, docker's 125-127).
    if result.returncode == 0:
        return True
    if result.returncode == 1 and not result.stderr.strip():
        return False
    return None


def _report_interrupted_script(container: str, module: str) -> None:
    """
    Tell the operator what a Ctrl+C left behind in the container.

    The script is not stopped by it, so the warning says whether it still
    runs, how to see that, where its output goes now, and where to read how
    to stop it. It prints no command that stops it: that is each script's
    section in ``docs/maintaining.md`` to say.

    :param container: Backend container name.
    :type container: str
    :param module: The script's module path, as given to ``python -m``.
    :type module: str
    """
    log_file = f"<date>.backend.log in .runtime/env/{runtime.env.name}/logs/prod/"
    check = f"docker exec {container} pgrep -f {module}"
    running = _script_still_runs(container, module)
    if running is False:
        runtime.logger.warning(
            f"Ctrl+C ended this command, and {module} has ended in "
            f"'{container}' too. How it ended is in the backend's log file, "
            f"{log_file}."
        )
        return
    state = (
        f"{module} is still running in '{container}'"
        if running
        else f"{module} may still be running in '{container}' "
        "(the container could not be asked)"
    )
    runtime.logger.warning(
        f"Ctrl+C ended this command only: {state}. "
        f"To see whether it still runs: {check} (it prints nothing once the "
        f"script has ended). Its output now goes only to the backend's log "
        f"file, {log_file}. The script's section in docs/maintaining.md says "
        "how to stop it, if it can be stopped. Do not start it again while it "
        "runs."
    )


@prod_db_scripts_app.callback()
def main() -> None:
    """
    Run data maintenance scripts against the production database.

    Scripts manipulate existing data — they do not change the schema.
    For schema changes, the db-init container runs Alembic on startup.

    A backup is taken before execution, unless the script declares that it
    writes nothing.
    """


@prod_db_scripts_app.command("list")
def list_scripts() -> None:
    """List the maintenance scripts shipped in the backend container."""
    backend_container = runtime.full_config.backend.get_backend_container_name(_MODE)
    container_python = _resolve_container_python(backend_container)
    scripts = _discover_scripts(backend_container, container_python)

    if not scripts:
        if container_python is None:
            runtime.logger.error(_no_container_python_message(backend_container))
        else:
            runtime.logger.error(
                f"No scripts found in {_SCRIPTS_MODULE} "
                f"(container '{backend_container}')"
            )
        raise typer.Exit(1)

    if container_python is None:
        runtime.logger.warning(
            f"Backend container '{backend_container}' is not running; listing "
            "the host install's scripts instead, which may not match the "
            "deployed image."
        )
    runtime.logger.info("Available scripts:")
    for name, found in scripts.items():
        reads_only = (
            " (writes nothing; no backup is taken)" if found.writes_nothing else ""
        )
        runtime.logger.info(f"  {name}{reads_only}")


@prod_db_scripts_app.command("run")
def run_script(
    script: Annotated[
        str,
        typer.Argument(help="Script name. Run 'list' to see available scripts."),
    ],
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Confirm execution against prod."),
    ] = False,
    skip_backup: Annotated[
        bool,
        typer.Option(
            "--skip-backup",
            "-S",
            help="Skip the pre-execution backup. Use for large databases "
            "where pg_dump is prohibitively slow. NO BACKUP IS TAKEN.",
        ),
    ] = False,
) -> None:
    """
    Run a maintenance script inside the production backend container.

    Takes an automatic pre-execution backup before running, unless the script
    declares `WRITES_NOTHING = True` or `--skip-backup` is passed.

    Some scripts accept configuration via environment variables.
    For example, to pass MIN_DATETIME:

    \b
    Linux / macOS:
        MIN_DATETIME=2025-06-01T00:00:00 mascope prod db script run <script>
    Windows PowerShell:
        $env:MIN_DATETIME="2025-06-01T00:00:00"; mascope prod db script run <script>

    \b
    Examples:
        mascope prod db script run populate_none_instrument_function_ids --yes
    """
    if not check_prerequisites(_MODE):
        raise typer.Exit(1)

    backend_container = runtime.full_config.backend.get_backend_container_name(_MODE)

    # The script can only run inside the container, so a stopped stack fails
    # here - before a backup is taken for a run that cannot happen.
    container_python = _resolve_container_python(backend_container)
    if container_python is None:
        runtime.logger.error(_no_container_python_message(backend_container))
        raise typer.Exit(1)

    scripts = _discover_scripts(backend_container, container_python)

    if script not in scripts:
        runtime.logger.error(
            f"Unknown script '{script}'. Run 'mascope prod db script list'."
        )
        raise typer.Exit(1)

    if not yes:
        typer.confirm(
            f"Run '{script}' against prod '{runtime.env.name}'?",
            abort=True,
        )

    db_cfg = runtime.full_config.backend.database

    # --- Backup ---
    if scripts[script].writes_nothing:
        # Before the flag, and no prompt: there is no restore point to miss,
        # so the warning below would be false and asking would train an
        # operator to click through it. --skip-backup, if it was passed, has
        # nothing left to skip.
        runtime.logger.info(
            f"'{script}' declares that it writes nothing, so no pre-script "
            "backup was taken."
        )
    elif skip_backup:
        # WARNING interactively, INFO under --yes: see skip_backup_log_level.
        runtime.logger.log(
            skip_backup_log_level(yes),
            "Skipping pre-script backup (--skip-backup). "
            "No restore point will exist if this script corrupts data.",
        )
        if not yes:
            typer.confirm(
                f"Run '{script}' against prod '{runtime.env.name}' WITHOUT a backup?",
                abort=True,
            )
    else:
        try:
            container = db_cfg.get_postgres_container_name(_MODE)
            database = db_cfg.get_postgres_database_name(runtime.env.name)
            target_dir, mount = dirs(False, _MODE)
            path = pg_dump(
                container,
                db_cfg.user,
                database,
                target_dir,
                mount,
                label=f"pre-{script}",
            )
            runtime.logger.success(f"Pre-script backup: {path.name}")
        except RuntimeError as e:
            runtime.logger.error(f"Backup failed — aborting: {e}")
            raise typer.Exit(1)

    # --- Execute inside backend container ---
    module = scripts[script].module
    runtime.logger.info(
        f"Running in '{backend_container}' ({container_python}): {module}"
    )

    # Forward selected host env vars into the container
    env_args: list[str] = []
    for var in _FORWARDED_ENV_VARS:
        val = os.environ.get(var)
        if val is not None:
            env_args += ["-e", f"{var}={val}"]

    try:
        result = subprocess.run(
            [
                "docker",
                "exec",
                *env_args,
                backend_container,
                container_python,
                "-m",
                module,
            ],
            check=False,
        )
    except KeyboardInterrupt:
        # `docker exec` without a TTY passes no signal on: Ctrl+C ends this
        # command, and the script goes on in the container. Say so, and send
        # nothing after it - whether one interrupt is safe is each script's
        # to say, on its page in docs/maintaining.md.
        _report_interrupted_script(backend_container, module)
        raise typer.Exit(130) from None

    if result.returncode != 0:
        runtime.logger.error(f"Script exited with code {result.returncode}")
        raise typer.Exit(result.returncode)

    runtime.logger.success("Script completed")
