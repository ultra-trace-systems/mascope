"""The role each reference source takes in the name universe, as data.

The universe (:mod:`mascope_reference.universe`) counts the compounds known for
a neutral formula from the sources whose role lets them count, and takes the
single compound's name from one whose role lets it name. Which role each source
takes is data, not code: ``universe_roles.toml`` beside this module, in the
keys of peaky's ``data/universe/sources.toml`` (the contract's section 7.0, at
``v0.11.0b1``), with the roles of decision MAS-1711.

- A source is the name its ``reference_source`` row loads as. One the file
  names takes its own table; one it does not takes the first family whose
  prefix its name starts with, else the rule's default role, ``none``: a
  custom import counts for nothing until its owner declares a role.
- A source whose role is ``lift`` or ``count``, or that carries ``r2_extra``,
  is required: while one is not loaded, the universe evaluates no formula.
- A source's own text is shown as a name only where its ``redistribute`` is
  ``names``, which needs both licence fields filled, as peaky's terms check
  asks (:func:`_licence_problems`).

The roles are recorded per run by the sha256 of their canonical text
(:func:`canonical_toml`): the tables and keys sorted, the file's comments left
out, so a comment edited changes no digest and a role changed does.
"""

from __future__ import annotations

import copy
import hashlib
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any


#: The committed roles.
ROLES_FILE = Path(__file__).with_name("universe_roles.toml")

LIFT = "lift"
COUNT = "count"
RECORD = "record"
NAMES = "names"
NONE = "none"
ROLES = (LIFT, COUNT, RECORD, NAMES, NONE)

#: An entry's scope: what its name may do.
SCOPE_COMPOUND = "compound"
SCOPE_FORMULA_LEVEL = "formula_level"
SCOPE_FORMULA_ONLY = "formula_only"
SCOPES = (SCOPE_COMPOUND, "generic", "expert", SCOPE_FORMULA_LEVEL, SCOPE_FORMULA_ONLY)

#: The ``xrefs`` key under which a record keeps its own entry scope, where its
#: source's entries differ (peaky's registry: a compound, a generic label, an
#: expert one or a class tag; :mod:`mascope_reference.adapters.peaky`).
ENTRY_SCOPE_XREF = "universe_scope"

REDISTRIBUTE_NAMES = "names"
REDISTRIBUTE_OMIT = "omit"
REDISTRIBUTE = (REDISTRIBUTE_NAMES, REDISTRIBUTE_OMIT)

#: What a formula a counting source did not cover reads.
GAP_NOT_EVALUATED = "not_evaluated"
GAP_TAG = "tag"
GAP_POLICIES = (GAP_NOT_EVALUATED, GAP_TAG)

#: The rule's keys and their values where the file leaves one out.
RULE_DEFAULTS: dict[str, Any] = {
    "counted_scopes": ["compound", "generic", "expert", "formula_level"],
    "lift_scopes": ["compound"],
    "gap_policy": GAP_NOT_EVALUATED,
    "show_source_names": False,
    "preferred_names": "",
    "default_role": NONE,
}

#: The keys a source's table may carry.
SOURCE_KEYS = (
    "peaky",
    "label",
    "role",
    "r2_extra",
    "scope",
    "licence",
    "licence_evidence",
    "redistribute",
)


class RolesError(ValueError):
    """Roles that cannot be used: a value outside its set, a key unknown, a
    source with no role, or one whose names would be shown with no licence."""


@dataclass(frozen=True)
class SourceRole:
    """What one source does in the universe.

    :param source: The source's name.
    :param role: One of :data:`ROLES`.
    :param r2_extra: Whether a formula it holds counts one further compound.
    :param scope: The scope of each of its entries, one of :data:`SCOPES`.
    :param redistribute: Whether its own text may be shown as a name.
    :param declared: Whether the file names it, rather than a family or the
        default giving it its role.
    :param scope_declared: Whether its table names its scope. A declared
        scope is every entry's; otherwise an entry that records its own (peaky's
        registry, per label) keeps it, and one that does not is ``compound``.
    """

    source: str
    role: str
    r2_extra: bool = False
    scope: str = SCOPE_COMPOUND
    redistribute: str = REDISTRIBUTE_OMIT
    declared: bool = True
    scope_declared: bool = False

    @property
    def counting(self) -> bool:
        """It counts toward a formula's compounds."""
        return self.role in (LIFT, COUNT)

    @property
    def member(self) -> bool:
        """Its records are the universe's members: every role but ``names``
        and ``none``."""
        return self.role in (LIFT, COUNT, RECORD)

    @property
    def required(self) -> bool:
        """Its absence leaves the universe incomplete."""
        return self.counting or self.r2_extra


def _merge(base: dict, over: Mapping | None) -> dict:
    """``over``'s tables over ``base``'s, key by key; a new source whole."""
    merged = copy.deepcopy(base)
    for table in ("source", "family"):
        merged.setdefault(table, {})
        for name, entry in ((over or {}).get(table) or {}).items():
            merged[table].setdefault(name, {}).update(copy.deepcopy(dict(entry)))
    merged.setdefault("rule", {}).update(
        copy.deepcopy(dict((over or {}).get("rule") or {}))
    )
    return merged


def _licence_problems(name: str, entry: Mapping) -> list[str]:
    """A source whose names would be shown without its terms recorded."""
    if entry.get("redistribute", REDISTRIBUTE_OMIT) == REDISTRIBUTE_OMIT:
        return []
    if entry.get("licence") and entry.get("licence_evidence"):
        return []
    return [
        f"source {name!r}: redistribute is {entry.get('redistribute')!r}, but its "
        "licence or licence_evidence is empty"
    ]


def _problems(data: Mapping) -> list[str]:
    """Every value of the roles outside its set, at once."""
    problems = []
    rule = data.get("rule") or {}
    unknown = sorted(set(rule) - set(RULE_DEFAULTS))
    if unknown:
        problems.append(f"rule: unknown keys {', '.join(unknown)}")
    if rule.get("gap_policy", GAP_NOT_EVALUATED) not in GAP_POLICIES:
        problems.append(
            f"rule.gap_policy {rule['gap_policy']!r} is not one of {GAP_POLICIES}"
        )
    if rule.get("default_role", NONE) not in ROLES:
        problems.append(
            f"rule.default_role {rule['default_role']!r} is not one of {ROLES}"
        )
    for scope in [*rule.get("counted_scopes", []), *rule.get("lift_scopes", [])]:
        if scope not in SCOPES:
            problems.append(f"rule: scope {scope!r} is not one of {SCOPES}")
    for table in ("source", "family"):
        for name, entry in (data.get(table) or {}).items():
            unknown = sorted(set(entry) - set(SOURCE_KEYS))
            if unknown:
                problems.append(f"{table} {name!r}: unknown keys {', '.join(unknown)}")
            if entry.get("role") not in ROLES:
                problems.append(
                    f"{table} {name!r}: role {entry.get('role')!r} is not one of {ROLES}"
                )
            if entry.get("scope", SCOPE_COMPOUND) not in SCOPES:
                problems.append(
                    f"{table} {name!r}: scope {entry['scope']!r} is not one of {SCOPES}"
                )
            if entry.get("redistribute", REDISTRIBUTE_OMIT) not in REDISTRIBUTE:
                problems.append(
                    f"{table} {name!r}: redistribute {entry['redistribute']!r} is not one of "
                    f"{REDISTRIBUTE}"
                )
            problems.extend(_licence_problems(name, entry))
    return problems


def _value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if isinstance(value, list):
        return "[" + ", ".join(_value(item) for item in value) + "]"
    raise RolesError(f"cannot write {value!r}")


def canonical_toml(data: Mapping) -> str:
    """The roles as one deterministic text: tables and keys sorted.

    :param data: The roles, their rule filled.
    :return: The text the digest is of.
    """
    lines = ["[rule]"] + [
        f"{key} = {_value(data['rule'][key])}" for key in sorted(data["rule"])
    ]
    for table in ("family", "source"):
        for name in sorted(data.get(table) or {}):
            entry = data[table][name]
            lines += ["", f'[{table}."{name}"]']
            lines += [f"{key} = {_value(entry[key])}" for key in sorted(entry)]
    return "\n".join(lines) + "\n"


class UniverseRoles:
    """The roles in force: each source's, the families', and the rule.

    :param data: A complete roles set, as the file parses: ``rule``,
        ``family`` and ``source`` tables.
    :param how: Where they come from: ``default`` for the committed file,
        ``override`` for another set over it.
    :raises RolesError: For any value outside its set, every one named.
    """

    def __init__(self, data: Mapping, *, how: str = "default") -> None:
        problems = _problems(data)
        if problems:
            raise RolesError("; ".join(problems))
        self.rule: dict[str, Any] = {**RULE_DEFAULTS, **(data.get("rule") or {})}
        self.sources: dict[str, dict] = {
            name: dict(entry) for name, entry in (data.get("source") or {}).items()
        }
        self.families: dict[str, dict] = {
            prefix: dict(entry) for prefix, entry in (data.get("family") or {}).items()
        }
        self.how = how
        self.toml = canonical_toml(
            {"rule": self.rule, "family": self.families, "source": self.sources}
        )
        self.sha256 = hashlib.sha256(self.toml.encode()).hexdigest()
        self._order = {name: index for index, name in enumerate(self.sources)}
        self._roles: dict[str, SourceRole] = {}

    @classmethod
    def load(cls, override: Mapping | None = None) -> UniverseRoles:
        """The committed roles, with ``override``'s tables over them.

        :param override: Tables to merge over the file's, key by key, as
            peaky's ``--universe-roles`` merges; None for the file alone.
        :return: The roles.
        """
        with ROLES_FILE.open("rb") as handle:
            base = tomllib.load(handle)
        if override is None:
            return cls(base)
        return cls(_merge(base, override), how="override")

    def of(self, source: str) -> SourceRole:
        """The role a source takes: its own table, else its family's, else
        the default.

        :param source: The source's name.
        :return: Its role.
        """
        role = self._roles.get(source)
        if role is None:
            role = self._roles[source] = self._role_of(source)
        return role

    def _role_of(self, source: str) -> SourceRole:
        entry = self.sources.get(source)
        declared = entry is not None
        if entry is None:
            entry = next(
                (
                    family
                    for prefix, family in self.families.items()
                    if source.startswith(prefix)
                ),
                {"role": self.rule["default_role"]},
            )
        return SourceRole(
            source=source,
            role=entry["role"],
            r2_extra=bool(entry.get("r2_extra", False)),
            scope=entry.get("scope", SCOPE_COMPOUND),
            redistribute=entry.get("redistribute", REDISTRIBUTE_OMIT),
            declared=declared,
            scope_declared="scope" in entry,
        )

    def required(self) -> tuple[str, ...]:
        """The sources whose absence leaves the universe incomplete, in the
        file's order. A family requires no source: it names none."""
        return tuple(name for name in self.sources if self.of(name).required)

    def rank(self, source: str) -> tuple[int, str]:
        """A source's place in the file's order; one it does not name comes
        after every one it does, by name."""
        return (self._order.get(source, len(self._order)), source)

    def ordered(self, sources) -> tuple[str, ...]:
        """Sources in the file's order (:meth:`rank`), each once."""
        return tuple(sorted(set(sources), key=self.rank))

    def record(self) -> dict:
        """What a run records of the roles: their digest and where they come
        from."""
        return {"roles_sha256": self.sha256, "roles_how": self.how}


__all__ = [
    "COUNT",
    "ENTRY_SCOPE_XREF",
    "GAP_NOT_EVALUATED",
    "GAP_TAG",
    "LIFT",
    "NAMES",
    "NONE",
    "RECORD",
    "REDISTRIBUTE_NAMES",
    "ROLES",
    "ROLES_FILE",
    "RolesError",
    "SCOPE_COMPOUND",
    "SCOPE_FORMULA_LEVEL",
    "SCOPE_FORMULA_ONLY",
    "SourceRole",
    "UniverseRoles",
    "canonical_toml",
]
