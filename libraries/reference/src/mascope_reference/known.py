"""Bulk known-composition provider for peak-centric Stage A.

Where :mod:`mascope_reference.query` answers "what is this formula" one lookup at
a time (annotation), this answers "give me the whole known set to match against":
the active reference compounds collapsed to **unique canonical formulas**, each
carrying the one-to-many identities that share it. This encodes the load-bearing
split from the convergence design - *matching is formula-based; identity is
one-to-many* - so Stage A pre-computes isotopologues once per formula and attaches
the (possibly several) names afterwards.

What each source contributes is bounded by what its row records
(:mod:`mascope_reference.scope`), so a curated list brings in the silicon,
phosphorus and halogen families no formula grid reaches while a mirror the size
of CompTox stays inside the atmospheric window rather than being expanded into
isotopologues per sample:

- **its window**, intersected with the chemistry context's ceiling;
- **its radical allowance**: an odd-electron formula is matched only from a
  source whose row allows radicals;
- **its polarity**: a source detected in one polarity is not matched against a
  sample measured in the other;
- **its regimes**: a list that declares regimes is read only for a run whose
  environments name one of them, or for a run under no environment at all
  (:meth:`mascope_reference.selection.SourceSelection.read_for`).
"""

import json
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from mascope_reference.normalize import canonical_formula
from mascope_reference.peaklist import is_odd_electron
from mascope_reference.query import _STABLE_ORDER, active_join
from mascope_reference.schema import (
    COMPOUND_KIND,
    reference_compound,
    reference_source,
)
from mascope_reference.scope import SourceScope
from mascope_reference.selection import SourceSelection
from mascope_tools.composition.known_window import KnownWindow


# Rows are consumed in batches rather than materialized in one list: this runs
# once per Stage A, and a mirror the size of CompTox is over a million rows.
_STREAM_BATCH = 2_000

# The columns an identity needs. Deliberately excludes smiles and inchi, which
# are unbounded text this provider never reads - Stage A matches on formula and
# shows a name.
_KNOWN_COLUMNS = (
    reference_compound.c.formula,
    reference_compound.c.monoisotopic_mass,
    reference_compound.c.inchikey,
    reference_compound.c.name,
    reference_compound.c.source_native_id,
    reference_compound.c.xrefs,
    reference_compound.c.license,
)

# What a row's source records about how its compounds may be matched, selected
# beside every compound row: the source table is a handful of rows, so reading
# the scope off the join costs nothing and keeps one stream in one order.
_SCOPE_COLUMNS = (
    reference_source.c.reference_source_id.label("source_id"),
    reference_source.c.known_window,
    reference_source.c.allow_radicals,
    reference_source.c.polarity,
    reference_source.c.applies_to_contexts,
    reference_source.c.always_active,
)

# Cap identities kept per formula so provenance JSON stays bounded even when a
# formula is shared by thousands of compounds in a large mirror.
DEFAULT_MAX_IDENTITIES = 25


@dataclass(frozen=True)
class KnownIdentity:
    """One named compound backing a known formula."""

    name: str | None
    source: str
    license: str
    inchikey: str | None
    source_native_id: str
    xrefs: dict


@dataclass
class KnownComposition:
    """One unique neutral formula plus the identities that share it."""

    formula: str  # canonical Hill order
    monoisotopic_mass: float | None
    identities: list[KnownIdentity] = field(default_factory=list)


async def known_state_fingerprint(session: AsyncSession) -> tuple:
    """Cheap identity of the active reference state, for caching derived data.

    One row per active source suffices: ingest writes a new
    ``reference_source`` row per (source, version) and flips ``is_active``, and
    what a row records about how its compounds may be matched is part of the
    row's entry, so any change to what :func:`iter_known_compositions` would
    return also changes this tuple - a seed that brings a list's window up to
    date without reloading it included. An empty tuple means no active sources -
    the known set is empty without scanning ``reference_compound``.

    Only compound sources count: a spectral library's load holds no compound
    Stage A could match, and a universe-only load's compounds only the name
    universe reads, so loading, activating or pruning either leaves the known
    set, and this tuple, as they were. A row with no kind predates the column
    and is a compound source.

    :param session: Active async session.
    :return: Sorted tuple of (source id, ingestion timestamp, window, radical
        allowance, polarity, selection), one per active compound source.
    """
    rows = (
        await session.execute(
            select(
                reference_source.c.reference_source_id,
                reference_source.c.ingested_at,
                reference_source.c.known_window,
                reference_source.c.allow_radicals,
                reference_source.c.polarity,
                reference_source.c.applies_to_contexts,
                reference_source.c.always_active,
            )
            .where(reference_source.c.is_active.is_(True))
            .where(
                func.coalesce(reference_source.c.kind, COMPOUND_KIND) == COMPOUND_KIND
            )
            .order_by(reference_source.c.reference_source_id)
        )
    ).all()
    return tuple(
        (
            row.reference_source_id,
            row.ingested_at,
            json.dumps(row.known_window, sort_keys=True),
            bool(row.allow_radicals),
            row.polarity,
            SourceSelection.from_row(row),
        )
        for row in rows
    )


def _admitted_statement(
    *,
    licenses: set[str] | None,
    ceiling: KnownWindow | None,
    polarity: str | None,
):
    """The compound rows Stage A may match, before each source's own window.

    :param licenses: Keep only records under these licences; None keeps all.
    :param ceiling: The chemistry context's ceiling; its mass cap is applied
        here, the rest per row by :class:`_Admission`.
    :param polarity: The sample's polarity; a source recording the other one
        contributes nothing.
    :return: A SELECT of the identity and scope columns, active sources only.
    """
    stmt = active_join(*_KNOWN_COLUMNS, *_SCOPE_COLUMNS)
    # Charged species are recorded, not matched: Stage A pairs a NEUTRAL formula
    # with an ionization mechanism, so an intrinsically charged row has no
    # neutral precursor to expand and could only ever produce a false identity
    # (issue #1726). NULL is both the pre-charge-column state and the neutral
    # default, so it passes.
    stmt = stmt.where(
        or_(
            reference_compound.c.charge.is_(None),
            reference_compound.c.charge == 0,
        )
    )
    if licenses is not None:
        stmt = stmt.where(reference_compound.c.license.in_(licenses))
    if polarity is not None:
        stmt = stmt.where(
            or_(
                reference_source.c.polarity.is_(None),
                reference_source.c.polarity == polarity,
            )
        )
    if ceiling is not None and ceiling.max_mass is not None:
        # The ceiling bounds every source, so its mass cap can be left to the
        # index; each source's own cap is applied per row.
        stmt = stmt.where(reference_compound.c.monoisotopic_mass <= ceiling.max_mass)
    # Totally ordered, so which identities survive a cap is the same on every
    # read of the same data rather than whatever order the rows arrive in.
    return stmt.order_by(*_STABLE_ORDER)


class _Admission:
    """Whether a row's source admits its formula.

    Whether the run's regimes read the source at all, its window under the
    ceiling, and whether its radicals may be matched: what each source admits
    is read once, and each (source, formula) decided once - a formula repeats
    within a source only as isomers, and across sources each has its own
    window to answer to. A source the regimes leave out is a curated list of a
    few hundred rows, so its rows are passed over here rather than in SQL: one
    rule, :meth:`SourceSelection.read_for`, decides it everywhere.

    :param ceiling: The chemistry context's ceiling, or None.
    :param regimes: The regimes the run's environments name, or None where no
        environment is in play.
    """

    def __init__(
        self, ceiling: KnownWindow | None, regimes: frozenset[str] | None = None
    ) -> None:
        self._ceiling = ceiling
        self._regimes = regimes
        self._by_source: dict[int, tuple[KnownWindow, bool] | None] = {}
        self._decided: dict[tuple[int, str], bool] = {}

    def __call__(self, row) -> bool:
        key = (row.source_id, row.formula)
        admitted = self._decided.get(key)
        if admitted is None:
            if row.source_id not in self._by_source:
                self._by_source[row.source_id] = self._scope(row)
            scope = self._by_source[row.source_id]
            if scope is None:
                admitted = False
            else:
                window, allow_radicals = scope
                admitted = window.admits(row.formula, row.monoisotopic_mass) and (
                    allow_radicals or not is_odd_electron(row.formula)
                )
            self._decided[key] = admitted
        return admitted

    def _scope(self, row) -> tuple[KnownWindow, bool] | None:
        """The source's window and radical allowance; None where the run's
        regimes do not read it."""
        if not SourceSelection.from_row(row).read_for(self._regimes):
            return None
        source = SourceScope.from_row(row)
        return source.known_window.intersect(self._ceiling), source.allow_radicals


def _identity(row) -> KnownIdentity:
    return KnownIdentity(
        name=row.name,
        source=row.source_name,
        license=row.license,
        inchikey=row.inchikey,
        source_native_id=row.source_native_id,
        xrefs=row.xrefs or {},
    )


async def iter_known_compositions(
    session: AsyncSession,
    *,
    licenses: set[str] | None = None,
    ceiling: KnownWindow | None = None,
    polarity: str | None = None,
    regimes: frozenset[str] | None = None,
    max_identities: int = DEFAULT_MAX_IDENTITIES,
) -> list[KnownComposition]:
    """Return the active known-composition set, deduplicated on canonical formula.

    Reads only active reference sources (via :func:`query.active_join`), keeps each
    compound its source admits, collapses them to one :class:`KnownComposition`
    per canonical formula, and attaches up to ``max_identities`` identities per
    formula. A formula carries the identities of the sources that admit it, and
    only those: one another source holds outside its window lends it nothing.

    :param session: Active async session.
    :param licenses: If given, keep only compounds whose per-record license is in
        this set (commercial gating). ``None`` keeps all.
    :param ceiling: The chemistry context's ceiling on every source's window.
        ``None`` sets none, so each source is bounded by its own row alone.
    :param polarity: The sample's polarity, ``positive`` or ``negative``. A
        source whose row records the other polarity contributes nothing;
        ``None`` matches every source.
    :param regimes: The regimes the run's environments name: a source that
        declares regimes none of which is among them contributes nothing
        (:meth:`SourceSelection.read_for`). ``None``, no environment in play,
        reads every source.
    :param max_identities: Cap on identities retained per formula.
    :return: Known compositions, one per unique formula, ascending by formula.
    """
    stmt = _admitted_statement(licenses=licenses, ceiling=ceiling, polarity=polarity)
    admits = _Admission(ceiling, regimes)
    by_formula: dict[str, KnownComposition] = {}
    # Streamed, not materialized: only the kept set and the decisions stay in
    # memory, so an off-domain mirror costs a scan rather than the whole table
    # resident in the worker.
    result = await session.stream(stmt.execution_options(yield_per=_STREAM_BATCH))
    async for row in result:
        if not admits(row):
            continue
        known = by_formula.get(row.formula)
        if known is None:
            known = KnownComposition(
                formula=row.formula,
                monoisotopic_mass=row.monoisotopic_mass,
                identities=[],
            )
            by_formula[row.formula] = known
        if len(known.identities) < max_identities:
            known.identities.append(_identity(row))
    return list(by_formula.values())


@dataclass
class KnownListing:
    """What the known set names one formula as.

    :param identities: Up to the cap of them, in the stable order.
    :param total: How many compound records name the formula, the ones past the
        cap included.
    """

    identities: list[KnownIdentity] = field(default_factory=list)
    total: int = 0


async def known_listings(
    session: AsyncSession,
    formulas: Iterable[str],
    *,
    licenses: set[str] | None = None,
    ceiling: KnownWindow | None = None,
    polarity: str | None = None,
    regimes: frozenset[str] | None = None,
    max_identities: int = DEFAULT_MAX_IDENTITIES,
) -> dict[str, KnownListing]:
    """The identities the known set holds for each of these formulas.

    Stage A's own scope (:func:`iter_known_compositions`), asked of a handful of
    formulas instead of expanded over the whole set: a record names a formula
    here only where Stage A, for a sample of this polarity under this ceiling,
    would have matched it - neutral, from a source of the sample's polarity,
    inside that source's window, and a radical only from a source that allows
    radicals. The structure columns are not read.

    :param session: Active async session.
    :param formulas: Neutral formulas in any notation; each is canonicalized,
        and the result is keyed by the formula as given.
    :param licenses: As :func:`iter_known_compositions`.
    :param ceiling: As :func:`iter_known_compositions`.
    :param polarity: As :func:`iter_known_compositions`.
    :param regimes: As :func:`iter_known_compositions`.
    :param max_identities: Cap on the identities kept per formula; ``total``
        counts past it.
    :return: A listing per given formula the known set names; a formula it does
        not name is absent.
    """
    canon_to_inputs: dict[str, list[str]] = {}
    for raw in dict.fromkeys(formulas):
        canon = canonical_formula(raw)
        if canon is not None:
            canon_to_inputs.setdefault(canon, []).append(raw)
    if not canon_to_inputs:
        return {}
    stmt = _admitted_statement(
        licenses=licenses, ceiling=ceiling, polarity=polarity
    ).where(reference_compound.c.formula.in_(canon_to_inputs.keys()))
    admits = _Admission(ceiling, regimes)
    by_canon: dict[str, KnownListing] = {}
    for row in (await session.execute(stmt)).all():
        if not admits(row):
            continue
        listing = by_canon.setdefault(row.formula, KnownListing())
        listing.total += 1
        if len(listing.identities) < max_identities:
            listing.identities.append(_identity(row))
    return {
        raw: listing
        for canon, listing in by_canon.items()
        for raw in canon_to_inputs[canon]
    }


@dataclass(frozen=True)
class SourceRead:
    """One compound source a run may read, and whether its regimes read it.

    :param reference_source_id: The source row's id, which names the load.
    :param name: The source's name.
    :param version: The load's version.
    :param read: Whether the run reads it (:meth:`SourceSelection.read_for`).
    :param selection: What the row records of the samples that read it.
    """

    reference_source_id: int
    name: str
    version: str
    read: bool
    selection: SourceSelection

    def record(self) -> dict:
        """The source as a run's snapshot and the launcher's preview name it."""
        return {
            "reference_source_id": self.reference_source_id,
            "name": self.name,
            "version": self.version,
            **self.selection.row_values(),
        }


async def sources_read(
    session: AsyncSession,
    regimes: frozenset[str] | None,
    *,
    licenses: Collection[str] | None = None,
    polarities: Collection[str] | None = None,
) -> list[SourceRead]:
    """Every compound source a run may read, and whether *regimes* read it.

    The sources :func:`iter_known_compositions` reads from at the same
    licences, polarity and regimes, before a window narrows what each gives:
    what a run records as the lists it read, and what the launcher shows it
    will read. A source the licences or the polarity rule out is not named at
    all: no environment would have the run read it. Neither is a spectral
    library's or a universe-only load, which holds no compound Stage A matches.

    :param session: Active async session.
    :param regimes: The regimes the run's environments name, or None.
    :param licenses: Name only sources under these licences; None names all.
    :param polarities: The polarities of the samples read, ``positive`` or
        ``negative``: a source detected in neither of them is not named.
        None names every source.
    :return: One entry per source, by name and then id.
    """
    stmt = (
        select(
            reference_source.c.reference_source_id,
            reference_source.c.name,
            reference_source.c.version,
            reference_source.c.applies_to_contexts,
            reference_source.c.always_active,
        )
        .where(reference_source.c.is_active.is_(True))
        .where(func.coalesce(reference_source.c.kind, COMPOUND_KIND) == COMPOUND_KIND)
        .order_by(reference_source.c.name, reference_source.c.reference_source_id)
    )
    if licenses is not None:
        stmt = stmt.where(reference_source.c.license.in_(licenses))
    if polarities is not None:
        stmt = stmt.where(
            or_(
                reference_source.c.polarity.is_(None),
                reference_source.c.polarity.in_(polarities),
            )
        )
    rows = (await session.execute(stmt)).all()
    reads = []
    for row in rows:
        selection = SourceSelection.from_row(row)
        reads.append(
            SourceRead(
                reference_source_id=row.reference_source_id,
                name=row.name,
                version=row.version,
                read=selection.read_for(regimes),
                selection=selection,
            )
        )
    return reads
