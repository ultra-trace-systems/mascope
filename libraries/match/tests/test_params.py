import pytest
from pydantic import ValidationError

from mascope_match.params import (
    ORBI_DEFAULT_ISOTOPE_ABUNDANCE_THRESHOLD,
    TOF_DEFAULT_ISOTOPE_ABUNDANCE_THRESHOLD,
    BaseMatchParams,
    OrbiMatchParams,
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
