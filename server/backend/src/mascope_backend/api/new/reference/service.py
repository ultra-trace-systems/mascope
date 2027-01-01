"""Backend read path over the mirrored reference compounds.

Thin wrappers that bind the ``mascope_reference`` query interface to the app's
async session. The query logic (canonicalization, active-version filtering,
mass windows) lives in the library; this module only supplies a session and
returns plain dicts for the API/notification layers. :func:`list_sources` and
:func:`source_compounds` read the mirror for a person rather than for an
annotation: which sources are loaded, and what one of them holds.
"""

from dataclasses import asdict
from functools import cache

from mascope_backend.api.new.reference.licenses import reference_license_gate
from mascope_backend.db import async_session
from mascope_reference import active_sources as _active_sources
from mascope_reference import annotate_formulas as _annotate_formulas
from mascope_reference import by_mass_window as _by_mass_window
from mascope_reference import catalogue
from mascope_reference import known_listings as _known_listings
from mascope_reference import read_name_universe as _read_name_universe
from mascope_reference import source_compounds as _source_compounds
from mascope_reference.adapters.peaklist import list_citations
from mascope_reference.dedup import collapse_by_inchikey
from mascope_reference.peaklist import REFERENCE_KEYS
from mascope_reference.query import SourceRow
from mascope_reference.record import ReferenceRecord
from mascope_reference.universe import UniverseReading
from mascope_reference.universe_roles import UniverseRoles
from mascope_tools.composition.known_window import KnownWindow


def _to_dict(record: ReferenceRecord) -> dict:
    """Serialize a reference record for API responses."""
    return record.model_dump()


async def annotate_formulas(
    formulas: list[str], collapse: bool = True
) -> dict[str, list[dict]]:
    """Look up known compounds for many formulas in one indexed query.

    By default the per-source records for each formula are collapsed on
    InChIKey into one identity per compound (contributing sources preserved in
    ``xrefs['sources']``), which is what an analyst wants to read. Pass
    ``collapse=False`` to keep the raw one-row-per-(compound, source) records -
    needed for license-aware filtering.

    :param formulas: Assigned/neutral formulas to annotate (any notation).
    :param collapse: Collapse each formula's records on InChIKey. Defaults True.
    :return: Mapping of each input formula to its known-compound records.
    """
    async with async_session() as session:
        annotated = await _annotate_formulas(session, formulas)
    return {
        formula: [
            _to_dict(record)
            for record in (collapse_by_inchikey(records) if collapse else records)
        ]
        for formula, records in annotated.items()
    }


async def by_mass_window(mz: float, ppm: float) -> list[dict]:
    """Return known compounds within ``ppm`` of neutral mass ``mz``.

    :param mz: Neutral monoisotopic mass to search around.
    :param ppm: Half-width of the window in parts per million.
    :return: Matching known-compound records ordered by mass.
    """
    async with async_session() as session:
        records = await _by_mass_window(session, mz, ppm)
    return [_to_dict(record) for record in records]


async def known_listings(
    formulas: list[str],
    *,
    licenses: list[str] | None = None,
    ceiling: KnownWindow | None = None,
    polarity: str | None = None,
    regimes: frozenset[str] | None = None,
) -> dict[str, dict]:
    """What the reference lists name each formula as, where a run would match it.

    Stage A's own scope over a handful of formulas
    (:func:`mascope_reference.known.known_listings`): neutral records of the
    sample's polarity, inside each source's window under the ceiling, radicals
    only where a source allows them. The structure columns are not read.

    :param formulas: Neutral formulas, in any notation.
    :param licenses: Keep only records under these licences; None keeps all.
    :param ceiling: The chemistry context's ceiling, or None for none.
    :param polarity: ``positive`` or ``negative``, or None for any.
    :param regimes: The regimes the run read the lists under; None reads
        every list (``mascope_reference.selection.SourceSelection.read_for``).
    :return: Per formula a list names, its identities as dicts and the count of
        records that name it, the ones past the identity cap included.
    """
    async with async_session() as session:
        listings = await _known_listings(
            session,
            formulas,
            licenses=None if licenses is None else set(licenses),
            ceiling=ceiling,
            polarity=polarity,
            regimes=regimes,
        )
    return {
        formula: {
            "identities": [asdict(identity) for identity in listing.identities],
            "total": listing.total,
        }
        for formula, listing in listings.items()
    }


@cache
def universe_roles() -> UniverseRoles:
    """The roles the name universe counts under: the committed file, read once
    per process, as the shipped lists are."""
    return UniverseRoles.load()


async def name_universe(
    formulas: list[str], *, licenses: list[str] | None = None
) -> UniverseReading:
    """The name universe's verdict on each of these neutral formulas.

    Every record of the loaded sources, uncapped
    (:func:`mascope_reference.universe.read_name_universe`), under the
    committed roles (:func:`universe_roles`).

    :param formulas: Neutral formulas, in any notation.
    :param licenses: The licence tags a name may come from; None for any.
    :return: The verdicts by the formula as given, and the universe read.
    """
    async with async_session() as session:
        return await _read_name_universe(
            session, formulas, roles=universe_roles(), licenses=licenses
        )


@cache
def shipped_labels() -> dict[str, str]:
    """The label of every list Mascope ships, by the source name it loads as.

    Read once per process: the lists are files inside the installed package and
    change only with an upgrade, which restarts the process.

    :return: Each shipped list's id mapped to its label; a list without one is
        left out.
    """
    return {
        peak_list.id: peak_list.label for peak_list in catalogue() if peak_list.label
    }


@cache
def shipped_citations() -> dict[str, tuple[str | None, tuple[dict, ...]]]:
    """What every list Mascope ships cites, by the source name it loads as.

    Read once per process, as :func:`shipped_labels` is.

    :return: Each shipped list's id mapped to its data version and its
        citations, as a load of it records them.
    """
    return {
        peak_list.id: (peak_list.data_version, list_citations(peak_list))
        for peak_list in catalogue()
    }


def _references(row: SourceRow) -> list[dict]:
    """The publications a source comes from, each with every reference key.

    What the source row recorded at load. A row loaded before rows recorded
    citations holds NULL; a shipped list's is then read from the installed
    file, but only while the version loaded is the file's, so an older load is
    never cited from a newer file.

    :param row: The source's row.
    :return: Each reference with ``citation``, ``doi``, ``isbn`` and ``note``,
        None where it gives none; empty for a source that cites nothing.
    """
    citations = row.citations
    if citations is None:
        version, shipped = shipped_citations().get(row.name, (None, ()))
        citations = shipped if row.version == version else ()
    return [
        {key: reference.get(key) for key in REFERENCE_KEYS} for reference in citations
    ]


async def list_sources() -> dict:
    """The active compound sources, one row each, sorted by label.

    A spectral library's load is left out (:func:`mascope_reference.active_sources`).

    A shipped list is labelled as its file labels it, any other source by its
    name. ``references`` are the publications the source comes from, as its
    row recorded them at load (:func:`_references`). ``admitted`` says whether the deployment's licence gate
    (:func:`reference_license_gate`) lets Stage A match the source: true for
    every source when no gate is configured, else whether the source's licence
    is one the gate names. ``applies_to_contexts`` are the regimes the source
    is read for and ``always_active`` whether it is read for every sample, as
    its row records them (:mod:`mascope_reference.selection`); both null where
    the row records none, as a source loaded from anything but a list file does.

    :return: ``{"data": [...], "total": N}``.
    """
    async with async_session() as session:
        rows = await _active_sources(session)
    labels = shipped_labels()
    gate = reference_license_gate()
    data = [
        {
            "name": row.name,
            "version": row.version,
            "label": labels.get(row.name, row.name),
            "references": _references(row),
            "license": row.license,
            "polarity": row.polarity,
            "allow_radicals": bool(row.allow_radicals),
            "known_window": row.known_window,
            "record_count": row.record_count,
            "ingested_at": row.ingested_at,
            "admitted": gate is None or row.license in gate,
            "applies_to_contexts": row.applies_to_contexts,
            "always_active": row.always_active,
        }
        for row in rows
    ]
    data.sort(key=lambda source: (source["label"].casefold(), source["name"]))
    return {"data": data, "total": len(data)}


async def active_versions(names: set[str] | None = None) -> dict[str, str]:
    """The active version of each loaded compound source, by the source's name.

    What a list-backed target collection's pin is compared against: a
    collection built from an older version than the one loaded can be updated.
    A source no version of which is active is left out, as is a spectral
    library's load (:func:`mascope_reference.active_sources`).

    :param names: Read only these sources; None reads every one. An empty set
        reads nothing.
    :return: Each active source's name mapped to its active version.
    """
    if names is not None and not names:
        return {}
    async with async_session() as session:
        rows = await _active_sources(session)
    return {row.name: row.version for row in rows if names is None or row.name in names}


def reference_update_available(
    name: str | None, version: str | None, active: dict[str, str]
) -> bool:
    """Whether a newer version of a collection's reference source is loaded.

    :param name: The collection's ``reference_source_name``; None for a
        collection someone built, which has nothing to update to.
    :param version: The version the collection was built from.
    :param active: :func:`active_versions` of the sources concerned.
    :return: True when the source has an active version and it is not the
        pinned one; False for a collection that is not list-backed, and for one
        whose source has no active version left.
    """
    if name is None or name not in active:
        return False
    return active[name] != version


async def source_compounds(
    name: str, *, version: str | None, page: int, limit: int
) -> dict | None:
    """One page of the compounds a source version holds.

    :param name: The source's name.
    :param version: The version to read; None for the active one.
    :param page: Zero-based page.
    :param limit: Rows per page.
    :return: ``{"name", "version", "data": [...], "total": N}``, each row with
        its name, formula, monoisotopic mass, InChIKey, native id, the DOI the
        list cites for it and its tags; None when the source has no such
        version, or is a spectral library's load.
    """
    async with async_session() as session:
        found = await _source_compounds(
            session, name, version=version, limit=limit, offset=page * limit
        )
    if found is None:
        return None
    return {
        "name": name,
        "version": found.version,
        "data": [
            {
                "name": record.name,
                "formula": record.formula,
                "monoisotopic_mass": record.monoisotopic_mass,
                "inchikey": record.inchikey,
                "source_native_id": record.source_native_id,
                "reference": record.xrefs.get("reference"),
                "tags": record.xrefs.get("tags") or [],
            }
            for record in found.records
        ],
        "total": found.total,
    }
