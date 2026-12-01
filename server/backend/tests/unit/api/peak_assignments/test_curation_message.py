"""The message a hand edit answers with."""

import pytest

from mascope_backend.api.new.peak_assignments.curation_message import (
    EditOutcome,
    edit_message,
)


@pytest.mark.parametrize(
    ("count", "says"),
    [
        (1, "1 isotope peak of 'C6H12O6', at m/z 100.0000, demoted"),
        (8, ", 106.0000, 107.0000, demoted"),
        (10, "10 isotope peaks of 'C6H12O6', at m/z 100.0000, "),
        (10, ", 107.0000 and 2 more, demoted to unassigned."),
    ],
)
def test_the_message_names_the_first_eight_peaks_demoted(count, says):
    """In m/z order, whatever order the rows were read in."""
    message = edit_message(
        EditOutcome(
            assigned="C7H16O5",
            previous_formula="C6H12O6",
            sample_peak_id="1",
            sample_name="a sample",
            demoted_mzs=tuple(100.0 + step for step in reversed(range(count))),
        )
    )
    assert says in message
