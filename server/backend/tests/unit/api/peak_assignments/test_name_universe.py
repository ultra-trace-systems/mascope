"""The name universe as a fact of a run (MAS-1706).

Each committed monoisotopic row records the universe's verdict on its neutral
formula, read once for the run under the deployment's licence gate, and the run
records the universe it was read in. The counting itself is the reference
library's (``libraries/reference/tests/test_universe.py``); here, what the run
does with it.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from mascope_backend.api.new.peak_assignments import name_universe, pipeline
from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
from mascope_backend.api.new.peak_assignments.peak_facts import (
    NAME_UNIVERSE,
    PEAK_FACTS,
    fact_of,
)
from mascope_backend.api.new.peak_assignments.row_terms import (
    NAME_UNIVERSE_KEY,
    ROLE_ISO_CHILD,
    ROLE_M0,
)
from mascope_backend.api.new.peak_assignments.run_config import _stored_run_config
from mascope_backend.api.new.peak_assignments.run_context import Rules
from mascope_reference.scope import UNBOUNDED
from mascope_reference.universe import (
    LoadedSource,
    Member,
    NameUniverse,
    UniverseReading,
)
from mascope_reference.universe_roles import UniverseRoles


#: One list that lifts, and one that only records, both loaded.
_ROLES = UniverseRoles(
    {
        "source": {
            "a-list": {
                "role": "lift",
                "redistribute": "names",
                "licence": "CC-BY-4.0",
                "licence_evidence": "the list file",
            },
            "a-record": {"role": "record", "r2_extra": True, "scope": "formula_only"},
        }
    }
)

#: What each formula's records are.
_RECORDS = {
    "C10H16O3": [Member("a-list", "1", "Pinonic acid", license="CC-BY-4.0")],
    "C10H16O7": [Member("a-record", "C10H16O7")],
}


def _reading(formulas, *, licenses=None) -> UniverseReading:
    """The verdicts a database holding :data:`_RECORDS` gives."""
    universe = NameUniverse(
        _ROLES,
        {
            name: LoadedSource(name, "v1", i, UNBOUNDED)
            for i, name in enumerate(_ROLES.sources, start=1)
        },
        licenses=licenses,
    )
    return UniverseReading(
        universe=universe,
        verdicts={
            formula: universe.verdict(formula, _RECORDS.get(formula, ()))
            for formula in formulas
        },
    )


def _reads(monkeypatch, gate=None) -> AsyncMock:
    """Stand the reference read in, under the licence gate ``gate``."""
    read = AsyncMock(side_effect=_reading)
    monkeypatch.setattr(name_universe.reference_service, "name_universe", read)
    monkeypatch.setattr(name_universe, "reference_license_gate", lambda: gate)
    return read


def _row(formula, role=ROLE_M0, **fields) -> dict:
    return {"role": role, "assigned_formula": formula, "provenance": {}, **fields}


@pytest.mark.asyncio
async def test_each_committed_formula_records_its_verdict(monkeypatch):
    read = _reads(monkeypatch, gate=["CC-BY-4.0"])
    pinonic, hom = _row("C10H16O3"), _row("C10H16O7")
    again = _row("C10H16O3")
    child = _row("C10H16O3", role=ROLE_ISO_CHILD)
    unassigned = _row(None)

    record = await name_universe.record_name_universe(
        [pinonic, hom, again, child, unassigned]
    )

    # One read for the run, each formula once, under the deployment's gate.
    read.assert_awaited_once_with(["C10H16O3", "C10H16O7"], licenses=["CC-BY-4.0"])
    fact, where = fact_of(pinonic, NAME_UNIVERSE)
    assert where == PEAK_FACTS
    assert (fact["lift"], fact["name"], fact["n"]) == (True, "Pinonic acid", 1)
    assert fact_of(again, NAME_UNIVERSE)[0] == fact
    hom_fact = fact_of(hom, NAME_UNIVERSE)[0]
    assert (hom_fact["n"], hom_fact["lift"], hom_fact["r2_from"]) == (
        1,
        False,
        ["a-record"],
    )
    # An isotopologue shows its owner's formula; it commits none of its own.
    assert PEAK_FACTS not in child["provenance"]
    assert PEAK_FACTS not in unassigned["provenance"]
    assert record["roles_sha256"] == _ROLES.sha256
    assert (record["formulas"], record["evaluated"], record["lifted"]) == (2, 2, 1)
    assert record["complete"] is True
    assert name_universe.describe(record) == (
        "name universe: 2 of 2 formulas evaluated, 1 lifted"
    )


@pytest.mark.asyncio
async def test_the_licence_gate_withholds_a_name(monkeypatch):
    _reads(monkeypatch, gate=["public-domain"])
    row = _row("C10H16O3")
    await name_universe.record_name_universe([row])
    fact = fact_of(row, NAME_UNIVERSE)[0]
    assert (fact["n"], fact["lift"], fact["name"]) == (1, False, None)


@pytest.mark.asyncio
async def test_a_run_that_commits_no_formula_reads_nothing(monkeypatch):
    read = _reads(monkeypatch)
    assert await name_universe.record_name_universe([_row(None)]) is None
    assert await name_universe.record_name_universe([]) is None
    read.assert_not_awaited()


def test_a_universe_missing_a_source_says_how_many():
    record = {"formulas": 3, "evaluated": 0, "lifted": 0, "absent": ["a", "b"]}
    assert name_universe.describe(record) == (
        "name universe: 0 of 3 formulas evaluated, 0 lifted "
        "(2 required sources not loaded)"
    )


def test_the_run_records_the_universe_beside_the_level():
    record = {"roles_sha256": "abc", "complete": False}
    stored = _stored_run_config(PeakAssignmentConfig(), name_universe=record)
    assert stored[NAME_UNIVERSE_KEY] == record
    assert NAME_UNIVERSE_KEY not in _stored_run_config(PeakAssignmentConfig())


@pytest.mark.asyncio
@pytest.mark.parametrize("rules", [Rules.RUN, Rules.SPECTRUM])
async def test_the_level_stage_records_the_universe_first(monkeypatch, rules):
    _reads(monkeypatch)
    row = _row("C10H16O3")
    ctx = SimpleNamespace(
        path=SimpleNamespace(rules=rules),
        sample=SimpleNamespace(sample_item_name="Sample One", sample_item_id="si-1"),
        judged=SimpleNamespace(rows=[row]),
        search=None,
        shortlist=None,
        searched_mechanisms=[],
        instrument_type="orbi",
        instrument_class=None,
        resolved_profile=SimpleNamespace(context=None, profile=None),
        lines=None,
        tiering={},
        resolution=None,
        peaks_df=None,
        window=None,
        listed_formulas=frozenset(),
        scoring=None,
        artifact_peak_ids=set(),
        recorded=None,
        notation_by_id={},
    )
    seen = {}

    def levels(rows, *_facts, **_kwargs):
        # The level is stated on rows that already carry the fact.
        seen["fact"] = fact_of(rows[0], NAME_UNIVERSE)[0]
        return {"level_rules_version": 1, "levels": {}, "rivals_not_measured": 0}

    with (
        patch.object(pipeline, "apply_levels", side_effect=levels),
        patch.object(pipeline, "_level_persons_choice", side_effect=levels),
        # The split's facts read a resolved profile this stub does not have.
        patch.object(pipeline, "record_splits"),
        patch.object(pipeline.level_competitors, "record_level_space", return_value={}),
        patch.object(
            pipeline.isotope_line_facts, "record_isotope_lines", return_value={}
        ),
    ):
        await pipeline.level(ctx)

    # A person's choice is a committed formula too.
    assert seen["fact"]["lift"] is True
    assert ctx.name_universe["formulas"] == 1
