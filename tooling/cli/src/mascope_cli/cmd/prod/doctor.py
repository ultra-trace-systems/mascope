"""
Data gathering for `mascope prod doctor` - one-glance operational status.

Collects cheap, local signals - container state, free disk, the recorded
pending update, backup freshness, the docker image footprint, and whether the
secret files are closed to everyone but their owner - into a structured
report. Read-only and network-free: it never pulls, never changes
anything, and is safe to run anytime or to poll from a monitor. All docker
interaction goes through the small ``_run`` seam so tests can stub it.

The command layer (``main.doctor``) resolves container names and paths from
config and passes them in; everything here takes its inputs explicitly so it is
straightforward to test without a live stack.
"""

import datetime
import os
import shlex
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

from mascope_cli.cmd import init as init_cmd
from mascope_cli.cmd.prod import auto_update
from mascope_cli.cmd.prod import units as prod_units


def _run(cmd: list[str], timeout: Optional[int] = 15) -> subprocess.CompletedProcess:
    """Run a command capturing output; never raises on non-zero exit."""
    return subprocess.run(
        cmd, capture_output=True, text=True, check=False, timeout=timeout
    )


# --- Containers ---


@dataclass
class ContainerHealth:
    """State of one stack container."""

    label: str
    name: str
    # running / exited / restarting / absent / unknown
    state: str
    # healthy / unhealthy / starting, or None when the container has no healthcheck
    health: Optional[str]

    @property
    def ok(self) -> bool:
        """Running, and healthy if it defines a healthcheck."""
        if self.state != "running":
            return False
        return self.health in (None, "healthy")


def container_health(label: str, name: str) -> ContainerHealth:
    """Inspect one container's run state and (optional) health status."""
    fmt = (
        "{{.State.Status}}|"
        "{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}"
    )
    result = _run(["docker", "inspect", "--format", fmt, name])
    if result.returncode != 0:
        return ContainerHealth(label, name, "absent", None)
    status, _, health = result.stdout.strip().partition("|")
    return ContainerHealth(
        label,
        name,
        status or "unknown",
        None if health in ("none", "") else health,
    )


# --- Version ---


@dataclass
class RunningImage:
    """The image tag one container was actually created from."""

    label: str
    # None when the container is absent, or pinned by digest rather than tag
    tag: Optional[str]


@dataclass
class VersionStatus:
    """What the deployment would deploy now versus what it is running."""

    # The tag `mascope prod up` would select (pin, release tag at HEAD, the
    # release a wheel install recorded, latest)
    expected: Optional[str]
    running: list[RunningImage]

    @property
    def drift(self) -> bool:
        """
        Whether a running container is on a different tag than the deployment
        would deploy.

        This is what a silent channel switch looks like from the outside: the
        deployment says one release (its checkout, or the release a wheel
        install recorded), the containers run another, and the next
        `up` (a reboot, a restart) moves the stack without anyone asking.
        """
        if not self.expected:
            return False
        return any(r.tag is not None and r.tag != self.expected for r in self.running)


def _image_tag(reference: str) -> Optional[str]:
    """
    Tag part of a docker image reference, or None when there is none.

    The registry host may carry a port (`host:5000/repo:tag`), so only the last
    path segment is inspected; a digest-pinned reference has no tag at all.
    """
    name = reference.rsplit("/", 1)[-1]
    if "@" in name:
        return None
    _, sep, tag = name.partition(":")
    return tag if sep else None


def running_image(label: str, name: str) -> RunningImage:
    """Read the image reference one container was created from."""
    result = _run(["docker", "inspect", "--format", "{{.Config.Image}}", name])
    if result.returncode != 0:
        return RunningImage(label, None)
    return RunningImage(label, _image_tag(result.stdout.strip()))


def version_status(
    expected: Optional[str], specs: list[tuple[str, str]]
) -> VersionStatus:
    """Compare the deploy tag against the tags the given containers run."""
    running = [running_image(label, name) for label, name in specs]
    return VersionStatus(expected=expected, running=running)


# --- Disk ---
#
# Besides the free space now, the doctor reports how fast each filesystem has
# been filling and when that pace would empty it. It does not keep a history
# of its own: tooling/disk-check.sh records one sample per filesystem every 15
# minutes, and the doctor reads that file and fits the same rates, so the two
# monitors agree on the pace.

_GIB = 1024**3

# Where tooling/disk-check.sh keeps its free-space history, under MASCOPE_PATH.
# One tab-separated line per filesystem per run: epoch seconds, available
# bytes, filesystem size in bytes, mount point.
DISK_HISTORY = Path(".runtime") / "disk-check" / "history.tsv"

# The rate windows in days, and the least history a rate needs before it is
# reported - both as disk-check.sh has them.
RATE_WINDOWS_DAYS = (7, 30)
MIN_HISTORY_DAYS = 1.0

# Flag a filesystem whose fill rate would take it below the free-space floor
# within this many days. Overridable via MASCOPE_DOCTOR_MIN_DAYS_TO_FLOOR; 0
# disables. Shorter than disk-check's 30-day warning on purpose: that timer is
# the early tier, and the doctor's disk monitor going down should mean act now.
DEFAULT_MIN_DAYS_TO_FLOOR = 7.0

# Exit code of `mascope prod doctor` when the stack is healthy but a filesystem
# is projected below its floor within the horizon. Not 1: the fleet playbooks
# gate on the doctor, and a disk that will be full next week is no reason to
# stop rolling a release out to the servers after it. Not 2 either, which is a
# usage error and what doctor-push.sh reads as "no doctor in this CLI".
EXIT_FILLING = 3


def min_days_to_floor() -> float:
    """Projection horizon for the doctor's disk flag (env-overridable)."""
    return auto_update.env_float(
        "MASCOPE_DOCTOR_MIN_DAYS_TO_FLOOR", DEFAULT_MIN_DAYS_TO_FLOOR
    )


@dataclass
class FillRate:
    """How fast a filesystem's used space grew over one window."""

    window_days: int
    # History the window actually holds; less than window_days while the
    # history is younger than the window.
    span_days: float
    # Positive while filling, negative while space is being freed.
    gb_per_day: float


@dataclass
class DiskUsage:
    """Free space on the filesystem holding a monitored path."""

    label: str
    path: str
    free_gb: Optional[float]
    free_pct: Optional[float]
    low: bool
    # The filesystem's mount point, as df and the disk-check history name it.
    mount: Optional[str] = None
    # Fill rates over the 7- and 30-day windows; empty until the disk-check
    # history holds a day of samples for this filesystem.
    rates: list[FillRate] = field(default_factory=list)
    # At the faster rate: days until below the floor and until full. None when
    # there is no rate or the filesystem is not filling.
    days_to_floor: Optional[float] = None
    days_to_full: Optional[float] = None
    # Projected below the floor within the horizon (min_days_to_floor).
    filling: bool = False


def read_disk_history(history: Path, mount: str) -> list[tuple[float, float]]:
    """
    ``(epoch seconds, used GiB)`` samples of one mount from the disk-check
    history. Used is size minus available, as disk-check.sh fits it, so a
    filesystem that was grown does not read as one that freed space. A missing
    or unreadable history is no samples; malformed lines are skipped.
    """
    try:
        text = history.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    samples = []
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) < 4 or parts[3] != mount:
            continue
        if not all(p.isascii() and p.isdigit() for p in parts[:3]):
            continue
        t, avail, size = (int(p) for p in parts[:3])
        samples.append((float(t), (size - avail) / _GIB))
    return samples


def fill_rates(
    samples: list[tuple[float, float]], now: float, used_gb: float
) -> list[FillRate]:
    """
    Least-squares growth of used space over each rate window.

    ``samples`` are ``(epoch seconds, used GiB)``; the current reading
    ``used_gb`` at ``now`` is added to them. Mirrors ``fill_trend`` in
    tooling/disk-check.sh: a slope over every sample in the window rather than
    a first-to-last difference, so one transient reading is not projected
    forward; a window is skipped until its history spans MIN_HISTORY_DAYS, and
    the 30-day window until it reaches a day past the 7-day one.
    """
    points = [((t - now) / 86400, used) for t, used in samples if t <= now]
    points.append((0.0, used_gb))
    rates = []
    for window in RATE_WINDOWS_DAYS:
        inside = [(t, u) for t, u in points if t >= -window]
        span = -min(t for t, _ in inside)
        if span < MIN_HISTORY_DAYS:
            continue
        if window != RATE_WINDOWS_DAYS[0] and span <= RATE_WINDOWS_DAYS[0] + 1:
            continue
        n = len(inside)
        st = sum(t for t, _ in inside)
        su = sum(u for _, u in inside)
        stt = sum(t * t for t, _ in inside)
        stu = sum(t * u for t, u in inside)
        denominator = n * stt - st * st
        if denominator <= 0:
            continue
        rates.append(FillRate(window, span, (n * stu - st * su) / denominator))
    return rates


def project(
    free_gb: float, floor_gb: float, rates: list[FillRate]
) -> tuple[Optional[float], Optional[float]]:
    """
    Days until below ``floor_gb`` and until full, at the faster of ``rates``.

    The faster rate is the cautious one: the 7-day rate catches an instrument
    that has just started a long run, the 30-day rate keeps a quiet week from
    hiding a disk that fills in bursts. ``(None, None)`` when there is no rate
    or the filesystem is not filling.
    """
    if not rates:
        return None, None
    rate = max(r.gb_per_day for r in rates)
    if rate <= 0:
        return None, None
    return max(free_gb - floor_gb, 0.0) / rate, free_gb / rate


def _mount_point(path: Path) -> str:
    """
    The mount point holding an existing ``path``, as disk-check.sh records it.

    That is column 6 of ``df -P``, asked of ``df`` itself: the history is keyed
    by that name, and an ``os.path.ismount`` walk names some mounts
    differently - a bind mount shares its parent's device, so the walk passes
    it by. The walk is only the fallback where ``df`` cannot answer.
    """
    try:
        result = _run(["df", "-P", str(path)])
    except (OSError, subprocess.SubprocessError):
        result = None
    if result is not None and result.returncode == 0:
        lines = result.stdout.splitlines()
        fields = lines[1].split() if len(lines) >= 2 else []
        if len(fields) >= 6:
            return fields[5]
    probe = Path(os.path.realpath(path))
    while not os.path.ismount(probe) and probe != probe.parent:
        probe = probe.parent
    return str(probe)


def disk_usage(
    label: str,
    path: Path,
    min_free_gb: float,
    *,
    history: Optional[Path] = None,
    min_days: float = 0.0,
    now: Optional[float] = None,
) -> DiskUsage:
    """
    Free space on ``path``'s filesystem, flagged ``low`` below ``min_free_gb``.

    With a disk-check ``history``, also its fill rates and projection, flagged
    ``filling`` when the floor is projected within ``min_days`` days.
    """
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        usage = shutil.disk_usage(probe)
    except OSError:
        return DiskUsage(label, str(path), None, None, False)
    free_gb = usage.free / _GIB
    free_pct = usage.free * 100 / usage.total if usage.total else 0.0
    disk = DiskUsage(
        label,
        str(path),
        free_gb,
        free_pct,
        free_gb < min_free_gb,
        mount=_mount_point(probe),
    )
    if history is None:
        return disk

    now = time.time() if now is None else now
    samples = read_disk_history(history, disk.mount)
    disk.rates = fill_rates(samples, now, (usage.total - usage.free) / _GIB)
    disk.days_to_floor, disk.days_to_full = project(free_gb, min_free_gb, disk.rates)
    disk.filling = (
        not disk.low
        and min_days > 0
        and disk.days_to_floor is not None
        and disk.days_to_floor < min_days
    )
    return disk


# --- Backups ---


@dataclass
class BackupStatus:
    """Local database-dump freshness."""

    count: int
    latest_age_hours: Optional[float]


def backup_status(
    backups_dir: Path, now: Optional[datetime.datetime] = None
) -> BackupStatus:
    """Count local dumps and the age of the newest, from mtimes."""
    now = now or datetime.datetime.now()
    if not backups_dir.exists():
        return BackupStatus(0, None)
    dumps = list(backups_dir.glob("*.dump"))
    if not dumps:
        return BackupStatus(0, None)
    newest = max(d.stat().st_mtime for d in dumps)
    return BackupStatus(len(dumps), (now.timestamp() - newest) / 3600)


# --- Updates ---


@dataclass
class UpdateStatus:
    """The recorded pending update and the last updater status line."""

    pending_version: Optional[str]
    pending_first_seen: Optional[str]
    last_status: Optional[str]
    # When the unattended apply of the pending release failed: --auto holds it.
    pending_failed_at: Optional[str] = None
    pending_kind: Optional[str] = None


def update_status(mascope_path: str) -> UpdateStatus:
    """Read the pending-update state file and the tail of the status log."""
    pending = auto_update.load_pending(mascope_path)
    log_path = auto_update.update_dir(mascope_path) / "status.log"
    last = None
    if log_path.exists():
        try:
            lines = [
                ln
                for ln in log_path.read_text(encoding="utf-8").splitlines()
                if ln.strip()
            ]
            last = lines[-1] if lines else None
        except OSError:
            last = None
    return UpdateStatus(
        pending_version=pending.version if pending else None,
        pending_first_seen=pending.first_seen_at if pending else None,
        last_status=last,
        pending_failed_at=pending.failed_at if pending else None,
        pending_kind=pending.kind if pending else None,
    )


# --- Images ---


@dataclass
class ImageFootprint:
    """Docker image count and disk footprint (from ``docker system df``)."""

    count: Optional[int]
    size: Optional[str]
    reclaimable: Optional[str]


def image_footprint() -> ImageFootprint:
    """Parse the Images row of ``docker system df``."""
    result = _run(
        [
            "docker",
            "system",
            "df",
            "--format",
            "{{.Type}}|{{.TotalCount}}|{{.Size}}|{{.Reclaimable}}",
        ]
    )
    if result.returncode != 0:
        return ImageFootprint(None, None, None)
    for line in result.stdout.splitlines():
        parts = line.split("|")
        if len(parts) >= 4 and parts[0].strip() == "Images":
            try:
                count = int(parts[1])
            except ValueError:
                count = None
            return ImageFootprint(count, parts[2].strip(), parts[3].strip())
    return ImageFootprint(None, None, None)


# --- Units ---

# The units that run a script of their own rather than the mascope executable.
SCRIPT_UNITS = ("mascope-disk-check.service", "mascope-update.service")


@dataclass
class UnitScript:
    """The script one installed unit runs, and whether it is still there."""

    unit: str
    # The script its ExecStart runs, or None when the unit names none.
    script: Optional[str]
    # in-place / venv / missing / absent (the unit is not installed).
    # venv: inside a Python environment, as in a hand-written or pre-release
    # unit that runs the copy bundled in the CLI's venv, which a reinstall of
    # the CLI or another Python minor moves. `units install` never writes
    # that; the unit still runs until the path moves, and re-running
    # `units install` points it at the copies in /usr/local/lib/mascope.
    state: str

    @property
    def ok(self) -> bool:
        """The unit can run its script, or is not installed at all."""
        return self.state != "missing"


def unit_script(unit_file: Path) -> UnitScript:
    """
    The script a unit's ``ExecStart`` runs: the argument after ``/bin/bash``,
    as `units install` writes it, else the command itself.
    """
    try:
        text = unit_file.read_text(encoding="utf-8")
    except OSError:
        return UnitScript(unit_file.name, None, "absent")
    script = None
    for line in text.splitlines():
        key, sep, value = line.strip().partition("=")
        if not sep or key.strip() != "ExecStart":
            continue
        try:
            argv = shlex.split(value)
        except ValueError:
            argv = value.split()
        if len(argv) > 1 and Path(argv[0]).name == "bash":
            script = argv[1]
        elif argv:
            script = argv[0]
    if script is None:
        return UnitScript(unit_file.name, None, "missing")
    path = Path(script)
    if not path.is_file():
        state = "missing"
    elif "site-packages" in path.parts:
        state = "venv"
    else:
        state = "in-place"
    return UnitScript(unit_file.name, script, state)


def unit_scripts(systemd_dir: Optional[Path] = None) -> list[UnitScript]:
    """The script each of :data:`SCRIPT_UNITS` runs, as installed."""
    directory = systemd_dir or prod_units.SYSTEMD_DIR
    return [unit_script(directory / name) for name in SCRIPT_UNITS]


def _installed_values(unit_file: Path) -> Optional[tuple[str, str]]:
    """
    The deploy account and the mascope executable an installed
    ``mascope.service`` was written with: its ``User=`` and the command of its
    ``ExecStart``. None when the unit is not installed or names neither.
    """
    try:
        text = unit_file.read_text(encoding="utf-8")
    except OSError:
        return None
    user = executable = None
    for line in text.splitlines():
        key, sep, value = line.strip().partition("=")
        if not sep:
            continue
        if key.strip() == "User":
            user = value.strip()
        elif key.strip() == "ExecStart":
            try:
                argv = shlex.split(value)
            except ValueError:
                argv = value.split()
            executable = argv[0] if argv else None
    if not user or not executable:
        return None
    return user, executable


def _differs(installed: Path, expected: bytes) -> bool:
    """
    Whether an installed file is not ``expected``: a missing one is, one that
    cannot be read is not (nothing can be said about it).
    """
    try:
        return installed.read_bytes() != expected
    except FileNotFoundError:
        return True
    except OSError:
        return False


def outdated_units(mascope_path: str, systemd_dir: Optional[Path] = None) -> list[str]:
    """
    The installed units and copied scripts that differ from what
    `mascope prod units install` would write now, as paths; empty when the
    units are not installed.

    An update moves the deployment to a newer release but leaves the units and
    the copies in /usr/local/lib/mascope as the release that installed them
    wrote them: they are root's, and the update runs without sudo. So the
    expected content is rendered from this release's templates (the
    checkout's, else the CLI's bundled ones), with the deploy account and the
    executable the installed ``mascope.service`` names, so that only a change
    of release reads as a difference. A unit or a copy this release adds and
    the host lacks is one too.
    """
    directory = systemd_dir or prod_units.SYSTEMD_DIR
    values = _installed_values(directory / "mascope.service")
    if values is None:
        return []
    user, executable = values
    home = Path(mascope_path).absolute()
    sources = prod_units.sources_for(home)
    try:
        rendered = prod_units.render(
            sources, user=user, mascope_bin=executable, home=home
        )
    except (OSError, ValueError):
        return []
    outdated = [
        str(directory / name)
        for name, text in rendered.items()
        if _differs(directory / name, text.encode("utf-8"))
    ]
    for name, target in prod_units.copied_scripts(sources).items():
        try:
            expected = sources.files[name].read_bytes()
        except OSError:
            continue
        if _differs(target, expected):
            outdated.append(str(target))
    return outdated


# --- Secrets ---


@dataclass
class UnreadableSecret:
    """
    A secret file the backend image cannot read, and who owns it.
    ``owner_bits_missing`` says its owner's own read bit is off too, which a
    ``chown`` leaves as it is.
    """

    path: str
    owner_uid: int
    owner_bits_missing: bool = False


def unreadable_secrets(mascope_path: str) -> list[UnreadableSecret]:
    """
    The home's secrets the published images, running as ``IMAGE_UID``, cannot
    read: those of a home made by another user, whose stack stops in db_init.
    """
    secrets_dir = Path(mascope_path) / ".runtime" / "secrets"
    return [
        UnreadableSecret(str(secrets_dir / name), owner, missing)
        for name, owner, missing in init_cmd.secrets_unreadable_by_image(secrets_dir)
    ]


@dataclass
class UnwritableDir:
    """
    A directory the backend image writes to and cannot, and who owns it.
    ``recursive`` marks the filestore, whose fix takes in the files in it.
    ``owner_bits_missing`` says its owner's own write or search bit is off
    too, which a ``chown`` leaves as it is. ``missing`` marks a filestore on
    a path of its own that does not exist, which Docker would create owned by
    root (``owner_uid`` 0).
    """

    path: str
    owner_uid: int
    recursive: bool = False
    owner_bits_missing: bool = False
    missing: bool = False


def unwritable_dirs(
    mascope_path: str, env: str = "default", filestore: Optional[Path] = None
) -> list[UnwritableDir]:
    """
    The directories the published images, running as ``IMAGE_UID``, write to
    and cannot: the env's filestore and logs, and the pre-migration dumps'
    (`init_cmd.dirs_unwritable_by_image`), and a filestore on a path of its
    own that does not exist yet.
    """
    return [
        UnwritableDir(
            str(d.path), d.owner_uid, d.recursive, d.owner_bits_missing, d.missing
        )
        for d in init_cmd.dirs_unwritable_by_image(Path(mascope_path), env, filestore)
    ]


# A secret open to group or others is the opposite failure. Compose mounts each file secret into its containers as the file is on the
# host, mode included. A secret file that group or others can read is readable
# by every user on the server and by every uid in the containers it is mounted
# into: a job run in the backend container under another uid reads the app's
# database password. `mascope init` and `mascope prod up` have written the
# secrets they generate 0600 since 1.15.0, but they never change an existing file,
# so a deployment set up before that, or whose secrets were made by hand at the
# umask, keeps them open until someone closes them. This is how it gets told.

SECRETS_DIR = Path(".runtime") / "secrets"

# Files kept in the secrets directory that hold nothing secret: the TLS
# certificate and the origin-pull CA are public by nature.
PUBLIC_SECRET_FILES = frozenset({"mascope.app.pem", "origin_pull_ca.pem"})

# The secrets the backend image reads, as the uid it runs as. Closed to their
# owner, these must be owned by that uid, or the backend can no longer read
# them.
BACKEND_SECRET_FILES = frozenset(init_cmd.IMAGE_READ_SECRETS)


@dataclass
class OpenSecret:
    """A secret file that group or others have some access to."""

    name: str
    # Permission bits in octal, e.g. "0644".
    mode: str
    uid: int
    # The owning account's name, or the uid when it has none on the host.
    owner: str


@dataclass
class SecretsStatus:
    """Whether the secret files are closed to everyone but their owner."""

    path: str
    # Why the files were not checked: no secrets directory, or no POSIX modes.
    # None once checked.
    skipped: Optional[str] = None
    open_files: list[OpenSecret] = field(default_factory=list)
    # The directory's mode, and whether group or others may write to it: add,
    # replace or delete a secret.
    dir_mode: Optional[str] = None
    dir_writable: bool = False
    # The uid the backend runs as, None when the backend is not running.
    backend_uid: Optional[int] = None
    # Open files the backend reads that are not owned by backend_uid: closed
    # where they are, the backend could not read them, so they need a chown
    # to that uid first.
    need_chown: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.open_files and not self.dir_writable


def _owner_name(uid: int) -> str:
    try:
        import pwd  # POSIX only; secrets_status skips the check elsewhere.

        return pwd.getpwuid(uid).pw_name
    except (ImportError, KeyError):
        return str(uid)


def backend_uid(name: str) -> Optional[int]:
    """The uid the backend container runs as, or None when it cannot say."""
    try:
        result = _run(["docker", "exec", name, "id", "-u"])
    except (OSError, subprocess.SubprocessError):
        return None
    out = result.stdout.strip()
    if result.returncode != 0 or not out.isdigit():
        return None
    return int(out)


def secrets_status(
    secrets_dir: Path, backend_container: Optional[str] = None
) -> SecretsStatus:
    """
    Find the secret files group or others can access, and whether the
    directory lets them add or replace one.

    Every file in ``secrets_dir`` counts except ``PUBLIC_SECRET_FILES``. Any
    group or other bit on a file is open, read or not: the fix is 0600.
    """
    status = SecretsStatus(path=str(secrets_dir))
    if os.name == "nt":
        status.skipped = "no POSIX file modes on this platform"
        return status
    try:
        dir_st = secrets_dir.stat()
        entries = sorted(secrets_dir.iterdir())
    except FileNotFoundError:
        status.skipped = "no secrets directory"
        return status
    except OSError as exc:
        status.skipped = f"cannot read the secrets directory ({exc.strerror})"
        return status

    dir_mode = dir_st.st_mode & 0o777
    status.dir_mode = f"{dir_mode:04o}"
    status.dir_writable = bool(dir_mode & 0o022)
    for entry in entries:
        if entry.name in PUBLIC_SECRET_FILES:
            continue
        try:
            st = entry.stat()
        except OSError:
            continue
        if not entry.is_file():
            continue
        mode = st.st_mode & 0o777
        if mode & 0o077:
            status.open_files.append(
                OpenSecret(entry.name, f"{mode:04o}", st.st_uid, _owner_name(st.st_uid))
            )

    if status.open_files and backend_container:
        status.backend_uid = backend_uid(backend_container)
    if status.backend_uid is not None:
        status.need_chown = [
            f.name
            for f in status.open_files
            if f.name in BACKEND_SECRET_FILES and f.uid != status.backend_uid
        ]
    return status


def _file_arg(name: str) -> str:
    """A file name as an argument no command reads as an option."""
    return f"./{name}" if name.startswith("-") else name


def secrets_fix(s: SecretsStatus) -> Optional[str]:
    """The shell command that closes what ``s`` found open, or None.

    Every path and name is quoted: the directory may be one others can
    write to, so a file name may be chosen by exactly who this check is
    about, and the operator runs the line as printed, often with sudo.
    """
    if s.ok or s.skipped:
        return None
    sudo = ["sudo"] if s.need_chown else []
    steps = [["cd", s.path]]
    if s.need_chown:
        # Root has to give the files away; once they are not the operator's,
        # root has to close them too.
        steps.append(
            [*sudo, "chown", str(s.backend_uid), *map(_file_arg, s.need_chown)]
        )
    if s.open_files:
        steps.append(
            [*sudo, "chmod", "600", *(_file_arg(f.name) for f in s.open_files)]
        )
    if s.dir_writable:
        steps.append([*sudo, "chmod", "go-w", "."])
    return " && ".join(shlex.join(step) for step in steps)


def _secrets_owner(s: SecretsStatus) -> Optional[str]:
    """Who runs the fix: root for a chown, else the files' one owner."""
    if s.need_chown:
        return "root"
    owners = {f.owner for f in s.open_files}
    return owners.pop() if len(owners) == 1 else None


# --- Report ---


@dataclass
class Report:
    """The full doctor report."""

    containers: list[ContainerHealth]
    versions: VersionStatus
    disks: list[DiskUsage]
    updates: UpdateStatus
    backups: BackupStatus
    images: ImageFootprint
    units: list[UnitScript] = field(default_factory=list)
    # Installed units and copied scripts this release would write otherwise.
    units_outdated: list[str] = field(default_factory=list)
    # Secrets the published images could not read. Flagged without failing
    # the report: an image built with its own MASCOPE_UID reads them as that.
    secrets_unreadable: list[UnreadableSecret] = field(default_factory=list)
    # Directories the published images could not write to, flagged without
    # failing the report for the same reason.
    dirs_unwritable: list[UnwritableDir] = field(default_factory=list)
    # Secret files group or others can access. Unlike an unreadable
    # secret, this fails the report: anyone on the server, and any uid in
    # the containers, can read them.
    secrets_open: SecretsStatus = field(
        default_factory=lambda: SecretsStatus(path="", skipped="not gathered")
    )

    @property
    def ok(self) -> bool:
        """
        Healthy stack, no version drift, no filesystem below its floor, no
        installed unit without its script, and no secret open to group or
        others (the remaining sections are info-only, a unit whose script
        is inside a venv is flagged but still runs, so does a unit or a
        copied script an older release wrote, so do secrets the published
        images could not read, and a filesystem that is only projected to
        reach its floor is a warning - see ``filling``).
        """
        return (
            all(c.ok for c in self.containers)
            and not self.versions.drift
            and not any(d.low for d in self.disks)
            and all(u.ok for u in self.units)
            and self.secrets_open.ok
        )

    @property
    def filling(self) -> bool:
        """A filesystem is projected below its floor within the horizon."""
        return any(d.filling for d in self.disks)

    @property
    def exit_code(self) -> int:
        """0 healthy, 1 unhealthy, EXIT_FILLING healthy but a disk is filling."""
        if not self.ok:
            return 1
        return EXIT_FILLING if self.filling else 0

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "filling": self.filling,
            "containers": [asdict(c) for c in self.containers],
            # drift is derived, so asdict() does not carry it
            "versions": {**asdict(self.versions), "drift": self.versions.drift},
            "disks": [asdict(d) for d in self.disks],
            "updates": asdict(self.updates),
            "backups": asdict(self.backups),
            "images": asdict(self.images),
            "units": [asdict(u) for u in self.units],
            "units_outdated": list(self.units_outdated),
            "secrets_unreadable": [asdict(s) for s in self.secrets_unreadable],
            "dirs_unwritable": [asdict(d) for d in self.dirs_unwritable],
            # ok and the fix are derived, so asdict() does not carry them
            "secrets_open": {
                **asdict(self.secrets_open),
                "ok": self.secrets_open.ok,
                "fix": secrets_fix(self.secrets_open),
            },
        }


def build_report(
    *,
    mascope_path: str,
    container_specs: list[tuple[str, str]],
    versioned_specs: list[tuple[str, str]],
    expected_version: Optional[str],
    disk_specs: list[tuple[str, Path]],
    backups_dir: Path,
    min_free_gb: float,
    secrets_dir: Optional[Path] = None,
    backend_container: Optional[str] = None,
    disk_history: Optional[Path] = None,
    min_days_to_floor: float = 0.0,
    systemd_dir: Optional[Path] = None,
    now: Optional[datetime.datetime] = None,
    env_name: str = "default",
    filestore: Optional[Path] = None,
) -> Report:
    """
    Assemble the report from injected container names and paths.

    ``env_name`` and ``filestore`` name the env the stack runs and where its
    filestore is, when that is a path of its own: the directories the images
    write to are checked there.
    """
    stamp = now.timestamp() if now else None
    disks = [
        disk_usage(
            label,
            path,
            min_free_gb,
            history=disk_history,
            min_days=min_days_to_floor,
            now=stamp,
        )
        for label, path in disk_specs
    ]
    return Report(
        containers=[container_health(label, name) for label, name in container_specs],
        versions=version_status(expected_version, versioned_specs),
        disks=disks,
        updates=update_status(mascope_path),
        backups=backup_status(backups_dir, now=now),
        images=image_footprint(),
        units=unit_scripts(systemd_dir),
        units_outdated=outdated_units(mascope_path, systemd_dir),
        secrets_unreadable=unreadable_secrets(mascope_path),
        dirs_unwritable=unwritable_dirs(mascope_path, env_name, filestore),
        secrets_open=secrets_status(
            secrets_dir or Path(mascope_path) / SECRETS_DIR, backend_container
        ),
    )


# --- Text rendering ---


def _container_word(c: ContainerHealth) -> str:
    if c.state == "running":
        return c.health or "running"
    return c.state


def _version_line(v: VersionStatus) -> str:
    """One line on the deployed release, spelling out any drift."""
    expected = v.expected or "unknown"
    tagged = [r for r in v.running if r.tag is not None]
    if not tagged:
        return f"{expected} (no versioned container running)"
    if not v.drift:
        return expected
    running = " · ".join(f"{r.label} {r.tag}" for r in tagged)
    return f"{running}  DRIFT (this deployment deploys {expected})"


def _age_word(hours: Optional[float]) -> str:
    if hours is None:
        return "unknown"
    if hours < 1:
        return f"{int(hours * 60)}m ago"
    if hours < 48:
        return f"{int(hours)}h ago"
    return f"{int(hours / 24)}d ago"


def _days_word(days: float) -> str:
    """A projection in days, worded as disk-check.sh words it."""
    if days < 1:
        return "<1 day"
    if days < 1.5:
        return "~1 day"
    if days > 3650:
        return ">10 years"
    return f"~{days:.0f} days"


def _disk_line(d: DiskUsage, label: str) -> str:
    """One filesystem: free space, then its fill rates and projection."""
    if d.free_gb is None:
        return f"{label} n/a"
    parts = [f"{label} {d.free_gb:.0f} GiB / {d.free_pct:.0f}% free"]
    if d.rates:
        parts.append(
            ", ".join(
                f"{r.gb_per_day:+.1f} GiB/day ({r.span_days:.0f}d)" for r in d.rates
            )
        )
        if d.days_to_full is None:
            parts.append("not filling")
        else:
            parts.append(f"full in {_days_word(d.days_to_full)}")
    flag = "  LOW" if d.low else "  FILLING" if d.filling else ""
    return " · ".join(parts) + flag


def _units_line(units: list[UnitScript], outdated: list[str]) -> str:
    """
    The units' scripts: in place, or which unit lost or may lose its own, and
    which installed files an older release wrote.
    """
    installed = [u for u in units if u.state != "absent"]
    if not installed and not outdated:
        return "not installed"
    flagged = [u for u in installed if u.state in ("venv", "missing")]
    if not flagged and not outdated:
        return "scripts in place"
    parts = []
    for u in flagged:
        if u.state == "missing":
            parts.append(f"{u.unit} cannot find {u.script or 'its script'}  MISSING")
        else:
            parts.append(f"{u.unit} runs {u.script} inside a venv  STALE")
    if outdated:
        names = ", ".join(Path(p).name for p in outdated)
        parts.append(f"{names} not as this release writes them  OUTDATED")
    return " · ".join(parts) + " · re-run 'mascope prod units install'"


def _image_owner_lines(
    unreadable: list[UnreadableSecret], unwritable: list[UnwritableDir]
) -> list[str]:
    """
    The secrets the images cannot read and the directories they cannot write
    to, each with its owner, then the one command that fixes exactly those
    (`init_cmd.image_owner_fix`, the one `mascope init` and `prod up` name).
    A path the images' own uid owns is closed by its own permission bits, and
    its row says so; so does the row of a path another uid owns whose owner
    bits are closed too, as the fix gives those back with the ``chown``.
    A filestore on a path of its own that does not exist has a row of its
    own, and the fix makes it before giving it to that uid. Empty when there
    are none.
    """
    if not unreadable and not unwritable:
        return []
    uid = init_cmd.IMAGE_UID
    lines = []
    other_secrets = [s for s in unreadable if s.owner_uid != uid]
    own_secrets = [s for s in unreadable if s.owner_uid == uid]
    for group, closed in (
        ([s for s in other_secrets if not s.owner_bits_missing], ""),
        (
            [s for s in other_secrets if s.owner_bits_missing],
            ", and whose own permission bits withhold the read too",
        ),
    ):
        if not group:
            continue
        names = ", ".join(Path(s.path).name for s in group)
        owners = ", ".join(sorted({str(s.owner_uid) for s in group}))
        lines.append(
            f"{names} owned by uid {owners}, unreadable to uid {uid} the "
            f"published images run as{closed}  UNREADABLE"
        )
    if own_secrets:
        names = ", ".join(Path(s.path).name for s in own_secrets)
        lines.append(
            f"{names} owned by uid {uid} the published images run as, whose own "
            "permission bits withhold the read  UNREADABLE"
        )
    present = [d for d in unwritable if not d.missing]
    other_dirs = [d for d in present if d.owner_uid != uid]
    own_dirs = [d for d in present if d.owner_uid == uid]
    for d in unwritable:
        if d.missing:
            lines.append(
                f"{d.path} does not exist (mount its volume first if it has one): "
                f"Docker would create it owned by root, not writable by uid {uid} "
                f"the published images run as  MISSING"
            )
    for group, closed in (
        ([d for d in other_dirs if not d.owner_bits_missing], ""),
        (
            [d for d in other_dirs if d.owner_bits_missing],
            ", and whose own permission bits withhold the write too",
        ),
    ):
        if not group:
            continue
        dirs = ", ".join(d.path for d in group)
        owners = ", ".join(sorted({str(d.owner_uid) for d in group}))
        lines.append(
            f"{dirs} owned by uid {owners}, not writable by uid {uid} the "
            f"published images run as{closed}  UNWRITABLE"
        )
    if own_dirs:
        dirs = ", ".join(d.path for d in own_dirs)
        lines.append(
            f"{dirs} owned by uid {uid} the published images run as, whose own "
            "permission bits withhold the write  UNWRITABLE"
        )
    fix = init_cmd.image_owner_fix(
        [(Path(s.path), s.owner_uid, s.owner_bits_missing) for s in unreadable],
        [
            init_cmd.UnwritableDir(
                Path(d.path), d.owner_uid, d.recursive, d.owner_bits_missing, d.missing
            )
            for d in unwritable
        ],
    )
    lines.append(
        f"fix: {fix} (an image built with another MASCOPE_UID reads and writes "
        "as that uid)"
    )
    return lines


def _secrets_lines(report: Report) -> list[str]:
    """
    The Secrets rows: open secrets and the fix first, then secrets the images
    cannot read and directories they cannot write to, with their fix, else one
    line saying all is fine.
    """
    s = report.secrets_open
    lines = []
    if not s.ok and not s.skipped:
        found = [f"{f.name} {f.mode}" for f in s.open_files]
        if s.dir_writable:
            found.append(f"directory {s.dir_mode}")
        lines.append("OPEN to group/others · " + ", ".join(found))
        owner = _secrets_owner(s)
        lines.append(f"fix{f', as {owner}' if owner else ''}: {secrets_fix(s)}")
        if s.backend_uid is None and any(
            f.name in BACKEND_SECRET_FILES for f in s.open_files
        ):
            # Without the backend's uid the fix cannot say whether a chown is
            # needed, and a closed file the backend does not own stops it.
            lines.append(
                "the backend's secrets must be owned by the uid its image runs "
                f"as ({init_cmd.IMAGE_UID} unless built with MASCOPE_UID)"
            )
    lines += _image_owner_lines(report.secrets_unreadable, report.dirs_unwritable)
    if lines:
        return lines
    readable = f"readable by uid {init_cmd.IMAGE_UID}, its directories writable"
    if s.skipped:
        # A report built without gathering the modes has no path to name.
        note = f" · modes not checked ({s.skipped})" if s.path else ""
        return [readable + note]
    return [f"{readable} · owner-only"]


def format_text(report: Report) -> str:
    """Render the report as an aligned, human-readable block."""
    lines = []

    stack = " · ".join(f"{c.label} {_container_word(c)}" for c in report.containers)
    lines.append(("Stack", stack))

    lines.append(("Version", _version_line(report.versions)))

    # One row per filesystem, naming every monitored path on it: the state,
    # the filestore and docker usually share one, and three identical rows
    # would bury the one that differs.
    rows: dict = {}
    for d in report.disks:
        key = d.mount if d.mount is not None and d.free_gb is not None else id(d)
        rows.setdefault(key, []).append(d)
    for i, same in enumerate(rows.values()):
        label = ", ".join(d.label for d in same)
        lines.append(("Disk" if i == 0 else "", _disk_line(same[0], label)))

    u = report.updates
    if u.pending_version and u.pending_failed_at:
        lines.append(
            (
                "Updates",
                f"{u.pending_kind} update {u.pending_version} failed to apply at "
                f"{u.pending_failed_at}; held - confirm to retry",
            )
        )
    elif u.pending_version:
        lines.append(
            (
                "Updates",
                f"{u.pending_kind or 'migration'} update {u.pending_version} "
                f"pending (first seen {u.pending_first_seen})",
            )
        )
    else:
        lines.append(("Updates", "no pending migration recorded"))

    b = report.backups
    if b.count == 0:
        lines.append(("Backups", "no local dumps found"))
    else:
        lines.append(
            (
                "Backups",
                f"{b.count} local dump(s) · newest {_age_word(b.latest_age_hours)}",
            )
        )

    im = report.images
    if im.count is None:
        lines.append(("Images", "(docker unavailable)"))
    else:
        lines.append(
            ("Images", f"{im.count} images · {im.size} ({im.reclaimable} reclaimable)")
        )

    lines.append(("Units", _units_line(report.units, report.units_outdated)))
    for i, value in enumerate(_secrets_lines(report)):
        lines.append(("Secrets" if i == 0 else "", value))

    header = {0: "OK", 1: "ATTENTION", EXIT_FILLING: "WARNING"}[report.exit_code]
    body = "\n".join(f"{label.ljust(9)}{value}" for label, value in lines)
    return f"[{header}]\n{body}"
