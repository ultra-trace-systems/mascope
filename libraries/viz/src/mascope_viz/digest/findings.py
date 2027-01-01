"""A bundle's authored findings, and the check that keeps their numbers
honest (``docs/dev/visual_digest.md``, section 2.7).

The package computes, the author narrates, and the two are labelled. The
narrative is the author's, a person's or an agent's, written after the
build: :func:`attach` writes it into a bundle as ``findings.md``, under a
heading that says it is authored and names who wrote it, and draws the
report and the dashboard again, so that it is the report's Findings page
and the dashboard's lead. :func:`check` lists every number the narrative
says that the bundle's ``summary.json`` does not hold, within the rounding
the number is written to: for the author before handing the digest over,
and for the evaluation.

What :func:`check` reads as a number:

- a number as written, ``4,320``, ``0.75``, ``-1.2``, ``3.2e-5``,
  ``3.2 x 10^-5`` (with the ``^``: ``3 x 1000`` is 3 and 1000),
  ``1.2 million``; one followed by ``%`` or ``percent``
  also matches a fraction a hundred times smaller (``75 %`` is ``0.75``);
  a number without a sign matches a negative one too;
- an ISO date, ``2026-06-12``, with a time or not, which matches a time in
  ``summary.json`` that starts with it; both dates of a window
  ``2026-06-01..2026-06-07``;
- a time of day, ``14:00``, which matches such a time, or an hour
  (``hour_max`` 14);

and not: the digits of a name or a formula (``C10H16O3``, ``ion:ti0001``:
digits after a letter), a version's (``0.6.0`` past its first number), or
an ordered list's marker (``1.`` at the head of a line). A number written
to *d* decimals matches a value within half of the last place; an integer
with more than two significant digits, its trailing zeros too (``1,200``
matches 1,234). The numbers of ``summary.json`` are its values, and the
numbers, dates and times in its texts read the same way.
"""

import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..errors import VizError


if TYPE_CHECKING:
    from ..charts.spec import Figure
    from .build import Bundle


#: The file the findings are written to, in the bundle.
FILE = "findings.md"

#: The findings' heading, in ``findings.md``, the report and the dashboard.
HEADING = "Authored findings"

#: What the findings' label says after who wrote them.
LABEL = (
    "This narrative was written by a person or an agent, not computed by "
    "mascope-viz. The figures, the captions and summary.json are computed; "
    "every number here should be one summary.json holds."
)

#: The longest author's name taken.
AUTHOR_LENGTH = 200

#: The headings ``findings.md`` was written under: this version's, and the
#: one before it named no author.
_HEADS = (f"# {HEADING}\n\n", "# Findings\n\n")


# --- failures ------------------------------------------------------------------


class NotABundle(VizError):
    """A directory that holds no bundle: no ``manifest.json`` or
    ``summary.json`` that reads."""

    code = "not_a_bundle"

    def __init__(self, path: Path, why: str):
        self.path = path
        super().__init__(
            f"{path} is no digest bundle: {why}. Give the directory "
            "`mascope-viz digest` printed as its bundle."
        )

    def details(self) -> dict[str, Any]:
        return {"bundle": str(self.path)}


class NoFigures(VizError):
    """A bundle whose figure documents are not all there, so its report
    cannot be drawn again."""

    code = "no_figures"

    def __init__(self, path: Path, missing: list[str]):
        self.path = path
        self.missing = missing
        super().__init__(
            f"{path} holds no figure document of section(s) {', '.join(missing)} "
            "(figures/<id>.json), which the report is drawn from again: a bundle "
            "made by a mascope-viz before 2026-12 has none. Draw the digest again "
            "with `mascope-viz digest ... --findings PATH --author NAME`."
        )

    def details(self) -> dict[str, Any]:
        return {"bundle": str(self.path), "sections": self.missing}


class NoFindings(VizError):
    """A bundle with no ``findings.md`` to check."""

    code = "no_findings"

    def __init__(self, path: Path):
        self.path = path
        super().__init__(
            f"{path} holds no {FILE}: attach the findings with `mascope-viz "
            "digest findings BUNDLE PATH --author NAME`, or check a draft with "
            "`mascope-viz check-findings BUNDLE --findings PATH`."
        )

    def details(self) -> dict[str, Any]:
        return {"bundle": str(self.path)}


class InvalidFindings(VizError, ValueError):
    """Findings or an author's name that cannot be taken as given."""

    code = "invalid_findings"


# --- the file ------------------------------------------------------------------


def check_author(author: Any) -> str:
    """*author* as the findings' heading names it: one line of text, its
    ends stripped.

    :raises InvalidFindings: It is not text, is empty, holds a line break
        or a control character, or is longer than :data:`AUTHOR_LENGTH`.
    """
    if not isinstance(author, str):
        raise InvalidFindings(f"author={author!r} is not text")
    name = author.strip()
    if not name:
        raise InvalidFindings("the author's name is empty: name who wrote the findings")
    if any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise InvalidFindings(
            "the author's name holds a line break or a control character"
        )
    if len(name) > AUTHOR_LENGTH:
        raise InvalidFindings(
            f"the author's name is {len(name)} characters; at most {AUTHOR_LENGTH}"
        )
    return name


def lead(author: str | None) -> str:
    """What the label says first: who wrote the findings."""
    return f"Authored by {author}." if author else "Authored."


def label(author: str | None) -> str:
    """The line under the findings' heading: who wrote them, and that every
    number in them should be one ``summary.json`` holds."""
    return f"{lead(author)} {LABEL}"


def document(text: str, author: str | None = None) -> str:
    """``findings.md``: the heading, the label, then *text* as written."""
    return f"# {HEADING}\n\n> **{lead(author)}** {LABEL}\n\n{text.strip(chr(10))}\n"


def _split(written: str) -> tuple[int, str]:
    """``findings.md``'s head's line count and its narrative: the text
    under the heading and the label :func:`document` writes. A file
    written otherwise, by hand, is narrative whole."""
    for head in _HEADS:
        rest = written[len(head) :]
        if written.startswith(head) and rest.startswith("> **Authored"):
            lines = rest.split("\n")
            skipped = 0
            while skipped < len(lines) and lines[skipped].startswith(">"):
                skipped += 1
            while skipped < len(lines) and lines[skipped] == "":
                skipped += 1
            return head.count("\n") + skipped, "\n".join(lines[skipped:])
    return 0, written


def narrative(written: str) -> str:
    """``findings.md``'s narrative, without the heading and the label above
    it, which the report and the dashboard say themselves."""
    return _split(written)[1]


# --- attaching -----------------------------------------------------------------


def read_bundle(path: "str | Path") -> tuple[Path, dict[str, Any], dict[str, Any]]:
    """A bundle's directory, its manifest and its summary.

    :raises NotABundle: The directory holds no manifest or summary that
        reads.
    """
    path = Path(path)
    if not path.is_dir():
        raise NotABundle(path, "it is no directory")
    read = {}
    for name in ("manifest.json", "summary.json"):
        try:
            read[name] = json.loads((path / name).read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise NotABundle(path, f"it holds no {name}") from None
        except (ValueError, OSError) as e:
            raise NotABundle(path, f"its {name} does not read ({e})") from None
    manifest = read["manifest.json"]
    if not isinstance(manifest, dict) or not isinstance(manifest.get("sections"), list):
        raise NotABundle(path, "its manifest.json lists no sections")
    if not isinstance(read["summary.json"], dict):
        raise NotABundle(path, "its summary.json is no JSON object")
    return path, manifest, read["summary.json"]


def figures(path: Path, manifest: Mapping[str, Any]) -> dict[str, "Figure"]:
    """Each drawn section's figure, read from its document under
    ``figures/``.

    :raises NoFigures: A drawn section's document is missing.
    """
    from ..charts.spec import Figure

    drawn = [s["id"] for s in manifest["sections"] if s.get("status") == "drawn"]
    missing = [sid for sid in drawn if not (path / "figures" / f"{sid}.json").is_file()]
    if missing:
        raise NoFigures(path, missing)
    return {
        sid: Figure.from_json((path / "figures" / f"{sid}.json").read_bytes())
        for sid in drawn
    }


def attach(bundle: "str | Path", text: str, author: str | None = None) -> "Bundle":
    """Write *text* into *bundle* as its findings, and draw its report and
    its dashboard again, so that they lead with them.

    Findings already there are replaced. *text* may be a ``findings.md``
    as :func:`document` writes it, the bundle's own edited in place: its
    heading and label are replaced, not kept as narrative. The report and the dashboard are
    drawn as the bundle's were (its resolution, how the page loads
    plotly.js, static or not), from the figure documents under
    ``figures/``; one the build did not write is not written now.

    :param author: Who wrote them, which their heading names.
    :return: The bundle, its figures read back.
    :raises NotABundle: *bundle* is no bundle.
    :raises NoFigures: It holds no figure documents to draw the report from,
        as a bundle of a version before them; nothing is written.
    :raises InvalidFindings: *text* is not text, or *author* is no name.
    """
    from . import html, pdf
    from .build import Bundle, _dashboard, _report, _write_json

    if not isinstance(text, str):
        raise InvalidFindings("the findings are not text")
    if author is not None:
        author = check_author(author)
    path, manifest, summary = read_bundle(bundle)
    drawn = figures(path, manifest)

    # The bundle's own findings.md, edited in place, attaches as its narrative
    (path / FILE).write_text(document(narrative(text), author), encoding="utf-8")
    manifest["findings"] = {"file": FILE, "authored": True, "author": author}
    # The files as the build listed them when it drew the dashboard
    files = [
        f for f in manifest.get("files", []) if f not in (html.DASHBOARD, pdf.REPORT)
    ]
    if FILE not in files:
        files.insert(min(2, len(files)), FILE)
    manifest["files"] = files
    dashboard, report = manifest.get("dashboard"), manifest.get("report")
    if dashboard is not None:
        manifest["dashboard"] = _dashboard(
            Bundle(path, manifest, summary, drawn),
            plotlyjs=dashboard.get("plotlyjs") or "inline",
            static=bool(dashboard.get("static")),
            budget=manifest.get("budget") or html.BUDGET,
        )
        if manifest["dashboard"]["error"] is None:
            files.append(html.DASHBOARD)
    if report is not None:
        manifest["report"] = _report(
            Bundle(path, manifest, summary, drawn), report.get("dpi") or pdf.DPI
        )
        if manifest["report"]["error"] is None:
            files.append(pdf.REPORT)
    _write_json(path / "manifest.json", manifest)
    return Bundle(path=path, manifest=manifest, summary=summary, figures=drawn)


# --- the check -----------------------------------------------------------------

_MINUS = "-+\u2212"

#: A number, a date or a time, never after a letter, a digit, ``_`` or ``.``:
#: the digits of a name, a formula or a version's second part; but after
#: ``..``, the end of a window ``FROM..TO``.
_TOKEN = re.compile(
    r"(?:(?<![\w.])|(?<=\.\.))(?:"
    r"(?P<date>\d{4}-\d{2}-\d{2}"
    r"(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?)?)(?![\d:])"
    r"|(?P<time>\d{1,2}:\d{2})(?![\d:])"
    rf"|(?P<sign>[{_MINUS}])?"
    r"(?P<mantissa>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)"
    rf"(?:[eE](?P<exp>[{_MINUS}]?\d+)"
    rf"|\s?[x\u00d7]\s?10\^(?P<power>[{_MINUS}]?\d+))?"
    r"(?:\s(?P<scale>thousand|million|billion)\b)?"
    r"(?P<percent>\s?(?:%|percent\b))?"
    r")"
)

#: An ordered list's marker at the head of a line, which is no number.
_MARKER = re.compile(r"^(\s*)\d+[.)](?=\s)", re.M)

_SCALES = {"thousand": 3, "million": 6, "billion": 9}


@dataclass(frozen=True)
class Number:
    """A number, a date or a time the findings say.

    :ivar text: As written.
    :ivar kind: ``number``, ``date`` or ``time``.
    :ivar line: Its line in ``findings.md``, from 1.
    :ivar column: Its column on that line, from 1.
    :ivar excerpt: The line it is on, its ends stripped, at most 160
        characters.
    """

    text: str
    kind: str
    line: int
    column: int
    excerpt: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "kind": self.kind,
            "line": self.line,
            "column": self.column,
            "excerpt": self.excerpt,
        }


@dataclass
class Check:
    """What :func:`check` found.

    :ivar numbers: Every number, date and time the findings say, in order.
    :ivar missing: Those ``summary.json`` does not hold.
    """

    numbers: list[Number] = field(default_factory=list)
    missing: list[Number] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """Whether every number is one ``summary.json`` holds."""
        return not self.missing

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "n_numbers": len(self.numbers),
            "n_missing": len(self.missing),
            "missing": [number.to_dict() for number in self.missing],
        }


@dataclass(frozen=True)
class _Written:
    """A number as written: its value, the tolerance its rounding gives,
    whether it carries a sign and whether it is a percentage."""

    value: float
    tolerance: float
    signed: bool
    percent: bool


def _minus(text: str) -> str:
    return text.replace("\u2212", "-")


def _written(match: re.Match[str]) -> _Written:
    mantissa = match["mantissa"].replace(",", "")
    whole, _, decimals = mantissa.partition(".")
    exponent = int(_minus(match["exp"] or match["power"] or "0"))
    exponent += _SCALES.get(match["scale"] or "", 0)
    places = len(decimals)
    if not decimals and not match["exp"] and not match["power"]:
        # 1,200 is 12 rounded to hundreds; 100 is 10 rounded to tens
        digits = whole.lstrip("0")
        zeros = len(digits) - len(digits.rstrip("0"))
        significant = len(digits) - zeros
        places = -max(0, zeros - max(0, 2 - significant))
    value = float(Decimal(mantissa).scaleb(exponent))
    if match["sign"] and _minus(match["sign"]) == "-":
        value = -value
    return _Written(
        value=value,
        tolerance=0.5 * 10.0 ** (exponent - places),
        signed=bool(match["sign"]),
        percent=bool(match["percent"]),
    )


def _tokens(text: str) -> Iterator[re.Match[str]]:
    """The numbers, dates and times of *text*, an ordered list's markers
    left out."""
    blanked = _MARKER.sub(
        lambda m: m.group(1) + " " * (len(m.group(0)) - len(m.group(1))), text
    )
    yield from _TOKEN.finditer(blanked)


@dataclass
class _Held:
    """What ``summary.json`` holds: its numbers, and its dates and times
    as written."""

    numbers: list[float] = field(default_factory=list)
    moments: list[str] = field(default_factory=list)
    times: set[str] = field(default_factory=set)

    def add_text(self, text: str) -> None:
        for match in _tokens(text):
            if match["date"]:
                moment = match["date"].replace(" ", "T")
                self.moments.append(moment)
                self.numbers.append(float(moment[:4]))
            elif match["time"]:
                self.times.add(match["time"].zfill(5))
            else:
                self.numbers.append(_written(match).value)

    def add(self, value: Any) -> None:
        if isinstance(value, Mapping):
            for key, item in value.items():
                self.add_text(str(key))
                self.add(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                self.add(item)
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            self.numbers.append(float(value))
        elif isinstance(value, str):
            self.add_text(value)

    def holds_number(self, written: _Written) -> bool:
        targets = [(written.value, written.tolerance)]
        if written.percent:
            targets.append((written.value / 100, written.tolerance / 100))
        for value in self.numbers:
            # A number written without a sign is a size: -0.12 is 0.12 less
            held = value if written.signed else abs(value)
            for target, tolerance in targets:
                if abs(held - target) <= tolerance * (1 + 1e-9) + 1e-12 * abs(target):
                    return True
        return False

    def holds_moment(self, date: str) -> bool:
        written = date.replace(" ", "T")
        return any(moment.startswith(written) for moment in self.moments)

    def holds_time(self, time: str) -> bool:
        hour, minute = (int(part) for part in time.split(":"))
        padded = f"{hour:02d}:{minute:02d}"
        if padded in self.times or any(f"T{padded}" in m for m in self.moments):
            return True
        return minute == 0 and float(hour) in self.numbers


def check(text: str, summary: Mapping[str, Any], *, first_line: int = 1) -> Check:
    """Every number, date and time in *text* that *summary* does not hold
    (the module's docstring says how each is read and matched).

    :param text: The narrative.
    :param summary: ``summary.json``'s content.
    :param first_line: The line of ``findings.md`` *text* starts on, which
        the numbers' lines count from.
    """
    held = _Held()
    held.add(summary)
    lines = text.split("\n")
    found = Check()
    for match in _tokens(text):
        line = text.count("\n", 0, match.start())
        column = match.start() - (text.rfind("\n", 0, match.start()) + 1)
        if match["date"]:
            kind, ok = "date", held.holds_moment(match["date"])
        elif match["time"]:
            kind, ok = "time", held.holds_time(match["time"])
        else:
            kind, ok = "number", held.holds_number(_written(match))
        number = Number(
            text=match.group(0).strip(),
            kind=kind,
            line=first_line + line,
            column=column + 1,
            excerpt=lines[line].strip()[:160],
        )
        found.numbers.append(number)
        if not ok:
            found.missing.append(number)
    return found


def check_bundle(bundle: "str | Path", findings: "str | Path | None" = None) -> Check:
    """:func:`check` of a bundle's ``findings.md`` against its
    ``summary.json``; of the file *findings* instead when given, a draft
    not attached yet.

    :raises NotABundle: *bundle* is no bundle.
    :raises NoFindings: It holds no ``findings.md`` and *findings* is not
        given.
    """
    path, _, summary = read_bundle(bundle)
    source = Path(findings) if findings is not None else path / FILE
    if findings is None and not source.is_file():
        raise NoFindings(path)
    try:
        written = source.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise InvalidFindings(f"{source} does not read: {e}") from None
    head, text = _split(written)
    return check(text, summary, first_line=head + 1)
