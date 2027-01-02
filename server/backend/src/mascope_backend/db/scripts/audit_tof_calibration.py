"""
Maintenance script to audit the m/z calibration of one TOF instrument: refit
its files' stored peaks under named calibrant sets and models, as the node
does, and say how good each fit is per ion and per mass band.

The yardstick of the TOF mass calibration plan (``docs/dev/tof_calibration.md``,
milestone 0): every change to a calibrant set or to the node is measured with
it before and after, in ppm per mass band rather than one RMS.

For each file of the instrument in the date range (all of them, or a sample
per day), and for each ionization mode they were acquired in, it:

1. reads the file's kept peaks from ``peak_timeseries`` and its stored
   calibration record;
2. refits it with the node's own handler (``tof_calibration_audit``):
   the same matching, the same 15 ppm residual rule, the same exact subset
   search for five matches or fewer, the same fit - under the mode's
   calibration collection and every named set, in every model asked for;
3. checks that the refit under the mode's collection, with the tolerance and
   refine window the record was fitted with, in the model the node then
   fitted (mode 0 alone up to its version 1, mode 0 or mode 2 by their
   held-out errors in versions 2 and 3, mode 0 since, or mode 2 with the
   exponent held that the record says its fit held) and matching as it then
   matched (within the refine window up to its version 2, by the search for
   the axis the calibrants agree on since, each candidate weighed against the
   other lines of its ion since version 4), lands on the stored fit to
   0.01 ppm, on every file the node fitted;
4. evaluates every fit, and the stored record, on every ion any set or
   cluster series matched in the file, and on the file's strong peaks against
   the CHO family of each of the mode's mechanisms.

A record that is the file converter's own calibration (``is_unfitted_record``
on the database record, or a failed fit's marker) is not evaluated: its coefficients count samples from the start of the raw
file's mass axis, not the peak store's TOF index, so read at that index they
put every peak far off. The report counts such files as ``unfitted`` instead.

A file it cannot audit is counted as ``unreadable`` by its cause, and listed
with it: no peak store; stored as a blank, which is how the converter stores
a file it classified as blank or one too weak to fit instrument functions
on (an empty peak store and no instrument functions); no instrument
functions on a file that has peaks; or instrument functions it could not
read. Anything else is counted by the exception's type, as the debug log's
traceback tells.

It reports, per mode and per fit:

- each ion line's median and IQR error where the fit used it, and where it
  did not (held out);
- each calibrant's presence rate (matched) and how often the fit kept it,
  and what sits beside its peak, as the median over the files that matched
  it (``calibrant_neighbours``): the nearest other peak's distance in FWHM
  and its intensity over the calibrant's, and the 13C line of the peak
  1.003 Th below - its distance in FWHM, the peak's intensity, and the
  shift of the calibrant's centroid it would cause, an upper bound where
  that peak is no line of the set;
- per mass band, the fitted and the held-out error, and the composition-free
  family offset: how far strong peaks sit from the nearest CcHhOo member
  under each mechanism (CHO.C3H10N+, CHO.NO3-, CHO.Br-, bare CHO for
  [M-H]- and [M+H]+...), which needs no identity to be right;
- the cluster series (HSO4-.(H2SO4)n, NO3-.(HNO3)n, Br-.(H2O)n) member by
  member.

**It writes nothing.** It says so to the runner with ``WRITES_NOTHING``, so no
``pg_dump`` is taken before it. It opens no write session, reads each file's
peak store, ``.props`` and scan times, and never computes a peak timeseries
the store lacks (the node would, and store it): such a candidate is ranked by
its stored sum, and the report counts them. So it can run inside the backend
container on a site, or on a copy of a site's database and filestore.

Configuration, all through the environment:

- ``TOF_AUDIT_INSTRUMENT``: the instrument, as files name it. Required.
- ``TOF_AUDIT_FROM`` / ``TOF_AUDIT_TO``: the acquisition dates, inclusive,
  as ``YYYY-MM-DD`` (UTC). Default: the seven days up to today.
- ``TOF_AUDIT_PER_DAY``: files per day, spread over the day; 0 (default)
  for every file.
- ``TOF_AUDIT_MODE``: only the files of the ionization mode of this name.
- ``TOF_AUDIT_SETS``: named calibrant sets, as JSON: a name to a list of
  compound formulas, which the mode's mechanisms make ions of exactly as a
  collection would, or to ``{"collection": "<id or name>"}``. The mode's
  own calibration collection is always audited, as ``collection``.
  ``{"proposed": ["C3H9N", "C6H18N2", "C13H25NO2"]}``
- ``TOF_AUDIT_MODELS``: the models to fit, comma separated: a Tofwerk mode
  the node fits (``0``, ``2``) for that mode alone, its calibrants selected
  under it too, or ``node`` for the node's own fit: mode 0 since its version
  4, the same fit as ``0``, or, on an instrument with a fixed exponent
  (``set_tof_mass_curve``), the fit that holds it, which only ``node`` is:
  ``0,node`` compares it with the square root. Default ``0``. A fit is named
  by its set and model: ``collection/mode2``, ``proposed/node``.
- ``TOF_AUDIT_BANDS``: mass band edges in Th; default
  ``40,100,150,200,300,500``.
- ``TOF_AUDIT_FAMILIES``: mechanisms whose CHO family is measured, comma
  separated (``[M+NO3]-,[M-H]-``); default the mode's.
- ``TOF_AUDIT_SERIES``: cluster series as JSON, a name to
  ``{"core": "HSO4", "unit": "H2SO4", "n": 4, "charge": "-"}``, or ``none``;
  default the three negative-ion series above.
- ``TOF_AUDIT_FAMILY_SNR`` (20), ``TOF_AUDIT_FAMILY_WINDOW_PPM`` (30),
  ``TOF_AUDIT_FAMILY_WINDOW_SPACING`` (0.5), ``TOF_AUDIT_FAMILY_DBE_MAX`` (3):
  the family yardstick. A strong peak counts within the window of its
  nearest member: 30 ppm, or half the member's spacing where that is
  narrower.
- ``TOF_AUDIT_FAMILY_PEAKED_IQR`` (0.5): a band's family offset is a reading
  only where its IQR is at most this share of the window; elsewhere the
  offsets fill the window and the report says so instead of a median.
- ``TOF_AUDIT_FAMILY_MIN_PEAKS`` (10): ...and only where it rests on at
  least this many peaks; below it the report says "too few peaks" instead of
  a median.
- ``TOF_AUDIT_JSON=1``: also print the whole result as one JSON document,
  per-file fits and each unreadable file's cause included, as the last line
  of stdout.

Usage:
    TOF_AUDIT_INSTRUMENT=<name> mascope dev db script run audit_tof_calibration
    TOF_AUDIT_INSTRUMENT=<name> TOF_AUDIT_FROM=2026-10-12 TOF_AUDIT_TO=2026-10-18 \\
        TOF_AUDIT_SETS='{"proposed": ["C13H25NO2"]}' \\
        mascope prod db script run audit_tof_calibration

Date: 2026-10-20
"""

import asyncio
import json
import os
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import or_, select

import mascope_file.io as m_io
from mascope_backend.api.controllers.calibration.calibration_controller import (
    is_unfitted_record,
)
from mascope_backend.api.controllers.calibration.lib import (
    tof_calibration_audit as audit,
)
from mascope_backend.api.controllers.calibration.lib.calibration_mz_fit import (
    TOF_MODEL_EQUATIONS,
    TofCalibrationHandler,
    recorded_fixed_p3,
)
from mascope_backend.api.models.calibration.calibration_pydantic_model import (
    CalibrationFitParams,
    TofCalibrationParams,
)
from mascope_backend.api.new.instrument_configs.lib import read_instrument_functions
from mascope_backend.api.new.instruments.mass_curve import instrument_fixed_p3
from mascope_backend.db import (
    IonizationMechanism,
    IonizationMode,
    SampleFile,
    SampleItem,
    TargetCollection,
    TargetIon,
    async_session,
    configure_database_engine,
)
from mascope_backend.runtime import runtime
from mascope_tofwerk.calibration import tof_to_mass


#: Read by ``mascope dev|prod db script run``, which then takes no pre-script
#: backup (``mascope_cli.pg.script_writes_nothing``). It is a promise about
#: this module: nothing here opens a write session, and all it touches
#: outside the database is reading each file's peak store, ``.props`` and
#: scan times (``tof_calibration_audit``).
WRITES_NOTHING = True

#: Files refitted at once: each is a few reads and a handful of small fits.
_FILE_CONCURRENCY = 4

#: The fit the stored record is reported as.
STORED = "stored"
#: The calibrant set every mode is audited with: its calibration collection.
COLLECTION = "collection"
#: The model ``TOF_AUDIT_MODELS`` and the fit names call the node's own fit
#: (``audit.MODELS``' None): mode 0, with mode 2 compared beside it, or mode 2
#: with the instrument's fixed exponent held.
NODE = "node"
#: The last node version that fitted mode 0 alone (``quality.node_version``;
#: a record from before the key was, too). A later one compares mode 2 with
#: it, and its records are reproduced by the node's own fit.
_MODE0_ONLY_NODE_VERSION = 1
#: The last node version that kept mode 2 where its held-out error was the
#: lower by more than ``audit.GAIN_RULE_MIN_GAIN_PPM``. Its records, and
#: version 2's, are reproduced by that rule; a later one keeps mode 0, or the
#: exponent its record says it held.
_GAIN_RULE_NODE_VERSION = 3
#: The last node version that matched each calibrant within the refine
#: window of where the file's axis put it (a record from before the key was,
#: too). A later one searches for the axis the calibrants agree on, and its
#: records are reproduced by that search.
_WINDOWED_NODE_VERSION = 2
#: The last node version whose search counted every candidate alike, a
#: candidate the other lines of its ion contradict as any other. A later one
#: ranks the axes by the ions they hold an uncontradicted candidate of first,
#: and its records are reproduced that way.
_UNMARKED_NODE_VERSION = 3

#: The refit under the mode's collection must land within this of the stored
#: fit, over the span of its calibrants, to count as the node's.
REPRODUCED_PPM = 0.01

#: Files a report names where the refit did not land on the stored fit.
_MISMATCHES_LISTED = 10


# --- Configuration ---


@dataclass(frozen=True)
class Config:
    instrument: str
    first_day: date
    last_day: date
    per_day: int
    mode: str | None
    sets: dict
    #: Tofwerk modes, and None for the node's own choice (``audit.MODELS``)
    models: tuple[int | None, ...]
    band_edges: tuple[float, ...]
    families: tuple[str, ...] | None
    series: dict
    family_snr: float
    family_window_ppm: float
    family_window_spacing: float
    family_peaked_iqr: float
    family_min_peaks: int
    family_dbe_max: int
    as_json: bool


def _env(name: str) -> str | None:
    raw = os.environ.get(name)
    return None if raw is None or raw.strip() == "" else raw.strip()


def _number_env(name: str, default, kind, minimum):
    """A bound from the environment, or raise.

    A bound is part of what the report says about itself, so a value that
    cannot be read stops the run rather than falling back to the default.
    """
    raw = _env(name)
    if raw is None:
        return default
    try:
        value = kind(raw)
    except ValueError:
        raise ValueError(f"{name}={raw!r} is not a number. Unset it for {default}.")
    if value < minimum:
        raise ValueError(f"{name}={raw!r} is below {minimum}.")
    return value


def _json_env(name: str, default):
    raw = _env(name)
    if raw is None:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError as error:
        raise ValueError(f"{name} is not valid JSON: {error}") from None


def _day_env(name: str, default: date) -> date:
    raw = _env(name)
    if raw is None:
        return default
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise ValueError(f"{name}={raw!r} is not a date (YYYY-MM-DD).") from None


def _check_sets(sets) -> dict:
    if not isinstance(sets, dict):
        raise ValueError("TOF_AUDIT_SETS must map set names to sets.")
    for name, spec in sets.items():
        if name in (STORED, COLLECTION):
            raise ValueError(f"TOF_AUDIT_SETS: '{name}' is a reserved name.")
        is_formulas = isinstance(spec, list) and all(isinstance(f, str) for f in spec)
        is_collection = isinstance(spec, dict) and isinstance(
            spec.get("collection"), str
        )
        if not (is_formulas and spec) and not is_collection:
            raise ValueError(
                f"TOF_AUDIT_SETS: set '{name}' must be a list of formulas or "
                '{"collection": "<id or name>"}.'
            )
    return sets


def _check_series(series) -> dict:
    if series == "none":
        return {}
    if not isinstance(series, dict):
        raise ValueError("TOF_AUDIT_SERIES must map series names to series.")
    for name, spec in series.items():
        if not (
            isinstance(spec, dict)
            and isinstance(spec.get("core"), str)
            and isinstance(spec.get("unit"), str)
            and isinstance(spec.get("n"), int)
            and spec.get("charge", "-") in ("+", "-")
        ):
            raise ValueError(
                f"TOF_AUDIT_SERIES: series '{name}' must be "
                '{"core": ..., "unit": ..., "n": <int>, "charge": "+" or "-"}.'
            )
    return series


def read_config(today: date | None = None) -> Config:
    """The audit's configuration, from the environment.

    :raises ValueError: On anything that cannot be read, or reads nothing.
    """
    instrument = _env("TOF_AUDIT_INSTRUMENT")
    if instrument is None:
        raise ValueError("Set TOF_AUDIT_INSTRUMENT to the instrument to audit.")
    today = today or datetime.now(UTC).date()
    last_day = _day_env("TOF_AUDIT_TO", today)
    first_day = _day_env("TOF_AUDIT_FROM", last_day - timedelta(days=6))
    if first_day > last_day:
        raise ValueError("TOF_AUDIT_FROM is after TOF_AUDIT_TO.")

    models_raw = _env("TOF_AUDIT_MODELS") or "0"
    try:
        models = tuple(
            None if part.strip() == NODE else int(part)
            for part in models_raw.split(",")
        )
    except ValueError:
        raise ValueError(f"TOF_AUDIT_MODELS={models_raw!r} is not a list of modes.")
    for model in models:
        if model not in audit.MODELS:
            raise ValueError(
                f"TOF_AUDIT_MODELS: mode {model} cannot be fitted; fittable: "
                f"{', '.join(model_name(m) for m in audit.MODELS)}."
            )

    bands_raw = _env("TOF_AUDIT_BANDS")
    if bands_raw is None:
        band_edges = audit.DEFAULT_BAND_EDGES
    else:
        try:
            band_edges = tuple(float(part) for part in bands_raw.split(","))
        except ValueError:
            raise ValueError(f"TOF_AUDIT_BANDS={bands_raw!r} is not a list of m/z.")
        if list(band_edges) != sorted(set(band_edges)):
            raise ValueError("TOF_AUDIT_BANDS must rise.")

    families_raw = _env("TOF_AUDIT_FAMILIES")
    families = (
        None
        if families_raw is None
        else tuple(part.strip() for part in families_raw.split(","))
    )
    for text in families or ():
        # The polarity is the mechanism's last character
        if not text.endswith(("+", "-")):
            raise ValueError(
                f"TOF_AUDIT_FAMILIES: '{text}' must end in its charge, + or -."
            )
    return Config(
        instrument=instrument,
        first_day=first_day,
        last_day=last_day,
        per_day=_number_env("TOF_AUDIT_PER_DAY", 0, int, 0),
        mode=_env("TOF_AUDIT_MODE"),
        sets=_check_sets(_json_env("TOF_AUDIT_SETS", {})),
        models=models,
        band_edges=band_edges,
        families=families,
        series=_check_series(
            _json_env("TOF_AUDIT_SERIES", audit.DEFAULT_CLUSTER_SERIES)
            if _env("TOF_AUDIT_SERIES") != "none"
            else "none"
        ),
        family_snr=_number_env(
            "TOF_AUDIT_FAMILY_SNR", audit.DEFAULT_FAMILY_SNR, float, 0
        ),
        family_window_ppm=_number_env(
            "TOF_AUDIT_FAMILY_WINDOW_PPM", audit.DEFAULT_FAMILY_WINDOW_PPM, float, 0
        ),
        family_window_spacing=_number_env(
            "TOF_AUDIT_FAMILY_WINDOW_SPACING",
            audit.DEFAULT_FAMILY_WINDOW_SPACING,
            float,
            0,
        ),
        family_peaked_iqr=_number_env(
            "TOF_AUDIT_FAMILY_PEAKED_IQR", audit.DEFAULT_FAMILY_PEAKED_IQR, float, 0
        ),
        family_min_peaks=_number_env(
            "TOF_AUDIT_FAMILY_MIN_PEAKS", audit.DEFAULT_FAMILY_MIN_PEAKS, int, 1
        ),
        family_dbe_max=_number_env(
            "TOF_AUDIT_FAMILY_DBE_MAX", audit.DEFAULT_FAMILY_DBE_MAX, int, 0
        ),
        as_json=_env("TOF_AUDIT_JSON") == "1",
    )


# --- The files ---


@dataclass(frozen=True)
class FileRow:
    sample_file_id: str
    filename: str
    acquired: datetime
    ionization_mode_id: str | None
    #: The database's record (``sample_file.mz_calibration``), which says what
    #: the record in ``.props`` is: that one carries no stamp.
    mz_calibration: dict | None = None
    #: None for a file the converter stored without instrument functions.
    instrument_function_id: str | None = None


def sample_per_day(rows: list[FileRow], per_day: int) -> list[FileRow]:
    """Every file, or ``per_day`` of each day's spread evenly over the day."""
    if per_day <= 0:
        return rows
    by_day = defaultdict(list)
    for row in rows:
        by_day[row.acquired.date()].append(row)
    sampled = []
    for day in sorted(by_day):
        files = sorted(by_day[day], key=lambda row: (row.acquired, row.filename))
        picks = np.unique(
            np.linspace(0, len(files) - 1, min(per_day, len(files))).round()
        )
        sampled.extend(files[int(i)] for i in picks)
    return sampled


async def select_files(config: Config) -> list[FileRow]:
    """The instrument's TOF files acquired in the range, oldest first, one row
    per file with the mode of its sample items."""
    start = datetime.combine(config.first_day, time.min, tzinfo=UTC)
    end = datetime.combine(config.last_day + timedelta(days=1), time.min, tzinfo=UTC)
    async with async_session() as session:
        result = await session.execute(
            select(
                SampleFile.sample_file_id,
                SampleFile.filename,
                SampleFile.datetime_utc,
                SampleItem.ionization_mode_id,
                SampleFile.mz_calibration,
                SampleFile.instrument_function_id,
            )
            .join(SampleItem, SampleItem.sample_file_id == SampleFile.sample_file_id)
            .where(
                SampleFile.instrument == config.instrument,
                SampleFile.instrument_type == "tof",
                SampleFile.datetime_utc >= start,
                SampleFile.datetime_utc < end,
            )
            .order_by(SampleFile.datetime_utc, SampleFile.filename)
        )
        rows = {}
        for (
            sample_file_id,
            filename,
            acquired,
            mode_id,
            record,
            function_id,
        ) in result.all():
            known = rows.get(sample_file_id)
            if known is None or (known.ionization_mode_id is None and mode_id):
                rows[sample_file_id] = FileRow(
                    sample_file_id, filename, acquired, mode_id, record, function_id
                )
    return sample_per_day(list(rows.values()), config.per_day)


# --- A mode's yardsticks ---


@dataclass
class ModeAudit:
    """Everything a mode's files are refitted and measured with."""

    mode: IonizationMode
    params: CalibrationFitParams
    #: Calibrant set name to its isotopes (labelled); a set that has none for
    #: the mode is left out, with the reason in ``notes``.
    sets: dict[str, pd.DataFrame]
    families: list[audit.Family]
    series: pd.DataFrame
    notes: list[str] = field(default_factory=list)

    @property
    def polarity(self) -> str:
        return self.mode.ionization_mode_polarity


async def _collection_isotopes(
    filename: str, params: CalibrationFitParams, collection_id: str
) -> pd.DataFrame | None:
    """A collection's isotopes for a mode, read as the node reads them."""
    handler = TofCalibrationHandler(
        filename, params.model_copy(update={"calibration_collection_id": collection_id})
    )
    isotopes = await handler._resolve_calibration_isotopes()
    if isotopes is None:
        return None
    async with async_session() as session:
        formulas = dict(
            (
                await session.execute(
                    select(TargetIon.target_ion_id, TargetIon.target_ion_formula).where(
                        TargetIon.target_ion_id.in_(
                            isotopes.target_ion_id.unique().tolist()
                        )
                    )
                )
            ).all()
        )
    return audit.label_isotopes(isotopes, formulas)


async def _find_collection(reference: str) -> str | None:
    """A collection's id, from its id or its unique name."""
    async with async_session() as session:
        found = (
            (
                await session.execute(
                    select(TargetCollection.target_collection_id).where(
                        or_(
                            TargetCollection.target_collection_id == reference,
                            TargetCollection.target_collection_name == reference,
                        )
                    )
                )
            )
            .scalars()
            .all()
        )
    return found[0] if len(found) == 1 else None


async def prepare_mode(
    mode: IonizationMode, config: Config, filename: str
) -> ModeAudit:
    """The sets, families and series a mode's files are measured with.

    :param filename: One of the mode's files, which tells the instrument type
        the isotopes are read at, and the instrument whose fixed exponent the
        node's own fits hold.
    """
    params = CalibrationFitParams(
        calibration_collection_id=mode.calibration_collection_id,
        ionization_mechanism_ids=mode.ionization_mechanism_ids,
        polarity=mode.ionization_mode_polarity,
        fixed_p3=await instrument_fixed_p3(filename),
        **TofCalibrationParams().model_dump(),
    )
    async with async_session() as session:
        mechanisms = (
            (
                await session.execute(
                    select(IonizationMechanism).where(
                        IonizationMechanism.ionization_mechanism_id.in_(
                            mode.ionization_mechanism_ids or []
                        )
                    )
                )
            )
            .scalars()
            .all()
        )

    notes = []
    if params.fixed_p3 is not None:
        notes.append(
            f"The instrument's exponent is fixed at p3 = {params.fixed_p3}: the "
            f"'{NODE}' fits hold it, and a model asked for by its number does not."
        )
    sets = {}
    if mode.calibration_collection_id:
        isotopes = await _collection_isotopes(
            filename, params, mode.calibration_collection_id
        )
        if isotopes is None:
            notes.append("The mode's calibration collection has no isotopes for it.")
        else:
            sets[COLLECTION] = isotopes
    else:
        notes.append("The mode has no calibration collection.")
    for name, spec in config.sets.items():
        if isinstance(spec, dict):
            collection_id = await _find_collection(spec["collection"])
            if collection_id is None:
                notes.append(
                    f"Set '{name}': no one collection is '{spec['collection']}'."
                )
                continue
            isotopes = await _collection_isotopes(filename, params, collection_id)
        else:
            try:
                isotopes = audit.isotopes_of(spec, mechanisms)
            except ValueError as error:
                notes.append(f"Set '{name}': {error}")
                continue
        if isotopes is None or isotopes.empty:
            notes.append(f"Set '{name}' has no isotopes for this mode.")
            continue
        sets[name] = isotopes

    if config.families is None:
        family_mechanisms = list(mechanisms)
    else:
        family_mechanisms = [
            IonizationMechanism(
                ionization_mechanism_id=f"family{i}",
                ionization_mechanism=text,
                ionization_mechanism_polarity=text[-1],
            )
            for i, text in enumerate(config.families)
        ]
    neutrals = audit.cho_neutral_masses(config.family_dbe_max)
    families = []
    for mechanism in family_mechanisms:
        if mechanism.ionization_mechanism_polarity != mode.ionization_mode_polarity:
            continue
        family = audit.family_of(mechanism, neutrals)
        if family is None:
            notes.append(
                f"{mechanism.ionization_mechanism} adds no fixed adduct to a "
                "CHO neutral, so it has no family."
            )
        else:
            families.append(family)

    return ModeAudit(
        mode=mode,
        params=params,
        sets=sets,
        families=families,
        series=audit.series_isotopes(config.series, mode.ionization_mode_polarity),
        notes=notes,
    )


# --- One file ---

#: Why a file could not be audited, as the report counts it.
NO_PEAK_STORE = "no peak store"
#: The converter's blank: an empty peak store and no instrument functions,
#: for a file classified as blank or too weak to fit instrument functions on.
STORED_AS_BLANK = "stored as a blank (no peaks, no instrument functions)"
NO_INSTRUMENT_FUNCTIONS = "no instrument functions"


class Unreadable(Exception):
    """A file the audit cannot read, and why."""

    def __init__(self, cause: str):
        super().__init__(cause)
        self.cause = cause


def unreadable_cause(error: Exception) -> str:
    """What the report counts a file that could not be audited by."""
    return error.cause if isinstance(error, Unreadable) else type(error).__name__


@dataclass
class FileAudit:
    """What one file's refits and evaluations came to."""

    row: FileRow
    #: Fit name to the fit, the stored record included, or None where the
    #: refit failed; and why.
    fits: dict[str, dict | None]
    warnings: dict[str, str | None]
    #: Fit name to the ion labels the fit kept (absent for the record).
    retained: dict[str, frozenset]
    #: Set name to the ion labels it matched in the file.
    matched: dict[str, frozenset]
    #: Ion label to (exact m/z, TOF of the matched peak): the first set's
    #: peak, or the series' for an ion no set matched.
    readings: dict[str, tuple[float, float]]
    #: Set name to its own readings, which its fits are scored at: another
    #: set's candidates can leave the same label on a different peak.
    set_readings: dict[str, dict[str, tuple[float, float]]]
    #: Kept peaks of the polarity at the family's S/N, by TOF.
    strong_tofs: np.ndarray
    estimated: int
    reproduction: dict | None
    #: Whether the stored record is the converter's, which is no fit and is
    #: left out of the stored one.
    unfitted: bool = False
    #: Set name to what sits beside each ion's peak where it matched: ion
    #: label to its ``audit.NEIGHBOUR_COLUMNS``, NaN where there is no
    #: reading.
    neighbours: dict[str, dict[str, dict]] = field(default_factory=dict)


def model_name(model: int | None) -> str:
    """A model as fit names and the report name it: ``mode0``, ``node``."""
    return NODE if model is None else f"mode{model}"


def fit_names(mode_audit: ModeAudit, models: tuple[int | None, ...]) -> list[str]:
    """The refits a file gets, by name: set and model."""
    return [
        f"{name}/{model_name(model)}" for name in mode_audit.sets for model in models
    ]


def _converter_on_disk(record: dict | None) -> bool:
    """Whether a file's ``.props`` record is the converter's, by its database
    record.

    ``.props`` cannot say: an applied fit is written there before its status
    and ``verified`` are stamped on the database record, so an older applied
    fit, which has no ``quality`` either, has the converter's shape there. The
    database record is the converter's (``is_unfitted_record``), or a failed
    fit's marker, which only ever replaces the converter's and leaves
    ``.props`` as it was.
    """
    return isinstance(record, dict) and (
        is_unfitted_record(record) or record.get("status") == "failed"
    )


def _node_record(record: dict | None) -> bool:
    """Whether a stored record is a fit the node made and an audit can redo."""
    return (
        isinstance(record, dict)
        and isinstance(record.get("quality"), dict)
        and record.get("mode") in TOF_MODEL_EQUATIONS
        and not is_unfitted_record(record)
    )


async def audit_file(row: FileRow, mode_audit: ModeAudit, config: Config) -> FileAudit:
    """Refit one file under every set and model, and read what each says.

    :raises Unreadable: When the file has no peak store or no instrument
        functions to refit with.
    """
    try:
        stored = await asyncio.to_thread(audit.read_stored_peaks, row.filename)
    except FileNotFoundError as error:
        raise Unreadable(NO_PEAK_STORE) from error
    record = (await asyncio.to_thread(m_io.read_props, row.filename)).get(
        "mz_calibration"
    )
    # The row says it before the read can: a file without a function id has
    # none to read, and an error the read raises then is not the file's
    if row.instrument_function_id is None:
        if stored.peaks.sizes.get("mz", 0) == 0:
            raise Unreadable(STORED_AS_BLANK)
        raise Unreadable(NO_INSTRUMENT_FUNCTIONS)
    try:
        _, resolution = await read_instrument_functions(
            row.filename, polarity=mode_audit.polarity
        )
    except Exception as error:  # noqa: BLE001 - said by its cause
        raise Unreadable(
            f"instrument functions unreadable ({type(error).__name__})"
        ) from error

    fits: dict[str, dict | None] = {}
    warnings: dict[str, str | None] = {}
    retained: dict[str, frozenset] = {}
    matched: dict[str, frozenset] = {}
    neighbours: dict[str, dict[str, dict]] = {}
    readings: dict[str, tuple[float, float]] = {}
    set_readings: dict[str, dict[str, tuple[float, float]]] = {}
    refits: dict[str, audit.Refit] = {}

    # A converter's record does not place the stored TOF index: the raw
    # file's calibration counts samples from the start of its own axis
    unfitted = _converter_on_disk(row.mz_calibration)
    if (
        not unfitted
        and isinstance(record, dict)
        and "mode" in record
        and "par" in record
    ):
        fits[STORED] = {"mode": record["mode"], "par": record["par"]}
        warnings[STORED] = None

    def take(frame: pd.DataFrame) -> dict[str, tuple[float, float]]:
        own = {
            label: (float(mz), float(tof))
            for label, mz, tof in zip(frame.ion_label, frame.mz, frame.sample_peak_tof)
        }
        for label, reading in own.items():
            readings.setdefault(label, reading)
        return own

    for set_name, isotopes in mode_audit.sets.items():
        for model in config.models:
            name = f"{set_name}/{model_name(model)}"
            result = await _refit(
                stored, mode_audit.params, isotopes, resolution, model=model
            )
            refits[name] = result
            fits[name] = result.fit
            warnings[name] = result.error or result.warning
            retained[name] = result.retained
            matched[set_name] = frozenset(result.readings.ion_label)
            set_readings[set_name] = take(result.readings)
            # A set matches the same peaks under every model; the first
            # refit that read them says what sits beside them
            if not neighbours.get(set_name):
                neighbours[set_name] = neighbours_of(result.readings)

    if not mode_audit.series.empty:
        take(
            await audit.match_only(
                stored, mode_audit.params, mode_audit.series, resolution
            )
        )

    reproduction = None
    if COLLECTION in mode_audit.sets and _node_record(record):
        quality = record["quality"]
        params = mode_audit.params.model_copy(
            update={
                # ``fit_quality`` stores None for a setting it was not given
                "mz_error_tolerance": quality.get("mz_error_tolerance")
                or mode_audit.params.mz_error_tolerance,
                "refine_window": int(
                    quality.get("refine_window") or mode_audit.params.refine_window
                ),
                # The exponent the record's fit held, or none: not the one
                # the instrument has now, which may be set or cleared since
                "fixed_p3": recorded_fixed_p3(quality),
            }
        )
        isotopes = mode_audit.sets[COLLECTION]
        # The node that made the record fitted mode 0 alone up to version 1,
        # chose between mode 0 and mode 2 in versions 2 and 3, and keeps
        # mode 0 since, or the exponent the record names; it matched within
        # the refine window up to version 2, and searched for the axis since,
        # weighing each candidate against its ion's other lines since 4
        node_version = quality.get("node_version") or _MODE0_ONLY_NODE_VERSION
        model = 0 if node_version <= _MODE0_ONLY_NODE_VERSION else None
        windowed = node_version <= _WINDOWED_NODE_VERSION
        mark_contradicted = node_version > _UNMARKED_NODE_VERSION
        gain_rule = _MODE0_ONLY_NODE_VERSION < node_version <= _GAIN_RULE_NODE_VERSION
        # The usual record was fitted with the mode's own settings: then the
        # collection's refit in that model above is this refit already, if
        # it matched and chose as the record's node did: a record of version
        # 4 or later, which weighs candidates and keeps mode 0 as it does
        result = (
            refits.get(f"{COLLECTION}/{model_name(model)}")
            if mark_contradicted
            else None
        )
        if result is None or params != mode_audit.params:
            result = await _refit(
                stored,
                params,
                isotopes,
                resolution,
                model=model,
                windowed=windowed,
                mark_contradicted=mark_contradicted,
                gain_rule=gain_rule,
            )
        reproduction = reproduce(result, record, isotopes, params)

    peaks = stored.peaks
    strong = (peaks.polarity.values == mode_audit.polarity) & (
        peaks.signal_to_noise.values >= config.family_snr
    )
    return FileAudit(
        row=row,
        fits=fits,
        warnings=warnings,
        retained=retained,
        matched=matched,
        readings=readings,
        set_readings=set_readings,
        strong_tofs=np.asarray(peaks.tof.values[strong], dtype=np.float64),
        estimated=len(stored.estimated),
        reproduction=reproduction,
        unfitted=unfitted,
        neighbours=neighbours,
    )


def neighbours_of(readings: pd.DataFrame) -> dict[str, dict]:
    """Each reading's ``audit.NEIGHBOUR_COLUMNS``, by its ion label; none
    where the refit read none."""
    columns = [column for column in audit.NEIGHBOUR_COLUMNS if column in readings]
    if len(columns) < len(audit.NEIGHBOUR_COLUMNS):
        return {}
    return {
        label: dict(zip(columns, values))
        for label, *values in zip(
            readings.ion_label, *(readings[column] for column in columns)
        )
    }


async def _refit(
    stored: audit.StoredPeaks,
    params: CalibrationFitParams,
    isotopes: pd.DataFrame,
    resolution,
    model: int | None = 0,
    windowed: bool = False,
    mark_contradicted: bool = True,
    gain_rule: bool = False,
) -> audit.Refit:
    """One refit, or a failed fit with the reason when the refit raises.

    A least-squares failure under one set must not cost the file its other
    fits, or the comparison would drop exactly the files a set does worst on.
    """
    try:
        return await audit.refit(
            stored,
            params,
            isotopes,
            resolution,
            model=model,
            windowed=windowed,
            mark_contradicted=mark_contradicted,
            gain_rule=gain_rule,
        )
    except Exception as error:  # noqa: BLE001 - recorded as this fit's failure
        runtime.logger.opt(exception=True).debug(f"Refit of {stored.filename} raised")
        return audit.Refit(
            fit=None,
            warning=None,
            error=f"the refit raised {type(error).__name__}",
            readings=pd.DataFrame(
                columns=["ion_label", "mz", "sample_peak_tof", "sample_peak_mz"]
            ),
            retained=frozenset(),
        )


def reproduce(
    result: audit.Refit,
    record: dict,
    isotopes: pd.DataFrame,
    params: CalibrationFitParams,
) -> dict:
    """How far a refit under the record's own settings lands from the record.

    Over the TOF span of the calibrants the refit kept. Where it did not land,
    the likeliest reason is said: a set that now offers fewer lines than the
    record kept was edited after the file was fitted.
    """
    n_record = record["quality"].get("n_points")
    offered = int((isotopes.relative_abundance >= params.isotope_abundance_min).sum())
    outcome = {
        "n_record": n_record,
        "n_refit": len(result.retained),
        "difference_ppm": None,
        "reproduced": False,
        "reason": None,
    }
    if result.fit is None:
        outcome["reason"] = f"no refit: {result.error or result.warning}"
        return outcome
    kept = result.readings[result.readings.ion_label.isin(result.retained)]
    difference = audit.axis_difference_ppm(
        result.fit,
        record,
        (float(kept.sample_peak_tof.min()), float(kept.sample_peak_tof.max())),
    )
    outcome["difference_ppm"] = difference
    outcome["reproduced"] = difference <= REPRODUCED_PPM
    if not outcome["reproduced"]:
        if n_record is not None and offered < n_record:
            outcome["reason"] = (
                f"the collection offers {offered} line(s) and the record kept "
                f"{n_record}: it was edited after the file was fitted"
            )
        elif n_record is not None and n_record != len(result.retained):
            outcome["reason"] = (
                f"the refit kept {len(result.retained)} point(s), the record {n_record}"
            )
        else:
            outcome["reason"] = "the same number of points, other peaks"
    return outcome


# --- Summaries ---


@dataclass
class ModeSummary:
    """What the files of one mode came to, fit by fit."""

    mode_name: str
    polarity: str
    fit_names: list[str]
    band_labels: list[str]
    notes: list[str]
    #: The largest IQR of a family offset that reads the axis, as a share of
    #: its window
    family_peaked_iqr: float
    #: The fewest peaks a family offset that reads the axis rests on
    family_min_peaks: int
    files: int = 0
    unreadable: Counter = field(default_factory=Counter)
    estimated_files: int = 0
    #: Files whose record is the converter's, left out of the stored fit
    unfitted: int = 0
    fitted: Counter = field(default_factory=Counter)
    failed: dict[str, Counter] = field(default_factory=lambda: defaultdict(Counter))
    points: dict[str, list] = field(default_factory=lambda: defaultdict(list))
    spans: dict[str, list] = field(default_factory=lambda: defaultdict(list))
    #: (fit, ion label) -> {"used": [...], "held_out": [...]}
    ion_errors: dict = field(
        default_factory=lambda: defaultdict(lambda: {"used": [], "held_out": []})
    )
    #: (set, ion label) -> files it matched in; (fit, label) -> files kept in
    matched: Counter = field(default_factory=Counter)
    kept: Counter = field(default_factory=Counter)
    set_files: Counter = field(default_factory=Counter)
    #: ion label -> exact m/z, and the series it belongs to, if any
    ion_mz: dict = field(default_factory=dict)
    ion_series: dict = field(default_factory=dict)
    ion_sets: dict = field(default_factory=lambda: defaultdict(set))
    #: (fit, band) -> {"used": [...], "held_out": [...]}
    band_errors: dict = field(
        default_factory=lambda: defaultdict(lambda: {"used": [], "held_out": []})
    )
    #: (fit, mechanism, band) -> (offset, window) pairs, ppm
    family: dict = field(default_factory=lambda: defaultdict(list))
    reproduction: list = field(default_factory=list)
    #: (set, ion label) -> neighbour column -> its value in each file the
    #: set matched the ion in
    neighbours: dict = field(
        default_factory=lambda: defaultdict(lambda: defaultdict(list))
    )


def _set_of(fit_name: str) -> str:
    """The set a fit was made under: its name less the model, ``/modeN``."""
    return fit_name.rsplit("/", 1)[0]


def summarise_file(
    summary: ModeSummary, file: FileAudit, mode_audit: ModeAudit, config: Config
) -> None:
    """Add one file's evaluations to its mode's summary."""
    summary.files += 1
    summary.estimated_files += bool(file.estimated)
    summary.unfitted += file.unfitted
    for set_name, labels in file.matched.items():
        summary.set_files[set_name] += 1
        for label in labels:
            summary.matched[(set_name, label)] += 1
    for set_name, by_label in file.neighbours.items():
        for label, values in by_label.items():
            for column, value in values.items():
                summary.neighbours[(set_name, label)][column].append(value)
    for label, (mz, _) in file.readings.items():
        summary.ion_mz[label] = mz
    if not mode_audit.series.empty:
        for label, name, n in zip(
            mode_audit.series.ion_label,
            mode_audit.series.series,
            mode_audit.series.series_n,
        ):
            summary.ion_series[label] = (name, int(n))
    for set_name, isotopes in mode_audit.sets.items():
        for label in isotopes.ion_label:
            summary.ion_sets[label].add(set_name)

    for name in summary.fit_names:
        fit = file.fits.get(name)
        if fit is None:
            # A file with no record, or with the converter's (counted as
            # unfitted), has no stored fit to fail
            if name in file.fits:
                summary.failed[name][file.warnings.get(name) or "no fit"] += 1
            continue
        summary.fitted[name] += 1
        # A set's fits are read at the peaks that set matched; the stored
        # record, which no set stands for, at the first set's
        readings = {
            **file.readings,
            **file.set_readings.get(_set_of(name), {}),
        }
        labels = list(readings)
        exact = np.array([readings[label][0] for label in labels], dtype=np.float64)
        tofs = np.array([readings[label][1] for label in labels], dtype=np.float64)
        ion_bands = audit.band_of(exact, config.band_edges)
        used_labels = file.retained.get(name)
        if used_labels is not None:
            summary.points[name].append(len(used_labels))
            kept_mz = [readings[label][0] for label in used_labels]
            if kept_mz:
                summary.spans[name].append((min(kept_mz), max(kept_mz)))
            for label in used_labels:
                summary.kept[(name, label)] += 1
        if labels:
            errors = audit.ppm_error(tofs, exact, fit)
            for label, error, band in zip(labels, errors, ion_bands):
                bucket = (
                    "used"
                    if used_labels is not None and label in used_labels
                    else "held_out"
                )
                summary.ion_errors[(name, label)][bucket].append(float(error))
                summary.band_errors[(name, int(band))][bucket].append(float(error))
        if file.strong_tofs.size:
            strong_mz = np.asarray(
                tof_to_mass(file.strong_tofs, fit["mode"], fit["par"]), dtype=np.float64
            )
            for family in mode_audit.families:
                mz, offsets, windows = family.offsets_ppm(
                    strong_mz, config.family_window_ppm, config.family_window_spacing
                )
                for band, offset, window in zip(
                    audit.band_of(mz, config.band_edges), offsets, windows
                ):
                    summary.family[(name, family.mechanism, int(band))].append(
                        (float(offset), float(window))
                    )
    if file.reproduction is not None:
        summary.reproduction.append(
            {"sample_file_id": file.row.sample_file_id, **file.reproduction}
        )


def summary_dict(summary: ModeSummary) -> dict:
    """A mode's summary as plain data, for the report and the JSON."""
    fits = {}
    for name in summary.fit_names:
        spans = summary.spans.get(name) or []
        fits[name] = {
            "fitted": summary.fitted[name],
            "failed": dict(summary.failed[name]),
            "points": audit.spread(summary.points.get(name) or []),
            "span": (
                [
                    float(np.median([s[0] for s in spans])),
                    float(np.median([s[1] for s in spans])),
                ]
                if spans
                else None
            ),
            "ions": [],
            "bands": [],
        }
        for label in sorted(summary.ion_mz, key=lambda label: summary.ion_mz[label]):
            errors = summary.ion_errors.get((name, label))
            if errors is None:
                continue
            set_name = _set_of(name)
            in_set = set_name in summary.ion_sets.get(label, set())
            fits[name]["ions"].append(
                {
                    "ion": label,
                    "mz": summary.ion_mz[label],
                    "series": summary.ion_series.get(label),
                    "calibrant": in_set,
                    "presence": (
                        summary.matched[(set_name, label)] / summary.set_files[set_name]
                        if in_set and summary.set_files[set_name]
                        else None
                    ),
                    "kept": (
                        summary.kept[(name, label)] / summary.fitted[name]
                        if in_set and summary.fitted[name]
                        else None
                    ),
                    "used": audit.spread(errors["used"]),
                    "held_out": audit.spread(errors["held_out"]),
                    # Read per set: an ion the set does not hold has none
                    **neighbour_medians(summary.neighbours.get((set_name, label))),
                }
            )
        for index, band in enumerate(summary.band_labels):
            errors = summary.band_errors.get(
                (name, index), {"used": [], "held_out": []}
            )
            families = {
                mechanism: audit.family_spread(
                    [offset for offset, _ in readings],
                    [window for _, window in readings],
                    summary.family_peaked_iqr,
                    summary.family_min_peaks,
                )
                for (fit, mechanism, band_index), readings in summary.family.items()
                if fit == name and band_index == index
            }
            if (
                not errors["used"]
                and not errors["held_out"]
                and not any(families.values())
            ):
                continue
            fits[name]["bands"].append(
                {
                    "band": band,
                    "used": audit.spread(errors["used"]),
                    "held_out": audit.spread(errors["held_out"]),
                    "families": families,
                }
            )
    checked = summary.reproduction
    reproduced = [entry for entry in checked if entry["reproduced"]]
    differences = [
        entry["difference_ppm"]
        for entry in checked
        if entry["difference_ppm"] is not None
    ]
    return {
        "mode": summary.mode_name,
        "polarity": summary.polarity,
        "files": summary.files,
        "unreadable": dict(summary.unreadable),
        "estimated_files": summary.estimated_files,
        "unfitted": summary.unfitted,
        "notes": summary.notes,
        "reproduction": {
            "checked": len(checked),
            "reproduced": len(reproduced),
            "worst_ppm": max(differences) if differences else None,
            "mismatches": [entry for entry in checked if not entry["reproduced"]],
        },
        "fits": fits,
    }


def neighbour_medians(values: dict | None) -> dict:
    """What sits beside an ion's peak, as the median over the files the
    set matched it in.

    :param values: Neighbour column to its value per file
        (``ModeSummary.neighbours``), or None where the set never matched it
    :return: ``neighbour``, the nearest other peak's ``distance_fwhm`` and
        ``ratio``; ``c13_below``, the peak below's 13C line's
        ``distance_fwhm``, the peak's ``ratio`` and the centroid shift its
        13C line would cause, ``shift_ppm``; each a median over the ``n``
        files that read it, and ``n_bound``, in how many of them the shift
        was the upper bound, the peak below being no line of the set. None
        where no file read it.
    """

    def median(column: str) -> tuple[float | None, int]:
        numbers = np.asarray(
            [
                float(value)
                for value in (values or {}).get(column, [])
                if value is not None and np.isfinite(float(value))
            ],
            dtype=np.float64,
        )
        return (float(np.median(numbers)) if numbers.size else None), int(numbers.size)

    distance, n_neighbour = median("neighbour_fwhm")
    ratio, _ = median("neighbour_ratio")
    c13_distance, n_c13 = median("c13_fwhm")
    c13_ratio, _ = median("c13_ratio")
    shift, _ = median("c13_shift_ppm")
    bound = [
        value
        for value in (values or {}).get("c13_bound", [])
        if isinstance(value, (bool, np.bool_))
    ]
    return {
        "neighbour": (
            {"distance_fwhm": distance, "ratio": ratio, "n": n_neighbour}
            if n_neighbour
            else None
        ),
        "c13_below": (
            {
                "distance_fwhm": c13_distance,
                "ratio": c13_ratio,
                "shift_ppm": shift,
                "n": n_c13,
                "n_bound": int(sum(bool(value) for value in bound)),
            }
            if n_c13
            else None
        ),
    }


# --- The report ---


def _ppm(stats: dict | None) -> str:
    if stats is None:
        return "-"
    return f"{stats['median']:+.1f} (IQR {stats['iqr']:.1f}, n {stats['n']})"


def _family(stats: dict | None) -> str:
    """A family offset, or why it is no reading."""
    if stats is None:
        return "-"
    window = f"within +-{stats['window_ppm']:.0f} ppm"
    if stats["peaked"]:
        return f"{_ppm(stats)} {window}"
    if stats["n"] < stats["min_peaks"]:
        return (
            f"no reading: too few peaks {window} "
            f"(n {stats['n']}, fewer than {stats['min_peaks']})"
        )
    return f"no reading: flat {window} (IQR {stats['iqr']:.1f}, n {stats['n']})"


def _share(value: float | None) -> str:
    return "-" if value is None else f"{100 * value:.0f}%"


def _neighbours(ion: dict) -> str:
    """What sits beside an ion's peak, for its report line; empty for none."""
    neighbour, below = ion.get("neighbour"), ion.get("c13_below")
    parts = []
    if neighbour and neighbour["distance_fwhm"] is not None:
        ratio = neighbour["ratio"]
        parts.append(
            f"neighbour {neighbour['distance_fwhm']:.2f} FWHM"
            + (f" x{ratio:.2g}" if ratio is not None else "")
        )
    if below and below["shift_ppm"] is not None:
        parts.append(
            f"13C below {below['distance_fwhm']:.2f} FWHM, shift "
            + ("up to " if below["n_bound"] else "")
            + f"{below['shift_ppm']:+.1f} ppm"
        )
    return "".join(f" | {part}" for part in parts)


def log_summary(summary: dict, config: Config) -> None:
    """Say what one mode's files came to."""
    log = runtime.logger.info
    log(
        f"- Mode '{summary['mode']}' ({summary['polarity']}): {summary['files']} "
        f"file(s) audited."
    )
    if summary["unreadable"]:
        log(
            "    Could not be read: "
            + ", ".join(f"{n} ({kind})" for kind, n in summary["unreadable"].items())
        )
    if summary["estimated_files"]:
        log(
            f"    {summary['estimated_files']} file(s) had candidate peaks with no "
            "stored timeseries; they were ranked by their stored sum, where the "
            "node would have computed the timeseries."
        )
    if summary["unfitted"]:
        log(
            f"    {summary['unfitted']} file(s) carry the converter's own "
            "calibration (unfitted), which does not place the stored TOF index; "
            f"they have no '{STORED}' fit."
        )
    for note in summary["notes"]:
        log(f"    {note}")

    reproduction = summary["reproduction"]
    if reproduction["checked"]:
        worst = reproduction["worst_ppm"]
        log(
            f"    Node fits reproduced to {REPRODUCED_PPM} ppm: "
            f"{reproduction['reproduced']} of {reproduction['checked']}"
            + (f" (largest difference {worst:.4f} ppm)" if worst is not None else "")
        )
        for entry in reproduction["mismatches"][:_MISMATCHES_LISTED]:
            difference = entry["difference_ppm"]
            log(
                f"      {entry['sample_file_id']}: "
                + (f"{difference:.3f} ppm, " if difference is not None else "")
                + f"{entry['reason']}"
            )
        if len(reproduction["mismatches"]) > _MISMATCHES_LISTED:
            log(
                f"      ...and {len(reproduction['mismatches']) - _MISMATCHES_LISTED} more."
            )
    elif COLLECTION in summary["fits"]:
        log("    No file carries a node fit to reproduce.")

    for name, fit in summary["fits"].items():
        failed = ", ".join(f"{n} {reason}" for reason, n in fit["failed"].items())
        span = fit["span"]
        log(
            f"    Fit {name}: {fit['fitted']} fitted"
            + (f"; failed: {failed}" if failed else "")
            + (
                f"; points {fit['points']['median']:g} (median)"
                if fit["points"]
                else ""
            )
            + (
                f"; calibrants span {span[0]:.0f}-{span[1]:.0f} Th (median)"
                if span
                else ""
            )
        )
        for ion in fit["ions"]:
            series = ion["series"]
            what = (
                f"series {series[0]} n={series[1]}"
                if series
                else ("calibrant" if ion["calibrant"] else "other set")
            )
            log(
                f"      {ion['ion']:<32} {what:<26} present {_share(ion['presence']):>4}"
                f" kept {_share(ion['kept']):>4} | used {_ppm(ion['used'])}"
                f" | held out {_ppm(ion['held_out'])}" + _neighbours(ion)
            )
        for band in fit["bands"]:
            held_out = band["held_out"]
            log(
                f"      {band['band']:>8} Th: used {_ppm(band['used'])}; held out "
                f"{_ppm(held_out)}"
                + (f", RMS {held_out['rms']:.1f}" if held_out else "")
            )
            for mechanism, offsets in band["families"].items():
                log(f"               family CHO under {mechanism}: {_family(offsets)}")
    log(
        "    Errors in ppm of the exact m/z, as median (IQR, count) over the files; "
        "'used' where the fit kept the ion, 'held out' where it did not. The "
        "stored record keeps no list of what it was fitted on, so all of its "
        "errors count as held out. Beside a calibrant, as the median over the "
        "files that matched it: the nearest other peak's distance in FWHM and "
        "its intensity over the calibrant's, and the centroid shift the 13C "
        "line of the peak 1.003 Th below would cause, 'up to' where that peak "
        "is no line of the set and its carbon count a bound. "
        "A family offset is read only where its IQR "
        f"is at most {config.family_peaked_iqr:g} of its window and it rests "
        f"on at least {config.family_min_peaks} peaks; where the offsets fill "
        "the window, or are too few, its median says nothing of the axis and is "
        "not given."
    )


async def run_audit(config: Config) -> dict:
    """Audit the instrument's files, log the report, and return it."""
    rows = await select_files(config)
    log = runtime.logger.info
    log(
        f"TOF calibration audit of {config.instrument}: {len(rows)} file(s) acquired "
        f"{config.first_day} to {config.last_day} (UTC)"
        + (f", {config.per_day} per day" if config.per_day else "")
        + f"; models {', '.join(model_name(m) for m in config.models)}."
    )
    by_mode = defaultdict(list)
    for row in rows:
        by_mode[row.ionization_mode_id].append(row)

    report = {
        "instrument": config.instrument,
        "from": config.first_day.isoformat(),
        "to": config.last_day.isoformat(),
        "per_day": config.per_day,
        "models": [model_name(model) for model in config.models],
        "modes": [],
        "files": [],
        "unreadable": [],
    }
    report["without_mode"] = len(by_mode.pop(None, []))
    if report["without_mode"]:
        log(f"  {report['without_mode']} file(s) have no ionization mode; left out.")

    gate = asyncio.Semaphore(_FILE_CONCURRENCY)
    for mode_id, mode_rows in by_mode.items():
        async with async_session() as session:
            mode = await session.get(IonizationMode, mode_id)
        if mode is None:
            continue
        if config.mode is not None and mode.ionization_mode_name != config.mode:
            continue
        mode_audit = await prepare_mode(mode, config, mode_rows[0].filename)
        names = [STORED, *fit_names(mode_audit, config.models)]
        summary = ModeSummary(
            mode_name=mode.ionization_mode_name,
            polarity=mode.ionization_mode_polarity,
            fit_names=names,
            band_labels=audit.band_labels(config.band_edges),
            notes=mode_audit.notes,
            family_peaked_iqr=config.family_peaked_iqr,
            family_min_peaks=config.family_min_peaks,
        )

        async def one(row: FileRow) -> FileAudit | str:
            """The file's audit, or why it could not be read."""
            async with gate:
                try:
                    return await audit_file(row, mode_audit, config)
                except Exception as error:  # noqa: BLE001 - one file's failure
                    cause = unreadable_cause(error)
                    runtime.logger.opt(exception=True).debug(
                        f"Could not audit {row.filename}: {cause}"
                    )
                    return cause

        audited = await asyncio.gather(*(one(row) for row in mode_rows))
        for row, file in zip(mode_rows, audited):
            if isinstance(file, str):
                summary.unreadable[file] += 1
                report["unreadable"].append(
                    {
                        "sample_file_id": row.sample_file_id,
                        "acquired": row.acquired.isoformat(),
                        "mode": mode.ionization_mode_name,
                        "cause": file,
                    }
                )
                continue
            summarise_file(summary, file, mode_audit, config)
            report["files"].append(
                {
                    "sample_file_id": file.row.sample_file_id,
                    "acquired": file.row.acquired.isoformat(),
                    "mode": mode.ionization_mode_name,
                    "fits": {
                        name: {
                            "fit": fit,
                            "warning": file.warnings.get(name),
                            "points": len(file.retained.get(name, ())) or None,
                        }
                        for name, fit in file.fits.items()
                    },
                    "estimated_peaks": file.estimated,
                    "unfitted": file.unfitted,
                    "reproduction": file.reproduction,
                }
            )
        mode_report = summary_dict(summary)
        log_summary(mode_report, config)
        report["modes"].append(mode_report)
    return report


async def run() -> None:
    """Read the configuration, initialise the database and run the audit."""
    config = read_config()
    await configure_database_engine()
    report = await run_audit(config)
    if config.as_json:
        # After the report: the log is written from a queue, and the
        # document is to be the last line.
        await runtime.logger.complete()
        sys.stdout.write(json.dumps(report, default=str) + "\n")
        sys.stdout.flush()


def main() -> None:
    """Entry point for ``mascope dev|prod db script run``."""
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        runtime.logger.info("Cancelled by user (Ctrl+C)")
    except Exception as e:
        runtime.logger.exception(f"Script failed: {e}")
        raise


if __name__ == "__main__":
    main()
