"""The assignment bench: one persistent instance holding fixed sample sets.

    bench.py init <manifest> [--ref REF] [--rebuild] [--checkout DIR] [--keep-running] [--wait]
    bench.py reference --pin vX.Y.Z [--settings FILE] [--reinstall] [--jobs N] [--set NAME ...] [--wait]
    bench.py run <ref> [--sets A,D,...] [--decoys] [--batch] [--baseline] [--config JSON | --config-file PATH] [--post PR] [--fresh] [--no-wait] [--jobs N] [--budget-min M] [--run-limit-min M] [--pass-limit-min M] [--workers N]
    bench.py baseline [CARD]
    bench.py review [--sets A,D,...] [--top N] | --record SHEET [--recalibrate] [--wait]
    bench.py post <ref> --pr N
    bench.py status
    bench.py inspect
    bench.py mass-scatter [--card PATH]
    bench.py hydrates [--card PATH]
    bench.py base-peak [--card PATH] [--more FILE]

``init`` builds the bench instance (env ``bench``) from a sets manifest
(``manifest.py``; ``manifests/demo.json`` is the public one): it binds the env
to a free instance slot in the runtime home's registry, checks the ref out
into the bench's own worktree and starts its backend and file converter on
that slot, seeds each set's ionization mode and target collections through the
API and the shipped reference lists with ``mascope reference seed``, uploads
every file the instance does not hold yet through the resumable upload route,
waits for the pipeline, and checks that every sample resolved its set's mode
and has peaks. It records each sample's id under its set's name in
``state.json``, then stops the backend; the instance's database and filestore
stay. A second ``init`` over the same manifest finds nothing to do and starts
nothing; ``--rebuild`` drops the database and the filestore and builds again.

``reference --pin`` installs peaky at a release tag and publishes its run of
every sample into the instance beside the in-app runs (``reference.py``);
with ``--settings`` it runs peaky's batch per set, as the reference's owner
ran it, and publishes the merged rows with their levels per sample.

``run <ref>`` builds a ref, runs its in-app engine on the sets beside the
pinned reference and writes the card, diffed against develop's rolling
baseline with ``--baseline``; ``baseline`` shows that baseline or makes a card
of develop it (``run.py``). A head whose engine inputs a complete card was
already made of gets that card in seconds, with no run (``--fresh`` runs).
``run --post <pr>`` posts the card on the PR as one comment, edited in place
on a re-run (``post.py``); ``post <ref> --pr N`` posts the newest card of the
ref's current head without running anything.

``inspect`` looks inside the bench without changing it: the runs by status,
the newest card's runs, the tables' sizes, the schema's revision, the env's
settings and filestore, every line scrubbed as a card is, read in read-only
database sessions and without the lock (``inspection.py``).

``mass-scatter`` reads a card's committed rows the same way: their mass errors
against the width they were scored at, by S/N and instrument class
(``mass_scatter.py``). ``hydrates`` counts its unexplained peaks one and two
waters from a committed ion, against the count by chance (``hydrates.py``).
``base-peak`` reads what the limits set against the brightest peak let through
where a scan starts above the reagent ion (``base_peak.py``).

Everything the bench keeps lives in its home, ``$MASCOPE_PATH/.runtime/bench``
(``--home`` or ``MASCOPE_BENCH_HOME`` elsewhere): a copy of the manifest with
``state.json`` beside it, the bench account's credentials, ``bench.env`` (the
instance's URL and an SDK token), the worktree, the logs, the cards. The
runtime home is private to the box, so the sample ids and a private
manifest's corpus names never reach a checkout.

Run it from a checkout with the dev stack up (``mascope dev up``):
``uv run python tooling/assignment_bench/bench.py init tooling/assignment_bench/manifests/demo.json``.
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import datetime
import fcntl
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Protocol


_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import inspection as bench_inspection  # noqa: E402
import manifest as bench_manifest  # noqa: E402
import post as bench_post  # noqa: E402
import reference as bench_reference  # noqa: E402
import review as bench_review  # noqa: E402
import run as bench_run  # noqa: E402
from manifest import Manifest, ManifestError, ResolvedFile  # noqa: E402
from stopping import STOPPER, QuietStream, Stopped, watch_parent  # noqa: E402


REPO = _HERE.parents[1]
STATE_SCHEMA = "mascope-bench-state/1"
DEFAULT_ENV = "bench"
BENCH_EMAIL = "bench@mascope.app"
BENCH_USERNAME = "assignmentbench"

#: A file's processing statuses while the pipeline still works on it
#: (``ProcessingStatus`` in the backend; ``None`` is a row the converter has
#: only just written).
RUNNING = {None, "converted", "queued", "bound", "calibrated"}

#: How long the pipeline may take over one pass of uploads, and how often
#: and how many times in a row it must look settled.
WAIT_S = 3600.0

#: What a truth set's own dataset and batch say of themselves in the app.
OWN_BATCH_NOTE = (
    "Made by the assignment bench: one set's samples, imported from their daily "
    "batches, so that a pass and the reference read the set alone."
)
POLL_S = 15.0
SETTLED_POLLS = 3

#: Upload attempts per file. The server refuses an upload with 503 while no
#: file converter is connected, which it is not for a while after start.
UPLOAD_ATTEMPTS = 20
UPLOAD_PAUSE_S = 15.0


#: The mechanism rows the bench creates for the swap-adduct decoy arm, beside
#: what the seeds hold, as ``(notation, polarity)``. The arm searches a
#: channel through the first wrong adducts of ``decoy.DECOY_ADDUCTS`` the
#: deployment holds a row for, and no shipped mode has chloride: without its
#: row a nitrate set's two channels are searched through iodide and bromide,
#: which differ by 47.9861 Da, 1.4 mDa from O3, so two ions of one oxidation
#: series read as one wrong neutral seen in two channels (mascope#3865). With
#: it they are searched through chloride and iodide, the pair the arm names
#: first. Negative only: a positive row would move the positive sets.
DECOY_MECHANISMS: tuple[tuple[str, str], ...] = (("[M+Cl]-", "-"),)


#: Seconds between two looks of a command waiting for the bench's lock.
LOCK_POLL_S = 2.0

#: Seconds an earlier bench backend on the bench's port is given to stop.
STALE_STOP_S = 60.0


class BenchError(RuntimeError):
    """A step of the bench that cannot go on; the message says why."""


class ApiError(BenchError):
    """The instance's API answered a read with an error; the message says which."""


class UploadError(BenchError):
    """An upload the server did not take.

    :ivar retry: Whether the same upload can succeed later: a 503 while no
        file converter is connected, or a connection that failed. A refused
        token or a refused name or hash comes back the same every time.
    """

    def __init__(self, message: str, retry: bool):
        super().__init__(message)
        self.retry = retry


#: The names an env may have: they go into a database name, unquoted SQL
#: text and a path.
_ENV_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$")


def log(message: str) -> None:
    line = f"{datetime.datetime.now():%H:%M:%S} {message}"
    print(line, flush=True)
    # A bench run copies every line into its run log.
    for tee in list(bench_run.TEES):
        tee.write(line)


def now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


# --------------------------------------------------------------------- home


def default_home() -> Path:
    if os.environ.get("MASCOPE_BENCH_HOME"):
        return Path(os.environ["MASCOPE_BENCH_HOME"])
    if not os.environ.get("MASCOPE_PATH"):
        raise BenchError("MASCOPE_PATH is not set: the bench lives in the runtime home")
    return Path(os.environ["MASCOPE_PATH"]) / ".runtime" / "bench"


@dataclass
class Home:
    """The bench's folder and what it keeps there."""

    root: Path

    @property
    def manifest(self) -> Path:
        return self.root / "manifest.json"

    @property
    def state(self) -> Path:
        return self.root / "state.json"

    @property
    def creds(self) -> Path:
        return self.root / "creds.json"

    @property
    def env_file(self) -> Path:
        return self.root / "bench.env"

    @property
    def worktree(self) -> Path:
        return self.root / "worktree"

    @property
    def logs(self) -> Path:
        return self.root / "logs"

    @property
    def cards(self) -> Path:
        return self.root / "cards"

    @property
    def reference_levels(self) -> Path:
        """The reference's levels each card read through the detail route, kept
        by run id so the next card reads none of them again (MAS-1741,
        ``compare_runs.KeptLevels``)."""
        return self.root / "reference-levels"

    @property
    def pid(self) -> Path:
        return self.root / "backend.pid"

    @property
    def restore_point(self) -> Path:
        """The dump a run of a ref off develop took before it migrated the
        database, while the database is not yet back from it (``run.py``)."""
        return self.root / "restore.json"

    def make(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.root.chmod(0o700)
        for sub in (self.logs, self.cards):
            sub.mkdir(exist_ok=True)

    @property
    def queue(self) -> Path:
        """The tickets of the commands waiting for the lock, one file each."""
        return self.root / "queue"

    @contextlib.contextmanager
    def lock(
        self,
        wait: bool = False,
        hint: str = "--wait to queue",
        what: str = "a bench command",
        poll_s: float | None = None,
    ):
        """One bench command at a time on this home; ``wait`` queues behind
        the one that holds it and those already waiting, saying so, instead of
        refusing.

        ``flock`` wakes its waiters in no order, so a command that waits takes
        a numbered ticket in :attr:`queue` and only the lowest ticket asks for
        the lock: the commands take it in the order they asked. A ticket whose
        process is gone is dropped by the next look. ``what`` says what the
        command is (``run <ref>``), for the line a waiter prints.
        """
        self.make()
        self.queue.mkdir(exist_ok=True)
        poll_s = LOCK_POLL_S if poll_s is None else poll_s
        handle = open(self.root / "bench.lock", "a+")
        ticket: Path | None = None
        got = False
        try:
            with self._queue_guard():
                waiting = self._tickets()
                got = not waiting and _try_lock(handle)
                if not got:
                    if not wait:
                        raise BenchError(
                            f"{self._busy(handle, waiting)}; {hint}"
                        ) from None
                    ticket = self._take_ticket(what)
            said = None
            while not got:
                with self._queue_guard():
                    waiting = self._tickets()
                    mine = _ticket_seq(ticket)
                    ahead = [t for t in waiting if t["seq"] < mine]
                    if not ahead and _try_lock(handle):
                        ticket.unlink(missing_ok=True)
                        ticket, got = None, True
                        break
                    line = self._wait_line(handle, ahead)
                if line != said:
                    log(line)
                    said = line
                time.sleep(poll_s)
            handle.seek(0)
            handle.truncate()
            handle.write(
                json.dumps({"pid": os.getpid(), "what": what, "since": now()}) + "\n"
            )
            handle.flush()
            yield
        finally:
            if ticket is not None:
                ticket.unlink(missing_ok=True)
            with contextlib.suppress(OSError):
                if got:
                    # Free again: the next waiter names no holder that is gone.
                    handle.seek(0)
                    handle.truncate()
                    handle.flush()
                fcntl.flock(handle, fcntl.LOCK_UN)
            handle.close()

    @contextlib.contextmanager
    def _queue_guard(self):
        """The queue's own lock, held only while a ticket is read or written."""
        with open(self.root / "queue.lock", "a") as guard:
            fcntl.flock(guard, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(guard, fcntl.LOCK_UN)

    def _tickets(self) -> list[dict]:
        """The live tickets, lowest first; a dead process's ticket is dropped."""
        out = []
        for path in sorted(self.queue.glob("*.json")):
            try:
                ticket = json.loads(path.read_text(encoding="utf-8"))
                ticket["seq"] = _ticket_seq(path)
            except (OSError, ValueError):
                continue
            if not _alive(ticket.get("pid"), ticket.get("start")):
                path.unlink(missing_ok=True)
                continue
            out.append(ticket)
        return out

    def _take_ticket(self, what: str) -> Path:
        counter = self.queue / "next"
        try:
            seq = int(counter.read_text(encoding="utf-8").strip() or 0)
        except (OSError, ValueError):
            seq = 0
        seq += 1
        counter.write_text(f"{seq}\n", encoding="utf-8")
        path = self.queue / f"{seq:010d}.json"
        path.write_text(
            json.dumps(
                {
                    "pid": os.getpid(),
                    "start": _start_time(os.getpid()),
                    "what": what,
                    "since": now(),
                }
            )
            + "\n",
            encoding="utf-8",
        )
        return path

    def _holder(self, handle) -> str | None:
        """Who holds the lock, as its file says, or None while it is free."""
        handle.seek(0)
        text = handle.read().strip()
        if not text:
            return None
        try:
            held = json.loads(text)
        except ValueError:
            return text  # an older bench's line: "pid N since T"
        return f"{held.get('what')}, pid {held.get('pid')}, since {held.get('since')}"

    def _busy(self, handle, waiting: list[dict]) -> str:
        holder = self._holder(handle) or "?"
        line = f"another bench command holds the lock ({holder})"
        if waiting:
            line += f" and {len(waiting)} wait for it"
        return line

    def _wait_line(self, handle, ahead: list[dict]) -> str:
        """Where this command stands: its place, the holder and those ahead."""
        holder = self._holder(handle)
        names = ([f"{holder} (holds it)"] if holder else []) + [
            f"{t.get('what')}, pid {t.get('pid')}, waiting since {t.get('since')}"
            for t in ahead
        ]
        return (
            f"waiting for the bench's lock, number {len(ahead) + 1} in the queue; "
            f"ahead: {'; '.join(names) or 'none'}"
        )

    def write_private(self, path: Path, text: str) -> None:
        # A temporary name of its own for each write: a reuse records its
        # card under ``state.lock`` alone, so two writers of one file can
        # overlap, and with one shared name one's rename would take the
        # other's file away from under it.
        fd, name = tempfile.mkstemp(
            dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
        )
        tmp = Path(name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
            tmp.chmod(0o600)
            tmp.replace(path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise


def _try_lock(handle) -> bool:
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _ticket_seq(path: Path) -> int:
    return int(path.name.split(".", 1)[0])


def _start_time(pid: int) -> str | None:
    """A process's start time in clock ticks since boot, which tells it from
    a later process given the same pid; None where ``/proc`` has none."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    # The command name, in parentheses, may hold spaces: count after it.
    return stat.rsplit(")", 1)[1].split()[19]


def _alive(pid, start) -> bool:
    """Whether the process that wrote a ticket still runs."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return start is None or _start_time(pid) in (None, start)


# -------------------------------------------------------------------- state


def new_state(env: str) -> dict:
    return {
        "schema": STATE_SCHEMA,
        "env": env,
        "slot": None,
        "api_port": None,
        "build": None,
        "manifest": None,
        "seeded": {"modes": {}, "collections": {}, "reference_lists": []},
        "sets": {},
        "reference": None,
        "cards": [],
        "baseline": None,
        "created": now(),
        "updated": None,
    }


def load_state(home: Home, env: str) -> dict:
    if not home.state.exists():
        return new_state(env)
    state = json.loads(home.state.read_text(encoding="utf-8"))
    if state.get("schema") != STATE_SCHEMA:
        raise BenchError(f"{home.state} is not a bench state ({state.get('schema')!r})")
    if state["env"] != env:
        raise BenchError(
            f"{home.state} is the state of env {state['env']!r}, not {env!r}"
        )
    return state


def save_state(home: Home, state: dict) -> None:
    state["updated"] = now()
    home.write_private(home.state, json.dumps(state, indent=1) + "\n")


#: The keys of the state each command writes; every other key is another's.
#: A run writes ``cards`` and ``baseline`` (``BenchRun._record``, and
#: ``BenchRun.baseline`` the latter), ``init`` what it builds and seeds,
#: ``reference`` the pin's record.
INIT_KEYS = ("slot", "api_port", "build", "manifest", "seeded", "sets")
REFERENCE_KEYS = ("reference",)


def update_state(home: Home, env: str, state: dict, keys: Iterable[str]) -> None:
    """Write ``state``'s ``keys`` into the state as it is on disk now.

    A reuse records its card without the bench's lock (``BenchRun.reuse``),
    so a command that loaded the state before it would drop that card's
    record by saving its whole copy. Under ``state.lock``, the lock a run's
    card record takes, this reads the state again and changes only the keys
    the command owns.
    """
    with bench_run.state_guard(home.root):
        current = load_state(home, env)
        for key in keys:
            current[key] = state[key]
        save_state(home, current)


def state_writer(home: Home, env: str, keys: Iterable[str]) -> Callable[[dict], None]:
    """A ``save_state`` for a command that owns only ``keys``."""
    keys = tuple(keys)
    return lambda state: update_state(home, env, state, keys)


# --------------------------------------------------------------------- plan


@dataclass
class Plan:
    """What an ``init`` has to do to bring the instance to the manifest."""

    modes: list[str] = field(default_factory=list)
    collections: list[str] = field(default_factory=list)
    reference_lists: list[str] = field(default_factory=list)
    mechanisms: list[str] = field(default_factory=list)
    uploads: list[str] = field(default_factory=list)
    recheck: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (
            self.modes
            or self.collections
            or self.reference_lists
            or self.mechanisms
            or self.uploads
            or self.recheck
        )


def reference_lists_of(m: Manifest) -> list[str]:
    """The reference lists the manifest's sets ask for, in their order."""
    out: list[str] = []
    for s in m.sets.values():
        for name in (
            ("default",) if s.reference_lists == "default" else s.reference_lists
        ):
            if name not in out:
                out.append(name)
    return out


def plan(m: Manifest, state: dict) -> Plan:
    """Compare a manifest with what the state says the instance holds.

    The bench only grows: a set or file the instance holds that the manifest
    no longer names, or a set whose mode changed under samples already bound
    to the old one, is refused, since the instance cannot forget it; the
    answer is ``--rebuild``.
    """
    p = Plan()
    seeded = state["seeded"]
    for s in m.sets.values():
        if s.mode not in seeded["modes"] and s.mode not in p.modes:
            p.modes.append(s.mode)
        for name in s.collections:
            key = f"{s.seed.key}#{name}"
            if key not in seeded["collections"] and name not in p.collections:
                p.collections.append(name)
    p.reference_lists = [
        n for n in reference_lists_of(m) if n not in seeded["reference_lists"]
    ]
    p.mechanisms = missing_decoy_mechanisms(seeded)

    wanted = {ref.key: name for name, ref in m.files()}
    for set_name, held in state["sets"].items():
        s = m.sets.get(set_name)
        if s is None:
            p.refused.append(
                f"set {set_name} is in the instance but not in the manifest"
            )
            continue
        if held["mode"] != s.mode and held["samples"]:
            p.refused.append(
                f"set {set_name}'s mode changed from {held['mode']!r} to {s.mode!r}"
            )
        for key in held["samples"]:
            if wanted.get(key) != set_name:
                p.refused.append(
                    f"set {set_name}'s {key} is in the instance but not in the set"
                )
    for key, set_name in wanted.items():
        held = state["sets"].get(set_name, {}).get("samples", {}).get(key)
        # A file the instance never held (its uploads refused, or lost twice)
        # is sent again; one it holds is only looked at again.
        if held is None or held.get("sample_file_id") is None:
            p.uploads.append(key)
        elif held.get("problems"):
            p.recheck.append(key)
    return p


# --------------------------------------------------------------------- seed


_COPY = re.compile(r"^COPY (\S+) \(([^)]*)\) FROM stdin;\n(.*?)^\\\.$", re.S | re.M)
_ESCAPE = re.compile(r"\\(\\|[btnrfv]|[0-7]{1,3}|x[0-9A-Fa-f]{1,2})")
_ESCAPES = {
    "b": "\b",
    "t": "\t",
    "n": "\n",
    "r": "\r",
    "f": "\f",
    "v": "\v",
    "\\": "\\",
}


def _unescape(text: str) -> str | None:
    if text == r"\N":
        return None

    def one(m: re.Match) -> str:
        code = m.group(1)
        if code in _ESCAPES:
            return _ESCAPES[code]
        if code[0] == "x":
            return chr(int(code[1:], 16))
        return chr(int(code, 8))

    return _ESCAPE.sub(one, text)


def parse_copy(sql: str) -> dict[str, list[dict]]:
    """The rows of every ``COPY ... FROM stdin`` block of a plain SQL dump."""
    tables: dict[str, list[dict]] = {}
    for m in _COPY.finditer(sql):
        table = m.group(1).split(".")[-1].strip('"')
        columns = [c.strip().strip('"') for c in m.group(2).split(",")]
        rows = []
        for line in m.group(3).split("\n"):
            if line:
                rows.append(
                    dict(zip(columns, (_unescape(v) for v in line.split("\t"))))
                )
        tables[table] = rows
    return tables


def seed_from_tables(tables: dict[str, list[dict]]) -> dict:
    """A demo bundle seed's tables in the corpus seed's shape.

    The corpus seed (``seed.json``) lists mechanisms, modes, collections,
    compounds and collection members by their ids; a bundle's seed is a
    ``pg_dump`` of the same tables. Modes the server ships itself
    (``system_key``) are left out: every instance has them.
    """
    modes = []
    for row in tables.get("ionization_mode", []):
        if row.get("system_key"):
            continue
        modes.append(
            {
                "ionization_mode_id": row["ionization_mode_id"],
                "ionization_mode_name": row["ionization_mode_name"],
                "ionization_mode_token": row["ionization_mode_token"],
                "ionization_mode_polarity": row["ionization_mode_polarity"],
                "ionization_mechanism_ids": json.loads(
                    row["ionization_mechanism_ids"] or "[]"
                ),
                "calibration_collection_id": row["calibration_collection_id"],
                "diagnostic_collection_id": row["diagnostic_collection_id"],
            }
        )
    return {
        "ionization_mechanisms": tables.get("ionization_mechanism", []),
        "ionization_modes": modes,
        "target_collections": tables.get("target_collection", []),
        "target_compounds": tables.get("target_compound", []),
        "collection_members": tables.get("target_compound_in_target_collection", []),
    }


def read_bundle_seed(dump: Path, container: str) -> dict:
    """Read a bundle's ``seed/`` dump with the dev Postgres's ``pg_restore``."""
    with open(dump, "rb") as fh:
        out = subprocess.run(
            ["docker", "exec", "-i", container, "pg_restore", "--data-only", "-f", "-"],
            stdin=fh,
            capture_output=True,
            check=False,
        )
    if out.returncode != 0:
        raise BenchError(
            f"pg_restore could not read {dump}: {out.stderr.decode()[-400:]}"
        )
    return seed_from_tables(parse_copy(out.stdout.decode("utf-8")))


def select_seed(seed: dict, modes: Iterable[str], collections: Iterable[str]) -> dict:
    """The part of a seed that the named modes and collections need.

    A mode brings its mechanisms and its calibration and diagnostic
    collections; a named collection comes by its name, which must be unique
    in the seed (the corpus seed has collections that share a name).
    """
    modes, collections = list(modes), list(collections)
    by_name = {m["ionization_mode_name"]: m for m in seed["ionization_modes"]}
    missing = [n for n in modes if n not in by_name]
    if missing:
        raise BenchError(f"the seed has no mode {missing}")
    chosen = [by_name[n] for n in modes]
    coll_ids = []
    for m in chosen:
        for key in ("calibration_collection_id", "diagnostic_collection_id"):
            if m[key] and m[key] not in coll_ids:
                coll_ids.append(m[key])
    named = collections_by_name(seed)
    for name in collections:
        ids = named.get(name, [])
        if len(ids) != 1:
            raise BenchError(
                f"the seed has {len(ids)} collections named {name!r}; a set names one"
            )
        if ids[0] not in coll_ids:
            coll_ids.append(ids[0])
    mech_ids = {i for m in chosen for i in m["ionization_mechanism_ids"]}
    members = [
        link
        for link in seed["collection_members"]
        if link["target_collection_id"] in coll_ids
    ]
    compound_ids = {link["target_compound_id"] for link in members}
    by_id = {c["target_collection_id"]: c for c in seed["target_collections"]}
    return {
        "ionization_mechanisms": [
            m
            for m in seed["ionization_mechanisms"]
            if m["ionization_mechanism_id"] in mech_ids
        ],
        "ionization_modes": chosen,
        "target_collections": [by_id[i] for i in coll_ids if i in by_id],
        "target_compounds": [
            c
            for c in seed["target_compounds"]
            if c["target_compound_id"] in compound_ids
        ],
        "collection_members": members,
    }


def collections_by_name(seed: dict) -> dict[str, list[str]]:
    out = collections.defaultdict(list)
    for c in seed["target_collections"]:
        out[c["target_collection_name"]].append(c["target_collection_id"])
    return out


def _spellings(mechanism: dict) -> list[tuple[str, str]]:
    """The spellings a seed mechanism may be stored under, likeliest first.

    An older seed spells mechanisms as the fleet stored them (``+Br-``); the
    server stores the standard adduct notation (``[M+Br]-``).
    """
    try:
        from mascope_tools.composition.mechanism_notation import standard_notation
    except ImportError:  # pragma: no cover - the workspace always has it
        standard_notation = None
    out = [mechanism["ionization_mechanism"]]
    if standard_notation is not None:
        try:
            std = standard_notation(mechanism["ionization_mechanism"])
        except ValueError:
            std = None
        if std and std not in out:
            out.append(std)
    return [(s, mechanism["ionization_mechanism_polarity"]) for s in out]


def load_seed(api: "Api", seed: dict, source: str, seeded: dict) -> list[str]:
    """Load a selected seed into the instance through the API.

    The way the corpus loader does it (paja's ``corpus/load-seed.py``):
    mechanisms first, then each collection with its compounds inline, then
    the modes, every reference remapped to the ids the server gave. A mode
    the server already holds by name is not created again, nor a collection
    ``seeded`` records, so a second load changes nothing. ``seeded`` is
    updated in place as rows land, so an interrupted load resumes.

    :return: The problems, empty when everything loaded.
    """
    problems: list[str] = []
    have = collections.defaultdict(list)
    for row in api.get_list("/api/ionization_mechanisms"):
        key = (row["ionization_mechanism"], row["ionization_mechanism_polarity"])
        have[key].append(row["ionization_mechanism_id"])
    idmap: dict[str, str] = {}
    for mech in seed["ionization_mechanisms"]:
        found = next((have[s][0] for s in _spellings(mech) if s in have), None)
        if found is None:
            created = api.post(
                "/api/ionization_mechanisms",
                {
                    "ionization_mechanism": mech["ionization_mechanism"],
                    "ionization_mechanism_polarity": mech[
                        "ionization_mechanism_polarity"
                    ],
                },
            )
            found = (created or {}).get("ionization_mechanism_id")
        if found is None:
            problems.append(
                f"mechanism {mech['ionization_mechanism']} could not be created"
            )
        else:
            idmap[mech["ionization_mechanism_id"]] = found

    existing_modes = {
        m["ionization_mode_name"] for m in api.get_list("/api/ionization/modes")
    }
    compound = {c["target_compound_id"]: c for c in seed["target_compounds"]}
    members = collections.defaultdict(list)
    for link in seed["collection_members"]:
        members[link["target_collection_id"]].append(link["target_compound_id"])
    for coll in seed["target_collections"]:
        key = f"{source}#{coll['target_collection_name']}"
        if key in seeded["collections"]:
            idmap[coll["target_collection_id"]] = seeded["collections"][key]
            continue
        payload = {
            "target_collection_name": coll["target_collection_name"],
            "target_collection_description": coll.get("target_collection_description")
            or "",
            "target_collection_type": coll["target_collection_type"],
        }
        comps = [
            {
                "target_compound_name": compound[pid].get("target_compound_name") or "",
                "target_compound_formula": compound[pid]["target_compound_formula"],
                "cas_number": compound[pid].get("cas_number"),
            }
            for pid in members.get(coll["target_collection_id"], [])
            if pid in compound
        ]
        if comps:
            payload["target_compounds_create"] = comps
        created = api.post("/api/target/collections", payload)
        server_id = (created or {}).get("target_collection_id")
        if server_id is None:
            problems.append(
                f"collection {coll['target_collection_name']!r} could not be created"
            )
            continue
        idmap[coll["target_collection_id"]] = server_id
        seeded["collections"][key] = server_id

    for mode in seed["ionization_modes"]:
        name = mode["ionization_mode_name"]
        if name in existing_modes:
            seeded["modes"].setdefault(name, source)
            continue
        lost = [
            field_
            for field_ in ("calibration_collection_id", "diagnostic_collection_id")
            if mode[field_] and mode[field_] not in idmap
        ]
        lost += [m for m in mode["ionization_mechanism_ids"] if m not in idmap]
        if lost:
            problems.append(f"mode {name!r} is missing {lost}; not created")
            continue
        payload = {
            "ionization_mode_name": name,
            "ionization_mode_polarity": mode["ionization_mode_polarity"],
            "ionization_mechanism_ids": [
                idmap[m] for m in mode["ionization_mechanism_ids"]
            ],
        }
        if mode.get("ionization_mode_token"):
            payload["ionization_mode_token"] = mode["ionization_mode_token"]
        for field_ in ("calibration_collection_id", "diagnostic_collection_id"):
            if mode[field_]:
                payload[field_] = idmap[mode[field_]]
        if api.post("/api/ionization/modes", payload) is None:
            problems.append(f"mode {name!r} could not be created")
            continue
        seeded["modes"][name] = source
    return problems


def seeding_connect(
    connect: Callable[[str], "Api"], home: "Home", env: str
) -> Callable[[str], "Api"]:
    """``connect`` for ``bench run``: it also makes sure the server holds the
    swap-adduct arm's rows (:data:`DECOY_MECHANISMS`), so a bench built before
    the bench seeded them gets them at its next run, as at its next ``init``.

    It asks the server on every connect, whatever the state records. ``run``
    connects after ``migrate``, whose restore point, restored at the run's
    cleanup, rolls back a row made in between while the state keeps its id:
    the next run would trust the record and search other adducts. What it
    finds or makes is recorded in the state's ``seeded``, as ``init`` records
    it.

    :raises BenchError: A row the server would not create: the arm would
        search other adducts than the card says.
    """

    def connected(base: str) -> "Api":
        api = connect(base)
        state = load_state(home, env)
        before = state["seeded"].get("mechanisms")
        before = None if before is None else dict(before)
        problems = seed_decoy_mechanisms(api, state["seeded"])
        if state["seeded"]["mechanisms"] != before:
            made = sorted(
                notation
                for notation, row in state["seeded"]["mechanisms"].items()
                if (before or {}).get(notation) != row
            )
            if made:
                log(f"seeded the swap-adduct arm's mechanism(s): {', '.join(made)}")
            update_state(home, env, state, ("seeded",))
        if problems:
            raise BenchError("; ".join(problems))
        return api

    return connected


def missing_decoy_mechanisms(seeded: dict) -> list[str]:
    """The notations of :data:`DECOY_MECHANISMS` the state records no row for.

    A state written before the bench seeded them has no ``mechanisms`` key:
    every one is missing there.
    """
    recorded = seeded.get("mechanisms") or {}
    return [notation for notation, _ in DECOY_MECHANISMS if notation not in recorded]


def seed_decoy_mechanisms(api: "Api", seeded: dict) -> list[str]:
    """Create the rows of :data:`DECOY_MECHANISMS` the instance lacks.

    It reads the server, not the record: a row the instance already holds
    under the notation (in either spelling, as ``decoy.swap_channels``
    compares them) and polarity is recorded and not created again, and a
    recorded row the instance no longer holds (a restored dump dropped it)
    is created again. ``seeded["mechanisms"]`` maps each notation to the
    row's id as it lands, so a second call posts nothing.

    :return: The problems, empty when every row is there.
    """
    recorded = seeded.setdefault("mechanisms", {})
    try:
        from mascope_tools.composition.mechanism_notation import mechanism_key
    except ImportError:  # pragma: no cover - the workspace always has it

        def mechanism_key(text: str) -> str:
            return text.strip()

    have: dict[tuple[str, str], str] = {}
    for row in api.get_list("/api/ionization_mechanisms"):
        key = (
            mechanism_key(row["ionization_mechanism"]),
            row["ionization_mechanism_polarity"],
        )
        have.setdefault(key, row["ionization_mechanism_id"])
    problems: list[str] = []
    for notation, polarity in DECOY_MECHANISMS:
        found = have.get((mechanism_key(notation), polarity))
        if found is None:
            created = api.post(
                "/api/ionization_mechanisms",
                {
                    "ionization_mechanism": notation,
                    "ionization_mechanism_polarity": polarity,
                },
            )
            found = (created or {}).get("ionization_mechanism_id")
        if found is None:
            recorded.pop(notation, None)
            problems.append(f"mechanism {notation} could not be created")
        else:
            recorded[notation] = found
    return problems


# ---------------------------------------------------------------------- api


class Api(Protocol):
    """What the bench asks of the instance's API (a fake in the tests)."""

    def get_list(self, path: str) -> list[dict]: ...

    def post(self, path: str, payload: dict) -> dict | None: ...

    def upload(self, file: ResolvedFile) -> None:
        """Upload one file; :class:`UploadError` when the server did not take it."""

    def peak_count(self, sample_item_id: str) -> int:
        """A sample's peak count; :class:`ApiError` when the API answers an error."""


class HttpApi:
    """The instance's API over HTTP, signed in as the bench's owner."""

    def __init__(self, base: str, home: Home):
        import requests

        self.base = base.rstrip("/")
        self.home = home
        self.session = requests.Session()
        self.errors: list[str] = []
        self._agent_token: str | None = None

    # -- account

    def sign_in(self, owner_secret: Path) -> None:
        """Sign in as the bench's owner, registering it on a fresh instance."""
        if not self.home.creds.exists():
            secret = owner_secret.read_text(encoding="utf-8").strip()
            # A throwaway owner for the bench's own database. The password
            # must not hold the email's local part or the username.
            password = secrets.token_urlsafe(18) + "aZ7!"
            r = self.session.post(
                f"{self.base}/api/users/first-owner",
                json={
                    "email": BENCH_EMAIL,
                    "username": BENCH_USERNAME,
                    "password": password,
                    "server_secret": secret,
                },
                timeout=30,
            )
            if r.status_code not in (200, 201):
                raise BenchError(
                    f"first-owner registration answered {r.status_code}: {r.text[:300]}"
                )
            self.home.write_private(
                self.home.creds,
                json.dumps({"email": BENCH_EMAIL, "password": password}),
            )
        creds = json.loads(self.home.creds.read_text(encoding="utf-8"))
        r = self.session.post(
            f"{self.base}/api/auth/login",
            data={
                "grant_type": "password",
                "username": creds["email"],
                "password": creds["password"],
            },
            timeout=30,
        )
        if r.status_code not in (200, 204):
            raise BenchError(
                f"the bench account cannot sign in ({r.status_code}); a database "
                f"rebuilt without the bench? --rebuild starts it over"
            )

    def token(self, service: str) -> str:
        r = self.session.post(
            f"{self.base}/api/auth/access_token/regenerate",
            json={"service_name": service},
            timeout=30,
        )
        if r.status_code != 200:
            raise BenchError(f"no {service} token ({r.status_code}): {r.text[:300]}")
        body = r.json()
        token = body.get("access_token") or (body.get("data") or {}).get("access_token")
        if not token:
            raise BenchError(f"the {service} token answer holds no token: {list(body)}")
        return token

    def write_env_file(self) -> None:
        """``bench.env``: the instance's URL and an SDK token, for the later steps."""
        sdk = self.token("mascope_sdk")
        self.home.write_private(
            self.home.env_file,
            f"MASCOPE_URL={self.base}\nMASCOPE_ACCESS_TOKEN={sdk}\n",
        )

    # -- Api

    def get_list(self, path: str) -> list[dict]:
        r = self.session.get(
            f"{self.base}{path}", params={"page": 0, "limit": 10000}, timeout=300
        )
        r.raise_for_status()
        body = r.json()
        rows = body.get("data", body) if isinstance(body, dict) else body
        return rows or []

    def post(self, path: str, payload: dict) -> dict | None:
        r = self.session.post(f"{self.base}{path}", json=payload, timeout=900)
        if r.status_code not in (200, 201, 202):
            self.errors.append(f"POST {path}: {r.status_code} {r.text[:300]}")
            return None
        try:
            body = r.json()
        except ValueError:
            return {}
        data = body.get("data", body) if isinstance(body, dict) else {}
        return data if isinstance(data, dict) else {}

    def upload(self, file: ResolvedFile) -> None:
        """Upload one file as the File Agent does, its hash with it."""
        import mascope_sdk
        from mascope_sdk import api_post_file_tus
        from mascope_sdk.exceptions import MascopeError

        if self._agent_token is None:
            self._agent_token = self.token("file-agent")
        mascope_sdk.SERVICE_NAME = "file-agent"
        try:
            api_post_file_tus(
                url=self.base,
                access_token=self._agent_token,
                filepath=str(file.path),
                upload_filename=file.name,
                sha256=file.sha256,
            )
        except MascopeError as error:
            raise upload_error(error) from None

    def peak_count(self, sample_item_id: str) -> int:
        r = self.session.get(
            f"{self.base}/api/samples/{sample_item_id}/peaks",
            params={"areas": "false", "heights": "true"},
            timeout=300,
        )
        if r.status_code != 200:
            raise ApiError(f"peaks answered {r.status_code}")
        return count_peaks(r.json())


def upload_error(error: Exception) -> UploadError:
    """An SDK upload error as an :class:`UploadError`, retried only when it may pass.

    The server answers 503 while no file converter is connected, which it is
    not for a while after start, and a connection can drop; anything else
    (a refused token, a refused name or hash) comes back the same.
    """
    from mascope_sdk.exceptions import MascopeConnectionError

    retry = (
        isinstance(error, MascopeConnectionError)
        or getattr(error, "status_code", None) == 503
    )
    return UploadError(str(error), retry=retry)


def count_peaks(body) -> int:
    """How many peaks a sample peaks answer holds, whatever its wrapping."""
    data = body.get("data", body) if isinstance(body, dict) else body
    if isinstance(data, dict):
        for key in ("mz", "sample_peak_mz", "peaks"):
            if isinstance(data.get(key), list):
                return len(data[key])
        return 0
    return len(data) if isinstance(data, list) else 0


# ----------------------------------------------------------------- instance


class Instance(Protocol):
    """The instance's processes, database and files (a fake in the tests)."""

    env: str

    def check_env(self) -> None:
        """Refuse an env that is not the bench's own, before anything touches it."""

    def bind(self) -> tuple[int, int]: ...

    def resolve(self, ref: str) -> str:
        """The commit a ref names now, without checking it out."""

    def checkout(self, ref: str) -> str: ...

    def tree(self, sha: str) -> list[tuple[str, str]]:
        """The commit's whole tree, ``(path, "mode type object")``, from git."""

    def start(self, peak_assignment: bool = False, workers: int = 1) -> str:
        """Start the backend; ``peak_assignment`` switches the feature on for
        it, ``workers`` is its uvicorn worker count."""

    def stop(self) -> None: ...

    def free_port(self) -> None:
        """Stop an earlier bench backend on the bench's port; refuse a stranger."""

    def drop(self) -> None: ...

    def reference_seed(self, lists: list[str]) -> None: ...

    def samples(self) -> dict[str, dict]: ...

    def sample_workspaces(self) -> dict[str, str]:
        """Each sample's workspace id, by sample id."""

    def sample_batches(self) -> dict[str, str]:
        """Each sample's batch id, by sample id: the batch a pass of the batch
        stages runs on (``run --batch``)."""

    def batch_datasets(self) -> dict[str, str]:
        """Each batch's dataset id, by batch id: what ``peaky batch`` is
        given beside the batch (``reference --settings``)."""

    def streams(self) -> tuple[list[str], list[str]]: ...

    def bundle_seed(self, version: str) -> dict: ...

    def owner_secret(self) -> Path: ...

    def develop_sha(self) -> str:
        """develop's head, as the last checkout fetched it."""

    def is_on_develop(self, sha: str) -> bool:
        """Whether a commit is develop's head or behind it."""

    def merge_base(self, sha: str, onto: str) -> str | None:
        """The merge base of a commit and a ref (``origin/develop``), or None."""

    def contains(self, ancestor: str, sha: str) -> bool:
        """Whether ``ancestor`` is ``sha`` or behind it."""

    def commits_between(self, older: str, newer: str) -> int | None:
        """How many commits ``newer`` has that ``older`` lacks, or None."""

    def db_revisions(self) -> list[str]:
        """The alembic revisions the env's database is at."""

    def ref_revisions(self) -> tuple[list[str], list[str]]:
        """The checked-out ref's alembic heads, and every revision it knows."""

    def migrate(self) -> None:
        """Migrate the env's database to the checked-out ref's head."""

    def snapshot(self) -> Path:
        """Dump the env's database; the dump's path."""

    def restore(self, dump: Path) -> None:
        """Replace the env's database with a dump ``snapshot`` took."""

    def remove_worktree(self) -> None:
        """Remove the checked-out build; the env, its slot and its data stay."""

    def private_names(self) -> dict[str, list[str]]:
        """The instance's own names (``names``) and ids (``ids``), which no
        card may hold."""

    def checkout_revisions(self) -> dict:
        """This checkout's commit and alembic heads and revisions (``sha``,
        ``heads``, ``revisions``), for ``inspect``."""


#: The first line of the env's own config layer when the bench wrote it.
CONFIG_MARK = (
    "# Written by tooling/assignment_bench/bench.py: the bench backend's workers."
)

#: The checked-out ref's alembic heads and revisions, read in its own
#: environment from its own script directory (no database is touched).
ALEMBIC_PROBE = """
import json
from alembic.config import Config
from alembic.script import ScriptDirectory

script = ScriptDirectory.from_config(Config("alembic.ini"))
print(json.dumps({
    "heads": list(script.get_heads()),
    "revisions": [r.revision for r in script.walk_revisions()],
}))
"""


class DevInstance:
    """The bench env on this box's dev stack (``mascope dev``)."""

    def __init__(
        self,
        home: Home,
        env: str = DEFAULT_ENV,
        repo: Path = REPO,
        runtime: Path | None = None,
        read_only: bool = False,
    ):
        if not _ENV_NAME.match(env):
            raise BenchError(
                f"{env!r} is not an env name (letters, digits, '-' and '_')"
            )
        self.home = home
        self.env = env
        self.repo = repo
        self._runtime = runtime
        #: Every database session read-only (``bench inspect``): the server
        #: refuses a write in it, whatever the query.
        self.read_only = read_only
        self.api_port: int | None = None
        #: The backend this process started, to reap when it stops.
        self._proc: subprocess.Popen | None = None

    # -- paths and names

    @property
    def runtime(self) -> Path:
        """The runtime home, ``MASCOPE_PATH``; only what touches the instance needs it."""
        if self._runtime is None:
            if not os.environ.get("MASCOPE_PATH"):
                raise BenchError(
                    "MASCOPE_PATH is not set: the bench's instance lives in the runtime home"
                )
            self._runtime = Path(os.environ["MASCOPE_PATH"])
        return self._runtime

    @property
    def env_dir(self) -> Path:
        return self.runtime / ".runtime" / "env" / self.env

    def _db(self) -> tuple[str, str, str]:
        from mascope_cli.runtime import runtime

        db_cfg = runtime.full_config.backend.database
        return (
            db_cfg.get_postgres_container_name(mode="dev"),
            db_cfg.user,
            db_cfg.get_postgres_database_name(self.env),
        )

    def _cli(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        env = {**os.environ, "MASCOPE_ENV": self.env, "PYTHONUTF8": "1"}
        env.pop("MASCOPE_INSTANCE", None)
        out = subprocess.run(
            ["uv", "run", "--no-sync", "mascope", *args],
            cwd=self.home.worktree,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if check and out.returncode != 0:
            raise BenchError(
                f"mascope {' '.join(args)} failed: {(out.stdout + out.stderr)[-600:]}"
            )
        return out

    def _database_exists(self) -> bool:
        container, user, database = self._db()
        out = subprocess.run(
            [
                "docker",
                "exec",
                container,
                "psql",
                "-U",
                user,
                "-d",
                "postgres",
                "-Atc",
                f"select 1 from pg_database where datname = '{database}'",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if out.returncode != 0:
            raise BenchError(f"cannot list the databases: {out.stderr.strip()[-300:]}")
        return out.stdout.strip() == "1"

    # -- Instance

    def check_env(self) -> None:
        """Refuse an env that is not the bench's own.

        The env is the bench's when the registry binds it to the bench's
        worktree, or when nothing of it exists yet: no binding, no database,
        no env folder. Any other env is someone else's instance, which
        ``--rebuild`` would drop and ``bind`` would hand to the bench's
        backend to migrate.
        """
        from mascope_cli.instance import list_instances

        worktree = str(self.home.worktree.resolve())
        bound = [i for i in list_instances(self.runtime) if i.env == self.env]
        if bound:
            if bound[0].worktree != worktree:
                raise BenchError(
                    f"env {self.env!r} is bound to {bound[0].worktree}, not to the "
                    f"bench's worktree {worktree}: it is not the bench's"
                )
            return
        found = []
        if self.env_dir.exists():
            found.append(f"its folder {self.env_dir}")
        if self._database_exists():
            found.append(f"database {self._db()[2]}")
        if found:
            raise BenchError(
                f"env {self.env!r} is bound to no worktree but has {' and '.join(found)}: "
                f"another instance's, not the bench's; name another --env"
            )

    def bind(self) -> tuple[int, int]:
        """Bind the bench worktree to a slot under the bench's env name."""
        from mascope_cli.instance import InstanceError, provision, resolve_or_allocate

        try:
            inst = resolve_or_allocate(
                worktree=str(self.home.worktree.resolve()),
                home=self.runtime,
                env=self.env,
            )
        except InstanceError as error:
            raise BenchError(str(error)) from None
        provision(inst, home=self.runtime)
        self.api_port = inst.api_port
        return inst.slot, inst.api_port

    def resolve(self, ref: str) -> str:
        """The commit ``ref`` names now, ``origin/<ref>`` first, after a fetch."""
        subprocess.run(
            ["git", "-C", str(self.repo), "fetch", "-q", "origin"], check=False
        )
        sha = None
        for candidate in (f"origin/{ref}", ref):
            p = subprocess.run(
                [
                    "git",
                    "-C",
                    str(self.repo),
                    "rev-parse",
                    "--verify",
                    "-q",
                    f"{candidate}^{{commit}}",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if p.returncode == 0:
                sha = p.stdout.strip()
                break
        if sha is None:
            raise BenchError(f"no commit {ref!r} (tried origin/{ref} and {ref})")
        return sha

    def checkout(self, ref: str) -> str:
        """Check ``ref`` out into the bench worktree and sync its environment."""
        sha = self.resolve(ref)
        wt = self.home.worktree
        if (wt / ".git").exists():
            subprocess.run(
                # The bench's own build: whatever a sync left in it is dropped.
                ["git", "-C", str(wt), "checkout", "-q", "--force", "--detach", sha],
                check=True,
            )
        else:
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(self.repo),
                    "worktree",
                    "add",
                    "-q",
                    "--detach",
                    str(wt),
                    sha,
                ],
                check=True,
            )
        log(f"uv sync in {wt}")
        # The ref's own lock as it is: a sync never relocks a ref.
        subprocess.run(
            ["uv", "sync", "--frozen", "--all-groups", "-q"], cwd=wt, check=True
        )
        return sha

    def _git(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", "-C", str(self.repo), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def tree(self, sha: str) -> list[tuple[str, str]]:
        return bench_run.git_tree(self.repo, sha)

    def develop_sha(self) -> str:
        out = self._git("rev-parse", "--verify", "-q", "origin/develop^{commit}")
        if out.returncode != 0:
            raise BenchError("no origin/develop in the checkout")
        return out.stdout.strip()

    def is_on_develop(self, sha: str) -> bool:
        self._git("fetch", "-q", "origin", "develop")
        return (
            self._git("merge-base", "--is-ancestor", sha, "origin/develop").returncode
            == 0
        )

    def merge_base(self, sha: str, onto: str) -> str | None:
        out = self._git("merge-base", sha, onto)
        if out.returncode != 0:
            return None
        return out.stdout.strip() or None

    def contains(self, ancestor: str, sha: str) -> bool:
        return self._git("merge-base", "--is-ancestor", ancestor, sha).returncode == 0

    def commits_between(self, older: str, newer: str) -> int | None:
        out = self._git("rev-list", "--count", f"{older}..{newer}")
        if out.returncode != 0:
            return None
        try:
            return int(out.stdout.strip())
        except ValueError:
            return None

    def db_revisions(self) -> list[str]:
        return [
            r["version_num"]
            for r in self._query("select version_num from alembic_version")
        ]

    def ref_revisions(self) -> tuple[list[str], list[str]]:
        out = subprocess.run(
            ["uv", "run", "--no-sync", "python", "-c", ALEMBIC_PROBE],
            cwd=self.home.worktree / "server" / "backend",
            capture_output=True,
            text=True,
            check=False,
        )
        if out.returncode != 0:
            raise BenchError(
                f"cannot read the ref's migrations: {out.stderr.strip()[-400:]}"
            )
        found = json.loads(out.stdout.strip().splitlines()[-1])
        return found["heads"], found["revisions"]

    def checkout_revisions(self) -> dict:
        """This checkout's commit and its alembic heads and revisions, read in
        its own environment from its own script directory, writing nothing
        (no bytecode either): what ``bench inspect`` holds the database's
        revisions against."""
        out = subprocess.run(
            ["uv", "run", "--no-sync", "python", "-c", ALEMBIC_PROBE],
            cwd=self.repo / "server" / "backend",
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            capture_output=True,
            text=True,
            check=False,
        )
        if out.returncode != 0:
            raise BenchError(
                f"cannot read this checkout's migrations: {out.stderr.strip()[-400:]}"
            )
        found = json.loads(out.stdout.strip().splitlines()[-1])
        sha = self._git("rev-parse", "HEAD").stdout.strip()
        return {"sha": sha, "heads": found["heads"], "revisions": found["revisions"]}

    def migrate(self) -> None:
        """``mascope dev migrate upgrade`` with the worktree's alembic, on the env."""
        self._cli("dev", "migrate", "upgrade")

    def snapshot(self) -> Path:
        """A custom-format dump of the env's database, in the dev backups.

        The bench's own, not the one ``mascope dev migrate upgrade`` keeps:
        that one is skipped with a warning when it fails, and a run must not
        migrate a database it cannot put back.
        """
        from mascope_cli.pg.admin import pg_dump
        from mascope_cli.pg.utils import dirs

        container, user, database = self._db()
        target, mount = dirs(transfer=False, mode="dev")
        try:
            return pg_dump(
                container, user, database, target, mount, label="bench-restore-point"
            )
        except RuntimeError as error:
            raise BenchError(f"cannot dump {database}: {error}") from None

    def restore(self, dump: Path) -> None:
        """Drop the env's database, create it empty and restore ``dump`` into
        it, as ``mascope dev db restore`` does; nothing may hold it open."""
        from mascope_cli.pg.admin import create_database, drop_database, pg_restore
        from mascope_cli.pg.utils import dirs

        container, user, database = self._db()
        _, mount = dirs(transfer=False, mode="dev")
        if not dump.exists():
            # Before the drop, as ``mascope dev db restore`` checks.
            raise BenchError(f"cannot restore {database}: {dump} does not exist")
        try:
            drop_database(container, user, database)
            create_database(container, user, database)
            pg_restore(container, user, database, dump, mount)
        except (RuntimeError, FileNotFoundError) as error:
            raise BenchError(
                f"cannot restore {database} from {dump}: {error}"
            ) from None

    def remove_worktree(self) -> None:
        wt = self.home.worktree
        if (wt / ".git").exists():
            self._git("worktree", "remove", "--force", str(wt))
        shutil.rmtree(wt, ignore_errors=True)
        self._git("worktree", "prune")

    def private_names(self) -> dict[str, list[str]]:
        names = self._query(
            "select distinct name from ("
            "select workspace_name as name from workspace "
            "union all select dataset_name from dataset "
            "union all select sample_batch_name from sample_batch "
            "union all select sample_item_name from sample_item "
            "union all select filename from sample_file "
            "union all select source_filename from sample_file "
            "union all select ionization_mode_name from ionization_mode "
            "union all select target_collection_name from target_collection "
            # The instrument's own name and serial, and the names a file, a
            # dataset or a mode's scope gave it: a file's name need not hold it.
            "union all select name from instrument "
            "union all select serial_number from instrument "
            "union all select instrument from sample_file "
            "union all select instrument from dataset "
            "union all select instrument from ionization_mode"
            ") n where name is not null"
        )
        ids = self._query(
            "select workspace_id as id from workspace "
            "union all select dataset_id from dataset "
            "union all select sample_batch_id from sample_batch "
            "union all select sample_item_id from sample_item "
            "union all select sample_file_id from sample_file "
            "union all select instrument_id from instrument"
        )
        return {
            "names": [r["name"] for r in names],
            "ids": [r["id"] for r in ids],
        }

    def start(self, peak_assignment: bool = False, workers: int = 1) -> str:
        """Start the worktree's backend and file converter on the bench slot.

        ``peak_assignment`` switches the peak-assignment feature on for this
        start (``MASCOPE_PEAK_ASSIGNMENT``): its write routes, the import of a
        reference run among them, answer 403 without it. ``workers`` is the
        backend's uvicorn worker count (``configure``).
        """
        if self.api_port is None:
            raise BenchError("bind the instance before starting it")
        self.configure(workers)
        base = f"http://localhost:{self.api_port}"
        self.free_port()
        logfile = (
            self.home.logs / f"backend-{datetime.datetime.now():%Y%m%d-%H%M%S}.log"
        )
        env = {**os.environ, "PYTHONUTF8": "1"}
        env.pop("MASCOPE_ENV", None)
        if peak_assignment:
            env["MASCOPE_PEAK_ASSIGNMENT"] = "1"
        # Shielded: a stop between the start and the pid file would leave a
        # backend no cleanup knows of.
        with open(logfile, "ab") as out, STOPPER.shield():
            proc = subprocess.Popen(
                [
                    "uv",
                    "run",
                    "--no-sync",
                    "mascope",
                    "dev",
                    "run",
                    "backend",
                    "file-converter",
                    "--instance",
                ],
                cwd=self.home.worktree,
                env=env,
                stdout=out,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
            self.home.pid.write_text(str(proc.pid))
            self._proc = proc
        import requests

        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise BenchError(
                    f"the backend exited ({proc.returncode}); see {logfile}"
                )
            try:
                if (
                    requests.get(
                        f"{base}/api/users/first-owner/status", timeout=3
                    ).status_code
                    == 200
                ):
                    log(f"backend answers on {base} (log {logfile})")
                    return base
            except requests.RequestException:
                pass
            time.sleep(2)
        self.stop()
        raise BenchError(f"the backend did not answer within 10 min; see {logfile}")

    @property
    def config_file(self) -> Path:
        """The env's own config layer, over the ref's dev defaults."""
        return self.env_dir / "dev.mascope.toml"

    def configure(self, workers: int) -> None:
        """Give the next backend ``workers`` uvicorn workers.

        The dev defaults hold one worker, and a run's engine and the card's
        detail reads are CPU-bound in it. The env's own config layer is the
        one setting every ref reads, so the bench writes it there, and removes
        its file for one worker. A file the bench did not write is left as it
        is, and its workers are what it says.
        """
        path = self.config_file
        if path.exists() and not path.read_text(encoding="utf-8").startswith(
            CONFIG_MARK
        ):
            log(f"{path} is not the bench's: its backend workers are as it says")
            return
        if workers <= 1:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            f"{CONFIG_MARK}\n[backend]\nworkers = {int(workers)}\n", encoding="utf-8"
        )

    def stop(self) -> None:
        if not self.home.pid.exists():
            return
        pid = self._recorded_pid()
        if pid is None or not self._is_backend(pid):
            # A pid file left by a crash or a reboot: the pid may be another
            # process's by now, and its group is not the bench's to signal.
            log(
                f"process {pid} is not the bench's backend; its stale pid file is dropped"
            )
            self.home.pid.unlink(missing_ok=True)
            return
        proc = self._proc if self._proc is not None and self._proc.pid == pid else None
        _stop_group(pid, 30, reap=proc.poll if proc is not None else None)
        self._proc = None
        self.home.pid.unlink(missing_ok=True)
        log("backend stopped; the database and the filestore stay")

    def _recorded_pid(self) -> int | None:
        try:
            return int(self.home.pid.read_text().strip())
        except (OSError, ValueError):
            return None

    def free_port(self) -> None:
        """Free the bench's port for its backend, or refuse a stranger on it.

        A listener on the port that an earlier bench backend holds, one in
        the process group of the pid the bench recorded and running in the
        bench's worktree, is the remains of a run that was killed before its
        cleanup: it is stopped and waited for, up to :data:`STALE_STOP_S`. A
        listener the bench did not start is someone else's, and refused.
        """
        if self.api_port is None:
            raise BenchError("bind the instance before starting it")
        port = self.api_port
        if not port_listened(port):
            return
        leader = self._recorded_pid() if self.home.pid.exists() else None
        holders = listeners(port)
        if (
            leader is None
            or not holders
            or not all(self._of_backend(pid, leader) for pid in holders)
        ):
            raise BenchError(
                f"port {port} is already listened on by a process the bench did not "
                f"start ({', '.join(map(str, sorted(holders))) or 'pid unknown'}): "
                f"another instance holds the bench's slot"
            )
        log(
            f"port {port} is held by an earlier bench backend (pid {leader}); "
            f"stopping it, for up to {STALE_STOP_S:.0f} s"
        )
        _stop_group(leader, STALE_STOP_S)
        if port_listened(port):
            raise BenchError(
                f"port {port} is still listened on {STALE_STOP_S:.0f} s after its "
                f"earlier bench backend was stopped"
            )
        self.home.pid.unlink(missing_ok=True)
        log(f"the earlier bench backend is stopped; port {port} is free")

    def _of_backend(self, pid: int, leader: int) -> bool:
        """Whether ``pid`` belongs to the backend the bench started as
        ``leader``: in its process group, while the leader is that backend, or
        running in the bench's worktree or a folder of it (the leader may be
        gone before its workers)."""
        try:
            if os.getpgid(pid) != leader:
                return False
        except OSError:
            return False
        if self._is_backend(leader):
            return True
        try:
            cwd = Path(os.readlink(f"/proc/{pid}/cwd"))
        except OSError:
            return False
        worktree = self.home.worktree.resolve()
        return cwd == worktree or worktree in cwd.parents

    def _is_backend(self, pid: int) -> bool:
        """Whether ``pid`` is the backend ``start`` launched: a group leader
        running ``mascope dev run`` in the bench's worktree."""
        try:
            if os.getpgid(pid) != pid:
                return False
            argv = Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace")
            cwd = Path(os.readlink(f"/proc/{pid}/cwd"))
        except OSError:
            return False
        return runs_dev_run(argv.split("\0")) and cwd == self.home.worktree.resolve()

    def drop(self) -> None:
        """Drop the env's database and empty its filestore and streams."""
        container, user, database = self._db()
        subprocess.run(
            [
                "docker",
                "exec",
                container,
                "psql",
                "-U",
                user,
                "-d",
                "postgres",
                "-qc",
                f'DROP DATABASE IF EXISTS "{database}"',
            ],
            check=True,
            capture_output=True,
        )
        for sub in ("filestore", "filestreams"):
            shutil.rmtree(self.env_dir / sub, ignore_errors=True)
        log(f"dropped {database} and emptied {self.env_dir}")

    def reference_seed(self, lists: list[str]) -> None:
        """``mascope reference seed``: the default lists, then any named one."""
        names = [n for n in lists if n != "default"]
        calls = ([[]] if "default" in lists else []) + ([names] if names else [])
        for chosen in calls:
            self._cli("reference", "seed", "--yes", *chosen)

    def _query(self, sql: str) -> list[dict]:
        container, user, database = self._db()
        # libpq's PGOPTIONS sets the session's default before the query runs,
        # so the server itself refuses a write in a read-only instance's.
        read_only = (
            ["-e", "PGOPTIONS=-c default_transaction_read_only=on"]
            if self.read_only
            else []
        )
        out = subprocess.run(
            [
                "docker",
                "exec",
                *read_only,
                container,
                "psql",
                "-U",
                user,
                "-d",
                database,
                "-Atc",
                f"select coalesce(json_agg(t), '[]') from ({sql}) t",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if out.returncode != 0:
            raise BenchError(f"cannot read {database}: {out.stderr.strip()[-300:]}")
        return json.loads(out.stdout)

    def samples(self) -> dict[str, dict]:
        """The instance's sample files by hash, each with its samples and modes."""
        rows = self._query(
            "select f.sha256, f.sample_file_id, f.filename, f.processing_status, "
            "f.processing_detail, coalesce(json_agg(json_build_object("
            "'sample_item_id', i.sample_item_id, 'mode', m.ionization_mode_name, "
            "'batch', i.sample_batch_id)) "
            "filter (where i.sample_item_id is not null), '[]') as items "
            "from sample_file f left join sample_item i on i.sample_file_id = f.sample_file_id "
            "left join ionization_mode m on m.ionization_mode_id = i.ionization_mode_id "
            "where f.sha256 is not null group by f.sample_file_id"
        )
        return {r["sha256"]: r for r in rows}

    def mechanisms(self) -> dict[str, str]:
        """Each ionization mechanism's notation, by its id."""
        rows = self._query(
            "select ionization_mechanism_id, ionization_mechanism from ionization_mechanism"
        )
        return {r["ionization_mechanism_id"]: r["ionization_mechanism"] for r in rows}

    def sample_items(self, ids: list[str]) -> list[dict]:
        """The fields an import copies of each sample, as the database holds them."""
        if not ids:
            return []
        wanted = ",".join("'" + i.replace("'", "") + "'" for i in ids)
        return self._query(
            "select sample_item_id, sample_file_id, sample_item_name, sample_item_type, "
            "sample_item_attributes, filter_id, tic, polarity, ionization_mode_id, t0, t1 "
            f"from sample_item where sample_item_id in ({wanted})"
        )

    def sample_workspaces(self) -> dict[str, str]:
        rows = self._query(
            "select i.sample_item_id, d.workspace_id from sample_item i "
            "join sample_batch b on b.sample_batch_id = i.sample_batch_id "
            "join dataset d on d.dataset_id = b.dataset_id"
        )
        return {r["sample_item_id"]: r["workspace_id"] for r in rows}

    def sample_batches(self) -> dict[str, str]:
        rows = self._query(
            "select sample_item_id, sample_batch_id from sample_item "
            "where sample_batch_id is not null"
        )
        return {r["sample_item_id"]: r["sample_batch_id"] for r in rows}

    def batch_datasets(self) -> dict[str, str]:
        rows = self._query("select sample_batch_id, dataset_id from sample_batch")
        return {r["sample_batch_id"]: r["dataset_id"] for r in rows}

    def streams(self) -> tuple[list[str], list[str]]:
        """The converter's queue: files waiting, and files it quarantined."""
        streams = self.env_dir / "filestreams"

        def names(folder: Path) -> list[str]:
            return (
                sorted(p.name for p in folder.iterdir() if p.is_file())
                if folder.is_dir()
                else []
            )

        return names(streams), names(streams / "failed_files")

    def bundle_seed(self, version: str) -> dict:
        from mascope_cli.cmd.demo import bundles

        listing = bundles.load_manifest(version)
        dump = bundles.bundle_dir(version) / listing["seed"]["dump"]
        return read_bundle_seed(dump, self._db()[0])

    def owner_secret(self) -> Path:
        return self.runtime / ".runtime" / "secrets" / "server_owner_secret_key.txt"


def port_listened(port: int) -> bool:
    """Whether something accepts connections on the port, on this host."""
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


def listeners(port: int) -> set[int]:
    """The pids of this user's processes that listen on a TCP port.

    Read from ``/proc``: the listening sockets' inodes from ``/proc/net/tcp``
    and ``tcp6``, then the processes whose descriptors hold them. Another
    account's processes cannot be read, and are not in the answer.
    """
    inodes = set()
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            lines = Path(table).read_text().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            cols = line.split()
            # local address "ADDR:PORT" in hex; state 0A is LISTEN.
            if len(cols) > 9 and cols[3] == "0A":
                if int(cols[1].rsplit(":", 1)[1], 16) == port:
                    inodes.add(cols[9])
    wanted = {f"socket:[{inode}]" for inode in inodes}
    pids = set()
    if not wanted:
        return pids
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            for fd in (proc / "fd").iterdir():
                with contextlib.suppress(OSError):
                    if os.readlink(fd) in wanted:
                        pids.add(int(proc.name))
                        break
        except OSError:
            continue
    return pids


def _stop_group(
    pgid: int, wait_s: float, reap: Callable[[], object] | None = None
) -> None:
    """SIGTERM a process group, wait up to ``wait_s`` seconds for it to be
    gone, then SIGKILL what is left of it and wait for that a little.

    :param reap: Reaps the group's leader when this process is its parent:
        an exited leader stays in its group as a zombie until it is reaped.
    """
    reap = reap or (lambda: None)

    with contextlib.suppress(ProcessLookupError):
        os.killpg(pgid, signal.SIGTERM)
        for _ in range(max(1, int(wait_s))):
            time.sleep(1)
            reap()
            try:
                os.killpg(pgid, 0)
            except ProcessLookupError:
                return
        os.killpg(pgid, signal.SIGKILL)
        # What is left of it closes its sockets as it exits: wait for that.
        for _ in range(10):
            time.sleep(0.5)
            reap()
            os.killpg(pgid, 0)


def runs_dev_run(argv: list[str]) -> bool:
    """Whether a command line runs ``mascope dev run``, through ``uv run`` or not."""
    return any(
        Path(arg).name == "mascope" and argv[i + 1 : i + 3] == ["dev", "run"]
        for i, arg in enumerate(argv)
    )


def bundle_dir(version: str) -> Path:
    """A demo bundle's cache directory, fetched and verified first if need be."""
    from mascope_cli.cmd.demo import _fetch, bundles

    if not bundles.is_cached(version):
        log(f"fetching demo bundle {version}")
        _fetch.fetch(version)
    return bundles.bundle_dir(version)


# --------------------------------------------------------------------- init


@dataclass
class Bench:
    """``init`` and ``status`` over one home, one instance and its API."""

    home: Home
    instance: Instance
    connect: Callable[[str], Api]
    bundle_dir: Callable[[str], Path] = bundle_dir
    wait_s: float = WAIT_S
    poll_s: float = POLL_S
    upload_pause_s: float = UPLOAD_PAUSE_S
    sleep: Callable[[float], None] = time.sleep

    def init(
        self,
        manifest_path: Path,
        ref: str = "develop",
        rebuild: bool = False,
        checkout: Path | None = None,
        keep_running: bool = False,
    ) -> int:
        m = bench_manifest.load(manifest_path)
        if checkout is None and m.corpus_checkout:
            checkout = Path(m.corpus_checkout).expanduser()
        files = bench_manifest.resolve(m, self.bundle_dir, checkout)
        # Read before anything starts, by the card's own rule for an entry,
        # so a list the card would refuse stops init here; kept in the state
        # alone, never seeded into the instance.
        truth = bench_manifest.read_truth(m, bench_run._compare_module().truth_key)
        # A truth set's scorer, checked by its hashes before anything starts.
        scorers = bench_manifest.read_scorers(m)
        self.home.make()
        state = load_state(self.home, self.instance.env)
        if rebuild:
            self.instance.check_env()
            log(f"--rebuild: dropping env {self.instance.env}'s database and filestore")
            self.instance.stop()
            self.instance.drop()
            # The dump of a run that never put the database back would
            # otherwise be restored over the rebuilt database by the next run.
            bench_run.discard_restore_point(self.home, log)
            for path in (self.home.creds, self.home.env_file):
                path.unlink(missing_ok=True)
            state = new_state(self.instance.env)
            # A rebuild starts the whole state over, the reference and the
            # cards with it. Written whole once, here, so a card recorded
            # after it is kept by init's later saves of its own keys.
            with bench_run.state_guard(self.home.root):
                save_state(self.home, state)

        todo = plan(m, state)
        # A set that asks for a batch of its own and has none yet gets one,
        # also when no file is new.
        unbatched = [
            name
            for name, records in (
                (
                    s.name,
                    list(
                        (
                            (state["sets"].get(s.name) or {}).get("samples") or {}
                        ).values()
                    ),
                )
                for s in m.sets.values()
                if s.own_batch
            )
            if records
            and not any(r.get("problems") for r in records)
            and not all(r.get("acquisition_items") for r in records)
        ]
        if todo.refused:
            raise BenchError(
                "the instance holds what the manifest no longer says; --rebuild to start over:\n  "
                + "\n  ".join(todo.refused)
            )
        if todo.empty and not unbatched:
            if (state["manifest"] or {}).get("digest") == m.digest:
                built = state["build"] or {}
                log(
                    f"the bench already holds manifest {m.name!r} ({m.digest[:12]}): nothing to do "
                    f"(last started at {str(built.get('sha'))[:9]}; --rebuild builds it again)"
                )
                return 0
            # The same files and seeds, read another way (a profile, a
            # window, a label): recorded, with nothing to start.
            self._record_manifest(m, manifest_path, state)
            self._describe_sets(m, state, truth, scorers)
            self._save(state)
            log(
                f"manifest {m.name!r} ({m.digest[:12]}) changed only how its sets are "
                f"read: recorded in {self.home.state}, nothing started"
            )
            return 0

        self.instance.check_env()
        slot, port = self.instance.bind()
        state["slot"], state["api_port"] = slot, port
        sha = self.instance.checkout(ref)
        # Samples recorded before builds were kept per file were all ingested
        # at the build the state named until now.
        earlier = (state["build"] or {}).get("sha")
        for held in state["sets"].values():
            for record in held["samples"].values():
                record.setdefault("build", earlier)
        state["build"] = {"ref": ref, "sha": sha, "at": now()}
        self._record_manifest(m, manifest_path, state)
        self._save(state)

        log(
            f"env {self.instance.env}, slot {slot}, api :{port}, ref {ref} at {sha[:9]}"
        )
        base = self.instance.start()
        try:
            api = self.connect(base)
            problems = self._seed(api, m, todo, state, checkout)
            problems += self._ingest(api, m, files, todo, state, sha, truth, scorers)
            problems += self._own_batches(api, m, state)
        finally:
            if not keep_running:
                self.instance.stop()
        self._save(state)
        self._summary(m, state)
        if problems:
            log(f"{len(problems)} problem(s):")
            for problem in problems:
                print(f"  {problem}", flush=True)
            return 1
        return 0

    def _save(self, state: dict) -> None:
        """Save what ``init`` builds and seeds, and leave the rest of the
        state as it is on disk (``update_state``)."""
        update_state(self.home, self.instance.env, state, INIT_KEYS)

    def _record_manifest(self, m: Manifest, manifest_path: Path, state: dict) -> None:
        """The manifest's copy beside the state, and its name and digest in it."""
        self.home.write_private(
            self.home.manifest, json.dumps(m.source, indent=2) + "\n"
        )
        state["manifest"] = {
            "name": m.name,
            "digest": m.digest,
            "from": str(Path(manifest_path).resolve()),
        }

    def _describe_sets(
        self,
        m: Manifest,
        state: dict,
        truth: dict[str, dict] | None = None,
        scorers: dict[str, dict] | None = None,
    ) -> None:
        """Each set's label, profile, class and window, as the manifest says,
        and its authors' list (``bench_manifest.read_truth``) where it names
        one, which ``bench run`` hands to the card. A truth set also keeps
        that it is read only when named, that it has a batch of its own, and
        its scorer (``bench_manifest.read_scorers``); every other set keeps
        none of the three, as before."""
        truth = truth or {}
        scorers = scorers or {}
        for s in m.sets.values():
            entry = state["sets"].setdefault(
                s.name,
                {"mode": s.mode, "instrument_class": s.instrument_class, "samples": {}},
            )
            entry.update(
                {
                    "label": s.label,
                    "profile": s.profile,
                    "instrument_class": s.instrument_class,
                    "reference_window_ppm": (
                        vars(s.reference_window_ppm) if s.reference_window_ppm else None
                    ),
                }
            )
            if s.name in truth:
                entry["truth"] = truth[s.name]
            else:
                entry.pop("truth", None)
            for key, value in (
                ("named_only", s.named_only),
                ("own_batch", s.own_batch),
                ("scorer", scorers.get(s.name)),
            ):
                if value:
                    entry[key] = value
                else:
                    entry.pop(key, None)

    def _seed(
        self, api: Api, m: Manifest, todo: Plan, state: dict, checkout: Path | None
    ) -> list[str]:
        problems: list[str] = []
        by_source: dict[str, tuple[bench_manifest.Seed, list[str], list[str]]] = {}
        for s in m.sets.values():
            entry = by_source.setdefault(s.seed.key, (s.seed, [], []))
            if s.mode in todo.modes and s.mode not in entry[1]:
                entry[1].append(s.mode)
            for name in s.collections:
                if name in todo.collections and name not in entry[2]:
                    entry[2].append(name)
        for key, (seed_ref, modes, colls) in by_source.items():
            if not (modes or colls):
                continue
            if seed_ref.bundle:
                full = self.instance.bundle_seed(seed_ref.bundle)
            elif seed_ref.file:
                if m.folder is None:
                    raise BenchError(f"seed {key} needs the manifest's folder")
                full = json.loads(
                    (m.folder / seed_ref.file).read_text(encoding="utf-8")
                )
            else:
                if checkout is None:
                    raise BenchError(f"seed {key} needs a corpus checkout")
                full = json.loads(
                    (checkout / seed_ref.corpus).read_text(encoding="utf-8")
                )
            chosen = select_seed(full, modes, colls)
            log(
                f"seeding {len(chosen['ionization_modes'])} mode(s) and "
                f"{len(chosen['target_collections'])} collection(s) from {key}"
            )
            problems += load_seed(api, chosen, key, state["seeded"])
            self._save(state)
        if todo.mechanisms:
            # After the seeds: a row a seed already made is recorded, not
            # made twice.
            log(
                f"seeding the swap-adduct arm's mechanism(s): {', '.join(todo.mechanisms)}"
            )
            problems += seed_decoy_mechanisms(api, state["seeded"])
            self._save(state)
        if todo.reference_lists:
            log(f"seeding reference lists: {', '.join(todo.reference_lists)}")
            self.instance.reference_seed(todo.reference_lists)
            state["seeded"]["reference_lists"] += todo.reference_lists
            self._save(state)
        return problems

    def _ingest(
        self,
        api: Api,
        m: Manifest,
        files: dict[str, ResolvedFile],
        todo: Plan,
        state: dict,
        sha: str,
        truth: dict[str, dict] | None = None,
        scorers: dict[str, dict] | None = None,
    ) -> list[str]:
        """Upload, wait, check; each record names the build that ingested it."""
        held = self.instance.samples()
        uploads = [files[k] for k in todo.uploads if files[k].sha256 not in held]
        if len(uploads) < len(todo.uploads):
            log(
                f"{len(todo.uploads) - len(uploads)} file(s) are in the instance already"
            )
        unsent = self._upload(api, uploads)
        held = self._wait(files, todo.uploads + todo.recheck)
        # One more pass for what the converter quarantined or never got: a
        # file whose context arrived before a converter was connected.
        lost = [f for f in uploads if f.sha256 not in held and f.name not in unsent]
        if lost:
            log(f"{len(lost)} file(s) did not come through; uploading them once more")
            unsent += self._upload(api, lost)
            held = self._wait(files, todo.uploads + todo.recheck)

        problems: list[str] = []
        for key in todo.uploads + todo.recheck:
            set_name = next(n for n, ref in m.files() if ref.key == key)
            s = m.sets[set_name]
            own = (
                ((state["sets"].get(set_name) or {}).get("own_batch_id"))
                if s.own_batch
                else None
            )
            record = self._check(
                api, s, files[key], held.get(files[key].sha256), own_batch=own
            )
            entry = state["sets"].setdefault(
                set_name,
                {"mode": s.mode, "instrument_class": s.instrument_class, "samples": {}},
            )
            entry["mode"] = s.mode
            # A recheck looks again at what an earlier build ingested.
            earlier = entry["samples"].get(key) or {}
            if earlier.get("acquisition_items"):
                # Its samples in the set's own batch stay the ones it reads.
                record["acquisition_items"] = record["items"]
                record["items"] = earlier["items"]
            record["build"] = (
                earlier.get("build") if key in todo.recheck else None
            ) or sha
            entry["samples"][key] = record
            problems += [
                f"set {set_name}: {files[key].name}: {p}" for p in record["problems"]
            ]
        self._describe_sets(m, state, truth, scorers)
        return problems

    def _own_batches(self, api: Api, m: Manifest, state: dict) -> list[str]:
        """A batch of its own for each set that asks for one (``own_batch``).

        The server files an upload in a daily batch of its instrument and
        mode, so a set spread over days sits in many, beside other sets' files
        of the same days. A pass of the batch stages and the reference's
        batch read a batch whole, so a set read alone needs a batch holding
        it alone: an analysis batch in a dataset of its own, in its
        instrument's workspace, into which each of its samples is imported.
        The set's records then name the imported samples (``items``), and
        keep the acquisition ones they were imported from
        (``acquisition_items``). A set with a file not ready gets none yet: a
        later ``init`` makes it once every file is.
        """
        problems: list[str] = []
        for s in m.sets.values():
            if not s.own_batch:
                continue
            entry = state["sets"].get(s.name) or {}
            records = list((entry.get("samples") or {}).values())
            if not records or any(r.get("problems") for r in records):
                problems.append(
                    f"set {s.name}: no batch of its own until every file is ready"
                )
                continue
            sources = {
                item["sample_item_id"]: record
                for record in records
                for item in record.get("acquisition_items") or record["items"]
            }
            batch_id = entry.get("own_batch_id")
            done = {
                item.get("from")
                for record in records
                if record.get("acquisition_items")
                for item in record["items"]
            }
            todo = [i for i in sources if i not in done]
            if not todo:
                continue
            if batch_id is None:
                workspace = self.instance.sample_workspaces().get(next(iter(sources)))
                dataset = api.post(
                    f"/api/workspaces/{workspace}/datasets",
                    {
                        "dataset_name": f"bench set {s.name}",
                        "dataset_description": OWN_BATCH_NOTE,
                        "dataset_type": "ANALYSIS",
                    },
                )
                made = (
                    api.post(
                        "/api/sample/batches",
                        {
                            "dataset_id": dataset["dataset_id"],
                            "sample_batch_name": f"bench set {s.name}",
                            "sample_batch_description": OWN_BATCH_NOTE,
                            "sample_batch_type": "ANALYSIS",
                            "target_collection_ids": [],
                        },
                    )
                    if dataset and dataset.get("dataset_id")
                    else None
                )
                if not made or not made.get("sample_batch_id"):
                    problems.append(f"set {s.name}: its own batch could not be made")
                    continue
                batch_id = entry["own_batch_id"] = made["sample_batch_id"]
                self._save(state)
            fields = {r["sample_item_id"]: r for r in self.instance.sample_items(todo)}
            payload = []
            for item in todo:
                row = dict(fields[item])
                row.pop("sample_item_id")
                payload.append({**row, "sample_batch_id": batch_id})
            log(f"set {s.name}: importing {len(payload)} sample(s) into its own batch")
            if (
                api.post(
                    f"/api/sample/batches/{batch_id}/import", {"sample_items": payload}
                )
                is None
            ):
                problems.append(
                    f"set {s.name}: the import into its own batch was refused"
                )
                continue
            problems += self._take_own_items(s, entry, batch_id, sources, fields)
        return problems

    def _take_own_items(
        self, s, entry: dict, batch_id: str, sources: dict, fields: dict
    ) -> list[str]:
        """Wait for the imported samples, then name them in the set's records."""
        want = {(f["sample_file_id"], f["t0"], f["t1"]): i for i, f in fields.items()}
        deadline = time.monotonic() + self.wait_s
        while True:
            batches = self.instance.sample_batches()
            mine = [i for i, b in batches.items() if b == batch_id]
            got = {
                (f["sample_file_id"], f["t0"], f["t1"]): f["sample_item_id"]
                for f in self.instance.sample_items(mine)
            }
            if set(want) <= set(got):
                break
            if time.monotonic() > deadline:
                return [
                    f"set {s.name}: {len(set(want) - set(got))} sample(s) never "
                    "reached its own batch"
                ]
            self.sleep(self.poll_s)
        held = self.instance.samples()
        modes = {
            item["sample_item_id"]: item["mode"]
            for row in held.values()
            for item in row["items"]
        }
        for key, source in want.items():
            record = sources[source]
            record.setdefault("acquisition_items", record["items"])
            peaks = {
                i["sample_item_id"]: i.get("peaks") for i in record["acquisition_items"]
            }
            new = got[key]
            items = [
                i for i in record["items"] if i.get("from") and i["from"] != source
            ]
            items.append(
                {
                    "sample_item_id": new,
                    "mode": modes.get(new),
                    "peaks": peaks.get(source),
                    "from": source,
                }
            )
            record["items"] = items
        log(f"set {s.name}: {len(want)} sample(s) in its own batch")
        return []

    def _upload(self, api: Api, uploads: list[ResolvedFile]) -> list[str]:
        """Upload each file, holding on while the server refuses; the names never sent."""
        unsent = []
        for i, file in enumerate(uploads, 1):
            error = None
            for _ in range(UPLOAD_ATTEMPTS):
                try:
                    api.upload(file)
                except UploadError as refused:
                    error = refused
                    if not refused.retry:
                        break
                    self.sleep(self.upload_pause_s)
                else:
                    error = None
                    break
            if error is not None:
                unsent.append(file.name)
                log(f"upload of {file.name} failed: {error}")
            if i % 25 == 0 or i == len(uploads):
                log(f"uploaded {i - len(unsent)}/{len(uploads)}")
        return unsent

    def _wait(self, files: dict[str, ResolvedFile], keys: list[str]) -> dict[str, dict]:
        """Wait until the pipeline has settled over ``keys``; the samples by hash."""
        wanted = {files[k].sha256 for k in keys}
        deadline = time.monotonic() + self.wait_s
        last, stable = None, 0
        while True:
            held = self.instance.samples()
            pending, _ = self.instance.streams()
            busy = sorted(
                held[sha]["sample_file_id"]
                for sha in wanted & set(held)
                if held[sha]["processing_status"] in RUNNING
            )
            signature = (len(wanted & set(held)), tuple(busy), len(pending))
            settled = not pending and not busy
            stable = stable + 1 if settled and signature == last else 0
            last = signature
            log(
                f"{len(wanted & set(held))}/{len(wanted)} in, {len(busy)} processing, "
                f"{len(pending)} queued"
            )
            if wanted <= set(held) and settled or stable >= SETTLED_POLLS:
                return held
            if time.monotonic() > deadline:
                log(f"the pipeline did not settle within {self.wait_s / 60:.0f} min")
                return held
            self.sleep(self.poll_s)

    def _check(
        self,
        api: Api,
        s: bench_manifest.BenchSet,
        file: ResolvedFile,
        row: dict | None,
        own_batch: str | None = None,
    ) -> dict:
        """A sample file's record for the state, and what is wrong with it.

        A file of a set with a batch of its own holds a sample in its daily
        batch and one in the set's: the record reads the daily one, which
        ``_own_batches`` imports again."""
        if row is None:
            return {
                "name": file.name,
                "sample_file_id": None,
                "items": [],
                "problems": ["never ingested"],
            }
        problems = []
        if row["processing_status"] in RUNNING:
            problems.append(f"still processing ({row['processing_status']})")
        elif row["processing_status"] != "done":
            problems.append(
                f"{row['processing_status']}: {row.get('processing_detail') or ''}".strip()
            )
        items = []
        for item in row["items"]:
            if (
                s.own_batch
                and item.get("batch") is not None
                and item.get("batch") == own_batch
            ):
                continue
            try:
                peaks = api.peak_count(item["sample_item_id"])
            except ApiError as error:
                # Not a verdict on the data: the count could not be read.
                peaks = None
                problems.append(f"sample {item['sample_item_id']}: {error}")
            items.append(
                {
                    "sample_item_id": item["sample_item_id"],
                    "mode": item["mode"],
                    "peaks": peaks,
                }
            )
            if item["mode"] is None:
                problems.append(f"sample {item['sample_item_id']} resolved no mode")
            elif item["mode"] != s.mode:
                problems.append(
                    f"sample {item['sample_item_id']} resolved {item['mode']!r}, not {s.mode!r}"
                )
            if peaks == 0:
                problems.append(f"sample {item['sample_item_id']} has no peaks")
        if not items:
            problems.append("no samples")
        return {
            "name": file.name,
            "sample_file_id": row["sample_file_id"],
            "status": row["processing_status"],
            "items": items,
            "problems": problems,
        }

    def _summary(self, m: Manifest, state: dict) -> None:
        for name, s in state["sets"].items():
            if name not in m.sets:
                continue
            ok = sum(1 for r in s["samples"].values() if not r["problems"])
            items = sum(len(r["items"]) for r in s["samples"].values())
            log(
                f"set {name}: {ok}/{len(s['samples'])} files ready, {items} samples, mode {s['mode']!r}"
            )

    # ---------------------------------------------------------------- status

    def status(self, out=None) -> int:
        out = out or sys.stdout
        if not self.home.state.exists():
            print(
                f"no bench in {self.home.root}: run `bench.py init <manifest>`",
                file=out,
            )
            return 1
        state = load_state(self.home, self.instance.env)
        build = state.get("build") or {}
        manifest = state.get("manifest") or {}
        print(
            f"env       {state['env']}  (slot {state['slot']}, api :{state['api_port']})",
            file=out,
        )
        print(f"home      {self.home.root}", file=out)
        print(
            f"manifest  {manifest.get('name')} ({str(manifest.get('digest'))[:12]})",
            file=out,
        )
        print(
            f"started   {build.get('ref')} at {str(build.get('sha'))[:9]}, {build.get('at')}",
            file=out,
        )
        print("sets", file=out)
        for name, s in state["sets"].items():
            records = s["samples"].values()
            ok = sum(1 for r in records if not r["problems"])
            items = sum(len(r["items"]) for r in records)
            window = s.get("reference_window_ppm")
            window_text = (
                f"{window['trust']:g}/{window['search']:g} ppm"
                if window
                else "reference default"
            )
            # A record from before builds were kept per file was ingested at
            # the build the state names, as ``init`` fills it in.
            builds = sorted(
                {str(r.get("build") or build.get("sha"))[:9] for r in records}
            )
            truth = s.get("truth")
            print(
                f"  {name:<4} {s.get('instrument_class', '?'):<8} {s.get('profile', '?'):<6} "
                f"{ok}/{len(records)} files ready, {items} samples, mode {s['mode']!r}, "
                f"window {window_text}, built at {', '.join(builds) or '-'}"
                + (
                    f", authors' list of {len(truth['formulas'])} formulas"
                    if truth
                    else ""
                ),
                file=out,
            )
        for line in bench_reference.status_lines(state.get("reference")):
            print(line, file=out)
        baseline = state.get("baseline")
        print(
            f"baseline  {baseline['ref']} at {str(baseline['sha'])[:9]}, {baseline['at']}"
            if baseline
            else "baseline  none yet",
            file=out,
        )
        cards = state.get("cards") or []
        if cards:
            print("cards", file=out)
            for card in cards[-5:]:
                how = f"reused {card['reused']}" if card.get("reused") else "run"
                if card.get("config"):
                    how += " with a run config"
                print(
                    f"  {card.get('at')}  {card.get('ref')} at {str(card.get('sha'))[:9]}  "
                    f"{card.get('verdict') or '-'}  engine {str(card.get('digest') or '-')[:12]}  "
                    f"{how}  {card.get('path')}",
                    file=out,
                )
        else:
            print("cards     none yet", file=out)
        return 0


# ------------------------------------------------------------------ inspect


def _no_writes(*_args, **_kwargs):
    raise BenchError("bench inspect writes nothing")


def inspect_bench(
    home: Home,
    instance: Instance,
    out=None,
    look=bench_inspection.Inspect,
    reader=bench_inspection.Reader,
    **options,
) -> int:
    """``bench inspect``: the bench's runs, sizes, schema and settings,
    scrubbed (``inspection.py``). It reads the state as it is on disk, takes
    no lock, and gives the scrub's ``BenchRun`` nothing that writes or signs
    in. ``look`` and ``reader`` are another command's that reads the same way
    (``mass_scatter.py``), with its own ``options``."""
    out = out or sys.stdout
    if not home.state.exists():
        print("no bench here: run `bench.py init <manifest>`", file=out)
        return 1
    state = load_state(home, instance.env)
    runner = bench_run.BenchRun(
        home=home,
        instance=instance,
        connect=_no_writes,
        load_state=lambda: load_state(home, instance.env),
        save_state=_no_writes,
    )
    try:
        env_dir = instance.env_dir
    except BenchError:
        env_dir = None
    return look(
        home=home,
        instance=instance,
        reader=reader(instance._query),
        runner=runner,
        state=state,
        env_dir=env_dir,
        checkout=instance.checkout_revisions,
        **options,
    ).print(out)


def mass_scatter(home: Home, instance: Instance, card=None, out=None) -> int:
    """``bench mass-scatter``: the committed rows' mass errors against the
    width they were scored at (``mass_scatter.py``), read as ``inspect``
    reads."""
    # Here, not above: it loads the composition library, which would slow the
    # start of every other command.
    import mass_scatter as bench_mass_scatter

    return inspect_bench(
        home,
        instance,
        out,
        look=bench_mass_scatter.MassScatter,
        reader=bench_mass_scatter.Reader,
        card_path=card,
    )


def hydrates(home: Home, instance: Instance, card=None, out=None) -> int:
    """``bench hydrates``: unexplained peaks one and two waters from a committed
    ion, against chance (``hydrates.py``), read as ``inspect`` reads."""
    import hydrates as bench_hydrates  # here for the reason above

    return inspect_bench(
        home,
        instance,
        out,
        look=bench_hydrates.Hydrates,
        reader=bench_hydrates.Reader,
        card_path=card,
    )


def base_peak(
    home: Home, instance: Instance, card=None, more: Path | None = None, out=None
) -> int:
    """``bench base-peak``: what the limits set against the base peak let
    through where a scan starts above the reagent ion (``base_peak.py``), read
    as ``inspect`` reads. ``more`` names sets of another env beside the
    card's."""
    import base_peak as bench_base_peak  # here for the reason above

    options = {}
    if more is not None:
        env, sets = bench_base_peak.read_more(more)
        other = DevInstance(home, env=env, read_only=True)
        options = {"more": sets, "elsewhere": bench_base_peak.Reader(other._query)}
    return inspect_bench(
        home,
        instance,
        out,
        look=bench_base_peak.BasePeak,
        reader=bench_base_peak.Reader,
        card_path=card,
        **options,
    )


# ---------------------------------------------------------------------- cli


def positive_int(text: str) -> int:
    """An argument that is a whole number of at least 1."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"{value} is not 1 or more")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="bench.py", description=__doc__.split("\n\n")[0]
    )
    parser.add_argument(
        "--home",
        type=Path,
        help="the bench's folder (default $MASCOPE_PATH/.runtime/bench)",
    )
    parser.add_argument(
        "--env", default=DEFAULT_ENV, help="the instance's env (default bench)"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p_init = sub.add_parser(
        "init", help="build or update the bench instance from a manifest"
    )
    p_init.add_argument("manifest", type=Path)
    p_init.add_argument(
        "--ref",
        default="develop",
        help="the build whose backend ingests (default develop)",
    )
    p_init.add_argument(
        "--rebuild", action="store_true", help="drop the database and filestore first"
    )
    p_init.add_argument(
        "--checkout", type=Path, help="a corpus checkout, for corpus objects"
    )
    p_init.add_argument(
        "--keep-running", action="store_true", help="leave the backend running"
    )
    p_init.add_argument(
        "--wait", action="store_true", help="queue behind another bench command"
    )
    p_ref = sub.add_parser(
        "reference",
        help="install peaky at a release tag and publish its run of every sample",
    )
    p_ref.add_argument("--pin", required=True, help="peaky's release tag, vX.Y.Z")
    p_ref.add_argument(
        "--settings",
        type=Path,
        metavar="FILE",
        help="run peaky's batch per set with this settings file (kept in the "
        "private manifest folder), publishing its merged rows with their levels "
        "per sample; without it each sample runs alone through peaky assign",
    )
    p_ref.add_argument(
        "--reinstall",
        action="store_true",
        help="install the pin again, from the same lock",
    )
    p_ref.add_argument(
        "--jobs",
        type=int,
        default=2,
        help="samples run at once (default 2); with --settings, peaky batch's own --jobs",
    )
    p_ref.add_argument(
        "--set",
        action="append",
        dest="sets",
        metavar="NAME",
        help="only this set (repeatable; default every set)",
    )
    p_ref.add_argument(
        "--peaky-url",
        default=bench_reference.PEAKY_URL,
        help="where peaky is cloned from, the first time",
    )
    p_ref.add_argument(
        "--wait", action="store_true", help="queue behind another bench command"
    )
    p_run = sub.add_parser(
        "run",
        help="run a ref's in-app engine on the sets beside the pinned reference, and card it",
    )
    p_run.add_argument("ref", help="a branch, tag or commit (origin/<ref> first)")
    p_run.add_argument(
        "--sets",
        type=lambda text: [n.strip() for n in text.split(",") if n.strip()],
        help="only these sets, comma-separated (default every set)",
    )
    p_run.add_argument(
        "--decoys", action="store_true", help="run the decoy arms too (step 5.2)"
    )
    p_run.add_argument(
        "--batch",
        action="store_true",
        help="run the batch arm too: a pass of the batch stages on each set's "
        "batch, then every sample again, carded beside the control",
    )
    p_run.add_argument(
        "--baseline",
        action="store_true",
        help="diff the card against develop's rolling baseline; a run of develop's "
        "head becomes the next baseline",
    )
    configs = p_run.add_mutually_exclusive_group()
    configs.add_argument(
        "--config",
        metavar="JSON",
        help="ask every in-app run with this run config, a JSON object of the "
        "engine's run options (default none: the engine's defaults); the card "
        "says so and is never the baseline",
    )
    configs.add_argument(
        "--config-file",
        type=Path,
        metavar="PATH",
        help="--config, read from a file",
    )
    p_run.add_argument(
        "--post",
        type=int,
        metavar="PR",
        help="post the card on this pull request as one comment, edited in place "
        "on a re-run; diffs against develop's baseline as --baseline does",
    )
    p_run.add_argument(
        "--fresh",
        action="store_true",
        help="run even when a complete card of the head's engine inputs exists",
    )
    p_run.add_argument(
        "--check",
        action="store_true",
        help="only say whether the head has a complete card of its engine inputs "
        "for this request (exit 0) or would run (exit 1); writes, posts and "
        "queues nothing",
    )
    p_run.add_argument(
        "--no-wait",
        action="store_true",
        help="refuse rather than wait while another bench command runs",
    )
    p_run.add_argument(
        "--jobs",
        type=int,
        default=bench_run.JOBS,
        help=f"samples run at once (default {bench_run.JOBS})",
    )
    p_run.add_argument(
        "--budget-min",
        type=float,
        default=None,
        help=f"minutes a set may take (default {bench_run.BUDGET_MIN:g}, "
        f"{bench_run.TRUTH_BUDGET_MIN:g} for a truth set)",
    )
    p_run.add_argument(
        "--run-limit-min",
        type=float,
        default=None,
        help="minutes one run may take from its start before it is left out as "
        f"stalled (default {bench_run.RUN_LIMIT_MIN:g}, "
        f"{bench_run.RUN_LIMIT_DECOYS_MIN:g} with --decoys)",
    )
    p_run.add_argument(
        "--pass-limit-min",
        type=float,
        default=None,
        help="minutes a pass of the batch stages may take from its launch before "
        f"the set's batch arm is left off as stalled (default "
        f"{bench_run.PASS_LIMIT_MIN:g} with --batch, "
        f"{bench_run.TRUTH_PASS_LIMIT_MIN:g} for a truth set's pass)",
    )
    p_run.add_argument(
        "--workers",
        type=int,
        default=bench_run.WORKERS,
        help=f"the ref's backend's uvicorn workers (default {bench_run.WORKERS})",
    )
    p_base = sub.add_parser(
        "baseline", help="develop's rolling baseline card, or make a card of develop it"
    )
    p_base.add_argument(
        "card", nargs="?", help="a card folder under cards/ to make the baseline"
    )
    p_base.add_argument(
        "--wait", action="store_true", help="queue behind another bench command"
    )
    p_review = sub.add_parser(
        "review",
        help="the engines' top tier disagreements as a sheet of verdicts to give, "
        "or record a filled one",
    )
    p_review.add_argument(
        "--sets",
        type=lambda text: [n.strip() for n in text.split(",") if n.strip()],
        help="only these sets, comma-separated (default every set)",
    )
    p_review.add_argument(
        "--top",
        type=positive_int,
        default=bench_review.TOP,
        help=f"rows per set on the sheet (default {bench_review.TOP})",
    )
    p_review.add_argument(
        "--record",
        type=Path,
        metavar="SHEET",
        help="post the verdicts a filled sheet holds",
    )
    p_review.add_argument(
        "--recalibrate",
        action="store_true",
        help="with --record: refit the curve of each instrument class the "
        "verdicts hold, once per class",
    )
    p_review.add_argument(
        "--wait", action="store_true", help="queue behind another bench command"
    )
    p_post = sub.add_parser(
        "post",
        help="post the newest card of a ref's current head on a pull request, "
        "without running anything",
    )
    p_post.add_argument("ref", help="the ref the card was run for, as it was named")
    p_post.add_argument(
        "--pr", type=int, required=True, metavar="N", help="the pull request"
    )
    sub.add_parser("status", help="the env, slot, sets, reference pin and last cards")
    sub.add_parser(
        "inspect",
        help="look inside the bench, read-only and without the lock: runs by "
        "status, the newest card's runs, table sizes, the schema's revision, "
        "the env's settings and filestore; names scrubbed",
    )
    p_scatter = sub.add_parser(
        "mass-scatter",
        help="the mass errors of a card's committed rows against the width they "
        "were scored at, by S/N and instrument class; read-only and without the "
        "lock, names scrubbed",
    )
    p_scatter.add_argument(
        "--card",
        metavar="PATH",
        help="the card to read, as `status` names it; develop's baseline if left out",
    )
    p_hydrates = sub.add_parser(
        "hydrates",
        help="a card's unexplained peaks one and two waters from a committed ion, "
        "against the count by chance; read-only and without the lock, names "
        "scrubbed",
    )
    p_hydrates.add_argument(
        "--card",
        metavar="PATH",
        help="the card to read, as `status` names it; develop's baseline if left out",
    )
    p_base_peak = sub.add_parser(
        "base-peak",
        help="what the limits set against the brightest peak let through where a "
        "scan starts above the reagent ion, on a card's peak lists; read-only and "
        "without the lock, names scrubbed",
    )
    p_base_peak.add_argument(
        "--card",
        metavar="PATH",
        help="the card to read, as `status` names it; develop's baseline if left out",
    )
    p_base_peak.add_argument(
        "--more",
        type=Path,
        metavar="FILE",
        help='more sets, from another env: {"env": NAME, "sets": {"A": [SAMPLE, ...]}}',
    )
    args = parser.parse_args(argv)

    # A signal or a starter that goes away ends the command through its
    # cleanup, not at once (``stopping.py``).
    stdout, stderr = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = QuietStream(stdout), QuietStream(stderr)
    STOPPER.install()
    watching = watch_parent()
    try:
        return _main(args)
    except Stopped as stop:
        print(f"bench: stopped ({stop.why}); cleaned up", file=sys.stderr)
        return stop.exit_code
    finally:
        watching.set()
        STOPPER.uninstall()
        sys.stdout, sys.stderr = stdout, stderr


def run_config(args) -> dict | None:
    """``bench run``'s run config, from ``--config`` or ``--config-file``."""
    if args.config_file is not None:
        try:
            text = args.config_file.read_text(encoding="utf-8")
        except OSError as error:
            raise BenchError(f"--config-file cannot be read: {error}") from None
        return bench_run.parse_config(text, "--config-file")
    return bench_run.parse_config(args.config)


def _main(args) -> int:
    try:
        home = Home(args.home or default_home())
        instance = DevInstance(home, env=args.env)
        if args.command in ("inspect", "mass-scatter", "hydrates", "base-peak"):
            # Every session it opens read-only: the server refuses a write.
            instance.read_only = True

        def connect(base: str) -> Api:
            api = HttpApi(base, home)
            api.sign_in(instance.owner_secret())
            api.write_env_file()
            return api

        bench = Bench(home=home, instance=instance, connect=connect)
        if args.command == "status":
            return bench.status()
        if args.command == "inspect":
            return inspect_bench(home, instance)
        if args.command == "mass-scatter":
            return mass_scatter(home, instance, args.card)
        if args.command == "hydrates":
            return hydrates(home, instance, args.card)
        if args.command == "base-peak":
            return base_peak(home, instance, args.card, args.more)
        if args.command == "post":
            runner = bench_run.BenchRun(
                home=home,
                instance=instance,
                connect=connect,
                load_state=lambda: load_state(home, instance.env),
                save_state=lambda state: save_state(home, state),
            )
            poster = bench_post.Poster(gh=bench_post.GhCli(), number=args.pr)
            poster.open()
            return runner.post(args.ref, poster)
        if args.command in ("run", "baseline"):
            runner = bench_run.BenchRun(
                home=home,
                instance=instance,
                connect=seeding_connect(connect, home, instance.env),
                load_state=lambda: load_state(home, instance.env),
                save_state=lambda state: save_state(home, state),
                jobs=getattr(args, "jobs", bench_run.JOBS),
                budget_s=(
                    None
                    if getattr(args, "budget_min", None) is None
                    else args.budget_min * 60
                ),
                run_limit_s=(
                    None
                    if getattr(args, "run_limit_min", None) is None
                    else args.run_limit_min * 60
                ),
                pass_limit_s=(
                    None
                    if getattr(args, "pass_limit_min", None) is None
                    else args.pass_limit_min * 60
                ),
                workers=getattr(args, "workers", bench_run.WORKERS),
            )
            if args.command == "baseline":
                if args.card is None:
                    return runner.baseline()
                with home.lock(wait=args.wait, what="baseline"):
                    return runner.baseline(args.card)
            if args.check and args.fresh:
                raise BenchError(
                    "--check asks whether the head would run; --fresh runs it "
                    "regardless"
                )
            # Before the PR is read: a config that is no JSON object is
            # refused before anything opens, waits or runs.
            config = run_config(args)
            poster = None
            if args.post is not None:
                # Before the lock: a fork is refused before anything waits or runs.
                poster = bench_post.Poster(gh=bench_post.GhCli(), number=args.post)
                poster.open()
            ask = {
                "sets": args.sets,
                "decoys": args.decoys,
                "batch": args.batch,
                "baseline": args.baseline or poster is not None,
                "post": poster,
                "config": config,
            }
            if args.check:
                # No lock: the lookup the reuse makes, stopped before it writes.
                return runner.check(args.ref, **ask)
            if not args.fresh:
                # Before the lock: a head whose engine inputs are carded
                # already gets that card while another run holds the bench.
                code = runner.reuse(args.ref, **ask)
                if code is not None:
                    return code
            with home.lock(
                wait=not args.no_wait,
                hint="without --no-wait a run waits for it",
                what=f"run {args.ref}",
            ):
                return runner.run(args.ref, fresh=args.fresh, **ask)

        def prepare() -> None:
            # The build the bench's data was ingested with, at its head:
            # a bench run leaves no build behind, and moves the database
            # to the head of the ref it ran.
            ref = (load_state(home, instance.env).get("build") or {}).get(
                "ref"
            ) or "develop"
            bench_run.migrate(instance, ref, instance.checkout(ref), log)

        if args.command == "review":
            review = bench_review.Review(
                reviews=home.root / "reviews",
                instance=instance,
                query=instance._query,
                connect=connect,
                load_state=lambda: load_state(home, instance.env),
                write_private=home.write_private,
                prepare=prepare,
                say=log,
            )
            if args.record is None:
                if args.recalibrate:
                    raise BenchError("--recalibrate goes with --record")
                review.sheet(args.sets, top=args.top)
                return 0
            with home.lock(wait=args.wait, what="review --record"):
                return review.record(args.record, recalibrate=args.recalibrate)
        if args.command == "reference":
            runner = bench_reference.Reference(
                peaky=bench_reference.Peaky(
                    home.root / "reference", url=args.peaky_url
                ),
                instance=instance,
                connect=connect,
                env_file=home.env_file,
                load_state=lambda: load_state(home, instance.env),
                save_state=state_writer(home, instance.env, REFERENCE_KEYS),
                jobs=args.jobs,
                prepare=prepare,
            )
            what = f"reference {args.pin}" + (" batch" if args.settings else "")
            with home.lock(wait=args.wait, what=what):
                return runner.run(
                    args.pin,
                    reinstall=args.reinstall,
                    only=args.sets,
                    settings=args.settings,
                )
        with home.lock(wait=args.wait, what="init"):
            return bench.init(
                args.manifest,
                ref=args.ref,
                rebuild=args.rebuild,
                checkout=args.checkout,
                keep_running=args.keep_running,
            )
    except (
        BenchError,
        ManifestError,
        bench_reference.ReferenceError,
        bench_review.ReviewError,
        bench_run.RunError,
        bench_post.PostError,
    ) as error:
        if STOPPER.stopping is not None:
            # An error on the way out of a stop: the stop is what ended it.
            print(f"bench: {error}", file=sys.stderr)
            return STOPPER.stopping.exit_code
        print(f"bench: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
