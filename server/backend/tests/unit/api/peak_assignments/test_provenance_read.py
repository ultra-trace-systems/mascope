"""
Unit tests for how the read path folds the run's confidence calibration back
into a row.

The engine records `p_correct` per row and the curve it came from once per run
(`PeakAssignmentRun.confidence_calibration`). Readers still see the pair the
engine used to write into every row - `calibrated` / `calibration` - because
`provenance_with_calibration` puts it back on the detail row and
`_provenance_scalars` reads the provisional flag off the run for the list row.
These pin both, including the rows that never had the pair and the rows written
before the move that still carry their own.
"""

import copy
import importlib.util
from pathlib import Path

import pytest

from mascope_backend.api.new.peak_assignments import tiering
from mascope_backend.api.new.peak_assignments.confidence_served import (
    served_detail,
    served_p_correct,
    serves_p_correct,
)
from mascope_backend.api.new.peak_assignments.ledger_reads import (
    _provenance_scalars,
    _row_scalars,
)
from mascope_backend.api.new.peak_assignments.model_readers import (
    detail_with_calibration,
    provenance_with_calibration,
)


_CURVE = {"instrument": "orbi", "provisional": True, "source": "demo goldens"}
_SERVED_CURVE = {"instrument": "orbi", "provisional": False, "source": "curated"}
_DATABASE_ROW = {"confidence": 1.0, "evidence": 0.85, "p_correct": 0.91}
_UNTARGETED_ROW = {"plausibility": 1.0, "evidence": 0.42}

#: Every provenance shape the column can hold, for the agreement test below.
_SHAPES = {
    "a row written after the move": {"p_correct": 0.91},
    "a row carrying its own block": {
        **_DATABASE_ROW,
        "calibrated": True,
        "calibration": {"provisional": False},
    },
    "a row carrying calibrated alone": {**_DATABASE_ROW, "calibrated": False},
    "a row carrying calibration alone": {
        **_DATABASE_ROW,
        "calibration": {"provisional": False},
    },
    "an uncalibrated legacy row": {
        "p_correct": None,
        "calibrated": False,
        "calibration": None,
    },
    "an untargeted row": _UNTARGETED_ROW,
    "an imported row with the client's own calibrated": {
        "engine_note": "external",
        "calibrated": True,
    },
    "an empty blob": {},
}


class TestProvenanceWithCalibration:
    def test_a_database_row_gets_the_pair_from_the_run(self):
        folded = provenance_with_calibration(_DATABASE_ROW, _CURVE)
        # The curve is provisional, so its value is withheld beside it.
        assert folded == {
            **_DATABASE_ROW,
            "p_correct": None,
            "calibrated": True,
            "calibration": _CURVE,
        }
        # A new dict, not the caller's mutated in place.
        assert "calibration" not in _DATABASE_ROW
        assert _DATABASE_ROW["p_correct"] == 0.91

    def test_a_row_read_at_a_curve_no_longer_provisional_serves_its_value(self):
        folded = provenance_with_calibration(_DATABASE_ROW, _SERVED_CURVE)
        assert folded == {
            **_DATABASE_ROW,
            "calibrated": True,
            "calibration": _SERVED_CURVE,
        }

    def test_an_uncalibrated_run_says_so(self):
        row = {**_DATABASE_ROW, "p_correct": None}
        assert provenance_with_calibration(row, None) == {
            **row,
            "calibrated": False,
            "calibration": None,
        }

    def test_a_row_without_p_correct_never_had_the_pair(self):
        """Stage B rows, unassigned rows, imported rows: untouched."""
        assert provenance_with_calibration(_UNTARGETED_ROW, _CURVE) == _UNTARGETED_ROW
        assert provenance_with_calibration(None, _CURVE) is None
        assert provenance_with_calibration({}, _CURVE) == {}

    def test_a_row_that_still_carries_its_own_block_is_left_as_it_is(self):
        """Written before the move, or seeded that way: its block wins."""
        own = {
            **_DATABASE_ROW,
            "calibrated": True,
            "calibration": {"provisional": False},
        }
        assert provenance_with_calibration(own, _CURVE) is own
        # Its block says no curve, so its value is not served either; the
        # block itself is left as it is.
        stripped = {**_DATABASE_ROW, "calibrated": False}
        assert provenance_with_calibration(stripped, _CURVE) == {
            **stripped,
            "p_correct": None,
        }
        assert stripped["p_correct"] == 0.91

    def test_a_row_whose_own_block_is_provisional_withholds_its_value(self):
        own = {**_DATABASE_ROW, "calibrated": True, "calibration": _CURVE}
        folded = provenance_with_calibration(own, _SERVED_CURVE)
        assert folded == {**own, "p_correct": None}


class TestProvenanceScalars:
    def test_the_provisional_flag_comes_off_the_run(self):
        scalars = _provenance_scalars(_DATABASE_ROW, _CURVE)
        # Read at a provisional curve: the value is withheld, the flag stays.
        assert scalars["p_correct"] is None
        assert scalars["p_correct_provisional"] is True

    def test_a_curve_no_longer_provisional_serves_the_value(self):
        scalars = _provenance_scalars(_DATABASE_ROW, _SERVED_CURVE)
        assert scalars["p_correct"] == 0.91
        assert scalars["p_correct_provisional"] is False

    def test_a_row_with_its_own_served_block_serves_its_value(self):
        own = {**_DATABASE_ROW, "calibration": {"provisional": False}}
        assert _provenance_scalars(own, _CURVE)["p_correct"] == 0.91

    def test_a_row_with_its_own_block_reads_that_block(self):
        own = {**_DATABASE_ROW, "calibration": {"provisional": False}}
        assert _provenance_scalars(own, _CURVE)["p_correct_provisional"] is False

    def test_rows_without_p_correct_report_no_flag(self):
        """The run's curve says nothing about a row it did not calibrate."""
        assert (
            _provenance_scalars(_UNTARGETED_ROW, _CURVE)["p_correct_provisional"]
            is None
        )
        assert _provenance_scalars(None, _CURVE)["p_correct_provisional"] is None

    def test_an_uncalibrated_run_reports_no_flag(self):
        row = {**_DATABASE_ROW, "p_correct": None}
        assert _provenance_scalars(row, None)["p_correct_provisional"] is None

    def test_the_other_scalars_are_unchanged(self):
        row = {**_DATABASE_ROW, "corroboration": {"n_adducts": 2}}
        scalars = _provenance_scalars(row, _CURVE)
        assert scalars["evidence"] == 0.85
        assert scalars["corroboration_adducts"] == 2

    def test_the_channel_count_reaches_the_ledger(self):
        # The corroboration marker is blank on an untargeted row without this:
        # `corroboration_adducts` counts the adducts a CURATED compound matched
        # through, so it is null on most of a ledger.
        row = {**_UNTARGETED_ROW, "cross_channel": {"channels": ["[M+H]+", "[M+NH4]+"]}}
        assert _provenance_scalars(row, None)["corroboration_channels"] == 2

    def test_a_row_seen_in_one_channel_says_one(self):
        # Not None: one channel is a measured answer, and the marker's own
        # threshold is what decides whether it is worth rendering.
        row = {**_UNTARGETED_ROW, "cross_channel": {"channels": ["[M+NH4]+"]}}
        assert _provenance_scalars(row, None)["corroboration_channels"] == 1

    def test_a_row_the_pass_never_reached_has_no_count(self):
        # Absent rather than 0, so "not measured" stays distinguishable from
        # "measured and found nothing" the way every other scalar here is.
        assert (
            _provenance_scalars(_UNTARGETED_ROW, None)["corroboration_channels"] is None
        )
        assert (
            _provenance_scalars({"cross_channel": {"inherited_from": "pa-1"}}, None)[
                "corroboration_channels"
            ]
            is None
        )


class TestTheCandidateDensityOnTheLedger:
    """Step 2.4: how many formulas the peak's evidence could not tell apart.

    A ledger column rather than inspector detail because it cannot be recovered
    from what the row stores: `alternatives` is capped at the run's
    `max_alternatives`, so a reader counting those counts the cap.
    """

    def test_the_count_reaches_the_ledger(self):
        row = {**_UNTARGETED_ROW, "candidate_density": 3}
        assert _provenance_scalars(row, None)["candidate_density"] == 3

    def test_an_uncontested_peak_says_one(self):
        # Not None: one is a measured answer - the winner stood alone at the top
        # of the arbitration - and it is the answer the tiering acts on.
        row = {**_UNTARGETED_ROW, "candidate_density": 1}
        assert _provenance_scalars(row, None)["candidate_density"] == 1

    def test_a_row_nothing_measured_has_no_count(self):
        # An isotopologue, or a row imported from an engine that sends none.
        # Absent rather than 0, so "not measured" stays distinguishable from
        # "measured and found nothing", as every other scalar here is.
        assert _provenance_scalars(_UNTARGETED_ROW, None)["candidate_density"] is None
        assert _provenance_scalars(None, None)["candidate_density"] is None

    def test_it_is_not_the_number_of_candidates(self):
        # Stage A records both, and they answer different questions: how many
        # the confidence was normalised across, and how many of those the
        # evidence could not separate.
        row = {**_DATABASE_ROW, "n_candidates": 9, "candidate_density": 2}
        assert _provenance_scalars(row, _CURVE)["candidate_density"] == 2


@pytest.mark.parametrize("provenance", _SHAPES.values(), ids=list(_SHAPES))
def test_the_detail_fold_and_the_ledger_scalars_agree(provenance):
    """One row, two readers, one answer.

    The detail response carries both: the folded `provenance` the inspector
    reads its provisional marker out of, and the flattened
    `p_correct_provisional` the ledger column renders. They are produced by
    different functions on adjacent lines, so a row they resolve differently
    makes a single response contradict itself - `calibrated: false` beside a
    provisional flag read off the run. Both go through `_row_calibration`,
    and this is what says they still do.
    """
    for curve in (_CURVE, _SERVED_CURVE):
        folded = provenance_with_calibration(dict(provenance), curve)
        detail_curve = folded.get("calibration") if isinstance(folded, dict) else None
        ledger = _provenance_scalars(dict(provenance), curve)
        assert (detail_curve or {}).get("provisional") == ledger[
            "p_correct_provisional"
        ]
        # And the value served beside it: withheld in both, or the same in both.
        assert (folded or {}).get("p_correct") == ledger["p_correct"]


class TestTheRuleRecordsOnTheLedger:
    """What the gate card reads of every committed row, flattened (#3134).

    Each is None where the row holds no such record, so a run that predates
    the record reads as not measured rather than as nothing found.
    """

    def test_the_reasons_rules_in_order(self):
        row = {
            "tier_reasons": [
                {"rule": "evidence_band", "detail": "x", "caps": False},
                {"rule": "lone_peak", "detail": "y", "caps": True},
            ]
        }
        assert _provenance_scalars(row)["tier_reason_rules"] == [
            "evidence_band",
            "lone_peak",
        ]

    def test_a_reason_naming_no_rule_is_left_out(self):
        # The column is a list of names; a None in it would fail the row's
        # validation and with it the whole page.
        row = {"tier_reasons": [{"detail": "x"}, "text", {"rule": "lone_peak"}]}
        assert _provenance_scalars(row)["tier_reason_rules"] == ["lone_peak"]

    def test_no_reasons_is_none(self):
        assert _provenance_scalars({})["tier_reason_rules"] is None
        assert _provenance_scalars({"tier_reasons": []})["tier_reason_rules"] is None

    def test_the_mass_gate_corroboration(self):
        def read(gate):
            return _provenance_scalars({"mass_gate": gate})["mass_gate_corroborated"]

        assert read({"corroborated_by": "list"}) is True
        # What a run before MAS-1250 recorded on a target library's row.
        assert read({"corroborated_by": "curated"}) is True
        assert read({"corroborated_by": ["second_channel"]}) is True
        assert read({"corroborated_by": None, "capped": True}) is False
        assert _provenance_scalars({})["mass_gate_corroborated"] is None

    def test_the_absent_lines_are_counted(self):
        envelope = {
            "lines": [
                {"state": "absent"},
                {"state": "found"},
                {"state": "untestable"},
                {"state": "absent"},
            ]
        }
        scalars = _provenance_scalars({"predicted_envelope": envelope})
        assert scalars["envelope_absent_lines"] == 2
        # Asked and nothing missing is 0; never asked is None.
        assert (
            _provenance_scalars({"predicted_envelope": {"lines": []}})[
                "envelope_absent_lines"
            ]
            == 0
        )
        assert _provenance_scalars({})["envelope_absent_lines"] is None

    def test_an_unseparated_peak_with_no_separated_partner(self):
        def read(provenance):
            return _provenance_scalars(provenance)["peak_unseparated"]

        unseparated = {"peak_separation": {"separated": False}}
        assert read(unseparated) is True
        assert read({**unseparated, "cross_channel": {"separated_through": []}}) is True
        # A partner channel committing the neutral on a separated peak clears it.
        assert (
            read({**unseparated, "cross_channel": {"separated_through": ["[M+Br]-"]}})
            is False
        )
        assert read({"peak_separation": {"separated": True}}) is False
        assert read({}) is None


#: A row whose recorded facts name every 5b rule the card counts (MAS-1634).
_EVERY_5B_FACT = {
    "peak_facts": {
        "isotope_lines": {"source": {"contradicted": True}},
        "fluorine": {"f": 4, "confirmed_by": [], "unconfirmed": True},
        "cf2_ladder": {"refuted_by": {"by": "13c_line"}},
        "competitors": {"widened": {"admitted": False}},
    },
    "mass_z": -6.5,
    "plausibility": 0.05,
}


class TestTheLevelOnTheLedger:
    """The level's columns beside the row's ``level`` (MAS-1634): the
    contract's three, and the 5b rules its facts name, which the card's G15
    counts at 4 or above."""

    @staticmethod
    def named(provenance, formula="C6H8F4O2"):
        row = {"assigned_formula": formula, "provenance": provenance}
        return _row_scalars(row)["level_5b_facts"]

    def test_every_5b_rule_its_facts_name(self):
        assert self.named(dict(_EVERY_5B_FACT)) == [
            "contradicted_own_lines",
            "refuted_cf2_ladder",
            "outside_enumerable_space",
            "off_calibration",
            "plausibility_floor",
        ]

    def test_a_perfluoro_acids_refuted_ladder_is_none_of_them(self):
        assert "refuted_cf2_ladder" not in self.named(dict(_EVERY_5B_FACT), "C4HF7O2")

    def test_facts_that_name_none(self):
        provenance = {
            "peak_facts": {
                "isotope_lines": {"source": {"contradicted": False}},
                "fluorine": {"f": 4, "confirmed_by": [], "unconfirmed": True},
                "cf2_ladder": {"refuted_by": None},
                "competitors": {"widened": {"admitted": True}},
            },
            # At the line: z of 6 and the floor itself are no rule's.
            "mass_z": 6.0,
            "plausibility": 0.1,
        }
        assert self.named(provenance) == []

    def test_a_row_with_no_facts_record_names_none_at_all(self):
        # Not measured, not "nothing found": a run before the facts.
        assert self.named({"mass_z": 9.0}) is None
        assert self.named(None) is None

    def test_the_contract_columns_come_off_the_level_record(self):
        record = {
            "level": "4a",
            "ion_only_why": "",
            "fact_kind": "13C; route",
            "fact_family": "ion; split",
        }
        scalars = _provenance_scalars({"identification_level": record})
        assert (
            scalars["ion_only_why"],
            scalars["fact_kind"],
            scalars["fact_family"],
        ) == (None, "13C; route", "ion; split")
        ion = {"level": "4c", "ion_only_why": "split open: the split is open"}
        assert _provenance_scalars({"identification_level": ion})["ion_only_why"] == (
            "split open: the split is open"
        )
        assert _provenance_scalars({})["fact_kind"] is None


def _card_metrics():
    """The gate card's metrics module (``tooling/assignment_compare``), loaded
    from the checkout: it is a script folder, not a package."""
    root = next(
        parent
        for parent in Path(__file__).resolve().parents
        if (parent / "tooling" / "assignment_compare" / "metrics.py").is_file()
    )
    path = root / "tooling" / "assignment_compare" / "metrics.py"
    spec = importlib.util.spec_from_file_location("card_metrics", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


#: Provenance shapes for the card's agreement test below.
_RULE_SHAPES = {
    "an empty blob": {},
    "reasons, a corroborated gate, an envelope, a separated peak": {
        "tier_reasons": [{"rule": "corroborated", "detail": "", "caps": False}],
        "mass_gate": {"corroborated_by": "list"},
        "predicted_envelope": {"lines": [{"state": "found"}]},
        "peak_separation": {"separated": True},
    },
    "an uncorroborated gate, two absent lines, an unseparated peak": {
        "tier_reasons": [{"rule": "absent_line", "detail": "", "caps": True}],
        "mass_gate": {"corroborated_by": None},
        "predicted_envelope": {
            "lines": [{"state": "absent"}, {"state": "absent"}, {"state": "found"}]
        },
        "peak_separation": {"separated": False},
        "cross_channel": {"channels": ["a", "b"]},
    },
    "an unseparated peak a partner channel clears": {
        "tier_reasons": [],
        "peak_separation": {"separated": False},
        "cross_channel": {"separated_through": ["b"]},
    },
    "an envelope with no lines": {"predicted_envelope": {}},
    "a row a series of its batch keeps at assigned": {
        "tier_reasons": [
            {"rule": "series_anchor", "detail": "", "caps": False},
            {"rule": "no_close_rival", "detail": "", "caps": False},
        ],
        "series": {"has_anchor": True},
    },
    "facts naming every 5b rule": _EVERY_5B_FACT,
    "facts naming no 5b rule": {
        "peak_facts": {"competitors": {"widened": {"admitted": True}}},
        "mass_z": 0.4,
        "plausibility": 0.8,
    },
}


#: A neutral whose fluorine the 5b rules doubt, and an acid of the perfluoro
#: series, whose fluorine they do not.
@pytest.mark.parametrize("formula", ["C6H8F4O2", "C4HF7O2"])
@pytest.mark.parametrize("provenance", _RULE_SHAPES.values(), ids=list(_RULE_SHAPES))
def test_the_card_reads_off_the_ledger_what_it_read_off_the_detail(provenance, formula):
    """The gate card read these five from each row's detail provenance; it now
    reads them off the ledger where the server serves them. Both reads must
    give the card the same columns, or a card's readings would move with the
    server it ran against rather than with the engine."""
    metrics = _card_metrics()
    row = {"assigned_formula": formula, "provenance": dict(provenance)}
    assert metrics.ledger_columns(_row_scalars(row)) == metrics.provenance_columns(
        dict(provenance), formula
    )


def test_g12_knows_every_escape_of_the_tiering_rule():
    """G12 names the four second observations ``tiering.lone_peak_reason``
    lets a search row escape on, by the reasons the rule's rows keep their
    tier on; the series one is the reason it reads off the ledger."""
    metrics = _card_metrics()
    assert metrics.LONE_PEAK_ESCAPES == (
        tiering.REASON_SECOND_LINE,
        tiering.REASON_CORROBORATED,
        tiering.REASON_SERIES_ANCHOR,
        tiering.REASON_ON_A_LIST,
    )
    assert metrics.SERIES_ANCHOR == tiering.REASON_SERIES_ANCHOR
    # The rule's series escape is what raises that reason on a kept row.
    row = {
        "source": "untargeted",
        "assigned_formula": "C6H10O4",
        "provenance": {
            "cross_channel": {"channels": ["dep"]},
            tiering.SERIES: {"has_anchor": True, "unit": "CH2"},
        },
    }
    assert tiering.lone_peak_reason(row, []) is None
    assert metrics.SERIES_ANCHOR in [r["rule"] for r in tiering.standing_reasons(row)]
    row["provenance"].pop(tiering.SERIES)
    assert tiering.lone_peak_reason(row, [])["rule"] == tiering.REASON_LONE_PEAK


class TestServesPCorrect:
    """The one place a read asks (``confidence_served.serves_p_correct``)."""

    @pytest.mark.parametrize(
        "curve",
        [
            None,
            {},
            {"provisional": True},
            # Only an explicit "not provisional" serves: a curve that does not
            # say so is not one anybody vouched for.
            {"provisional": None},
            {"provisional": "false"},
            {"provisional": 0},
            "not a curve",
        ],
    )
    def test_withheld(self, curve):
        assert serves_p_correct(curve) is False

    def test_served(self):
        assert serves_p_correct({"provisional": False}) is True
        assert serves_p_correct(_SERVED_CURVE) is True

    def test_the_value_follows_the_rows_curve(self):
        assert served_p_correct(_DATABASE_ROW, _CURVE) is None
        assert served_p_correct(_DATABASE_ROW, _SERVED_CURVE) == 0.91
        assert served_p_correct(_DATABASE_ROW, None) is None
        assert served_p_correct(None, _SERVED_CURVE) is None
        # A row the run did not calibrate has no curve, whatever the run's.
        assert served_p_correct(_UNTARGETED_ROW, _SERVED_CURVE) is None


# --- the earlier readings a detail record keeps (MAS-1581) --------------------


def _judged(p_correct, boost):
    """A reading as the engine judged it: its value and the corroboration
    boost read off the same curve."""
    return {
        "p_correct": p_correct,
        "corroboration": {
            "adducts": ["[M+H]+", "[M+Na]+"],
            "n_adducts": 2,
            "boost": boost,
        },
    }


def _member_state(p_correct):
    """A member state a batch record displaced (``batch_marks.member_state``)."""
    return {"sample_item_id": "si-1", "candidate": 1, "tier": 1, "p_correct": p_correct}


def _detail_record():
    """A detail record holding every place an earlier reading is kept."""
    return {
        "alternatives": [
            {
                "assigned_formula": "C6H12O6",
                "source": "peak_assignment",
                "engine_judgement": {**_judged(0.81, 0.04), "evidence": 0.7},
            },
            {"assigned_formula": "C5H12N2O4", "fit_score": 0.4},
        ],
        "provenance": {
            **_judged(0.91, 0.05),
            "evidence": 0.85,
            "manual": {
                "previous": {
                    "assigned_formula": "C6H12O6",
                    "engine_judgement": _judged(0.81, 0.04),
                },
                "replaced": {
                    "assigned_formula": "C6H12O6",
                    "alternatives": [{"engine_judgement": _judged(0.72, 0.03)}],
                    "provenance": {
                        **_judged(0.81, 0.04),
                        "manual": {"replaced": {"provenance": {"p_correct": 0.6}}},
                    },
                },
                # A pin's archive is a list of member states.
                "displaced_members": [_member_state(0.33)],
            },
            "batch_written_before": {
                "assigned_formula": "C6H12O6",
                "provenance": _judged(0.66, 0.02),
            },
            "known_species": {"displaced_members": {"si-1": _member_state(0.44)}},
            "water_ladder": {"displaced_members": {"si-2": _member_state(0.45)}},
            "merged_isotopologues": {
                "displaced_members": {"si-3": _member_state(0.46)}
            },
            # The external engine's own record: its number, not one off our curve.
            "engine_provenance": _judged(0.99, 0.1),
        },
    }


def _readings(value, path=()):
    """Every ``p_correct`` and ``boost`` in ``value``, by path, outside the
    external engine's record."""
    if isinstance(value, list):
        for index, item in enumerate(value):
            yield from _readings(item, (*path, index))
    elif isinstance(value, dict):
        for key, item in value.items():
            if key == "engine_provenance":
                continue
            if key in ("p_correct", "boost"):
                yield (*path, key), item
            else:
                yield from _readings(item, (*path, key))


class TestServedDetail:
    """``confidence_served.served_detail``: every reading in a detail record's
    archives is served by the same test as the row's own."""

    def test_the_record_holds_a_reading_in_every_place(self):
        found = dict(_readings(_detail_record()))
        # 11 values and 6 boosts: the tests below are only as good as this.
        assert sum(1 for path in found if path[-1] == "p_correct") == 11
        assert sum(1 for path in found if path[-1] == "boost") == 6

    @pytest.mark.parametrize("curve", [_CURVE, None], ids=["provisional", "no run"])
    def test_a_provisional_curve_leaves_no_value_at_any_depth(self, curve):
        served = served_detail(_detail_record(), curve)
        assert {path: v for path, v in _readings(served) if v is not None} == {}
        # What is not read off the curve stays.
        corroboration = served["provenance"]["manual"]["previous"]["engine_judgement"][
            "corroboration"
        ]
        assert corroboration["adducts"] == ["[M+H]+", "[M+Na]+"]
        assert corroboration["n_adducts"] == 2
        assert served["alternatives"][0]["engine_judgement"]["evidence"] == 0.7

    def test_a_served_curve_serves_each_as_stored(self):
        record = _detail_record()
        assert served_detail(record, _SERVED_CURVE) == {
            "alternatives": record["alternatives"],
            "provenance": record["provenance"],
        }

    @pytest.mark.parametrize("curve", [_CURVE, _SERVED_CURVE, None])
    def test_the_external_engines_record_is_served_as_stored(self, curve):
        served = served_detail(_detail_record(), curve)
        assert served["provenance"]["engine_provenance"] == _judged(0.99, 0.1)

    def test_a_reading_with_its_own_block_answers_with_that_block(self):
        record = {
            "alternatives": [
                {
                    "engine_judgement": {
                        **_judged(0.8, 0.04),
                        "calibration": _SERVED_CURVE,
                    }
                },
                {
                    "engine_judgement": {
                        **_judged(0.7, 0.03),
                        "calibrated": True,
                        "calibration": _CURVE,
                    }
                },
            ],
            "provenance": None,
        }
        own_served, own_provisional = (
            alt["engine_judgement"]
            for alt in served_detail(record, _CURVE)["alternatives"]
        )
        assert own_served["p_correct"] == 0.8
        assert own_served["corroboration"]["boost"] == 0.04
        own_provisional = served_detail(record, _SERVED_CURVE)["alternatives"][1][
            "engine_judgement"
        ]
        assert own_provisional["p_correct"] is None
        assert own_provisional["corroboration"]["boost"] is None

    def test_a_boost_with_no_value_beside_it_is_withheld(self):
        """A boost is served only beside a served value, never on its own."""
        record = {
            "alternatives": None,
            "provenance": {"corroboration": {"n_adducts": 2, "boost": 0.05}},
        }
        served = served_detail(record, _SERVED_CURVE)
        assert served["provenance"]["corroboration"] == {"n_adducts": 2, "boost": None}

    def test_the_stored_record_is_not_touched(self):
        record = _detail_record()
        before = copy.deepcopy(record)
        served_detail(record, _CURVE)
        assert record == before

    def test_nothing_to_serve(self):
        assert served_detail({}, _CURVE) == {"alternatives": None, "provenance": None}


class TestDetailWithCalibration:
    """``model_readers.detail_with_calibration``: the run's curve folded back
    into the row, and its archives served, in one call for both readers."""

    def test_the_archives_are_served_and_the_curve_folded_in(self):
        served = detail_with_calibration(_detail_record(), _CURVE)
        provenance = served["provenance"]
        assert provenance["p_correct"] is None
        assert provenance["calibrated"] is True
        assert provenance["calibration"] == _CURVE
        assert provenance["corroboration"]["boost"] is None
        assert provenance["manual"]["replaced"]["provenance"]["p_correct"] is None
        assert served["alternatives"][0]["engine_judgement"]["p_correct"] is None

    def test_a_served_curve_serves_the_archives(self):
        served = detail_with_calibration(_detail_record(), _SERVED_CURVE)
        assert served["provenance"]["p_correct"] == 0.91
        assert (
            served["provenance"]["manual"]["replaced"]["provenance"]["p_correct"]
            == 0.81
        )
        assert served["alternatives"][0]["engine_judgement"]["p_correct"] == 0.81
