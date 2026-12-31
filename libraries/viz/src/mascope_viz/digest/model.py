"""A digest: an ordered list of sections under a cover
(``docs/dev/visual_digest.md``, section 2.6).

A :class:`Section` is one chart kind with its parameters and a caption
template; a :class:`Digest` is a scope, its sections in reading order, a
:class:`Cover` that states the scope, and an optional authored narrative.
:func:`mascope_viz.digest.build` draws one into a bundle directory.

A caption is filled from its chart's summary and nothing else
(:func:`caption`): a template names summary fields, ``{n_samples}`` or
``{coverage_fraction:.0%}``, so every number a caption says is one the
bundle's ``summary.json`` holds. The narrative is the author's, written to
a file of its own and labelled as authored (section 2.7).
"""

import _string
import re
import string
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from ..data.scope import Scope


#: A section's id, as a file name takes it: the chart ids' alphabet.
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")

#: What a caption shows for a summary field with no value.
MISSING = "n/a"


@dataclass(frozen=True)
class Section:
    """One chart of a digest.

    :ivar chart_id: The chart kind it draws (:mod:`mascope_viz.charts.registry`).
    :ivar params: The chart's parameters, by name, as its ``build`` takes
        them; a parameter left out takes the chart's default.
    :ivar caption_template: Its caption, a :meth:`str.format` template over
        the chart's summary fields (:func:`caption`); None for none.
    :ivar id: The section's id, which its files are named by; the chart's
        id when not given. Two sections of one chart need ids of their own.
    """

    chart_id: str
    params: Mapping[str, Any] = field(default_factory=dict)
    caption_template: str | None = None
    id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.chart_id, str) or not _ID.match(self.chart_id):
            raise ValueError(f"chart_id={self.chart_id!r} is not a chart kind's id")
        if self.id is None:
            object.__setattr__(self, "id", self.chart_id)
        if not isinstance(self.id, str) or not _ID.match(self.id):
            raise ValueError(
                f"id={self.id!r} is not a name of letters, digits, '_', '.' and '-'"
            )
        if not isinstance(self.params, Mapping):
            raise ValueError(f"section {self.id}: params is not a mapping")
        object.__setattr__(self, "params", dict(self.params))
        if self.caption_template is not None and not isinstance(
            self.caption_template, str
        ):
            raise ValueError(f"section {self.id}: caption_template is not text")


@dataclass(frozen=True)
class Cover:
    """What a digest opens with: its title, a line on what it is for, and
    the section whose table states the scope.

    :ivar title: The digest's title (``Campaign digest``).
    :ivar about: What it is for, in a line.
    :ivar section: The id of the section drawn on the cover (the scope
        summary); None when no section is.
    """

    title: str
    about: str = ""
    section: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.title, str) or not self.title.strip():
            raise ValueError("a cover needs a title")
        if not isinstance(self.about, str):
            raise ValueError("cover.about is not text")

    def to_dict(self) -> dict[str, Any]:
        return {"title": self.title, "about": self.about, "section": self.section}


@dataclass(frozen=True)
class Digest:
    """A scope, its sections in reading order, and a cover.

    :ivar scope: What the digest is about: the scope its store was synced
        for. Its ``tz`` is the zone every chart is drawn in, and its names
        make the bundle's name (:func:`slug`).
    :ivar sections: The charts, in reading order; their ids are unique.
    :ivar cover: The title and the section that states the scope.
    :ivar findings: The authored narrative, Markdown, or None. It is
        written to ``findings.md`` labelled as authored, never mixed with
        the computed captions.
    :ivar recipe: The recipe the digest was made from, which the bundle's
        name carries; ``digest`` for one put together by hand.
    :ivar params: The recipe's parameters as resolved, which the manifest
        records.
    :ivar author: Who wrote the findings, a person's name or an agent's,
        which the findings' heading names; None says nothing of who.
    """

    scope: Scope
    sections: Sequence[Section]
    cover: Cover
    findings: str | None = None
    recipe: str = "digest"
    params: Mapping[str, Any] = field(default_factory=dict)
    author: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.scope, Scope):
            raise TypeError(f"scope is not a Scope: {self.scope!r}")
        sections = tuple(self.sections)
        if not sections:
            raise ValueError("a digest needs at least one section")
        if not all(isinstance(section, Section) for section in sections):
            raise TypeError("sections holds something that is not a Section")
        ids = [section.id for section in sections]
        twice = sorted({i for i in ids if ids.count(i) > 1})
        if twice:
            raise ValueError(
                f"section ids {', '.join(twice)} are used twice: give each "
                "section of one chart an id of its own"
            )
        object.__setattr__(self, "sections", sections)
        if not isinstance(self.cover, Cover):
            raise TypeError(f"cover is not a Cover: {self.cover!r}")
        if self.cover.section is not None and self.cover.section not in ids:
            raise ValueError(
                f"the cover's section {self.cover.section!r} is no section"
            )
        if self.findings is not None and not isinstance(self.findings, str):
            raise ValueError("findings is not text")
        if self.author is not None:
            from .findings import check_author

            if self.findings is None:
                raise ValueError("author names who wrote the findings: give findings")
            object.__setattr__(self, "author", check_author(self.author))
        if not isinstance(self.recipe, str) or not _ID.match(self.recipe):
            raise ValueError(f"recipe={self.recipe!r} is not a name")
        object.__setattr__(self, "params", dict(self.params))


# --- captions ----------------------------------------------------------------


class _SummaryFormatter(string.Formatter):
    """:meth:`str.format` over a summary's plain values: a field is a key,
    then ``[key]`` or ``[index]`` into what it holds. An attribute
    (``{a.b}``) is refused, so a template reaches the summary's values and
    nothing of the objects holding them. A missing value is
    :data:`MISSING`, whatever its format; a list of words is joined."""

    def get_field(self, field_name: str, args: Any, kwargs: Any) -> Any:
        first, rest = _string.formatter_field_name_split(field_name)
        if isinstance(first, int):
            raise ValueError(f"{{{field_name}}} is no summary field: name one")
        if first not in kwargs:
            raise KeyError(f"the summary has no field {first!r}")
        value = kwargs[first]
        for is_attribute, part in rest:
            if is_attribute:
                raise ValueError(
                    f"{{{field_name}}}: write a field's parts as [key], not .{part}"
                )
            if value is None:
                break
            try:
                value = value[part]
            except (KeyError, IndexError, TypeError):
                raise KeyError(
                    f"the summary's {first} has no [{part}] in {{{field_name}}}"
                ) from None
        return value, first

    def format_field(self, value: Any, format_spec: str) -> str:
        if value is None:
            return MISSING
        if isinstance(value, list) and all(
            isinstance(item, (str, int, float)) and not isinstance(item, bool)
            for item in value
        ):
            return ", ".join(format(item, format_spec) for item in value) or MISSING
        if isinstance(value, (dict, list)):
            raise ValueError("a caption cites a value, not a list or a mapping")
        return format(value, format_spec)

    def convert_field(self, value: Any, conversion: str | None) -> Any:
        if conversion is not None:
            raise ValueError("a caption field takes no !r, !s or !a")
        return value


_FORMATTER = _SummaryFormatter()


def caption(template: str, summary: Mapping[str, Any]) -> str:
    """*template* filled with the summary's fields, and nothing else.

    :raises KeyError: The template names a field the summary has not.
    :raises ValueError: The template names something that is not a field,
        or a value it cannot format.
    """
    return _FORMATTER.vformat(template, (), dict(summary))


# --- the bundle's name -------------------------------------------------------


#: The longest slug a bundle's name takes.
SLUG_LENGTH = 60


def _text(value: Any) -> str:
    """A scope field as words: a pattern by its source, a time as its date
    and clock time."""
    pattern = getattr(value, "pattern", None)
    if isinstance(pattern, str):
        return pattern
    if isinstance(value, pd.Timestamp):
        if value == value.normalize():
            return value.strftime("%Y-%m-%d")
        return value.strftime("%Y-%m-%dT%H%M")
    return str(value)


def slug(scope: Scope) -> str:
    """The part of a bundle's name that says what its scope is: the scope's
    names and bounds, in lower-case ASCII letters and digits joined by
    ``-``, at most :data:`SLUG_LENGTH` characters. ``scope-<key>`` when that
    leaves nothing."""
    parts: list[Any] = [scope.dataset]
    parts += list(scope.batches or ())
    parts += [scope.instrument, scope.mode, scope.collection]
    parts += [{"+": "positive", "-": "negative"}.get(scope.polarity or "", None)]
    parts += [scope.start, scope.end]
    text = " ".join(_text(part) for part in parts if part is not None)
    ascii_ = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    words = re.sub(r"[^a-z0-9]+", "-", ascii_.lower()).strip("-")
    words = words[:SLUG_LENGTH].rstrip("-")
    return words or f"scope-{scope.key}"
