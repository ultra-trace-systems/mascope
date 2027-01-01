"""How much of a pass's envelope work it has done before.

``profile_report.py`` says which functions a pass spends its time in; this
says how much of that time asks a question the pass has already answered.
It wraps the functions that predict an ion's lines (:data:`TARGETS`) and,
for each, counts:

- the calls, and the seconds inside them;
- the distinct questions: an ion (what the function is asked about) at a
  file (the resolving power its lines are resolved at). A call that repeats
  one is work an exact memo, kept through the pass, would not do again.
  Where the function has a memo already, the repeats that got past it are
  told apart by their time (:data:`WORKED_OUT`);
- the distinct ions, whatever the file, and for the ions asked at more than
  one file, how many got the same answer at every one: what sharing an
  answer between the files of a batch could save, and whether it could.

A file is told apart by what its resolving power reads at a few m/z
(:func:`fingerprint`), never by the object: two judgings of one sample may
hold two objects for one function.

The wrappers hash every call's arguments and answer, so the run is slower
than a timed one and its seconds are not a pass's: like ``perf.py
crossing``, it is a run of its own. The seconds are inclusive, and the
functions call one another (``predict_resolved_isotopes`` calls
``predict_isotopes`` and ``resolve_lines``), so the rows overlap and do not
add up.

Usage (from a checkout, ``MASCOPE_ENV`` naming a copy of the demo env)::

    uv run python tooling/assignment_perf/repeats.py whole BATCH OUT.json
    uv run python tooling/assignment_perf/repeats.py foldin BATCH OUT.json
    uv run python tooling/assignment_perf/repeats.py table OUT.json

``whole`` is **Assign batch** from nothing, ``foldin`` one arrival and its
pass on a copy ``perf.py whole`` left consistent. ``README.md`` beside this
file has the recipe.
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import hashlib
import importlib
import json
import os
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional


sys.path.insert(0, str(Path(__file__).resolve().parent))
import perf  # noqa: E402 - the sibling script, from its own directory


#: The m/z values a resolving power is read at to tell one file's from
#: another's.
PROBES = (150.0, 300.0, 450.0, 600.0)

#: A repeat that took this share of its question's first call, or more, was
#: worked out again; one under it was answered from a memo. Working an
#: envelope out takes milliseconds and reading a memo microseconds, so the
#: two sit far apart on either side of it.
WORKED_OUT = 0.25


def fingerprint(resolution: Any) -> Optional[tuple]:
    """What tells one file's resolving power from another's: its kind and
    what it reads at :data:`PROBES`. None for no resolving power."""
    if resolution is None:
        return None
    if not callable(resolution):
        return ("constant", float(resolution))
    values: list[Optional[float]] = []
    for mz in PROBES:
        try:
            values.append(round(float(resolution(mz)), 3))
        except (TypeError, ValueError, ArithmeticError):
            values.append(None)
    return (type(resolution).__name__, *values)


def digest(value: Any) -> int:
    """A value as one number: equal values give equal numbers. Arrays by
    their bytes, a dataclass by its fields, anything else by its ``repr``."""
    h = hashlib.blake2b(digest_size=8)
    _feed(h, value)
    return int.from_bytes(h.digest(), "big")


def _feed(h: Any, value: Any) -> None:
    tobytes = getattr(value, "tobytes", None)
    if tobytes is not None and hasattr(value, "dtype"):
        h.update(b"a")
        h.update(str(value.dtype).encode())
        h.update(tobytes())
    elif dataclasses.is_dataclass(value) and not isinstance(value, type):
        h.update(b"d")
        for f in dataclasses.fields(value):
            _feed(h, getattr(value, f.name))
    elif isinstance(value, (list, tuple)):
        h.update(b"l%d" % len(value))
        for item in value:
            _feed(h, item)
    elif isinstance(value, dict):
        h.update(b"m%d" % len(value))
        for key in sorted(value, key=repr):
            _feed(h, key)
            _feed(h, value[key])
    else:
        h.update(repr(value).encode())


# --- what each function is asked -------------------------------------------------
#
# Each key function takes a call's arguments and gives the ion it asks about
# (anything :func:`digest` reads) and the resolving power it asks at, or None
# where the answer depends on no file.


def _purity(formula: Any, purity: Any) -> Any:
    """The purity a labelled ion is predicted at: the one passed, else the
    one in effect; None for an ion with no labelled element, which reads
    none."""
    if "^" not in str(formula):
        return None
    if purity is not None:
        return purity
    from mascope_tools.composition.custom_elements import label_purity

    return label_purity("^N")


def _fine_structure(ion_formula, ion_charge, purity=None, threshold=None):
    return (ion_formula, ion_charge, _purity(ion_formula, purity), threshold), None


def _resolved(ion_formula, ion_charge, threshold, resolution, purity=None):
    return (
        ion_formula,
        ion_charge,
        threshold,
        _purity(ion_formula, purity),
    ), resolution


def _lines(
    predicted_mz,
    predicted_intensity,
    labels,
    resolution,
    floor,
    *,
    keep_under_floor=False,
):
    return (predicted_mz, predicted_intensity, floor, keep_under_floor), resolution


def _target_lines(ion_composition, ion_charge, resolution):
    return (sorted(dict(ion_composition).items()), ion_charge), resolution


def _finder_envelope(ion_formula, ion_charge, envelope_floor, scoring):
    return (ion_formula, ion_charge, envelope_floor), getattr(
        scoring, "resolution", None
    )


def _rule_envelope(ion_formula, abundance_floor, resolution=None):
    return (str(ion_formula or "").strip(), float(abundance_floor)), resolution


def _target_ions(target_compound, ionization_mechanisms, *, file_lines=None):
    ion = (
        str(getattr(target_compound, "target_compound_formula", "")).strip(),
        [getattr(m, "ionization_mechanism_id", None) for m in ionization_mechanisms],
    )
    return ion, getattr(file_lines, "resolution", None)


@dataclass(frozen=True)
class Target:
    """One function to count: where it lives, what a call asks
    (:data:`key`), and whether its answer is compared between files."""

    module: str
    name: str
    key: Callable[..., tuple[Any, Any]]
    what: str
    answer: bool = True


LINE_MODEL = "mascope_tools.composition.line_model"
TARGET_IONS = "mascope_backend.api.controllers.target.lib.compute.target_ions_compute"

TARGETS = (
    Target(LINE_MODEL, "predict_isotopes", _fine_structure, "an ion's fine structure"),
    Target(LINE_MODEL, "resolve_lines", _lines, "fine lines resolved at a file"),
    Target(
        LINE_MODEL,
        "predict_resolved_isotopes",
        _resolved,
        "an ion's envelope at a file (the finder's and the rules')",
    ),
    Target(
        "mascope_tools.composition.heuristic_filter",
        "_predicted_envelope",
        _finder_envelope,
        "the finder's envelope of a candidate",
    ),
    Target(
        "mascope_backend.api.new.peak_assignments.line_facts",
        "predicted_envelope",
        _rule_envelope,
        "the rules' envelope of a row, asked through the pass's memo",
    ),
    Target(TARGET_IONS, "ion_lines", _target_lines, "a target ion's lines at a file"),
    Target(
        TARGET_IONS,
        "generate_target_ions_from_composition",
        _target_ions,
        "a compound's target ions at a file (the seeded measurement)",
        answer=False,
    ),
)


# --- the count ---------------------------------------------------------------------


@dataclass
class Tally:
    """One function's calls: how many, how long, and which of them asked a
    question asked before."""

    #: Whether the answers are compared between files (:class:`Target`).
    compared: bool = True
    calls: int = 0
    seconds: float = 0.0
    #: Per (ion, file): the seconds its first call took.
    asked: dict = field(default_factory=dict)
    repeat_calls: int = 0
    repeat_s: float = 0.0
    #: The repeats that were worked out again: they took at least
    #: :data:`WORKED_OUT` of what the question's first call took. The rest
    #: were answered by a memo the function already has.
    again_calls: int = 0
    again_s: float = 0.0
    #: Calls that asked of an ion already asked, at a file it was not yet
    #: asked at: what the files of a batch could share, were the answer one.
    other_file_calls: int = 0
    other_file_s: float = 0.0
    #: Per ion, the answer's digest at each file it was asked at.
    answers: dict = field(default_factory=dict)

    def count(self, ion: int, file: Optional[int], took: float, answer: Any) -> None:
        self.calls += 1
        self.seconds += took
        at = self.answers.setdefault(ion, {})
        key = (ion, file)
        first = self.asked.get(key)
        if first is not None:
            self.repeat_calls += 1
            self.repeat_s += took
            if took >= WORKED_OUT * first:
                self.again_calls += 1
                self.again_s += took
        else:
            self.asked[key] = took
            if at:
                self.other_file_calls += 1
                self.other_file_s += took
        if file not in at:
            at[file] = answer

    def row(self) -> dict:
        """The tally as the output keeps it."""
        several = [at for at in self.answers.values() if len(at) > 1]
        same = sum(1 for at in several if len(set(at.values())) == 1)
        return {
            "calls": self.calls,
            "seconds": self.seconds,
            "questions": len(self.asked),
            "ions": len(self.answers),
            "files": len({file for _, file in self.asked}),
            "repeat_calls": self.repeat_calls,
            "repeat_s": self.repeat_s,
            "again_calls": self.again_calls,
            "again_s": self.again_s,
            "other_file_calls": self.other_file_calls,
            "other_file_s": self.other_file_s,
            "ions_at_several_files": len(several),
            "ions_with_one_answer": same if self.compared else None,
        }


class Audit:
    """The tallies, and the files the calls asked at."""

    def __init__(self) -> None:
        self.tallies: dict[str, Tally] = {}
        self._files: dict[Any, int] = {}
        self._by_object: dict[int, Optional[int]] = {}
        #: The resolving powers seen, kept alive so no other object takes
        #: the id one was read under.
        self._held: list[Any] = []
        self._lock = threading.Lock()

    def file_of(self, resolution: Any) -> Optional[int]:
        """The file a resolving power is: a number per distinct
        :func:`fingerprint`, None for none."""
        if resolution is None:
            return None
        known = self._by_object.get(id(resolution), -1)
        if known != -1:
            return known
        self._held.append(resolution)
        print_of = fingerprint(resolution)
        index = self._files.setdefault(print_of, len(self._files))
        self._by_object[id(resolution)] = index
        return index

    def wrap(self, target: Target, real: Callable) -> Callable:
        tally = self.tallies.setdefault(
            f"{target.module}.{target.name}", Tally(compared=target.answer)
        )

        def counted(*args: Any, **kwargs: Any) -> Any:
            t0 = time.perf_counter()
            result = real(*args, **kwargs)
            took = time.perf_counter() - t0
            try:
                ion, resolution = target.key(*args, **kwargs)
                asked, answer = digest(ion), digest(result) if target.answer else 0
            except Exception:  # noqa: BLE001 - a call this cannot read is still a call
                asked, resolution, answer = -1, None, 0
            with self._lock:
                tally.count(asked, self.file_of(resolution), took, answer)
            return result

        counted.__wrapped__ = real  # type: ignore[attr-defined]
        counted.__name__ = getattr(real, "__name__", target.name)
        return counted

    def install(self) -> None:
        """Count every target, wherever a module holds its name: a module
        that imported the function holds a name of its own for it."""
        for target in TARGETS:
            module = importlib.import_module(target.module)
            real = getattr(module, target.name, None)
            if real is None:
                raise SystemExit(
                    f"{target.module}.{target.name} is gone: update TARGETS in repeats.py."
                )
            counted = self.wrap(target, real)
            for holder in list(sys.modules.values()):
                name = getattr(holder, "__name__", "")
                if not name.startswith("mascope"):
                    continue
                for attribute, value in list(vars(holder).items()):
                    if value is real:
                        setattr(holder, attribute, counted)

    def rows(self) -> list[dict]:
        what = {f"{t.module}.{t.name}": t.what for t in TARGETS}
        return [
            {"function": name, "what": what.get(name), **tally.row()}
            for name, tally in self.tallies.items()
        ]


# --- the runs -----------------------------------------------------------------------


async def run(use: str, sample_batch_id: str, out: str) -> None:
    """One pass with every target counted: **Assign batch** from nothing
    (``whole``), or one arrival and the pass after it (``foldin``)."""
    from mascope_backend.api.new.peak_assignments import batch_stages, service  # noqa: F401
    from mascope_backend.db import configure_database_engine

    await configure_database_engine()
    audit = Audit()
    audit.install()
    result = {
        "use": f"repeats, {use}",
        "n": await perf._batch_size(sample_batch_id),
        **perf._environment(),
    }
    if use == "foldin":
        result["sample"], result["landing"] = await perf.arrive(sample_batch_id)
    t0 = time.perf_counter()
    result["pass"] = await perf.run_pass(
        sample_batch_id, fold="always" if use == "whole" else "auto"
    )
    result["pass_s"] = time.perf_counter() - t0
    result["repeats"] = audit.rows()
    Path(out).write_text(json.dumps(result, indent=1, default=str))
    print(render(result), flush=True)
    if why := perf.refusal(result):
        raise SystemExit(f"Not a measurement: {why}.")


def _n(value: Optional[float]) -> str:
    return "-" if value is None else f"{value:,.0f}"


def _s(value: Optional[float]) -> str:
    return "-" if value is None else f"{value:,.1f}"


def _share(part: float, whole: float) -> str:
    return "-" if not whole else f"{100 * part / whole:.0f} %"


def render(result: dict) -> str:
    """The count as Markdown, the function with the most seconds first."""
    lines = [
        f"**{result.get('use')}**, N = {result.get('n')}, commit "
        f"`{result.get('commit')}`, the pass {result.get('pass_s', 0):,.0f} s "
        "with the counting in it",
        "",
        "| function | calls | s inside | distinct (ion, file) | calls that repeat one | their s "
        "| of them worked out again | their s "
        "| distinct ions | files | calls for an ion answered at another file | their s "
        "| ions asked at several files | of them one answer at all |",
        "| -- | -- | -- | -- | -- | -- | -- | -- | -- | -- | -- | -- | -- | -- |",
    ]
    for r in sorted(result.get("repeats") or [], key=lambda r: -r["seconds"]):
        name = r["function"].rsplit(".", 2)
        same = r.get("ions_with_one_answer")
        lines.append(
            f"| `{'.'.join(name[-2:])}` | {_n(r['calls'])} | {r['seconds']:,.1f} "
            f"| {_n(r['questions'])} "
            f"| {_n(r['repeat_calls'])} ({_share(r['repeat_calls'], r['calls'])}) "
            f"| {r['repeat_s']:,.1f} ({_share(r['repeat_s'], r['seconds'])}) "
            f"| {_n(r.get('again_calls'))} | {_s(r.get('again_s'))} "
            f"| {_n(r['ions'])} | {_n(r['files'])} "
            f"| {_n(r['other_file_calls'])} ({_share(r['other_file_calls'], r['calls'])}) "
            f"| {r['other_file_s']:,.1f} ({_share(r['other_file_s'], r['seconds'])}) "
            f"| {_n(r['ions_at_several_files'])} | "
            + (
                "not compared |"
                if same is None
                else f"{_n(same)} ({_share(same, r['ions_at_several_files'])}) |"
            )
        )
    return "\n".join(lines)


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("whole", "foldin"):
        p = sub.add_parser(name)
        p.add_argument("batch")
        p.add_argument("out")
    p = sub.add_parser("table", help="print a run's table again")
    p.add_argument("out")
    args = parser.parse_args(argv)
    if args.command == "table":
        print(render(json.loads(Path(args.out).read_text())))
        return
    if not os.environ.get("MASCOPE_ENV"):
        raise SystemExit("Set MASCOPE_ENV to the env this runs in: it writes there.")
    os.environ.setdefault("MASCOPE_PEAK_ASSIGNMENT", "1")
    asyncio.run(run(args.command, args.batch, args.out))


if __name__ == "__main__":
    sys.exit(main())
