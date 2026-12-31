"""
The figure route's body and answer (``POST /api/figures``).

A chart kind of the visual digests (``mascope_viz.charts``), a scope
(:mod:`.scope`) and the kind's parameters in; the Figure spec with its binned
data and a provenance block out (``docs/dev/time_scopes.md``, section 4.4,
and ``docs/dev/visual_digest.md``, section 2.8).
"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from mascope_backend.api.models.scope import Scope


#: The chart kinds the route draws: the species charts of phase 1, which a
#: day's two compact series feed (``docs/dev/time_scopes.md``, section 7).
FIGURE_KINDS = ("species_series", "diurnal", "period_boxes")

FigureKind = Literal["species_series", "diurnal", "period_boxes"]

#: A chart kind's parameters the scope gives instead: its window and its zone.
SCOPE_PARAMS = {
    "start": "range.t0",
    "end": "range.t1",
    "tz": "tz",
}


class FigureBody(BaseModel):
    """What to draw, over which scope."""

    model_config = ConfigDict(extra="forbid")

    kind: FigureKind = Field(
        description="The chart kind: species_series, diurnal or period_boxes "
        "(mascope_viz.charts.registry describes each)."
    )
    scope: Scope = Field(
        description="What the figure is about: a batch, or a window inside one."
    )
    params: dict[str, Any] = Field(
        default_factory=dict,
        description="The chart kind's parameters, by name (species, layout, "
        "cadence, normalise, ...); left out, its defaults. Not its window or "
        "zone, which the scope gives.",
    )

    @model_validator(mode="after")
    def _kind_params(self) -> "FigureBody":
        """Each parameter is one the kind takes, and none is the scope's."""
        from mascope_viz.charts import registry

        taken = {param.name for param in registry.get(self.kind).params}
        for name in self.params:
            if name in SCOPE_PARAMS:
                raise ValueError(
                    f"params.{name} is the scope's: give it as scope."
                    f"{SCOPE_PARAMS[name]}."
                )
            if name not in taken:
                offered = ", ".join(sorted(taken - set(SCOPE_PARAMS)))
                raise ValueError(
                    f"{self.kind} takes no parameter {name!r}; it takes {offered}."
                )
        return self


class FigureResult(BaseModel):
    """A drawn figure and where its numbers come from."""

    figure: dict[str, Any] = Field(
        description="The Figure spec, figure_spec_version 1, with its binned "
        "data: what mascope_viz.charts.Figure.to_dict writes and every renderer "
        "draws."
    )
    provenance: dict[str, Any] = Field(
        description="Which build and which records produced it: the provenance "
        "block (deployment, Mascope version, engine versions, the dataset and "
        "batch), and the batch, its ledger run and engine, the scope's window, "
        "the bin width and the normalisation drawn."
    )


class FigureResponse(BaseModel):
    """The figure route's answer."""

    message: str = Field(description="What was drawn, for a person.")
    data: FigureResult
