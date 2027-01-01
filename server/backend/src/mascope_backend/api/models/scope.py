"""
The scope: what a view of the data is about, as one JSON document.

A scope is the unit of viewing beside the batch, the unit of analysis
(``docs/dev/time_scopes.md``, section 4.1 and decision 1): this batch, a
window inside it, a range across batches, or the live present. It owns no
results; it names the batches whose ledgers a view reads::

    {
        "v": 1,
        "instruments": ["<instrument_id>"],
        "modes": ["<ionization_mode_id>", "..."],
        "polarity": null,
        "range": {"kind": "window", "batch": "<sample_batch_id>",
                  "t0": "...", "t1": "..."},
        "tz": "instrument"
    }

The four kinds of ``range`` are all accepted here, so a client's schema is
final from the first route that takes a scope (the figure route,
``POST /api/figures``). The routes serve ``batch`` and ``window`` now;
``range`` arrives with the rollups of phase 2 and ``now`` with phase 4, and
until then a route answers either with 501 (:data:`NOT_SERVED`).
"""

import zoneinfo
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


#: The version of the scope document this server reads.
SCOPE_VERSION = 1

#: ``tz`` naming the instrument's acquisition zone (decision 8).
INSTRUMENT_TZ = "instrument"

#: The kinds no route serves yet, with what a refusal says of each: the
#: phase of ``docs/dev/time_scopes.md`` (section 7) that brings it.
NOT_SERVED = {
    "range": (
        "A range scope is not served yet: it arrives with phase 2 of the time "
        "scopes, the rollups across batches. Draw a batch or a window inside "
        "one meanwhile."
    ),
    "now": (
        "A now scope is not served yet: it arrives with phase 4 of the time "
        "scopes, following the instrument as files arrive. Draw a batch or a "
        "window inside one meanwhile."
    ),
}


def _utc(value: datetime) -> datetime:
    """A time in UTC; one without an offset is read as UTC, as the sample
    finder reads its time range."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class _Range(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BatchRange(_Range):
    """The batch: every sample of it, as a batch view shows it today."""

    kind: Literal["batch"]
    batch: str = Field(min_length=1, description="The batch's sample_batch_id.")


class WindowRange(_Range):
    """A window inside a batch: the samples whose start falls in
    ``[t0, t1)``. A sample's start is its file's start plus its own ``t0``,
    the rule the sample finder and the charts share."""

    kind: Literal["window"]
    batch: str = Field(min_length=1, description="The batch's sample_batch_id.")
    t0: datetime = Field(
        description="The window's start, inclusive. Without an offset, UTC."
    )
    t1: datetime = Field(
        description="The start the window stops before, exclusive; t0 or later. "
        "Without an offset, UTC."
    )

    @field_validator("t0", "t1", mode="after")
    @classmethod
    def _in_utc(cls, value: datetime) -> datetime:
        return _utc(value)

    @model_validator(mode="after")
    def _ordered(self) -> "WindowRange":
        if self.t0 > self.t1:
            raise ValueError("A window's t0 must not be later than its t1.")
        return self


class TimeRange(_Range):
    """A range across batches: the acquisition batches of the instruments and
    modes whose day meets ``[start, end)``. Not served yet (phase 2)."""

    kind: Literal["range"]
    start: datetime = Field(description="The range's start. Without an offset, UTC.")
    end: datetime = Field(description="The range's end. Without an offset, UTC.")

    @field_validator("start", "end", mode="after")
    @classmethod
    def _in_utc(cls, value: datetime) -> datetime:
        return _utc(value)

    @model_validator(mode="after")
    def _ordered(self) -> "TimeRange":
        if self.start > self.end:
            raise ValueError("A range's start must not be later than its end.")
        return self


class NowRange(_Range):
    """The live present: the last stretch of time, or the last samples,
    re-read as files arrive. Not served yet (phase 4)."""

    kind: Literal["now"]
    last: timedelta | None = Field(
        None,
        description="How far back from now, as an ISO 8601 duration (PT30M) or "
        "seconds.",
    )
    samples: int | None = Field(None, ge=1, description="How many samples back.")

    @model_validator(mode="after")
    def _one_of(self) -> "NowRange":
        if (self.last is None) == (self.samples is None):
            raise ValueError("A now range names exactly one of last and samples.")
        if self.last is not None and self.last <= timedelta(0):
            raise ValueError("A now range's last must be a positive duration.")
        return self


ScopeRange = Annotated[
    BatchRange | WindowRange | TimeRange | NowRange, Field(discriminator="kind")
]


class Scope(BaseModel):
    """What a view of the data is about (``docs/dev/time_scopes.md``, 4.1).

    ``instruments``, ``modes`` and ``polarity`` narrow the samples the range
    resolves to; each left empty or null keeps every one.
    """

    model_config = ConfigDict(extra="forbid")

    v: Literal[1] = Field(
        description="The version of the scope document; this server reads 1."
    )
    instruments: list[str] = Field(
        default_factory=list,
        max_length=1,
        description="The instrument, by instrument_id; empty for the batch's "
        "own. One at most: a scope spans one instrument (decision 9).",
    )
    modes: list[str] = Field(
        default_factory=list,
        description="The ionization modes (chemistries), by ionization_mode_id; "
        "empty for every one of them (decision 3).",
    )
    polarity: Literal["+", "-"] | None = Field(
        None,
        description="The polarity, + or -; null for both. A polarity-switching "
        "sample is of both.",
    )
    range: ScopeRange
    tz: str = Field(
        INSTRUMENT_TZ,
        description="The zone a figure shows times in: instrument, the "
        "instrument's acquisition zone (decision 8), or an IANA name.",
    )

    @field_validator("tz")
    @classmethod
    def _zone(cls, value: str) -> str:
        if value == INSTRUMENT_TZ:
            return value
        try:
            zoneinfo.ZoneInfo(value)
        # A zone area (Europe) is a directory, IsADirectoryError, and a
        # very long name OSError: neither is a ValueError pydantic wraps
        except (zoneinfo.ZoneInfoNotFoundError, ValueError, OSError) as e:
            raise ValueError(
                f"tz {value!r} is no time zone: give 'instrument' or an IANA "
                "name such as 'Europe/Helsinki' or 'UTC'."
            ) from e
        return value

    @field_validator("modes")
    @classmethod
    def _once(cls, value: list[str]) -> list[str]:
        """Each mode once, in the order first named."""
        return list(dict.fromkeys(value))
