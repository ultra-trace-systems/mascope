"""
Automated update orchestration for `mascope prod update --auto`.

Runs unattended (e.g. from a systemd timer). It resolves the newest pinned
release, classifies it with the preflight, and acts by classification:

- up-to-date: nothing to do.
- fast update (new images, no migration): apply it inside the maintenance
  window, guarded by a post-apply health check. On failure it alerts and
  stops - it never rolls back automatically (an operator decides).
- migration update (downtime): do NOT apply unattended. Record it as a pending
  update and notify, so a human can schedule the window. Applying migration
  updates on confirmation or after a grace period is handled separately.

On a wheel install, which deploys only its CLI's release, an update that is
due to apply to a newer release is handed over instead: the run names the
release's CLI and exits ``AUTO_INSTALL_CLI``, for the unit to install it and
run again as a new process.

Finding the latest release and downloading its manifest use the public GitHub
REST API over plain HTTPS - no token and no ``gh`` needed, since the repository
and its release assets are public. A nightly timer stays well within the
anonymous rate limit. Both calls go through small seams that tests stub.
"""

import datetime
import http.client
import json
import math
import os
import shutil
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from loguru import logger

from mascope_cli.cmd.prod.release_manifest import MANIFEST_FILENAME


# Exit codes for the --auto run, chosen so a timer/monitor can distinguish
# "handled" from "needs a human" from "broken" without parsing output.
AUTO_OK = 0  # nothing to do, or a fast update applied cleanly
AUTO_MIGRATION_PENDING = 30  # a migration update was recorded + notified
AUTO_ERROR = 2  # discovery, apply, or health check failed
# A wheel install's update is due, and only the newest release's own CLI can
# apply it: install the CLI `cli_handover_path` names, then run --auto again as
# a new process. Never the running process itself (see cli_drift).
AUTO_INSTALL_CLI = 40


@dataclass
class PendingUpdate:
    """
    A migration update seen but not yet applied, or an update that failed.

    A fast update is applied as soon as it is seen and leaves no record, unless
    its apply fails: then it is recorded too (``kind="fast"``), so the failure
    has somewhere to live.
    """

    version: str
    alembic_head: str
    first_seen_at: str
    # Postpone auto-apply until this local ISO timestamp (set by a snooze).
    snooze_until: Optional[str] = None
    # Operator/customer confirmed: apply at the next window without waiting out
    # the grace period.
    confirmed: bool = False
    # When an unattended apply of this release failed its health check (local
    # ISO timestamp). `--auto` holds the release from then on, so a manual
    # rollback is not undone at the next window; a confirm clears it.
    failed_at: Optional[str] = None
    # "migration" or "fast": which update this is, for the wording only.
    kind: str = "migration"

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "alembic_head": self.alembic_head,
            "first_seen_at": self.first_seen_at,
            "snooze_until": self.snooze_until,
            "confirmed": self.confirmed,
            "failed_at": self.failed_at,
            "kind": self.kind,
        }

    def snoozed(self, now: datetime.datetime) -> bool:
        """Whether a snooze is in force at ``now``."""
        return bool(self.snooze_until) and now < datetime.datetime.fromisoformat(
            self.snooze_until
        )


def _now() -> datetime.datetime:
    """Current local time (seam for tests)."""
    return datetime.datetime.now()


def update_dir(mascope_path: str) -> Path:
    """Directory holding the updater's state and status log."""
    return Path(mascope_path) / ".runtime" / "update"


# --- Maintenance window ---


def parse_window(spec: Optional[str]) -> Optional[tuple[int, int]]:
    """
    Parse a ``"HH-HH"`` local-hour maintenance window (e.g. ``"2-5"``).

    Returns None when ``spec`` is empty (meaning "no restriction - any time").

    :raises ValueError: if the spec is malformed or hours are out of range.
    """
    if not spec:
        return None
    try:
        start_s, end_s = spec.split("-", 1)
        start, end = int(start_s), int(end_s)
    except ValueError:
        # The re-raised message fully describes the parse failure; suppress the
        # implicit "During handling of the above exception" chaining noise.
        raise ValueError(
            f"Invalid window '{spec}' - expected 'HH-HH' (e.g. '2-5')"
        ) from None
    for h in (start, end):
        if not 0 <= h <= 23:
            raise ValueError(f"Window hour {h} out of range 0-23")
    return start, end


def in_window(now: datetime.datetime, window: Optional[tuple[int, int]]) -> bool:
    """
    Whether ``now`` falls in the window. A window that wraps midnight
    (start > end, e.g. 22-3) is handled. None means always allowed.
    """
    if window is None:
        return True
    start, end = window
    hour = now.hour
    if start <= end:
        return start <= hour < end
    # Wraps midnight: in-window if at/after start OR before end.
    return hour >= start or hour < end


# --- Pending-update state ---


def load_pending(mascope_path: str) -> Optional[PendingUpdate]:
    """Load the recorded pending update, or None if there is none."""
    path = update_dir(mascope_path) / "state.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8")).get("pending")
    except (OSError, json.JSONDecodeError) as error:
        # A corrupt state file must not crash the CLI, but silently forgetting
        # a pending migration update on a prod host would be worse - say so.
        logger.warning(f"Ignoring unreadable auto-update state {path}: {error}")
        return None
    if not data:
        return None
    return PendingUpdate(
        version=data["version"],
        alembic_head=data["alembic_head"],
        first_seen_at=data["first_seen_at"],
        snooze_until=data.get("snooze_until"),
        confirmed=data.get("confirmed", False),
        failed_at=data.get("failed_at"),
        kind=data.get("kind", "migration"),
    )


def save_pending(mascope_path: str, pending: PendingUpdate) -> None:
    """
    Persist the pending update, creating the update dir if needed.

    Written via a temp file and an atomic replace: `load_pending` treats an
    unparseable file as "nothing pending", so a reader catching this write
    half-done (a doctor cron overlapping an update) would silently forget a
    pending migration rather than report it.
    """
    d = update_dir(mascope_path)
    d.mkdir(parents=True, exist_ok=True)
    path = d / "state.json"
    tmp = path.parent / f".{path.name}.{os.getpid()}.tmp"
    try:
        tmp.write_text(
            json.dumps({"pending": pending.to_dict()}, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp, path)  # atomic on POSIX and Windows
    finally:
        tmp.unlink(missing_ok=True)


def clear_pending(mascope_path: str) -> None:
    """Remove any recorded pending update."""
    path = update_dir(mascope_path) / "state.json"
    if path.exists():
        path.unlink()


def record_pending(mascope_path: str, version: str, alembic_head: str) -> PendingUpdate:
    """
    Record ``version`` as pending, preserving ``first_seen_at`` if the same
    version was already pending (so the grace clock is not reset each tick).
    """
    existing = load_pending(mascope_path)
    if existing is not None and existing.version == version:
        return existing
    pending = PendingUpdate(
        version=version,
        alembic_head=alembic_head,
        first_seen_at=_now().replace(microsecond=0).isoformat(),
    )
    save_pending(mascope_path, pending)
    return pending


def snooze_pending(mascope_path: str, days: int) -> Optional[PendingUpdate]:
    """
    Postpone auto-apply of the pending update by ``days``. Returns the updated
    record, or None if there is nothing pending.
    """
    pending = load_pending(mascope_path)
    if pending is None:
        return None
    pending.snooze_until = (
        (_now() + datetime.timedelta(days=days)).replace(microsecond=0).isoformat()
    )
    # Snoozing overrides a prior confirmation - the operator changed their mind.
    pending.confirmed = False
    save_pending(mascope_path, pending)
    return pending


def confirm_pending(mascope_path: str) -> Optional[PendingUpdate]:
    """
    Mark the pending update confirmed so it applies at the next window without
    waiting out the grace period. A failed apply is cleared too, so a release
    held after one is retried once. Returns the updated record, or None if
    there is nothing pending.
    """
    pending = load_pending(mascope_path)
    if pending is None:
        return None
    pending.confirmed = True
    pending.snooze_until = None
    pending.failed_at = None
    save_pending(mascope_path, pending)
    return pending


def record_failure(
    mascope_path: str, version: str, alembic_head: str, kind: str
) -> PendingUpdate:
    """
    Record that applying ``version`` failed its health check.

    The pending record of that release keeps its ``first_seen_at``; a fast
    update, which has none, gets one of its own. The confirmation is spent:
    retrying takes a new one.
    """
    pending = load_pending(mascope_path)
    if pending is None or pending.version != version:
        pending = PendingUpdate(
            version=version,
            alembic_head=alembic_head,
            first_seen_at=_now().replace(microsecond=0).isoformat(),
            kind=kind,
        )
    pending.failed_at = _now().replace(microsecond=0).isoformat()
    pending.confirmed = False
    save_pending(mascope_path, pending)
    return pending


def should_apply_migration(
    pending: PendingUpdate,
    now: datetime.datetime,
    grace_days: int,
    window: Optional[tuple[int, int]],
) -> bool:
    """
    Decide whether a pending migration update may be applied unattended now.

    True only when inside the maintenance window, not snoozed, and not held
    after a failed apply, and either the operator confirmed it or its grace
    period has elapsed since it was first seen.
    """
    if not in_window(now, window):
        return False
    if pending.failed_at:
        return False
    if pending.snoozed(now):
        return False
    if pending.confirmed:
        return True
    grace_deadline = datetime.datetime.fromisoformat(
        pending.first_seen_at
    ) + datetime.timedelta(days=grace_days)
    return now >= grace_deadline


def cli_handover_path(mascope_path: str) -> Path:
    """
    The file naming the CLI to install after an ``AUTO_INSTALL_CLI`` exit.

    One line, the requirement to pass to ``uv tool install`` (for example
    ``mascope-cli==2026.11.2``), rewritten by every run that exits so. Read it
    only after such an exit: other runs leave it as it was.
    """
    return update_dir(mascope_path) / "cli-to-install"


def record_cli_handover(mascope_path: str, requirement: str) -> None:
    """Write ``requirement`` to `cli_handover_path`, atomically."""
    path = cli_handover_path(mascope_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".tmp.{path.name}")
    temp.write_text(requirement + "\n", encoding="utf-8")
    os.replace(temp, path)


def record_status(mascope_path: str, message: str) -> None:
    """Append a timestamped line to the updater's status log."""
    d = update_dir(mascope_path)
    d.mkdir(parents=True, exist_ok=True)
    stamp = _now().replace(microsecond=0).isoformat()
    with (d / "status.log").open("a", encoding="utf-8") as fh:
        fh.write(f"{stamp} {message}\n")


# --- docker command runner (used by the health check) ---


def _run(cmd: list[str], timeout: Optional[int] = 30) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, capture_output=True, text=True, check=False, timeout=timeout
    )


# --- Disk space guard ---
#
# An update that fills the disk while pulling image layers is worse than no
# update: a full filesystem can wedge Postgres and take the whole stack down.
# Before pulling, refuse when the filesystem backing the docker image store is
# below a floor of free space. This is a guard, not a cleanup - the operator
# frees space (old images are pruned automatically after a successful deploy).

# Minimum free GiB required before pulling update images. Overridable via
# MASCOPE_UPDATE_MIN_FREE_GB; the default clears a typical backend+frontend
# image pair with headroom.
DEFAULT_MIN_FREE_GB = 5.0


def env_float(name: str, default: float) -> float:
    """
    A non-negative number from the environment variable ``name``, else
    ``default``.

    Unset, empty, unparsable, negative and non-finite values all fall back:
    ``float()`` accepts "nan" and "inf", and either would quietly turn a
    threshold off or on for every disk.
    """
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if math.isfinite(value) and value >= 0 else default


def min_free_gb() -> float:
    """Minimum free GiB required before an update may pull (env-overridable)."""
    return env_float("MASCOPE_UPDATE_MIN_FREE_GB", DEFAULT_MIN_FREE_GB)


def docker_root() -> Path:
    """
    Filesystem path where docker stores image layers (its data-root).

    Pulled layers land here, so this is the partition an update can fill. Read
    from ``docker info``; falls back to the stock ``/var/lib/docker`` when it
    cannot be determined (docker unreachable), which is where layers live on a
    default install anyway.
    """
    result = _run(["docker", "info", "--format", "{{.DockerRootDir}}"])
    root = result.stdout.strip() if result.returncode == 0 else ""
    return Path(root) if root else Path("/var/lib/docker")


def free_gb(path: Path) -> Optional[float]:
    """
    Free space in GiB on the filesystem holding ``path``.

    Walks up to the nearest existing ancestor so a data-root that does not exist
    yet still resolves to its mount point. Returns None if it cannot be measured
    (an unmeasurable disk must never block an update).
    """
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        return shutil.disk_usage(probe).free / (1024**3)
    except OSError as error:
        # The precheck is skipped when this returns None - leave a trace
        logger.warning(f"Could not measure free disk space at {probe}: {error}")
        return None


def disk_precheck() -> Optional[str]:
    """
    Guard run before pulling update images.

    Returns a human-readable error message when free space on the docker image
    store is below the configured minimum, or None when there is enough room (or
    it cannot be measured).
    """
    root = docker_root()
    free = free_gb(root)
    if free is None:
        return None
    threshold = min_free_gb()
    if free < threshold:
        return (
            f"Only {free:.1f} GiB free on {root} (docker image store); need at "
            f"least {threshold:.0f} GiB to pull update images safely. Free disk "
            "space and retry (MASCOPE_UPDATE_MIN_FREE_GB tunes the floor; see "
            "docs/maintaining.md)."
        )
    return None


# --- GitHub release discovery (public, tokenless HTTPS) ---

_GITHUB_API = "https://api.github.com"
# GitHub rejects API requests that send no User-Agent.
_HTTP_HEADERS = {"User-Agent": "mascope-cli", "Accept": "application/vnd.github+json"}


def _http_get_json(url: str, timeout: int = 30) -> dict:
    """GET ``url`` and parse the JSON body. Raises on transport/parse errors."""
    request = urllib.request.Request(url, headers=_HTTP_HEADERS)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def _http_download(url: str, dest: Path, timeout: int = 30) -> None:
    """Download ``url`` to ``dest``. Raises on transport errors."""
    request = urllib.request.Request(url, headers=_HTTP_HEADERS)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        with dest.open("wb") as fh:
            shutil.copyfileobj(response, fh)


def latest_release_tag(repo: str) -> Optional[str]:
    """
    Newest published release tag for ``repo`` (e.g. ``v1.4.0``), read from the
    public GitHub REST API without authentication.

    ``/releases/latest`` is the newest release that is neither a draft nor a
    **pre-release**, which is what keeps an unattended update from ever moving
    a deployment onto a ``vX.Y.Z-rc.N``: a pre-release is opt-in, reached only
    by pinning it or checking its tag out. Do not swap this for the releases
    *list* endpoint, whose first entry is simply the most recent release of any
    kind.

    Returns None if it cannot be determined (no releases, no network).
    """
    try:
        data = _http_get_json(f"{_GITHUB_API}/repos/{repo}/releases/latest")
    except (urllib.error.URLError, OSError, ValueError):
        return None
    tag = data.get("tag_name")
    return tag or None


class ManifestUnavailable(Exception):
    """A release's manifest exists, or may, but could not be fetched."""


def download_manifest(repo: str, tag: str, dest_dir: Path) -> Optional[Path]:
    """
    Download the release's manifest asset into ``dest_dir``. Returns the path,
    or None if no release ``tag`` exists or it has no manifest asset (releases
    predating the manifest).

    :raises ManifestUnavailable: The release or its manifest could not be
        fetched (no network, a cut-off answer, a rate limit, a server
        error), so whether it has one is not known.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    try:
        release = _http_get_json(f"{_GITHUB_API}/repos/{repo}/releases/tags/{tag}")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise ManifestUnavailable(f"reading release {tag} of '{repo}': {e}") from e
    except (OSError, http.client.HTTPException, ValueError) as e:
        raise ManifestUnavailable(f"reading release {tag} of '{repo}': {e}") from e

    asset_url = next(
        (
            asset.get("browser_download_url")
            for asset in release.get("assets", [])
            if asset.get("name") == MANIFEST_FILENAME
        ),
        None,
    )
    if not asset_url:
        return None

    path = dest_dir / MANIFEST_FILENAME
    try:
        _http_download(asset_url, path)
    except (OSError, http.client.HTTPException) as e:
        raise ManifestUnavailable(f"downloading {tag}'s manifest: {e}") from e
    if not path.exists():
        raise ManifestUnavailable(f"downloading {tag}'s manifest: nothing written")
    return path


# --- Health check ---


def health_status(container: str) -> Optional[str]:
    """Docker health status of a container (healthy/starting/unhealthy), or None."""
    result = _run(
        ["docker", "inspect", "--format", "{{.State.Health.Status}}", container]
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def lacks_healthcheck(container: str) -> bool:
    """
    Whether ``container`` exists and was created without a healthcheck.

    False when docker cannot inspect it: a container that is not there is one
    to wait for and report, not one to pass over.
    """
    result = _run(
        [
            "docker",
            "inspect",
            "--format",
            "{{if .Config.Healthcheck}}yes{{else}}no{{end}}",
            container,
        ]
    )
    return result.returncode == 0 and result.stdout.strip() == "no"


#: How long to wait for the backend to report healthy: as long as its compose
#: healthcheck lets a start take before calling it unhealthy, the start period
#: and then five failed probes ten seconds apart. A start seeds what Mascope
#: ships before the backend listens, and the first start that lacks an
#: ionization mechanism builds its ions for the whole library, so waiting less
#: would report a start that is only slow as one needing intervention. Pinned
#: against the compose file by the tests. The frontend, whose own check calls it
#: unhealthy far sooner, is given the same.
HEALTHY_TIMEOUT_S = 360


def wait_healthy(
    container: str, timeout: int = HEALTHY_TIMEOUT_S, interval: int = 5
) -> bool:
    """
    Poll ``container`` until it reports healthy or ``timeout`` seconds elapse.

    A container without a healthcheck (status None) is treated as not-healthy
    here; callers ask `lacks_healthcheck` first of one that may have none.
    """
    deadline = _now() + datetime.timedelta(seconds=timeout)
    while _now() < deadline:
        if health_status(container) == "healthy":
            return True
        _sleep(interval)
    return health_status(container) == "healthy"


def _sleep(seconds: int) -> None:
    """Sleep seam (overridden in tests to avoid real waits)."""
    import time

    time.sleep(seconds)
