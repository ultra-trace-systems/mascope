import pytest
from pydantic import ValidationError

from mascope_match.params import (
    ORBI_DEFAULT_ISOTOPE_ABUNDANCE_THRESHOLD,
    TOF_DEFAULT_ISOTOPE_ABUNDANCE_THRESHOLD,
    BaseMatchParams,
    OrbiMatchParams,
    PartialMatchParams,
    TofMatchParams,
)


class TestIsotopeAbundanceThreshold:
    def test_instrument_defaults(self):
        assert (
            OrbiMatchParams().isotope_abundance_threshold
            == ORBI_DEFAULT_ISOTOPE_ABUNDANCE_THRESHOLD
            == 1e-5
        )
        assert (
            TofMatchParams().isotope_abundance_threshold
            == TOF_DEFAULT_ISOTOPE_ABUNDANCE_THRESHOLD
            == 1e-4
        )

    def test_override_is_accepted(self):
        # Strong reagent ions may opt into a lower threshold.
        params = OrbiMatchParams(isotope_abundance_threshold=1e-6)
        assert params.isotope_abundance_threshold == 1e-6

    def test_base_requires_threshold(self):
        # BaseMatchParams declares the field without a default; it must be provided.
        with pytest.raises(ValidationError):
            BaseMatchParams(
                mz_tolerance=5,
                isotope_ratio_tolerance=0.2,
                peak_min_intensity=0,
            )


class TestUnknownKeys:
    """A key the model does not have is refused, not dropped (#319)."""

    @pytest.mark.parametrize("model", [TofMatchParams, OrbiMatchParams])
    def test_misspelt_key_is_refused_and_named(self, model):
        with pytest.raises(ValidationError) as caught:
            model.model_validate({"mz_tolerence": 3})
        errors = caught.value.errors()
        assert [error["loc"] for error in errors] == [("mz_tolerence",)]
        assert errors[0]["type"] == "extra_forbidden"

    def test_base_refuses_an_unknown_key(self):
        with pytest.raises(ValidationError) as caught:
            BaseMatchParams.model_validate(
                {
                    "mz_tolerance": 5,
                    "isotope_ratio_tolerance": 0.2,
                    "peak_min_intensity": 0,
                    "isotope_abundance_threshold": 1e-5,
                    "min_isotope_correlation": 0.5,
                }
            )
        assert [error["loc"] for error in caught.value.errors()] == [
            ("min_isotope_correlation",)
        ]

    @pytest.mark.parametrize("model", [TofMatchParams, OrbiMatchParams])
    def test_every_key_of_the_model_still_parses(self, model):
        # The full set /api/params answers with, sent back, is taken as it is.
        full = model().model_dump()
        assert set(full) == {
            "possible_match_threshold",
            "probable_match_threshold",
            "mz_tolerance",
            "isotope_ratio_tolerance",
            "peak_min_intensity",
            "isotope_abundance_threshold",
        }
        assert model.model_validate(full) == model()


class TestPartialMatchParams:
    """A request's set holds the keys it was sent, and no default (#3766)."""

    def test_it_has_the_keys_of_a_full_set(self):
        assert PartialMatchParams.model_fields.keys() == (
            BaseMatchParams.model_fields.keys()
        )

    @pytest.mark.parametrize("key", sorted(BaseMatchParams.model_fields))
    def test_a_key_sent_alone_is_the_only_one_set(self, key):
        value = OrbiMatchParams().model_dump()[key]
        params = PartialMatchParams.model_validate({key: value})
        assert params.set_keys() == {key: value}

    def test_an_empty_object_sets_nothing(self):
        assert PartialMatchParams.model_validate({}).set_keys() == {}

    @pytest.mark.parametrize("model", [TofMatchParams, OrbiMatchParams])
    def test_every_key_of_a_full_set_is_set(self, model):
        full = model().model_dump()
        assert model().set_keys() == full
        assert PartialMatchParams.model_validate(full).set_keys() == full

    def test_an_unknown_key_is_refused(self):
        with pytest.raises(ValidationError) as caught:
            PartialMatchParams.model_validate({"mz_tolerence": 3})
        assert [error["loc"] for error in caught.value.errors()] == [("mz_tolerence",)]

    @pytest.mark.parametrize("key", sorted(BaseMatchParams.model_fields))
    def test_a_null_is_refused(self, key):
        with pytest.raises(ValidationError):
            PartialMatchParams.model_validate({key: None})

    def test_the_thresholds_are_checked_only_as_a_pair(self):
        # Each beyond the other one's default.
        PartialMatchParams(possible_match_threshold=0.9)
        PartialMatchParams(probable_match_threshold=0.4)
        with pytest.raises(ValidationError, match="less than or equal to probable"):
            PartialMatchParams(
                possible_match_threshold=0.9, probable_match_threshold=0.4
            )
