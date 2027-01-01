"""A composition search ends when its caller asks it to, wherever it is.

Only the rows a search keeps are bounded, not the work it does, so a caller
whose client has gone needs the search to end. These pin that it does in each
of its long parts - the walk and the reading of the rows at the monoisotopic
line and at the others - and that asking changes no answer.
"""

import pytest

from mascope_tools.composition.exceptions import CompositionSearchStopped
from mascope_tools.composition.finder import find_compositions
from mascope_tools.composition.grid import build_neutral_grid
from mascope_tools.composition.models import CompositionSearchConfig


TARGET = 301.1

CONFIG = CompositionSearchConfig(
    ionizations="[M+H]+,[M+Na]+",
    element_count_ranges="C0-25 H0-50 O0-12 N0-4",
    mass_range_ppm=10.0,
)


@pytest.fixture(scope="module")
def grid():
    """A grid built beforehand, so a search over it reads rows and walks nothing."""
    return build_neutral_grid(CONFIG, 0.0, 320.0)


class StopAt:
    """Asks to stop at its n-th question, and counts them."""

    def __init__(self, n: int | None = None):
        self.n = n
        self.asked = 0

    def __call__(self) -> bool:
        self.asked += 1
        return self.asked == self.n


@pytest.mark.parametrize("floor", [None, 0.01])
def test_a_search_asked_about_stopping_answers_as_one_that_was_not(floor):
    asked = StopAt()
    plain = find_compositions(TARGET, CONFIG, isotopologue_floor=floor)
    assert plain
    assert plain == find_compositions(
        TARGET, CONFIG, isotopologue_floor=floor, should_stop=asked
    )
    assert asked.asked


def test_a_search_ends_in_its_walk_when_stopped():
    whole = StopAt()
    find_compositions(TARGET, CONFIG, should_stop=whole)
    stop = StopAt(10)
    with pytest.raises(CompositionSearchStopped):
        find_compositions(TARGET, CONFIG, should_stop=stop)
    # Not one node more, of the many the whole search asks at.
    assert stop.asked == 10
    assert whole.asked > 100


def test_reading_the_monoisotopic_rows_stops(grid):
    stop = StopAt(2)
    with pytest.raises(CompositionSearchStopped):
        find_compositions(TARGET, CONFIG, grid=grid, should_stop=stop)
    assert stop.asked == 2


def test_reading_the_rows_at_another_line_stops(grid):
    one = CompositionSearchConfig(
        ionizations="[M+H]+",
        element_count_ranges=CONFIG.element_count_ranges,
        mass_range_ppm=CONFIG.mass_range_ppm,
    )
    monoisotopic = StopAt()
    find_compositions(TARGET, one, grid=grid, should_stop=monoisotopic)
    stop = StopAt(monoisotopic.asked + 2)
    with pytest.raises(CompositionSearchStopped):
        find_compositions(
            TARGET, one, grid=grid, isotopologue_floor=0.01, should_stop=stop
        )
    assert stop.asked == monoisotopic.asked + 2
