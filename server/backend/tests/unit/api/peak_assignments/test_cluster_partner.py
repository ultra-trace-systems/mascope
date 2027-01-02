"""The urea cluster-partner rule (MAS-1634): a cluster's split settled by its
``[M+H]+`` partner, condition by condition, and what the rule reads of a batch.

The pass that hands it the batch's facts is in ``test_batch_level.py``.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from mascope_backend.api.new.peak_assignments import level_scale as scale
from mascope_backend.api.new.peak_assignments.cluster_partner import (
    PartnerFacts,
    partner_facts,
    route_fact_text,
    with_partner,
)
from mascope_backend.api.new.peak_assignments.level_rules import (
    FINAL_RUN,
    Competitor,
    Options,
    PairFacts,
    Reading,
    decide,
)
from mascope_tools.composition.route_fact import common_trend_residuals


CLUSTER = Reading("C5H8O3", "[M+CH4N2O+H]+", committed=True)
COVALENT = Reading("C6H12N2O4", "[M+H]+")
SETTLES = PartnerFacts(partner_level="4b", r=0.95, spectra=40)


def cluster(**changes) -> PairFacts:
    """C5H8O3's urea cluster, open only against C6H12N2O4 protonated."""
    base = PairFacts(
        neutral="C5H8O3",
        adduct="[M+CH4N2O+H]+",
        ion="C6H13N2O4+",
        polarity="positive",
        uronium=True,
        readings=(CLUSTER, COVALENT),
        plausibility=0.8,
    )
    return replace(base, **changes)


def protonated(**changes) -> PairFacts:
    base = PairFacts(
        neutral="C5H8O3",
        adduct="[M+H]+",
        ion="C5H9O3+",
        polarity="positive",
        uronium=True,
        readings=(Reading("C5H8O3", "[M+H]+", committed=True),),
    )
    return replace(base, **changes)


def settled(facts: PairFacts, partner: PartnerFacts, options: Options = FINAL_RUN):
    level = decide(facts)
    assert level.level == scale.LEVEL_4C
    return with_partner(facts, level, partner, options)


# --- the rule -----------------------------------------------------------------------


def test_the_rule_pins_a_urea_cluster_open_only_against_x_plus_urea():
    level = settled(cluster(), SETTLES)
    assert level.level == scale.LEVEL_4B
    assert level.split.how.startswith("cluster partner")


@pytest.mark.parametrize(
    "partner",
    [
        replace(SETTLES, partner_level="4c"),
        replace(SETTLES, partner_level=None),
        replace(SETTLES, rests=True),
        replace(SETTLES, r=0.85),
        replace(SETTLES, r=None),
        replace(SETTLES, spectra=29),
        replace(SETTLES, y_committed=True),
        replace(SETTLES, y_covarying=True),
    ],
)
def test_the_rule_settles_nothing_without_each_condition(partner):
    assert settled(cluster(), partner).level == scale.LEVEL_4C


@pytest.mark.parametrize(
    "changes",
    [
        {"readings": (CLUSTER, COVALENT, Reading("C4H8N2O2", "[M+NH4]+"))},
        {"readings": (replace(CLUSTER, plausible=False), COVALENT)},
        {"missing_lines": ("13C",)},
    ],
)
def test_the_rule_settles_no_cluster_that_fails_a_test_of_its_own(changes):
    # A third neutral makes the ion, the cluster's own is not plausible, or a
    # line its files could show is not there.
    assert settled(cluster(**changes), SETTLES).level == scale.LEVEL_4C


def test_the_settling_pairs_route_fact_counts_once():
    facts = cluster(route="the [M+H]+ and the urea cluster co-vary")
    assert settled(facts, SETTLES).level == scale.LEVEL_4B


def test_a_route_through_another_partner_is_a_fact_of_the_settled_cluster():
    other = replace(SETTLES, route="the urea cluster and [M+Na]+ co-vary")
    assert settled(cluster(), other).level == scale.LEVEL_4A


def test_the_rule_is_off_where_the_option_is():
    off = Options(cluster_partner=False)
    assert settled(cluster(), SETTLES, off).level == scale.LEVEL_4C
    assert FINAL_RUN.cluster_partner


# --- what it reads of a batch --------------------------------------------------------

#: Forty spectra of ten more ions, each with a trace of its own.
SPECTRA = [f"s-{k}" for k in range(40)]
TREND = {
    (f"C{n + 7}H10O3", "[M+H]+"): {
        s: float(500 + 13 * ((k * (n + 3)) % 11)) for k, s in enumerate(SPECTRA)
    }
    for n in range(10)
}
ROUTE = {
    "fact": True,
    "routes": [
        {
            "adduct": "[M+CH4N2O+H]+",
            "partner_adduct": "[M+H]+",
            "r": 0.95,
            "n_spectra": 40,
            "bar": 0.7,
            "clears": True,
            "exclusions": [],
        }
    ],
}


def read(pairs, route=ROUTE, traces=TREND, anchors=(), index=0):
    return partner_facts(
        index,
        pairs,
        [decide(pair) for pair in pairs],
        common_trend_residuals(traces),
        route,
        anchors=frozenset(anchors),
    )


def test_partner_facts_read_the_partner_the_route_record_and_y():
    pairs = [cluster(), protonated()]
    facts = read(pairs)
    assert facts.partner_level == scale.LEVEL_4B
    assert (facts.r, facts.spectra) == (0.95, 40)
    assert not facts.rests and not facts.y_committed and not facts.y_covarying
    assert facts.route == ""
    assert read(pairs, index=1) is None


def test_a_common_trend_over_fewer_than_ten_ions_gives_no_r():
    nine = dict(list(TREND.items())[:9])
    assert read([cluster(), protonated()], traces=nine).r is None


def test_a_partner_whose_competitor_a_series_put_out_rests_on_an_anchoring_pair():
    rival = Competitor("C4H12O2S [M+H]+", ion="C4H13O2S+")
    pairs = [cluster(), protonated(competitors=(rival,))]
    for anchors, rests in (((0,), True), ((1,), True), ((2,), False), ((), False)):
        assert read(pairs, anchors=anchors).rests is rests, anchors
    # A rival its own lines put out asks no series.
    out = protonated(competitors=(replace(rival, excluded_by="a"),))
    assert not read([cluster(), out], anchors=(0, 1)).rests


def test_a_y_committed_protonated_is_its_evidence():
    y = protonated(neutral="C6H12N2O4", ion="C6H13N2O4+")
    assert read([cluster(), protonated(), y]).y_committed


def test_a_y_on_another_adduct_that_co_varies_with_the_cluster_is_its_evidence():
    y = protonated(neutral="C6H12N2O4", adduct="[M+NH4]+", ion="C6H16N3O4+")
    shared = {s: float(100 + 37 * (k % 7) + k) for k, s in enumerate(SPECTRA)}
    apart = {s: float(100 + 37 * (k % 5)) for k, s in enumerate(SPECTRA)}
    ours, other = ("C5H8O3", "[M+CH4N2O+H]+"), ("C6H12N2O4", "[M+NH4]+")
    pairs = [cluster(), protonated(), y]
    assert read(pairs, traces={**TREND, ours: shared, other: dict(shared)}).y_covarying
    assert not read(pairs, traces={**TREND, ours: shared, other: apart}).y_covarying


def test_the_route_fact_names_the_best_route_nothing_excludes():
    [with_mh] = ROUTE["routes"]
    sodium = {**with_mh, "partner_adduct": "[M+Na]+", "r": 0.8}
    shared = {**with_mh, "partner_adduct": "[M+NH4]+", "r": 0.99}
    shared["exclusions"] = [{"kind": "shared_ion"}]
    under = {**with_mh, "partner_adduct": "[M+K]+", "r": 0.98, "clears": False}
    record = {"fact": True, "routes": [sodium, shared, under, with_mh]}
    assert "[M+CH4N2O+H]+ and [M+H]+ at r 0.95" in route_fact_text(record)
    # The settled cluster's: its route through another partner alone.
    assert (
        "[M+CH4N2O+H]+ and [M+Na]+ at r 0.80"
        in read([cluster(), protonated()], route=record).route
    )
    assert route_fact_text({**record, "fact": False}) == ""
    assert route_fact_text(None) == ""
