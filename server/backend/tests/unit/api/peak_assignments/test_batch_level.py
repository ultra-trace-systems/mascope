"""The batch's level: each batch peak's reading one pooled pair (MAS-1634).

``batch_level`` reads a batch peak's records into peaky's rules: its window
record's competitors and chains, its batch checks' vetoes, its route fact,
its TOF test set, and the pair facts pooled over its members (the line tests,
the series line test, lowconf and fluorine, the split, the amine facts); it
iterates the series exclusion with the anchors the pass reads to a fixed
point, and lays the urea cluster-partner rule over the converged levels.
"""

from __future__ import annotations

import copy
from types import SimpleNamespace

from mascope_backend.api.new.peak_assignments import level_scale as scale
from mascope_backend.api.new.peak_assignments.batch_level import (
    BatchContext,
    MemberLevel,
    batch_level_fields,
    batch_level_record_of,
    batch_pair,
    level_columns,
    levels_outcome,
    partner_facts,
    read_levels,
    row_batch_level,
    series_out,
    standing_batch_level_record,
)
from mascope_backend.api.new.peak_assignments.level_rules import (
    FINAL_RUN,
    PairFacts,
    Reading,
    decide,
)


ORBITRAP = BatchContext(instrument={"class": "orbitrap", "assessed": True})


def reading_entry(formula, mechanism, *, committed=False, plausible=True, **more):
    out = {"mechanism": mechanism, "formula": formula, "plausible": plausible}
    if committed:
        out["committed"] = True
    out.update(more)
    return out


def anchor(
    peak_id="bp-1",
    formula="C10H16O4",
    ion="C10H16NO7-",
    mechanism="m-no3",
    *,
    competitors=None,
    chains=None,
    vetoes=None,
    route=None,
    tof=None,
    mode="mode-neg",
) -> SimpleNamespace:
    reads = {
        "formula": formula,
        "ion_formula": ion,
        "ionization_mechanism_id": mechanism,
    }
    provenance = {
        "calibrated_window": {
            **reads,
            "pooled_mz": 262.08,
            "z": 0.4,
            "inside": True,
            "competitors": {
                "competitors": competitors or [],
                "competitors_total": len(competitors or []),
                "not_counted": [],
                "kept_out": [],
            },
            "series_chains": chains or {"chains": [], "competitors": []},
        }
    }
    if vetoes is not None:
        provenance["batch_checks"] = {**reads, "vetoes": vetoes}
    if route is not None:
        provenance["route_fact"] = {
            "formula": formula,
            "ionization_mechanism_id": mechanism,
            **route,
        }
    if tof is not None:
        provenance["tof_test_set"] = {**reads, "pooled_mz": 262.08, **tof}
    return SimpleNamespace(
        batch_peak_id=peak_id,
        consensus_formula=formula,
        consensus_ion_formula=ion,
        ionization_mechanism_id=mechanism,
        ionization_mode_id=mode,
        consensus_role=None,
        isotopologue_of=None,
        provenance=provenance,
    )


def record(channel="[M+NO3]-", readings=None, **pooled) -> dict:
    split = {
        "ion": "C10H16NO7-",
        "channel": channel,
        "grid": ["[M+NO3]-", "[M-H]-"],
        "readings": readings
        or [
            reading_entry("C10H16O4", channel, committed=True),
            reading_entry("C10H17NO7", "[M-H]-", plausible=False, fails="senior_cap"),
        ],
        "locked": [],
        "space": {"profile": "NO3"},
    }
    base_pooled = {
        "isotope_lines": {
            "nmin": 3,
            "a": [],
            "b": [],
            "matched": {"neutral": [], "adduct": [], "lines": []},
            "excluded": [],
            "contradicted": False,
        },
    }
    base_pooled.update(pooled)
    return {"split_facts": split, "pair_facts": base_pooled}


def members(n=3, **changes) -> list[MemberLevel]:
    out = []
    for k in range(n):
        values = dict(
            sample_item_id=f"s-{k}",
            level="4b",
            record=None,
            ion_formula="C10H16NO7-",
            intensity=1000.0 * (k + 1),
            facts={"formula_structures": {"count": None}},
            evidence=0.9,
            plausibility=0.9,
            mass_z=0.5,
        )
        values.update(changes)
        out.append(MemberLevel(**values))
    return out


def level(peak, rec, ctx=ORBITRAP, held=None):
    pair, _ = batch_pair(peak, held or members(), rec, ctx)
    return decide(pair)


# --- the pooled pair ----------------------------------------------------------------


def test_a_batch_peak_with_its_facts_reads_by_peakys_rules():
    assert level(anchor(), record()).level == scale.LEVEL_4B


def test_a_batch_not_assessed_reads_na():
    ctx = BatchContext(
        instrument={"class": "tof", "assessed": False, "reason": "no_tof_axis"}
    )
    result = level(anchor(), record(), ctx)
    assert result.level == scale.NOT_ASSESSED
    assert "no fitted mass axis" in result.evidence


def test_a_mode_with_no_run_window_states_no_level_on_its_own_pairs():
    # The windows are stated per ionization mode (MAS-1736): a pair of the
    # mode with none states no level, the other mode's pairs read theirs.
    ctx = BatchContext(
        instrument={"class": "orbitrap", "assessed": True},
        no_window_modes=frozenset({"mode-pos"}),
    )
    result = level(anchor(mode="mode-pos"), record(), ctx)
    assert result.level is None
    assert "ionization mode" in result.evidence
    assert level(anchor(mode="mode-neg"), record(), ctx).level == scale.LEVEL_4B


def test_a_batch_veto_rejects_the_pair():
    vetoes = {"iso_veto": [{"check": "REQ", "record": "required_line"}]}
    result = level(anchor(vetoes=vetoes), record())
    assert result.level == scale.LEVEL_5B
    assert result.rejected_by == ("contradicted_required_line_absent",)


def test_a_label_veto_rejects_the_pair():
    vetoes = {"label_veto": [{"state": "excess", "record": "label_line"}]}
    result = level(anchor(vetoes=vetoes), record())
    assert result.rejected_by == ("contradicted_label_twin",)


def test_any_members_mass_z_past_six_rejects_the_pair():
    held = members() + members(1, sample_item_id="s-9", mass_z=-6.8)
    assert level(anchor(), record(), held=held).level == scale.LEVEL_5B


def test_evidence_under_the_bar_in_every_sample_caps_at_5a():
    result = level(anchor(), record(), held=members(evidence=0.79))
    assert result.level == scale.LEVEL_5A
    assert result.ceilings == ("low_confidence",)


def test_one_sample_at_the_bar_lifts_the_pair():
    held = members(evidence=0.79) + members(1, sample_item_id="s-9", evidence=0.80)
    assert level(anchor(), record(), held=held).level == scale.LEVEL_4B


def test_a_samples_best_member_answers_for_it():
    # Two members of one sample: the one with the more evidence stands.
    held = members(1, evidence=0.85) + members(1, evidence=0.3)
    assert level(anchor(), record(), held=held).level == scale.LEVEL_4B


def test_a_lowconf_fact_stored_at_another_bar_is_not_read():
    # A record made at 0.45 has a pair at 0.6 lifted: the level asks the
    # members' evidence again, against this build's bar.
    at_045 = {"under": 0.45, "every_sample_under": False, "lifted_by": ["s-0"]}
    held = members(evidence=0.6)
    assert level(anchor(), record(lowconf=at_045), held=held).level == scale.LEVEL_5A
    at_090 = {"under": 0.90, "every_sample_under": True, "lifted_by": []}
    held = members(evidence=0.85)
    assert level(anchor(), record(lowconf=at_090), held=held).level == scale.LEVEL_4B


def test_unconfirmed_fluorine_in_a_sample_its_ladder_does_not_lift_caps_at_5a():
    lifted = record(
        fluorine={
            "unconfirmed_in": ["s-1"],
            "ladder_lifts_in": ["s-1"],
            "f_ladder_lift": False,
        }
    )
    assert level(anchor(), lifted).level == scale.LEVEL_4B
    unlifted = record(
        fluorine={
            "unconfirmed_in": ["s-1", "s-2"],
            "ladder_lifts_in": ["s-1"],
            "f_ladder_lift": False,
        }
    )
    assert level(anchor(), unlifted).level == scale.LEVEL_5A


def test_the_series_line_test_gives_the_elements_on_an_orbitrap():
    rec = record(
        series_lines={
            "read": True,
            "matched": {"neutral": ["C"], "adduct": [], "lines": ["13C"]},
            "c13": {"in_band": True, "resolved": False, "range": "9-11"},
        }
    )
    result = level(anchor(), rec)
    assert result.level == scale.LEVEL_4A
    assert result.fact_kind == f"ion: {scale.FACT_C13_OPEN}"


def test_without_the_series_the_vote_gives_no_carbon():
    rec = record(
        isotope_lines={
            "matched": {"neutral": ["C"], "adduct": [], "lines": ["13C"]},
            "excluded": [],
            "contradicted": False,
        },
        series_lines={"read": False, "why": "no_snr"},
    )
    assert level(anchor(), rec).level == scale.LEVEL_4B


def test_rule_cs_batch_reading_is_a_13c_fact():
    vetoes = {"carbon_count": {"fact": True, "carbon_range": "10", "n_used": 12}}
    result = level(anchor(vetoes=vetoes), record())
    assert result.level == scale.LEVEL_4A
    assert result.fact_kind == "ion: 13C"


def test_a_route_fact_is_a_split_fact():
    route = {
        "fact": True,
        "two_routes": True,
        "routes": [
            {
                "adduct": "[M+NO3]-",
                "partner_adduct": "[M-H]-",
                "r": 0.93,
                "n_spectra": 40,
                "bar": 0.8,
                "clears": True,
            }
        ],
        "exclusions": [],
    }
    result = level(anchor(route=route), record())
    assert result.level == scale.LEVEL_4A
    assert result.fact_kind == "split: route"


def test_a_competitor_the_pooled_tests_exclude_is_out():
    competitors = [
        {
            "ion": "C9H12NO8-",
            "sources": ["window"],
            "readings": [{"formula": "C9H12O5", "mechanism": "[M+NO3]-"}],
        }
    ]
    assert level(anchor(competitors=competitors), record()).level == scale.LEVEL_5A
    rec = record(
        isotope_lines={
            "matched": {"neutral": [], "adduct": [], "lines": []},
            "excluded": [{"ion": "C9H12NO8-", "b": [{"line": "13C"}]}],
            "contradicted": False,
        }
    )
    assert level(anchor(competitors=competitors), rec).level == scale.LEVEL_4B


def test_a_tof_reading_off_its_window_caps_at_5a():
    ctx = BatchContext(instrument={"class": "tof", "assessed": True})
    result = level(anchor(tof={"tof_off_window": True}), record(), ctx)
    assert result.level == scale.LEVEL_5A
    assert result.ceilings == ("off_axis_window",)


def test_a_tof_test_set_record_of_another_reading_is_not_read():
    ctx = BatchContext(instrument={"class": "tof", "assessed": True})
    peak = anchor(tof={"tof_off_window": True})
    peak.provenance["tof_test_set"]["formula"] = "C9H14O4"
    assert level(peak, record(), ctx).level == scale.LEVEL_4B


def test_a_tof_acid_cluster_reads_the_ion_formula_only():
    ctx = BatchContext(instrument={"class": "tof", "assessed": True})
    result = level(anchor(tof={"acid_cluster": True}), record(), ctx)
    assert result.level == scale.LEVEL_4C
    assert result.ion_only_why.startswith("acid cluster")


# --- the series exclusion ------------------------------------------------------------


def chains(members_, tests, unit="CH2") -> dict:
    return {"chains": [{"unit": unit, "members": members_}], "competitors": tests}


def member(k, pair_id, *, anchor_by="two_routes", two_routes=True):
    return {
        "k": k,
        "pair_id": pair_id,
        "two_routes": two_routes,
        "spacing_ok": True,
        "anchor_by": anchor_by,
    }


TESTED = {
    "ion": "C9H12NO8-",
    "tested": True,
    "unit": "CH2",
    "committed_at": {"CH2": []},
}
NAMES = {"C9H12NO8-": "C9H12O5 [M+NO3]-"}


def test_a_competitor_whose_shift_no_anchor_commits_is_out():
    record_ = chains([member(1, "a"), member(2, "b")], [TESTED])
    out = series_out(
        record_, NAMES, frozenset({"a", "b"}), frozenset({"a", "b"}), frozenset()
    )
    assert out == {"C9H12O5 [M+NO3]-"}


def test_a_competitor_an_anchor_commits_the_shift_of_stays():
    held = {**TESTED, "committed_at": {"CH2": [{"k": 1, "ion": "C10H14NO8-"}]}}
    record_ = chains([member(1, "a"), member(2, "b")], [held])
    out = series_out(
        record_,
        NAMES,
        frozenset({"a", "b"}),
        frozenset({"a", "b"}),
        frozenset({"C10H14NO8-"}),
    )
    assert out == set()


def test_a_shift_committed_only_by_a_rejected_pair_does_not_hold():
    held = {**TESTED, "committed_at": {"CH2": [{"k": 1, "ion": "C10H14NO8-"}]}}
    record_ = chains([member(1, "a"), member(2, "b")], [held])
    out = series_out(
        record_, NAMES, frozenset({"a", "b"}), frozenset({"a", "b"}), frozenset()
    )
    assert out == {"C9H12O5 [M+NO3]-"}


def test_a_member_the_pass_reads_at_5a_anchors_nothing():
    record_ = chains([member(1, "a"), member(2, "b")], [TESTED])
    out = series_out(
        record_, NAMES, frozenset({"a"}), frozenset({"a", "b"}), frozenset()
    )
    assert out == set()


def test_a_chain_does_not_run_over_a_rejected_member():
    record_ = chains([member(1, "a"), member(2, "b"), member(3, "c")], [TESTED])
    out = series_out(
        record_, NAMES, frozenset({"a", "b", "c"}), frozenset({"b", "c"}), frozenset()
    )
    assert out == set()
    out = series_out(
        record_, NAMES, frozenset({"a", "b", "c"}), frozenset({"a", "b"}), frozenset()
    )
    assert out == {"C9H12O5 [M+NO3]-"}


def test_an_untested_competitor_is_never_put_out():
    untested = {"ion": "13C line of C9H13O4-", "tested": False, "why": "isotope_line"}
    record_ = chains([member(1, "a"), member(2, "b")], [untested])
    assert (
        series_out(
            record_,
            {"13C line of C9H13O4-": "x"},
            frozenset({"a", "b"}),
            frozenset({"a", "b"}),
            frozenset(),
        )
        == set()
    )


# --- the source: the fixed point and the partner overlay --------------------------------


ROUTES = {"fact": False, "two_routes": True, "routes": [], "exclusions": []}


def test_the_series_exclusion_anchors_read_the_pass_to_a_fixed_point():
    competitors = [
        {
            "ion": "C9H12NO8-",
            "sources": ["window"],
            "readings": [{"formula": "C9H12O5", "mechanism": "[M+NO3]-"}],
        }
    ]
    target = anchor(
        "bp-x",
        competitors=competitors,
        chains=chains([member(1, "bp-a"), member(2, "bp-b")], [TESTED]),
    )
    a = anchor("bp-a", formula="C11H18O4", ion="C11H18NO7-", route=ROUTES)
    b = anchor("bp-b", formula="C12H20O4", ion="C12H20NO7-", route=ROUTES)
    anchors = [target, a, b]
    held = {peak.batch_peak_id: members() for peak in anchors}
    records = {peak.batch_peak_id: record() for peak in anchors}
    summary = read_levels(anchors, held, records, ORBITRAP)
    assert records["bp-x"]["level"] == scale.LEVEL_4B
    assert summary["series_anchors"] == 2
    # Without the anchors' route tag the competitor stands.
    for peak in (a, b):
        peak.provenance["route_fact"]["two_routes"] = False
    records = {peak.batch_peak_id: record() for peak in anchors}
    read_levels(anchors, held, records, ORBITRAP)
    assert records["bp-x"]["level"] == scale.LEVEL_5A


def test_the_record_carries_the_level_beside_the_members_own():
    peak = anchor()
    records = {"bp-1": record()}
    read_levels([peak], {"bp-1": members()}, records, ORBITRAP)
    saved = records["bp-1"]
    assert saved["level"] == scale.LEVEL_4B
    assert saved["members"] == {"4b": 3}
    assert saved["members_level"] == "4b"
    assert saved["fact_kind"] == "" and saved["ion_only_why"] == ""
    assert "pair_facts" in saved and "split_facts" in saved


CLUSTER = Reading("C5H8O3", "[M+CH4N2O+H]+", committed=True)
COVALENT = Reading("C6H12N2O4", "[M+H]+")


def _cluster_pair() -> PairFacts:
    return PairFacts(
        neutral="C5H8O3",
        adduct="[M+CH4N2O+H]+",
        ion="C6H13N2O4+",
        polarity="positive",
        uronium=True,
        readings=(CLUSTER, COVALENT),
    )


def test_partner_facts_read_the_partner_the_route_record_and_y():
    cluster = _cluster_pair()
    partner = PairFacts(
        neutral="C5H8O3",
        adduct="[M+H]+",
        ion="C5H9O3+",
        polarity="positive",
        uronium=True,
        readings=(Reading("C5H8O3", "[M+H]+", committed=True),),
    )
    pairs = [cluster, partner]
    levels = [decide(pair) for pair in pairs]
    route = {"routes": [{"partner_adduct": "[M+H]+", "r": 0.95, "n_spectra": 40}]}
    facts = partner_facts(0, pairs, levels, {}, route, FINAL_RUN)
    assert facts.partner_level == scale.LEVEL_4B
    assert (facts.r, facts.spectra) == (0.95, 40)
    assert not facts.y_committed and not facts.y_covarying
    assert partner_facts(1, pairs, levels, {}, route, FINAL_RUN) is None


def test_a_y_on_another_adduct_that_co_varies_with_the_cluster_is_its_evidence():
    cluster = _cluster_pair()
    y = PairFacts(
        neutral="C6H12N2O4",
        adduct="[M+NH4]+",
        ion="C6H16N3O4+",
        polarity="positive",
        uronium=True,
    )
    pairs = [cluster, y]
    levels = [decide(pair) for pair in pairs]
    shared = {f"s-{k}": float(100 + 37 * (k % 7) + k) for k in range(40)}
    traces = {
        ("C5H8O3", "[M+CH4N2O+H]+"): shared,
        ("C6H12N2O4", "[M+NH4]+"): copy.deepcopy(shared),
    }
    # The run's other committed traces, each its own, set the common trend.
    for n in range(5):
        traces[(f"C{n + 7}H10O3", "[M+H]+")] = {
            f"s-{k}": float(500 + 13 * ((k * (n + 3)) % 11)) for k in range(40)
        }
    facts = partner_facts(0, pairs, levels, traces, None, FINAL_RUN)
    assert facts.y_covarying


# --- what the ledger and the export serve -------------------------------------------


def test_the_served_record_and_columns_stand_while_the_consensus_names_them():
    peak = anchor()
    records = {"bp-1": record()}
    read_levels([peak], {"bp-1": members()}, records, ORBITRAP)
    peak.provenance["identification_level"] = records["bp-1"]
    assert batch_level_record_of(peak)["level"] == scale.LEVEL_4B
    assert standing_batch_level_record(peak)["level"] == scale.LEVEL_4B
    columns = level_columns(standing_batch_level_record(peak))
    assert columns["level"] == scale.LEVEL_4B
    assert "pair_facts" not in columns["identification_level"]
    fields = batch_level_fields(peak)
    assert fields["batch_level"] == scale.LEVEL_4B
    assert fields["batch_fact_kind"] is None
    moved = copy.copy(peak)
    moved.consensus_formula = "C9H14O4"
    assert standing_batch_level_record(moved) is None


def test_a_samples_row_shows_the_batch_level_where_it_differs():
    peak = anchor()
    records = {"bp-1": record()}
    read_levels([peak], {"bp-1": members()}, records, ORBITRAP)
    peak.provenance["identification_level"] = records["bp-1"]
    row = {"role": "M0", "assigned_formula": "C10H16O4", "level": "5a"}
    shown = row_batch_level(row, peak)
    assert shown["level"] == scale.LEVEL_4B and shown["borrowed"] is True
    assert row_batch_level({**row, "level": "4b"}, peak) is None
    assert row_batch_level({**row, "assigned_formula": "C9H14O4"}, peak) is None


def test_the_outcome_names_the_counts():
    outcome = levels_outcome({"anchors_read": 2, "levels": {"4b": 2}}, "sb-1")
    assert outcome["message"].startswith(
        "Read the identification level of 2 batch peaks"
    )
    assert "2 at 4b" in outcome["message"]
