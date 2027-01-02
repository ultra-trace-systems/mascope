"""The bench's reference: peaky at a tagged release, published into the instance.

    bench.py reference --pin vX.Y.Z [--reinstall] [--jobs N] [--set NAME ...] [--wait]

Decision 29 of the assignment quality plan reads the reference engine at a
tagged release, never at a main commit or at a pre-release that decision does
not name (``NAMED_PRERELEASES``). ``bench reference --pin`` makes that a
command:

1. It clones peaky into the bench's home (once) and fetches its tags. It
   exports the tag's tree and installs it with ``uv tool install --python
   3.12`` into a tool environment of its own under the bench's home
   (``UV_TOOL_DIR`` and ``UV_TOOL_BIN_DIR`` point there), so nothing else on
   the box sees that peaky. The tag's own ``uv.lock``, exported, is the
   install's constraints, so a pin means the dependencies the release was cut
   with; a tag without a lock is refused. A pin installed before is reused
   unless ``--reinstall`` asks to install it again, which reproduces the same
   environment.
2. It asks the installed peaky for its version string, the version of the
   ``mascope-tools`` library it scores with, and which of the sets' profiles
   it knows.
3. For every sample of every set it runs ``peaky assign`` with the set's
   profile and window against the bench instance, then ``peaky publish``
   with the engine badge ``peaky`` and that version string. Peaky's batch
   command picks its own samples, so the bench runs each sample alone, as
   the gate did. A per-sample publish carries every role and peaky's own
   tier on each row, not only its Assigned rows.

A published sample is cached by (pin, set, sample, library version), and
by the profile and window it ran with: a second call at the same pin
publishes nothing and starts nothing; a set whose profile or window the
manifest changed runs again; a new pin, another ``mascope-tools``, or another
lock (an install made before pins were locked has none) publishes every set
again and lists the sets whose reference changed, for the boundary review of each peaky release (step 5.1). A set whose profile the pinned peaky does not know
is reported, not skipped silently.

``bench reference --pin vX.Y.Z --settings FILE`` runs the reference as its
owner runs it instead (MAS-1630): peaky's batch entry point, ``peaky
batch``, once for each batch a set's samples sit in (each must hold the
set's samples alone), with the switches, level options and environment a
settings file names (:class:`Settings`) and the name universe it pins
installed in peaky's data home. Peaky derives levels
only in a batch's merge step, so this is the mode whose rows carry them.
The merged rows are published per sample (:func:`project`): each lands on
the sample's own peak it was merged from, with the merged formula, tier and
level, and a sample the batch did not assign gets no run. The settings
file's digest, the universe's version and its lock's digest are part of the
reference's key, as the lock is: another file or another universe is
another reference. The per-sample mode stays, a regression guard on
formula, role and tier.

This module holds the tool and the plan; ``bench.py`` gives it the instance,
the state and the lock.
"""

from __future__ import annotations

import csv
import datetime
import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import tarfile
import threading
import tomllib
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable


PEAKY_URL = "https://github.com/ultra-trace-systems/peaky.git"
PYTHON = "3.12"
ENGINE = "peaky"

#: A release tag. A pre-release (``v0.10.0b1``) or a branch is not a pin.
PIN = re.compile(r"^v\d+\.\d+\.\d+$")

#: The pre-releases decision 29 accepts as a pin, each by its whole tag, never
#: by a pattern. v0.11.0b1 is the state peaky was handed over at: its owner
#: publishes it as the latest release, and it is tagged with its ``uv.lock``.
NAMED_PRERELEASES = frozenset({"v0.11.0b1"})

#: The ledger columns that say what the reference concluded about a peak; a
#: sample's reference "changed" between two pins when these differ.
DIGEST_COLUMNS = ("peak_id", "role", "neutral_formula", "adduct", "tier")
#: The same, in the batch mode, whose rows carry a level too.
BATCH_DIGEST_COLUMNS = (*DIGEST_COLUMNS, "evidence_level")

#: The two ways the reference is run: ``peaky assign`` per sample, or
#: ``peaky batch`` per set with a settings file.
SAMPLE = "sample"
BATCH = "batch"

#: A settings file's schema (:func:`load_settings`).
SETTINGS_SCHEMA = "mascope-bench-reference-settings/1"

#: The switches of ``peaky batch`` the bench sets itself: which batch, which
#: profile, which universe, where the run is written and how it runs. A
#: settings file that names one is refused rather than overridden.
BENCH_SWITCHES = frozenset(
    {
        "--batch",
        "--dataset",
        "--reagent",
        "--universe",
        "--out-dir",
        "--jobs",
        "--progress",
        "--no-progress",
        "--no-report",
    }
)

#: The columns of a merged row that :func:`project` does not copy onto the
#: sample's row: what was measured on the sample's own peak stays the
#: sample's.
MEASURED = frozenset({"mz", "sample_item_id", "peak_id", "height", "area"})

#: The columns a merged row shares by name with a sample's row but fills with
#: something else, which :func:`project` does not copy either. A sample's
#: ``alternatives`` is peaky's JSON list of the runner-up readings, which
#: ``peaky publish`` reads; the merged row's is the vote's free-text tally,
#: which publish cannot read. A row keeps its own list; a re-voted row has
#: none (:data:`READING`).
OWN_FORMAT = frozenset({"alternatives"})

#: The columns of a sample's row that say which reading owns it, cleared with
#: the merged columns on a row :func:`project` writes as unexplained.
OWNERSHIP = frozenset(
    {
        "ion_formula",
        "parent_peak_id",
        "parent_neutral_formula",
        "parent_adduct",
        "iso_label",
        "iso_match_score",
    }
)

#: The columns of a sample's row that describe the sample's own reading of its
#: peak, and that a merged row does not carry: cleared on a row the merge
#: gives another reading, and on a row it leaves unexplained. They are what
#: peaky itself resets when it clears or displaces a reading
#: (``ledger._ASSIGNMENT_FIELDS``, ``tier_calibration``), the scores and
#: errors it measured for that reading, and its commentary. ``ppm_error`` is
#: among them: on a re-voted row :func:`project` computes it again for the
#: merged ion.
READING = frozenset(
    {
        "ion_score",
        "ion_score_massfree",
        "compound_score",
        "eff_score",
        "eff_margin",
        "tied",
        "ppm_error",
        "ppm_error_cal",
        "dbe",
        "confidence",
        "pass_no",
        "method",
        "tier",
        "tier_reason",
        "tier_calibration",
        "candidate_density",
        "anchor_peak_id",
        "series_unit",
        "alternatives",
        "isotopologues",
        "commentary",
    }
)

#: The flags peaky resets with a reading (``ledger.reset_flags``), to the
#: values it resets them to.
READING_FLAGS = {
    "below_assignability": "False",
    "tentative_lead": "False",
    "lead_by": "",
}

#: The columns of a sample's row that hold the server's target match of the
#: peak (peaky's ``MATCH_COLS``), besides every ``target_*`` one. Publish
#: reads a row's target from them, so they stay on a re-voted row only when
#: the target's ion is the merged one.
TARGET_MATCH = frozenset(
    {
        "match_score_isotope",
        "relative_abundance",
        "match_score_ion",
        "match_score_compound",
        "ionization_mechanism",
    }
)

#: How far a merged row may sit from the sample's peak it was merged from
#: when neither its reading nor its ion names that peak, when the run's
#: summary records no tolerance of its own (``tol_ppm``).
PROJECT_TOLERANCE_PPM = 6.0

#: The installed peaky's answers: its version string as ``publish`` stamps
#: it, the ``mascope-tools`` it scores with, and each profile name resolved
#: through its own registry (``None`` when it has no such profile).
PROBE = """
import json, sys
from importlib import metadata
from peaky.assignment import assign
from peaky.chem import profiles
from peaky.io import publish

known = {}
for name in sys.argv[1:]:
    try:
        known[name] = profiles.resolve(name).name
    except (KeyError, ValueError):
        known[name] = None
print(json.dumps({
    "version": publish.engine_version({"module_versions": assign.module_versions()}),
    "library": metadata.version("mascope-tools"),
    "profiles": known,
}))
"""

_PUBLISHED = re.compile(r"published run (\S+) \((\d+) rows, (\w+)\)")


class ReferenceError(RuntimeError):
    """A step of ``bench reference`` that cannot go on; the message says why."""


def log(message: str) -> None:
    print(f"{datetime.datetime.now():%H:%M:%S} {message}", flush=True)


def now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def check_pin(pin: str) -> str:
    if not PIN.match(pin) and pin not in NAMED_PRERELEASES:
        named = ", ".join(sorted(NAMED_PRERELEASES))
        raise ReferenceError(
            f"{pin!r} is not a release tag (vX.Y.Z): the reference is read at a "
            f"tagged release, never a branch or a pre-release other than {named}"
        )
    return pin


def read_env_file(path: Path) -> dict[str, str]:
    """``KEY=VALUE`` lines, as ``bench.env`` holds them."""
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            out[key.strip()] = value.strip()
    return out


def ledger_digest(ledger: Path, wanted: tuple[str, ...] = DIGEST_COLUMNS) -> str:
    """A digest of what a ledger concluded, peak by peak, in no particular order."""
    with open(ledger, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        columns = [c for c in wanted if c in (reader.fieldnames or [])]
        rows = sorted(json.dumps([row[c] for c in columns]) for row in reader)
    return hashlib.sha256(
        json.dumps({"columns": columns, "rows": rows}).encode()
    ).hexdigest()


def import_id(block: str, job: "Job", digest: str) -> str:
    """The import's idempotency key: the same ledger resumes, another starts anew.

    The server returns the run it already made for a key it has seen, so a
    publish that broke off resumes under the same one; a sample assigned
    again (another digest, profile or window) gets a fresh run. ``block``
    is the reference block's own id, which fixes its pin and library: a
    later block, even one back at an earlier pin, never replays an old
    block's run.
    """
    window = json.dumps(job.window, sort_keys=True)
    text = f"{block}|{job.set_name}|{job.sample}|{job.profile}|{window}|{digest}"
    return "bench-" + hashlib.sha256(text.encode()).hexdigest()[:40]


# ----------------------------------------------------------------- settings


@dataclass(frozen=True)
class Settings:
    """How the reference's owner ran ``peaky batch``: a settings file.

    The file is JSON and stays in the bench's private manifest folder: a
    run's switches can name a site. It holds:

    - ``schema``: :data:`SETTINGS_SCHEMA`;
    - ``name``: what the settings are, for the log;
    - ``universe``: the name universe's version, or ``{"version",
      "sha256"}`` to also pin its lock's digest;
    - ``args``: the switches every set runs with (level options, episodes,
      the isotope switches), as one list of words;
    - ``classes``: more switches per instrument class (``orbitrap``,
      ``tof``), after ``args``;
    - ``sets``: more switches per set, after its class's;
    - ``env``: ``PEAKY_*`` variables to set. The caller's own are dropped,
      so there is none to clear.

    Any other key (``about``) is a note, and read by nobody.

    A later switch wins, as on peaky's command line. The switches the bench
    sets itself (:data:`BENCH_SWITCHES`) are refused.

    :ivar sha256: The file's digest: the reference's key and the card name
        it.
    """

    name: str
    sha256: str
    universe: str
    universe_sha256: str | None
    args: tuple[str, ...] = ()
    classes: dict[str, tuple[str, ...]] = field(default_factory=dict)
    sets: dict[str, tuple[str, ...]] = field(default_factory=dict)
    env: dict[str, str] = field(default_factory=dict)

    def argv(self, set_name: str, instrument_class: str | None) -> list[str]:
        """The set's switches: every set's, its class's, then its own."""
        return [
            *self.args,
            *self.classes.get(instrument_class or "", ()),
            *self.sets.get(set_name, ()),
        ]


def _words(value, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(w, str) for w in value):
        raise ReferenceError(f"settings: {where} is not a list of words")
    named = sorted(
        {w.split("=", 1)[0] for w in value if w.split("=", 1)[0] in BENCH_SWITCHES}
    )
    if named:
        raise ReferenceError(
            f"settings: {where} names {', '.join(named)}, which the bench sets itself"
        )
    return tuple(value)


def _peaky_variables(names, where: str) -> None:
    other = sorted(n for n in names if not n.startswith("PEAKY_"))
    if other:
        raise ReferenceError(
            f"settings: {where} names {', '.join(other)}: only PEAKY_* variables"
        )


def load_settings(path: Path) -> Settings:
    """A settings file, checked; its digest is of its bytes as they are."""
    try:
        raw = path.read_bytes()
        data = json.loads(raw)
    except (OSError, ValueError) as error:
        raise ReferenceError(f"cannot read the settings file {path}: {error}") from None
    if not isinstance(data, dict) or data.get("schema") != SETTINGS_SCHEMA:
        raise ReferenceError(
            f"settings: {path} is not a settings file of schema {SETTINGS_SCHEMA}"
        )
    universe = data.get("universe")
    if isinstance(universe, str):
        universe = {"version": universe}
    if not isinstance(universe, dict) or not isinstance(universe.get("version"), str):
        raise ReferenceError(
            "settings: no universe: the batch reference reads its levels against "
            "a pinned name universe"
        )
    classes = data.get("classes") or {}
    sets = data.get("sets") or {}
    env = data.get("env") or {}
    if not isinstance(classes, dict) or not isinstance(sets, dict):
        raise ReferenceError("settings: classes and sets map a name to its words")
    if not isinstance(env, dict) or not all(isinstance(v, str) for v in env.values()):
        raise ReferenceError("settings: env maps a variable to its value as text")
    _peaky_variables(env, "env")
    return Settings(
        name=str(data.get("name") or path.name),
        sha256=hashlib.sha256(raw).hexdigest(),
        universe=universe["version"],
        universe_sha256=universe.get("sha256"),
        args=_words(data.get("args") or [], "args"),
        classes={k: _words(v, f"classes.{k}") for k, v in classes.items()},
        sets={k: _words(v, f"sets.{k}") for k, v in sets.items()},
        env=dict(env),
    )


# --------------------------------------------------------------- projection


def _read_csv(path: Path) -> tuple[list[str], list[dict]]:
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        return list(reader.fieldnames or []), list(reader)


def _ppm(a: str, b: str) -> float:
    try:
        x, y = float(a), float(b)
    except ValueError:
        return float("inf")
    return abs(x - y) / y * 1e6 if y else float("inf")


def _ion_mass(row: dict) -> float | None:
    """The m/z of a row's ion as peaky computed it, read back from its error.

    Peaky writes ``ppm_error`` as ``(mz - m(ion)) / m(ion) * 1e6``, so the
    row's own m/z and error give ``m(ion)`` with peaky's masses, to within
    a rounding of the error's last digit.
    """
    try:
        mz, error = float(row.get("mz", "")), float(row.get("ppm_error", ""))
    except ValueError:
        return None
    if not (math.isfinite(mz) and math.isfinite(error)):
        return None
    return mz / (1 + error * 1e-6)


def _ppm_error(mz: str, mass: float | None) -> str:
    """A peak's m/z error against an ion of m/z ``mass``, as peaky writes it;
    blank without the ion's mass."""
    try:
        value = float(mz)
    except ValueError:
        return ""
    if mass is None or not math.isfinite(value):
        return ""
    return repr((value - mass) / mass * 1e6)


def _forget_reading(row: dict, columns: list[str], *, keep_target: bool) -> None:
    """Clear what a row says about its sample's own reading (:data:`READING`,
    :data:`READING_FLAGS`), and its target match unless ``keep_target``."""
    for column in columns:
        if column in READING:
            row[column] = ""
        elif column in READING_FLAGS:
            row[column] = READING_FLAGS[column]
        elif not keep_target and (
            column in TARGET_MATCH or column.startswith("target_")
        ):
            row[column] = ""


def project(run_dir: Path, out_dir: Path) -> dict:
    """A batch run's merged rows, per sample: one ledger per sample it assigned.

    Peaky's batch writes a ledger per sample it assigned (``per_file/``) and
    one merged ledger, whose rows carry the batch's formula, tier and level
    and name the samples they were merged from (``srcs``). The merge can
    vote another reading of a peak than a sample's own, so each merged row is
    placed, in every sample it names, on that sample's monoisotopic (M0) row
    of the same reading; else of the same ion, as any per-sample ledger of
    the run writes it; else on its nearest M0 row within the run's merge
    tolerance. The placed row takes every column of the merged row the
    sample's ledger has, but what was measured on the sample's own peak
    (:data:`MEASURED`) and the columns the merge fills with something else
    (:data:`OWN_FORMAT`). When the merged reading is not the sample's own,
    the row first forgets what the sample said of its own reading
    (:data:`READING`): its m/z error is computed again for the merged ion,
    with peaky's mass of that ion, and blank when no ledger of the run has
    that ion; its target match stays only when the target is that ion. Its
    isotopologue rows follow, as peaky's own ledger keeps them: renamed for
    the merged reading when its ion is the sample's own (a same-ion relabel,
    ``restamp_children``), else written as unexplained (``clear_assignment``),
    since their fit was scored for another ion. An M0 row no merged row is
    placed on is a reading the batch did not keep: it is written as
    unexplained, with its isotopologue rows, and forgets its reading and its
    target match.

    :return: ``{"samples": {sample: ledger path}, "merged", "placed",
        "unplaced", "dropped", "tolerance_ppm"}``, counted over rows and
        placings.
    """
    merged_path = run_dir / "merged_ledger.csv"
    if not merged_path.is_file():
        raise ReferenceError(f"the batch run wrote no merged ledger in {run_dir.name}")
    merged_columns, merged = _read_csv(merged_path)
    tolerance = PROJECT_TOLERANCE_PPM
    summary_path = run_dir / "batch_summary.json"
    if summary_path.is_file():
        recorded = json.loads(summary_path.read_text(encoding="utf-8")).get("tol_ppm")
        if isinstance(recorded, (int, float)) and recorded > 0:
            tolerance = float(recorded)
    ledgers: dict[str, tuple[list[str], list[dict]]] = {}
    for path in sorted((run_dir / "per_file").glob("*_ledger.csv")):
        ledgers[path.name[: -len("_ledger.csv")]] = _read_csv(path)
    ions: dict[tuple[str, str], str] = {}
    masses: dict[str, float] = {}
    for _, rows in ledgers.values():
        for row in rows:
            if row.get("role") == "M0" and row.get("ion_formula"):
                ions.setdefault(
                    (row.get("neutral_formula", ""), row.get("adduct", "")),
                    row["ion_formula"],
                )
                mass = _ion_mass(row)
                if mass is not None:
                    masses.setdefault(row["ion_formula"], mass)
    placed: dict[str, dict[str, dict]] = {s: {} for s in ledgers}
    counts = {"merged": len(merged), "placed": 0, "unplaced": 0}
    for one in merged:
        reading = (one.get("neutral_formula", ""), one.get("adduct", ""))
        if not reading[0]:
            continue
        ion = ions.get(reading)
        for sample in [s for s in (one.get("srcs") or "").split(",") if s]:
            if sample not in ledgers:
                counts["unplaced"] += 1
                continue
            free = [
                r
                for r in ledgers[sample][1]
                if r.get("role") == "M0" and r.get("peak_id") not in placed[sample]
            ]
            hit = next(
                (
                    r
                    for r in free
                    if (r.get("neutral_formula", ""), r.get("adduct", "")) == reading
                ),
                None,
            )
            if hit is None and ion:
                hit = next((r for r in free if r.get("ion_formula") == ion), None)
            if hit is None:
                near = sorted(
                    (
                        r
                        for r in free
                        if _ppm(r.get("mz", ""), one.get("mz", "")) <= tolerance
                    ),
                    key=lambda r: _ppm(r.get("mz", ""), one.get("mz", "")),
                )
                hit = near[0] if near else None
            if hit is None:
                counts["unplaced"] += 1
                continue
            placed[sample][hit["peak_id"]] = one
            counts["placed"] += 1
    # What a row concludes about its peak: what the merge writes, and who
    # owns an isotopologue row.
    conclusions = (set(merged_columns) - MEASURED) | OWNERSHIP
    out_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, str] = {}
    dropped = 0
    for sample, (columns, rows) in ledgers.items():
        on = placed[sample]
        gone = {
            r["peak_id"]
            for r in rows
            if r.get("role") == "M0" and r["peak_id"] not in on
        }
        dropped += len(gone)
        # The M0 rows the merge gave another reading, read before any row is
        # written: an isotopologue row can come before its owner's. Their
        # isotopologue rows are renamed when the ion is the sample's own,
        # and sent back to unexplained with those of a dropped row when not.
        relabelled: dict[str, tuple[str, str]] = {}
        orphaning = set(gone)
        for row in rows:
            one = on.get(row.get("peak_id"))
            if one is None:
                continue
            reading = (one.get("neutral_formula", ""), one.get("adduct", ""))
            if (row.get("neutral_formula", ""), row.get("adduct", "")) == reading:
                continue
            if row.get("ion_formula") and row.get("ion_formula") == ions.get(reading):
                relabelled[row["peak_id"]] = reading
            else:
                orphaning.add(row["peak_id"])
        for row in rows:
            one = on.get(row.get("peak_id"))
            if one is not None:
                reading = (one.get("neutral_formula", ""), one.get("adduct", ""))
                ion = ions.get(reading) or ""
                own = (row.get("neutral_formula", ""), row.get("adduct", ""))
                if own != reading:
                    # The merge gave this peak another reading than the
                    # sample's own: what the sample measured for its own
                    # reading no longer describes the row.
                    _forget_reading(
                        row, columns, keep_target=row.get("target_ion_formula") == ion
                    )
                for column in columns:
                    if column in one and column not in MEASURED | OWN_FORMAT:
                        row[column] = one[column]
                if "ion_formula" in columns:
                    row["ion_formula"] = ion
                if own != reading and "ppm_error" in columns:
                    row["ppm_error"] = _ppm_error(row.get("mz", ""), masses.get(ion))
            elif row.get("parent_peak_id") in relabelled:
                parent = relabelled[row["parent_peak_id"]]
                for column, value in zip(
                    ("parent_neutral_formula", "parent_adduct"), parent
                ):
                    if column in columns:
                        row[column] = value
            elif row.get("peak_id") in gone or row.get("parent_peak_id") in orphaning:
                _forget_reading(row, columns, keep_target=False)
                for column in columns:
                    if column in conclusions:
                        row[column] = ""
                row["role"] = "unexplained"
        path = out_dir / f"{sample}_ledger.csv"
        with open(path, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        written[sample] = str(path)
    return {
        "samples": written,
        **counts,
        "dropped": dropped,
        "tolerance_ppm": tolerance,
    }


# --------------------------------------------------------------------- tool


@dataclass
class Peaky:
    """peaky, cloned and installed at a tag under ``root`` (``<bench home>/reference``)."""

    root: Path
    url: str = PEAKY_URL
    python: str = PYTHON

    @property
    def clone(self) -> Path:
        return self.root / "peaky"

    @property
    def tools(self) -> Path:
        return self.root / "tools"

    @property
    def bin(self) -> Path:
        return self.root / "bin"

    @property
    def runs(self) -> Path:
        return self.root / "runs"

    @property
    def installed(self) -> Path:
        return self.root / "installed.json"

    @property
    def executable(self) -> Path:
        return self.bin / "peaky"

    def src(self, pin: str) -> Path:
        return self.root / "src" / pin

    def _git(self, *args: str) -> subprocess.CompletedProcess:
        out = subprocess.run(
            ["git", "-C", str(self.clone), *args],
            capture_output=True,
            check=False,
        )
        if out.returncode != 0:
            raise ReferenceError(
                f"git {' '.join(args)} failed: {out.stderr.decode(errors='replace').strip()[-400:]}"
            )
        return out

    def tag_commit(self, pin: str) -> str:
        """The commit a release tag names, from a clone fetched just now."""
        self.root.mkdir(parents=True, exist_ok=True)
        if not (self.clone / ".git").exists():
            log(f"cloning peaky from {self.url}")
            out = subprocess.run(
                ["git", "clone", "-q", self.url, str(self.clone)],
                capture_output=True,
                text=True,
                check=False,
            )
            if out.returncode != 0:
                raise ReferenceError(
                    f"cannot clone peaky from {self.url}: {out.stderr.strip()[-400:]}"
                )
        self._git("fetch", "-q", "--tags", "--force", "origin")
        out = subprocess.run(
            [
                "git",
                "-C",
                str(self.clone),
                "rev-parse",
                "--verify",
                "-q",
                f"refs/tags/{pin}^{{commit}}",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if out.returncode != 0:
            raise ReferenceError(f"peaky has no tag {pin}")
        return out.stdout.strip()

    def record(self) -> dict | None:
        if not self.installed.exists():
            return None
        return json.loads(self.installed.read_text(encoding="utf-8"))

    def tool_python(self, dist: str) -> Path:
        return self.tools / dist / "bin" / "python"

    def constraints(self, pin: str) -> Path:
        return self.root / "src" / f"{pin}.constraints.txt"

    def install(self, pin: str, commit: str, reinstall: bool = False) -> dict:
        """Install peaky at ``pin`` into the bench's tool environment, once.

        The tag's tree is exported (not checked out: the clone stays as it is)
        and installed from there, with the tag's own ``uv.lock`` exported as
        constraints: every dependency at the version the release was cut and
        tested with, not the newest in peaky's ranges (decision 29). A tag
        with no lock is refused; nothing falls back to resolving afresh. An
        install of the same pin and commit, recorded as locked, is reused
        unless ``reinstall`` asks to install it again, which reproduces the
        same environment. One recorded without the mark (made before installs
        were locked) is installed again.
        """
        record = self.record()
        if (
            not reinstall
            and record
            and record.get("pin") == pin
            and record.get("commit") == commit
            and record.get("locked") is True
            and self.executable.exists()
            and self.tool_python(record["dist"]).exists()
        ):
            return record
        src = self.src(pin)
        shutil.rmtree(src, ignore_errors=True)
        src.mkdir(parents=True)
        tree = self._git("archive", "--format=tar", commit).stdout
        with tarfile.open(fileobj=io.BytesIO(tree)) as tar:
            tar.extractall(src, filter="data")
        project = tomllib.loads((src / "pyproject.toml").read_text(encoding="utf-8"))
        dist = project["project"]["name"]
        lock = src / "uv.lock"
        if not lock.is_file():
            raise ReferenceError(
                f"peaky {pin} has no uv.lock in its tree: a pin installs the "
                f"tag's locked dependencies, and this tag names none"
            )
        constraints = self.constraints(pin)
        constraints.write_text(self._export(pin, src), encoding="utf-8")
        env = {
            **os.environ,
            "UV_TOOL_DIR": str(self.tools),
            "UV_TOOL_BIN_DIR": str(self.bin),
        }
        # A tool installed under the same name from another source is
        # replaced, not upgraded in place.
        subprocess.run(
            ["uv", "tool", "uninstall", dist], env=env, capture_output=True, check=False
        )
        log(f"installing peaky {pin} ({commit[:9]}) into {self.tools}, locked")
        command = ["uv", "tool", "install", "--python", self.python]
        if reinstall:
            command.append("--refresh")
        command += ["--constraints", str(constraints)]
        out = subprocess.run(
            [*command, str(src)], env=env, capture_output=True, text=True, check=False
        )
        if out.returncode != 0 or not self.executable.exists():
            raise ReferenceError(
                f"uv tool install of peaky {pin} failed: "
                f"{(out.stdout + out.stderr).strip()[-600:]}"
            )
        record = {
            "pin": pin,
            "commit": commit,
            "dist": dist,
            "locked": True,
            "lock": hashlib.sha256(lock.read_bytes()).hexdigest(),
            "at": now(),
        }
        self.installed.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
        return record

    def _export(self, pin: str, src: Path) -> str:
        """The tag's lock as a constraints file: every package at its locked version.

        Without the hashes (a constraint pins a version, and the build of
        peaky itself has none to match) and without the project and its
        workspace members, which are installed from the tree, not constrained.
        """
        out = subprocess.run(
            [
                "uv",
                "export",
                "--project",
                str(src),
                "--frozen",
                "--no-dev",
                "--no-hashes",
                "--no-emit-workspace",
                "--no-header",
                "--no-annotate",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if out.returncode != 0 or not out.stdout.strip():
            raise ReferenceError(
                f"uv export of peaky {pin}'s uv.lock failed: "
                f"{(out.stdout + out.stderr).strip()[-600:]}"
            )
        return out.stdout

    def probe(self, record: dict, profiles: list[str]) -> dict:
        """The installed peaky's version string, library version and profiles."""
        out = subprocess.run(
            [str(self.tool_python(record["dist"])), "-c", PROBE, *profiles],
            env=self.env({}),
            capture_output=True,
            text=True,
            check=False,
        )
        if out.returncode != 0:
            raise ReferenceError(
                f"the installed peaky did not answer: {out.stderr.strip()[-600:]}"
            )
        return json.loads(out.stdout.strip().splitlines()[-1])

    def env(
        self, creds: dict[str, str], settings: Settings | None = None
    ) -> dict[str, str]:
        """A process environment that reaches the bench and nothing else.

        The caller's own Mascope variables are dropped: peaky reads them
        before its ``--env`` file, so a sourced testbed env would send the
        reference to the testbed. ``HOME`` is the bench's, so peaky's peak
        cache, its ``~/.mascope/.env`` fallback and its name universes are
        the bench's too. With settings, the caller's ``PEAKY_*`` variables
        are dropped as well and the settings' own set: a batch reference
        runs on the file's switches and no others.
        """
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith("MASCOPE_")
            and not (settings is not None and k.startswith("PEAKY_"))
        }
        home = self.root / "home"
        home.mkdir(parents=True, exist_ok=True)
        env.update(
            {
                "HOME": str(home),
                "MPLBACKEND": "Agg",
                "PEAKY_PROGRESS": "0",
                "PYTHONUTF8": "1",
            }
        )
        for key in ("MASCOPE_URL", "MASCOPE_ACCESS_TOKEN"):
            if key in creds:
                env[key] = creds[key]
        if settings is not None:
            env.update(settings.env)
        return env

    def universe(self, settings: Settings) -> dict:
        """The name universe the settings pin, as installed in peaky's data
        home: its version and its lock's digest.

        Peaky reads ``$PEAKY_UNIVERSE_DIR``, else
        ``~/.local/share/peaky/universe``, under the bench's ``HOME``. A
        universe not installed there is refused, not run without: a run
        that recorded one stops at its level step, and a fresh one evaluates
        no 3c. So is one whose lock is not the digest the settings pin.
        """
        env = self.env({}, settings)
        root = Path(
            env.get("PEAKY_UNIVERSE_DIR")
            or Path(env["HOME"]) / ".local" / "share" / "peaky" / "universe"
        )
        lock = root / settings.universe / "lock.json"
        if not lock.is_file():
            raise ReferenceError(
                f"the name universe {settings.universe} is not installed in "
                f"peaky's data home ({root}): `peaky universe install <dir>` "
                f"with HOME={env['HOME']}"
            )
        digest = hashlib.sha256(lock.read_bytes()).hexdigest()
        if settings.universe_sha256 and digest != settings.universe_sha256:
            raise ReferenceError(
                f"the name universe {settings.universe} installed has lock "
                f"{digest[:12]}, not the settings' {settings.universe_sha256[:12]}"
            )
        return {"version": settings.universe, "lock": digest}

    def _peaky(
        self,
        args: list[str],
        creds: dict,
        logfile: Path,
        settings: Settings | None = None,
    ) -> subprocess.CompletedProcess:
        with open(logfile, "a", encoding="utf-8") as out:
            out.write(f"$ peaky {' '.join(args)}\n")
            out.flush()
            proc = subprocess.run(
                [str(self.executable), *args],
                cwd=logfile.parent,
                env=self.env(creds, settings),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True,
                check=False,
            )
            out.write(proc.stdout or "")
        return proc

    def assign(
        self,
        creds: dict,
        sample: str,
        workspace: str,
        profile: str,
        window: dict | None,
        out_dir: Path,
    ) -> Path:
        """``peaky assign`` on one sample; the ledger it wrote."""
        args = [
            "--workspace",
            workspace,
            "assign",
            "--sample-id",
            sample,
            "--reagent",
            profile,
            "--no-cache",
            "--output-dir",
            str(out_dir),
        ]
        if window:
            args += [
                "--ppm",
                f"{window['trust']:g}",
                "--search-ppm",
                f"{window['search']:g}",
            ]
        proc = self._peaky(args, creds, out_dir / "peaky.log")
        ledgers = sorted(out_dir.glob(f"{sample}_*_ledger.csv"))
        if proc.returncode != 0 or len(ledgers) != 1:
            raise ReferenceError(
                f"peaky assign exited {proc.returncode} with {len(ledgers)} ledger(s): "
                f"{_tail(proc.stdout)}"
            )
        return ledgers[0]

    def batch(
        self,
        creds: dict,
        batch_id: str,
        dataset: str | None,
        workspace: str,
        profile: str,
        settings: Settings,
        argv: list[str],
        jobs: int,
        out_dir: Path,
    ) -> Path:
        """``peaky batch`` on one batch of a dataset with the settings; the run
        folder it wrote."""
        args = [
            "--workspace",
            workspace,
            "batch",
            "--batch",
            batch_id,
            *(["--dataset", dataset] if dataset else []),
            "--reagent",
            profile,
            "--universe",
            settings.universe,
            "--out-dir",
            str(out_dir),
            "--jobs",
            str(max(1, jobs)),
            "--no-progress",
            "--no-report",
            *argv,
        ]
        proc = self._peaky(args, creds, out_dir / "peaky.log", settings)
        runs = sorted(p.parent for p in out_dir.glob("*/merged_ledger.csv"))
        if proc.returncode != 0 or len(runs) != 1:
            raise ReferenceError(
                f"peaky batch exited {proc.returncode} with {len(runs)} run folder(s): "
                f"{_tail(proc.stdout)}"
            )
        return runs[0]

    def publish(
        self,
        creds: dict,
        ledger: Path,
        sample: str,
        workspace: str,
        version: str,
        key: str,
        manifest: Path | None = None,
    ) -> dict:
        """``peaky publish`` of one ledger; the run it made.

        ``manifest`` is the run's record published as the run's config: a
        batch run's, for a sample's ledger the batch wrote.
        """
        args = [
            "--workspace",
            workspace,
            "publish",
            str(ledger),
            "--sample-id",
            sample,
            "--engine-version",
            version,
            "--import-id",
            key,
        ]
        if manifest is not None:
            args += ["--manifest", str(manifest)]
        proc = self._peaky(args, creds, ledger.parent / "peaky.log")
        found = _PUBLISHED.search(proc.stdout or "")
        if proc.returncode != 0 or found is None:
            raise ReferenceError(
                f"peaky publish exited {proc.returncode}: {_tail(proc.stdout)}"
            )
        return {
            "run_id": found.group(1),
            "rows": int(found.group(2)),
            "status": found.group(3),
        }


def _lock_text(lock: str | None) -> str:
    return f"lock {lock[:12]}" if lock else "not locked"


def _key_text(mode: str, key: dict, lock: str | None) -> str:
    """A reference's key in words, for the log."""
    text = f"{key['pin']} (mascope-tools {key.get('library')}, {_lock_text(lock)}"
    if mode == BATCH:
        universe = key.get("universe") or {}
        text += (
            f"; batch, settings {str(key.get('settings'))[:12]}, universe "
            f"{universe.get('version')} lock {str(universe.get('lock'))[:12]}"
        )
    return text + ")"


def _block_text(reference: dict) -> str:
    return _key_text(mode_of(reference), key_of(reference), reference.get("lock"))


def _tail(text: str | None, n: int = 400) -> str:
    return " ".join((text or "").split())[-n:]


# --------------------------------------------------------------------- plan


@dataclass
class Job:
    set_name: str
    sample: str
    profile: str
    window: dict | None


@dataclass
class BatchJob:
    """One set's batch run: the set, its samples and its switches."""

    set_name: str
    samples: list[str]
    profile: str
    instrument_class: str | None
    argv: list[str]


@dataclass
class ReferencePlan:
    """What a ``bench reference`` call has to run, and what it reports."""

    jobs: list[Job] = field(default_factory=list)
    batches: list[BatchJob] = field(default_factory=list)
    cached: int = 0
    stale: int = 0
    unrunnable: dict[str, str] = field(default_factory=dict)
    not_ready: list[str] = field(default_factory=list)
    #: The truth sets a per-sample call leaves to the batch mode.
    truth: list[str] = field(default_factory=list)


def mode_of(reference: dict | None) -> str:
    """A block's mode; a block made before the batch mode is per sample."""
    return (reference or {}).get("mode") or SAMPLE


def new_reference(
    record: dict,
    probe: dict,
    previous: dict | None,
    settings: Settings | None = None,
    universe: dict | None = None,
) -> dict:
    """The state's reference block for an install not published before.

    A new block starts for another pin, another library, another lock, or an
    install with no lock on record (made before pins were locked); and for
    another mode, settings file or universe. Each mode compares with the last
    block of its own (``history``), so a batch block between two per-sample
    ones leaves the guard's comparison as it was.
    """
    mode = BATCH if settings is not None else SAMPLE
    history = dict((previous or {}).get("history") or {})
    if previous:
        history[mode_of(previous)] = _summary(previous)
    return {
        "block": uuid.uuid4().hex,
        "mode": mode,
        "pin": record["pin"],
        "commit": record["commit"],
        "version": probe["version"],
        "library": probe["library"],
        "lock": record.get("lock"),
        "settings": (
            {"name": settings.name, "sha256": settings.sha256} if settings else None
        ),
        "universe": universe,
        "runs": {},
        "sets": {},
        "unrunnable": {},
        "changed": None,
        "history": history,
        "previous": history.get(mode),
    }


def _summary(reference: dict) -> dict:
    """What a later pin compares against: the pin and each sample's digest."""
    return {
        "mode": mode_of(reference),
        "settings": (reference.get("settings") or {}).get("sha256"),
        "pin": reference["pin"],
        "version": reference.get("version"),
        "library": reference.get("library"),
        "digests": {
            set_name: {
                sample: entry["digest"]
                for sample, entry in runs.items()
                if entry.get("run_id") and entry.get("digest")
            }
            for set_name, runs in reference.get("runs", {}).items()
        },
    }


def key_of(reference: dict) -> dict:
    """What a block's runs are cached by, beside its lock: the pin, the
    library, and in the batch mode the settings' and the universe's digests."""
    key = {"pin": reference["pin"], "library": reference["library"]}
    if mode_of(reference) == BATCH:
        key["settings"] = (reference.get("settings") or {}).get("sha256")
        key["universe"] = reference.get("universe")
    return key


def plan_batches(
    state: dict,
    reference: dict,
    profiles: dict,
    settings: Settings,
    only: list[str] | None = None,
) -> ReferencePlan:
    """Every set with no batch run at this key, or whose switches, profile
    or samples changed since it ran.

    A set with a sample ``init`` left with a problem is not run: its batch
    would read that sample too.
    """
    p = ReferencePlan()
    unknown = [n for n in only or [] if n not in state["sets"]]
    if unknown:
        raise ReferenceError(f"the bench has no set {unknown}")
    for set_name, held in state["sets"].items():
        if only and set_name not in only:
            continue
        profile = held.get("profile")
        if not profiles.get(profile):
            p.unrunnable[set_name] = (
                f"peaky {reference['pin']} has no profile {profile!r} for this "
                f"set's chemistry"
            )
            continue
        broken = [r["name"] for r in held["samples"].values() if r.get("problems")]
        if broken:
            p.not_ready += [
                f"set {set_name}: {name} is not ready, so its batch is not run"
                for name in broken
            ]
            continue
        samples = sorted(
            item["sample_item_id"]
            for record in held["samples"].values()
            for item in record["items"]
        )
        argv = settings.argv(set_name, held.get("instrument_class"))
        done = (reference.get("sets") or {}).get(set_name) or {}
        runs = reference["runs"].get(set_name, {})
        if done and not done.get("error"):
            if (done.get("argv"), done.get("profile"), done.get("samples")) == (
                argv,
                profile,
                samples,
            ) and all(
                (runs.get(s) or {}).get("run_id") or (runs.get(s) or {}).get("left_out")
                for s in samples
            ):
                p.cached += len(samples)
                continue
            p.stale += len(samples)
        p.batches.append(
            BatchJob(set_name, samples, profile, held.get("instrument_class"), argv)
        )
    return p


def plan(
    state: dict, reference: dict, profiles: dict, only: list[str] | None = None
) -> ReferencePlan:
    """Every sample of every set that has no published reference at this key."""
    p = ReferencePlan()
    unknown = [n for n in only or [] if n not in state["sets"]]
    if unknown:
        raise ReferenceError(f"the bench has no set {unknown}")
    for set_name, held in state["sets"].items():
        if only and set_name not in only:
            continue
        if held.get("scorer"):
            # A truth set's reference is peaky's batch (``--settings``), as
            # its scorer's run was: the per-sample mode runs none of it.
            p.truth.append(set_name)
            continue
        profile = held.get("profile")
        if not profiles.get(profile):
            p.unrunnable[set_name] = (
                f"peaky {reference['pin']} has no profile {profile!r} for this "
                f"set's chemistry"
            )
            continue
        # The runs of one block share its pin and library (a new key starts a
        # new block), so a sample with a run in it is published at this key;
        # it is current while the set's profile and window are those it ran
        # with (``init`` updates both in place).
        window = held.get("reference_window_ppm")
        runs = reference["runs"].get(set_name, {})
        for record in held["samples"].values():
            if record.get("problems"):
                p.not_ready.append(f"set {set_name}: {record['name']} is not ready")
                continue
            for item in record["items"]:
                entry = runs.get(item["sample_item_id"]) or {}
                if entry.get("run_id"):
                    if (entry.get("profile"), entry.get("window")) == (profile, window):
                        p.cached += 1
                        continue
                    p.stale += 1
                p.jobs.append(Job(set_name, item["sample_item_id"], profile, window))
    return p


def changed_sets(reference: dict) -> dict | None:
    """Per set, how many samples the reference reads differently than at the
    last block of its mode."""
    previous = reference.get("previous")
    if not previous:
        return None
    out = {}
    # A set run at only one of the two pins is listed too, as compared on
    # no sample.
    names = dict.fromkeys([*reference["runs"], *previous["digests"]])
    for set_name in names:
        runs = reference["runs"].get(set_name, {})
        before = previous["digests"].get(set_name, {})
        both = [
            s
            for s, entry in runs.items()
            if entry.get("digest") and entry.get("run_id") and s in before
        ]
        changed = sum(1 for s in both if runs[s]["digest"] != before[s])
        out[set_name] = {"changed": changed, "compared": len(both)}
    return {"against": previous["pin"], "sets": out}


# ---------------------------------------------------------------------- run


@dataclass
class Reference:
    """``bench reference`` over one bench home, its instance and its state.

    :ivar load_state: Reads the bench's state.
    :ivar save_state: Writes it back.
    :ivar connect: Signs in on a started instance and writes ``bench.env``.
    :ivar prepare: Builds the backend the import runs on, before it starts:
        a bench run removes its build when it is done, so none may be there.
    """

    peaky: Peaky
    instance: object
    connect: Callable[[str], object]
    env_file: Path
    load_state: Callable[[], dict]
    save_state: Callable[[dict], None]
    jobs: int = 2
    prepare: Callable[[], None] | None = None

    def run(
        self,
        pin: str,
        reinstall: bool = False,
        only: list[str] | None = None,
        settings: Path | None = None,
    ) -> int:
        """Publish the reference at ``pin``: per sample, or with ``settings``
        (a settings file, :class:`Settings`) per set through peaky's batch."""
        check_pin(pin)
        loaded = load_settings(settings) if settings is not None else None
        state = self.load_state()
        if not state["sets"]:
            raise ReferenceError(
                "the bench holds no sets yet: run `bench.py init` first"
            )
        before = json.dumps(state, sort_keys=True)
        commit = self.peaky.tag_commit(pin)
        record = self.peaky.install(pin, commit, reinstall=reinstall)
        profiles = sorted(
            {s.get("profile") for s in state["sets"].values() if s.get("profile")}
        )
        probe = self.peaky.probe(record, profiles)
        universe = self.peaky.universe(loaded) if loaded is not None else None
        mode = BATCH if loaded is not None else SAMPLE
        key = {"pin": pin, "library": probe["library"]}
        if loaded is not None:
            key.update({"settings": loaded.sha256, "universe": universe})
        reference = state.get("reference")
        # A block published from another lock, or from an install made before
        # pins were locked (no lock on record), is not this environment's
        # even when the library version is the same. Nor is one of the other
        # mode, of other settings or of another universe: only a batch key
        # names the settings and the universe.
        if (
            reference is None
            or key_of(reference) != key
            or reference.get("lock") != record["lock"]
        ):
            if reference is not None:
                log(
                    f"the reference moves from {_block_text(reference)} to "
                    f"{_key_text(mode, key, record.get('lock'))}: every set is "
                    f"published again"
                )
            reference = new_reference(record, probe, reference, loaded, universe)
        reference.update(
            {
                "commit": record["commit"],
                "version": probe["version"],
                "installed": record["at"],
            }
        )
        state["reference"] = reference
        if loaded is None:
            todo = plan(state, reference, probe["profiles"], only)
        else:
            todo = plan_batches(state, reference, probe["profiles"], loaded, only)
        for set_name, why in todo.unrunnable.items():
            reference["unrunnable"][set_name] = why
        for set_name in [
            n for n in reference["unrunnable"] if n not in todo.unrunnable
        ]:
            if not only or set_name in only:
                reference["unrunnable"].pop(set_name)
        log(
            f"peaky {pin} ({probe['version']}, mascope-tools {probe['library']}"
            + (
                f"; batch, settings {loaded.name} {loaded.sha256[:12]}, "
                f"universe {universe['version']} lock {universe['lock'][:12]}"
                if loaded is not None
                else ""
            )
            + f"): {todo.cached} sample(s) published already, "
            + (
                f"{len(todo.batches)} set(s) to run"
                if loaded is not None
                else f"{len(todo.jobs)} to run"
            )
            + (
                f" ({todo.stale} again, at a "
                + (
                    "profile, samples or switches that changed)"
                    if loaded is not None
                    else "profile or window the manifest changed)"
                )
                if todo.stale
                else ""
            )
        )

        if todo.truth:
            log(
                f"set(s) {', '.join(todo.truth)}: a truth set's reference is peaky's "
                "batch alone (`--settings`): not run per sample"
            )
        failures: list[str] = []
        if todo.jobs:
            failures = self._run_jobs(state, reference, todo.jobs)
        if todo.batches:
            failures = self._run_batches(state, reference, todo.batches, loaded)
        reference["changed"] = changed_sets(reference)
        if json.dumps(state, sort_keys=True) != before:
            self.save_state(state)
        return self._report(reference, todo, failures)

    def _run_jobs(self, state: dict, reference: dict, jobs: list[Job]) -> list[str]:
        self.instance.check_env()
        self.instance.bind()
        if self.prepare is not None:
            self.prepare()
        base = self.instance.start(peak_assignment=True)
        failures: list[str] = []
        lock = threading.Lock()
        try:
            self.connect(base)
            creds = read_env_file(self.env_file)
            workspaces = self.instance.sample_workspaces()
            key = key_of(reference)

            def one(job: Job) -> None:
                entry = {
                    "key": key,
                    "profile": job.profile,
                    "window": job.window,
                    "at": now(),
                }
                try:
                    workspace = workspaces.get(job.sample)
                    if workspace is None:
                        raise ReferenceError("the instance has no such sample")
                    entry.update(self._one(creds, reference, job, workspace))
                except (ReferenceError, OSError) as error:
                    entry["error"] = str(error)
                with lock:
                    reference["runs"].setdefault(job.set_name, {})[job.sample] = entry
                    self.save_state(state)
                    if "error" in entry:
                        failures.append(
                            f"set {job.set_name}: sample {job.sample}: {entry['error']}"
                        )
                    done = sum(len(r) for r in reference["runs"].values())
                    log(
                        f"set {job.set_name}: {job.sample} "
                        + (
                            f"failed: {entry['error'][:200]}"
                            if "error" in entry
                            else f"published run {entry['run_id']} ({entry['rows']} rows)"
                        )
                        + f" [{done} on record]"
                    )

            with ThreadPoolExecutor(max_workers=max(1, self.jobs)) as pool:
                list(pool.map(one, jobs))
        finally:
            self.instance.stop()
        return failures

    def _one(self, creds: dict, reference: dict, job: Job, workspace: str) -> dict:
        out_dir = self.peaky.runs / reference["pin"] / job.set_name / job.sample
        shutil.rmtree(out_dir, ignore_errors=True)
        out_dir.mkdir(parents=True)
        ledger = self.peaky.assign(
            creds, job.sample, workspace, job.profile, job.window, out_dir
        )
        digest = ledger_digest(ledger)
        key = import_id(reference["block"], job, digest)
        published = self.peaky.publish(
            creds, ledger, job.sample, workspace, reference["version"], key
        )
        if published["status"] != "completed":
            raise ReferenceError(
                f"run {published['run_id']} ended {published['status']!r}, not completed"
            )
        return {**published, "digest": digest, "import_id": key}

    def _run_batches(
        self,
        state: dict,
        reference: dict,
        jobs: list[BatchJob],
        settings: Settings,
    ) -> list[str]:
        """Each set's batch, one set at a time: peaky's own ``--jobs`` runs
        its samples side by side."""
        self.instance.check_env()
        self.instance.bind()
        if self.prepare is not None:
            self.prepare()
        base = self.instance.start(peak_assignment=True)
        failures: list[str] = []
        try:
            self.connect(base)
            creds = read_env_file(self.env_file)
            workspaces = self.instance.sample_workspaces()
            batches = self.instance.sample_batches()
            datasets = self.instance.batch_datasets()
            for job in jobs:
                record = {
                    "argv": job.argv,
                    "profile": job.profile,
                    "samples": job.samples,
                    "at": now(),
                }
                runs: dict[str, dict] = {}
                try:
                    record.update(
                        self._one_batch(
                            creds,
                            reference,
                            job,
                            settings,
                            workspaces,
                            batches,
                            datasets,
                            runs,
                        )
                    )
                except (ReferenceError, OSError) as error:
                    record["error"] = str(error)
                    for sample in job.samples:
                        runs.setdefault(sample, {"error": str(error)})
                key = key_of(reference)
                for sample in job.samples:
                    runs[sample] = {
                        "key": key,
                        "profile": job.profile,
                        "window": None,
                        "at": now(),
                        **runs.get(sample, {}),
                    }
                    if runs[sample].get("error"):
                        failures.append(
                            f"set {job.set_name}: sample {sample}: {runs[sample]['error']}"
                        )
                reference["runs"][job.set_name] = runs
                reference.setdefault("sets", {})[job.set_name] = record
                self.save_state(state)
                published = sum(1 for e in runs.values() if e.get("run_id"))
                left = sum(1 for e in runs.values() if e.get("left_out"))
                log(
                    f"set {job.set_name}: "
                    + (
                        f"failed: {record['error'][:200]}"
                        if "error" in record
                        else f"batch published on {published} sample(s), "
                        f"{left} not assigned by the batch"
                    )
                )
        finally:
            self.instance.stop()
        return failures

    def _one_batch(
        self,
        creds: dict,
        reference: dict,
        job: BatchJob,
        settings: Settings,
        workspaces: dict[str, str],
        batches: dict[str, str],
        datasets: dict[str, str],
        runs: dict[str, dict],
    ) -> dict:
        """One set's batch runs, projected and published per sample into
        ``runs``; the set's record of them.

        Peaky's batch reads every sample of the batch it is given, so each
        batch the set's samples sit in must hold the set's samples alone. A
        set in several batches (``init`` leaves the batches to the server,
        which may split a set by day) gets a run of each, as the owner runs
        each batch.
        """
        groups: dict[str, list[str]] = {}
        for sample in job.samples:
            batch_id = batches.get(sample)
            if batch_id is None:
                raise ReferenceError(
                    f"{sample} sits in no batch: peaky's batch runs on a batch"
                )
            groups.setdefault(batch_id, []).append(sample)
        for batch_id in groups:
            others = [
                s for s, b in batches.items() if b == batch_id and s not in job.samples
            ]
            if others:
                raise ReferenceError(
                    f"the set's batch holds {len(others)} sample(s) that are not "
                    f"the set's: peaky's batch would read them too"
                )
        workspace = workspaces.get(job.samples[0])
        if workspace is None:
            raise ReferenceError("the instance has no such sample")
        out_dir = self.peaky.runs / reference["pin"] / BATCH / job.set_name
        shutil.rmtree(out_dir, ignore_errors=True)
        out_dir.mkdir(parents=True)
        projected: dict[str, str] = {}
        manifests: dict[str, Path] = {}
        done: dict[str, dict] = {}
        for batch_id in groups:
            folder = out_dir / batch_id
            folder.mkdir()
            run_dir = self.peaky.batch(
                creds,
                batch_id,
                datasets.get(batch_id),
                workspace,
                job.profile,
                settings,
                job.argv,
                self.jobs,
                folder,
            )
            one = project(run_dir, out_dir / "published")
            for sample, ledger in one.pop("samples").items():
                projected[sample] = ledger
                manifests[sample] = run_dir / "run_manifest.json"
            done[batch_id] = {
                "dataset": datasets.get(batch_id),
                "run": run_dir.name,
                "projection": one,
            }
        for sample in job.samples:
            ledger = projected.get(sample)
            if ledger is None:
                runs[sample] = {"left_out": "the batch did not assign this sample"}
                continue
            manifest = manifests[sample]
            one = Job(job.set_name, sample, job.profile, None)
            digest = ledger_digest(Path(ledger), BATCH_DIGEST_COLUMNS)
            key = import_id(reference["block"], one, digest)
            try:
                published = self.peaky.publish(
                    creds,
                    Path(ledger),
                    sample,
                    workspace,
                    reference["version"],
                    key,
                    manifest if manifest.is_file() else None,
                )
                if published["status"] != "completed":
                    raise ReferenceError(
                        f"run {published['run_id']} ended {published['status']!r}, "
                        f"not completed"
                    )
                runs[sample] = {**published, "digest": digest, "import_id": key}
            except (ReferenceError, OSError) as error:
                runs[sample] = {"error": str(error)}
        return {"batches": done}

    def _report(self, reference: dict, todo: ReferencePlan, failures: list[str]) -> int:
        for set_name, runs in reference["runs"].items():
            ok = sum(1 for e in runs.values() if e.get("run_id"))
            left = sum(1 for e in runs.values() if e.get("left_out"))
            log(
                f"set {set_name}: {ok}/{len(runs)} sample(s) carry the reference at {reference['pin']}"
                + (f", {left} not assigned by its batch" if left else "")
            )
        changed = reference.get("changed")
        if changed:
            against = changed["against"]
            moved = {n: c for n, c in changed["sets"].items() if c["changed"]}
            compared = [n for n, c in changed["sets"].items() if c["compared"]]
            uncompared = [n for n, c in changed["sets"].items() if not c["compared"]]
            if moved:
                log(
                    f"sets whose reference changed since {against}: "
                    + ", ".join(
                        f"{n} ({c['changed']}/{c['compared']} samples)"
                        for n, c in moved.items()
                    )
                )
            elif compared:
                log(f"no set's reference changed since {against}")
            if uncompared:
                log(
                    f"not compared with {against} (no sample published at both "
                    f"pins): {', '.join(uncompared)}"
                )
        problems = (
            [f"set {n} not run: {why}" for n, why in reference["unrunnable"].items()]
            + todo.not_ready
            + failures
        )
        if problems:
            log(f"{len(problems)} problem(s):")
            for problem in problems:
                print(f"  {problem}", flush=True)
            return 1
        return 0


def settings_text(reference: dict) -> str:
    """How a batch block was run, in words: the card and the status say it."""
    settings = reference.get("settings") or {}
    universe = reference.get("universe") or {}
    return (
        f"batch, settings {settings.get('name')} {str(settings.get('sha256'))[:12]}, "
        f"universe {universe.get('version')} lock {str(universe.get('lock'))[:12]}"
    )


def status_lines(reference: dict | None) -> list[str]:
    """What ``bench status`` says about the reference."""
    if not reference:
        return ["reference none yet"]
    runs = reference.get("runs", {})
    published = sum(1 for r in runs.values() for e in r.values() if e.get("run_id"))
    failed = sum(1 for r in runs.values() for e in r.values() if e.get("error"))
    left = sum(1 for r in runs.values() for e in r.values() if e.get("left_out"))
    lines = [
        f"reference {reference['pin']}  version {reference.get('version')}, "
        f"mascope-tools {reference.get('library')}, "
        f"{_lock_text(reference.get('lock'))}, {published} sample(s) published"
        + (f", {left} not assigned by their batch" if left else "")
        + (f", {failed} failed" if failed else "")
    ]
    if mode_of(reference) == BATCH:
        lines.append("  " + settings_text(reference))
    for set_name, why in (reference.get("unrunnable") or {}).items():
        lines.append(f"  {set_name:<4} not run: {why}")
    changed = reference.get("changed")
    if changed:
        sets = changed["sets"]
        moved = [
            f"{n} {c['changed']}/{c['compared']}"
            for n, c in sets.items()
            if c["changed"]
        ]
        if any(c["compared"] for c in sets.values()):
            lines.append(
                f"  changed since {changed['against']}: {', '.join(moved) or 'none'}"
            )
        uncompared = [n for n, c in sets.items() if not c["compared"]]
        if uncompared:
            lines.append(
                f"  not compared with {changed['against']}: {', '.join(uncompared)}"
            )
    return lines
