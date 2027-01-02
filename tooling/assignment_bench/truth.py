"""The truth card: a truth set read by its own pinned scorer (MAS-1632).

A truth set (``named_only``, ``own_batch`` and a ``scorer`` in the manifest)
carries the truth table of a run its scorer was pinned against. A card that
names it reads three columns of it, each by that scorer:

- **the in-app engine, live**: one engine run a sample, one pass of the batch
  stages on the set's own batch, then the batch ledger (``batch_mz``, the
  consensus reading and tier, and ``batch_level``), one row per batch peak
  that reads a formula (:func:`inapp_rows`);
- **the reference, live**: peaky's batch over the same batch with the
  hand-over's settings (``bench reference --settings``), its merged ledger
  as peaky wrote it (:func:`reference_rows`);
- **the reference, archived**: the merged ledger of the run the scorer was
  pinned against, which checks that the scorer is set up right. It is fixed
  at the pin that run was made at and is never the bar for the in-app engine.

**The wrapper.** The scorers are private, and each reads its own layout, so
the manifest names a wrapper beside each set's scorer. The bench calls it
once per column, with the Python of the reference's own environment and no
other path:

    python -I -B <wrapper> --code <code> --run <folder> --out <answer.json>
           [--peaks <peaks.csv>]

``<folder>`` holds ``merged_ledger.csv`` in peaky's columns (:data:`LEDGER`)
and, for a live or archived reference run, peaky's ``batch_summary.json``.
Every row carries ``level_own``, the engine's own level as it states it;
``evidence_level`` is peaky's level, blank on the in-app engine's rows, whose
scale is Mascope's (MAS-1634 puts it on peaky's). With ``--peaks`` the
wrapper also counts the truth lines with a peak on the bench within its
scorer's own match window: ``peaks.csv`` has one ``mz`` per line, every peak
of every sample of the set. It writes one JSON object::

    {"scorer": "<name and version>",
     "tier":   {"precision": p, "precision_n": n, "recall": r, "recall_n": n},
     "level4": {"precision": p, "precision_n": n, "recall": r, "recall_n": n},
     "above_truth": n,
     "ceiling": {"lines": n, "with_peak": n}}

``tier`` reads the rows by their tier, as the scorer does; ``level4`` reads
those at level 4 or above (``level_own``'s class 4 or less: 1 to 4c on either
scale) as its top tier and the rest below it, which is how the two live
columns are compared (decision MAS-1737: Mascope's batch tier needs a
weighted majority of the files, the reference's merged tier is the best any
file gave). ``above_truth`` counts the units whose level is above their
truth, by the scorer's definition; the card prints it for the reference
alone. Any value the scorer cannot state is null. The wrapper exits 0 when
it wrote the answer.

The card's section names each set by its letter and each scorer by the name
its wrapper gives; the scorer's code and the set's files stay in the run log,
and so do a failed scorer's own words and the names of pinned files that
moved (:attr:`TruthError.detail`). The section's own wording is the card's
(:data:`VOCABULARY`): a word of it that a set's private label also holds is
not the label's to deny. The scorer's name is the wrapper's, not the
bench's: a word of a label in it refuses the card, as any name would.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
import subprocess
from collections import Counter
from pathlib import Path
from typing import Iterable


#: The columns of a merged ledger the bench writes for a scorer: peaky's
#: names, and ``level_own``, the engine's own level.
LEDGER = (
    "mz",
    "mz_trace",
    "neutral_formula",
    "adduct",
    "tier",
    "evidence_level",
    "level_own",
    "claim",
    "n_files",
)

#: Mascope's tiers as peaky's merged ledger names its two.
TIERS = {"assigned": "Assigned", "candidate": "Candidate"}

#: How long one wrapper call may take: the slowest of the hand-over's scorers
#: took seconds per run on the agent box (2026-12-18).
WRAPPER_TIMEOUT_S = 1800

#: The columns of a reading the card prints, in order, with their labels.
ROWS = (
    ("ceiling", "truth lines with a peak on the bench"),
    ("level4.precision", "precision at level 4 or above"),
    ("level4.recall", "recall at level 4 or above"),
    ("above_truth", "units above their truth"),
    ("tier.precision", "precision of the top tier (not equivalent)"),
    ("tier.recall", "recall at the top tier (not equivalent)"),
    ("files", "files assigned"),
)


class TruthError(RuntimeError):
    """A truth reading that could not be made: a scorer that failed or a file moved.

    The message is what the card prints; :attr:`detail` is for the run log
    alone: a private scorer's last line can name a path or a file of the
    hand-over, and the card is posted.
    """

    def __init__(self, message: str, detail: str | None = None) -> None:
        super().__init__(message)
        self.detail = detail


def level_class(code) -> int | None:
    """A level's class, its leading digit (``4b`` is 4), on either scale."""
    text = str(code or "").strip()
    return int(text[0]) if text[:1].isdigit() else None


def at_level_4(code) -> bool:
    """Whether a level is 4 or above: class 4 or less, 1 the highest."""
    klass = level_class(code)
    return klass is not None and klass <= 4


def _key(notation: str | None) -> str | None:
    if not notation:
        return None
    from mascope_tools.composition.mechanism_notation import mechanism_key

    try:
        return mechanism_key(notation)
    except ValueError:
        return None


def spellings(rows: Iterable[dict]) -> dict[str, str]:
    """Each adduct a reference ledger writes, by its mechanism's key: the
    in-app rows are written in the reference's spelling of the same mechanism
    (``[M+CH4N2O+H]+`` as ``[M+(CH4N2O)H]+``), which its scorer parses."""
    out: dict[str, str] = {}
    for row in rows:
        key = _key(row.get("adduct"))
        if key is not None:
            out.setdefault(key, row["adduct"])
    return out


def inapp_rows(
    members: list[dict], notation_by_id: dict[str, str], spelling: dict[str, str]
) -> tuple[list[dict], dict]:
    """The in-app batch ledger as merged-ledger rows, and what it held.

    ``members`` are the batch's ledger rows, one per member, each with its
    batch peak's consensus (``GET /api/batch-peaks/batch/{id}/members``). A
    batch peak is a row when its consensus reads a formula an analyte is
    stated of: a formula, no source role, no isotopologue of another peak, at
    the assigned or candidate tier. Its m/z is the batch peak's, its level
    ``batch_level``, its files ``n_present``.

    :return: The rows, and ``{"batch_peaks", "rows", "shared_readings",
        "on_shared"}``: the batch peaks, those read, the readings that two or
        more batch peaks hold (MAS-1732), and the batch peaks holding them.
        Each such batch peak is a row of its own, as each is a peak.
    """
    anchors: dict[str, dict] = {}
    for member in members:
        anchors.setdefault(str(member.get("batch_peak_id")), member)
    rows = []
    readings: Counter = Counter()
    for anchor in anchors.values():
        tier = TIERS.get(str(anchor.get("consensus_tier") or "").lower())
        formula = anchor.get("consensus_formula")
        if (
            not formula
            or tier is None
            or anchor.get("consensus_role")
            or anchor.get("isotopologue_of")
        ):
            continue
        notation = notation_by_id.get(anchor.get("consensus_ionization_mechanism_id"))
        adduct = spelling.get(_key(notation) or "", notation or "")
        readings[(formula, adduct)] += 1
        rows.append(
            {
                "mz": anchor.get("batch_mz"),
                "mz_trace": "",
                "neutral_formula": formula,
                "adduct": adduct,
                "tier": tier,
                "evidence_level": "",
                "level_own": anchor.get("batch_level") or "",
                "claim": "",
                "n_files": anchor.get("n_present") or "",
            }
        )
    rows.sort(key=lambda r: float(r["mz"] or 0))
    shared = {k: n for k, n in readings.items() if n > 1}
    return rows, {
        "batch_peaks": len(anchors),
        "rows": len(rows),
        "shared_readings": len(shared),
        "on_shared": sum(shared.values()),
    }


#: The longest field a merged ledger may hold: peaky's text columns (its
#: evidence, its alternatives) pass the csv module's default of 128 KiB on a
#: field TOF run of the hand-over.
FIELD_LIMIT = 1 << 30


def read_ledger(path: Path) -> list[dict]:
    csv.field_size_limit(max(csv.field_size_limit(), FIELD_LIMIT))
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def reference_rows(run_dir: Path) -> list[dict]:
    """A peaky run's merged ledger as the rows a scorer reads, its own level
    beside peaky's (``level_own`` = ``evidence_level``)."""
    rows = []
    for row in read_ledger(run_dir / "merged_ledger.csv"):
        out = {c: row.get(c, "") for c in LEDGER}
        out["level_own"] = row.get("evidence_level", "")
        rows.append(out)
    return rows


def write_run(folder: Path, rows: list[dict], summary: Path | None = None) -> Path:
    """A run folder for a wrapper: the rows, and peaky's summary where there is one."""
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "merged_ledger.csv", "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(LEDGER), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    if summary is not None and summary.is_file():
        (folder / "batch_summary.json").write_bytes(summary.read_bytes())
    return folder


def write_peaks(path: Path, mzs: Iterable[float]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("mz\n")
        for mz in mzs:
            fh.write(f"{float(mz):.6f}\n")
    return path


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def check_pins(scorer: dict) -> None:
    """Refuse a scorer whose wrapper or pinned files moved since ``init``."""
    moved = [
        Path(path).name
        for path, sha in scorer["files"].items()
        if not Path(path).is_file() or _sha256(Path(path)) != sha
    ]
    if moved:
        raise TruthError(
            f"{len(moved)} of the scorer's pinned file(s) changed since `init` "
            "(run.log names them)",
            detail=", ".join(sorted(moved)),
        )


def score(
    python: Path,
    scorer: dict,
    run_dir: Path,
    out: Path,
    peaks: Path | None = None,
    timeout_s: float = WRAPPER_TIMEOUT_S,
) -> dict:
    """One wrapper call on one run folder; its answer."""
    argv = [
        str(python),
        "-I",
        "-B",
        scorer["wrapper"],
        "--code",
        scorer["code"],
        "--run",
        str(run_dir),
        "--out",
        str(out),
    ]
    if peaks is not None:
        argv += ["--peaks", str(peaks)]
    try:
        done = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
            cwd=Path(scorer["wrapper"]).parent,
        )
    except subprocess.TimeoutExpired:
        raise TruthError(
            f"the scorer did not end within {timeout_s / 60:g} min"
        ) from None
    if done.returncode != 0 or not out.is_file():
        tail = (done.stderr or done.stdout or "").strip().splitlines()[-1:] or [""]
        raise TruthError(
            f"the scorer exited {done.returncode} (run.log has its last line)",
            detail=tail[0][:500],
        )
    try:
        return json.loads(out.read_text(encoding="utf-8"))
    except ValueError as error:
        raise TruthError(
            "the scorer's answer is not JSON (run.log says why)", detail=str(error)
        ) from None


# ------------------------------------------------------------------ the card


def _value(answer: dict | None, path: str):
    node = answer
    for part in path.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node


def _ratio(answer: dict | None, path: str) -> str:
    value = _value(answer, path)
    n = _value(answer, path + "_n")
    if value is None:
        return "-"
    return f"{value:.4f}" + (f" ({n})" if n is not None else "")


def cell(column: dict | None, row: str, inapp: bool = False) -> str:
    """One cell of a set's table."""
    if column is None:
        return "-"
    if column.get("error"):
        return "not read"
    answer = column.get("answer")
    if row == "ceiling":
        ceiling = column.get("ceiling") or {}
        if ceiling.get("lines") is None:
            return "-"
        return f"{ceiling['with_peak']} of {ceiling['lines']}"
    if row == "files":
        files = column.get("files") or {}
        if files.get("assigned") is None:
            return "-"
        return f"{files['assigned']} of {files['of']}"
    if row == "above_truth":
        # Units above truth wait for the in-app engine on peaky's scale.
        value = None if inapp else _value(answer, row)
        return "-" if value is None else str(value)
    return _ratio(answer, row)


def set_table(name: str, reading: dict) -> list[str]:
    """One truth set's table, in Markdown."""
    inapp, live, archived = (reading.get(k) for k in ("inapp", "reference", "archived"))
    scorer = reading.get("scorer") or "its scorer"
    lines = [
        f"**Set {name}** ({scorer})",
        "",
        "| | in-app engine, live | reference, live | reference, archived |",
        "|---|---|---|---|",
    ]
    for key, label in ROWS:
        if key == "ceiling":
            both = cell(inapp or live, key)
            lines.append(f"| {label} | {both} | {both} | - |")
            continue
        lines.append(
            f"| {label} | {cell(inapp, key, inapp=True)} | {cell(live, key)} "
            f"| {cell(archived, key)} |"
        )
    facts = (inapp or {}).get("ledger") or {}
    if facts:
        lines.append("")
        lines.append(
            f"In-app ledger: {facts['rows']} of {facts['batch_peaks']} batch peaks read a "
            f"formula; {facts['shared_readings']} reading(s) sit on two or more batch "
            f"peaks ({facts['on_shared']} peaks), each read as a row of its own (MAS-1732)."
        )
    for key, label in (
        ("inapp", "in-app"),
        ("reference", "live reference"),
        ("archived", "archived"),
    ):
        column = reading.get(key) or {}
        if column.get("error"):
            lines.append(f"- {label}: not read: {column['error']}")
        elif column.get("why"):
            lines.append(f"- {label}: {column['why']}")
        if column.get("note") and not column.get("error"):
            lines.append(f"- {label}: {column['note']}")
    return lines


NOTES = (
    "Each scorer is the hand-over's, at its pinned hash, by its own definitions. "
    "The live columns are compared at level 4 or above, each engine on its own scale. "
    "The tier rows are not equivalent: Mascope's batch tier needs a weighted majority "
    "of the files, the reference's merged tier is the best any file gave. Units above "
    "truth read `-` for the in-app engine until its levels are on peaky's scale "
    "(MAS-1634). The archived column checks the scorer and is never the bar for the "
    "in-app engine. Truth lines with a peak on the bench are the ceiling for both "
    "engines, counted within each scorer's match window."
)


#: The words the section prints of its own, whatever the readings: the
#: bench's wording, never a set's. ``run.py`` gives them to the scrub as the
#: card's own, so a private label that shares one (a set described as the
#: hand-over's) does not refuse every truth card.
VOCABULARY = frozenset(
    word.lower()
    for text in [
        NOTES,
        "## Truth sets Set its scorer in-app engine, live reference, live "
        "reference, archived in-app live reference archived not read",
        "In-app ledger: of batch peaks read a formula; reading(s) sit on two or "
        "more batch peaks, each read as a row of its own",
        # A column not read, in :class:`TruthError`'s words.
        "the scorer exited run.log has its last line; of the scorer's pinned "
        "file(s) changed since init run.log names them; the scorer did not end "
        "within min; the scorer's answer is not JSON run.log says why; the "
        "reference's environment is not installed bench reference",
    ]
    + [label for _, label in ROWS]
    for word in re.split(r"[^A-Za-z0-9]+", text)
    if word
)


def section(readings: dict[str, dict]) -> str:
    """The truth card's section: one table per truth set, then the notes."""
    lines = ["## Truth sets", ""]
    for name in readings:
        lines += set_table(name, readings[name]) + [""]
    lines.append(NOTES)
    return "\n".join(lines) + "\n"
