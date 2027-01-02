"""
Production environment management commands.

Provides commands to manage Mascope production services via docker compose.
Wraps the most common compose operations as explicit subcommands and exposes
a `docker` escape hatch for arbitrary compose passthrough.

Common operations:
    mascope prod up
    mascope prod up --build
    mascope prod down
    mascope prod ps
    mascope prod build
    mascope prod logs --follow
    mascope prod restart postgres
    mascope prod docker exec -it postgres bash

Database management:
    mascope prod db status
    mascope prod db backup
    mascope prod db restore --yes
"""

import json
import os
import platform
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, NoReturn, Optional

import typer

from mascope_cli import config_layers
from mascope_cli import release as mascope_release
from mascope_cli.checkout import backend_path
from mascope_cli.cmd import lib
from mascope_cli.cmd.prod import (
    auto_update,
    cli_drift,
    deployed_release,
    preflight,
    release_manifest,
)
from mascope_cli.cmd.prod import doctor as prod_doctor
from mascope_cli.cmd.prod.db import prod_db_app
from mascope_cli.cmd.prod.mfa import mfa_app
from mascope_cli.cmd.prod.units import units_app
from mascope_cli.pg.utils import check_data_dirs, is_container_running
from mascope_cli.runtime import runtime
from mascope_runtime import Runtime, is_release_tag, release_sort_key


_MODE = "prod"

# Published production image repositories, matching the `image:` fields in
# docker-compose.yaml. The target release tag is appended to form the full
# reference the update preflight pulls and inspects.
_BACKEND_IMAGE = "ghcr.io/ultra-trace-systems/mascope/backend"
_FRONTEND_IMAGE = "ghcr.io/ultra-trace-systems/mascope/frontend"

# Repository whose releases the unattended updater tracks. Overridable via
# MASCOPE_UPDATE_REPO for forks/mirrors.
_DEFAULT_UPDATE_REPO = "ultra-trace-systems/mascope"

# The oldest release a checkout's current compose file can start. Its backend
# healthcheck passes only on a 200 from `GET /ready`, the route this release
# shipped: an older backend answers 404 there, so it never reads healthy and
# the file converter and the frontend, which wait for it, never start.
_OLDEST_READY_RELEASE = "v1.17.0"

prod_app = typer.Typer()
prod_app.add_typer(prod_db_app, name="db")
prod_app.add_typer(mfa_app, name="mfa")
prod_app.add_typer(units_app, name="units")


#  --- Callback — runs before every prod subcommand ---


@prod_app.callback()
def main() -> None:
    """
    Manage the Mascope production environment.

    Wraps the most common `docker compose` operations as named subcommands.
    For anything not covered, use `mascope prod docker <args>` to pass
    arbitrary arguments directly to `docker compose`.

    \b
    Compose commands (run `mascope prod <cmd> --help` for details):
        mascope prod up
        mascope prod up --build
        mascope prod down
        mascope prod ps
        mascope prod build
        mascope prod logs --follow backend
        mascope prod restart postgres
        mascope prod docker exec -it postgres bash

    \b
    Database management (run `mascope prod db --help` for details):
        mascope prod db status
        mascope prod db backup
        mascope prod db restore --yes
    """
    # Override mode without writing to state.json — prevents state.json from a
    # previous dev/prod run from contaminating this invocation's config.
    runtime.state.override("mode", _MODE)
    runtime.reload_config()
    runtime.logger.info(
        f'Running at env "{runtime.env.name}" in {runtime.state.mode} mode'
    )


#  --- Internal helpers ---


def _compose_path() -> str:
    """
    Path of the production compose file under MASCOPE_PATH.

    :return: Absolute path to docker-compose.yaml.
    :rtype: str
    """
    return os.path.join(os.environ["MASCOPE_PATH"], "docker-compose.yaml")


def _is_wheel_install(
    mascope_path: Optional[str], version: Optional[str] = None
) -> bool:
    """
    Whether ``mascope_path`` is a wheel install's runtime home.

    One git cannot read (``parse_version`` resolves nothing there) and that
    holds no CLI source either. The second half keeps a checkout whose git
    fails from being taken for one, which would deploy the installed CLI's
    release and write its bundled files over the checkout's own.

    :param version: ``runtime.parse_version(cwd=mascope_path)``, when the
        caller has it already.
    """
    if not mascope_path:
        return False
    if version is None:
        version = runtime.parse_version(cwd=mascope_path)
    return (
        version == "unknown-version"
        and not cli_drift.checkout_package_dir(mascope_path).is_dir()
    )


def _cli_for_release(target: str, mascope_path: str) -> Optional[str]:
    """
    The CLI version cut with release ``target``, read from its manifest.

    None when ``target`` is no release tag, there is no such release or it
    has no manifest, or its manifest names no CLI.

    :raises auto_update.ManifestUnavailable: The manifest could not be
        fetched, or is invalid: which CLI it names is not known.
    """
    if not is_release_tag(target):
        return None
    repo = os.environ.get("MASCOPE_UPDATE_REPO", _DEFAULT_UPDATE_REPO)
    path = auto_update.download_manifest(
        repo, target, auto_update.update_dir(mascope_path) / "manifests"
    )
    if path is None:
        return None
    try:
        return release_manifest.load_manifest(path).get("cli_version")
    except release_manifest.ManifestError as e:
        raise auto_update.ManifestUnavailable(
            f"{target}'s manifest is invalid: {e}"
        ) from e


def _deploy_own_release(target: str, *, exit_code: int = 1) -> None:
    """
    On a wheel install, refuse any release but the CLI's own, then ready it.

    A wheel install's compose file and config layers are the copies its CLI
    bundles, which belong to the release the CLI was cut with: deploying
    another one would start its images on the wrong compose file. So
    moving to another release is installing its CLI first, and this names
    that CLI. The CLI's own release is readied by refreshing the home's copies
    (`refresh_config_files`), which happens once after each CLI upgrade.
    A checkout install selects its release and its files by its tag, and is
    left alone.

    :param target: The image tag about to be deployed.
    :param exit_code: The exit code of a refusal or a failed refresh.
    :raises typer.Exit: ``target`` is not the CLI's release, or the home
        could not be refreshed for it.
    """
    from mascope_cli.cmd.init import refresh_config_files

    mascope_path = os.environ.get("MASCOPE_PATH")
    if not _is_wheel_install(mascope_path):
        return
    own = mascope_release.RELEASE
    cli = mascope_release.cli_version()
    if target != own:
        try:
            needed = _cli_for_release(target, mascope_path)
        except auto_update.ManifestUnavailable as e:
            how = (
                "install the CLI cut with it, which its release manifest "
                f"names, and that could not be read ({e}). Run this again "
                "later, or install that CLI by hand ('uv tool install "
                "mascope-cli==<its version>') and run 'mascope prod up'."
            )
        else:
            how = (
                f"install the CLI cut with it, then run 'mascope prod up':\n\n"
                f"    {mascope_release.install_command(needed)}\n"
                if needed
                else (
                    f"no published CLI names {target} as its release, so a "
                    "wheel install cannot deploy it: deploy it from a source "
                    "checkout, or move to a release that has one."
                )
            )
        runtime.logger.error(
            f"This CLI ({mascope_release.DISTRIBUTION} {cli or '(unversioned)'}) "
            f"deploys {own} only: the compose file and config layers it writes "
            f"into the runtime home are that release's. To deploy {target}, {how}"
        )
        raise typer.Exit(exit_code)
    try:
        refreshed = refresh_config_files(Path(mascope_path), cli or own)
    except OSError as e:
        runtime.logger.error(
            f"Could not bring the config layers and compose files in "
            f"'{mascope_path}' to {own}'s ({e}). Not deploying {own} on the "
            "previous release's files; fix the cause and run it again."
        )
        raise typer.Exit(exit_code)
    if refreshed is None:
        return
    # The prod callback loaded the previous release's layers; what is deployed
    # next has to see the ones just written.
    runtime.reload_config()
    kept = (
        f" The copies they replaced are in {refreshed.replaced_dir}; settings "
        "belong in the env overlay (.runtime/env/<env>/prod.mascope.toml), "
        "which no refresh touches."
        if refreshed.replaced_dir
        else ""
    )
    runtime.logger.warning(
        f"Brought {', '.join(refreshed.written)} in '{mascope_path}' to "
        f"{own}'s copies.{kept}"
    )


def _refuse_release_without_ready(target: str) -> None:
    """
    On a checkout, refuse a release its compose file cannot start.

    A checkout starts the images of ``target`` under the compose file of the
    commit it is on, and moves to ``target`` only once the update succeeded.
    So a release older than ``_OLDEST_READY_RELEASE`` needs its own tag checked
    out first, and is let through once it is. A wheel install is left alone:
    it deploys only its own release (`_deploy_own_release`).

    :param target: The image tag about to be deployed. One that names no
        release (``latest``, a local build) cannot be ordered, and passes.
    :raises typer.Exit: ``target`` is too old for the checkout's compose file.
    """
    if not is_release_tag(target) or release_sort_key(target) >= release_sort_key(
        _OLDEST_READY_RELEASE
    ):
        return
    mascope_path = os.environ["MASCOPE_PATH"]
    if _is_wheel_install(mascope_path):
        return
    if target in runtime.tags_at_head(cwd=mascope_path):
        return
    runtime.logger.error(
        f"{target} is older than {_OLDEST_READY_RELEASE}, so its backend would "
        "never read healthy under this checkout's compose file, which asks it "
        "for GET /ready. Nothing was pulled, and the running stack is left as "
        f"it was. To deploy {target}, check its tag out and reinstall the CLI "
        "from it first, then update to it by name:\n\n"
        f'    cd "{mascope_path}" && git fetch --tags && git checkout {target}\n'
        f"    {cli_drift.reinstall_command(mascope_path)}\n"
        # By name: a MASCOPE_VERSION pin outranks the checked-out tag.
        f"    mascope prod update --version {target}\n"
    )
    raise typer.Exit(1)


def _deploy_version() -> str:
    """
    Resolve the image tag for pulling/running published production images.

    Published prod images exist only for master (``latest``) and release tags
    (``vX.Y.Z``, including a pre-release such as ``v2.0.0-rc.1``) - never for
    the branch-derived dev build id - so this ignores the checked-out branch
    entirely: an explicit ``MASCOPE_VERSION`` pin wins; otherwise a release tag
    at HEAD selects that release; otherwise, off a checkout (a wheel install),
    the release the CLI was cut with (`mascope_cli.release`); otherwise
    ``latest`` (the rolling master build).

    :return: The image tag to deploy.
    :rtype: str
    """
    if os.environ.get("_MASCOPE_VERSION_PINNED") == "1":
        return os.environ["MASCOPE_VERSION"]
    # Resolve git in MASCOPE_PATH - the deployment checkout - rather than the
    # process's working directory, which is not the checkout when the CLI is
    # invoked from elsewhere (systemd starts units in "/"). Off the checkout
    # git resolves nothing, and the fallback below would quietly swap the
    # pinned release for `latest` on every boot.
    #
    # Git only, not resolve_version: the CLI's own package version is a
    # calver (e.g. v2026.7.7) in a different series from the app's release
    # image tags (vX.Y.Z), so it must never be used as a deploy tag. A
    # pip-installed CLI without a pin deploys the release it was cut with,
    # which is a release tag (`mascope_cli.release.RELEASE`), not its calver.
    mascope_path = os.environ.get("MASCOPE_PATH")
    version = runtime.parse_version(cwd=mascope_path)
    if is_release_tag(version):
        return version
    # Falling back to `latest` is the only safe published tag, but it silently
    # changes release channel - and a `latest` build can carry migrations the
    # intended release has not seen - so every way of arriving here says so.
    # `parse_version` reports a build identifier both when HEAD carries no tag
    # and when it carries one that is not a release, so the tags themselves
    # have to be re-read to tell those apart.
    if version == "unknown-version":
        # Git resolved nothing at all (no checkout, or a directory that is not
        # a repository): a wheel install, which deploys the release its CLI
        # was cut with, since the compose file and config layers it wrote are
        # that release's. Not the deployed-release record: that says what
        # ran last, and after a CLI upgrade the next `up` is the update.
        if _is_wheel_install(mascope_path, version=version):
            return mascope_release.RELEASE
        runtime.logger.warning(
            f"No git checkout found at '{mascope_path}', but the CLI's source "
            "is there - cannot tell which release this deployment runs, "
            "falling back to the rolling 'latest' image tag. Check that git "
            "can read the checkout, or pin the release with "
            "MASCOPE_VERSION=vX.Y.Z."
        )
        return "latest"
    # A tag that looks like a release but is not one this codebase recognizes
    # (a typo, a suffix outside alpha/beta/rc, a scheme from another project).
    # The images the operator expects may well exist - the release pipeline
    # tags them from the release tag verbatim - so a checkout that was moved
    # deliberately must not be read as an ordinary branch checkout.
    refused = [
        tag for tag in runtime.tags_at_head(cwd=mascope_path) if tag.startswith("v")
    ]
    if refused:
        runtime.logger.warning(
            f"The checkout at '{mascope_path}' is at "
            f"{', '.join(refused)}, which is not a release tag - falling back "
            "to the rolling 'latest' image tag. A release tag is vX.Y.Z, "
            "optionally with an -alpha.N/-beta.N/-rc.N suffix. To deploy this "
            "image tag anyway, pin it with MASCOPE_VERSION."
        )
    return "latest"


def _record_deployed(target: str, mascope_path: Optional[str]) -> None:
    """
    Record the release a wheel deployment just came up healthy on.

    A checkout install keeps the release itself: the checkout moves to its
    tag (`_align_checkout`), and the next boot or `prod up` reads it from
    there. A wheel install deploys the release its CLI was cut with
    (`_deploy_version`), and this records what last ran: after a CLI
    upgrade, the release before it until a detached `prod up` or an update
    deploys the new CLI's. Only a release tag is recorded: the CLI's own is
    the only one a wheel install deploys.

    Best-effort, as `_align_checkout` is: the stack already runs ``target``,
    so a record that cannot be written is a warning, never a failed deploy.

    :param target: The image tag just deployed.
    :param mascope_path: The runtime home, or None when unset.
    """
    if not mascope_path:
        return
    if runtime.parse_version(cwd=mascope_path) != "unknown-version":
        return  # a checkout: _align_checkout keeps the release
    if not is_release_tag(target):
        return
    try:
        try:
            recorded = deployed_release.load(mascope_path)
        except deployed_release.DeployedReleaseError:
            recorded = None  # unreadable: overwrite it
        if recorded == target:
            return  # a boot redeploying the recorded release
        deployed_release.save(mascope_path, target)
        runtime.logger.info(
            f"Recorded {target} as the deployed release in "
            f"{deployed_release.path(mascope_path)}."
        )
    except OSError as e:
        runtime.logger.warning(
            f"The stack runs {target} but the deployed-release record "
            f"{deployed_release.path(mascope_path)} could not be updated ({e}); "
            "it names the release that ran before. The next 'mascope prod up' "
            f"still deploys {target}, the release this CLI was cut with."
        )


def _align_checkout(target: str, mascope_path: Optional[str]) -> None:
    """
    Move the deployment checkout to the release tag that is now running.

    A boot redeploys whatever the checkout selects (the systemd unit runs
    from it), so after an update the checkout must name the running release -
    left behind, a reboot before the next update quietly redeploys the
    previous one, and `mascope prod doctor` reports the gap as DRIFT the
    whole time.

    Best-effort by design: only a clean checkout is moved (`git checkout`
    without force, so local modifications are never discarded), a tag the
    checkout has not fetched yet is fetched from `origin` first, and any
    failure downgrades to a warning naming the manual step - the stack is
    already healthy on the new release, and alignment must not turn that
    success into an error.

    :param target: The image tag just deployed. Only a release tag
        (``vX.Y.Z``, or a pre-release of it) aligns; ``latest`` tracks master
        and has no tag.
    :param mascope_path: The deployment checkout, or None when unset.
    """
    if not mascope_path or not is_release_tag(target):
        return

    def git(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", "-C", mascope_path, *args],
            capture_output=True,
            text=True,
            timeout=120,
        )

    try:
        head = git("rev-parse", "HEAD")
        if head.returncode != 0:
            return  # not a git checkout - nothing to align
        tag = git("rev-parse", "--verify", f"refs/tags/{target}^{{commit}}")
        if tag.returncode != 0:
            # Routine under --auto: it learns of new releases from the GitHub
            # releases API, so the tag is often newer than the last fetch.
            fetch = git("fetch", "--quiet", "--no-tags", "origin", "tag", target)
            if fetch.returncode != 0:
                raise RuntimeError(fetch.stderr.strip() or "git fetch failed")
            tag = git("rev-parse", "--verify", f"refs/tags/{target}^{{commit}}")
            if tag.returncode != 0:
                raise RuntimeError(f"tag '{target}' not found after fetching")
        if head.stdout.strip() == tag.stdout.strip():
            return  # the checkout already names the running release
        checkout = git("checkout", "--quiet", target)
        if checkout.returncode != 0:
            raise RuntimeError(checkout.stderr.strip() or "git checkout failed")
        runtime.logger.info(f"Moved the deployment checkout to {target}.")
    except Exception as e:
        runtime.logger.warning(
            f"The stack runs {target} but the deployment checkout could not "
            f"be moved to it ({e}). Until it is, a reboot redeploys the "
            f"previous release and doctor reports DRIFT - run "
            f"'git checkout {target}' in {mascope_path} to align."
        )


def _settle_pending(target: str, mascope_path: Optional[str]) -> None:
    """
    Drop the recorded pending update once a manual update deployed it.

    The record is a migration update waiting for its window, or a release
    (fast or migration) held after its unattended apply failed. `--auto`
    clears it when it applies the update itself. A release deployed by hand
    (`prod update`, `--version`) has to clear it here, or `mascope prod doctor`
    keeps reporting an update that has already run until the next timer tick
    classifies the stack as up to date.

    Only a release at or past the pending one settles it: rolling back to an
    older release leaves that update outstanding. ``latest`` names no release
    to order against, so it leaves the record for `--auto`, whose preflight
    compares what actually runs.

    :param target: The image tag just deployed.
    :param mascope_path: The deployment checkout, or None when unset.
    """
    if not mascope_path or not is_release_tag(target):
        return
    pending = auto_update.load_pending(mascope_path)
    if pending is None or not is_release_tag(pending.version):
        return
    if release_sort_key(target) < release_sort_key(pending.version):
        return
    auto_update.clear_pending(mascope_path)
    message = (
        f"Pending {pending.kind} update {pending.version} settled: {target} was "
        "deployed by hand."
    )
    runtime.logger.info(message)
    auto_update.record_status(mascope_path, message)


def _compose_env(building: bool = False) -> dict[str, str]:
    """
    Build the environment variable dict injected into every docker compose call.

    Resolves all runtime config, container names, and build arguments required
    by the production compose file. Must be called after `runtime.reload_config()`
    so that prod-mode config is active.

    :return: Mapping of environment variable names to their resolved values.
    :rtype: dict[str, str]
    """
    db_cfg = runtime.full_config.backend.database
    backend_cfg = runtime.full_config.backend
    file_converter_cfg = runtime.full_config.file_converter
    frontend_cfg = runtime.full_config.frontend
    redis_cfg = runtime.full_config.backend.redis

    db_name = db_cfg.get_postgres_database_name(env_name=runtime.env.name)

    # Instantiated with log=False to avoid duplicate log configuration.
    # mode=_MODE passed explicitly so this temporary instance uses prod config
    # without touching state.json.
    frontend_runtime = Runtime("frontend", mode=_MODE, log=False)
    mascope_runtime = frontend_runtime.module.to_json()

    if platform.system() != "Windows":
        # On Unix, inherit OS timezone
        timezone = "/".join(time.tzname)
    else:
        # Windows uses a different timezone system than Linux/macOS; converting
        # from the Windows format proved difficult, and the app is deployed on
        # Linux anyway, so Etc/UTC is a safe default.
        timezone = "Etc/UTC"

    return dict(
        MASCOPE_ENV=runtime.env.name,
        MASCOPE_PATH=os.environ["MASCOPE_PATH"],
        MASCOPE_RUNTIME=mascope_runtime,
        MASCOPE_FILESTORE=runtime.meta.filestore,
        MASCOPE_TIMEZONE=timezone,
        # Selects which image tag to pull/build (the compose `image:` field).
        # When building, use the current HEAD's version (branch-derived or
        # pinned) so the local build is tagged and displayed accordingly; when
        # pulling/running, use the deploy version (pin, release tag, or `latest`)
        # so a stray branch checkout never asks for an unpublished image tag.
        MASCOPE_VERSION=(
            os.environ["MASCOPE_VERSION"] if building else _deploy_version()
        ),
        # Forwarded explicitly so compose variable interpolation is always
        # satisfied — empty string when --log-level was not passed, which
        # compose treats as "no override" for the container environment.
        MASCOPE_LOGLEVEL=os.environ.get("MASCOPE_LOGLEVEL", ""),
        # --- Db settings ---
        MASCOPE_DB_NAME=db_name,
        MASCOPE_DB_USER=db_cfg.user,
        MASCOPE_DB_CONTAINER_NAME=db_cfg.get_postgres_container_name(mode=_MODE),
        MASCOPE_DB_SHM_SIZE=db_cfg.shm_size,
        MASCOPE_DB_MAX_CONNECTIONS=str(db_cfg.max_connections),
        MASCOPE_DB_SHARED_BUFFERS=db_cfg.shared_buffers,
        MASCOPE_DB_EFFECTIVE_CACHE_SIZE=db_cfg.effective_cache_size,
        MASCOPE_DB_WORK_MEM=db_cfg.work_mem,
        MASCOPE_DB_MAINTENANCE_WORK_MEM=db_cfg.maintenance_work_mem,
        MASCOPE_DB_AUTOVACUUM_WORK_MEM=db_cfg.autovacuum_work_mem,
        MASCOPE_DB_WAL_BUFFERS=db_cfg.wal_buffers,
        MASCOPE_DB_MIN_WAL_SIZE=db_cfg.min_wal_size,
        MASCOPE_DB_MAX_WAL_SIZE=db_cfg.max_wal_size,
        MASCOPE_DB_CHECKPOINT_COMPLETION_TARGET=str(
            db_cfg.checkpoint_completion_target
        ),
        MASCOPE_DB_WAL_COMPRESSION=db_cfg.wal_compression,
        MASCOPE_DB_EFFECTIVE_IO_CONCURRENCY=str(db_cfg.effective_io_concurrency),
        MASCOPE_DB_RANDOM_PAGE_COST=str(db_cfg.random_page_cost),
        MASCOPE_DB_DEFAULT_STATISTICS_TARGET=str(db_cfg.default_statistics_target),
        MASCOPE_DB_JIT=db_cfg.jit,
        MASCOPE_DB_AUTOVACUUM_MAX_WORKERS=str(db_cfg.autovacuum_max_workers),
        # pg_dump --compress for the db_init pre-migration dump
        MASCOPE_DUMP_COMPRESSION=db_cfg.dump_compression,
        # --- Container names ---
        MASCOPE_REDIS_CONTAINER_NAME=redis_cfg.get_redis_container_name(mode=_MODE),
        MASCOPE_BACKEND_CONTAINER_NAME=backend_cfg.get_backend_container_name(
            mode=_MODE
        ),
        MASCOPE_FILE_CONVERTER_CONTAINER_NAME=file_converter_cfg.get_file_converter_container_name(
            mode=_MODE
        ),
        MASCOPE_FRONTEND_CONTAINER_NAME=frontend_cfg.get_frontend_container_name(
            mode=_MODE
        ),
    )


class SecretsMissing(typer.Exit):
    """
    An "up" refused before compose ran: a declared secret file is missing.

    Exits 1. Its message is the refusal `_ensure_secrets` returned, which
    `_apply_update` records as the unattended run's status.
    """

    def __init__(self, message: str) -> None:
        super().__init__(1)
        self.message = message

    def __str__(self) -> str:
        return self.message


def _run_compose(args: list[str], building: bool = False) -> None:
    """
    Invoke `docker compose` against the production compose file.

    Builds the full environment variable dict and delegates to `lib.run`.
    Mode override and config reload are handled in the callback — by the
    time any command calls this, config is already prod-scoped.

    :param args: docker compose subcommand and arguments,
                 e.g. `["up", "--detach"]` or `["logs", "--follow", "backend"]`.
    :type args: list[str]
    :param building: Whether this invocation builds images (vs. pulling/running).
                     Selects the current HEAD's version instead of the deploy
                     version for the compose `image:` tag.
    :type building: bool
    :raises typer.Exit: With docker compose's exit code when it fails, so
                        callers (CI in particular) can rely on the CLI's exit
                        status instead of scraping logs.
    :raises SecretsMissing: Before compose runs, when an "up" would miss a
                        declared secret file.
    """
    # Any compose "up" needs its declared secret files present first: compose
    # checks a service's secrets only as it creates that service's container,
    # by when it has replaced the services ahead of it, Postgres and Redis
    # included. Centralised here so the unattended update path - which calls
    # compose directly rather than through the `up` command - cannot skip it.
    env_vars = _compose_env(building)
    if args and args[0] == "up":
        refusal = _ensure_secrets(env_vars)
        if refusal is not None:
            runtime.logger.error(refusal)
            raise SecretsMissing(refusal)

    command = f"docker compose --file '{_compose_path()}' {' '.join(args)}"

    runtime.logger.info(
        f"Database: {env_vars['MASCOPE_DB_NAME']}."
        f" Timezone: {env_vars['MASCOPE_TIMEZONE']}."
        f" Command: {command}"
    )

    result = lib.run(command=command, env_vars=env_vars)
    if result.returncode != 0:
        runtime.logger.error(
            f"docker compose exited with code {result.returncode} (command: {command})"
        )
        raise typer.Exit(result.returncode)


def _abort_if_low_disk(*, auto: bool) -> None:
    """
    Refuse to pull update images when the docker image store is low on space.

    A pull that fills the disk can wedge Postgres and take the whole stack down,
    so stop before touching anything. Under ``--auto`` the shortfall is written
    to the updater's status log (its audit trail, surfaced by the same tooling
    an operator already watches) and exits ``AUTO_ERROR``; interactively it
    exits 1. Never returns when disk is low - it raises ``typer.Exit``.
    """
    message = auto_update.disk_precheck()
    if message is None:
        return
    runtime.logger.error(message)
    if auto:
        auto_update.record_status(
            os.environ["MASCOPE_PATH"], f"Update aborted (low disk): {message}"
        )
        raise typer.Exit(auto_update.AUTO_ERROR)
    raise typer.Exit(1)


def _wait_for_stack() -> tuple[list[str], Optional[str]]:
    """
    Wait for the backend, then the frontend, to report healthy after an "up".

    The backend alone says nothing about the site: the frontend's entrypoint
    refuses some per-host settings, and a frontend that restarts in a loop
    leaves nothing answering while the backend is healthy.

    A frontend container without a healthcheck is passed over with a warning.
    The release is started on the compose file the deployment has, which on a
    checkout that has not moved yet can be from before the frontend had one.

    :return: The services that reported healthy, and the one that did not
        (None when the stack is up).
    """
    # Read here, after any refresh of the config files, which may have renamed
    # the containers.
    config = runtime.full_config
    services = {
        "backend": config.backend.get_backend_container_name(mode=_MODE),
        "frontend": config.frontend.get_frontend_container_name(mode=_MODE),
    }
    healthy: list[str] = []
    for service, container in services.items():
        if service == "frontend" and auto_update.lacks_healthcheck(container):
            runtime.logger.warning(
                f"'{container}' has no healthcheck: the compose file in use is "
                "from a release before the frontend had one. Not waiting for "
                "it; check that the site answers."
            )
            continue
        runtime.logger.info(
            f"Waiting for the {service} to report healthy "
            f"(up to {auto_update.HEALTHY_TIMEOUT_S // 60} minutes)"
        )
        if not auto_update.wait_healthy(container):
            return healthy, service
        healthy.append(service)
    return healthy, None


def _prune_images() -> None:
    """
    Remove unused images after a successful deploy.

    An update pulls new backend/frontend images and leaves the previous
    release's images behind - still tagged, no longer referenced by any
    container - so over many (especially unattended) updates they silently
    accumulate gigabytes. ``docker image prune -af`` drops every image no
    existing container references; the running stack's images are referenced and
    kept, and a rollback re-pulls (the documented flow already does, guarded by
    the disk precheck). Best-effort: a prune failure must never fail an
    otherwise healthy update, so it is logged and swallowed.
    """
    try:
        result = subprocess.run(
            ["docker", "image", "prune", "-a", "-f"],
            capture_output=True,
            text=True,
            check=False,
            timeout=300,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        runtime.logger.warning(f"Skipped image prune (non-fatal): {exc}")
        return
    if result.returncode != 0:
        runtime.logger.warning(
            "Skipped image prune (non-fatal): "
            f"{result.stderr.strip() or 'docker image prune failed'}"
        )
        return
    # docker prints a trailing 'Total reclaimed space: <n>' summary line.
    summary = next(
        (
            line.strip()
            for line in reversed(result.stdout.splitlines())
            if "reclaimed" in line.lower()
        ),
        "",
    )
    runtime.logger.success(f"Pruned unused images. {summary}".rstrip())


def _warn_if_cli_stale(*, auto: bool) -> None:
    """
    Warn (never fix) when the running CLI has drifted behind the checkout.

    ``prod update`` refreshes the images but not the ``mascope`` tool itself, so
    after the operator moves the checkout forward the running CLI keeps executing
    the code it was last installed from - hiding new commands and fixes until the
    tool is reinstalled. This surfaces that with the exact reinstall command
    rather than replacing the binary in place: the update may be running *from*
    the stale tool, and ``uv tool install --force --reinstall`` rebuilds native
    extensions (minutes) and overwrites the files backing the running process, so
    a self-reinstall mid-run is risky - worse under ``--auto`` (unattended,
    systemd oneshot), where a failed reinstall could break the tool the update
    timer itself depends on. The operator runs the command when ready.

    Under ``--auto`` the warning is also written to the updater's status log (the
    audit trail an operator already watches). Best-effort: any failure while
    checking must never fail an otherwise-healthy update, so it is swallowed.
    """
    try:
        result = cli_drift.detect(os.environ["MASCOPE_PATH"])
    except OSError as exc:
        runtime.logger.warning(f"Skipped CLI staleness check (non-fatal): {exc}")
        return
    if result is None or not result.drifted:
        return

    message = (
        "The installed 'mascope' CLI is OLDER than this checkout - 'prod update' "
        "refreshed the images but not the CLI itself. New CLI commands and fixes "
        "in the checkout take effect only after you reinstall the tool:\n\n"
        f"    {result.reinstall}\n"
    )
    runtime.logger.warning(message)
    if auto:
        auto_update.record_status(
            os.environ["MASCOPE_PATH"],
            "Installed CLI is stale after update - reinstall the tool: "
            f"{result.reinstall}",
        )


# The compose file's top-level block that says how the CLI makes each secret
# file it declares when the file is missing (see docker-compose.yaml), and the
# kinds it names. Read from the compose file in use, so a CLI older than that
# file still makes a secret a newer release added.
SECRETS_BLOCK = "x-mascope-secrets"
SECRET_KINDS = ("generate", "placeholder", "private_placeholder")


@dataclass(frozen=True)
class DeclaredSecret:
    """A file-backed secret a service of the compose file in use mounts."""

    # The secret's name in the compose file.
    name: str
    # Its source file, resolved against the compose file's directory.
    path: Path
    # How the compose file's SECRETS_BLOCK says to make it; None when it names
    # it under no kind.
    kind: Optional[str]


def _compose_config(env_vars: dict[str, str]) -> Optional[dict]:
    """
    The compose file in use as ``docker compose config`` resolves it.

    Read with the environment the stack is started with, so it names the
    services and secrets an "up" would create. Best-effort: None, with a
    warning, when compose cannot read it, and the caller then makes only the
    secrets this CLI knows of, as before the compose file said how.

    :param env_vars: The compose environment (`_compose_env`).
    """
    command = ["docker", "compose", "--file", _compose_path(), "config"]
    command += ["--format", "json"]
    try:
        result = subprocess.run(
            command,
            env={**os.environ, **env_vars},
            cwd=runtime.path(),
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        runtime.logger.warning(
            f"Could not read the compose file's secrets (non-fatal): {exc}"
        )
        return None
    if result.returncode != 0:
        runtime.logger.warning(
            "Could not read the compose file's secrets (non-fatal): "
            f"{result.stderr.strip() or 'docker compose config failed'}"
        )
        return None
    try:
        config = json.loads(result.stdout)
    except ValueError as exc:
        config = exc
    if not isinstance(config, dict):
        runtime.logger.warning(
            "Could not read the compose file's secrets (non-fatal): not a "
            f"compose configuration ({config})"
        )
        return None
    return config


def declared_secrets(config: dict, home: Path) -> list[DeclaredSecret]:
    """
    The file-backed secrets the services of ``config`` mount, in name order.

    A secret no service mounts is left out: compose never looks for its file.
    So is one with no ``file`` (an ``environment`` or ``external`` secret).

    :param config: The compose file as `_compose_config` reads it.
    :param home: The compose file's directory, which a relative ``file``
        names a path in.
    """
    used = set()
    for service in (config.get("services") or {}).values():
        for entry in (service or {}).get("secrets") or ():
            used.add(entry.get("source") if isinstance(entry, dict) else entry)
    block = config.get(SECRETS_BLOCK)
    kinds: dict[str, Optional[str]] = {}
    if isinstance(block, dict):
        for kind in SECRET_KINDS:
            for name in block.get(kind) or ():
                # A name under two kinds says neither: make it under none.
                kinds[name] = None if name in kinds else kind
    declared = []
    for name, spec in sorted((config.get("secrets") or {}).items()):
        if name not in used or not isinstance(spec, dict) or not spec.get("file"):
            continue
        path = Path(spec["file"])
        if not path.is_absolute():
            path = home / path
        declared.append(DeclaredSecret(name, path, kinds.get(name)))
    return declared


def _make_declared_secret(secret: DeclaredSecret, secrets_dir: Path) -> bool:
    """
    Make the missing file of ``secret`` as the compose file says, if it may.

    Only a file directly under ``secrets_dir``, and never one of the
    long-standing secrets (`GENERATED_SECRETS` that are not
    `AUTO_PROVISIONED_SECRETS`), whatever the compose file says: a fresh one
    would not match the database or the sessions it has to.

    :return: Whether the file was made.
    """
    from mascope_cli.cmd.init import (
        AUTO_PROVISIONED_SECRETS,
        GENERATED_SECRETS,
        create_placeholder,
        create_secret,
    )

    long_standing = set(GENERATED_SECRETS) - set(AUTO_PROVISIONED_SECRETS)
    if (
        secret.kind is None
        or secret.path.parent.resolve() != secrets_dir.resolve()
        or secret.path.name in long_standing
    ):
        return False
    if secret.kind == "generate":
        create_secret(secret.path)
        runtime.logger.warning(
            f"Created missing secret {secret.path}, as the compose file says"
        )
    else:
        create_placeholder(secret.path, private=secret.kind == "private_placeholder")
        runtime.logger.info(
            f"Created an empty placeholder for {secret.path}, as the compose file says"
        )
    return True


def _missing_secrets_message(missing: list[DeclaredSecret]) -> str:
    """The refusal for the declared secret files ``missing``, naming the fix."""
    files = ", ".join(f"{secret.name} ({secret.path})" for secret in missing)
    message = (
        f"Not starting the stack: the compose file {_compose_path()} declares "
        f"secret files that are missing: {files}. No container has been "
        "touched. Restore each from the deployment's copy of its secrets, or "
        "supply it (the TLS pair, see docs/maintaining.md). A missing "
        "postgres_password, jwt_secret_key or server_owner_secret_key has to "
        "be the one in use: a fresh value would not match the database or the "
        "sessions. A secret this CLI does not know may mean it is older than "
        "the compose file."
    )
    try:
        drift = cli_drift.detect(os.environ["MASCOPE_PATH"])
    except (OSError, KeyError):
        drift = None
    if drift is not None and drift.drifted and drift.reinstall:
        message += f" The installed CLI is older than the checkout: {drift.reinstall}"
    return message


def _ensure_env_data_dirs(home: Path, env: str, filestore: Path) -> None:
    """
    Make the env's data directories (`ENV_DATA_DIRS`) the stack mounts when
    they are missing, as the invoking user at the umask, before compose is
    asked to start: Docker would create a missing mount source owned by root,
    where the backend image cannot write. This covers an env made by a CLI
    older than `mascope env create` making them, or by hand.

    The logs always live in the env's directory. The filestore is made only
    when it is the env's own (`filestore_is_the_envs`): one on a path of its
    own is left to the operator, as it may be a volume not mounted yet, and
    the check that follows names it as missing.
    """
    from mascope_cli.cmd.init import ENV_DATA_DIRS, filestore_is_the_envs

    env_dir = home / ".runtime" / "env" / env
    own_store = filestore_is_the_envs(home, env, filestore)
    for name in ENV_DATA_DIRS:
        if name == "filestore":
            if not own_store:
                continue
            target = filestore
        else:
            target = env_dir / name
        if target.exists():
            continue
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            runtime.logger.warning(f"Could not create {target}: {exc}")
            continue
        runtime.logger.info(f"Created the env's missing {name} directory: {target}")


def _ensure_secrets(env_vars: dict[str, str]) -> Optional[str]:
    """
    Create the auto-provisionable secret files the compose file expects but the
    home does not have, before compose is asked to start, and refuse the start
    when a declared one is still missing.

    Compose refuses to start when a declared secret's source file is missing, so
    a deployment that predates a newly added secret would fail on an ordinary
    update. It checks that file only as it creates the container that mounts
    it, by when it has replaced the services ahead of it: Postgres and Redis,
    left created and stopped. So every file the services of the compose file
    in use mount is checked here first, and the stack is not started while one
    is missing.

    The files are made from two lists: this CLI's own, and the compose file's
    `SECRETS_BLOCK`, which a CLI older than the compose file also reads (see
    `_make_declared_secret`). Of this CLI's own, only
    ``AUTO_PROVISIONED_SECRETS`` are generated - those introduced
    after a deployment's initial setup, whose absence means "this release added
    a secret". The critical long-standing secrets are left alone: a missing
    postgres_password or jwt_secret_key is an error to surface, not to replace
    with a fresh value that would break against the existing database or end
    every session. ``PLACEHOLDER_SECRETS``, which the operator supplies, are
    created empty, which their features read as "not set up". Existing files
    are never touched, so this can never rotate a key out from under a running
    deployment. A new auto-provisioned secret is mode 0600, as `mascope init`
    writes them (see `create_secret`); so is a placeholder the operator later
    writes a secret into, and the others are left at the umask (see
    `create_placeholder`). The env's missing data directories are made first
    (`_ensure_env_data_dirs`), so that Docker never creates them as root. Last,
    it warns, without refusing to start, when the
    image could not read the secrets or write to the directories it writes to
    (see `secrets_unreadable_by_image` and `dirs_unwritable_by_image`).

    :param env_vars: The compose environment (`_compose_env`), with which the
        compose file in use is read.
    :return: The refusal to log when a declared secret file is still missing,
        naming each; None when the stack may start. When compose cannot read
        its file, only this CLI's own list is made and None is returned:
        compose names a missing file itself then.
    """
    from mascope_cli.cmd.init import (
        AUTO_PROVISIONED_SECRETS,
        PLACEHOLDER_SECRETS,
        create_placeholder,
        create_secret,
        dirs_unwritable_by_image,
        image_owner_warning,
        secrets_unreadable_by_image,
    )

    secrets_dir = Path(runtime.path(".runtime", "secrets"))
    secrets_dir.mkdir(parents=True, exist_ok=True)
    home = Path(runtime.path())
    filestore = Path(runtime.meta.filestore)
    _ensure_env_data_dirs(home, runtime.env.name, filestore)
    for name in AUTO_PROVISIONED_SECRETS:
        target = secrets_dir / name
        if target.exists():
            continue
        create_secret(target)
        runtime.logger.warning(f"Created missing secret: {target}")
    for name in PLACEHOLDER_SECRETS:
        target = secrets_dir / name
        if target.exists():
            continue
        create_placeholder(target)
        runtime.logger.info(f"Created an empty placeholder for {target}")
    missing = []
    config = _compose_config(env_vars)
    if config is not None:
        for secret in declared_secrets(config, Path(_compose_path()).parent):
            if secret.path.exists() or _make_declared_secret(secret, secrets_dir):
                continue
            missing.append(secret)
    unreadable = secrets_unreadable_by_image(secrets_dir)
    unwritable = dirs_unwritable_by_image(home, runtime.env.name, filestore)
    if unreadable or unwritable:
        runtime.logger.warning(image_owner_warning(secrets_dir, unreadable, unwritable))
    return _missing_secrets_message(missing) if missing else None


# --- Commands ---


@prod_app.command()
def up(
    rebuild: Annotated[
        bool,
        typer.Option("--build", help="Build images before starting containers."),
    ] = False,
    detach: Annotated[
        bool,
        typer.Option("--detach", "-d", help="Stream container logs after starting."),
    ] = False,
) -> None:
    """
    Start production containers.

    Streams logs to terminal by default (foreground). Pass --detach to run
    in the background and return the terminal immediately.

    \b
    Examples:
        mascope prod up
        mascope prod up --build
        mascope prod up --detach
        mascope prod up --build --detach
    """
    # Check database bind-mount dirs before starting containers. Missing secret
    # files are provisioned, or the start refused, by _run_compose on any "up"
    # (including the unattended update path), so no explicit call is needed here.
    target = None if rebuild else _deploy_version()
    if target is not None:
        # A wheel install deploys its CLI's release alone, on that release's
        # files: the first `up` after a CLI upgrade is the update.
        _deploy_own_release(target)
    check_data_dirs(_MODE)
    args = ["up"]
    if rebuild:
        args.append("--build")
    if detach:
        args.append("--detach")
    # --build compiles the current HEAD (branch-derived version); a plain `up`
    # runs the deploy version (pin, release tag, the CLI's release, or latest).
    _run_compose(args, building=rebuild)
    # A detached `up` returns once compose has started the stack, which the
    # prod compose file does only after a healthy backend, so the release it
    # deployed is recorded as what ran on a wheel install: the CLI's own,
    # pinned or not (any other was refused above). Not a foreground `up`: it
    # returns when the stack has stopped again, and not a --build, whose
    # images are a local build rather than a release.
    if detach and target is not None and is_release_tag(target):
        _record_deployed(target, os.environ.get("MASCOPE_PATH"))


@prod_app.command()
def down() -> None:
    """
    Stop and remove production containers.

    Runs `docker compose down`. Does not remove volumes or images.

    \b
    Examples:
        mascope prod down
    """
    _run_compose(["down"])


@prod_app.command()
def ps() -> None:
    """
    Show production container status.

    Runs `docker compose ps`.

    \b
    Examples:
        mascope prod ps
    """
    _run_compose(["ps"])


@prod_app.command()
def build() -> None:
    """
    Build production container images.

    Runs `docker compose build`. Use `mascope prod up --build` to build
    and start in one step.

    \b
    Examples:
        mascope prod build
    """
    _run_compose(["build"], building=True)


@prod_app.command()
def manifest(
    version: Annotated[
        Optional[str],
        typer.Option(
            "--version",
            help="Version to record in the manifest. Defaults to the resolved "
            "deploy version.",
        ),
    ] = None,
    output: Annotated[
        Optional[Path],
        typer.Option(
            "--output",
            "-o",
            help="Write the manifest JSON to this file instead of stdout.",
        ),
    ] = None,
    image: Annotated[
        Optional[list[str]],
        typer.Option(
            "--image",
            metavar="NAME@sha256:HEX",
            help="A pushed release image and its digest, as docker reports it in "
            "RepoDigests. Give it once per image, the backend and the frontend "
            "both; an update then refuses an image with another digest. Without "
            "it the manifest names no digests and nothing is checked.",
        ),
    ] = None,
) -> None:
    """
    Generate the release manifest for this checkout.

    Records the Alembic head baked into the current source tree so a deployed
    stack can classify a pending update (`mascope prod update --check
    --manifest ...`) without inspecting the release image, and the CLI version
    cut with the release, which a wheel install needs to deploy it (none when
    the checkout's CLI names another release). With --image it also records the
    digest of each pushed image, which an update checks what it pulled against.
    Intended to run at release build time, after the images are pushed; the
    produced JSON is published alongside the release images (e.g. as a GitHub
    Release asset).

    \b
    Examples:
        mascope prod manifest
        mascope prod manifest --version v1.3.0 --output mascope-manifest.json
        mascope prod manifest --image <backend>@sha256:... --image <frontend>@sha256:...
    """
    app_version = version or _deploy_version()
    # The Alembic head is read from the checkout being released - the same
    # source-vs-runtime-home distinction `mascope dev migrate` makes. In a
    # release build and on a deployed server these coincide; from a worktree
    # they do not, and MASCOPE_PATH would stamp the wrong revision.
    try:
        images = release_manifest.parse_image_digests(image or [])
        # An update refuses an image the map leaves out, so half a map would
        # stop every one of them.
        missing = [n for n in (_BACKEND_IMAGE, _FRONTEND_IMAGE) if n not in images]
        if images and missing:
            raise release_manifest.ManifestError(
                f"No digest given for {' and '.join(missing)} - give --image for "
                "every image the stack runs, or for none."
            )
        data = release_manifest.build_manifest(
            app_version, backend_path(), images=images
        )
    except release_manifest.ManifestError as e:
        runtime.logger.error(str(e))
        raise typer.Exit(1)
    if data.get("cli_version") is None:
        runtime.logger.warning(
            f"The manifest names no CLI: this checkout's CLI was cut with "
            f"{mascope_release.RELEASE}, not '{app_version}', so a wheel install "
            "cannot deploy this release."
        )

    text = release_manifest.write_manifest(data, output)
    if output is not None:
        runtime.logger.success(f"Wrote manifest for '{app_version}' to {output}")
    else:
        typer.echo(text)


def _report_plan(plan: preflight.UpdatePlan) -> None:
    """Print a human-readable summary of an update preflight classification."""
    runtime.logger.info(f"Target release:   {plan.target}")
    runtime.logger.info(f"Target revision:  {plan.target_revision}")
    runtime.logger.info(
        f"Current revision: {plan.current_revision or '(none - not yet migrated)'}"
    )
    if plan.classification == "up-to-date":
        runtime.logger.success("Up to date - no update available.")
    elif plan.classification == "fast-update":
        runtime.logger.warning(
            "Fast update available - new images, no database migration "
            "(near-zero downtime)."
        )
    else:  # migration-update
        runtime.logger.warning(
            "Migration update available - a database migration will run on "
            "startup; schedule a maintenance window."
        )


def _release_images(target: str) -> dict[str, str]:
    """The container each of ``target``'s images is started in, by image."""
    backend_cfg = runtime.full_config.backend
    frontend_cfg = runtime.full_config.frontend
    return {
        f"{_BACKEND_IMAGE}:{target}": backend_cfg.get_backend_container_name(
            mode=_MODE
        ),
        f"{_FRONTEND_IMAGE}:{target}": frontend_cfg.get_frontend_container_name(
            mode=_MODE
        ),
    }


def _update_kind(alembic_head: str) -> str:
    """Whether moving the live database to ``alembic_head`` is fast or migrates."""
    db_cfg = runtime.full_config.backend.database
    try:
        applied = preflight.db_current_revision(
            db_cfg.get_postgres_container_name(mode=_MODE),
            db_cfg.user,
            db_cfg.get_postgres_database_name(env_name=runtime.env.name),
        )
    except subprocess.TimeoutExpired:
        # The preflight gives up here; a refusal still has to be recorded, and
        # as the kind that promises the operator less.
        applied = None
    return "fast" if applied == alembic_head else "migration"


def _fetch_manifest(
    repo: str, target: str, mascope_path: str
) -> tuple[Optional[dict], Optional[str]]:
    """
    Download and load the manifest of release ``target``.

    :return: The manifest, or None when the release has none or it cannot be
        read; and, in that last case only, why, also logged as a warning.
    """
    try:
        path = auto_update.download_manifest(
            repo, target, auto_update.update_dir(mascope_path) / "manifests"
        )
        return (release_manifest.load_manifest(path) if path else None), None
    except (auto_update.ManifestUnavailable, OSError) as e:
        unread = f"could not be fetched ({e})"
    except release_manifest.ManifestError as e:
        unread = f"is invalid ({e})"
    runtime.logger.warning(
        f"The release manifest of {target} {unread}; its images are not checked "
        "against the digests it may name."
    )
    return None, unread


def _tagged_images(target: str, manifest: Optional[dict]) -> dict[str, Optional[str]]:
    """
    The image each of ``target``'s local tags names before a pull.

    Empty when the manifest names no digests: nothing is checked then.
    """
    if not (manifest or {}).get("images"):
        return {}
    return {image: preflight._image_id(image) for image in _release_images(target)}


def _refuse_pulled_images(
    target: str,
    manifest: Optional[dict],
    before: Optional[dict[str, Optional[str]]] = None,
) -> Optional[str]:
    """
    Hold the images just pulled for ``target`` against its release manifest.

    A tag can be moved after the release built its images; the digest in the
    manifest cannot follow it. The tag of a refused image is taken off it, so
    that a later `prod up` does not start what the update refused.

    :param manifest: The release's manifest. Without one, or when it names no
        digests, nothing is checked.
    :param before: Given when the pull failed: what `_tagged_images` read ahead
        of it. Only an image whose tag the pull moved is checked then; the
        others never arrived.
    :return: What does not match, or None when nothing is refused.
    """
    digests = (manifest or {}).get("images")
    if not digests:
        return None
    images = _release_images(target)
    if before is not None:
        images = {
            image: container
            for image, container in images.items()
            if preflight._image_id(image) != before[image]
        }
    refused = preflight.refused_images(images, digests)
    if not refused:
        if before is None:
            runtime.logger.info(f"The images of {target} match its release manifest.")
        return None
    for found in refused:
        if not preflight.withdraw_image(found.image, images[found.image]):
            runtime.logger.warning(
                f"Could not take the tag {found.image} off the refused image: "
                "'mascope prod up' would start it."
            )
    return "; ".join(str(found) for found in refused)


def _pull_release(target: str, manifest: Optional[dict]) -> Optional[str]:
    """
    Pull the stack's images and hold ``target``'s against its manifest.

    A pull that fails on one image has already moved the tags of those that
    arrived, so these are checked before the failure is passed on.

    :return: What `_refuse_pulled_images` found.
    :raises typer.Exit: The pull failed, and nothing it fetched is refused.
    """
    before = _tagged_images(target, manifest)
    try:
        _run_compose(["pull"])
    except typer.Exit:
        mismatch = _refuse_pulled_images(target, manifest, before)
        if mismatch is None:
            raise
        return mismatch
    return _refuse_pulled_images(target, manifest)


def _preflight(
    target: str, *, pull: bool, as_json: bool, manifest: Optional[Path] = None
) -> None:
    """
    Classify the pending update to ``target`` and exit with its code.

    Requires the Postgres container to be running, since the applied database
    revision is read from it. When a release ``manifest`` is given, the target
    Alembic head (and version label) come from it rather than from inspecting
    the image. Never returns normally — it always raises ``typer.Exit`` with the
    classification's exit code (or the error code when the update cannot be
    classified).
    """
    if not is_container_running(_MODE):
        runtime.logger.error(
            "Postgres container is not running - start the stack with "
            "'mascope prod up' before checking (the applied database revision "
            "is read from the running container)."
        )
        raise typer.Exit(preflight.ERROR_EXIT_CODE)

    target_head: Optional[str] = None
    data: Optional[dict] = None
    if manifest is not None:
        try:
            data = release_manifest.load_manifest(manifest)
        except release_manifest.ManifestError as e:
            runtime.logger.error(str(e))
            raise typer.Exit(preflight.ERROR_EXIT_CODE)
        target = data["app_version"]
        target_head = data["alembic_head"]

    db_cfg = runtime.full_config.backend.database
    backend_cfg = runtime.full_config.backend
    frontend_cfg = runtime.full_config.frontend

    before = _tagged_images(target, data) if pull else None
    plan: Optional[preflight.UpdatePlan] = None
    pull_failed = False
    try:
        plan = preflight.build_plan(
            target=target,
            backend_image=f"{_BACKEND_IMAGE}:{target}",
            backend_container=backend_cfg.get_backend_container_name(mode=_MODE),
            frontend_image=f"{_FRONTEND_IMAGE}:{target}",
            frontend_container=frontend_cfg.get_frontend_container_name(mode=_MODE),
            pg_container=db_cfg.get_postgres_container_name(mode=_MODE),
            db_user=db_cfg.user,
            db_name=db_cfg.get_postgres_database_name(env_name=runtime.env.name),
            pull=pull,
            target_head=target_head,
        )
    except preflight.PreflightError as e:
        pull_failed = isinstance(e, preflight.PullError)
        runtime.logger.error(str(e))

    # Only what was just pulled: --no-pull may find an image built here.
    mismatch = None
    if pull:
        mismatch = _refuse_pulled_images(target, data, before if pull_failed else None)
    if mismatch is not None:
        runtime.logger.error(f"An update to {target} would be refused: {mismatch}.")
    if plan is None or mismatch is not None:
        raise typer.Exit(preflight.ERROR_EXIT_CODE)

    if as_json:
        typer.echo(json.dumps(plan.to_dict()))
    else:
        _report_plan(plan)
    raise typer.Exit(plan.exit_code)


def _apply_update(
    target: str,
    mascope_path: str,
    *,
    kind: str,
    alembic_head: str,
    install_cli: Optional[str] = None,
    manifest: Optional[dict] = None,
) -> None:
    """
    Apply an update to ``target`` and verify health.

    Pins the deploy to ``target``, restarts the stack, and waits for the
    backend and the frontend to report healthy. For a migration update the
    db_init service takes the pre-migration dump and runs the migration on
    startup. On success clears the pending record and deletes the superseded
    images; on failure it records the failure, which holds the release from
    later runs, alerts and stops with the images kept - it never rolls back
    automatically. Raises ``typer.Exit`` with the appropriate AUTO_* code.

    :param kind: "fast" or "migration" - recorded with a failure, and wording.
    :param alembic_head: The release's Alembic head, recorded with a failure.
    :param install_cli: On a wheel install, the CLI version cut with
        ``target`` when it is not this CLI's release: the update is due, but
        only that CLI can apply it, so the run hands over to it instead.
    :param manifest: The release's manifest, whose digests the pulled images
        have to match.
    """
    if install_cli is not None:
        _hand_over_to_cli(target, install_cli, mascope_path, kind=kind)
    _deploy_own_release(target, exit_code=auto_update.AUTO_ERROR)
    os.environ["MASCOPE_VERSION"] = target
    os.environ["_MASCOPE_VERSION_PINNED"] = "1"

    check_data_dirs(_MODE)
    runtime.logger.info(f"Applying {kind} update to '{target}'")
    # A failed pull leaves the stack as it was: nothing to hold. Its images are
    # checked again, after the preflight's: these are the ones started.
    mismatch = _pull_release(target, manifest)
    if mismatch is not None:
        _refuse_update(
            target,
            mascope_path,
            mismatch,
            kind=kind,
            alembic_head=alembic_head,
            exit_code=auto_update.AUTO_ERROR,
        )
    try:
        _run_compose(["up", "--detach"])
    except SecretsMissing as refused:
        # Refused before compose ran, so the old stack runs whole. Not held:
        # the next window applies the release once the files are there.
        message = f"{kind.capitalize()} update to {target} not applied. {refused}"
        auto_update.record_status(mascope_path, message)
        raise typer.Exit(auto_update.AUTO_ERROR)
    except typer.Exit:
        # The prod compose file starts the backend after db_init and the rest
        # after a healthy backend, so a failed migration or an unhealthy
        # backend usually fails `up` itself. The stack is half on the release.
        _fail_apply(target, mascope_path, kind=kind, alembic_head=alembic_head)

    healthy, unhealthy = _wait_for_stack()
    if unhealthy is None:
        auto_update.clear_pending(mascope_path)
        _prune_images()  # reclaim the superseded release's images
        message = (
            f"{kind.capitalize()} update to {target} applied; "
            f"{' and '.join(healthy)} healthy."
        )
        runtime.logger.success(message)
        auto_update.record_status(mascope_path, message)
        # Keep the checkout naming the release that runs, so a reboot
        # between timer windows redeploys this release, not the previous one;
        # off a checkout, the CLI's release does, and the record says it ran.
        _align_checkout(target, mascope_path)
        _record_deployed(target, mascope_path)
        _run_compose(["ps"])
        # Images moved; the unattended tool cannot safely reinstall itself, so
        # record + log if the CLI now trails the checkout for the operator.
        _warn_if_cli_stale(auto=True)
        raise typer.Exit(auto_update.AUTO_OK)

    _fail_apply(
        target,
        mascope_path,
        kind=kind,
        alembic_head=alembic_head,
        unhealthy=unhealthy,
    )


def _hand_over_to_cli(
    target: str, cli_version: str, mascope_path: str, *, kind: str
) -> NoReturn:
    """
    Stop an unattended run whose update only another CLI can apply.

    Names that CLI in `auto_update.cli_handover_path` and exits
    ``AUTO_INSTALL_CLI``, for the unit to install it and run ``--auto`` again
    as a new process. Reached only once the update is due (in the window, a
    migration's grace or confirm met), so installing the CLI - after which a
    reboot's `prod up` deploys its release - never brings an update forward.
    """
    requirement = f"{mascope_release.DISTRIBUTION}=={cli_version}"
    try:
        auto_update.record_cli_handover(mascope_path, requirement)
    except OSError as e:
        runtime.logger.error(
            f"Could not record the CLI to install in "
            f"{auto_update.cli_handover_path(mascope_path)} ({e})."
        )
        raise typer.Exit(auto_update.AUTO_ERROR)
    message = (
        f"{kind.capitalize()} update to {target} is due, but this CLI deploys "
        f"{mascope_release.RELEASE} only. Install the CLI cut with {target} and "
        f"run 'mascope prod update --auto' again: "
        f"{mascope_release.install_command(cli_version)}"
    )
    runtime.logger.warning(message)
    auto_update.record_status(mascope_path, message)
    raise typer.Exit(auto_update.AUTO_INSTALL_CLI)


def _record_failure(
    target: str, mascope_path: str, *, kind: str, alembic_head: str
) -> None:
    """Record a failed update, or warn that `--auto` will not hold it."""
    try:
        auto_update.record_failure(mascope_path, target, alembic_head, kind)
    except OSError as e:
        runtime.logger.warning(
            f"Could not record the failed update in the updater's state ({e}); "
            f"the next window may apply {target} again - snooze it with "
            "'mascope prod update --snooze <days>'."
        )


def _refuse_update(
    target: str,
    mascope_path: str,
    mismatch: str,
    *,
    kind: str,
    alembic_head: str,
    exit_code: int,
) -> NoReturn:
    """
    Stop an update whose images are not the ones its release built.

    Nothing was started, so the stack runs on as it was. Recorded as a failed
    update is, so that `--auto` holds the release. There is one record, so it is
    left alone where `--auto` would not install ``target`` anyway: a
    pre-release, which it never follows, or a step back from the newer release
    the record is of.

    :param mismatch: What `_refuse_pulled_images` found.
    """
    pending = auto_update.load_pending(mascope_path)
    newer = (
        pending is not None
        and is_release_tag(pending.version)
        and release_sort_key(pending.version) > release_sort_key(target)
    )
    prerelease = is_release_tag(target) and "-" in target
    held = ""
    if not newer and not prerelease:
        _record_failure(target, mascope_path, kind=kind, alembic_head=alembic_head)
        held = f" --auto holds {target} until 'mascope prod update --confirm'."
    message = (
        f"{kind.capitalize()} update to {target} refused: {mismatch}. No "
        "container was recreated. The release's tag may have been moved: find "
        "out why before installing it (docs/maintaining.md, 'An image that is "
        f"not the release's'). If its checkout or CLI was moved to {target} for "
        "this update, go back to the previous release's before a restart: "
        f"'mascope prod up' and a reboot do not check the images.{held}"
    )
    runtime.logger.error(message)
    auto_update.record_status(mascope_path, message)
    raise typer.Exit(exit_code)


def _fail_apply(
    target: str,
    mascope_path: str,
    *,
    kind: str,
    alembic_head: str,
    unhealthy: Optional[str] = None,
) -> NoReturn:
    """
    Record and report an apply of ``target`` that did not leave a healthy stack.

    Holds the release from later unattended runs, alerts and exits
    ``AUTO_ERROR``; it never rolls back automatically.

    :param unhealthy: The service that did not report healthy, named in the
        message; None when compose itself failed.
    """
    # Recorded before anything else: without it the next window applies the
    # same release again and undoes the operator's rollback.
    _record_failure(target, mascope_path, kind=kind, alembic_head=alembic_head)
    culprit = f" ({unhealthy})" if unhealthy else ""
    message = (
        f"{kind.capitalize()} update to {target} applied but the stack did not "
        f"come up healthy{culprit} - manual intervention needed (no automatic "
        "rollback). "
        f"--auto holds {target} until 'mascope prod update --confirm'."
    )
    runtime.logger.error(message)
    auto_update.record_status(mascope_path, message)
    raise typer.Exit(auto_update.AUTO_ERROR)


def _hold_if_failed(
    pending: Optional[auto_update.PendingUpdate],
    target: str,
    mascope_path: str,
    *,
    snoozed_code: int,
    running: bool = False,
) -> None:
    """
    Stop an unattended run on a release whose last apply failed.

    Applying it again would undo the operator's rollback and, for a migration
    update, migrate the restored database again. Only a confirm retries it; a
    newer release is a new record and is tried as usual.

    Exits ``AUTO_ERROR`` so the timer keeps reporting it, or ``snoozed_code``
    while the operator has snoozed it. Returns when nothing is held.

    :param running: The stack still runs ``target``, as the failed apply left
        it: the run says it is held there rather than "not applying it again".
    """
    if pending is None or pending.version != target or not pending.failed_at:
        return
    if pending.snoozed(auto_update._now()):
        message = (
            f"{pending.kind.capitalize()} update {target} failed to apply at "
            f"{pending.failed_at}; held, snoozed until {pending.snooze_until}."
        )
        runtime.logger.info(message)
        auto_update.record_status(mascope_path, message)
        raise typer.Exit(snoozed_code)
    held = (
        "held while this deployment still runs it"
        if running
        else "not applying it again"
    )
    message = (
        f"{pending.kind.capitalize()} update {target} failed to apply at "
        f"{pending.failed_at}; {held}. Retry it with 'mascope prod "
        "update --confirm', or silence this with '--snooze <days>'."
    )
    runtime.logger.error(message)
    auto_update.record_status(mascope_path, message)
    raise typer.Exit(auto_update.AUTO_ERROR)


def _manage_pending(*, confirm: bool, snooze: Optional[int]) -> None:
    """
    Confirm or snooze the recorded pending update, then exit.

    The record is a migration update waiting for its window, or a release
    (fast or migration) held after its unattended apply failed, which a
    confirm retries.

    Never returns normally - always raises ``typer.Exit``.
    """
    mascope_path = os.environ["MASCOPE_PATH"]

    if snooze is not None:
        if snooze <= 0:
            runtime.logger.error("--snooze days must be a positive integer.")
            raise typer.Exit(1)
        pending = auto_update.snooze_pending(mascope_path, snooze)
        if pending is None:
            runtime.logger.warning("No pending update to snooze.")
            raise typer.Exit(0)
        message = (
            f"Snoozed {pending.kind} update {pending.version} until "
            f"{pending.snooze_until}."
        )
        runtime.logger.success(message)
        auto_update.record_status(mascope_path, message)
        raise typer.Exit(0)

    held = auto_update.load_pending(mascope_path)
    pending = auto_update.confirm_pending(mascope_path)
    if pending is None:
        runtime.logger.warning("No pending update to confirm.")
        raise typer.Exit(0)
    message = (
        f"Confirmed {pending.kind} update {pending.version}; it will apply at the "
        "next maintenance window."
    )
    if held is not None and held.failed_at:
        message = (
            f"Confirmed a retry of {pending.kind} update {pending.version}, which "
            f"failed to apply at {held.failed_at}; it will apply at the next "
            "maintenance window. If it was fixed in place and already runs "
            "healthily, the next run finds it up to date and only lifts the hold."
        )
    runtime.logger.success(message)
    auto_update.record_status(mascope_path, message)
    raise typer.Exit(0)


def _auto(*, pull: bool) -> None:
    """
    Unattended update: resolve the newest release, classify it, and act.

    - already ahead of the newest release (a pre-release pilot, or a pin):
      nothing to do - this never moves a deployment backwards.
    - up-to-date: nothing to do.
    - fast update: apply inside the maintenance window (health-checked); outside
      the window, do nothing and retry on the next tick.
    - migration update: record it as pending; apply it inside the window once
      the grace period elapses or it has been confirmed (and is not snoozed);
      otherwise notify and wait.

    Never returns normally - always raises ``typer.Exit`` with an AUTO_* code.
    """
    mascope_path = os.environ["MASCOPE_PATH"]

    try:
        window = auto_update.parse_window(os.environ.get("MASCOPE_UPDATE_WINDOW"))
    except ValueError as e:
        runtime.logger.error(str(e))
        raise typer.Exit(auto_update.AUTO_ERROR)

    if not is_container_running(_MODE):
        runtime.logger.error(
            "Postgres container is not running - the applied database revision "
            "is read from it. Start the stack with 'mascope prod up'."
        )
        raise typer.Exit(auto_update.AUTO_ERROR)

    repo = os.environ.get("MASCOPE_UPDATE_REPO", _DEFAULT_UPDATE_REPO)
    target = auto_update.latest_release_tag(repo)
    if target is None:
        runtime.logger.error(
            f"Could not determine the latest release of '{repo}' - check network "
            "and read access to the repository releases."
        )
        raise typer.Exit(auto_update.AUTO_ERROR)

    # An unattended update only ever moves forward. `/releases/latest` excludes
    # pre-releases, so a deployment piloting a candidate resolves a target that
    # is BEHIND it - and nothing further down orders the two: preflight
    # classifies on inequality of the Alembic head and of the image digest, so
    # an older release reads as a pending update and gets applied. That silently
    # ends the pilot at best, and at worst boots images whose Alembic scripts do
    # not contain the revision the candidate already migrated the database to,
    # which db_init fails and the backend never starts from.
    #
    # Comparing against _deploy_version() covers the pin as well as the
    # checkout, since that is what a boot would deploy. `latest` is not a
    # release tag, so a plain master deployment is untouched by this.
    #
    # Strictly behind, not "not ahead": equality means the deployment is on the
    # newest release by NAME, which says nothing about whether it is running
    # it. `_deploy_version` reports what a boot would deploy, so a checkout
    # moved to vX.Y.Z whose containers still run the release before it - the
    # drift `prod doctor` reports - reads as equal here while a genuine update
    # is outstanding. Only preflight can tell, because only preflight compares
    # the image digests and the applied database revision, so equality has to
    # fall through to it.
    current = _deploy_version()
    if (
        is_release_tag(current)
        and is_release_tag(target)
        and release_sort_key(target) < release_sort_key(current)
    ):
        auto_update.clear_pending(mascope_path)
        message = (
            f"This deployment runs {current}, which already supersedes the "
            f"newest release of '{repo}' ({target}) - nothing to do. An "
            "unattended update never moves a deployment backwards; leaving "
            f"{current} is a deliberate step ('mascope prod update --version "
            "vX.Y.Z')."
        )
        runtime.logger.success(message)
        auto_update.record_status(mascope_path, message)
        raise typer.Exit(auto_update.AUTO_OK)

    # Prefer the release manifest's Alembic head; fall back to image inspection.
    manifest, manifest_unread = _fetch_manifest(repo, target, mascope_path)
    target_head = manifest["alembic_head"] if manifest else None
    target_cli = manifest.get("cli_version") if manifest else None

    # A wheel install deploys only its CLI's release, so a newer one is
    # applied by the CLI cut with it: the run classifies and holds as usual,
    # and only where it would apply does it hand over (`_hand_over_to_cli`).
    install_cli: Optional[str] = None
    if _is_wheel_install(mascope_path) and target != mascope_release.RELEASE:
        if manifest_unread:
            message = (
                f"The manifest of the newest release of '{repo}' ({target}) "
                f"{manifest_unread}, so the CLI cut with it is not known, and "
                f"this CLI deploys {mascope_release.RELEASE} only. The next "
                "run tries again; or install that release's CLI by hand."
            )
            runtime.logger.error(message)
            auto_update.record_status(mascope_path, message)
            raise typer.Exit(auto_update.AUTO_ERROR)
        if not target_cli:
            message = (
                f"The newest release of '{repo}' ({target}) names no CLI in its "
                f"manifest, and this CLI deploys {mascope_release.RELEASE} "
                "only - a wheel install cannot follow it unattended. Install "
                "the CLI cut with it by hand, or deploy it from a checkout."
            )
            runtime.logger.error(message)
            auto_update.record_status(mascope_path, message)
            raise typer.Exit(auto_update.AUTO_ERROR)
        install_cli = target_cli

    db_cfg = runtime.full_config.backend.database
    backend_cfg = runtime.full_config.backend
    frontend_cfg = runtime.full_config.frontend
    backend_container = backend_cfg.get_backend_container_name(mode=_MODE)

    # Classifying the update pulls the target images; guard the disk first.
    _abort_if_low_disk(auto=True)

    before = _tagged_images(target, manifest) if pull else None
    plan: Optional[preflight.UpdatePlan] = None
    pull_failed = False
    try:
        plan = preflight.build_plan(
            target=target,
            backend_image=f"{_BACKEND_IMAGE}:{target}",
            backend_container=backend_container,
            frontend_image=f"{_FRONTEND_IMAGE}:{target}",
            frontend_container=frontend_cfg.get_frontend_container_name(mode=_MODE),
            pg_container=db_cfg.get_postgres_container_name(mode=_MODE),
            db_user=db_cfg.user,
            db_name=db_cfg.get_postgres_database_name(env_name=runtime.env.name),
            pull=pull,
            target_head=target_head,
        )
    except preflight.PreflightError as e:
        pull_failed = isinstance(e, preflight.PullError)
        runtime.logger.error(str(e))

    # Checked here as well as where the update is applied: the pull above moved
    # the local tags, which a `prod up` before the window would start, and a
    # wheel install hands over to the release's CLI before it applies anything.
    # A pull that failed halfway moved some of them too.
    mismatch = None
    if pull:
        mismatch = _refuse_pulled_images(
            target, manifest, before if pull_failed else None
        )
    if mismatch is not None:
        kind = _update_kind(target_head)
        _hold_if_failed(
            auto_update.load_pending(mascope_path),
            target,
            mascope_path,
            snoozed_code=(
                auto_update.AUTO_MIGRATION_PENDING
                if kind == "migration"
                else auto_update.AUTO_OK
            ),
            running=plan is not None and plan.classification == "up-to-date",
        )
        _refuse_update(
            target,
            mascope_path,
            mismatch,
            kind=kind,
            alembic_head=target_head,
            exit_code=auto_update.AUTO_ERROR,
        )
    if plan is None:
        raise typer.Exit(auto_update.AUTO_ERROR)

    if plan.classification == "up-to-date":
        # A failed apply leaves the stack on the target's images, so the next
        # run sees it up to date. Keep the hold: cleared here, the release
        # would be applied again once the operator rolls back.
        held = auto_update.load_pending(mascope_path)
        if held is not None:
            _hold_if_failed(
                held,
                target,
                mascope_path,
                snoozed_code=(
                    auto_update.AUTO_MIGRATION_PENDING
                    if held.kind == "migration"
                    else auto_update.AUTO_OK
                ),
                running=True,
            )
        auto_update.clear_pending(mascope_path)
        runtime.logger.success(f"Already up to date ({target}).")
        raise typer.Exit(auto_update.AUTO_OK)

    if plan.classification == "migration-update":
        pending = auto_update.record_pending(mascope_path, target, plan.target_revision)
        _hold_if_failed(
            pending,
            target,
            mascope_path,
            snoozed_code=auto_update.AUTO_MIGRATION_PENDING,
        )
        try:
            grace_days = int(os.environ.get("MASCOPE_UPDATE_GRACE_DAYS", "7"))
        except ValueError:
            runtime.logger.error(
                "MASCOPE_UPDATE_GRACE_DAYS must be an integer number of days."
            )
            raise typer.Exit(auto_update.AUTO_ERROR)

        if auto_update.should_apply_migration(
            pending, auto_update._now(), grace_days, window
        ):
            reason = (
                "confirmed" if pending.confirmed else f"grace of {grace_days}d elapsed"
            )
            runtime.logger.info(
                f"Applying migration update {target} ({reason}, in window)."
            )
            _apply_update(
                target,
                mascope_path,
                kind="migration",
                alembic_head=plan.target_revision,
                install_cli=install_cli,
                manifest=manifest,
            )

        message = (
            f"Migration update {target} available (first seen "
            f"{pending.first_seen_at}); not applied yet - waiting for the "
            "maintenance window, grace period, or an explicit confirm."
        )
        runtime.logger.warning(message)
        auto_update.record_status(mascope_path, message)
        raise typer.Exit(auto_update.AUTO_MIGRATION_PENDING)

    # fast-update
    _hold_if_failed(
        auto_update.load_pending(mascope_path),
        target,
        mascope_path,
        snoozed_code=auto_update.AUTO_OK,
    )
    if not auto_update.in_window(auto_update._now(), window):
        runtime.logger.info(
            f"Fast update {target} available; waiting for the maintenance window "
            f"({os.environ.get('MASCOPE_UPDATE_WINDOW')})."
        )
        raise typer.Exit(auto_update.AUTO_OK)

    _apply_update(
        target,
        mascope_path,
        kind="fast",
        alembic_head=plan.target_revision,
        install_cli=install_cli,
        manifest=manifest,
    )


@prod_app.command()
def update(
    version: Annotated[
        Optional[str],
        typer.Option(
            "--version",
            help="Release to update to: vX.Y.Z, a pre-release of one "
            "(vX.Y.Z-rc.N), or 'latest'. Defaults to the MASCOPE_VERSION pin, "
            "else the release this deployment runs (its checkout's tag, or the "
            "release a wheel install recorded), else 'latest'.",
        ),
    ] = None,
    check: Annotated[
        bool,
        typer.Option(
            "--check",
            help="Classify the pending update without applying it, then exit. "
            "Exit codes: 0 up-to-date, 10 fast update, 20 migration update, "
            "2 error.",
        ),
    ] = False,
    pull: Annotated[
        bool,
        typer.Option(
            "--pull/--no-pull",
            help="With --check, pull the target images before classifying. "
            "--no-pull compares only images already present locally.",
        ),
    ] = True,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="With --check, print the classification as JSON."),
    ] = False,
    manifest: Annotated[
        Optional[Path],
        typer.Option(
            "--manifest",
            help="With --check, read the target Alembic head from a release "
            "manifest file instead of inspecting the image.",
            exists=True,
            dir_okay=False,
        ),
    ] = None,
    auto: Annotated[
        bool,
        typer.Option(
            "--auto",
            help="Unattended update (for a timer): resolve the latest release and "
            "apply a fast update inside the maintenance window "
            "(MASCOPE_UPDATE_WINDOW, e.g. '2-5'), or record and notify a "
            "migration update without applying it. Exit codes: 0 handled, "
            "30 migration pending, 2 error, 40 an update is due that only the "
            "newest release's CLI can apply (a wheel install): install the CLI "
            "named in .runtime/update/cli-to-install, then run --auto again.",
        ),
    ] = False,
    confirm: Annotated[
        bool,
        typer.Option(
            "--confirm",
            help="Confirm the pending update so --auto applies it at the next "
            "maintenance window: a migration update without waiting out the "
            "grace period, or a release held after its apply failed, which "
            "this retries.",
        ),
    ] = False,
    snooze: Annotated[
        Optional[int],
        typer.Option(
            "--snooze",
            help="Postpone the pending update (a migration update, or a release "
            "held after its apply failed) by this many days, then exit.",
        ),
    ] = None,
) -> None:
    """
    Update the production stack to a newer release.

    Pulls the target release images and restarts the stack with them
    (`docker compose pull` followed by `up --detach`), waits for the backend
    and the frontend to report healthy, then deletes the superseded images and
    shows container status. When either does not come up, it exits 1 and keeps
    the images. When the release's manifest names the digests of its images
    and a pulled one has another, it exits 1 before any container is
    recreated. Database migrations run automatically on startup — the db_init
    service takes a pre-migration dump into the backups directory first.
    Containers whose image did not change are left running, and a failed
    pull aborts before the running stack is touched. A checkout refuses a
    release older than v1.17.0 until its tag is checked out.

    Pass --check to classify the pending update as up-to-date, a fast update
    (new images, no migration, near-zero downtime), or a migration update (a
    database migration will run and cause downtime) without applying anything.
    This is the signal to decide whether a maintenance window is needed.

    Pass --auto for an unattended, timer-driven update: it resolves the latest
    release itself (ignoring --version), applies fast updates inside the
    maintenance window, and only records + notifies migration updates.

    \b
    Examples:
        mascope prod update                         # latest, or a wheel CLI's release
        mascope prod update --version v1.18.3       # move to a specific release
        MASCOPE_VERSION=v1.18.3 mascope prod update # same, via env pin
        mascope prod update --check                 # classify without applying
        mascope prod update --check --json          # machine-readable preflight
        mascope prod update --auto                  # unattended (for a timer)
        mascope prod update --confirm               # approve or retry the pending update
        mascope prod update --snooze 7              # postpone it 7 days
    """
    if confirm or snooze is not None:
        # Standalone management of the recorded pending update.
        _manage_pending(confirm=confirm, snooze=snooze)

    if auto:
        # Standalone unattended path - resolves its own target and exits.
        _auto(pull=pull)

    if version is not None:
        if version != "latest" and not is_release_tag(version):
            runtime.logger.error(
                f"Invalid release '{version}' - expected vX.Y.Z, a pre-release "
                "of one (vX.Y.Z-rc.N, -beta.N, -alpha.N), or 'latest'. For "
                "other image tags, pin via the MASCOPE_VERSION env var."
            )
            raise typer.Exit(1)
        # Same effect as an env pin: _deploy_version honors it for both the
        # pull and the restart.
        os.environ["MASCOPE_VERSION"] = version
        os.environ["_MASCOPE_VERSION_PINNED"] = "1"

    target = _deploy_version()

    if check:
        # Never returns - raises typer.Exit with the classification's code.
        _preflight(target, pull=pull, as_json=as_json, manifest=manifest)

    _deploy_own_release(target)
    _refuse_release_without_ready(target)
    check_data_dirs(_MODE)
    _abort_if_low_disk(auto=False)
    runtime.logger.info(f"Updating the production stack to '{target}'")
    release = None
    if is_release_tag(target):  # `latest` and a pinned build have no manifest
        repo = os.environ.get("MASCOPE_UPDATE_REPO", _DEFAULT_UPDATE_REPO)
        release, _ = _fetch_manifest(repo, target, os.environ["MASCOPE_PATH"])
    mismatch = _pull_release(target, release)
    if mismatch is not None:
        head = release["alembic_head"]
        _refuse_update(
            target,
            os.environ["MASCOPE_PATH"],
            mismatch,
            kind=_update_kind(head),
            alembic_head=head,
            exit_code=1,
        )
    _run_compose(["up", "--detach"])
    _, unhealthy = _wait_for_stack()
    if unhealthy is not None:
        # The checkout moves only on success, so `up` would still deploy the
        # release it names. --version refuses an image tag of no release.
        retry = (
            f"mascope prod update --version {target}"
            if target == "latest" or is_release_tag(target)
            else f"MASCOPE_VERSION={target} mascope prod update"
        )
        runtime.logger.error(
            f"The stack was updated to '{target}' but the {unhealthy} did not "
            f"report healthy. See 'mascope prod logs {unhealthy}'. Nothing was "
            "rolled back, and the previous release's images are kept. Once the "
            f"cause is fixed, run '{retry}' again, not 'mascope prod up', which "
            "can start the previous release."
        )
        raise typer.Exit(1)
    _prune_images()  # reclaim the superseded release's images
    _run_compose(["ps"])
    runtime.logger.success(f"Production stack updated to '{target}'")
    # Keep the checkout naming the release that runs, so a reboot redeploys
    # this release and doctor stays clean (no-op when already checked out).
    _align_checkout(target, os.environ.get("MASCOPE_PATH"))
    # Only reached when compose succeeded: a failed pull or up exits above, and
    # the update it was recording is then still outstanding. Best-effort, after
    # the alignment: the stack already runs the release, so a state file that
    # cannot be read or cleared is reported, never turned into a failed update.
    try:
        _settle_pending(target, os.environ.get("MASCOPE_PATH"))
    except Exception as e:
        runtime.logger.warning(
            f"The stack runs {target} but the updater's pending record could not "
            f"be settled ({type(e).__name__}: {e}). Check "
            "'.runtime/update/state.json' in the deployment checkout - "
            "`mascope prod doctor` reads the same file."
        )
    # Off a checkout the record says which release ran last.
    _record_deployed(target, os.environ.get("MASCOPE_PATH"))
    # Last, so it is the final thing the operator sees: the images moved but the
    # CLI tool did not - warn if it now trails the checkout.
    _warn_if_cli_stale(auto=False)


@prod_app.command()
def logs(
    follow: Annotated[
        bool,
        typer.Option("--follow", "-f", help="Follow log output."),
    ] = False,
    tail: Annotated[
        int,
        typer.Option("--tail", "-n", help="Number of lines to show from end of logs."),
    ] = 100,
    service: Annotated[
        Optional[str],
        typer.Argument(help="Service name to filter logs (e.g. postgres, backend)."),
    ] = None,
) -> None:
    """
    Show production container logs.

    Runs `docker compose logs`. Optionally filter by service name and follow
    output in real time.

    \b
    Examples:
        mascope prod logs
        mascope prod logs --follow
        mascope prod logs --follow backend
        mascope prod logs --tail 50 postgres
    """
    args = ["logs", "--tail", str(tail)]
    if follow:
        args.append("--follow")
    if service:
        args.append(service)
    _run_compose(args)


@prod_app.command()
def restart(
    service: Annotated[
        Optional[str],
        typer.Argument(
            help="Service name to restart. Restarts all services if omitted."
        ),
    ] = None,
) -> None:
    """
    Restart production containers.

    Runs `docker compose restart`, optionally scoped to a single service.

    \b
    Examples:
        mascope prod restart
        mascope prod restart postgres
        mascope prod restart backend
    """
    args = ["restart"]
    if service:
        args.append(service)
    _run_compose(args)


@prod_app.command()
def doctor(
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit the report as JSON instead of text."),
    ] = False,
) -> None:
    """
    One-glance operational status of the deployment.

    Gathers container health, the deployed version, free disk on the state,
    filestore and docker filesystems with how fast each is filling (from the
    disk-check timer's history), the recorded pending update, local backup
    freshness, the docker image footprint, the scripts the systemd units
    run, whether the published images can read the secrets, and whether
    group or others can. Read-only and network-free - safe to run anytime or
    to poll.

    Exits 0 when everything looks healthy, 1 when a container is not running,
    the running images do not match the release this deployment would deploy,
    a filesystem is below the free-space floor (MASCOPE_UPDATE_MIN_FREE_GB),
    an installed unit cannot find the script it runs, or a secret file is
    open to group or others (the report prints the command that closes it),
    so it can double as a monitoring probe. A unit that runs its script from
    inside a venv, where a CLI reinstall moves it, is flagged STALE without
    changing the exit code, and so is an installed unit or copied script that
    differs from what this release would write (OUTDATED: an update does not
    rewrite them); re-running `mascope prod units install` mends all three. A
    secret the published images (uid 1000) could not read is flagged
    UNREADABLE without changing the exit code either. Exits 3 when the stack is otherwise
    healthy but a filesystem is filling fast enough to reach that floor within
    MASCOPE_DOCTOR_MIN_DAYS_TO_FLOOR days (default 7) - a warning, which the
    fleet playbooks let a rollout pass and doctor-push.sh reports on its
    optional disk monitor, keeping the main one up.

    \b
    Examples:
        mascope prod doctor
        mascope prod doctor --json
    """
    db_cfg = runtime.full_config.backend.database
    backend_cfg = runtime.full_config.backend
    file_converter_cfg = runtime.full_config.file_converter
    frontend_cfg = runtime.full_config.frontend
    redis_cfg = runtime.full_config.backend.redis

    mascope_path = os.environ["MASCOPE_PATH"]
    container_specs = [
        ("backend", backend_cfg.get_backend_container_name(mode=_MODE)),
        ("frontend", frontend_cfg.get_frontend_container_name(mode=_MODE)),
        ("postgres", db_cfg.get_postgres_container_name(mode=_MODE)),
        ("redis", redis_cfg.get_redis_container_name(mode=_MODE)),
        (
            "file_converter",
            file_converter_cfg.get_file_converter_container_name(mode=_MODE),
        ),
    ]
    # Only the containers built from a Mascope image carry the release tag;
    # postgres and redis are upstream images on their own versions.
    versioned_specs = [
        (label, name)
        for label, name in container_specs
        if label in ("backend", "frontend", "file_converter")
    ]
    # The filestore takes every raw upload and may be its own volume (a
    # symlink or an absolute `filestore` path), so it is measured on its own;
    # on a shared filesystem it folds into the state row.
    disk_specs = [
        ("state", Path(mascope_path) / ".runtime"),
        ("filestore", Path(runtime.meta.filestore)),
        ("docker", auto_update.docker_root()),
    ]

    report = prod_doctor.build_report(
        mascope_path=mascope_path,
        container_specs=container_specs,
        versioned_specs=versioned_specs,
        expected_version=_deploy_version(),
        disk_specs=disk_specs,
        backups_dir=db_cfg.get_backups_dir(mode=_MODE),
        min_free_gb=auto_update.min_free_gb(),
        secrets_dir=Path(mascope_path) / prod_doctor.SECRETS_DIR,
        backend_container=container_specs[0][1],
        disk_history=Path(mascope_path) / prod_doctor.DISK_HISTORY,
        min_days_to_floor=prod_doctor.min_days_to_floor(),
        env_name=runtime.env.name,
        filestore=Path(runtime.meta.filestore),
    )

    if as_json:
        typer.echo(json.dumps(report.to_dict(), indent=2))
    else:
        typer.echo(prod_doctor.format_text(report))
    raise typer.Exit(report.exit_code)


def _image_config_report(container: str) -> dict:
    """
    The config layer report, read inside the running backend container.

    The backend reads the base and mode layers baked into its image, not the
    host's copies, and validates them against the image's config models. So
    the report is built there: this CLI pipes `mascope_cli.config_layers`, a
    stdlib-only module, into the image's own Python, which prints the report
    as one JSON line. The env layer is the host's file either way: compose
    mounts the env directory into the container.

    :param container: The backend container's name
    :return: The report, as `config_layers.collect` returns it
    :raises typer.Exit: When the container cannot run it
    """
    source = Path(config_layers.__file__).read_text(encoding="utf-8")
    try:
        result = subprocess.run(
            [
                "docker",
                "exec",
                "-i",
                container,
                config_layers.IMAGE_PYTHON,
                "-",
                "--home",
                config_layers.IMAGE_HOME,
                "--env",
                runtime.env.name,
                "--mode",
                _MODE,
            ],
            input=source,
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        typer.secho(
            f"Could not read the config in {container}: {exc}",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(1)
    lines = result.stdout.strip().splitlines()
    if result.returncode != 0 or not lines:
        typer.secho(
            f"Could not read the config in {container}; is the stack up "
            "(`mascope prod ps`)?",
            fg=typer.colors.RED,
            err=True,
        )
        typer.echo(result.stderr.strip(), err=True)
        raise typer.Exit(1)
    return json.loads(lines[-1])


def _host_copies_differ(report: dict) -> list[str]:
    """
    The shipped layers whose host copy differs from the image's.

    A home made by `mascope init` keeps its copies of base.mascope.toml and
    prod.mascope.toml until `mascope init --force`, while the image carries
    the release's. The backend reads the image's, so a host copy that differs
    misleads whoever reads it on the host. Compared by the digest of the
    parsed content, so a comment or the layout alone is no difference.

    :param report: The image's report
    :return: Paths of the host copies that differ from the image's
    """
    host = {
        "base": runtime.path("base.mascope.toml"),
        "mode": runtime.path(f"{_MODE}.mascope.toml"),
    }
    differ = []
    for layer in report["layers"]:
        path = host.get(layer["layer"])
        if path is None:
            continue
        digest = config_layers.layer_digest(config_layers.read_layer(path))
        if digest != layer["digest"]:
            differ.append(path)
    return differ


@prod_app.command(name="config")
def config_report(
    show_all: Annotated[
        bool,
        typer.Option("--all", help="Print every setting, not only the overrides."),
    ] = False,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit the report as JSON instead of text."),
    ] = False,
) -> None:
    """
    Show which config settings this deployment runs differently from the defaults.

    Reads the config layers in the running backend container, as the backend
    does: the image's base.mascope.toml and prod.mascope.toml, then the env's
    own prod.mascope.toml. Prints every setting whose value differs from the
    config model's default, with the layer that set it (base, mode or env).
    Credentials are never printed. Warns when the host's copies of the
    shipped layers differ from the image's: the backend reads the image's,
    but `mascope prod up` passes some of the host's to compose. Needs the
    stack up.

    \b
    Examples:
        mascope prod config
        mascope prod config --all
        mascope prod config --json
    """
    container = runtime.full_config.backend.get_backend_container_name(mode=_MODE)
    report = _image_config_report(container)
    for path in _host_copies_differ(report):
        typer.secho(
            f"{path} differs from the image's copy. The backend reads the "
            "image's, which this report shows, but `mascope prod up` still "
            "passes the host copy's settings to compose: the Postgres server "
            "settings and user in [backend.database], the container names, "
            "[meta] filestore and [frontend]. `mascope init --force` brings "
            "the host copy in line with the release.",
            fg=typer.colors.YELLOW,
            err=True,
        )
    if as_json:
        typer.echo(config_layers.format_json(report, show_all=show_all))
        return
    heading = config_layers.title(runtime.env.name, _MODE, show_all=show_all)
    typer.echo(config_layers.format_text(report, show_all=show_all, title=heading))


@prod_app.command(
    name="docker",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)
def docker_passthrough(ctx: typer.Context) -> None:
    """
    Pass arbitrary arguments directly to docker compose.

    Escape hatch for compose operations not covered by the explicit subcommands.
    All arguments after `docker` are forwarded verbatim to
    `docker compose --file <compose_path>`, with production environment
    variables injected.

    \b
    Examples:
        mascope prod docker exec -it postgres bash
        mascope prod docker pull
        mascope prod docker config
        mascope prod docker top backend
    """
    if not ctx.args:
        runtime.logger.error(
            "No arguments provided — usage: mascope prod docker <compose-args>"
        )
        raise typer.Exit(1)
    _run_compose(ctx.args)
