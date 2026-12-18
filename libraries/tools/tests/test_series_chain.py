"""A pair's CH2 and CF2 chains, their anchors and the series test (MAS-1705)."""

import pytest

from mascope_tools.composition.route_fact import counts_of
from mascope_tools.composition.series import ion_mz
from mascope_tools.composition.series_chain import (
    ANCHOR_TWO_ROUTES,
    UNIT_MASS,
    UNTESTED_ISOTOPE_LINE,
    UNTESTED_NO_ION,
    Pair,
    chains_of,
    committed_ions,
    series_test,
    spacing_ok,
    tolerance_ppm,
)
from mascope_tools.composition.utils import ion_counts, parse_ionization


NITRATE = "[M+NO3]-"
DEPROTONATION = "[M-H]-"
#: A run window of 1 ppm: a tolerance of 3 ppm, times sqrt(2).
TOL = tolerance_ppm(1.0)


def pair(formula, adduct=NITRATE, *, two_routes=False, ppm=0.0, pair_id=None):
    exact = ion_mz(counts_of(formula), adduct)
    return Pair(
        pair_id=pair_id or f"{formula} {adduct}",
        formula=formula,
        adduct=adduct,
        mz=exact * (1 + ppm * 1e-6),
        two_routes=two_routes,
    )


#: A CH2 chain of three committed pairs, the outer two seen through both
#: routes.
CHAIN = [
    pair("C10H16O4", two_routes=True),
    pair("C11H18O4"),
    pair("C12H20O4", two_routes=True),
]
MIDDLE = "C11H18O4 [M+NO3]-"
#: The middle pair's competitor: an ion no CH2 step of which is committed.
LONE = "C9H14N3O7-"


def _ion(p):
    """A pair's ion, as a record names one."""
    counts = ion_counts(counts_of(p.formula), parse_ionization(p.adduct))
    return "".join(f"{s}{n if n != 1 else ''}" for s, n in counts.items()) + "-"


def ions(pairs, *more):
    """The committed ions of ``pairs``, and ``more``."""
    return committed_ions([_ion(p) for p in pairs] + list(more))


class TestTheChain:
    def test_three_pairs_one_ch2_apart_are_one_chain_of_three(self):
        chains = chains_of(CHAIN, tol_ppm=TOL)

        middle = chains[MIDDLE]
        assert [chain.unit for chain in middle.chains] == ["CH2"]
        chain = middle.best
        assert [member.k for member in chain.members] == [-1, 1]
        assert chain.size == 3
        assert middle.size_of("CH2") == 3 and middle.size_of("CF2") == 1
        # The end pairs see the same chain from their own place.
        assert [m.k for m in chains["C10H16O4 [M+NO3]-"].best.members] == [1, 2]
        assert [m.k for m in chains["C12H20O4 [M+NO3]-"].best.members] == [-2, -1]

    def test_a_fourth_member_records_a_chain_of_four(self):
        chains = chains_of(CHAIN + [pair("C13H22O4")], tol_ppm=TOL)

        assert {one.size_of("CH2") for one in chains.values()} == {4}
        assert chains[MIDDLE].to_json()["ch2_size"] == 4

    def test_the_size_counts_a_chain_no_member_anchors(self):
        plain = [pair(f"C{n}H{2 * n - 4}O4") for n in range(10, 14)]

        chains = chains_of(plain, tol_ppm=TOL)

        assert {one.size_of("CH2") for one in chains.values()} == {4}
        assert not any(one.anchored for one in chains.values())

    def test_a_gap_ends_the_chain(self):
        chains = chains_of(
            [pair("C10H16O4"), pair("C11H18O4"), pair("C13H22O4")], tol_ppm=TOL
        )

        assert chains["C10H16O4 [M+NO3]-"].size_of("CH2") == 2
        assert "C13H22O4 [M+NO3]-" not in chains

    def test_a_chain_runs_on_one_adduct(self):
        chains = chains_of(
            [pair("C10H16O4"), pair("C11H18O4", DEPROTONATION)], tol_ppm=TOL
        )

        assert chains == {}

    def test_an_ion_only_channel_has_no_chain(self):
        chains = chains_of(
            [pair("C10H16O4", "[M]-."), pair("C11H18O4", "[M]-.")], tol_ppm=TOL
        )

        assert chains == {}

    def test_a_cf2_chain_is_read_beside_the_ch2_one(self):
        chains = chains_of(
            [pair("C8HF15O2"), pair("C9HF17O2"), pair("C10H3F17O2")], tol_ppm=TOL
        )

        both = chains["C9HF17O2 [M+NO3]-"]
        assert [chain.unit for chain in both.chains] == ["CH2", "CF2"]
        assert both.size_of("CF2") == 2 and both.size_of("CH2") == 2
        # A tie falls to CH2.
        assert both.best.unit == "CH2"


class TestTheAnchors:
    def test_two_routes_at_the_right_spacing_anchor(self):
        chain = chains_of(CHAIN, tol_ppm=TOL)[MIDDLE].best

        assert [member.k for member in chain.anchors] == [-1, 1]
        assert {member.anchor_by for member in chain.anchors} == {ANCHOR_TWO_ROUTES}
        assert chain.anchored

    def test_one_anchor_does_not_anchor_a_chain(self):
        one = [CHAIN[0], CHAIN[1], pair("C12H20O4")]

        chain = chains_of(one, tol_ppm=TOL)[MIDDLE].best

        assert [member.k for member in chain.anchors] == [-1]
        assert not chain.anchored

    def test_a_member_off_its_spacing_anchors_nothing(self):
        # 3 ppm x sqrt(2) of tolerance; 6 ppm off is outside it.
        off = [CHAIN[0], CHAIN[1], pair("C12H20O4", two_routes=True, ppm=6.0)]

        chain = chains_of(off, tol_ppm=TOL)[MIDDLE].best

        assert [m.spacing_ok for m in chain.members] == [True, False]
        assert not chain.anchored

    def test_with_no_window_no_spacing_is_known(self):
        chain = chains_of(CHAIN, tol_ppm=tolerance_ppm(None))[MIDDLE].best

        assert not any(member.spacing_ok for member in chain.members)
        assert not chain.anchored

    def test_a_member_with_no_mz_anchors_nothing(self):
        bare = [
            CHAIN[0],
            CHAIN[1],
            Pair("C12H20O4 [M+NO3]-", "C12H20O4", NITRATE, None, True),
        ]

        chain = chains_of(bare, tol_ppm=TOL)[MIDDLE].best

        assert [m.spacing_ok for m in chain.members] == [True, False]
        assert not chain.anchored

    def test_anchors_rank_a_unit_before_two_routes_off_its_spacing(self):
        # CH2: three members seen through two routes, all off their spacing.
        # CF2: two such members at their spacing, so two anchors. CH2 has
        # more members through two routes, so only the anchors rank CF2 first.
        pairs = [
            pair("C8HF15O2", two_routes=True),
            pair("C9HF17O2"),
            pair("C10HF19O2", two_routes=True),
            pair("C10H3F17O2", two_routes=True, ppm=20.0),
            pair("C11H5F17O2", two_routes=True, ppm=20.0),
            pair("C12H7F17O2", two_routes=True, ppm=20.0),
        ]

        both = chains_of(pairs, tol_ppm=TOL)["C9HF17O2 [M+NO3]-"]

        assert both.size_of("CH2") == 4 and both.size_of("CF2") == 3
        assert both.best.unit == "CF2"
        assert both.best.anchored

    def test_with_nothing_else_between_them_the_longer_chain_ranks_first(self):
        pairs = [
            pair("C8HF15O2"),
            pair("C9HF17O2"),
            pair("C10HF19O2"),
            pair("C10H3F17O2"),
        ]

        both = chains_of(pairs, tol_ppm=TOL)["C9HF17O2 [M+NO3]-"]

        assert both.size_of("CH2") == 2 and both.size_of("CF2") == 3
        assert both.best.unit == "CF2"

    def test_with_no_anchor_two_routes_at_any_spacing_ranks_a_unit_first(self):
        # CH2: two members, neither seen through two routes. CF2: one member,
        # seen through two routes but off its spacing. Neither anchors; the
        # contract ranks the routes before the length.
        pairs = [
            pair("C8HF15O2", two_routes=True, ppm=20.0),
            pair("C9HF17O2"),
            pair("C10H3F17O2"),
            pair("C11H5F17O2"),
        ]

        both = chains_of(pairs, tol_ppm=TOL)["C9HF17O2 [M+NO3]-"]

        assert both.size_of("CH2") == 3 and both.size_of("CF2") == 2
        assert both.best.unit == "CF2"

    def test_the_spacing_tolerance_is_three_sigma_times_root_two(self):
        mz = 300.0
        edge = 3.0 * 2**0.5 * 1e-6 * (mz + UNIT_MASS["CH2"])

        assert spacing_ok(mz, mz + UNIT_MASS["CH2"] + 0.99 * edge, 1, "CH2", TOL)
        assert not spacing_ok(mz, mz + UNIT_MASS["CH2"] + 1.01 * edge, 1, "CH2", TOL)

    def test_the_best_unit_is_the_one_with_the_most_anchors(self):
        pairs = [
            pair("C8HF15O2", two_routes=True),
            pair("C9HF17O2"),
            pair("C10HF19O2", two_routes=True),
            pair("C10H3F17O2"),
        ]

        both = chains_of(pairs, tol_ppm=TOL)["C9HF17O2 [M+NO3]-"]

        assert both.best.unit == "CF2"
        assert both.anchored
        assert both.to_json()["best_unit"] == "CF2"


class TestTheSeriesTest:
    def test_an_anchored_chain_excludes_a_competitor_committed_at_no_anchor(self):
        chains = chains_of(CHAIN, tol_ppm=TOL)

        test = series_test(LONE, chains[MIDDLE], ions(CHAIN))

        assert test.excluded
        assert (test.unit, test.anchors) == ("CH2", (-1, 1))
        assert test.to_json() == {
            "ion": LONE,
            "tested": True,
            "unit": "CH2",
            "anchors": [-1, 1],
            "excluded": True,
            "committed_at": {"CH2": []},
        }

    def test_a_competitor_whose_shift_is_committed_at_an_anchor_stays(self):
        chains = chains_of(CHAIN, tol_ppm=TOL)
        # LONE one CH2 up, committed on another adduct.
        committed = ions(CHAIN, "C10H16N3O7-")

        test = series_test(LONE, chains[MIDDLE], committed)

        assert not test.excluded
        assert test.committed_at == {"CH2": ((1, "C10H16N3O7-"),)}

    def test_a_shift_committed_off_the_anchors_still_excludes(self):
        # A fourth member at k = +2 is no anchor; LONE's shift there is
        # committed, and recorded, but the anchors' are not.
        four = CHAIN + [pair("C13H22O4")]
        chains = chains_of(four, tol_ppm=TOL)

        test = series_test(LONE, chains[MIDDLE], ions(four, "C11H18N3O7-"))

        assert test.excluded
        assert test.committed_at == {"CH2": ((2, "C11H18N3O7-"),)}

    def test_a_chain_with_one_anchor_excludes_nothing(self):
        one = [CHAIN[0], CHAIN[1], pair("C12H20O4")]
        chains = chains_of(one, tol_ppm=TOL)

        test = series_test(LONE, chains[MIDDLE], ions(one))

        assert not test.excluded
        assert test.anchors == (-1,)
        assert test.committed_at == {}

    def test_a_pair_with_no_chain_excludes_nothing(self):
        test = series_test(LONE, None, ions(CHAIN))

        assert not test.excluded and test.unit is None

    @pytest.mark.parametrize(
        ("ion", "isotope_line", "why"),
        [
            ("37Cl line of C6H4ClO-", True, UNTESTED_ISOTOPE_LINE),
            (LONE, True, UNTESTED_ISOTOPE_LINE),
            ("C9H14N3O7", False, UNTESTED_NO_ION),
        ],
    )
    def test_an_isotope_line_or_a_neutral_is_never_tested(self, ion, isotope_line, why):
        chains = chains_of(CHAIN, tol_ppm=TOL)

        test = series_test(ion, chains[MIDDLE], ions(CHAIN), isotope_line=isotope_line)

        assert test.to_json() == {"ion": ion, "tested": False, "why": why}
