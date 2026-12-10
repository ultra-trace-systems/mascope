"""The search hands over every candidate it scored for a reading's peak.

A committed reading's rival set is measured over all of them, whatever the
search's own ranking made of them (``finder.SCORED_RIVALS``,
``ReadingRivals.scored``; MAS-1396). How many the search could not separate
from the reading is still its own count, and chooses none of them.
"""

import pandas as pd
from test_list_reading_rivals import (
    HEURISTICS,
    LINE_MZ,
    MZ,
    RESOLVED,
    TAKEN_MZ,
    UNRESOLVED,
    _box,
    _peak,
)

from mascope_tools.composition import utils
from mascope_tools.composition.finder import (
    SCORED_RIVALS,
    ListReading,
    assign_compositions,
    rivals_of_readings,
)
from mascope_tools.composition.rivals import committed_rivals, scored_rivals


def _formulas(rivals) -> set[str]:
    return {rival["formula"] for rival in rivals}


class TestAListReading:
    def _measure(self, scoring):
        (found,) = rivals_of_readings(
            _peak(),
            _box(),
            [ListReading(MZ, "C11H16O5", "[M+H]+", 0.0)],
            HEURISTICS,
            scoring,
        )
        return found

    def test_it_hands_over_every_formula_scored_beside_it(self):
        found = self._measure(RESOLVED)
        # Every candidate of the window for another ion, each once, though
        # the resolved peak separates them all from the reading.
        assert found.density == 1 and found.rivals == ()
        assert len(_formulas(found.scored)) == len(found.scored) == found.candidates
        assert len(found.scored) == 11
        assert {
            "C12H12N4O",
            "C9H14N3O4",
            "C6H18N3O4S",
            "C15H16S",
            "C14H14NO2",
        } <= _formulas(found.scored)
        assert all(
            {"formula", "ion", "ionization_mechanism"} == set(rival)
            for rival in found.scored
        )

    def test_those_it_could_not_separate_are_among_them(self):
        found = self._measure(UNRESOLVED)
        assert found.rivals
        assert _formulas(found.rivals) < _formulas(found.scored)
        assert _formulas(found.fit_tied) <= _formulas(found.scored)


class TestACommittedReading:
    def test_it_names_every_formula_its_peak_scored(self):
        matches, _ = assign_compositions(
            _peak(snr=50.0), _box(), HEURISTICS, scoring=UNRESOLVED
        )
        (row,) = [row for _, row in matches.iterrows()]
        scored = row[SCORED_RIVALS]
        assert len(scored) > row["candidate_density"] - 1
        assert row["formula"] not in _formulas(scored)
        # Another split of the committed ion is the same hypothesis, no rival.
        ion = utils.ion_identity(row["ion"])
        assert all(utils.ion_identity(r["ion"]) != ion for r in scored)

    def test_a_rival_that_took_a_list_peak_hands_over_its_own(self):
        peaks = pd.DataFrame(
            {
                "mz": [TAKEN_MZ, LINE_MZ],
                "intensity": [1e5, 1.4e4],
                "signal_to_noise": [1000.0, 140.0],
            }
        )
        matches, _ = assign_compositions(
            peaks,
            _box(),
            HEURISTICS,
            targets=[TAKEN_MZ],
            scoring=RESOLVED,
            known={TAKEN_MZ: ListReading(TAKEN_MZ, "C11H16O5", "[M+H]+", 5.8)},
            known_prior=2.0,
            closed_shell_rivals=True,
        )
        rows = {round(float(row["mz"]), 4): row for _, row in matches.iterrows()}
        taken = rows[round(TAKEN_MZ, 4)]
        assert taken["formula"] == "C12H12N4O"
        # The list's own reading is among what its peak scored.
        assert "C11H16O5" in _formulas(taken[SCORED_RIVALS])
        # An isotope line was never searched, and hands over nothing.
        assert not isinstance(rows[round(LINE_MZ, 4)][SCORED_RIVALS], list)


class TestWhatIsHandedOver:
    """``rivals.scored_rivals`` and ``committed_rivals`` on a stated peak."""

    CANDIDATES = [
        # The committed reading, and its formula through another channel.
        {"formula": "C5H10O2", "ion": "C5H11O2+", "isotopic_pattern_score": 0.9},
        {"formula": "C5H10O2", "ion": "C5H10O2Na+", "isotopic_pattern_score": 0.2},
        # The committed ion split another way: the same hypothesis.
        {"formula": "C4H8O2", "ion": "C5H11O2+", "isotopic_pattern_score": 0.89},
        # Two rivals, one far under the reading; the near one read twice.
        {"formula": "C6H14O", "ion": "C6H15O+", "isotopic_pattern_score": 0.1},
        {
            "formula": "C4H6O3",
            "ion": "C4H6O3Na+",
            "ionization_mechanism": "[M+Na]+",
            "isotopic_pattern_score": 0.5,
        },
        {
            "formula": "C4H6O3",
            "ion": "C4H7O3+",
            "ionization_mechanism": "[M+H]+",
            "isotopic_pattern_score": 0.85,
        },
    ]

    def test_every_other_ion_once_by_its_best_reading(self):
        handed = scored_rivals(self.CANDIDATES, "C5H10O2", "C5H11O2+")
        assert handed == (
            {"formula": "C6H14O", "ion": "C6H15O+", "ionization_mechanism": None},
            {
                "formula": "C4H6O3",
                "ion": "C4H7O3+",
                "ionization_mechanism": "[M+H]+",
            },
        )

    def test_the_committed_formula_through_another_channel_is_no_rival(self):
        handed = scored_rivals(self.CANDIDATES[1:], "C5H10O2", "C5H11O2+")
        assert "C5H10O2" not in _formulas(handed)

    def test_the_count_leaves_out_one_the_hand_over_holds(self):
        held = committed_rivals(
            self.CANDIDATES, {"formula": "C5H10O2", "ion": "C5H11O2+"}
        )
        # The reading, its ion's other split and C4H6O3 tie; C6H14O does not.
        assert held["candidate_density"] == 3
        assert _formulas(held[SCORED_RIVALS]) == {"C4H6O3", "C6H14O"}
