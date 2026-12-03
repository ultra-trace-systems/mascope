"""Tests: a request body refuses a match-parameter key it does not know (#319).

The match-parameter models forbid extra keys, so a misspelt key inside
``match_params`` fails validation with the key in the error's location, where
it used to be dropped and the default left in force without a word.
"""

import pytest
from pydantic import ValidationError

from mascope_backend.api.models.match.aggregate.match_aggregate_pydantic_model import (
    AggregateSampleMatchCompoundBody,
)
from mascope_backend.api.models.target.ions.target_ion_pydantic_model import (
    TargetIonUpdate,
)
from mascope_match.params import OrbiMatchParams, TofMatchParams


COMPOUND = {"target_compound_formula": "C10H16"}


def test_an_unknown_key_in_match_params_is_refused_and_named():
    with pytest.raises(ValidationError) as caught:
        AggregateSampleMatchCompoundBody.model_validate(
            {"target_compound": COMPOUND, "match_params": {"mz_tolerence": 3}}
        )
    errors = caught.value.errors()
    assert errors, "the body parsed with an unknown key"
    # The union tries both instrument models; each names the key.
    assert all(error["type"] == "extra_forbidden" for error in errors)
    assert all(error["loc"][0] == "match_params" for error in errors)
    assert all(error["loc"][-1] == "mz_tolerence" for error in errors)


@pytest.mark.parametrize("model", [TofMatchParams, OrbiMatchParams])
def test_known_keys_parse_as_before(model):
    sent = model(mz_tolerance=3).model_dump()
    body = AggregateSampleMatchCompoundBody.model_validate(
        {"target_compound": COMPOUND, "match_params": sent}
    )
    assert body.match_params.model_dump() == sent


def test_a_body_without_match_params_parses_as_before():
    body = AggregateSampleMatchCompoundBody.model_validate(
        {"target_compound": COMPOUND}
    )
    assert body.match_params is None


def test_an_ion_update_refuses_an_unknown_key():
    # PATCH /api/target/ions/{id}: the set the web app saves for an instrument.
    sent = {**OrbiMatchParams().model_dump(), "min_isotope_abundance": 0.1}
    with pytest.raises(ValidationError) as caught:
        TargetIonUpdate.model_validate({"match_params": {"orbitrap-x": sent}})
    assert [error["loc"] for error in caught.value.errors()] == [
        ("match_params", "orbitrap-x", "min_isotope_abundance")
    ]
