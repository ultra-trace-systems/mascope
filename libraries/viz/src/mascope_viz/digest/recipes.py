"""The recipes: named digests with parameters (``docs/dev/visual_digest.md``,
section 2.6).

A recipe is data, :data:`RECIPES`: a title, what it is for, its parameters
(each as a chart's :class:`~mascope_viz.charts.Param` is written) and its
sections in reading order. A section names a chart kind, the chart's
parameters and a caption template over the chart's summary
(:func:`~mascope_viz.digest.model.caption`). A parameter's value is either
written out or a reference to the recipe's parameters: ``"$species"`` is
the recipe's ``species``, ``"$week.start"`` a field of a parameter that
resolves to several (:data:`RESOLVED`). A reference to a parameter left at
None leaves the chart's parameter out, so the chart takes its own default.

:func:`digest` makes a recipe's :class:`~mascope_viz.digest.model.Digest`
over a store: it checks the parameters given, resolves those that depend on
the store (``weekly``'s week: by default the one of the store's last
sample) and fills each section's parameters in.

Four ship:

- ``campaign``: every tier-1 chart, for a campaign, a season, a month.
- ``weekly``: this week against the week before, for a site's standing
  weekly digest.
- ``qa``: an instrument's health over a period.
- ``composition``: what was there, and how it changed.

A section of a chart kind this version does not have yet (the tier-2
charts of ``qa`` and ``composition``) is kept in the recipe: the bundle
records it as unavailable, and it is drawn once its chart kind lands.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import pandas as pd

from ..charts import registry
from ..charts.registry import Param
from ..data import views
from ..data.scope import Scope
from ..data.store import CampaignStore
from .model import Cover, Digest, Section


#: The chart kinds the recipes name that are planned, not built: their
#: sections are recorded as unavailable until they are registered. Tier 2
#: of the catalogue (``docs/dev/visual_digest.md``, section 3).
PLANNED = (
    "assignment_health",
    "mass_accuracy",
    "mass_defect",
    "oxidation_state",
    "class_series",
)

#: The parameter types whose value resolves to several fields, which a
#: section reads as ``$name.field``: a ``week`` is the calendar week, Monday
#: to Monday in the digest's zone, that holds the given time (the store's
#: last sample when none is given): ``before``, the start of the week
#: before it; ``start``, its start; ``end``, its end.
RESOLVED = {"week": ("before", "start", "end")}


# --- the parameters the recipes share ----------------------------------------

_SPECIES = {
    "name": "species",
    "type": "species",
    "default": "top:5",
    "help": "the species drawn: keys, names, neutral or ion formulas, or top:N",
}
_NORMALISE = {
    "name": "normalise",
    "type": "normalise",
    "default": "none",
    "help": "none, tic, a series key, or a list of keys whose per-sample sum "
    "divides (a reagent spread over clusters)",
}
_REAGENTS = {
    "name": "reagents",
    "type": "keys",
    "default": None,
    "help": "the reagent's ions, as series keys: drawn beside the TIC and "
    "named on the cover",
}
_SPECTRUM = [
    {
        "name": "spectrum_start",
        "type": "time",
        "default": None,
        "help": "the period spectrum's start; the store's first sample when not given",
    },
    {
        "name": "spectrum_end",
        "type": "time",
        "default": None,
        "help": "the period spectrum's end; after the store's last sample "
        "when not given",
    },
    {
        "name": "other_start",
        "type": "time",
        "default": None,
        "help": "the period compared with: its start; with it or other_end, "
        "the spectrum is a difference",
    },
    {
        "name": "other_end",
        "type": "time",
        "default": None,
        "help": "the period compared with: its end",
    },
]

# --- the captions the recipes share ------------------------------------------

_COVER_CAPTION = (
    "{n_samples} samples in {n_batches} batches, from {start} to {end} ({tz}); "
    "{n_files} files, {n_unfiled} of them in no batch."
)
_COVERAGE_CAPTION = (
    "Acquiring in {hours_acquired:.0f} of the {hours_span:.0f} hours "
    "({coverage_fraction:.0%}); {n_files} files, {n_unfiled} of them in no batch."
)
_SIGNAL_CAPTION = (
    "The TIC, with the reagent ions when they are named: the {stat} per "
    "{cadence} bin, from {start} to {end}."
)
_SPECTRUM_CAPTION = (
    "{n_peaks} peaks, the {stat} over the period; the {top_n} largest named."
)
_VAN_KREVELEN_CAPTION = (
    "{n_points} of {n_formulas} formulas drawn; intensity-weighted O/C "
    "{oc_weighted:.2f} and H/C {hc_weighted:.2f}."
)


#: The recipes, by name.
RECIPES: dict[str, dict[str, Any]] = {
    "campaign": {
        "title": "Campaign digest",
        "about": "a campaign, a season, a month: every tier-1 chart",
        "params": [
            _SPECIES,
            {
                "name": "cadence",
                "type": "text",
                "default": "auto",
                "choices": ["auto", "10min", "1h", "1d", "raw"],
                "help": "the species series' bins: auto (the samples' spacing), "
                "or every sample at raw",
            },
            _NORMALISE,
            _REAGENTS,
            {
                "name": "period",
                "type": "text",
                "default": "week",
                "choices": ["day", "week", "month"],
                "help": "the calendar period of the distributions and of the "
                "changers' ratio",
            },
            *_SPECTRUM,
        ],
        "cover": "scope_summary",
        "sections": [
            {
                "chart": "scope_summary",
                "params": {
                    "reagents": "$reagents",
                    "normalise": "$normalise",
                    "cadence": "$cadence",
                },
                "caption": _COVER_CAPTION,
            },
            {"chart": "coverage", "params": {}, "caption": _COVERAGE_CAPTION},
            {
                "chart": "instrument_signal",
                "params": {"reagents": "$reagents"},
                "caption": _SIGNAL_CAPTION,
            },
            {
                "chart": "species_series",
                "params": {
                    "species": "$species",
                    "cadence": "$cadence",
                    "normalise": "$normalise",
                },
                "caption": "The species ({requested}): the {stat} per {cadence} "
                "bin, from {start} to {end}.",
            },
            {
                "chart": "diurnal",
                "params": {"species": "$species", "normalise": "$normalise"},
                "caption": "The daily cycle of the species ({requested}): the "
                "{stat} by hour of day in {tz}.",
            },
            {
                "chart": "period_boxes",
                "params": {
                    "species": "$species",
                    "period": "$period",
                    "normalise": "$normalise",
                },
                "caption": "The species ({requested}) by {period}: {boxes}.",
            },
            {
                "chart": "spectrogram",
                "params": {"normalise": "$normalise"},
                "caption": "{n_rows} m/z rows of {mz_width} Th by {n_bins} time "
                "bins of {cadence}; {n_gap_bins} bins without samples.",
            },
            {
                "chart": "period_spectrum",
                "params": {
                    "start": "$spectrum_start",
                    "end": "$spectrum_end",
                    "other_start": "$other_start",
                    "other_end": "$other_end",
                    "normalise": "$normalise",
                },
                "caption": _SPECTRUM_CAPTION,
            },
            {
                "chart": "van_krevelen",
                "params": {"normalise": "$normalise"},
                "caption": _VAN_KREVELEN_CAPTION,
            },
            {
                "chart": "top_species",
                "params": {"period": "$period", "normalise": "$normalise"},
                "caption": "The brightest species, and the changers from the "
                "first {period} ({first_period}) to the last ({last_period}).",
            },
        ],
    },
    "weekly": {
        "title": "Weekly digest",
        "about": "a site's standing weekly digest: this week against the week before",
        "params": [
            {
                "name": "week",
                "type": "week",
                "default": None,
                "help": "a time in the week to digest, which runs Monday to "
                "Monday in the scope's zone; the week of the store's last "
                "sample when not given",
            },
            _SPECIES,
            _NORMALISE,
            _REAGENTS,
            {
                "name": "n",
                "type": "int",
                "default": 10,
                "help": "how many species each list of the changers holds",
            },
        ],
        "cover": "scope_summary",
        "sections": [
            {
                "chart": "scope_summary",
                "params": {"reagents": "$reagents", "normalise": "$normalise"},
                "caption": _COVER_CAPTION,
            },
            {
                "chart": "coverage",
                "params": {"start": "$week.before", "end": "$week.end"},
                "caption": _COVERAGE_CAPTION,
            },
            {
                "chart": "instrument_signal",
                "params": {
                    "reagents": "$reagents",
                    "start": "$week.before",
                    "end": "$week.end",
                },
                "caption": _SIGNAL_CAPTION,
            },
            {
                "chart": "species_series",
                "params": {
                    "species": "$species",
                    "normalise": "$normalise",
                    "start": "$week.before",
                    "end": "$week.end",
                    "events": [
                        {
                            "start": "$week.start",
                            "end": "$week.end",
                            "label": "this week",
                        }
                    ],
                },
                "caption": "The species ({requested}) this week, shaded, against "
                "the week before: the {stat} per {cadence} bin.",
            },
            {
                "id": "changers",
                "chart": "top_species",
                "params": {
                    "n": "$n",
                    "period": "week",
                    "normalise": "$normalise",
                    "start": "$week.before",
                    "end": "$week.end",
                },
                "caption": "The changers: the week of {last_period} against the "
                "week of {first_period}, and the species new in it.",
            },
        ],
    },
    "qa": {
        "title": "Instrument health",
        "about": "an instrument's health over a period",
        "params": [
            _REAGENTS,
            {
                "name": "cadence",
                "type": "cadence",
                "default": "1h",
                "help": "the instrument signal's bins: auto, raw or an offset",
            },
        ],
        "cover": None,
        "sections": [
            {"chart": "coverage", "params": {}, "caption": _COVERAGE_CAPTION},
            {
                "chart": "instrument_signal",
                "params": {"reagents": "$reagents", "cadence": "$cadence"},
                "caption": _SIGNAL_CAPTION,
            },
            {"chart": "assignment_health", "params": {}, "caption": None},
            {"chart": "mass_accuracy", "params": {}, "caption": None},
        ],
    },
    "composition": {
        "title": "Composition digest",
        "about": "what was there, and how it changed",
        "params": [
            *_SPECTRUM,
            _NORMALISE,
            {
                "name": "top_n",
                "type": "int",
                "default": 10,
                "help": "the peaks and formulas labelled and listed",
            },
        ],
        "cover": None,
        "sections": [
            {
                "chart": "period_spectrum",
                "params": {
                    "start": "$spectrum_start",
                    "end": "$spectrum_end",
                    "other_start": "$other_start",
                    "other_end": "$other_end",
                    "top_n": "$top_n",
                    "normalise": "$normalise",
                },
                "caption": _SPECTRUM_CAPTION,
            },
            {
                "chart": "van_krevelen",
                "params": {
                    "start": "$spectrum_start",
                    "end": "$spectrum_end",
                    "top_n": "$top_n",
                    "normalise": "$normalise",
                },
                "caption": _VAN_KREVELEN_CAPTION,
            },
            {"chart": "mass_defect", "params": {}, "caption": None},
            {"chart": "oxidation_state", "params": {}, "caption": None},
            {"chart": "class_series", "params": {}, "caption": None},
        ],
    },
}


class UnknownRecipe(KeyError):
    """No recipe of that name."""

    def __init__(self, name: str):
        self.name = name
        self.recipes = sorted(RECIPES)
        super().__init__(
            f"no recipe {name!r}; the recipes are {', '.join(self.recipes)}"
        )

    def __str__(self) -> str:
        return str(self.args[0])


@dataclass(frozen=True)
class Recipe:
    """A recipe of :data:`RECIPES`, read: its parameters as
    :class:`~mascope_viz.charts.Param` and its sections as written.

    :ivar id: Its name.
    :ivar title: The digest's title.
    :ivar about: What it is for, in a line.
    :ivar params: Its parameters, in order.
    :ivar sections: Each a mapping of ``chart``, ``params``, ``caption``
        and, for a second section of one chart, ``id``.
    :ivar cover: The section drawn on the cover; None for none.
    """

    id: str
    title: str
    about: str
    params: tuple[Param, ...]
    sections: tuple[Mapping[str, Any], ...]
    cover: str | None

    def to_dict(self) -> dict[str, Any]:
        """The recipe as plain JSON values."""
        return {
            "id": self.id,
            "title": self.title,
            "about": self.about,
            "params": [param.to_dict() for param in self.params],
            "sections": [
                {
                    "id": section.get("id", section["chart"]),
                    "chart": section["chart"],
                    "params": section["params"],
                    "caption": section["caption"],
                }
                for section in self.sections
            ],
            "cover": self.cover,
        }


def get(name: str) -> Recipe:
    """The recipe of *name*.

    :raises UnknownRecipe: There is none; its message names those there are.
    """
    try:
        written = RECIPES[name]
    except KeyError:
        raise UnknownRecipe(name) from None
    return Recipe(
        id=name,
        title=written["title"],
        about=written["about"],
        params=tuple(Param(**param) for param in written["params"]),
        sections=tuple(written["sections"]),
        cover=written["cover"],
    )


def all() -> list[Recipe]:
    """Every recipe, by name."""
    return [get(name) for name in sorted(RECIPES)]


# --- making a digest ---------------------------------------------------------


def _iso(moment: pd.Timestamp) -> str:
    return moment.isoformat()


def week(store: CampaignStore, at: Any, zone: str) -> dict[str, str]:
    """The calendar week, Monday to Monday in *zone*, that holds *at* (the
    store's last sample when None): ``before``, the start of the week
    before it, ``start`` and ``end``, as ISO 8601 times with their offset.

    :raises ValueError: *at* is no time, or the store holds no sample to
        take the week from.
    """
    if at is None:
        samples = store.table("samples")
        times = samples["t_mid_utc"].dropna() if "t_mid_utc" in samples else []
        if len(times) == 0:
            raise ValueError(
                "week: the store holds no sample to take the week from; give one"
            )
        moment = pd.Timestamp(times.max())
    else:
        try:
            moment = pd.Timestamp(at)
        except (TypeError, ValueError) as e:
            raise ValueError(f"week={at!r} is no time") from e
        if moment is pd.NaT:
            raise ValueError(f"week={at!r} is no time")
        if moment.tzinfo is None:
            moment = moment.tz_localize(
                zone, ambiguous=True, nonexistent="shift_forward"
            )
    local = moment.tz_convert(zone)
    monday = pd.Timestamp(local.date()) - pd.Timedelta(days=local.weekday())

    def midnight(day: pd.Timestamp) -> pd.Timestamp:
        return day.tz_localize(zone, ambiguous=True, nonexistent="shift_forward")

    return {
        "before": _iso(midnight(monday - pd.Timedelta(days=7))),
        "start": _iso(midnight(monday)),
        "end": _iso(midnight(monday + pd.Timedelta(days=7))),
    }


def _reference(value: str, values: Mapping[str, Any], where: str) -> Any:
    name, _, part = value[1:].partition(".")
    if name not in values:
        raise ValueError(f"{where}: {value!r} names no parameter of the recipe")
    resolved = values[name]
    if part:
        if not isinstance(resolved, Mapping) or part not in resolved:
            raise ValueError(f"{where}: {value!r} names no field of {name}")
        resolved = resolved[part]
    return resolved


def _fill(value: Any, values: Mapping[str, Any], where: str) -> Any:
    """*value* with every ``$reference`` in it replaced by its value."""
    if isinstance(value, str) and value.startswith("$"):
        return _reference(value, values, where)
    if isinstance(value, Mapping):
        return {name: _fill(item, values, where) for name, item in value.items()}
    if isinstance(value, list):
        return [_fill(item, values, where) for item in value]
    return value


def digest(
    name: str,
    scope: Scope,
    store: CampaignStore,
    params: Mapping[str, Any] | None = None,
    *,
    findings: str | None = None,
    author: str | None = None,
) -> Digest:
    """The digest the recipe *name* makes of *store*.

    :param scope: The scope the store was synced for; its ``tz`` is the
        zone the charts are drawn in and a week is taken in.
    :param params: The recipe's parameters, by name; one not given takes
        its default.
    :param findings: The authored narrative, if any.
    :param author: Who wrote the findings, which their heading names.
    :raises UnknownRecipe: No recipe of that name.
    :raises ValueError: A parameter the recipe does not take, or a value it
        cannot resolve.
    """
    recipe = get(name)
    given = dict(params or {})
    takes = {param.name: param for param in recipe.params}
    unknown = sorted(set(given) - set(takes))
    if unknown:
        raise ValueError(
            f"recipe {name} takes no {', '.join(unknown)}: it takes "
            f"{', '.join(takes) or 'no parameter'}"
        )
    values = {
        param.name: given.get(param.name, param.default) for param in recipe.params
    }
    zone = views.display_zone(store, scope.tz)
    for param in recipe.params:
        if param.type == "week":
            values[param.name] = week(store, values[param.name], zone)

    sections = []
    for written in recipe.sections:
        chart = written["chart"]
        where = f"recipe {name}, section {written.get('id', chart)}"
        filled = _fill(dict(written["params"]), values, where)
        section_params = {
            key: value for key, value in filled.items() if value is not None
        }
        try:
            kind = registry.get(chart)
        except KeyError:
            kind = None
        if kind is not None:
            known = {param.name for param in kind.params}
            stray = sorted(set(section_params) - known)
            if stray:
                raise ValueError(f"{where}: chart {chart} takes no {', '.join(stray)}")
        sections.append(
            Section(
                chart_id=chart,
                params=section_params,
                caption_template=written["caption"],
                id=written.get("id"),
            )
        )
    return Digest(
        scope=scope,
        sections=sections,
        cover=Cover(recipe.title, recipe.about, recipe.cover),
        findings=findings,
        recipe=name,
        params=values,
        author=author,
    )
