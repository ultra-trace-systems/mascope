"""No abundance error where an ion's most abundant isotopologue has no peak.

``calculate_match_stats`` reads every isotopologue's height against the ion's
most abundant one. For a dibromide that is the M+2: where it found no peak
there is nothing to read against, the library writes 0 for the ratio, and the
M0 and the M+4 read an abundance error of exactly -1, which the gate then
turns away (fit 0). The library's value stays; the two routes the inspector
card measures through serve no abundance error for such an ion (MAS-1502).

The frames here go through the chain the routes read: the library's
``calculate_match_stats``, the gate (``apply_match_params``) and
``score_ions_by_fit``.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import numpy as np
import pandas as pd
import pytest

from mascope_backend.api.new.match.params.lib import apply_match_params
from mascope_backend.api.new.peak_assignments.alternatives_scoring import (
    placements,
    score_row_alternatives,
)
from mascope_backend.api.new.peak_assignments.derived_evidence import (
    isotopologue_rows,
)
from mascope_backend.api.new.peak_assignments.engine import score_ions_by_fit
from mascope_backend.api.new.peak_assignments.rival_set import m0_by_ion
from mascope_backend.api.new.peak_assignments.seeded_scoring import (
    ions_without_main_peak,
    main_isotope_paired,
)
from mascope_match.compute.isotopes import calculate_match_stats
from mascope_match.params import OrbiMatchParams


#: A dibromide's three lines: label, m/z, predicted share, measured height. The
#: M0's height is 9 % over its prediction against the M+2's, the M+4's 2 % under.
DIBROMIDE = [
    ("M0", 172.8441, 0.257, 0.514 * 1.09e6),
    ("M+2", 174.8421, 0.500, 1.0e6),
    ("M+4", 176.8400, 0.243, 0.486 * 0.98e6),
]
FORMULA = "CH2Br2"


def _scored(missing=(), ion="ion-1"):
    """One dibromide ion matched, gated and fit-scored, with no peak for the
    lines named in ``missing``."""
    rows = []
    for index, (label, mz, share, height) in enumerate(DIBROMIDE):
        found = label not in missing
        rows.append(
            {
                "target_ion_id": ion,
                "target_ion_formula": "CH2Br2Cl-",
                "target_isotope_formula": label,
                "mz": mz,
                "relative_abundance": share,
                "sample_peak_id": f"p{index}" if found else "",
                "sample_peak_mz": mz * (1 + 0.8e-6) if found else mz,
                "sample_peak_intensity": height if found else 0.0,
                "instrument": "orbi-a",
                "instrument_type": "orbi",
                "filter_params": None,
            }
        )
    matched = calculate_match_stats(pd.DataFrame(rows))
    return score_ions_by_fit(apply_match_params(matched, OrbiMatchParams()))


def _by_label(entries):
    return {entry["isotope_label"]: entry for entry in entries}


class TestMainIsotopePaired:
    def test_is_false_where_the_tallest_line_found_no_peak(self):
        scored = _scored(missing=("M+2",))
        # The library's own reading, which stays as it is.
        paired = scored[scored["sample_peak_id"] != ""]
        assert paired["match_abundance_error"].tolist() == [-1.0, -1.0]
        assert main_isotope_paired(scored) is False

    def test_is_true_where_it_found_one(self):
        assert main_isotope_paired(_scored()) is True

    def test_is_true_where_only_a_lesser_line_found_none(self):
        # The M+4 missing leaves the M0 read against the M+2: a measurement.
        assert main_isotope_paired(_scored(missing=("M+4",))) is True

    def test_picks_the_first_of_two_equally_tall_lines(self):
        # ``_main_isotope_rows``' tie rule: the first in the frame's order.
        frame = pd.DataFrame(
            {
                "relative_abundance": [0.5, 0.5],
                "sample_peak_id": ["", "p1"],
            }
        )
        assert main_isotope_paired(frame) is False
        assert main_isotope_paired(frame.iloc[::-1]) is True

    @pytest.mark.parametrize("missing", [None, np.nan, ""])
    def test_reads_each_way_of_writing_no_peak(self, missing):
        frame = pd.DataFrame(
            {"relative_abundance": [0.2, 0.8], "sample_peak_id": ["p0", missing]}
        )
        assert main_isotope_paired(frame) is False

    def test_says_nothing_without_abundances_to_pick_by(self):
        assert main_isotope_paired(pd.DataFrame()) is True
        frame = pd.DataFrame({"relative_abundance": [np.nan], "sample_peak_id": [""]})
        assert main_isotope_paired(frame) is True

    def test_names_the_ions_of_a_frame_without_their_tallest_line(self):
        frame = pd.concat(
            [_scored(missing=("M+2",), ion="ion-1"), _scored(ion="ion-2")],
            ignore_index=True,
        )
        assert ions_without_main_peak(frame) == frozenset({"ion-1"})
        assert ions_without_main_peak(pd.DataFrame()) == frozenset()


class TestIsotopologueRows:
    def test_serve_no_abundance_error_where_the_tallest_line_found_no_peak(self):
        scored = _scored(missing=("M+2",))
        entries = _by_label(isotopologue_rows(scored))

        for label, peak in (("M0", "p0"), ("M+4", "p2")):
            assert entries[label]["sample_peak_id"] == peak
            assert entries[label]["mz_error_ppm"] == pytest.approx(0.8, abs=1e-6)
            assert entries[label]["abundance_error"] is None
        assert entries["M+2"]["sample_peak_id"] is None
        assert entries["M+2"]["relative_abundance"] == pytest.approx(1.0)
        assert entries["M0"]["relative_abundance"] == pytest.approx(0.514)

    def test_keep_the_measured_errors_where_it_found_one(self):
        entries = _by_label(isotopologue_rows(_scored()))

        assert entries["M0"]["abundance_error"] == pytest.approx(0.09)
        assert entries["M+2"]["abundance_error"] == pytest.approx(0.0)
        assert entries["M+4"]["abundance_error"] == pytest.approx(-0.02)


class TestPlacements:
    MECHANISM = SimpleNamespace(
        ionization_mechanism_id="mCl", ionization_mechanism="[M+Cl]-"
    )

    def _placed(self, scored):
        fit = float(scored["match_score"].iloc[0])
        return placements(
            FORMULA,
            [self.MECHANISM],
            ion_by_seed={(FORMULA, "mCl"): "ion-1"},
            fit_by_ion={"ion-1": fit},
            m0_by_ion=m0_by_ion(scored),
            sample_peak_id="p0",
            unanchored=ions_without_main_peak(scored),
        )

    def test_keep_the_entry_at_its_fit_of_0_with_no_abundance_error(self):
        generated, candidates = self._placed(_scored(missing=("M+2",)))

        assert generated is True
        [entry] = candidates
        assert entry["fit_score"] == 0.0
        assert entry["evidence"] == 0.0
        assert entry["mz_error_ppm"] == pytest.approx(0.8, abs=1e-6)
        assert entry["abundance_error"] is None

    def test_keep_the_measured_error_where_the_tallest_line_found_a_peak(self):
        _, [entry] = self._placed(_scored())

        assert entry["fit_score"] > 0
        assert entry["abundance_error"] == pytest.approx(0.09)


class TestAlternativeScoresRoute:
    """``.../alternative-scores`` end to end, with the seeded chain handing back
    the dibromide frame and every other edge faked."""

    async def _route(self, scored):
        mechanism = TestPlacements.MECHANISM
        assignment = SimpleNamespace(
            peak_assignment_id="pa-1",
            peak_assignment_run_id="run-1",
            sample_item_id="si-1",
            sample_peak_id="p0",
            assigned_formula="CHBr3",
            alternatives=[{"assigned_formula": FORMULA}],
            provenance=None,
            source="untargeted",
        )
        session = AsyncMock()
        session.get = AsyncMock(
            side_effect=lambda model, _key: (
                assignment if model.__name__ == "PeakAssignment" else None
            )
        )
        context = AsyncMock()
        context.__aenter__ = AsyncMock(return_value=session)
        fit = float(scored["match_score"].iloc[0])
        mod = "mascope_backend.api.new.peak_assignments.alternatives_scoring"
        with (
            patch(f"{mod}.async_session", return_value=context),
            patch(f"{mod}.fetch_sample", AsyncMock(return_value=SimpleNamespace())),
            patch(
                f"{mod}.recorded_searched_mechanisms",
                AsyncMock(return_value=[mechanism]),
            ),
            patch(f"{mod}.default_match_params", AsyncMock(return_value=None)),
            patch(f"{mod}.recorded_model", AsyncMock(return_value=None)),
            patch(
                f"{mod}.score_seeds",
                AsyncMock(
                    return_value=(
                        {(FORMULA, "mCl"): "ion-1"},
                        {"ion-1": fit},
                        {},
                        scored,
                    )
                ),
            ),
        ):
            result = await score_row_alternatives("si-1", "pa-1")
        [entry] = result["data"]
        return entry

    @pytest.mark.asyncio
    async def test_serves_no_abundance_error_where_the_tallest_line_found_no_peak(
        self,
    ):
        entry = await self._route(_scored(missing=("M+2",)))

        assert entry["fit_score"] == 0.0
        assert entry["mz_error_ppm"] == pytest.approx(0.8, abs=1e-6)
        assert entry["abundance_error"] is None

    @pytest.mark.asyncio
    async def test_serves_the_measured_error_where_it_found_one(self):
        entry = await self._route(_scored())

        assert entry["abundance_error"] == pytest.approx(0.09)
