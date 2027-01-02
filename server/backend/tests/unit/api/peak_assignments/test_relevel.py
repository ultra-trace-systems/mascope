"""Stored levels derived again from the facts each run recorded (MAS-1634).

A change to a rule needs a new rules version and a re-level from the stored
facts, never a new run (``relevel``): these tests store rows as a run wrote
them and level them again, once as they are, once with a rule changed.
"""

from __future__ import annotations

import asyncio
import copy
from types import SimpleNamespace

import pytest

from mascope_backend.api.new.peak_assignments import (
    identification_level,
    level_rules,
    relevel,
    sample_mechanisms,
)
from mascope_backend.api.new.peak_assignments import level_scale as scale
from mascope_backend.api.new.peak_assignments.identification_level import (
    IDENTIFICATION_LEVEL,
    apply_levels,
)
from mascope_backend.api.new.peak_assignments.relevel import (
    BEFORE,
    is_stale,
    level_in_run,
    relevel_rows,
    rules_version_of,
)


NOTATIONS = {"im-no3": "[M+NO3]-", "im-h": "[M-H]-", "im-mh": "[M+H]+"}

ORBITRAP = {
    "instrument_class": {
        "reference_mz": 200.0,
        "orbitrap_r200": 50000.0,
        "r200": 120000.0,
        "class": "orbitrap",
        "file_type": "orbi",
        "assessed": True,
    },
    "calibrated_window": {"calibrated_alone": True, "mu_ppm": 0.1, "sigma_ppm": 0.4},
}


#: The run's level space as its run recorded it: a chamber nitrate run's, no
#: family open.
LEVEL_SPACE = {
    "profile": "NO3",
    "context": "chamber",
    "base": "C0-40 H0-60 N0-3 O0-25 S0-2",
    "open": [],
    "shadow": [],
    "nox_skeleton": False,
    "positive": False,
    "curated_formulas": [],
}


def model(**changes) -> dict:
    out = copy.deepcopy(ORBITRAP)
    for key, value in changes.items():
        out[key] = value
    return out


def reading(formula, mechanism, *, committed=False, plausible=True, **more) -> dict:
    out = {"mechanism": mechanism, "formula": formula, "plausible": plausible}
    if committed:
        out["committed"] = True
    out.update(more)
    return out


def facts(**changes) -> dict:
    """A committed nitrate cluster's facts: its ion unique in its window, its
    one decomposition the committed one, no line in band."""
    base = {
        "competitors": {
            "window": {"low_ppm": -1.1, "high_ppm": 1.3},
            "space": "level",
            "competitors": [],
            "competitors_total": 0,
            "not_counted": [],
            "not_counted_total": 0,
            "kept_out": [],
            "kept_out_total": 0,
            "alternatives_measured": False,
            "detail": "",
        },
        "isotope_lines": {
            "file": {"gate": 100.0, "height": 1e5},
            "lines": [],
            "competitors": [],
            "source": {
                "nmin": 1,
                "files": 1,
                "a": [],
                "b": [],
                "matched": {"neutral": [], "adduct": [], "lines": []},
                "competitors_tested": 0,
                "excluded": [],
                "contradicted": False,
            },
            "c13_gate": {"fact": False, "why": "few_files"},
        },
        "split": {
            "ion": "C10H16NO7-",
            "channel": "[M+NO3]-",
            "grid": ["[M+NO3]-", "[M-H]-"],
            "readings": [
                reading("C10H16O4", "[M+NO3]-", committed=True),
                reading("C10H17NO7", "[M-H]-", plausible=False, fails="senior_cap"),
            ],
            "locked": [],
            "space": {"profile": "NO3", "context": "chamber"},
        },
        "formula_structures": {"count": None, "detail": "not enumerated"},
        "name_universe": {
            "evaluable": False,
            "not_evaluated": "the reference data lacks mcm331",
            "n": 1,
            "lift": False,
            "name": None,
            "detail": "not evaluated",
        },
    }
    base.update(changes)
    return base


def row(
    row_id="r1",
    *,
    formula="C10H16O4",
    mechanism="im-no3",
    ion="C10H16NO7-",
    peak_facts=None,
    **provenance,
) -> dict:
    return {
        "peak_assignment_id": row_id,
        "role": "M0",
        "assigned_formula": formula,
        "ion_formula": ion,
        "ionization_mechanism_id": mechanism,
        "source": "untargeted",
        "provenance": {
            "evidence": 0.9,
            "plausibility": 0.9,
            "peak_facts": facts() if peak_facts is None else peak_facts,
            **provenance,
        },
    }


CONFIG = {
    "measurement_model": ORBITRAP,
    "resolved_profile": {"profile": "NO3"},
    "level_space": LEVEL_SPACE,
}


def stored(**changes) -> dict:
    """A row as its run stored it, with an own in-band 18O line and two
    structures for its formula: 4a by this build's rules."""
    lines = copy.deepcopy(facts()["isotope_lines"])
    lines["source"]["matched"] = {"neutral": ["O"], "adduct": [], "lines": ["18O"]}
    one = row(
        peak_facts=facts(
            isotope_lines=lines, formula_structures={"count": 2, "detail": "two"}
        )
    )
    one.update(changes)
    return one


def test_a_stored_run_is_levelled_again_from_its_facts():
    one = stored()
    summary = relevel_rows([one], CONFIG, NOTATIONS)
    assert one["level"] == scale.LEVEL_4A
    assert summary["levels"] == {"4a": 1}
    assert summary["level_rules_version"] == level_rules.RULES_VERSION


def test_a_rule_changed_re_levels_stored_rows_without_a_new_run(monkeypatch):
    rows = [stored()]
    apply_levels(
        rows,
        notation_by_id=NOTATIONS,
        measurement_model=ORBITRAP,
        level_space=LEVEL_SPACE,
        profile_name="NO3",
    )
    assert rows[0]["level"] == scale.LEVEL_4A
    config = {
        **CONFIG,
        "identification_level": {"level_rules_version": level_rules.RULES_VERSION},
    }
    assert not is_stale(config)
    # 2c's rule changed to read two structures as one, under a new version.
    monkeypatch.setattr(level_rules, "SINGLE_STRUCTURE", 2)
    bumped = bump(monkeypatch)
    assert is_stale(config)
    summary = relevel_rows(rows, config, NOTATIONS)
    assert rows[0]["level"] == scale.LEVEL_2C
    assert rows[0]["provenance"][IDENTIFICATION_LEVEL]["rules_version"] == bumped
    assert summary["level_rules_version"] == bumped
    assert summary["levels"] == {"2c": 1}


def test_a_run_levelled_at_the_old_bar_is_levelled_again_at_this_one():
    # Version 9 read the lowconf bar at 0.45: a row at 0.6 read 4b by it, and
    # its stored evidence holds it at 5a by this build's 0.80.
    one = row(evidence=0.6)
    one["level"] = "4b"
    one["provenance"][IDENTIFICATION_LEVEL] = {
        "level": "4b",
        "evidence": "4b: the split is pinned",
        "lift": "a positive fact",
        "rules_version": 9,
    }
    config = {**CONFIG, "identification_level": {"level_rules_version": 9}}
    assert is_stale(config)
    summary = relevel_rows([one], config, NOTATIONS)
    assert summary["levels"] == {"5a": 1}
    record = one["provenance"][IDENTIFICATION_LEVEL]
    assert record["ceilings"] == ["low_confidence"]
    # The same scale on another version: nothing is kept apart.
    assert BEFORE not in one["provenance"]


def test_a_level_of_the_old_scale_is_kept_apart_and_never_relabelled():
    old = {"level": "4b", "evidence": "the split is open", "lift": "settle it"}
    one = stored(level="4b")
    one["provenance"][IDENTIFICATION_LEVEL] = old
    relevel_rows([one], CONFIG, NOTATIONS)
    assert one["provenance"][BEFORE] == old
    assert one["level"] == scale.LEVEL_4A


def line_of(owner, row_id="r1-13c") -> dict:
    """An isotope line's row as the run stored it under its owner."""
    return {
        **row(row_id, peak_facts={}),
        "role": "iso_child",
        "owner_peak_assignment_id": owner["peak_assignment_id"],
    }


def bump(monkeypatch) -> int:
    """The rules under a new version, as a release that changes one has them."""
    bumped = level_rules.RULES_VERSION + 1
    for module in (level_rules, identification_level, relevel):
        monkeypatch.setattr(module, "RULES_VERSION", bumped)
    return bumped


def test_an_isotope_lines_row_keeps_no_earlier_level_of_this_scale(monkeypatch):
    # The line shows its owner's level under the version that stated it, and
    # one no row owns is this build's own statement: neither reads as a level
    # of the older scale once a rule changes.
    owner = stored()
    line, orphan = line_of(owner), line_of({"peak_assignment_id": "gone"}, "r2-13c")
    rows = [owner, line, orphan]
    relevel_rows(rows, CONFIG, NOTATIONS)
    version = level_rules.RULES_VERSION
    assert [r["level"] for r in rows] == [scale.LEVEL_4A, scale.LEVEL_4A, None]
    assert [r["provenance"][IDENTIFICATION_LEVEL]["rules_version"] for r in rows] == [
        version
    ] * 3
    bumped = bump(monkeypatch)
    relevel_rows(rows, CONFIG, NOTATIONS)
    assert [r["provenance"][IDENTIFICATION_LEVEL]["rules_version"] for r in rows] == [
        bumped
    ] * 3
    assert not any(BEFORE in r["provenance"] for r in rows)


def test_an_isotope_lines_level_of_the_old_scale_outlives_a_second_re_level(
    monkeypatch,
):
    old = {"level": "4b", "evidence": "the split is open", "lift": "settle it"}
    owner = stored(level="4b")
    line = line_of(owner)
    owner["provenance"][IDENTIFICATION_LEVEL] = old
    line["provenance"][IDENTIFICATION_LEVEL] = {**old, "inherited_from": "r1"}
    relevel_rows([owner, line], CONFIG, NOTATIONS)
    bump(monkeypatch)
    relevel_rows([owner, line], CONFIG, NOTATIONS)
    assert owner["provenance"][BEFORE] == old
    assert line["provenance"][BEFORE] == {**old, "inherited_from": "r1"}
    assert line["level"] == scale.LEVEL_4A


def test_a_run_from_before_the_facts_is_marked_for_a_rerun():
    old = {"level": "4a", "evidence": "pinned", "lift": "MS/MS"}
    one = row(peak_facts={"rivals": []})
    one["level"] = "4a"
    one["provenance"][IDENTIFICATION_LEVEL] = old
    summary = relevel_rows([one], CONFIG, NOTATIONS)
    assert summary["needs_rerun"] is True
    assert one["level"] is None
    assert one["provenance"][BEFORE] == old


def test_a_row_no_stage_elected_reads_its_level_again_and_asks_no_rerun():
    # A person's row and one a batch wrote: their run enumerated no competitor
    # of theirs, which is what they read, not a fact the run failed to record.
    hand = row("hand", source="manual", peak_facts={})
    hand["source"] = "manual"
    written = row("written", peak_facts={}, batch_known_species={"batch_peak_id": "T"})
    rows = [stored(), hand, written, line_of(hand)]
    for one in (hand, written):
        del one["provenance"]["peak_facts"]
        record = level_in_run(one, CONFIG, NOTATIONS)
        one["level"] = record["level"]
        one["provenance"][IDENTIFICATION_LEVEL] = record
    stated = copy.deepcopy([hand, written])
    summary = relevel_rows(rows, CONFIG, NOTATIONS)
    assert [hand, written] == stated
    assert hand["level"] == scale.LEVEL_5A
    assert "needs_rerun" not in summary
    assert summary["levels"] == {"4a": 1, "5a": 2}
    assert summary["isotopologue_levels"] == {"5a": 1}


def hand(formula, ion, mechanism="im-no3") -> dict:
    """A person's row as an edit writes it: none of its run's facts on it."""
    one = row("hand", formula=formula, ion=ion, mechanism=mechanism)
    one["source"] = "manual"
    del one["provenance"]["peak_facts"]
    return one


@pytest.mark.parametrize(
    "one, recorded, level",
    [
        pytest.param(
            hand("C10H16O4", "C10H16NO7-"),
            {"measurement_model": {"instrument_class": {"class": "tof"}}},
            scale.NOT_ASSESSED,
            id="a TOF sample",
        ),
        pytest.param(
            hand("HNO3", "HN2O6-"), {}, scale.REAGENT, id="the reagent's own acid"
        ),
        pytest.param(
            hand("CH4N2O", "CH5N2O+", "im-mh"),
            {"resolved_profile": {"profile": "UR"}},
            scale.REAGENT,
            id="the reagent's own urea",
        ),
        pytest.param(
            hand("C5H7N3O12", "C5H7N4O15-"), {}, scale.LEVEL_5B, id="past the O cap"
        ),
        pytest.param(
            hand("C5H7N3O12", "C5H7N4O15-"),
            {"level_space": {**LEVEL_SPACE, "nox_skeleton": True}},
            scale.LEVEL_5A,
            id="a nitrate skeleton the run reads",
        ),
    ],
)
def test_a_row_written_into_a_run_reads_what_a_re_level_gives_it(one, recorded, level):
    # The run recorded its instrument's class, its level space and, by the
    # row's mechanism, the channel: what the level of a row no stage elected
    # reads on the day it is written, and again in a re-level.
    config = {**CONFIG, **recorded}
    record = level_in_run(one, config, NOTATIONS)
    assert record["level"] == level
    one["level"] = record["level"]
    one["provenance"][IDENTIFICATION_LEVEL] = record
    stated = copy.deepcopy(one)
    relevel_rows([one], config, NOTATIONS)
    assert one == stated


def test_the_notations_are_spelled_as_a_run_spells_them():
    # A level's text names the channel: the run's own table gives the labelled
    # nitrate as [M+[15N]O3]-, the mechanism's row as [M+^NO3]-.
    stored_rows = [("im-15n", "[M+^NO3]-"), ("im-h", "[M-H]-")]

    class Session:
        async def execute(self, _statement):
            return SimpleNamespace(all=lambda: stored_rows)

    spelled, mechanism_id_by_notation = (
        sample_mechanisms._untargeted_ionization_notations(
            [
                SimpleNamespace(ionization_mechanism_id=key, ionization_mechanism=text)
                for key, text in stored_rows
            ]
        )
    )
    assert spelled[0] != stored_rows[0][1]
    assert asyncio.run(relevel.notations(Session())) == {
        key: text for text, key in mechanism_id_by_notation.items()
    }


def test_a_run_from_before_any_level_record_is_stale():
    assert rules_version_of({}) is None
    assert is_stale({})
    assert is_stale({"identification_level": {"level_rules_version": 8}})
    assert is_stale({"tiering": {"identification_level": {"level_rules_version": 7}}})
    assert not is_stale(
        {"identification_level": {"level_rules_version": level_rules.RULES_VERSION}}
    )
