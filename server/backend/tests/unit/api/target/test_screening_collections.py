"""Unit tests for Screening collections, whose matches are alarms.

A Screening collection lists compounds that should not be present, so its
match at the possible category or above is an alarm. A Targets collection lists
compounds of interest, whose presence may be expected: its match is a finding
and never an alarm. Both can sit on one server and on one batch, so a sample's
chip must show the alarm when there is one, and carry the alarm mark only on
the compound that raised it.
"""

import pandas as pd
import pytest
from sqlalchemy.dialects import postgresql

from mascope_backend.api.controllers.match.lib.match_aggregate import (
    aggregate_match_samples,
    set_alarm_mode,
)
from mascope_backend.api.controllers.match.lib.match_util import deduplicate_match_df
from mascope_backend.api.controllers.samples.samples_controller import (
    _alarming_subquery,
)
from mascope_backend.api.models.sample.batches.config import sample_batch_config
from mascope_backend.api.models.target.collections.config import (
    target_collection_config,
)
from mascope_backend.api.models.target.collections.target_collection_pydantic_model import (
    TargetCollectionBase,
)


def test_screening_is_a_collection_type_and_the_only_alarming_one():
    config = target_collection_config

    assert "SCREENING" in config.TARGET_COLLECTION_TYPES
    assert config.APP_ALARMING_COLLECTION_TYPES == ["SCREENING"]
    assert config.ALARM_MIN_MATCH_CATEGORY == 1
    assert "TARGETS" in config.ANALYTE_COLLECTION_TYPES
    assert "SCREENING" in config.ANALYTE_COLLECTION_TYPES


def test_a_screening_collection_validates():
    collection = TargetCollectionBase(
        target_collection_name="Restricted compounds",
        target_collection_type="SCREENING",
    )

    assert collection.target_collection_type == "SCREENING"


def test_a_screening_collection_goes_where_a_targets_one_does():
    config = target_collection_config

    assert sorted(config.get_allowed_batch_types("SCREENING")) == sorted(
        config.get_allowed_batch_types("TARGETS")
    )
    for batch_type in ("ANALYSIS", "ACQUISITION"):
        allowed = sample_batch_config.get_allowed_collection_types(batch_type)
        assert "SCREENING" in allowed, batch_type


def _rows(*rows):
    """Compound rows of one sample: (compound, type, category, score)."""
    return pd.DataFrame(
        {
            "filename": ["f.raw"] * len(rows),
            "sample_item_id": ["s1"] * len(rows),
            "sample_item_name": ["sample 1"] * len(rows),
            "target_compound_id": [r[0] for r in rows],
            "target_collection_type": [r[1] for r in rows],
            "match_category": [r[2] for r in rows],
            "match_score": [r[3] for r in rows],
            "sample_peak_intensity_sum": [1.0] * len(rows),
        }
    )


@pytest.mark.asyncio
async def test_rank_puts_an_alarm_first_then_analytes_then_the_instrument():
    df = _rows(
        ("alarm", "SCREENING", 1, 0.5),
        ("screened_clean", "SCREENING", 0, 0.1),
        ("finding", "TARGETS", 2, 0.9),
        ("calibrant", "CALIBRANTS", 2, 0.99),
        ("diagnostic", "DIAGNOSTICS", 2, 0.99),
    )

    result = await set_alarm_mode(df)

    assert result["alarm_mode"].tolist() == [2, 1, 1, 0, 0]


@pytest.mark.asyncio
async def test_a_screening_match_stands_for_its_sample_over_a_better_finding():
    # The alarm is the sample's news, even at a lower category and score than
    # a probable match of a Targets collection on the same sample
    df = _rows(
        ("finding", "TARGETS", 2, 0.95),
        ("alarm", "SCREENING", 1, 0.6),
    )

    row = (await aggregate_match_samples(df)).iloc[0]

    assert (row["match_category"], row["match_score"]) == (1, 0.6)


@pytest.mark.asyncio
async def test_a_clean_screening_list_does_not_hide_a_finding():
    # Nothing on the screening list reached possible: the sample shows the
    # Targets finding, which is no alarm
    df = _rows(
        ("finding", "TARGETS", 2, 0.95),
        ("screened_clean", "SCREENING", 0, 0.3),
    )

    row = (await aggregate_match_samples(df)).iloc[0]

    assert (row["match_category"], row["match_score"]) == (2, 0.95)


@pytest.mark.asyncio
async def test_an_analyte_still_stands_ahead_of_a_calibrant():
    df = _rows(
        ("calibrant", "CALIBRANTS", 2, 0.99),
        ("screened_clean", "SCREENING", 0, 0.2),
    )

    row = (await aggregate_match_samples(df)).iloc[0]

    assert (row["match_category"], row["match_score"]) == (0, 0.2)


def test_a_compound_on_both_lists_keeps_its_screening_row():
    df = pd.DataFrame(
        {
            "target_compound_id": ["c1", "c1"],
            "sample_item_id": ["s1", "s1"],
            "target_collection_type": ["TARGETS", "SCREENING"],
        }
    )

    result = deduplicate_match_df(df, ("target_compound_id", "sample_item_id"))

    assert result["target_collection_type"].tolist() == ["SCREENING"]


def test_a_sample_alarm_needs_a_screening_match_at_possible_or_above():
    # The sample's flag must agree with the rank above: an alarming collection
    # that only matched below possible raises none, so a Targets finding that
    # then stands for the sample carries no alarm mark
    sql = str(
        _alarming_subquery().compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )

    assert "target_collection.target_collection_type IN ('SCREENING')" in sql
    assert "match_collection.match_category >= 1" in sql
