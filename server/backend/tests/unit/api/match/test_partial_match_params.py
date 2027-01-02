"""Tests: a partial ``match_params`` set is merged, not read as the TOF set (#3766).

A request body is parsed before its samples are known. A key the caller did
not send used to be filled from the TOF defaults there, for any instrument,
and the filled set then switched off the ion's stored parameters. Now a key
that was not sent is resolved as it is without an object: the ion's stored
parameters, else the defaults of the row's own instrument (the thresholds of
an ion's category: else the score version's). A full set is answered as it
always was.
"""

from types import SimpleNamespace

import pandas as pd
import pytest
from pydantic import ValidationError

from mascope_backend.api.controllers.match.lib.match_aggregate import (
    aggregate_match_ions,
    set_ions_match_category,
)
from mascope_backend.api.models.match.aggregate.match_aggregate_pydantic_model import (
    AggregateAndCreateMatchesBody,
    AggregateMatchIsotopeFilteredDataBody,
    AggregateSampleMatchCompoundBody,
    AggregateSampleMatchCompoundsBody,
    AggregateSampleMatchIonBody,
)
from mascope_backend.api.new.match.params import lib
from mascope_backend.api.new.match.params.lib import apply_match_params
from mascope_match.params import OrbiMatchParams, PartialMatchParams, TofMatchParams


#: What an ion stores for each of its instruments: other than any default.
STORED = {
    "mz_tolerance": 8,
    "isotope_ratio_tolerance": 0.4,
    "peak_min_intensity": 50.0,
    "isotope_abundance_threshold": 1e-6,
    "probable_match_threshold": 0.6,
    "possible_match_threshold": 0.3,
}

BODIES = [
    (AggregateMatchIsotopeFilteredDataBody, {}),
    (AggregateAndCreateMatchesBody, {}),
    (
        AggregateSampleMatchIonBody,
        {"target_ion_id": "ion", "target_collection_id": "collection"},
    ),
    (
        AggregateSampleMatchCompoundBody,
        {"target_compound": {"target_compound_formula": "C10H16"}},
    ),
    (AggregateSampleMatchCompoundsBody, {"target_compound_formulas": ["C10H16"]}),
]


def partial(**keys) -> PartialMatchParams:
    return PartialMatchParams.model_validate(keys)


def full(model, **keys) -> PartialMatchParams:
    """A full set as a body parses it."""
    return partial(**model(**keys).model_dump())


def lines(instrument: str, filter_params=None, **columns) -> pd.DataFrame:
    """Isotope lines of one instrument, passing every gate unless overridden."""
    n = max(len(values) for values in columns.values())
    frame = {
        "match_mz_error": [0.5] * n,
        "match_abundance_error": [0.05] * n,
        "sample_peak_intensity": [1000.0] * n,
        "relative_abundance": [1.0] * n,
        "match_score": [0.9] * n,
        **columns,
        "instrument": [instrument] * n,
        "filter_params": [filter_params] * n,
    }
    return pd.DataFrame(frame)


def scored(df: pd.DataFrame, params=None) -> list[bool]:
    """Which lines keep their score through the gates."""
    return (apply_match_params(df, params)["match_score"] > 0).tolist()


def ions(instrument: str, filter_params=None) -> pd.DataFrame:
    """Ions whose scores lie on each side of every threshold used here."""
    scores = [0.2, 0.35, 0.55, 0.65, 0.75, 0.85, 0.95]
    return pd.DataFrame(
        {
            "match_score": scores,
            "instrument": [instrument] * len(scores),
            "filter_params": [filter_params] * len(scores),
        }
    )


async def categories(df: pd.DataFrame, params=None, version: int = 1) -> list[int]:
    result = await set_ions_match_category(df.copy(), params, score_version=version)
    return result["match_category"].tolist()


class TestFullSet:
    """A full set decides every key for every row, as before."""

    @pytest.mark.parametrize(
        "sent, mz_kept, ratio_kept",
        [
            (TofMatchParams, [True, True, True, False], [True, False, False]),
            (OrbiMatchParams, [True, False, False, False], [True, True, False]),
        ],
    )
    def test_the_gates_take_every_value_from_it(self, sent, mz_kept, ratio_kept):
        # On rows of the other class too, and over the ion's stored parameters.
        for instrument in ("orbi-a", "tof-a"):
            stored = {instrument: STORED}
            mz = lines(instrument, stored, match_mz_error=[4.0, 6.0, 14.0, 16.0])
            assert scored(mz, full(sent)) == mz_kept
            ratio = lines(instrument, stored, match_abundance_error=[0.1, 0.18, 0.3])
            assert scored(ratio, full(sent)) == ratio_kept
            bands = lines(instrument, stored, match_score=[0.69, 0.71, 0.81])
            result = apply_match_params(bands, full(sent))
            assert result["match_category"].tolist() == [0, 1, 2]

    def test_it_needs_no_instrument_class(self):
        # A name that does not say its class has no defaults to resolve, and a
        # full set asks for none.
        df = lines("Test", match_mz_error=[4.0, 6.0])
        assert scored(df, full(OrbiMatchParams)) == [True, False]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("version", [1, 2])
    async def test_the_thresholds_take_both_from_it(self, version):
        df = ions("orbi-a", {"orbi-a": STORED})
        sent = full(
            OrbiMatchParams,
            probable_match_threshold=0.9,
            possible_match_threshold=0.7,
        )
        assert await categories(df, sent, version) == [0, 0, 0, 0, 1, 1, 2]

    @pytest.mark.asyncio
    async def test_it_reads_nothing_the_ion_stores(self):
        # A stored set that lacks a key is no error while nothing asks for it.
        stored = {"orbi-a": {}}
        sent = full(OrbiMatchParams)
        df = lines("orbi-a", stored, match_mz_error=[4.0, 6.0])
        assert scored(df, sent) == [True, False]
        assert await categories(ions("orbi-a", stored), sent) == [0, 0, 0, 0, 1, 2, 2]


class TestPartialSetOnTheGates:
    def test_the_rest_is_the_rows_own_instruments_default(self):
        sent = partial(mz_tolerance=3)
        errors = [0.14, 0.18, 0.21]
        orbi = lines("orbi-a", match_abundance_error=errors)
        tof = lines("tof-a", match_abundance_error=errors)

        assert scored(orbi, sent) == [True, True, False]
        assert scored(tof, sent) == [True, False, False]
        both = pd.concat([orbi, tof], ignore_index=True)
        assert scored(both, sent) == [True, True, False, True, False, False]

    def test_the_sent_key_holds_on_every_row(self):
        df = pd.concat(
            [
                lines(name, stored, match_mz_error=[2.9, 3.1])
                for name, stored in [
                    ("orbi-a", None),
                    ("tof-a", None),
                    ("orbi-a", {"orbi-a": STORED}),
                ]
            ],
            ignore_index=True,
        )
        assert scored(df, partial(mz_tolerance=3)) == [True, False] * 3

    def test_an_ion_keeps_its_stored_parameters_for_the_rest(self):
        stored = {"orbi-a": STORED}
        sent = partial(mz_tolerance=3)

        ratio = lines("orbi-a", stored, match_abundance_error=[0.39, 0.41])
        assert scored(ratio, sent) == [True, False]
        floor = lines("orbi-a", stored, sample_peak_intensity=[51.0, 49.0])
        assert scored(floor, sent) == [True, False]
        bands = lines("orbi-a", stored, match_score=[0.29, 0.31, 0.61])
        assert apply_match_params(bands, sent)["match_category"].tolist() == [0, 1, 2]

    @pytest.mark.parametrize(
        "key, sent, column, values, kept",
        [
            ("mz_tolerance", 2, "match_mz_error", [1.9, 2.1], [True, False]),
            (
                "isotope_ratio_tolerance",
                0.1,
                "match_abundance_error",
                [0.09, 0.11],
                [True, False],
            ),
            (
                "peak_min_intensity",
                500,
                "sample_peak_intensity",
                [501.0, 499.0],
                [True, False],
            ),
        ],
    )
    def test_each_gate_key_sent_alone_is_used(self, key, sent, column, values, kept):
        df = lines("orbi-a", {"orbi-a": STORED}, **{column: values})
        assert scored(df, partial(**{key: sent})) == kept
        assert scored(df) == [True, True]  # under what the ion stores

    def test_each_band_sent_alone_is_used(self):
        df = lines("orbi-a", match_score=[0.5, 0.75, 0.85])

        def bands(**keys):
            return apply_match_params(df, partial(**keys))["match_category"].tolist()

        assert bands(possible_match_threshold=0.4) == [1, 1, 2]
        assert bands(probable_match_threshold=0.9) == [0, 1, 1]

    @pytest.mark.parametrize("stored", [None, {"orbi-a": STORED, "tof-a": STORED}])
    def test_an_empty_set_is_no_object(self, stored):
        df = pd.concat(
            [
                lines(
                    name,
                    stored,
                    match_mz_error=[4.0, 6.0, 9.0, 16.0],
                    match_abundance_error=[0.1, 0.18, 0.3, 0.1],
                )
                for name in ("orbi-a", "tof-a")
            ],
            ignore_index=True,
        )
        pd.testing.assert_frame_equal(
            apply_match_params(df, partial()), apply_match_params(df)
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize("stored", [None, {"orbi-a": STORED}])
class TestPartialSetOnTheIonsCategory:
    async def test_no_threshold_sent_is_no_object(self, stored, version):
        df = ions("orbi-a", stored)
        expected = await categories(df, None, version)

        assert await categories(df, partial(), version) == expected
        assert await categories(df, partial(mz_tolerance=3), version) == expected

    async def test_one_threshold_applies_to_every_ion(self, stored, version):
        df = ions("orbi-a", stored)
        before = await categories(df, None, version)
        scores = df["match_score"]

        probable = await categories(df, partial(probable_match_threshold=0.9), version)
        assert probable == [
            2 if score >= 0.9 else min(category, 1)
            for score, category in zip(scores, before)
        ]
        possible = await categories(df, partial(possible_match_threshold=0.25), version)
        assert possible == [
            category if category == 2 else int(score >= 0.25)
            for score, category in zip(scores, before)
        ]


@pytest.mark.asyncio
async def test_the_ion_aggregate_passes_the_set_on():
    # aggregate_match_ions bands the ions of the frame it is handed.
    df = lines("orbi-a", {"orbi-a": STORED}, match_score=[0.5])
    for column in (
        "sample_item_id",
        "target_ion_id",
        "target_compound_id",
        "target_collection_id",
        "sample_item_name",
        "sample_item_type",
        "filename",
        "target_ion_formula",
        "ionization_mechanism",
        "target_compound_formula",
        "target_compound_name",
        "target_collection_name",
        "target_collection_description",
        "target_collection_type",
    ):
        df[column] = column

    async def category(params):
        data, stored = await aggregate_match_ions(df, params)
        assert data["match_category"].tolist() == stored["match_category"].tolist()
        return data["match_category"].tolist()

    assert await category(partial(mz_tolerance=3)) == [1]
    assert await category(partial(probable_match_threshold=0.45)) == [2]


class TestBodies:
    @pytest.mark.parametrize("body, required", BODIES)
    def test_a_partial_set_parses_to_its_set_keys(self, body, required):
        def parse(sent):
            return body.model_validate({**required, "match_params": sent}).match_params

        assert parse({"mz_tolerance": 3}).set_keys() == {"mz_tolerance": 3}
        assert parse({}).set_keys() == {}
        # A zero is a value.
        assert parse({"peak_min_intensity": 0}).set_keys() == {"peak_min_intensity": 0}
        sent = OrbiMatchParams().model_dump()
        assert parse(sent).set_keys() == sent

    @pytest.mark.parametrize("body, required", BODIES)
    def test_an_unknown_key_is_still_refused(self, body, required):
        with pytest.raises(ValidationError) as caught:
            body.model_validate({**required, "match_params": {"mz_tolerence": 3}})
        assert [(e["loc"], e["type"]) for e in caught.value.errors()] == [
            (("match_params", "mz_tolerence"), "extra_forbidden")
        ]


class TestSampleMatchParams:
    """The full set the compound routes match a formula with."""

    @pytest.fixture(autouse=True)
    def orbitrap_sample(self, monkeypatch):
        async def fetch_sample(sample_item_id):
            return SimpleNamespace(instrument="Test", instrument_type="orbi")

        monkeypatch.setattr(lib, "fetch_sample", fetch_sample)

    @pytest.mark.asyncio
    async def test_the_sent_keys_lie_over_the_instruments_defaults(self):
        params = await lib.sample_match_params("si", partial(mz_tolerance=3))
        assert params == OrbiMatchParams(mz_tolerance=3)

    @pytest.mark.asyncio
    async def test_none_and_an_empty_set_are_the_defaults(self):
        assert await lib.sample_match_params("si") == OrbiMatchParams()
        assert await lib.sample_match_params("si", partial()) == OrbiMatchParams()

    @pytest.mark.asyncio
    async def test_one_threshold_is_not_checked_against_a_default(self):
        params = await lib.sample_match_params(
            "si", partial(possible_match_threshold=0.9)
        )
        assert params.possible_match_threshold == 0.9
        assert params.probable_match_threshold == 0.8

    @pytest.mark.asyncio
    async def test_a_full_set_asks_for_no_default(self, monkeypatch):
        async def no_defaults(sample_item_id):
            raise AssertionError("a full set read the instrument's defaults")

        monkeypatch.setattr(lib, "default_match_params", no_defaults)
        sent = full(TofMatchParams)
        assert await lib.sample_match_params("si", sent) is sent
