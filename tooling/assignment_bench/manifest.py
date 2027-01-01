"""The assignment bench's sets manifest: which files make each set, and how.

A manifest is a JSON file (``manifests/demo.json`` is the public one) naming
the bench's sets by letter. Each set says where its files come from, the
ionization mode its samples must resolve to and where that mode is seeded
from, the target collections and reference lists the instance needs for it,
the assignment profile and instrument class it is read under, and the window
the reference engine runs at::

    {
      "schema": "mascope-bench-manifest/1",
      "name": "demo",
      "sets": {
        "Db": {
          "label": "the demo bundle's bromide samples",
          "instrument_class": "orbitrap",
          "mode": "Bromide m/z 82-750",
          "profile": "BR",
          "reference_window_ppm": null,
          "seed": {"bundle": "1.5.0"},
          "collections": [],
          "reference_lists": "default",
          "files": [{"bundle": "1.5.0", "name": "Orbion_neg_Br_NoRI_....raw"}]
        }
      }
    }

A file is named in one of three forms. ``{"bundle": V, "name": N}`` is the
sample file ``N`` of the published demo bundle ``V``, read from the CLI's
bundle cache (``mascope demo fetch``). ``{"sha256": H}`` is the fleet
regression corpus object ``H``, read from a ``corpus checkout`` whose
``manifest.json`` gives its name. ``{"path": P, "sha256": H}`` is a file
kept in the manifest's own folder, at ``P`` relative to it, uploaded under
its base name; ``resolve`` checks its hash. A seed is ``{"bundle": V}``, the
bundle's own ``seed/`` dump, ``{"corpus": "seed.json"}``, the checkout's
seed, or ``{"file": "seed.json"}``, a seed of the corpus seed's shape in the
manifest's folder. The corpus forms and the folder forms belong in a private
manifest kept beside the bench, never in the repository: the corpus's names
and hashes are customer-derived, and a file in the folder is one the
repository does not publish.

A set may name an authors' list, ``"truth": {"file": P, "sha256": H}``: a
JSON list of the neutral formulas a study's authors published for the set's
data, at ``P`` in the manifest's folder, checked by its hash as a folder file
is. ``read_truth`` reads it by the card's own rule for an entry;
``bench.py`` keeps its distinct formulas in the bench's state and hands
them to the card, which reads both engines against them. It is never seeded
into the instance: the engine reads a batch's own target collections as
known targets, so a list loaded there would hand it the answers.

A set that holds a truth table is a **truth set** (MAS-1632), and says so with
three keys, which go together. ``"named_only": true`` keeps it off the default
card: ``bench run`` reads it only when ``--sets`` names it. ``"own_batch":
true`` gives its samples one batch of their own, which ``init`` makes, so a
pass of the batch stages and the reference's batch read the set alone, as one
run of its owner read one batch. ``"scorer"`` names how it is scored::

    "scorer": {
      "code": "U40 zero-air",
      "wrapper": {"path": "truth/score_ab.py", "sha256": "..."},
      "files": [{"path": "truth/scorers/ab/ab_score.py", "sha256": "..."}],
      "archived": {"path": "truth/archived/U40z/merged_ledger.csv", "sha256": "..."}
    }

``wrapper`` is a script in the manifest's folder that runs the set's pinned
scorer on one run folder (``truth.py`` says what it is given and what it
answers); ``files`` are the scorer's own files and truth tables, checked by
their hashes before it runs; ``code`` is the set's name in that scorer;
``archived``, which a set may leave out, is the merged ledger of the run its
scorer was pinned against, read in its folder. ``read_scorers`` checks every
one of them. A scorer, like an authors' list, is never seeded into the
instance.

This module only reads: it parses a manifest and resolves its files to paths.
``bench.py`` builds the instance from it.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Callable


SCHEMA = "mascope-bench-manifest/1"

#: A set's name, by the gate card's rule (``tooling/assignment_compare``): an
#: upper-case letter, then at most one digit or lower-case letter, then at
#: most a sign (the gate sets' A to L, C2, K3; the demo's Db and Du).
SET_NAME = re.compile(r"^[A-Z][0-9a-z]?[+-]?$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
INSTRUMENT_CLASSES = ("orbitrap", "tof")

_SET_KEYS = {
    "label",
    "instrument_class",
    "mode",
    "profile",
    "reference_window_ppm",
    "seed",
    "collections",
    "reference_lists",
    "files",
    "truth",
    "named_only",
    "own_batch",
    "scorer",
}

#: The keys of a set's scorer, and those it needs.
_SCORER_KEYS = {"code", "wrapper", "files", "archived"}


class ManifestError(ValueError):
    """A manifest that cannot be read, or a file it names that is not there."""


@dataclass(frozen=True)
class BundleFile:
    """A sample file of a published demo bundle."""

    bundle: str
    name: str

    @property
    def key(self) -> str:
        return f"bundle:{self.bundle}/{self.name}"


@dataclass(frozen=True)
class CorpusFile:
    """A fleet regression corpus object, named by its hash."""

    sha256: str

    @property
    def key(self) -> str:
        return f"sha256:{self.sha256}"


@dataclass(frozen=True)
class FolderFile:
    """A file in the manifest's own folder, at a path relative to it.

    Its key is its hash, as a corpus object's is: the hash is what the
    instance finds the sample file by, so one file named in both forms is one
    file.
    """

    path: str
    sha256: str

    @property
    def key(self) -> str:
        return f"sha256:{self.sha256}"


FileRef = BundleFile | CorpusFile | FolderFile


@dataclass(frozen=True)
class Seed:
    """Where a set's mode and collections are seeded from.

    ``bundle`` names a demo bundle whose ``seed/`` dump holds them;
    ``corpus`` a seed file inside the corpus checkout; ``file`` a seed file
    in the manifest's folder. Exactly one is set.
    """

    bundle: str | None = None
    corpus: str | None = None
    file: str | None = None

    @property
    def key(self) -> str:
        if self.bundle:
            return f"bundle:{self.bundle}"
        if self.corpus:
            return f"corpus:{self.corpus}"
        return f"file:{self.file}"


@dataclass(frozen=True)
class Truth:
    """A set's authors' list: a file in the manifest's folder, and its hash."""

    file: str
    sha256: str


@dataclass(frozen=True)
class Pinned:
    """A file in the manifest's folder, at a path relative to it, and its hash."""

    path: str
    sha256: str


@dataclass(frozen=True)
class Scorer:
    """How a truth set is scored: its wrapper, the pinned files the wrapper's
    scorer reads, the set's code in it, and the archived run it reproduces."""

    code: str
    wrapper: Pinned
    files: tuple[Pinned, ...] = ()
    archived: Pinned | None = None


@dataclass(frozen=True)
class Window:
    """The reference engine's mass windows for a set, in ppm."""

    trust: float
    search: float


@dataclass(frozen=True)
class BenchSet:
    """One set of the bench: its files and how they are read."""

    name: str
    label: str
    instrument_class: str
    mode: str
    profile: str
    seed: Seed
    files: tuple[FileRef, ...]
    collections: tuple[str, ...] = ()
    #: ``"default"`` for every list that loads by default, else list ids.
    reference_lists: str | tuple[str, ...] = ()
    #: ``None`` runs the reference at its own defaults.
    reference_window_ppm: Window | None = None
    #: The authors' list the card reads the set against; never seeded.
    truth: Truth | None = None
    #: Off the default card: read only when ``--sets`` names the set.
    named_only: bool = False
    #: Its samples sit in one batch of their own, which ``init`` makes.
    own_batch: bool = False
    #: A truth set's scorer; None for every other set.
    scorer: Scorer | None = None


@dataclass(frozen=True)
class Manifest:
    """A parsed manifest. ``digest`` identifies its content."""

    name: str
    sets: dict[str, BenchSet]
    digest: str
    description: str = ""
    corpus_checkout: str | None = None
    source: dict = field(default_factory=dict, compare=False, repr=False)
    #: The folder the manifest was read from, which its folder files and
    #: folder seed are relative to; None for one parsed from a JSON object.
    folder: Path | None = field(default=None, compare=False)

    def files(self) -> list[tuple[str, FileRef]]:
        """Every file with its set's name, in manifest order."""
        return [(s.name, f) for s in self.sets.values() for f in s.files]


@dataclass(frozen=True)
class ResolvedFile:
    """A manifest file found on disk: what to upload, and under which name."""

    ref: FileRef
    path: Path
    name: str
    sha256: str


# --- parsing ---


def _need(cond: bool, where: str, message: str) -> None:
    if not cond:
        raise ManifestError(f"{where}: {message}")


def _string(value, where: str) -> str:
    _need(isinstance(value, str) and value.strip() != "", where, "must be a text")
    return value


def _strings(value, where: str) -> tuple[str, ...]:
    _need(isinstance(value, list), where, "must be a list of texts")
    out = tuple(_string(v, f"{where}[{i}]") for i, v in enumerate(value))
    _need(len(set(out)) == len(out), where, "names an entry twice")
    return out


def _sha256(value, where: str) -> str:
    sha = _string(value, where)
    _need(bool(SHA256.match(sha)), where, "sha256 must be 64 lower-case hex digits")
    return sha


def _in_folder(value, where: str) -> str:
    """A path relative to the manifest's folder that stays inside it."""
    path = _string(value, where)
    parts = PurePosixPath(path).parts
    _need(
        "\\" not in path
        and ":" not in path
        and not PurePosixPath(path).is_absolute()
        and ".." not in parts,
        where,
        "a path inside the manifest's folder, with forward slashes",
    )
    return path


def _file(value, where: str) -> FileRef:
    _need(isinstance(value, dict), where, "must be an object")
    keys = set(value)
    if keys == {"bundle", "name"}:
        name = _string(value["name"], f"{where}.name")
        _need("/" not in name and "\\" not in name, where, "a name, not a path")
        return BundleFile(_string(value["bundle"], f"{where}.bundle"), name)
    if keys == {"sha256"}:
        return CorpusFile(_sha256(value["sha256"], f"{where}.sha256"))
    if keys == {"path", "sha256"}:
        return FolderFile(
            _in_folder(value["path"], f"{where}.path"),
            _sha256(value["sha256"], f"{where}.sha256"),
        )
    raise ManifestError(
        f"{where}: a file is {{'bundle', 'name'}}, {{'sha256'}} or "
        f"{{'path', 'sha256'}}, not {sorted(keys)}"
    )


def _seed(value, where: str) -> Seed:
    _need(
        isinstance(value, dict) and len(value) == 1,
        where,
        "one of bundle, corpus, file",
    )
    ((kind, ref),) = value.items()
    if kind == "bundle":
        return Seed(bundle=_string(ref, f"{where}.bundle"))
    if kind == "corpus":
        return Seed(corpus=_string(ref, f"{where}.corpus"))
    if kind == "file":
        return Seed(file=_in_folder(ref, f"{where}.file"))
    raise ManifestError(
        f"{where}: a seed is {{'bundle'}}, {{'corpus'}} or {{'file'}}, not {kind!r}"
    )


def _window(value, where: str) -> Window | None:
    if value is None:
        return None
    _need(
        isinstance(value, dict) and set(value) == {"trust", "search"},
        where,
        "null, or {'trust': ppm, 'search': ppm}",
    )
    trust, search = value["trust"], value["search"]
    for key, ppm in (("trust", trust), ("search", search)):
        _need(
            isinstance(ppm, (int, float)) and not isinstance(ppm, bool) and ppm > 0,
            f"{where}.{key}",
            "must be a positive number",
        )
    _need(trust <= search, where, "the trust window is inside the search window")
    return Window(float(trust), float(search))


def _truth(value, where: str) -> Truth | None:
    if value is None:
        return None
    _need(
        isinstance(value, dict) and set(value) == {"file", "sha256"},
        where,
        "an authors' list is {'file': path, 'sha256': hash}",
    )
    return Truth(
        _in_folder(value["file"], f"{where}.file"),
        _sha256(value["sha256"], f"{where}.sha256"),
    )


def _pinned(value, where: str) -> Pinned:
    _need(
        isinstance(value, dict) and set(value) == {"path", "sha256"},
        where,
        "a pinned file is {'path': path, 'sha256': hash}",
    )
    return Pinned(
        _in_folder(value["path"], f"{where}.path"),
        _sha256(value["sha256"], f"{where}.sha256"),
    )


def _scorer(value, where: str) -> Scorer | None:
    if value is None:
        return None
    _need(isinstance(value, dict), where, "must be an object")
    unknown = set(value) - _SCORER_KEYS
    _need(not unknown, where, f"unknown keys {sorted(unknown)}")
    for key in ("code", "wrapper"):
        _need(key in value, where, f"needs '{key}'")
    files = value.get("files", [])
    _need(isinstance(files, list), f"{where}.files", "must be a list of pinned files")
    pinned = tuple(_pinned(f, f"{where}.files[{i}]") for i, f in enumerate(files))
    _need(
        len({f.path for f in pinned}) == len(pinned),
        f"{where}.files",
        "names a file twice",
    )
    archived = value.get("archived")
    return Scorer(
        code=_string(value["code"], f"{where}.code"),
        wrapper=_pinned(value["wrapper"], f"{where}.wrapper"),
        files=pinned,
        archived=_pinned(archived, f"{where}.archived")
        if archived is not None
        else None,
    )


def _flag(value, where: str) -> bool:
    _need(isinstance(value, bool), where, "must be true or false")
    return value


def _set(name: str, value, where: str) -> BenchSet:
    _need(
        bool(SET_NAME.match(name)),
        where,
        "a set is named as the gate card names one (A, C2, Db, I+)",
    )
    _need(isinstance(value, dict), where, "must be an object")
    unknown = set(value) - _SET_KEYS
    _need(not unknown, where, f"unknown keys {sorted(unknown)}")
    for key in ("instrument_class", "mode", "profile", "seed", "files"):
        _need(key in value, where, f"needs '{key}'")
    klass = value["instrument_class"]
    _need(
        klass in INSTRUMENT_CLASSES,
        f"{where}.instrument_class",
        f"one of {INSTRUMENT_CLASSES}",
    )
    files = value["files"]
    _need(
        isinstance(files, list) and files, f"{where}.files", "must list the set's files"
    )
    scorer = _scorer(value.get("scorer"), f"{where}.scorer")
    # A truth set runs only when named, and alone in its batch: its pass and
    # its reference read the batch whole, as its scorer's run did.
    _need(
        scorer is None
        or (value.get("named_only") is True and value.get("own_batch") is True),
        f"{where}.scorer",
        "a set with a scorer is named_only and own_batch",
    )
    lists = value.get("reference_lists", [])
    reference_lists = (
        "default" if lists == "default" else _strings(lists, f"{where}.reference_lists")
    )
    return BenchSet(
        name=name,
        label=value.get("label", ""),
        instrument_class=klass,
        mode=_string(value["mode"], f"{where}.mode"),
        profile=_string(value["profile"], f"{where}.profile"),
        seed=_seed(value["seed"], f"{where}.seed"),
        files=tuple(_file(f, f"{where}.files[{i}]") for i, f in enumerate(files)),
        collections=_strings(value.get("collections", []), f"{where}.collections"),
        reference_lists=reference_lists,
        reference_window_ppm=_window(
            value.get("reference_window_ppm"), f"{where}.reference_window_ppm"
        ),
        truth=_truth(value.get("truth"), f"{where}.truth"),
        named_only=_flag(value.get("named_only", False), f"{where}.named_only"),
        own_batch=_flag(value.get("own_batch", False), f"{where}.own_batch"),
        scorer=scorer,
    )


def parse(data: dict, where: str = "manifest") -> Manifest:
    """Parse a manifest's JSON object.

    :raises ManifestError: naming the first thing wrong with it.
    """
    _need(isinstance(data, dict), where, "must be a JSON object")
    _need(data.get("schema") == SCHEMA, where, f"schema must be {SCHEMA!r}")
    unknown = set(data) - {"schema", "name", "description", "corpus_checkout", "sets"}
    _need(not unknown, where, f"unknown keys {sorted(unknown)}")
    sets_in = data.get("sets")
    _need(isinstance(sets_in, dict) and sets_in, f"{where}.sets", "must name a set")
    sets = {n: _set(n, v, f"{where}.sets.{n}") for n, v in sets_in.items()}

    seen: dict[str, str] = {}
    for set_name, ref in ((s.name, f) for s in sets.values() for f in s.files):
        _need(
            ref.key not in seen,
            f"{where}.sets.{set_name}",
            f"{ref.key} is in set {seen.get(ref.key)} already",
        )
        seen[ref.key] = set_name
    # One mode is one chemistry: two sets naming it must seed it from one place.
    seeds: dict[str, Seed] = {}
    for s in sets.values():
        _need(
            seeds.setdefault(s.mode, s.seed) == s.seed,
            f"{where}.sets.{s.name}.seed",
            f"mode {s.mode!r} is seeded from {seeds[s.mode].key} by another set",
        )

    checkout = data.get("corpus_checkout")
    if checkout is not None:
        _string(checkout, f"{where}.corpus_checkout")
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return Manifest(
        name=_string(data.get("name"), f"{where}.name"),
        description=data.get("description", ""),
        sets=sets,
        corpus_checkout=checkout,
        digest=hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        source=data,
    )


def load(path: Path | str) -> Manifest:
    """Read and parse a manifest file."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ManifestError(f"{path}: {error}") from None
    return replace(parse(data, where=str(path)), folder=path.resolve().parent)


# --- resolving files ---


def corpus_index(checkout: Path) -> dict[str, Path]:
    """A corpus checkout's objects by hash: sha256 -> the path to upload.

    The checkout's ``raw/`` links carry the files' names, which the upload
    needs (an instrument is read from the name, and the Thermo reader opens
    only a ``.raw``); the objects themselves are named by hash alone.
    """
    try:
        listing = json.loads((checkout / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ManifestError(f"{checkout} is not a corpus checkout: {error}") from None
    out = {}
    for entry in listing.get("files", []):
        path = checkout / entry["file"]
        if not path.exists():
            path = checkout / "raw" / Path(entry["file"]).name
        out[entry["sha256"]] = path
    return out


def resolve(
    manifest: Manifest,
    bundle_dir: Callable[[str], Path],
    checkout: Path | None = None,
) -> dict[str, ResolvedFile]:
    """Find every file of the manifest on disk, by its key.

    :param bundle_dir: The cached bundle directory of a version (its
        ``manifest.json`` lists the raw files with their hashes).
    :param checkout: A ``corpus checkout``, for the corpus files.
    :raises ManifestError: listing every file that was not found, or every
        folder file whose content is not the one the manifest names.
    """
    missing: list[str] = []
    changed: list[str] = []
    bundles: dict[str, dict[str, str]] = {}
    index: dict[str, Path] | None = None
    out: dict[str, ResolvedFile] = {}
    for set_name, ref in manifest.files():
        if isinstance(ref, BundleFile):
            if ref.bundle not in bundles:
                root = bundle_dir(ref.bundle)
                listing = json.loads(
                    (root / "manifest.json").read_text(encoding="utf-8")
                )
                bundles[ref.bundle] = {r["name"]: r["sha256"] for r in listing["raw"]}
            sha = bundles[ref.bundle].get(ref.name)
            path = bundle_dir(ref.bundle) / "raw" / ref.name
            if sha is None or not path.is_file():
                missing.append(
                    f"set {set_name}: {ref.name} is not in bundle {ref.bundle}"
                )
                continue
            out[ref.key] = ResolvedFile(ref, path, ref.name, sha)
        elif isinstance(ref, FolderFile):
            if manifest.folder is None:
                raise ManifestError(
                    f"set {set_name} names files in the manifest's folder: "
                    "load the manifest from its file"
                )
            path = manifest.folder / ref.path
            if not path.is_file():
                missing.append(
                    f"set {set_name}: {ref.path} is not in {manifest.folder}"
                )
                continue
            # Nothing else vouches for a file in a folder, as the bundle's
            # listing and the corpus store's write-once objects do.
            if file_sha256(path) != ref.sha256:
                changed.append(f"set {set_name}: {ref.path}")
                continue
            out[ref.key] = ResolvedFile(ref, path, path.name, ref.sha256)
        else:
            if checkout is None:
                raise ManifestError(
                    f"set {set_name} names corpus objects: give a corpus checkout "
                    "(--checkout, or corpus_checkout in the manifest)"
                )
            if index is None:
                index = corpus_index(checkout)
            path = index.get(ref.sha256)
            if path is None or not path.exists():
                missing.append(
                    f"set {set_name}: object {ref.sha256[:12]} is not in {checkout}"
                )
                continue
            out[ref.key] = ResolvedFile(ref, path, path.name, ref.sha256)
    if missing:
        raise ManifestError(
            f"{len(missing)} file(s) not found:\n  " + "\n  ".join(missing)
        )
    if changed:
        raise ManifestError(
            f"{len(changed)} file(s) hash to something other than the manifest "
            "says:\n  " + "\n  ".join(changed)
        )
    return out


def read_truth(
    manifest: Manifest, key: Callable[[object], str | None]
) -> dict[str, dict]:
    """Every set's authors' list, read from the manifest's folder.

    :param key: The card's rule for an entry (``compare_runs.truth_key``):
        its key by element counts, or None for anything but a neutral
        formula. Taken from the card, so a list ``init`` keeps is one the
        card reads, and two spellings of one neutral count once.
    :return: Set name -> ``{"sha256": H, "formulas": [...]}``, the list's
        distinct keys, sorted, for each set that names a list.
    :raises ManifestError: Listing every list that is missing, whose content
        is not the one the manifest names, or that is not a non-empty list of
        neutral formulas. An entry is named by its place, never its text.
    """
    out: dict[str, dict] = {}
    problems: list[str] = []
    for s in manifest.sets.values():
        if s.truth is None:
            continue
        if manifest.folder is None:
            raise ManifestError(
                f"set {s.name} names an authors' list in the manifest's folder: "
                "load the manifest from its file"
            )
        path = manifest.folder / s.truth.file
        if not path.is_file():
            problems.append(f"set {s.name}: {s.truth.file} is not in {manifest.folder}")
            continue
        if file_sha256(path) != s.truth.sha256:
            problems.append(
                f"set {s.name}: {s.truth.file} hashes to something other than "
                "the manifest says"
            )
            continue
        try:
            values = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            problems.append(f"set {s.name}: {s.truth.file}: {error}")
            continue
        if not isinstance(values, list) or not values:
            problems.append(
                f"set {s.name}: {s.truth.file} is not a list of neutral formulas"
            )
            continue
        formulas = set()
        for i, value in enumerate(values):
            formula = key(value)
            if formula is None:
                problems.append(
                    f"set {s.name}: {s.truth.file}[{i}] is not a neutral formula "
                    "of element symbols and counts"
                )
                break
            formulas.add(formula)
        else:
            out[s.name] = {"sha256": s.truth.sha256, "formulas": sorted(formulas)}
    if problems:
        raise ManifestError(
            f"{len(problems)} authors' list(s) not read:\n  " + "\n  ".join(problems)
        )
    return out


def read_scorers(manifest: Manifest) -> dict[str, dict]:
    """Every truth set's scorer, its files found and checked by their hashes.

    :return: Set name -> ``{"code", "wrapper", "files", "archived"}``: the
        set's code, the wrapper's absolute path, each pinned file's absolute
        path with its hash (the wrapper's among them), and the archived run's
        folder (None where the set names none). The bench keeps it in its
        state, since its own copy of the manifest does not resolve paths.
    :raises ManifestError: Listing every file that is missing or whose
        content is not the one the manifest names.
    """
    out: dict[str, dict] = {}
    problems: list[str] = []
    for s in manifest.sets.values():
        if s.scorer is None:
            continue
        if manifest.folder is None:
            raise ManifestError(
                f"set {s.name} names a scorer in the manifest's folder: "
                "load the manifest from its file"
            )
        pins = [s.scorer.wrapper, *s.scorer.files]
        if s.scorer.archived is not None:
            pins.append(s.scorer.archived)
        files: dict[str, str] = {}
        for pin in pins:
            path = manifest.folder / pin.path
            if not path.is_file():
                problems.append(f"set {s.name}: {pin.path} is not in {manifest.folder}")
            elif file_sha256(path) != pin.sha256:
                problems.append(
                    f"set {s.name}: {pin.path} hashes to something other than "
                    "the manifest says"
                )
            else:
                files[str(path.resolve())] = pin.sha256
        archived = s.scorer.archived
        out[s.name] = {
            "code": s.scorer.code,
            "wrapper": str((manifest.folder / s.scorer.wrapper.path).resolve()),
            "files": files,
            "archived": (
                str((manifest.folder / archived.path).resolve().parent)
                if archived is not None
                else None
            ),
        }
    if problems:
        raise ManifestError(
            f"{len(problems)} scorer file(s) not read:\n  " + "\n  ".join(problems)
        )
    return out


def file_sha256(path: Path) -> str:
    """A file's SHA-256, as lower-case hex."""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 22), b""):
            digest.update(block)
    return digest.hexdigest()
