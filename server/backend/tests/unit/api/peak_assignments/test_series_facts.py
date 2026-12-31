"""A batch peak's CH2 and CF2 chains and the series test of its competitors,
recorded on its window record (MAS-1705, ``series_facts``).

The rule is ``mascope_tools.composition.series_chain``'s, tested on its own in
``libraries/tools/tests/test_series_chain.py``; what is proven here is what a
batch reads it over: its committed pairs per ionization mode, each on its
mechanism's channel at its pooled m/z, anchored by its standing route fact's
"two routes", and the competitors its window record lists.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from mascope_backend.api.new.peak_assignments.batch_stage_records import (
    ROUTE_FACT_KEY,
    STALE_KEY,
)
from mascope_backend.api.new.peak_assignments.batch_window import peak_records
from mascope_backend.api.new.peak_assignments.level_competitors import (
    SOURCE_ISOTOPE_LINE,
    SOURCE_WINDOW,
)
from mascope_backend.api.new.peak_assignments.series_facts import (
    SERIES_CHAINS,
    batch_series_records,
    peak_series_record,
    series_summary,
)
from mascope_tools.composition.ms2.subformula import ion_mz
from mascope_tools.composition.route_fact import counts_of
from mascope_tools.composition.utils import ion_counts, parse_ionization


NOTATIONS = {"m-no3": "[M+NO3]-", "m-h": "[M-H]-"}
#: A run window of 1 ppm: 3 ppm of spacing tolerance, times sqrt(2).
BATCH = {"run_window": {"mu_ppm": 0.0, "sigma_ppm": 1.0}, "windows": {}}
#: The middle pair's competitor: an ion no CH2 step of which is committed.
LONE = "C9H14N3O7-"


def ion_of(formula: str, channel: str) -> str:
    counts = ion_counts(counts_of(formula), parse_ionization(channel))
    return "".join(f"{s}{n if n != 1 else ''}" for s, n in counts.items()) + "-"


def anchor(
    formula: str,
    *,
    mechanism: str = "m-no3",
    mode: str = "neg",
    two_routes: bool = False,
    route_fact: dict | None = None,
) -> SimpleNamespace:
    """A batch peak reading ``formula``, its route fact read for it."""
    provenance = {}
    if two_routes or route_fact is not None:
        provenance[ROUTE_FACT_KEY] = route_fact or {
            "formula": formula,
            "ionization_mechanism_id": mechanism,
            "two_routes": two_routes,
        }
    return SimpleNamespace(
        batch_peak_id=formula,
        consensus_ion_formula=ion_of(formula, NOTATIONS[mechanism]),
        consensus_formula=formula,
        consensus_role=None,
        isotopologue_of=None,
        ionization_mode_id=mode,
        ionization_mechanism_id=mechanism,
        provenance=provenance,
    )


def member_mz(*anchors, ppm: float = 0.0) -> dict:
    return {
        a.batch_peak_id: {"s1": ion_mz(a.consensus_ion_formula) * (1 + ppm * 1e-6)}
        for a in anchors
    }


#: A CH2 chain of three committed pairs, the outer two seen through both
#: routes in 2 files.
def chain_of_three(**middle) -> list:
    return [
        anchor("C10H16O4", two_routes=True),
        anchor("C11H18O4", **middle),
        anchor("C12H20O4", two_routes=True),
    ]


def competitors(*ions: str, isotope_line: str | None = None) -> dict:
    listed = [{"ion": ion, "sources": [SOURCE_WINDOW]} for ion in ions]
    if isotope_line:
        listed.append({"ion": isotope_line, "sources": [SOURCE_ISOTOPE_LINE]})
    return {"competitors": listed, "competitors_total": len(listed)}


def series(anchors, extra_mz=None, comps=None, sigma=1.0) -> dict:
    """Each peak's series record as the window step writes it, its
    competitors record ``comps`` (peak id -> the record) where given."""
    with patch(
        "mascope_backend.api.new.peak_assignments.batch_window.batch_peak_competitors",
        side_effect=lambda peaks, *_: {
            peak["batch_peak_id"]: (comps or {})[peak["batch_peak_id"]]
            for peak in peaks
            if peak["batch_peak_id"] in (comps or {})
        },
    ):
        records = peak_records(
            anchors,
            {**member_mz(*anchors), **(extra_mz or {})},
            {
                a.ionization_mode_id: {
                    **BATCH,
                    "run_window": {"mu_ppm": 0.0, "sigma_ppm": sigma},
                }
                for a in anchors
            },
            "run",
            spaces={a.ionization_mode_id: {} for a in anchors} if comps else None,
            channels=NOTATIONS,
        )
    return {peak_id: record[SERIES_CHAINS] for peak_id, record in records.items()}


class TestTheChain:
    def test_the_window_step_records_each_peaks_chain(self):
        found = series(chain_of_three())

        middle = found["C11H18O4"]
        assert middle["best_unit"] == "CH2" and middle["anchored"]
        assert (middle["ch2_size"], middle["cf2_size"]) == (3, 1)
        [chain] = middle["chains"]
        assert chain["anchors"] == [-1, 1]
        assert [(m["k"], m["pair_id"], m["anchor_by"]) for m in chain["members"]] == [
            (-1, "C10H16O4", "two_routes"),
            (1, "C12H20O4", "two_routes"),
        ]
        assert middle["tolerance_ppm"] == 3.0
        # No competitors were recorded: the mode has no level space.
        assert middle["competitors_recorded"] is False
        assert middle["competitors"] == []

    def test_a_fourth_member_records_a_chain_size_of_four(self):
        found = series(chain_of_three() + [anchor("C13H22O4")])

        assert {record["ch2_size"] for record in found.values()} == {4}

    def test_a_peak_with_no_neighbour_records_no_chain(self):
        found = series([anchor("C10H16O4"), anchor("C20H30O9")])

        assert found["C20H30O9"] == {
            "best_unit": None,
            "anchored": False,
            "ch2_size": 1,
            "cf2_size": 1,
            "chains": [],
            "tolerance_ppm": 3.0,
            "competitors_recorded": False,
            "competitors": [],
            "competitors_excluded": 0,
            "competitors_untested": 0,
        }

    def test_a_chain_runs_on_the_peaks_own_channel(self):
        found = series(
            [
                anchor("C10H16O4"),
                anchor("C11H18O4", mechanism="m-h"),
                anchor("C12H20O4"),
            ]
        )

        assert all(record["chains"] == [] for record in found.values())

    def test_a_chain_runs_in_the_peaks_own_ionization_mode(self):
        found = series(
            [anchor("C10H16O4"), anchor("C11H18O4", mode="other"), anchor("C12H20O4")]
        )

        assert all(record["chains"] == [] for record in found.values())

    def test_the_spacing_reads_each_peaks_pooled_mz(self):
        pairs = chain_of_three()
        # 6 ppm off: outside 3 ppm x sqrt(2) on a 1 ppm window, inside on 3.
        off = member_mz(pairs[2], ppm=6.0)

        narrow = series(pairs, off)["C11H18O4"]
        wide = series(pairs, off, sigma=3.0)["C11H18O4"]

        assert [m["spacing_ok"] for m in narrow["chains"][0]["members"]] == [
            True,
            False,
        ]
        assert not narrow["anchored"]
        assert wide["anchored"]

    def test_with_no_run_window_no_member_anchors(self):
        found = batch_series_records(
            chain_of_three(),
            {a.batch_peak_id: {"pooled_mz": 1.0} for a in chain_of_three()},
            NOTATIONS,
            None,
        )

        assert found["C11H18O4"]["tolerance_ppm"] is None
        assert not found["C11H18O4"]["anchored"]


class TestTheAnchors:
    def test_two_routes_is_read_off_the_standing_route_fact(self):
        moved = {
            "formula": "C12H20O4",
            "ionization_mechanism_id": "m-h",
            "two_routes": True,
        }
        stale = {
            "formula": "C12H20O4",
            "ionization_mechanism_id": "m-no3",
            "two_routes": True,
            STALE_KEY: True,
        }

        for record in (moved, stale):
            pairs = chain_of_three()
            pairs[2] = anchor("C12H20O4", route_fact=record)
            middle = series(pairs)["C11H18O4"]

            [chain] = middle["chains"]
            assert [m["two_routes"] for m in chain["members"]] == [True, False]
            assert not middle["anchored"]


class TestTheSeriesTest:
    def test_an_anchored_chain_excludes_a_competitor_committed_at_no_anchor(self):
        found = series(chain_of_three(), comps={"C11H18O4": competitors(LONE)})

        middle = found["C11H18O4"]
        assert middle["competitors"] == [
            {
                "ion": LONE,
                "tested": True,
                "unit": "CH2",
                "anchors": [-1, 1],
                "excluded": True,
                "committed_at": {"CH2": []},
            }
        ]
        assert middle["competitors_excluded"] == 1

    def test_a_competitor_whose_shift_is_committed_stays(self):
        # LONE one CH2 up, committed on the deprotonated channel.
        pairs = chain_of_three() + [anchor("C10H17N3O7", mechanism="m-h")]
        assert pairs[-1].consensus_ion_formula == "C10H16N3O7-"

        found = series(pairs, comps={"C11H18O4": competitors(LONE)})

        [test] = found["C11H18O4"]["competitors"]
        assert not test["excluded"]
        assert test["committed_at"] == {"CH2": [{"k": 1, "ion": "C10H16N3O7-"}]}

    def test_a_committed_ion_of_another_mode_keeps_nothing(self):
        pairs = chain_of_three() + [anchor("C10H17N3O7", mechanism="m-h", mode="other")]

        found = series(pairs, comps={"C11H18O4": competitors(LONE)})

        assert found["C11H18O4"]["competitors"][0]["excluded"]

    def test_an_isotope_line_peak_is_no_committed_ion(self):
        # LONE one CH2 up, as a peak another peak's line owns: it reads no
        # formula, so it commits no ion, and LONE is excluded all the same.
        line = anchor("C10H17N3O7", mechanism="m-h")
        line.consensus_role = "isotopologue"

        found = series(chain_of_three() + [line], comps={"C11H18O4": competitors(LONE)})

        assert "C10H17N3O7" not in found
        assert found["C11H18O4"]["competitors"][0]["excluded"]

    def test_a_chain_with_one_anchor_excludes_nothing(self):
        pairs = chain_of_three()
        pairs[0] = anchor("C10H16O4")

        found = series(pairs, comps={"C11H18O4": competitors(LONE)})

        middle = found["C11H18O4"]
        assert middle["chains"][0]["anchors"] == [1]
        assert middle["competitors"] == [] and middle["competitors_excluded"] == 0

    def test_an_isotope_line_is_never_tested(self):
        line = "37Cl line of C6H4ClO-"

        found = series(
            chain_of_three(),
            comps={"C11H18O4": competitors(LONE, isotope_line=line)},
        )

        middle = found["C11H18O4"]
        assert middle["competitors"][1] == {
            "ion": line,
            "tested": False,
            "why": "isotope_line",
        }
        assert (middle["competitors_excluded"], middle["competitors_untested"]) == (
            1,
            1,
        )


def test_the_steps_counts():
    # A chain of four, a chain of three below the hold, a peak alone.
    three = [anchor(f"C{n}H{2 * n - 4}O3", mechanism="m-h") for n in (5, 6, 7)]
    records = series(
        chain_of_three() + [anchor("C13H22O4"), anchor("C20H30O9")] + three
    )
    records["C11H18O4"] = peak_series_record(None, None, {}, 3.0) | {
        "competitors_excluded": 2
    }

    summary = series_summary(list(records.values()) + [None])

    assert summary["peaks_read"] == 8
    assert summary["peaks_in_a_chain"] == 6
    assert summary["peaks_anchored"] == 1
    assert summary["peaks_ch2_at_hold"] == 3
    assert summary["competitors_excluded"] == 2
    assert summary["thresholds"] == {
        "min_anchors": 2,
        "tolerance_sigmas": 3.0,
        "name_hold_min_members": 4,
    }


@pytest.mark.asyncio
async def test_the_channels_are_read_where_no_mode_has_a_level_space():
    from mascope_backend.api.new.peak_assignments import batch_window

    pairs = chain_of_three()
    for one in pairs:
        one.mz = 300.0
    with (
        patch.object(
            batch_window, "sample_records_of", AsyncMock(return_value=(None, None))
        ),
        patch.object(
            batch_window, "channels_of", AsyncMock(return_value=NOTATIONS)
        ) as channels_of,
        patch.object(batch_window, "member_competitors", AsyncMock()) as joins,
    ):
        _, spaces, _, _, channels = await batch_window._batch_inputs(
            {"s1": "neg"}, pairs, []
        )

    assert not spaces and not joins.called
    assert channels == NOTATIONS
    channels_of.assert_awaited_once_with({"m-no3"})
