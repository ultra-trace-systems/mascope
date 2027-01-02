"""The instrument rows: made wherever an instrument's name is written.

An instrument is a row of its own (``db.models.Instrument``) that outlives its
files. Every table that names an instrument in a free-text ``instrument``
column carries the row's id beside it, and this module is how a writer gets
that id: by name, spelled exactly as written, the row made if there is none.

Two ways in, by what the writer knows:

- :func:`record_instrument_seen` when a file of the instrument is registered.
  The file is the evidence: it fills what the reader reported (the class, the
  vendor, the model, and the model's PSI-MS term from
  ``mascope_backend.vocabulary``) and moves ``last_seen_utc``.
- :func:`instrument_id_for` everywhere else - a dataset, a mode's scope, a
  paired device, a notification, a method binding, an instrument function.
  Those name an instrument without being evidence of it, so they only make
  sure the row exists and touch nothing on it.

Both run in the caller's session and leave the commit to it, so a row and the
link to it are written together or not at all.
"""

from datetime import datetime, timezone

from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from mascope_backend import vocabulary
from mascope_backend.db import Instrument
from mascope_backend.db.id import gen_id
from mascope_file.name import (
    IONICON,
    THERMO_RAW,
    TOFWERK_H5,
    VENDOR_BY_SOURCE_FORMAT,
)


#: The source format of a file whose props record none, by instrument class:
#: only Thermo's and TofDaq's files were converted before it was recorded.
_UNRECORDED_FORMAT = {"orbi": THERMO_RAW, "tof": TOFWERK_H5}

#: The reagent ion of proton transfer reaction, as the PSI-MS term defines it.
_HYDRONIUM = "H3O+"


def _named(name: str | None) -> bool:
    return bool(name and name.strip())


def model_in_props(props: dict | None) -> str | None:
    """The instrument model a file's props name, or None.

    :param props: A sample file's ``.props``, None when there are none.
    :return: ``instrument_model``, else the axis fingerprint's
        ``source.instrument_model``; None when neither names one.
    :rtype: str | None
    """
    if not isinstance(props, dict):
        return None
    model = props.get("instrument_model")
    if isinstance(model, str) and model.strip():
        return model.strip()
    document = props.get("axis_fingerprint")
    source = document.get("source") if isinstance(document, dict) else None
    model = source.get("instrument_model") if isinstance(source, dict) else None
    if isinstance(model, str) and model.strip():
        return model.strip()
    return None


def vendor_in_props(props: dict | None, instrument_type: str | None) -> str | None:
    """The maker of the instrument a file was measured on, by the file's props.

    :param props: The sample file's ``.props``, None when there are none.
    :param instrument_type: The file's class, which says what format a file
        whose props record none has.
    :return: ``vendor``, else the one ``source_format`` implies; None for a
        file of an unknown class whose props name neither.
    :rtype: str | None
    """
    if not isinstance(props, dict):
        props = {}
    vendor = props.get("vendor")
    if isinstance(vendor, str) and vendor.strip():
        return vendor.strip()
    source_format = props.get("source_format") or _UNRECORDED_FORMAT.get(
        instrument_type or ""
    )
    return VENDOR_BY_SOURCE_FORMAT.get(source_format)


def ionized_by_ptr(props: dict | None) -> bool:
    """Whether a file's ions were made by proton transfer reaction, from H3O+.

    An Ionicon instrument makes them so unless it is set to another reagent ion,
    so this takes the summary of the file's acquisition to answer yes. It says no
    to a file without one (a TofDaq file's reagent is not read), to one that names
    another reagent, and to one that switched between two, named or not. A file
    with a summary that does not name its one reagent is taken as H3O+'s.

    :param props: The sample file's ``.props``, None when there are none.
    :rtype: bool
    """
    if vendor_in_props(props, None) != IONICON:
        return False
    params = props.get("acquisition_params")
    if not params:
        return False
    reagents = (params.get("reagent") or {}).get("reagents") or []
    return len(reagents) < 2 and all(
        entry.get("reagent") in (None, _HYDRONIUM) for entry in reagents
    )


async def instrument_id_for(session: AsyncSession, name: str | None) -> str | None:
    """The id of the instrument row named ``name``, made if there is none.

    Touches nothing on a row that exists, so it takes no lock on it: a writer
    deep in a long transaction can call it without holding up every other
    writer of the same instrument until it commits.

    :param session: The caller's session; the row is made in its transaction.
    :param name: The instrument's name, as the writer spells it.
    :return: The row's id, or None for no name.
    """
    if not _named(name):
        return None
    await session.execute(
        insert(Instrument)
        .values(
            instrument_id=gen_id(16),
            name=name,
            created_utc=datetime.now(timezone.utc),
        )
        .on_conflict_do_nothing(index_elements=[Instrument.name])
    )
    return (
        await session.execute(
            select(Instrument.instrument_id).where(Instrument.name == name)
        )
    ).scalar_one()


async def record_instrument_seen(
    session: AsyncSession,
    name: str | None,
    *,
    instrument_type: str | None = None,
    vendor: str | None = None,
    model: str | None = None,
) -> str | None:
    """Make or touch the row of the instrument a registered file names.

    What the row does not know yet the file fills: the class and the vendor.
    A model the file reports replaces the one the row
    holds, and a file that reports none leaves it, so a file converted before
    the model was read cannot erase it. ``cv_term`` follows the model it
    stands beside: the accession ``vocabulary.instrument_model_term`` gives
    it, NULL for a model the vocabulary has no term for (a family name, most
    TOFs), never a nearby one. The row holds the accession alone; its name
    and every other term stay in the vocabulary. ``last_seen_utc`` moves to
    now.

    :param session: The caller's session; the row is written in its
        transaction and locked until it ends, which on registration is short.
    :param name: The instrument's name, as the file's name spells it.
    :param instrument_type: The class the reader read the file as.
    :param vendor: The instrument's maker by the file's content, None for
        none.
    :param model: The model the reader reported, None for none.
    :return: The row's id, or None for no name.
    """
    if not _named(name):
        return None
    now = datetime.now(timezone.utc)
    model = model or None
    term = vocabulary.instrument_model_term(model)
    statement = insert(Instrument).values(
        instrument_id=gen_id(16),
        name=name,
        instrument_type=instrument_type,
        vendor=vendor or None,
        model=model,
        cv_term=term.accession if term else None,
        created_utc=now,
        last_seen_utc=now,
    )
    excluded = statement.excluded
    statement = statement.on_conflict_do_update(
        index_elements=[Instrument.name],
        set_={
            "instrument_type": func.coalesce(
                Instrument.instrument_type, excluded.instrument_type
            ),
            "vendor": func.coalesce(Instrument.vendor, excluded.vendor),
            "model": func.coalesce(excluded.model, Instrument.model),
            "cv_term": case(
                (excluded.model.is_not(None), excluded.cv_term),
                else_=Instrument.cv_term,
            ),
            "last_seen_utc": func.greatest(
                Instrument.last_seen_utc, excluded.last_seen_utc
            ),
        },
    ).returning(Instrument.instrument_id)
    return (await session.execute(statement)).scalar_one()
