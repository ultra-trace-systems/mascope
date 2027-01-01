"""
The sample filter, version 1: one JSON object that selects acquisition samples.

The same object is what the finder sends (``POST /api/samples/search`` and
``POST /api/samples/facets``), what the SDK sends, what the finder's
shareable state holds and what a batch built from a filter stores as its
recipe (``docs/dev/sample_filters_and_metadata.md``, section 4.1). It is
defined once, here, and nothing else parses one.

```json
{
  "v": 1,
  "datetime_utc": {"from": "2026-06-01T00:00:00Z", "to": null},
  "instrument": ["instrument-a", "instrument-b"],
  "chemistry": ["<chemistry key>"],
  "polarity": ["-"],
  "mz_range": {"covers": [100, 600]},
  "instrument_type": ["orbi"],
  "method": ["<method key>"],
  "ms2": {"precursor": {"mz": 137.096, "tolerance": 0.005}}
}
```

Every clause must hold; a list inside a clause is any-of. There is no
nesting in version 1. ``v`` is required and must be 1: a filter of a version
this server does not speak is refused, never read as the nearest one it does,
and so is a clause it does not know. The ``metadata`` clause of the note is
phase 2 and is refused with a message saying so until it is built.

``ms2`` reads the sample's MS2 groups, in one of two forms:
``{"has": true}`` or ``{"has": false}``, whether it has any, and
``{"precursor": {"mz", "tolerance", "activation_kind", "nce"}}``, whether it
has one whose parent peak m/z is within ``tolerance`` of ``mz``, optionally of
one activation kind and in an NCE range ``[low, high]``. ``tolerance`` [Th]
has no default.

**Every facet bucket has a clause that selects it.** The facets
(``POST /api/samples/facets``) count the samples per value of each clause,
and each bucket's value, sent back as a clause, finds exactly its samples:

- a ``datetime_utc`` month by its range ``{"from": <first of the month>,
  "to": <first of the next>}``;
- an ``instrument``, ``instrument_type`` or ``method`` bucket by its key, the
  method's ``""`` included (no method name);
- a ``chemistry`` or ``polarity`` bucket by its value, the null one by a null
  in the list (no chemistry, no polarity);
- an ``mz_range`` bucket by ``{"rounded": [low, high]}``, its two ends as the
  facet rounds them, and its null bucket by ``{"none": true}`` (no range);
- an ``ms2`` bucket by ``{"has": <its value>}``.

The step the m/z facet rounds to, :data:`MZ_FACET_STEP`, is part of version 1:
a stored ``rounded`` clause means what that step says.

Each value is normalised as it is read, so two spellings of one filter dump
to the same JSON (:meth:`SampleFilter.canonical`), the JSON a recipe is
stored and compared as:

- instrument names folded as :func:`~mascope_backend.method_keys.instrument_key`
  folds them, and method names keyed as
  :func:`~mascope_backend.method_keys.method_key` keys them;
- each chemistry key's mechanism ids trimmed and put in
  :func:`~mascope_backend.method_keys.chemistry_key`'s order;
- a time given in UTC, whatever offset it was written with; one written
  without an offset is read as UTC;
- every list sorted, each value once, a null last;
- a clause that selects everything left out: one that is null, and a time
  range open at both ends.

Spelling is all it folds. Two filters that differ beyond it stay two JSON
objects, even where the samples at hand happen to give them the same answer.
"""

from datetime import datetime, timezone
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from mascope_backend.api.lib.datetimes import as_utc
from mascope_backend.method_keys import chemistry_key, instrument_key, method_key


#: The grammar version this server reads and writes.
FILTER_VERSION = 1

#: Clauses the note's grammar names that this server does not evaluate yet,
#: each with the message a filter naming it is refused with. Refused rather
#: than ignored: a filter that silently dropped a clause would select more
#: than its author asked for, and a batch would store that as its recipe.
NOT_YET = {
    "metadata": (
        "The 'metadata' clause is not available yet: acquisition metadata "
        "cannot be filtered on in filter version 1 on this server. Remove the "
        "clause, or filter on the built-in clauses."
    ),
}

#: The m/z an end of a sample's range is rounded to, half up, in the
#: ``mz_range`` facet, and the step a ``rounded`` clause's ends lie on. Part of
#: filter version 1: a stored ``rounded`` clause means what this step says, so
#: changing it is a change of grammar, a new version, not a new default.
MZ_FACET_STEP = 10.0

#: The instrument classes ``sample_file.instrument_type`` holds.
InstrumentType = Literal["orbi", "tof"]

#: An m/z bound: finite and not negative.
_MzBound = Annotated[float, Field(ge=0, allow_inf_nan=False)]

#: A normalised collision energy: finite.
_Nce = Annotated[float, Field(allow_inf_nan=False)]


def _sorted_once(values: list[str]) -> list[str]:
    """The values sorted, each once: a list's order and repeats select nothing."""
    return sorted(set(values))


def _sorted_once_null_last(values: list[str | None]) -> list[str | None]:
    """The values sorted, each once, a null kept and put last."""
    named = _sorted_once([value for value in values if value is not None])
    return named + [None] if None in values else named


def _on_the_step(value: float) -> bool:
    """Whether an m/z is a multiple of :data:`MZ_FACET_STEP`."""
    return (value / MZ_FACET_STEP).is_integer()


class _Clause(BaseModel):
    """A clause that is an object: closed, so a misspelt key is refused."""

    model_config = ConfigDict(extra="forbid")


class DatetimeRange(_Clause):
    """The half-open time range ``[from, to)`` a sample's start falls in.

    A sample's start is its file's start (``sample_file.datetime_utc``) until
    files are split into windows; then it is the window's start, the file's
    start plus ``t0`` (decision 17 of the note), and the clause keeps its name.
    Either end may be left out or null: ``to: null`` is "and onwards", which
    is what makes a refreshed batch's recipe useful. Relative ranges ("the
    last 30 days") are not part of the grammar: under a refresh that only
    appends they would only ever accumulate.
    """

    from_: datetime | None = Field(
        None,
        alias="from",
        description=(
            "The earliest start, inclusive. A time without an offset is read as UTC."
        ),
    )
    to: datetime | None = Field(
        None,
        description=(
            "The start the range stops before, exclusive; null for no end. A "
            "time without an offset is read as UTC."
        ),
    )

    @field_validator("from_", "to", mode="after")
    @classmethod
    def _read_as_utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        try:
            return as_utc(value).astimezone(timezone.utc)
        except OverflowError as exc:
            # Pydantic lets anything but a ValueError through as it is: a
            # request would answer 500, and reading a recipe would raise.
            raise ValueError(
                f"{value.isoformat()} falls outside the years 1 to 9999 once "
                "given in UTC"
            ) from exc

    @model_validator(mode="after")
    def _ordered(self) -> "DatetimeRange":
        if self.from_ is not None and self.to is not None and self.to <= self.from_:
            raise ValueError(
                "'to' must be later than 'from': the range is half-open, [from, to)"
            )
        return self


#: The forms of an ``mz_range`` clause.
_MZ_FORMS = ("covers", "overlaps", "rounded", "none")


class MzRange(_Clause):
    """The m/z range the sample reads, in one of four forms.

    A sample's range is the m/z it reads: its scan stream's scan ranges where
    it reads one, else its file's (``sample_view.mz_min``, ``mz_max``).
    ``covers`` and ``overlaps`` compare it with a range, both closed;
    ``rounded`` compares its ends as the ``mz_range`` facet rounds them, so a
    facet bucket selects its own samples; ``none`` finds the samples with no
    range, the facet's null bucket. A sample with no range matches none of
    the first three.
    """

    covers: tuple[_MzBound, _MzBound] | None = Field(
        None,
        description=(
            "[low, high]: the sample's range contains it, from at or below "
            "low to at or above high."
        ),
    )
    overlaps: tuple[_MzBound, _MzBound] | None = Field(
        None,
        description=(
            "[low, high]: the sample's range and this one share at least one "
            "m/z, an end included."
        ),
    )

    rounded: tuple[_MzBound, _MzBound] | None = Field(
        None,
        description=(
            "[low, high]: the sample's ends, each rounded half up to the "
            f"nearest {MZ_FACET_STEP:g} as the mz_range facet rounds them, are "
            f"low and high. Both must be multiples of {MZ_FACET_STEP:g}."
        ),
    )
    none: Literal[True] | None = Field(
        None,
        description="true: the sample has no m/z range. Only true is accepted.",
    )

    @field_validator("none", mode="before")
    @classmethod
    def _true_itself(cls, value: Any) -> Any:
        # The literal alone would read 1 as true.
        if value is not None and value is not True:
            raise ValueError("mz_range.none takes true alone")
        return value

    @model_validator(mode="after")
    def _one_form(self) -> "MzRange":
        given = [form for form in _MZ_FORMS if getattr(self, form) is not None]
        if len(given) != 1:
            raise ValueError(
                "mz_range takes exactly one of 'covers', 'overlaps' and "
                "'rounded', each [low, high], and 'none', true"
            )
        if given[0] == "none":
            return self
        low, high = getattr(self, given[0])
        if high < low:
            raise ValueError(f"mz_range.{given[0]} is [low, high]: high is below low")
        if given[0] == "rounded" and not (_on_the_step(low) and _on_the_step(high)):
            raise ValueError(
                f"mz_range.rounded takes ends on the facet's step of "
                f"{MZ_FACET_STEP:g}: each end must be a multiple of "
                f"{MZ_FACET_STEP:g}"
            )
        return self

    @property
    def form(self) -> tuple[str, tuple[float, float] | None]:
        """Which form, and its ``[low, high]``; none for ``none``."""
        for form in _MZ_FORMS:
            value = getattr(self, form)
            if value is not None:
                return form, None if form == "none" else value
        raise AssertionError("an mz_range has one form")  # pragma: no cover


class Ms2Precursor(_Clause):
    """A precursor a sample's MS2 groups are searched for.

    A group matches when its parent peak m/z is within ``tolerance`` of
    ``mz``, both ends included, and, where they are given, its activation
    kind is the one named and its NCE is in the range.
    """

    mz: float = Field(
        gt=0, allow_inf_nan=False, description="The precursor's m/z, above 0."
    )
    tolerance: float = Field(
        ge=0,
        allow_inf_nan=False,
        description=(
            "How far a group's parent peak m/z may lie from 'mz' [Th], either "
            "side, the ends included. Required: there is no default."
        ),
    )
    activation_kind: str | None = Field(
        None,
        description=(
            "The group's activation kind, compared as the inventory stores it: "
            "'hcd', or 'cid@hcd' for a chained one."
        ),
    )
    nce: tuple[_Nce, _Nce] | None = Field(
        None,
        description=(
            "[low, high]: the group's NCE is in this range, both ends "
            "included. A group with no one NCE matches no range."
        ),
    )

    @model_validator(mode="after")
    def _ordered_nce(self) -> "Ms2Precursor":
        if self.nce is not None and self.nce[1] < self.nce[0]:
            raise ValueError("ms2.precursor.nce is [low, high]: high is below low")
        return self


class Ms2(_Clause):
    """The sample's MS2 groups, in one of two forms.

    A sample's groups are its file's, in its polarity, whose span meets its
    window, as the samples listing counts them (``ms2_group_count``). A TOF
    sample has none.
    """

    has: bool | None = Field(
        None,
        description=(
            "true: the sample has at least one MS2 group; false: it has none."
        ),
    )
    precursor: Ms2Precursor | None = Field(
        None, description="The sample has an MS2 group of this precursor."
    )

    @model_validator(mode="after")
    def _one_form(self) -> "Ms2":
        given = [
            form for form in ("has", "precursor") if getattr(self, form) is not None
        ]
        if len(given) != 1:
            raise ValueError("ms2 takes exactly one of 'has' and 'precursor'")
        return self


class SampleFilter(BaseModel):
    """A versioned predicate over acquisition samples (version 1).

    Every clause given must hold; a list inside a clause is any-of. A clause
    left out, or null, selects everything, and so does a time range open at
    both ends; neither is kept. An empty list is refused rather
    than read as "nothing": a list emptied by mistake would otherwise make a
    batch's recipe select no sample, for good.
    """

    model_config = ConfigDict(extra="forbid")

    v: Literal[1] = Field(
        description="The grammar version; this server reads version 1 only."
    )
    datetime_utc: DatetimeRange | None = Field(
        None, description="The sample's start, in the half-open range [from, to)."
    )
    instrument: list[str] | None = Field(
        None,
        min_length=1,
        description=(
            "Instrument names, compared as the instrument key: trimmed and "
            "lower case, so one instrument recorded in two spellings is one."
        ),
    )
    chemistry: list[str | None] | None = Field(
        None,
        min_length=1,
        description=(
            "Chemistry keys: a mode's ionization mechanism ids, sorted and "
            "joined with commas; spaces around an id are ignored. Every "
            "ionization mode of that chemistry selects, whatever it is named. "
            "A null selects the samples with no chemistry: no ionization "
            "mode, or one that names no mode."
        ),
    )
    polarity: list[Literal["+", "-"] | None] | None = Field(
        None,
        min_length=1,
        description=("The sample's polarity; a null selects the samples with none."),
    )
    mz_range: MzRange | None = Field(
        None,
        description=(
            "The m/z range the sample reads: one that covers or overlaps a "
            "range, its ends rounded as the facet rounds them, or none."
        ),
    )
    instrument_type: list[InstrumentType] | None = Field(
        None, min_length=1, description="The instrument class, 'orbi' or 'tof'."
    )
    method: list[str] | None = Field(
        None,
        min_length=1,
        description=(
            "Method keys: the acquisition method's file name without its "
            "directory, case folded. A path is keyed as its file name. The "
            "empty key selects the samples whose file records no method name, "
            "or one the instrument reports for every acquisition."
        ),
    )
    ms2: Ms2 | None = Field(
        None,
        description=(
            "The sample's MS2 groups: whether it has any, or one of a precursor."
        ),
    )

    @model_validator(mode="before")
    @classmethod
    def _refuse_clauses_not_built(cls, data: Any) -> Any:
        if isinstance(data, dict):
            for clause, message in NOT_YET.items():
                if clause in data:
                    raise ValueError(message)
        return data

    @field_validator("datetime_utc", mode="after")
    @classmethod
    def _drop_an_open_range(cls, value: DatetimeRange | None) -> DatetimeRange | None:
        if value is not None and value.from_ is None and value.to is None:
            return None
        return value

    @field_validator("instrument", mode="after")
    @classmethod
    def _instrument_keys(cls, values: list[str] | None) -> list[str] | None:
        if values is None:
            return None
        if any(not value.strip() for value in values):
            raise ValueError("an instrument name cannot be blank")
        return _sorted_once([instrument_key(value) for value in values])

    @field_validator("chemistry", mode="after")
    @classmethod
    def _chemistry_keys(
        cls, values: list[str | None] | None
    ) -> list[str | None] | None:
        if values is None:
            return None
        return _sorted_once_null_last(
            [
                None
                if value is None
                else chemistry_key(
                    [mechanism.strip() for mechanism in value.split(",")]
                )
                for value in values
            ]
        )

    @field_validator("method", mode="after")
    @classmethod
    def _method_keys(cls, values: list[str] | None) -> list[str] | None:
        if values is None:
            return None
        return _sorted_once([method_key(value) for value in values])

    @field_validator("polarity", mode="after")
    @classmethod
    def _polarities(cls, values: list[str | None] | None) -> list[str | None] | None:
        return None if values is None else _sorted_once_null_last(values)

    @field_validator("instrument_type", mode="after")
    @classmethod
    def _once_each(cls, values: list[str] | None) -> list[str] | None:
        return None if values is None else _sorted_once(values)

    def canonical(self) -> dict:
        """The filter as JSON: what a recipe stores and a client gets back.

        Normalised (the module's docstring), with every clause left out that
        selects everything.
        """
        return self.model_dump(mode="json", by_alias=True, exclude_none=True)
