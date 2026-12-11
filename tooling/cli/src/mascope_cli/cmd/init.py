"""
The `mascope init` command: create a Mascope runtime home.

Materializes the config TOML layers and compose files bundled with the
package into a runtime home directory, creates the `.runtime/` skeleton,
and generates the app secrets. After `mascope init`, a machine with Docker
can run `mascope prod up` (or the demo stack) without a source checkout.

This command deliberately never touches the Runtime singleton — it must
work before any environment exists.
"""

import datetime
import json
import os
import secrets as _secrets
import shlex
import shutil
import stat
import sys
import uuid
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Annotated, Optional, Sequence

import typer

from mascope_cli.home import default_home
from mascope_runtime.atomic import replace_with_retry, write_json


# Config layers + compose files shipped as package data (mascope_cli/data/).
# In the monorepo these mirror the repo-root canonical copies; a CI test
# fails when they drift.
CONFIG_FILES = (
    "base.mascope.toml",
    "dev.mascope.toml",
    "prod.mascope.toml",
    "docker-compose.yaml",
    "docker-compose.demo.yaml",
    "docker-compose.dev.yaml",
)

# Secret files the stack expects under .runtime/secrets/ (see the `secrets:`
# section of docker-compose.yaml). Generated once, never overwritten.
GENERATED_SECRETS = (
    "postgres_password.txt",
    "jwt_secret_key.txt",
    "server_owner_secret_key.txt",
    # Encrypts stored TOTP seeds. Kept separate from the JWT secret rather than
    # derived from it: seeds outlive many signing-key rotations, and a rotation
    # that silently made every enrolled seed undecryptable would lock every user
    # of a deployment out at once.
    "mfa_encryption_key.txt",
)

# Secrets safe to auto-provision on an ALREADY-RUNNING deployment (`mascope prod
# up` / update), as opposed to a fresh `mascope init` which generates all of
# GENERATED_SECRETS. Only secrets introduced after a deployment's initial setup
# belong here: their absence means "this release added a secret", not "an
# existing secret was lost". The critical long-standing secrets are deliberately
# excluded - a missing postgres_password, jwt_secret_key, or
# server_owner_secret_key is an error to surface loudly, not to paper over with
# a fresh random value that would break against the existing database or end
# every session.
AUTO_PROVISIONED_SECRETS = ("mfa_encryption_key.txt",)

# Secret files the operator supplies that compose still needs present to start,
# so both `mascope init` and every compose "up" create them EMPTY when absent.
# Empty means "not set up": nothing reads the file until the operator fills it
# and turns its feature on, and the frontend refuses to start with the feature
# on and the file still empty. Existing files are never touched.
#   origin_pull_ca.pem - the CA of the CDN's origin-pull certificate for the
#                        zone, read with MASCOPE_ORIGIN_PULL=on
#                        (docs/maintaining.md, "The edge").
#   turnstile_secret_key.txt - the secret key of the site's Turnstile widget,
#                        read with MASCOPE_TURNSTILE_SITE_KEY set; the backend
#                        refuses every sign-in with the key set and this empty.
PLACEHOLDER_SECRETS = ("origin_pull_ca.pem", "turnstile_secret_key.txt")

# The placeholders that hold a secret once the operator fills them in. They are
# created owner-only (0600), as create_secret writes the generated ones: the
# operator writes into the file, which keeps its mode. The CA holds nothing
# secret and is left at the umask.
PRIVATE_PLACEHOLDER_SECRETS = ("turnstile_secret_key.txt",)

# The uid and gid the published backend image runs as (MASCOPE_UID and
# MASCOPE_GID in server/backend/Dockerfile), and so reads the secrets as:
# compose mounts each secret file with its host owner and mode.
IMAGE_UID = 1000
IMAGE_GID = 1000

# The secret files the backend image reads (db_init and the backend): the
# generated ones and the private placeholder. The TLS files go to the frontend
# image, whose server reads them as root.
IMAGE_READ_SECRETS = GENERATED_SECRETS + PRIVATE_PLACEHOLDER_SECRETS

# The directories of an env the containers bind-mount and the backend image
# writes to. Docker creates a missing mount source as root, where the image
# cannot write, so `mascope init` (for `default`), `mascope env create` and,
# for an env made without them, the start of the stack make them first.
ENV_DATA_DIRS = ("filestore", "logs")

# Directories the containers bind-mount from the home. Docker creates missing
# mount sources as root, so pre-create them owned by the invoking user, at the
# umask. `dirs_unwritable_by_image` checks the ones the backend image writes to.
RUNTIME_DIRS = (
    *(f".runtime/env/default/{name}" for name in ENV_DATA_DIRS),
    ".runtime/secrets",
    ".runtime/database/prod",
    ".runtime/database/backups/prod",
    ".runtime/database/transfer",
)


# Under the home: which CLI version last brought the CONFIG_FILES to its own
# copies (`refresh_config_files`), and where the copies it replaced are kept.
REFRESH_STAMP = Path(".runtime") / "config-files.json"
REPLACED_DIR = Path(".runtime") / "replaced"


def _bundled(name: str) -> bytes:
    """The bytes of the bundled config or compose file ``name``."""
    return (resources.files("mascope_cli") / "data" / name).read_bytes()


def _write_config_files(home: Path, force: bool) -> list[str]:
    """Copy bundled config/compose files into the home; returns files written."""
    written = []
    for name in CONFIG_FILES:
        target = home / name
        if target.exists() and not force:
            continue
        target.write_bytes(_bundled(name))
        written.append(name)
    return written


@dataclass
class Refresh:
    """What `refresh_config_files` changed in a home."""

    # The CONFIG_FILES rewritten with this CLI's copies, in CONFIG_FILES order.
    written: list[str]
    # Where the copies they replaced were kept; None when none was replaced
    # (every written file was missing).
    replaced_dir: Optional[Path]


def _refreshed_by(home: Path) -> Optional[str]:
    """The CLI version the stamp names, or None (no stamp, or unreadable)."""
    try:
        data = json.loads((home / REFRESH_STAMP).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    version = data.get("cli_version") if isinstance(data, dict) else None
    return version if isinstance(version, str) else None


def _replace_bytes(target: Path, content: bytes) -> None:
    """Write ``content`` over ``target`` by a rename, so it is never half-written."""
    temp = target.with_name(f".tmp.{target.name}.{uuid.uuid4().hex}")
    try:
        temp.write_bytes(content)
        replace_with_retry(str(temp), str(target))
    finally:
        temp.unlink(missing_ok=True)


def refresh_config_files(home: Path, cli_version: str) -> Optional[Refresh]:
    """
    Bring a wheel install's config layers and compose files to this CLI's.

    A wheel install deploys only the release its CLI was cut with, and that
    release's compose file and config layers are the copies the CLI bundles:
    after the CLI is upgraded, the home's copies are the previous release's.
    This rewrites each of ``CONFIG_FILES`` that differs from the bundled copy,
    once per CLI version (the stamp under ``.runtime/`` records which), so a
    hand edit made after the refresh lasts until the next upgrade. What it
    replaces is copied first into ``.runtime/replaced/<when>/``.

    Never touched: anything under ``.runtime/``, so neither the env overlay
    (``.runtime/env/<env>/<mode>.mascope.toml``), where operator settings
    belong, nor the secrets.

    :param home: The runtime home.
    :param cli_version: The running CLI's version, for the stamp.
    :return: What was rewritten, or None when this CLI version already
        refreshed the home or nothing differed.
    :raises OSError: A copy or a write failed. Files already rewritten stay
        rewritten and their old copies kept; the stamp is not written, so
        the next run tries again.
    """
    if _refreshed_by(home) == cli_version:
        return None
    stale = [
        name
        for name in CONFIG_FILES
        if not (home / name).is_file() or (home / name).read_bytes() != _bundled(name)
    ]
    replaced_dir = None
    present = [name for name in stale if (home / name).is_file()]
    if present:
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        replaced_dir = home / REPLACED_DIR / f"{stamp}-{uuid.uuid4().hex[:8]}"
        replaced_dir.mkdir(parents=True)
        for name in present:
            shutil.copy2(home / name, replaced_dir / name)
    for name in stale:
        _replace_bytes(home / name, _bundled(name))
    (home / REFRESH_STAMP).parent.mkdir(parents=True, exist_ok=True)
    write_json(
        str(home / REFRESH_STAMP),
        {
            "cli_version": cli_version,
            "refreshed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(
                timespec="seconds"
            ),
        },
        indent=2,
    )
    return Refresh(written=stale, replaced_dir=replaced_dir) if stale else None


def create_secret(path: Path) -> None:
    """
    Write a new random secret to `path`, readable by its owner alone (0600).

    Compose mounts a file secret into each container as the file is on the
    host, mode included, so a secret written at the usual umask (0644) could
    be read by every user on the server and by every uid in the containers it
    is mounted into, not just by the app. The file is created 0600 in the
    same call that creates it, so it is never open even for a moment, and
    exclusively: an existing file raises rather than being overwritten.

    :param path: The secret file to create; it must not exist.
    """
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(_secrets.token_urlsafe(48) + "\n")


def create_placeholder(path: Path, private: Optional[bool] = None) -> None:
    """
    Create an operator-supplied secret file empty, unless it exists.

    Owner-only (0600) for a private placeholder, so the secret the operator
    writes into it later is never readable by others; at the umask otherwise.

    :param path: The placeholder file. An existing file is left as it is.
    :param private: Whether the placeholder will hold a secret. None takes it
        from ``PRIVATE_PLACEHOLDER_SECRETS``; the compose file's
        ``x-mascope-secrets`` block says it for a file this CLI does not know.
    """
    if path.exists():
        return
    if private is None:
        private = path.name in PRIVATE_PLACEHOLDER_SECRETS
    if private:
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    else:
        path.touch()


def _readable_by(st: os.stat_result, uid: int, gid: int) -> bool:
    """
    Whether a file with stat ``st`` is readable by ``uid`` and ``gid``, as
    POSIX decides it: the owner's bits for its owner, else the group's bits
    for its group, else the others' bits.
    """
    if st.st_uid == uid:
        return bool(st.st_mode & stat.S_IRUSR)
    if st.st_gid == gid:
        return bool(st.st_mode & stat.S_IRGRP)
    return bool(st.st_mode & stat.S_IROTH)


def _owner_withholds(st: os.stat_result, bits: int) -> bool:
    """
    Whether the owner's own permission bits of ``st`` lack any of ``bits``:
    what a ``chown`` to the image's uid leaves as it is, so the image would
    still be refused after it.
    """
    return st.st_mode & bits != bits


def secrets_unreadable_by_image(secrets_dir: Path) -> list[tuple[str, int, bool]]:
    """
    The secrets the backend image, running as ``IMAGE_UID`` and
    ``IMAGE_GID``, could not read, with each one's owner and whether the
    owner's own bits withhold the read too.

    `create_secret` writes them owner-only, so a home made by any user but
    ``IMAGE_UID`` holds secrets the containers cannot open, and db_init stops with a
    bare "Permission denied" on the first one. Checked on Linux alone: Docker
    Desktop (macOS, Windows) shares host files into its VM under ownership
    rules of its own. A missing file is skipped: compose names that itself.

    :param secrets_dir: The home's ``.runtime/secrets``.
    :return: ``(file name, owner uid, owner bits missing)`` of each
        unreadable secret, in ``IMAGE_READ_SECRETS`` order; empty when the
        image can read them all. The last is True when the owner's own read
        bit (``S_IRUSR``) is off, as it always is for a secret ``IMAGE_UID``
        owns: a ``chown`` alone would not open such a file.
    """
    if not sys.platform.startswith("linux"):
        return []
    unreadable = []
    for name in IMAGE_READ_SECRETS:
        try:
            st = (secrets_dir / name).stat()
        except OSError:
            continue
        if not _readable_by(st, IMAGE_UID, IMAGE_GID):
            unreadable.append((name, st.st_uid, _owner_withholds(st, stat.S_IRUSR)))
    return unreadable


def _writable_by(st: os.stat_result, uid: int, gid: int) -> bool:
    """
    Whether a directory with stat ``st`` takes new entries from ``uid`` and
    ``gid``, as POSIX decides it: the write and search bits both, the owner's
    for its owner, else the group's for its group, else the others'.
    """
    if st.st_uid == uid:
        bits = stat.S_IWUSR | stat.S_IXUSR
    elif st.st_gid == gid:
        bits = stat.S_IWGRP | stat.S_IXGRP
    else:
        bits = stat.S_IWOTH | stat.S_IXOTH
    return st.st_mode & bits == bits


@dataclass(frozen=True)
class UnwritableDir:
    """
    A directory the backend image writes to and cannot, with its owner.

    ``recursive`` marks the filestore: files already in it carry the old
    owner too, so its fix is a ``chown -R`` of that one path.
    ``owner_bits_missing`` says the owner's own bits lack the write or the
    search (``S_IWUSR | S_IXUSR``), as they always do for a directory
    ``IMAGE_UID`` owns: a ``chown`` alone would not open such a directory.
    ``missing`` marks a filestore on a path of its own that does not exist:
    Docker would create it owned by root (``owner_uid`` 0), so its fix makes
    it first and gives it to ``IMAGE_UID``.
    """

    path: Path
    owner_uid: int
    recursive: bool = False
    owner_bits_missing: bool = False
    missing: bool = False


def filestore_is_the_envs(
    home: Path, env: str = "default", filestore: Optional[Path] = None
) -> bool:
    """
    Whether the filestore lies inside the env's own directory, as it does by
    default (``[meta] filestore`` of ``./filestore``), the path followed to
    where it really is. One elsewhere, a symlink to a data volume included, is
    a path of its own, which the CLI never creates: on a volume not mounted
    yet it would put the store on the wrong disk.

    :param filestore: The configured filestore; the env's own when None.
    """
    if filestore is None:
        return True
    env_dir = (home / ".runtime" / "env" / env).resolve()
    return Path(filestore).resolve().is_relative_to(env_dir)


def image_write_dirs(
    home: Path, env: str = "default", filestore: Optional[Path] = None
) -> list[tuple[Path, bool]]:
    """
    The directories the backend image writes to as ``IMAGE_UID``.

    The env's filestore and logs, which compose mounts into db_init, the
    backend and the file converter, and ``.runtime/database/backups/prod``,
    where db_init writes its pre-migration dump. Not the Postgres data
    directory, which belongs to the postgres image's user, and not the
    transfer directory, which postgres alone mounts.

    :param home: The runtime home.
    :param env: The env whose filestore and logs the stack mounts.
    :param filestore: The filestore when it is a path of its own
        (``MASCOPE_FILESTORE``); the env's ``filestore`` when None.
    :return: ``(directory, whether it is the filestore)`` of each, the
        filestore followed to where it really is (a symlink to a data volume).
    """
    env_dir = home / ".runtime" / "env" / env
    store = Path(filestore) if filestore is not None else env_dir / "filestore"
    return [
        (store.resolve(), True),
        (env_dir / "logs", False),
        (home / ".runtime" / "database" / "backups" / "prod", False),
    ]


def dirs_unwritable_by_image(
    home: Path, env: str = "default", filestore: Optional[Path] = None
) -> list[UnwritableDir]:
    """
    The directories of `image_write_dirs` the backend image, running as
    ``IMAGE_UID`` and ``IMAGE_GID``, could not write to.

    `mascope init` makes them as whoever runs it, at the umask, so in a home
    another user made the logs, the uploads and the pre-migration dump all
    fail, even once a chown of the secrets has got the stack past db_init.
    Each directory itself is read, never the filestore's contents, so the
    check stays instant on a large store. Checked on Linux alone, and a
    missing directory skipped, as `secrets_unreadable_by_image` does, but for
    a filestore on a path of its own (`filestore_is_the_envs`): `prod up`
    makes the env's own when it is missing, never that one, which Docker
    would then create owned by root. It is reported ``missing``.

    :return: Each unwritable directory, in `image_write_dirs` order; empty
        when the image can write them all.
    """
    if not sys.platform.startswith("linux"):
        return []
    own_store = filestore_is_the_envs(home, env, filestore)
    unwritable = []
    for path, recursive in image_write_dirs(home, env, filestore):
        try:
            st = path.stat()
        except FileNotFoundError:
            if recursive and not own_store:
                unwritable.append(UnwritableDir(path, 0, True, missing=True))
            continue
        except OSError:
            continue
        if not _writable_by(st, IMAGE_UID, IMAGE_GID):
            missing = _owner_withholds(st, stat.S_IWUSR | stat.S_IXUSR)
            unwritable.append(UnwritableDir(path, st.st_uid, recursive, missing))
    return unwritable


def image_owner_fix(
    secrets: Sequence[tuple[Path, int, bool]], dirs: Sequence[UnwritableDir]
) -> str:
    """
    The one command that lets ``IMAGE_UID`` read ``secrets`` and write to
    ``dirs``, each path quoted for the shell, the parts joined with ``&&``.

    A path another uid owns is given to ``IMAGE_UID``, the filestore with
    everything in it (``chown -R``): the uploads already there carry the old
    owner too. A path ``IMAGE_UID`` already owns is closed by its own bits,
    which a ``chown`` leaves as they are, so its owner gets them back: ``u+r``
    on a secret, ``u+rwx`` on a directory. On the filestore too that is a
    ``chmod`` of the directory alone, as the check reads only the directory.
    A path another uid owns whose own owner bits lack them too is in both:
    the ``chown`` first, then the ``chmod``, so one run of the command leaves
    nothing for the check to flag. A missing filestore is made first
    (``mkdir -p``) and then given to ``IMAGE_UID``, a ``chown`` of the empty
    directory alone. ``sudo`` throughout: only the owner or root may change
    either, and the operator is seldom uid ``IMAGE_UID``.

    Never a ``chown -R`` over the runtime home: the Postgres data directory
    under it belongs to the postgres image's user.

    :param secrets: ``(path, owner uid, owner bits missing)`` of each secret
        the image cannot read.
    :param dirs: Each directory the image cannot write to.
    :return: The command; empty when there is nothing to fix.
    """
    uid = IMAGE_UID
    to_make = [d.path for d in dirs if d.missing]
    present = [d for d in dirs if not d.missing]
    given = [path for path, owner, _ in secrets if owner != uid]
    given += [d.path for d in present if d.owner_uid != uid and not d.recursive]
    given += to_make
    given_with_contents = [
        d.path for d in present if d.owner_uid != uid and d.recursive
    ]
    to_read = [path for path, owner, missing in secrets if owner == uid or missing]
    to_write = [d.path for d in present if d.owner_uid == uid or d.owner_bits_missing]
    commands = []
    for command, paths in (
        ("sudo mkdir -p", to_make),
        (f"sudo chown {uid}", given),
        (f"sudo chown -R {uid}", given_with_contents),
        ("sudo chmod u+r", to_read),
        ("sudo chmod u+rwx", to_write),
    ):
        if paths:
            quoted = " ".join(shlex.quote(str(p)) for p in paths)
            commands.append(f"{command} {quoted}")
    return " && ".join(commands)


def image_owner_fix_for(
    secrets_dir: Path,
    unreadable: list[tuple[str, int, bool]],
    unwritable: list[UnwritableDir],
) -> str:
    """The `image_owner_fix` for exactly the secrets and directories found."""
    return image_owner_fix(
        [(secrets_dir / name, owner, missing) for name, owner, missing in unreadable],
        unwritable,
    )


def image_owner_warning(
    secrets_dir: Path,
    unreadable: list[tuple[str, int, bool]],
    unwritable: list[UnwritableDir] = (),
) -> str:
    """
    The warning for what `secrets_unreadable_by_image` and
    `dirs_unwritable_by_image` found, naming the fix for exactly those paths.

    A path another uid owns is to be given to ``IMAGE_UID``. A path that uid
    owns already is closed by its own permission bits, and the warning says
    so rather than asking for a ``chown`` that would change nothing. A path
    another uid owns whose own owner bits are closed too needs both, and the
    warning says that its owner bits go back with the ``chown``.

    A warning, never a refusal: an image built with its own ``MASCOPE_UID``
    reads and writes as that uid instead.
    """
    uid = IMAGE_UID
    found = []
    other_secrets = [(name, owner) for name, owner, _ in unreadable if owner != uid]
    own_secrets = [name for name, owner, _ in unreadable if owner == uid]
    closed_secrets = [
        name for name, owner, missing in unreadable if owner != uid and missing
    ]
    stop = "the stack would stop in db_init with 'Permission denied'."
    if other_secrets:
        owners = ", ".join(sorted({str(owner) for _, owner in other_secrets}))
        names = ", ".join(name for name, _ in other_secrets)
        found.append(
            f"The secrets {names} in {secrets_dir} belong to uid {owners}, and "
            f"the published images read them as uid {uid}: {stop}"
        )
    if closed_secrets:
        found.append(
            f"The own permission bits of {', '.join(closed_secrets)} withhold "
            "the read from their owner too, which a chown leaves as they are."
        )
    if own_secrets:
        found.append(
            f"The secrets {', '.join(own_secrets)} in {secrets_dir} belong to "
            f"uid {uid}, as the published images run, but their own permission "
            f"bits withhold the read: {stop}"
        )
    missing_dirs = [d for d in unwritable if d.missing]
    present = [d for d in unwritable if not d.missing]
    other_dirs = [d for d in present if d.owner_uid != uid]
    own_dirs = [d for d in present if d.owner_uid == uid]
    closed_dirs = [d for d in other_dirs if d.owner_bits_missing]
    fail = "the logs, the uploads and the pre-migration dumps written there would fail."
    if missing_dirs:
        dirs = ", ".join(str(d.path) for d in missing_dirs)
        found.append(
            f"The filestore {dirs} does not exist, so Docker would create it "
            f"owned by root, and the published images could not write to it as "
            f"uid {uid}: every upload would fail."
        )
    if other_dirs:
        owners = ", ".join(sorted({str(d.owner_uid) for d in other_dirs}))
        dirs = ", ".join(str(d.path) for d in other_dirs)
        found.append(
            f"The directories {dirs} belong to uid {owners}, and the published "
            f"images cannot write to them as uid {uid}: {fail}"
        )
    if closed_dirs:
        dirs = ", ".join(str(d.path) for d in closed_dirs)
        found.append(
            f"The own permission bits of {dirs} withhold the write from their "
            "owner too, which a chown leaves as they are."
        )
    if own_dirs:
        dirs = ", ".join(str(d.path) for d in own_dirs)
        found.append(
            f"The directories {dirs} belong to uid {uid}, as the published images "
            f"run, but their own permission bits withhold the write: {fail}"
        )
    fix = image_owner_fix_for(secrets_dir, unreadable, unwritable)
    closed = closed_secrets or closed_dirs
    if missing_dirs and not unreadable and not present:
        advice = (
            f"Create it, or mount the volume it belongs on, and give it to uid "
            f"{uid} ({fix})."
        )
    elif not own_secrets and not own_dirs and not closed:
        advice = (
            f"Give them to that uid ({fix}), or run mascope as the user with uid {uid}."
        )
    elif not own_secrets and not own_dirs:
        advice = (
            f"Give them to that uid and give it back the missing bits ({fix}), "
            f"or run mascope as the user with uid {uid}."
        )
    elif not other_secrets and not other_dirs:
        advice = f"Give their owner back the missing bits ({fix})."
    elif not closed:
        advice = (
            f"Give those of another uid to uid {uid}, and give uid {uid} back "
            f"the missing bits on its own ({fix})."
        )
    else:
        advice = (
            f"Give those of another uid to uid {uid}, and give uid {uid} back "
            f"the missing bits on its own and on those that lack them ({fix})."
        )
    if missing_dirs and (unreadable or present):
        advice += (
            " The fix makes the missing filestore too: mount the volume it "
            "belongs on first, if it has one."
        )
    return " ".join(
        found
        + [advice]
        + [
            "An image built with its own MASCOPE_UID reads and writes as that uid instead."
        ]
    )


def _write_secrets(home: Path) -> list[str]:
    """Generate missing app secrets; existing secrets are never touched."""
    written = []
    secrets_dir = home / ".runtime" / "secrets"
    for name in GENERATED_SECRETS:
        target = secrets_dir / name
        if target.exists():
            continue
        create_secret(target)
        written.append(name)
    for name in PLACEHOLDER_SECRETS:
        create_placeholder(secrets_dir / name)
    return written


def init(
    path: Annotated[
        Optional[Path],
        typer.Option(
            "--path",
            help="Directory to initialize. Defaults to MASCOPE_PATH if set, "
            "otherwise the platform default home.",
            envvar="MASCOPE_PATH",
        ),
    ] = None,
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            help="Overwrite existing config and compose files with the bundled "
            "versions. Secrets are never overwritten.",
        ),
    ] = False,
) -> None:
    """
    Create (or update) a Mascope runtime home.

    Sets up everything a deployment needs next to the application source or
    on a machine without one: the config TOML layers, the docker compose
    files, the .runtime directory skeleton, and generated app secrets.
    Safe to re-run — existing files are kept unless --force is passed, and
    secrets are never regenerated.

    \b
    Typical first-time flow on a fresh machine:
        mascope init
        mascope cert gen       # or install real TLS certs into .runtime/secrets/
        mascope prod up
    """
    home = (path or default_home()).resolve()

    home.mkdir(parents=True, exist_ok=True)
    for rel in RUNTIME_DIRS:
        (home / Path(*rel.split("/"))).mkdir(parents=True, exist_ok=True)

    config_written = _write_config_files(home, force)
    secrets_written = _write_secrets(home)

    typer.echo(f"Initialized Mascope runtime home: {home}")
    for name in config_written:
        typer.echo(f"  wrote {name}")
    for name in secrets_written:
        typer.echo(f"  generated .runtime/secrets/{name}")
    if not config_written and not secrets_written:
        typer.echo("  everything already in place (use --force to refresh config)")

    if home != default_home().resolve():
        typer.echo(
            "\nThis is not the default home - set MASCOPE_PATH for other commands:"
            f'\n  MASCOPE_PATH="{home}"'
        )

    secrets_dir = home / ".runtime" / "secrets"
    unreadable = secrets_unreadable_by_image(secrets_dir)
    unwritable = dirs_unwritable_by_image(home)
    if unreadable or unwritable:
        typer.echo(
            "\nWARNING: " + image_owner_warning(secrets_dir, unreadable, unwritable),
            err=True,
        )

    ssl_pem = home / ".runtime" / "secrets" / "mascope.app.pem"
    if not ssl_pem.exists():
        typer.echo(
            "\nNext steps:"
            "\n  mascope cert gen   # self-signed TLS cert (or install real"
            " certs as .runtime/secrets/mascope.app.pem/.key)"
            "\n  mascope prod up    # start the production stack"
        )
