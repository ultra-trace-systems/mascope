"""The name universe: the compounds known for a neutral formula, by role.

Level 3c reads it (peaky's contract, section 7.0, at ``v0.11.0b1``): a reading
whose split is pinned reads 3c where the universe counts exactly one compound
for its neutral formula, across every list, and a lifting source gives that
compound a name that may be shown. This module states the universe's verdict
on a formula; it decides no level (``docs/dev/assignment_levels.md``, "The fact
map", step 3).

- **The roles** are data (:mod:`mascope_reference.universe_roles`): each
  source counts, names, only records membership, or does nothing.
- **The members** of a formula are the neutral records of every loaded source
  whose role is ``lift``, ``count`` or ``record``, inside that source's window.
  All of them: the count is uncapped and apart from the identities Stage A
  copies onto a row (:mod:`mascope_reference.known`), which stop at 25 in an
  order where a database can fill the cap before a list's name arrives. A
  source loaded universe-only (``UNIVERSE_KIND``, the sources only peaky
  carries) is a member source like any other here, and is read nowhere else.
- **An entry's scope** is its source's where the roles declare one, else the
  one the record keeps (``ENTRY_SCOPE_XREF``: peaky's registry tells a
  compound from a generic label, an expert one or a class tag), else
  ``compound``.
- **A compound** is one structure key across every source (:func:`compounds`,
  peaky's grouping): a record's InChIKey skeleton, its first block; else the
  key of the preferred names source's record (DSSTox, the ``comptox``
  mirror) its DTXSID or its name finds; a record with no key joins another by
  an exact normalised name; one with neither name nor key is its source's own
  compound.
- **Counting**: the compounds with a member of a counting source at a counted
  scope. **R2**: a source with ``r2_extra`` that holds the formula counts one
  further compound, unless every such source holds the one counted.
- **Lifting**: exactly one compound counted, and a ``lift`` member of it at a
  lift scope with a name that may be shown: its DSSTox preferred name, else
  its source's own text where the source's terms let it be shown.
- **Evaluable**: only where every required source is loaded and no counting
  source's window left the formula out (the rule's ``gap_policy``).

The licence gate a deployment sets on Stage A (``licenses``) keeps a record
it declines from naming a compound, and from nothing else: a compound it
holds is still known.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from sqlalchemy import func, or_, select
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncSession

from mascope_reference.normalize import canonical_formula, monoisotopic_mass
from mascope_reference.schema import (
    COMPOUND_KIND,
    COMPOUND_KINDS,
    reference_compound,
    reference_source,
)
from mascope_reference.scope import SourceScope
from mascope_reference.universe_roles import (
    ENTRY_SCOPE_XREF,
    GAP_NOT_EVALUATED,
    LIFT,
    REDISTRIBUTE_NAMES,
    SCOPE_COMPOUND,
    SCOPE_FORMULA_ONLY,
    UniverseRoles,
)
from mascope_tools.composition.known_window import KnownWindow


#: The version of the rules below; a run records it beside the roles' digest.
UNIVERSE_RULES_VERSION = 1

#: Compounds a verdict lists by name; its count is never capped.
COMPOUNDS_LISTED = 40

#: Formulas per query: one run's committed formulas, a few at a time.
_QUERY_CHUNK = 1000

_INCHIKEY = re.compile(r"^[A-Z]{14}-[A-Z]{10}-[A-Z]$")
_ACRONYM = re.compile(r"^(?=(?:.*[A-Z]){2})[A-Za-z0-9-]{2,8}$")
_STEREO_WORDS = re.compile(r"\b(cis|trans|dl|rs|\(\+/-\)|\(\u00b1\))\b")


def normalised_name(text: str | None) -> str:
    """A name as names are compared: lower case, stereo and racemate words
    dropped, only ``[a-z0-9]`` kept (peaky's ``build.norm``)."""
    s = str(text or "").lower()
    s = s.replace("\u2032", "'").replace("\u03b1", "alpha").replace("\u03b2", "beta")
    s = _STEREO_WORDS.sub("", s)
    s = s.replace("-n-", "").replace("tri-n-", "tri")
    return re.sub(r"[^a-z0-9]", "", s)


def split_names(name: str | None) -> list[tuple[str, list[str]]]:
    """The compounds one entry's name names: ``X / Y`` outside parentheses is
    two; each one's aliases are its parenthetical items (peaky's
    ``build.split_compounds``).

    :param name: The entry's name.
    :return: ``(primary name, aliases)`` per compound; none for no name.
    """
    name = str(name or "").strip()
    if not name:
        return []
    depth, part, parts, i = 0, "", [], 0
    while i < len(name):
        char = name[i]
        if char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        if depth == 0 and name[i : i + 3] == " / ":
            parts.append(part)
            part, i = "", i + 3
            continue
        part += char
        i += 1
    parts.append(part)
    named = []
    for part in parts:
        aliases = [
            alias.strip()
            for group in re.findall(r"\(([^()]*)\)", part)
            for alias in re.split(r"[;/,]| or ", group)
            if alias.strip()
        ]
        primary = re.sub(r"\s*\([^()]*\)\s*$", "", part).strip() or part
        named.append((primary, aliases))
    return named


def _skeleton(inchikey: str | None) -> str:
    """An InChIKey's first block, the skeleton; empty for no valid key."""
    key = (inchikey or "").strip()
    return key[:14] if _INCHIKEY.match(key) else ""


@dataclass(frozen=True)
class Member:
    """One record holding a formula: a member source's, or the preferred
    names source's.

    :param source: Its source's name.
    :param native_id: Its id in the source.
    :param name: Its name, if any.
    :param inchikey: Its InChIKey, if any.
    :param dtxsid: Its DTXSID, if any.
    :param license: Its licence tag.
    :param scope: The entry scope it records of its own, if any.
    """

    source: str
    native_id: str
    name: str | None = None
    inchikey: str | None = None
    dtxsid: str | None = None
    license: str | None = None
    scope: str | None = None


@dataclass(frozen=True)
class Compound:
    """One compound known for a formula.

    :param key: Its structure key: ``inchikey:<skeleton>``, ``name:<name>``
        or ``<source>:<native id>``.
    :param name: The name it may be shown by, or empty.
    :param name_from: Where that name comes from: the preferred names source
        or the member's own source; empty with no name.
    :param sources: The sources that hold it, in the roles' order.
    """

    key: str
    name: str
    name_from: str
    sources: tuple[str, ...]

    def record(self) -> dict:
        return {
            "key": self.key,
            "name": self.name or None,
            "name_from": self.name_from or None,
            "sources": list(self.sources),
        }


@dataclass
class _Item:
    """One compound one member names, as the grouping reads it."""

    member: Member
    scope: str
    display: str
    skeleton: str
    preferred_name: str
    preferred_license: str | None
    tokens: set[str]
    key: str = ""


class _Preferred:
    """The preferred names source's records of one formula, by what finds
    them: a DTXSID, a skeleton or a name."""

    def __init__(self, records: Sequence[Member]) -> None:
        self.by_dtxsid: dict[str, Member] = {}
        self.by_skeleton: dict[str, list[Member]] = defaultdict(list)
        self.by_name: dict[str, list[Member]] = defaultdict(list)
        for record in records:
            dtxsid = record.dtxsid or record.native_id
            self.by_dtxsid.setdefault(dtxsid, record)
            skeleton = _skeleton(record.inchikey)
            if skeleton:
                self.by_skeleton[skeleton].append(record)
            if record.name:
                self.by_name[normalised_name(record.name)].append(record)

    @staticmethod
    def _one(records: Sequence[Member]) -> Member | None:
        found = {record.dtxsid or record.native_id for record in records}
        return records[0] if len(found) == 1 else None

    def find(self, member: Member, skeleton: str, scope: str) -> Member | None:
        """The record a member is, by its DTXSID, else its skeleton, else its
        name; None where none, or more than one compound, answers."""
        if member.dtxsid and member.dtxsid in self.by_dtxsid:
            return self.by_dtxsid[member.dtxsid]
        if skeleton:
            return self._one(self.by_skeleton.get(skeleton, ()))
        if member.name and scope != SCOPE_FORMULA_ONLY:
            for primary, _aliases in split_names(member.name):
                found = self._one(self.by_name.get(normalised_name(primary), ()))
                if found is not None:
                    return found
        return None


def _tokens(primary: str, aliases: Sequence[str], keyed: bool, other: str) -> set[str]:
    """The names a compound is joined by: its own, an acronym it carries, and
    the preferred name it took (peaky's ``Names.tokens``)."""
    tokens = {normalised_name(primary)}
    tail = re.match(r"^(.*?),\s*([A-Za-z0-9-]{2,8})$", primary)
    if tail and _ACRONYM.match(tail.group(2)):
        tokens |= {normalised_name(tail.group(1)), normalised_name(tail.group(2))}
    if not keyed:
        tokens |= {normalised_name(alias) for alias in aliases if _ACRONYM.match(alias)}
    if other and len(normalised_name(other)) >= 4:
        tokens.add(normalised_name(other))
    return {token for token in tokens if len(token) >= 2}


def _scope(member: Member, roles: UniverseRoles) -> str:
    """A member's entry scope: its source's where the roles declare one (as
    peaky's ``scope`` overrides a whole source's entries), else the one the
    record keeps, else ``compound``."""
    role = roles.of(member.source)
    if role.scope_declared:
        return role.scope
    return member.scope or SCOPE_COMPOUND


def _items(
    members: Sequence[Member], preferred: _Preferred, roles: UniverseRoles
) -> list[_Item]:
    """Each compound each member names: a member with no key of its own
    names one per ``X / Y`` part of its name."""
    items = []
    for member in members:
        scope = _scope(member, roles)
        skeleton = _skeleton(member.inchikey)
        found = preferred.find(member, skeleton, scope)
        if found is not None and not skeleton:
            skeleton = _skeleton(found.inchikey)
        preferred_name = (found.name or "") if found is not None else ""
        parts = [(member.name or "", [])]
        if not skeleton and scope != SCOPE_FORMULA_ONLY:
            parts = split_names(member.name) or parts
        for primary, aliases in parts:
            items.append(
                _Item(
                    member=member,
                    scope=scope,
                    display=primary,
                    skeleton=skeleton,
                    preferred_name=preferred_name,
                    preferred_license=None if found is None else found.license,
                    tokens=_tokens(primary, aliases, bool(skeleton), preferred_name),
                )
            )
    return items


def compounds(items: list[_Item]) -> dict[str, list[_Item]]:
    """The compounds of one formula's items, each by its key.

    Peaky's grouping (``build.group_formula``): items of one skeleton are one
    compound, by their key; an item with no skeleton joins another that shares
    a name with it; no compound holds two skeletons. A formula-only item names
    no compound and is left out.

    :param items: The formula's items (:func:`_items`).
    :return: Each compound's items, by its key; each item's ``key`` set.
    """
    named = [item for item in items if item.scope != SCOPE_FORMULA_ONLY]
    parent = list(range(len(named)))
    skeleton = [item.skeleton for item in named]

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def join(i: int, j: int) -> None:
        a, b = root(i), root(j)
        if a == b or (skeleton[a] and skeleton[b] and skeleton[a] != skeleton[b]):
            return
        parent[a] = b
        skeleton[b] = skeleton[b] or skeleton[a]

    for i, item in enumerate(named):
        if item.skeleton:
            continue
        for j, other in enumerate(named):
            if j != i and item.tokens & other.tokens:
                join(i, j)
    groups: dict[int, list[_Item]] = defaultdict(list)
    for i, item in enumerate(named):
        groups[root(i)].append(item)
    by_key: dict[str, list[_Item]] = {}
    for group in groups.values():
        skeletons = sorted({item.skeleton for item in group if item.skeleton})
        names = sorted(normalised_name(item.display) for item in group if item.display)
        if skeletons:
            key = f"inchikey:{skeletons[0]}"
        elif names and names[0]:
            key = f"name:{names[0]}"
        else:
            member = group[0].member
            key = f"{member.source}:{member.native_id}"
        for item in group:
            item.key = key
        by_key.setdefault(key, []).extend(group)
    return by_key


@dataclass(frozen=True)
class LoadedSource:
    """One source's active load.

    :param name: Its name.
    :param version: Its version.
    :param reference_source_id: The load's row.
    :param window: The formulas it covers: its row's window.
    """

    name: str
    version: str
    reference_source_id: int
    window: KnownWindow


@dataclass
class Verdict:
    """The universe's verdict on one neutral formula.

    :param formula: The formula in Hill order; a labelled or unreadable one
        as it was given.
    :param evaluable: Whether the rule was evaluated for it.
    :param not_evaluated: Why not, where it was not.
    :param n: The compounds counted, the R2 extra included; None where the rule
        was not evaluated.
    :param n_counted: The compounds counted from the lists, without it.
    :param r2_from: The sources whose R2 extra counted.
    :param lift: Whether one compound is counted and a lifting source names it.
    :param name: That name.
    :param name_from: Where it comes from.
    :param lift_sources: The lifting sources that hold the compound.
    :param single: Why a single compound did not lift: ``counting sources
        only`` with the name they give, or ``no name to show``.
    :param compounds: The compounds known: those counted where the rule was
        evaluated, every one the members name where it was not.
    :param lists: Every member source that holds the formula.
    :param coverage_gap: The counting sources whose window left it out.
    """

    formula: str
    evaluable: bool = False
    not_evaluated: str = ""
    n: int | None = None
    n_counted: int | None = None
    r2_from: tuple[str, ...] = ()
    lift: bool = False
    name: str = ""
    name_from: str = ""
    lift_sources: tuple[str, ...] = ()
    single: str = ""
    compounds: tuple[Compound, ...] = ()
    lists: tuple[str, ...] = ()
    coverage_gap: tuple[str, ...] = ()

    def detail(self) -> str:
        """The verdict in one sentence."""
        if not self.evaluable:
            return f"not evaluated: {self.not_evaluated}"
        if self.lift:
            return (
                f"one compound known for the formula: {self.name} "
                f"({', '.join(self.lift_sources)}; name from {self.name_from})"
            )
        r2 = ", ".join(self.r2_from)
        if self.n == 1:
            if r2:
                return f"one unnamed compound known for the formula, by R2 on {r2}"
            single = self.single or "which no lifting source holds"
            return f"one compound known for the formula, {single}"
        if not self.n:
            return "no compound known for the formula"
        if r2:
            return f"{self.n} compounds known for the formula, one of them unnamed, by R2 on {r2}"
        return f"{self.n} compounds known for the formula"

    def record(self) -> dict:
        """The verdict as a row records it."""
        return {
            "evaluable": self.evaluable,
            "not_evaluated": self.not_evaluated or None,
            "n": self.n,
            "n_counted": self.n_counted,
            "r2_from": list(self.r2_from),
            "lift": self.lift,
            "name": self.name or None,
            "name_from": self.name_from or None,
            "lift_sources": list(self.lift_sources),
            "compounds": [c.record() for c in self.compounds[:COMPOUNDS_LISTED]],
            "compounds_total": len(self.compounds),
            "lists": list(self.lists),
            "coverage_gap": list(self.coverage_gap),
            "detail": self.detail(),
        }


def absent_sources(
    loaded: Iterable[str], roles: UniverseRoles | None = None
) -> tuple[str, ...]:
    """The required sources not among those loaded: while any is, the universe
    evaluates no formula.

    :param loaded: The names of the sources with an active load.
    :param roles: The roles in force; None for the committed ones.
    :return: The absent sources, in the roles' order.
    """
    roles = roles if roles is not None else UniverseRoles.load()
    held = set(loaded)
    return tuple(name for name in roles.required() if name not in held)


def absent_in(conn: Connection, roles: UniverseRoles | None = None) -> tuple[str, ...]:
    """The required sources a database holds no active load of, read on a
    synchronous connection, as an operator's load reads it.

    :param conn: Open synchronous connection.
    :param roles: The roles in force; None for the committed ones.
    :return: The absent sources, in the roles' order (:func:`absent_sources`).
    """
    names = conn.execute(
        select(reference_source.c.name)
        .where(reference_source.c.is_active.is_(True))
        .where(
            func.coalesce(reference_source.c.kind, COMPOUND_KIND).in_(COMPOUND_KINDS)
        )
    ).scalars()
    return absent_sources(names, roles)


def universe_status(absent: Sequence[str]) -> str:
    """One line on whether the universe can evaluate a formula.

    :param absent: The required sources not loaded (:func:`absent_in`).
    """
    if not absent:
        return "Name universe: every source it requires is loaded."
    return (
        f"Name universe: lacks {len(absent)} required source"
        f"{'' if len(absent) == 1 else 's'} ({', '.join(absent)}); until they "
        "are loaded, no formula is evaluated."
    )


class NameUniverse:
    """The universe over the sources loaded, under the roles in force.

    :param roles: The roles.
    :param loaded: Each loaded compound source's active load, by name.
    :param licenses: The licence tags a name may come from; None for any.
    """

    def __init__(
        self,
        roles: UniverseRoles,
        loaded: Mapping[str, LoadedSource],
        *,
        licenses: Iterable[str] | None = None,
    ) -> None:
        self.roles = roles
        self.loaded = dict(loaded)
        self.licenses = None if licenses is None else set(licenses)
        self.absent = absent_sources(self.loaded, roles)
        self.complete = not self.absent

    def covers(self, source: str, formula: str, mass: float | None) -> bool:
        """Whether a loaded source's window holds the formula."""
        return self.loaded[source].window.admits(formula, mass)

    def coverage_gap(self, formula: str, mass: float | None) -> tuple[str, ...]:
        """The loaded counting sources whose window leaves the formula out."""
        return self.roles.ordered(
            name
            for name in self.loaded
            if self.roles.of(name).counting and not self.covers(name, formula, mass)
        )

    def _licensed(self, license: str | None) -> bool:
        return self.licenses is None or license in self.licenses

    def _shown(self, item: _Item) -> tuple[str, str]:
        """The name an item may be shown by, and where it comes from."""
        if item.preferred_name and self._licensed(item.preferred_license):
            return item.preferred_name, self.roles.rule["preferred_names"]
        role = self.roles.of(item.member.source)
        may_show = (
            self.roles.rule["show_source_names"]
            or role.redistribute == REDISTRIBUTE_NAMES
        )
        if item.display and may_show and self._licensed(item.member.license):
            return item.display, item.member.source
        return "", ""

    def _rank_shown(self, shown: tuple[str, str], source: str) -> tuple:
        preferred = shown[1] == self.roles.rule["preferred_names"]
        return (0 if preferred else 1, self.roles.rank(source))

    def _listed(self, groups: Mapping[str, list[_Item]]) -> tuple[Compound, ...]:
        listed = []
        for key in sorted(groups):
            group = groups[key]
            shown = [(self._shown(item), item.member.source) for item in group]
            best = sorted(
                (pair for pair in shown if pair[0][0]),
                key=lambda pair: self._rank_shown(*pair),
            )
            name, name_from = best[0][0] if best else ("", "")
            listed.append(
                Compound(
                    key=key,
                    name=name,
                    name_from=name_from,
                    sources=self.roles.ordered(item.member.source for item in group),
                )
            )
        return tuple(listed)

    def verdict(
        self,
        formula: str,
        members: Sequence[Member] = (),
        preferred: Sequence[Member] = (),
    ) -> Verdict:
        """The verdict on one formula, from its records.

        :param formula: The neutral formula, canonical.
        :param members: Its members' records: those of member sources whose
            window holds it.
        :param preferred: The preferred names source's records of it.
        :return: The verdict.
        """
        roles, rule = self.roles, self.roles.rule
        items = _items(members, _Preferred(preferred), roles)
        groups = compounds(items)
        lists = roles.ordered(member.source for member in members)
        gap = self.coverage_gap(formula, monoisotopic_mass(formula))
        verdict = Verdict(formula=formula, lists=lists, coverage_gap=gap)
        if not self.complete or (gap and rule["gap_policy"] == GAP_NOT_EVALUATED):
            verdict.not_evaluated = (
                f"the reference data lacks {', '.join(self.absent)}"
                if not self.complete
                else f"{', '.join(gap)} did not cover the formula"
            )
            verdict.compounds = self._listed(groups)
            return verdict
        counted_scopes = set(rule["counted_scopes"])
        counted = {
            key: kept
            for key, group in groups.items()
            if (
                kept := [
                    item
                    for item in group
                    if roles.of(item.member.source).counting
                    and item.scope in counted_scopes
                ]
            )
        }
        r2_from = tuple(name for name in lists if roles.of(name).r2_extra)
        extra = bool(r2_from)
        if r2_from and len(counted) == 1:
            (only,) = counted
            holds = {
                (item.member.source, item.key) for item in items if item.key == only
            }
            extra = not all((name, only) in holds for name in r2_from)
        verdict.evaluable = True
        verdict.n_counted = len(counted)
        verdict.n = len(counted) + int(extra)
        verdict.r2_from = r2_from if extra else ()
        verdict.compounds = self._listed(counted)
        if verdict.n == 1 and len(counted) == 1:
            self._lift(verdict, next(iter(counted.values())))
        return verdict

    def _lift(self, verdict: Verdict, group: list[_Item]) -> None:
        """Lift a formula's one compound where a lifting member names it."""
        lift_scopes = set(self.roles.rule["lift_scopes"])
        lifting = [
            item for item in group if self.roles.of(item.member.source).role == LIFT
        ]
        named = sorted(
            (
                (shown, item.member.source)
                for item in lifting
                if item.scope in lift_scopes and (shown := self._shown(item))[0]
            ),
            key=lambda pair: self._rank_shown(*pair),
        )
        if named:
            (verdict.name, verdict.name_from), _source = named[0]
            verdict.lift = True
            verdict.lift_sources = self.roles.ordered(
                source for _shown, source in named
            )
            return
        shown = [self._shown(item)[0] for item in group if self._shown(item)[0]]
        if lifting:
            verdict.single = "with no name a lifting source may show"
        elif shown:
            sources = ", ".join(self.roles.ordered(i.member.source for i in group))
            verdict.single = f"named only by counting sources: {shown[0]} ({sources})"

    def reference_version(self) -> str:
        """The loads the universe read, as one digest: each loaded source's
        name, version and load."""
        text = "\n".join(
            f"{load.name}\t{load.version}\t{load.reference_source_id}"
            for load in sorted(self.loaded.values(), key=lambda load: load.name)
        )
        return hashlib.sha256(text.encode()).hexdigest()

    def record(self) -> dict:
        """What a run records of the universe it read."""
        return {
            "rules_version": UNIVERSE_RULES_VERSION,
            **self.roles.record(),
            "gap_policy": self.roles.rule["gap_policy"],
            "reference_version": self.reference_version(),
            "sources": {
                name: self.loaded[name].version for name in sorted(self.loaded)
            },
            "complete": self.complete,
            "absent": list(self.absent),
        }


@dataclass
class UniverseReading:
    """The universe's verdicts on a run's formulas.

    :param universe: The universe they were read in.
    :param verdicts: Each formula's, by the formula as asked.
    """

    universe: NameUniverse
    verdicts: dict[str, Verdict] = field(default_factory=dict)

    def record(self) -> dict:
        """What a run records: the universe, and how its formulas read."""
        verdicts = self.verdicts.values()
        return {
            **self.universe.record(),
            "formulas": len(self.verdicts),
            "evaluated": sum(1 for verdict in verdicts if verdict.evaluable),
            "lifted": sum(1 for verdict in verdicts if verdict.lift),
        }


async def loaded_sources(session: AsyncSession) -> dict[str, LoadedSource]:
    """Each compound source's active load, by name: a compound source's and
    a universe-only one's.

    :param session: Active async session.
    :return: The loads; a spectral library's is left out.
    """
    stmt = (
        select(
            reference_source.c.reference_source_id,
            reference_source.c.name,
            reference_source.c.version,
            reference_source.c.known_window,
            reference_source.c.allow_radicals,
            reference_source.c.polarity,
        )
        .where(reference_source.c.is_active.is_(True))
        .where(
            func.coalesce(reference_source.c.kind, COMPOUND_KIND).in_(COMPOUND_KINDS)
        )
        .order_by(reference_source.c.reference_source_id)
    )
    return {
        row.name: LoadedSource(
            name=row.name,
            version=row.version,
            reference_source_id=row.reference_source_id,
            window=SourceScope.from_row(row).known_window,
        )
        for row in (await session.execute(stmt)).all()
    }


async def _records(
    session: AsyncSession, universe: NameUniverse, formulas: Sequence[str]
) -> tuple[dict[str, list[Member]], dict[str, list[Member]]]:
    """Each formula's members, and the preferred names source's records of it.

    Every record of a member source holds a formula only inside that source's
    window; the preferred names source names a formula wherever it holds it.
    """
    roles = universe.roles
    preferred_name = roles.rule["preferred_names"]
    by_id = {
        load.reference_source_id: load.name
        for load in universe.loaded.values()
        if roles.of(load.name).member or load.name == preferred_name
    }
    members: dict[str, list[Member]] = defaultdict(list)
    preferred: dict[str, list[Member]] = defaultdict(list)
    if not by_id:
        return members, preferred
    masses = {formula: monoisotopic_mass(formula) for formula in formulas}
    for start in range(0, len(formulas), _QUERY_CHUNK):
        chunk = formulas[start : start + _QUERY_CHUNK]
        stmt = (
            select(
                reference_compound.c.reference_source_id,
                reference_compound.c.formula,
                reference_compound.c.inchikey,
                reference_compound.c.name,
                reference_compound.c.source_native_id,
                reference_compound.c.xrefs,
                reference_compound.c.license,
            )
            .where(reference_compound.c.reference_source_id.in_(by_id))
            .where(reference_compound.c.formula.in_(chunk))
            # A charged record has no neutral to be known for (issue #1726).
            .where(
                or_(
                    reference_compound.c.charge.is_(None),
                    reference_compound.c.charge == 0,
                )
            )
            .order_by(
                reference_compound.c.formula,
                reference_compound.c.reference_source_id,
                reference_compound.c.source_native_id,
            )
        )
        for row in (await session.execute(stmt)).all():
            source = by_id[row.reference_source_id]
            xrefs = row.xrefs or {}
            record = Member(
                source=source,
                native_id=row.source_native_id,
                name=row.name,
                inchikey=row.inchikey,
                dtxsid=xrefs.get("dtxsid"),
                license=row.license,
                scope=xrefs.get(ENTRY_SCOPE_XREF),
            )
            if source == preferred_name:
                preferred[row.formula].append(record)
            elif universe.covers(source, row.formula, masses.get(row.formula)):
                members[row.formula].append(record)
    return members, preferred


#: Why a formula is never evaluated, whatever the sources.
LABELLED = "a labelled neutral is never evaluated"
UNREADABLE = "not a neutral formula the reference data can hold"


async def read_name_universe(
    session: AsyncSession,
    formulas: Iterable[str],
    *,
    roles: UniverseRoles | None = None,
    licenses: Iterable[str] | None = None,
) -> UniverseReading:
    """The universe's verdict on each of these formulas.

    :param session: Active async session.
    :param formulas: Neutral formulas, in any notation; a labelled one (a
        ``^`` element) is never evaluated.
    :param roles: The roles in force; None for the committed ones.
    :param licenses: The licence tags a name may come from; None for any.
    :return: The verdicts, by the formula as given, and the universe.
    """
    roles = roles if roles is not None else UniverseRoles.load()
    universe = NameUniverse(roles, await loaded_sources(session), licenses=licenses)
    asked = list(dict.fromkeys(formula for formula in formulas if formula))
    canonical = {
        formula: canonical_formula(formula) for formula in asked if "^" not in formula
    }
    wanted = sorted({canon for canon in canonical.values() if canon})
    members, preferred = await _records(session, universe, wanted)
    reading = UniverseReading(universe=universe)
    for formula in asked:
        canon = canonical.get(formula)
        if canon is None:
            reading.verdicts[formula] = Verdict(
                formula=formula,
                not_evaluated=LABELLED if "^" in formula else UNREADABLE,
            )
            continue
        reading.verdicts[formula] = universe.verdict(
            canon, members.get(canon, ()), preferred.get(canon, ())
        )
    return reading


__all__ = [
    "COMPOUNDS_LISTED",
    "Compound",
    "ENTRY_SCOPE_XREF",
    "LABELLED",
    "LoadedSource",
    "Member",
    "NameUniverse",
    "UNIVERSE_RULES_VERSION",
    "UNREADABLE",
    "UniverseReading",
    "Verdict",
    "absent_in",
    "absent_sources",
    "compounds",
    "loaded_sources",
    "normalised_name",
    "read_name_universe",
    "split_names",
    "universe_status",
]
