"""What `GET /api/params` answers of the composition search's config."""

from mascope_backend.api.new.params.schema import Params


def test_params_answer_no_external_service_settings():
    """The two settings left over from the external service are gone from
    `cheminfo_config`; every setting the app reads is still there."""
    cheminfo = Params().model_dump()["cheminfo_config"]

    assert "BASE_URL" not in cheminfo
    assert "REQUEST_TIMEOUT" not in cheminfo
    for key in (
        "DEFAULT_MZ_PRECISION",
        "DEFAULT_FORMULA_RANGE",
        "ISOTOPOLOGUE_FLOOR",
        "DEBOUNCE_DELAY_MS",
        "MATCH_RESULT_TTL_SECONDS",
        "MATCH_RESULT_MAX_CANDIDATES",
    ):
        assert key in cheminfo, key
