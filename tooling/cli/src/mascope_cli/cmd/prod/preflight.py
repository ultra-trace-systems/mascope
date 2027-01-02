"""
Preflight classification for `mascope prod update`.

Determines, without applying anything, whether updating the production stack
to a target release would (a) change any container image and (b) run a
database migration. The migration case is the only one that incurs a downtime
window, so classifying it up front is what lets an operator (or an automated
updater) schedule a maintenance window instead of guessing over the phone.

The source of truth mirrors the ``db_init`` service (``tooling/db-init.sh``):
the Alembic script head is baked into the backend image, and the applied
revision lives in the database's ``alembic_version`` table. A migration is
pending when the head baked into the target image is a revision the live
database has not yet reached.

All docker interaction goes through the small ``_run`` helper so tests can
stub it the same way ``test_prod_compose`` stubs ``lib.run``.
"""

import json
import re
import subprocess
from dataclasses import dataclass
from typing import Optional


# Revision ids are the 12-char hex Alembic produces; the same pattern
# db-init.sh greps for out of `alembic heads`.
_REV_RE = re.compile(r"[a-f0-9]{12}")

# Backend working directory inside the image (holds alembic.ini).
_BACKEND_WORKDIR = "/app/server/backend"

# Shell run inside the target image to print the Alembic head. Two image
# realities make this less trivial than calling `alembic heads`:
#   1. alembic lives in the mascope uv-tool environment, whose location depends
#      on the image's UV_TOOL_DIR: newer (non-root) images set /opt/uv/tools;
#      older published images leave it unset and uv defaults to
#      $HOME/.local/share/uv/tools. Resolve it at runtime, don't hardcode.
#   2. `alembic heads` loads env.py, which imports the backend models; those
#      read the postgres-password secret at import time (db/secrets.py). Reading
#      heads never connects to a database, so a throwaway dummy secret in /tmp
#      is enough to let the import succeed. It lives only in the --rm container.
_ALEMBIC_HEADS_CMD = (
    "echo dummy > /tmp/mascope_pw && "
    "export POSTGRES_PASSWORD_FILE=/tmp/mascope_pw && "
    'TOOLS="${UV_TOOL_DIR:-$HOME/.local/share/uv/tools}" && '
    f'cd {_BACKEND_WORKDIR} && "$TOOLS/mascope/bin/alembic" heads'
)

# Classification -> process exit code. Distinct non-zero codes let a shell
# updater branch on the outcome (`mascope prod update --check; case $? in ...`)
# without parsing output; --json is available for richer consumers.
CLASSIFICATIONS = {
    "up-to-date": 0,
    "fast-update": 10,
    "migration-update": 20,
}
ERROR_EXIT_CODE = 2


class PreflightError(RuntimeError):
    """Raised when the update cannot be classified (e.g. a failed image pull)."""


class PullError(PreflightError):
    """Raised when an image could not be pulled; the other one may have arrived."""


@dataclass
class UpdatePlan:
    """The outcome of classifying a pending update."""

    target: str
    classification: str
    image_changed: bool
    migration_pending: bool
    current_revision: Optional[str]
    target_revision: str

    @property
    def exit_code(self) -> int:
        """Process exit code for this classification."""
        return CLASSIFICATIONS[self.classification]

    def to_dict(self) -> dict:
        """JSON-serialisable view for `--json` output."""
        return {
            "target": self.target,
            "classification": self.classification,
            "image_changed": self.image_changed,
            "migration_pending": self.migration_pending,
            "current_revision": self.current_revision,
            "target_revision": self.target_revision,
        }


def _run(cmd: list[str], timeout: Optional[int] = 30) -> subprocess.CompletedProcess:
    """
    Run a docker command, capturing output. Never raises on non-zero exit —
    callers inspect ``returncode`` — but a timeout propagates as usual.
    """
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )


def pull_image(image: str) -> bool:
    """
    Pull an image into the local cache. Read-only with respect to running
    containers — it only downloads layers, pre-warming the cache for a
    subsequent `update`. Returns True on success.
    """
    # No timeout: image pulls are legitimately slow on a fresh release.
    return _run(["docker", "pull", image], timeout=None).returncode == 0


def image_alembic_head(image: str) -> Optional[str]:
    """
    Read the Alembic head revision baked into a backend image.

    Runs `alembic heads` in a throwaway container (entrypoint overridden, no
    DB connection required), the same way db-init.sh reads it, and returns the
    first 12-char revision id, or None if it could not be determined.
    """
    result = _run(
        [
            "docker",
            "run",
            "--rm",
            "--entrypoint",
            "sh",
            image,
            "-c",
            _ALEMBIC_HEADS_CMD,
        ]
    )
    if result.returncode != 0:
        return None
    match = _REV_RE.search(result.stdout)
    return match.group(0) if match else None


def db_current_revision(pg_container: str, db_user: str, db_name: str) -> Optional[str]:
    """
    Read the applied Alembic revision from the running Postgres container.

    Uses `docker exec` because the prod Postgres port is not published. Returns
    None when the revision cannot be read — a fresh database whose
    ``alembic_version`` table does not exist yet reads as None, which the
    classifier treats as "migration pending" (the first migration will run).
    """
    result = _run(
        [
            "docker",
            "exec",
            pg_container,
            "psql",
            "-U",
            db_user,
            "-d",
            db_name,
            "-tAc",
            "SELECT version_num FROM alembic_version LIMIT 1",
        ]
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def _image_id(ref: str) -> Optional[str]:
    """Content id of a local image reference, or None if absent."""
    result = _run(["docker", "image", "inspect", "--format", "{{.Id}}", ref])
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def _running_image_id(container: str) -> Optional[str]:
    """Content id of the image a running container was created from, or None."""
    result = _run(["docker", "inspect", "--format", "{{.Image}}", container])
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def _image_changed(image: str, container: str) -> bool:
    """
    Whether deploying ``image`` would replace what ``container`` runs now.

    A missing running container (nothing to compare against) or a missing
    target image counts as changed, so the conservative answer is "yes, this
    would change something".
    """
    running = _running_image_id(container)
    target = _image_id(image)
    if running is None or target is None:
        return True
    return running != target


@dataclass
class RefusedImage:
    """A pulled image that is not the one its release's manifest names."""

    image: str
    expected: Optional[str]  # None: the manifest names no digest for it
    pulled: list[str]  # empty: docker reports no digest for it
    running: bool  # its container already runs it

    def __str__(self) -> str:
        pulled = " / ".join(self.pulled) or "an image without a registry digest"
        expected = self.expected or "no digest for it"
        return (
            f"{self.image} is {pulled}, but the release manifest names {expected}"
            f"{' (its container already runs it)' if self.running else ''}"
        )


def _image_digests(image: str) -> list[str]:
    """
    The registry digests of a local ``NAME:TAG`` image under its own name.

    Docker records the digest a tag resolved to when it pulls it. There can be
    more than one: the same image, pushed twice, can get a second digest.
    """
    result = _run(
        ["docker", "image", "inspect", "--format", "{{json .RepoDigests}}", image]
    )
    if result.returncode != 0:
        return []
    name = image.rpartition(":")[0]
    references = [r.partition("@") for r in json.loads(result.stdout) or []]
    return [digest for repository, _, digest in references if repository == name]


def refused_images(
    images: dict[str, str], digests: dict[str, str]
) -> list[RefusedImage]:
    """
    The pulled ``images`` whose digest is not the one the manifest names.

    An image the manifest gives no digest, or docker reports none for, is
    refused too: neither shows that it is the release's.

    :param images: The container each ``NAME:TAG`` image is started in.
    :param digests: The manifest's ``images``: the digest of each image name.
    """
    refused = []
    for image, container in images.items():
        expected = digests.get(image.rpartition(":")[0])
        pulled = _image_digests(image)
        if expected not in pulled:
            try:
                running = not _image_changed(image, container)
            except subprocess.TimeoutExpired:
                running = False  # only worded in the refusal, which must stand
            refused.append(RefusedImage(image, expected, pulled, running))
    return refused


def withdraw_image(image: str, container: str) -> bool:
    """
    Take the local tag off a refused image. Returns True on success.

    A pull moves the tag at once, and the next `prod up` (every boot runs one)
    starts whatever the tag names. So the tag goes back to the image
    ``container`` runs when that was started from the same tag, and is removed
    otherwise. No container is touched.
    """
    try:
        result = _run(
            ["docker", "inspect", "--format", "{{.Image}} {{.Config.Image}}", container]
        )
        image_id, _, started_from = result.stdout.strip().partition(" ")
        if result.returncode == 0 and started_from == image:
            command = ["docker", "tag", image_id, image]
        else:
            command = ["docker", "image", "rm", image]
        # Removing a new image deletes its layers, which can take minutes.
        return _run(command, timeout=300).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def classify(image_changed: bool, migration_pending: bool) -> str:
    """
    Map the two signals to a classification. A pending migration always wins:
    it means downtime and therefore a maintenance window, regardless of which
    images changed.
    """
    if migration_pending:
        return "migration-update"
    if image_changed:
        return "fast-update"
    return "up-to-date"


def build_plan(
    *,
    target: str,
    backend_image: str,
    backend_container: str,
    frontend_image: str,
    frontend_container: str,
    pg_container: str,
    db_user: str,
    db_name: str,
    pull: bool = True,
    target_head: Optional[str] = None,
) -> UpdatePlan:
    """
    Classify the update to ``target`` without applying it.

    Pulls the target backend and frontend images (unless ``pull`` is False),
    determines the Alembic head the target release carries and the revision the
    live database has reached, and compares each running container's image
    against its pulled target.

    The target head comes from ``target_head`` when supplied (e.g. read from a
    release manifest), which avoids spawning a throwaway container; otherwise it
    is read out of the backend image.

    :raises PullError: if an image pull fails.
    :raises PreflightError: if the target migration head cannot be read, or the
        database or docker does not answer in time. The images are pulled by
        then, so the caller still has them to check.
    """
    if pull:
        for image in (backend_image, frontend_image):
            if not pull_image(image):
                raise PullError(f"Failed to pull image '{image}'")

    try:
        target_revision = target_head or image_alembic_head(backend_image)
        if target_revision is None:
            raise PreflightError(
                f"Could not read the Alembic head from image '{backend_image}'"
            )
        current_revision = db_current_revision(pg_container, db_user, db_name)
        image_changed = _image_changed(
            backend_image, backend_container
        ) or _image_changed(frontend_image, frontend_container)
    except subprocess.TimeoutExpired as e:
        # Not read as "migration pending", as an unreadable revision is: a slow
        # moment would turn a fast update into one that waits for its grace.
        raise PreflightError(
            f"Could not classify the update to '{target}': "
            f"'{' '.join(e.cmd[:2])}' did not answer within {e.timeout:g} s"
        ) from e
    migration_pending = current_revision != target_revision

    return UpdatePlan(
        target=target,
        classification=classify(image_changed, migration_pending),
        image_changed=image_changed,
        migration_pending=migration_pending,
        current_revision=current_revision,
        target_revision=target_revision,
    )
