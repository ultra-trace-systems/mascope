"""The web app's copies of the fixture specs are this package's.

The app's Figure renderer is checked against documents
:mod:`fixtures.figure_contract` writes: each fixture spec and what this
package's plotly renderer drew from it. A change to a spec, a chart kind or
the plotly renderer that leaves them behind would let the app pass against
what the package no longer draws, so this test makes them again and
compares. Write them again with
``uv run python libraries/viz/tests/fixtures/figure_contract.py``.
"""

import json
import math
from pathlib import Path
from typing import Any

import pytest
from fixtures import figure_contract


ROOT = Path(__file__).resolve().parents[3]
TARGET = ROOT / figure_contract.TARGET

AGAIN = (
    "write them again: uv run python libraries/viz/tests/fixtures/figure_contract.py"
)


@pytest.fixture(scope="module")
def made(tmp_path_factory) -> dict[str, str]:
    store = figure_contract.week_store(tmp_path_factory.mktemp("contract"))
    return figure_contract.documents(store)


def test_the_app_has_every_document(made):
    held = sorted(path.name for path in TARGET.glob("*.json"))
    assert held == sorted(made), AGAIN


def _same(held: Any, made: Any) -> bool:
    """Whether two documents say the same: equal, but for numbers a few
    units apart in their last place. A fixture's numbers are NumPy's sines
    and logarithms, which another platform's maths library can round the
    other way."""
    if isinstance(held, dict) and isinstance(made, dict):
        return held.keys() == made.keys() and all(_same(held[k], made[k]) for k in held)
    if isinstance(held, list) and isinstance(made, list):
        return len(held) == len(made) and all(map(_same, held, made))
    if isinstance(held, bool) or isinstance(made, bool):
        return type(held) is type(made) and held == made
    if isinstance(held, (int, float)) and isinstance(made, (int, float)):
        return math.isclose(held, made, rel_tol=1e-9, abs_tol=1e-12)
    return held == made


def test_each_copy_is_what_the_package_makes(made):
    stale = [
        name
        for name, text in made.items()
        if not _same(
            json.loads((TARGET / name).read_text(encoding="utf-8")), json.loads(text)
        )
    ]
    assert stale == [], AGAIN


def test_a_copy_tells_a_changed_number_from_a_rounding():
    document = {"values": [1.0, 0.1 + 0.2, "a"], "flag": True}
    assert _same(document, {"values": [1.0, 0.3, "a"], "flag": True})
    assert not _same(document, {"values": [1.0, 0.3001, "a"], "flag": True})
    assert not _same(document, {"values": [1.0, 0.3, "b"], "flag": True})
    assert not _same(document, {"values": [1.0, 0.3], "flag": True})
    assert not _same({"flag": True}, {"flag": 1})


def test_the_week_draws_what_the_contract_is_about(made):
    """The campaign's figures carry the marks the app must draw as the
    package does: the band, an event span, a run-change rule and the gap
    spans."""
    series = json.loads(made["campaign_species_series.json"])["spec"]
    panels = series["panels"]
    assert all("lo" in p["encodings"] and "hi" in p["encodings"] for p in panels)
    assert all([s["kind"] for s in p["options"]["spans"]] == ["event"] for p in panels)
    assert any(p["options"]["rules"] for p in panels)
    coverage = json.loads(made["campaign_coverage.json"])["spec"]
    spans = coverage["panels"][0]["options"]["spans"]
    assert spans and {s["kind"] for s in spans} == {"gap"}
