"""
Tests: ``POST /api/figures`` draws a chart kind over a batch or a window
scope, from the same series the two compact series routes answer, and
returns a Figure spec the visual digests' package reads back.

Fixtures (``conftest.py``): ``campaign_batch``, one day of the synthetic
campaign as a batch every test user may read; ``other_batch``, a batch of a
workspace only the owner may read; ``sdk_token``, the guest's SDK token.
"""

import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from mascope_backend.api.controllers.figures import figure_controller
from mascope_backend.api.new.peak_assignments.batch_peak_terms import tier_code
from mascope_backend.app.fast import fast
from mascope_backend.db import (
    BatchPeak,
    BatchPeakOccurrence,
    Dataset,
    SampleBatch,
    TargetCollection,
    TargetCollectionInSampleBatch,
    TargetCompoundInTargetCollection,
)
from mascope_backend.db.id import gen_id
from mascope_viz.charts import Figure, registry


FIGURES = "/api/figures"
ION_SERIES = "/api/match/records/ion/series"
PEAK_SERIES = "/api/batch-peaks/records/series"

#: The campaign's day, as the fixture loads it.
DAY = datetime(2026, 6, 3, tzinfo=timezone.utc)


def _token_client(token: str) -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=fast),
        base_url="http://test",
        headers={"Authorization": f"Bearer {token}", "X-Service-Name": "mascope_sdk"},
    )


def _scope(batch: str, **fields) -> dict:
    window = fields.pop("window", None)
    range_ = (
        {"kind": "batch", "batch": batch}
        if window is None
        else {"kind": "window", "batch": batch, "t0": window[0], "t1": window[1]}
    )
    return {"v": 1, "range": range_, **fields}


def _body(batch: str, kind: str = "species_series", params=None, **scope) -> dict:
    return {"kind": kind, "scope": _scope(batch, **scope), "params": params or {}}


async def _draw(client, body) -> dict:
    resp = await client.post(FIGURES, json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def _starts(campaign_batch) -> pd.Series:
    """Each loaded sample's start, its file's start plus its own t0, by the
    id the server holds it under."""
    samples = campaign_batch.samples
    starts = samples["datetime_utc"] + pd.to_timedelta(samples["t0"], unit="s")
    return starts.set_axis(samples["sample_item_id"].map(campaign_batch.item_id))


def _middles(campaign_batch) -> pd.Series:
    """Each loaded sample's middle, where a raw series draws it."""
    samples = campaign_batch.samples
    return samples["t_mid_utc"].set_axis(
        samples["sample_item_id"].map(campaign_batch.item_id)
    )


def _drawn(figure: Figure, key: str) -> dict:
    """A raw series' values, by time in UTC: the finite ones."""
    rows = figure.data[(figure.data["key"] == key) & figure.data["value"].notna()]
    return dict(zip(rows["t"].dt.tz_convert("UTC"), rows["value"]))


# --- a batch scope ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_batch_scope_draws_the_series_the_compact_routes_answer(
    guest_client, campaign_batch
):
    ion_key = f"ion:{campaign_batch.ion_id['ion:ti0002']}"
    # A batch peak with an isotopologue: the parent's own values, not the sum
    formula = campaign_batch.iso_parent_key
    data = await _draw(
        guest_client,
        _body(
            campaign_batch.batch,
            params={"species": [ion_key, formula], "cadence": "raw"},
        ),
    )
    figure = Figure.from_dict(data["figure"])

    ions = await guest_client.post(
        ION_SERIES,
        json={
            "sample_batch_id": campaign_batch.batch,
            "target_collection_id": campaign_batch.collection,
        },
    )
    peaks = await guest_client.post(
        PEAK_SERIES, json={"sample_batch_id": campaign_batch.batch}
    )
    assert ions.status_code == peaks.status_code == 200
    middle = _middles(campaign_batch)
    ion = next(
        each["match_series"]
        for each in ions.json()["data"]
        if f"ion:{each['target_ion_id']}" == ion_key
    )
    expected_ion = {
        middle[sample]: value
        for sample, value, category in zip(
            ion["sample_item_ids"],
            ion["sample_peak_intensity_sums"],
            ion["match_categories"],
        )
        if category > 0
    }
    peak = next(
        each["peak_series"]
        for each in peaks.json()["data"]
        if f"formula:{each['consensus_formula']}|[M+I]-" == formula
        and each["ionization_mechanism_id"] == campaign_batch.mechanism_of["[M+I]-"]
        and each["isotopologue_of"] is None
    )
    expected_peak = {
        middle[sample]: value
        for sample, value in zip(peak["sample_item_ids"], peak["intensities"])
    }

    assert expected_ion and expected_peak
    assert _drawn(figure, ion_key) == pytest.approx(expected_ion)
    assert _drawn(figure, formula) == pytest.approx(expected_peak)
    assert data["provenance"]["scope"]["n_samples"] == len(campaign_batch.samples)


@pytest.mark.asyncio
async def test_a_species_named_by_its_ion_formula_is_its_batch_peaks_series(
    guest_client, campaign_batch
):
    """The batch peaks' ion formulas name their species, as a store's do."""
    ion_formula = (
        campaign_batch.campaign.tables["species"]
        .set_index("series_key")
        .loc[campaign_batch.iso_parent_key, "ion_formula"]
    )
    data = await _draw(
        guest_client, _body(campaign_batch.batch, params={"species": ion_formula})
    )

    keys = [s["key"] for s in data["figure"]["summary"]["species"]]
    assert keys == [campaign_batch.iso_parent_key]


@pytest.mark.asyncio
async def test_a_batch_peak_one_sample_alone_saw_is_not_drawn(
    async_session_factory, guest_client, campaign_batch
):
    """The series route's occupancy floor, which a sync reads with too: a
    batch peak seen in a single sample has no series, so its formula names
    no species of the figure's."""
    formula = "C23H40O9S2"
    assert formula not in set(campaign_batch.campaign.tables["species"]["formula"])
    mechanism = campaign_batch.campaign.params.mechanism
    peak = gen_id()
    sample = campaign_batch.item_id[campaign_batch.samples["sample_item_id"].iloc[0]]
    async with async_session_factory() as session:
        session.add(
            BatchPeak(
                batch_peak_id=peak,
                sample_batch_id=campaign_batch.batch,
                mz=612.1234,
                mz_tol_ppm=5.0,
                consensus_formula=formula,
                consensus_ion_formula=f"{formula}I-",
                ionization_mechanism_id=campaign_batch.mechanism_of[mechanism],
                consensus_tier="assigned",
                ionization_mode_id=campaign_batch.mode,
                n_present=1,
            )
        )
        await session.flush()
        session.add(
            BatchPeakOccurrence(
                batch_peak_id=peak,
                sample_item_id=sample,
                sample_peak_id=gen_id(20),
                intensity=1.0e5,
                tier=tier_code("assigned"),
            )
        )
        await session.commit()
    try:
        every = await guest_client.post(
            PEAK_SERIES,
            json={"sample_batch_id": campaign_batch.batch, "min_n_present": 1},
        )
        resp = await guest_client.post(
            FIGURES, json=_body(campaign_batch.batch, params={"species": formula})
        )
    finally:
        async with async_session_factory() as session:
            await session.execute(
                delete(BatchPeak).where(BatchPeak.batch_peak_id == peak)
            )
            await session.commit()

    # The peak is the batch's, one sample's, and read without the floor
    assert every.status_code == 200, every.text
    assert peak in {each["batch_peak_id"] for each in every.json()["data"]}
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "unknown_species"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "params"),
    [
        ("species_series", {"species": "top:3"}),
        ("diurnal", {"species": "top:3", "by": "none"}),
        ("period_boxes", {"species": "top:2", "period": "day"}),
    ],
)
async def test_the_spec_validates_against_the_package_schema(
    guest_client, campaign_batch, kind, params
):
    data = await _draw(guest_client, _body(campaign_batch.batch, kind, params))

    figure = Figure.from_dict(data["figure"])
    assert figure.id == kind
    assert figure.to_dict() == data["figure"]


@pytest.mark.asyncio
async def test_the_provenance_names_the_batch_run_bins_and_normalisation(
    guest_client, campaign_batch
):
    data = await _draw(
        guest_client,
        _body(
            campaign_batch.batch,
            params={"species": "top:2", "cadence": "1h", "normalise": "tic"},
        ),
    )
    provenance = data["provenance"]
    context = data["figure"]["context"]

    assert provenance["provenance_version"] == 1
    assert provenance["inputs"]["sample_batch_id"] == campaign_batch.batch
    assert provenance["inputs"]["dataset_id"] == campaign_batch.dataset
    assert provenance["batch"] == {
        "sample_batch_id": campaign_batch.batch,
        "sample_batch_name": f"Day {campaign_batch.tag}",
    }
    assert provenance["run"] == {
        "batch_peak_run_id": campaign_batch.run,
        "action": "fold",
        "engine": "mascope",
        "engine_version": "0.5.0",
    }
    assert provenance["bin_width"] == context["cadence"] == "1h"
    assert provenance["normalisation"] == context["normalise"] == "tic"
    assert provenance["produced_with"]["mascope_viz_version"]
    assert provenance["scope"]["kind"] == "batch"
    # The instrument's acquisition zone, which tz "instrument" shows
    assert provenance["scope"]["tz"] == context["tz"] == "Europe/Helsinki"
    assert provenance["collections"] == {"read": 1, "unreadable": 0}


@pytest.mark.asyncio
async def test_a_neutral_formula_is_a_series_per_adduct(guest_client, campaign_batch):
    """Decision 3: a compound read under two mechanisms is two series, one
    per adduct, each named with it; layout overlays or splits them."""
    formula = (
        campaign_batch.campaign.tables["species"]
        .set_index("series_key")
        .loc["ion:ti0001", "formula"]
    )
    data = await _draw(
        guest_client,
        _body(
            campaign_batch.batch,
            params={"species": formula, "layout": "overlay"},
        ),
    )
    figure = Figure.from_dict(data["figure"])

    keys = [s["key"] for s in figure.summary["species"]]
    assert keys == [
        f"ion:{campaign_batch.ion_id['ion:ti0001']}",
        f"formula:{formula}|[M+Br]-",
    ]
    assert len(figure.panels) == 1
    assert figure.data["name"].nunique() == 2


# --- a window scope ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_window_scope_narrows_to_the_samples_that_start_inside_it(
    guest_client, campaign_batch
):
    """The window holds the samples whose start falls in [t0, t1): the one
    starting at 11:55 is in, though its middle is after t1."""
    t0, t1 = DAY + timedelta(hours=6), DAY + timedelta(hours=11, minutes=55, seconds=10)
    data = await _draw(
        guest_client,
        _body(
            campaign_batch.batch,
            params={"species": "tic", "cadence": "raw"},
            window=(t0.isoformat(), t1.isoformat()),
        ),
    )
    figure = Figure.from_dict(data["figure"])

    starts = _starts(campaign_batch)
    inside = starts[(starts >= t0) & (starts < t1)].index
    middles = _middles(campaign_batch)
    assert len(inside) < len(starts)
    assert set(_drawn(figure, "tic")) == set(middles[inside])
    assert max(middles[inside]) > t1
    assert data["provenance"]["scope"] == {
        "kind": "window",
        "t0": t0.isoformat(),
        "t1": t1.isoformat(),
        "n_samples": len(inside),
        "n_batch_samples": len(starts),
        "tz": "Europe/Helsinki",
    }


@pytest.mark.asyncio
async def test_a_window_without_a_sample_is_refused(guest_client, campaign_batch):
    t0 = (DAY + timedelta(days=2)).isoformat()
    resp = await guest_client.post(
        FIGURES, json=_body(campaign_batch.batch, window=(t0, t0))
    )

    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "scope_holds_no_samples"


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["modes", "instruments", "polarity"])
async def test_the_scope_narrows_by_instrument_mode_and_polarity(
    guest_client, campaign_batch, field
):
    own = {
        "modes": [campaign_batch.mode],
        "instruments": [campaign_batch.instrument],
        "polarity": "-",
    }[field]
    other = {"modes": [gen_id()], "instruments": [gen_id()], "polarity": "+"}[field]

    held = await guest_client.post(
        FIGURES, json=_body(campaign_batch.batch, **{field: own})
    )
    none = await guest_client.post(
        FIGURES, json=_body(campaign_batch.batch, **{field: other})
    )

    assert held.status_code == 200, held.text
    assert held.json()["data"]["provenance"]["scope"]["n_samples"] == len(
        campaign_batch.samples
    )
    assert none.status_code == 422, none.text
    assert none.json()["detail"]["code"] == "scope_holds_no_samples"


# --- what is not served, and what is refused ----------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("range_", "phase"),
    [
        ({"kind": "range", "start": "2026-06-01", "end": "2026-06-08"}, "phase 2"),
        ({"kind": "now", "last": "PT30M"}, "phase 4"),
    ],
)
async def test_a_range_or_now_scope_answers_501_with_the_phase_named(
    guest_client, range_, phase
):
    resp = await guest_client.post(
        FIGURES,
        json={"kind": "species_series", "scope": {"v": 1, "range": range_}},
    )

    assert resp.status_code == 501, resp.text
    assert phase in resp.json()["error"]
    assert resp.json()["detail"]["code"] == "scope_kind_not_served"
    assert resp.json()["detail"]["kind"] == range_["kind"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("params", "said"),
    [
        ({"start": "2026-06-03"}, "scope.range.t0"),
        ({"tz": "UTC"}, "scope.tz"),
        ({"colour": "red"}, "takes no parameter 'colour'"),
    ],
)
async def test_a_parameter_the_kind_does_not_take_is_refused(
    guest_client, campaign_batch, params, said
):
    resp = await guest_client.post(
        FIGURES, json=_body(campaign_batch.batch, params=params)
    )

    assert resp.status_code == 422, resp.text
    assert said in resp.json()["error"]


@pytest.mark.asyncio
@pytest.mark.parametrize("tz", ["Mars/Olympus", "Europe", "x" * 300])
async def test_a_zone_that_is_no_zone_is_refused(guest_client, campaign_batch, tz):
    """A mistyped zone is the client's to fix: a zone area (Europe) or a
    name too long for a file is refused as a made-up one is, never a 500."""
    resp = await guest_client.post(FIGURES, json=_body(campaign_batch.batch, tz=tz))

    assert resp.status_code == 422, resp.text
    assert "is no time zone" in resp.json()["error"]


@pytest.mark.asyncio
async def test_what_the_chart_kind_cannot_draw_is_refused_with_its_reason(
    guest_client, campaign_batch
):
    resp = await guest_client.post(
        FIGURES,
        json=_body(campaign_batch.batch, params={"species": "no such compound"}),
    )

    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "unknown_species"
    assert "no such compound" in resp.json()["error"]


# --- access ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_sdk_token_draws_a_figure(sdk_token, campaign_batch):
    async with _token_client(sdk_token) as client:
        data = await _draw(client, _body(campaign_batch.batch))

    assert data["figure"]["id"] == "species_series"


@pytest.mark.asyncio
async def test_a_token_without_access_to_the_batch_is_refused(sdk_token, other_batch):
    """The guest is no member of the other batch's workspace."""
    async with _token_client(sdk_token) as client:
        resp = await client.post(FIGURES, json=_body(other_batch))

    assert resp.status_code == 403, resp.text


@pytest.mark.asyncio
async def test_a_session_without_access_to_the_batch_is_refused(
    guest_client, other_batch
):
    resp = await guest_client.post(
        FIGURES, json=_body(other_batch, window=("2026-06-03", "2026-06-04"))
    )

    assert resp.status_code == 403, resp.text


@pytest.mark.asyncio
async def test_a_collection_the_user_may_not_read_is_left_out(
    async_session_factory, guest_client, campaign_batch, other_batch
):
    """A collection of a workspace the guest is no member of, attached to
    the batch: the figure draws without its ions and counts it."""
    collection = gen_id()
    async with async_session_factory() as session:
        batch = await session.get(SampleBatch, other_batch)
        workspace = (await session.get(Dataset, batch.dataset_id)).workspace_id
        session.add(
            TargetCollection(
                target_collection_id=collection,
                target_collection_name=f"Private {collection}",
                workspace_id=workspace,
            )
        )
        await session.flush()
        session.add(
            TargetCollectionInSampleBatch(
                target_collection_id=collection,
                sample_batch_id=campaign_batch.batch,
            )
        )
        await session.commit()
    try:
        data = await _draw(guest_client, _body(campaign_batch.batch))
    finally:
        async with async_session_factory() as session:
            await session.execute(
                delete(TargetCollection).where(
                    TargetCollection.target_collection_id == collection
                )
            )
            await session.commit()

    assert data["provenance"]["collections"] == {"read": 1, "unreadable": 1}


@pytest.mark.asyncio
async def test_a_batch_without_a_sample_is_refused(owner_client, other_batch):
    resp = await owner_client.post(FIGURES, json=_body(other_batch))

    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "scope_holds_no_samples"


@pytest.mark.asyncio
async def test_an_ion_two_collections_share_is_drawn_once(
    async_session_factory, guest_client, campaign_batch
):
    """A second collection of the batch holding the same compound: each
    sample's value of its ion is still the one match record's."""
    ion_key = f"ion:{campaign_batch.ion_id['ion:ti0002']}"
    collection = gen_id()
    async with async_session_factory() as session:
        session.add(
            TargetCollection(
                target_collection_id=collection,
                target_collection_name=f"Again {collection}",
                workspace_id=campaign_batch.workspace,
            )
        )
        await session.flush()
        session.add(
            TargetCompoundInTargetCollection(
                target_compound_id=campaign_batch.compound_of["ion:ti0002"],
                target_collection_id=collection,
            )
        )
        session.add(
            TargetCollectionInSampleBatch(
                target_collection_id=collection,
                sample_batch_id=campaign_batch.batch,
            )
        )
        await session.commit()
    body = _body(campaign_batch.batch, params={"species": [ion_key], "cadence": "raw"})
    try:
        twice = await _draw(guest_client, body)
    finally:
        async with async_session_factory() as session:
            await session.execute(
                delete(TargetCollection).where(
                    TargetCollection.target_collection_id == collection
                )
            )
            await session.commit()
    once = await _draw(guest_client, body)

    assert twice["provenance"]["collections"] == {"read": 2, "unreadable": 0}
    assert _drawn(Figure.from_dict(twice["figure"]), ion_key) == _drawn(
        Figure.from_dict(once["figure"]), ion_key
    )


@pytest.mark.asyncio
async def test_the_chart_kind_runs_off_the_event_loop(
    guest_client, campaign_batch, monkeypatch
):
    """Binning a large batch is pandas work: it runs in a worker thread."""
    loop_thread = threading.get_ident()
    threads = []
    real = registry.get("species_series")

    def build(store, **params):
        threads.append(threading.get_ident())
        return real.build(store, **params)

    monkeypatch.setattr(
        figure_controller.registry,
        "get",
        lambda kind: SimpleNamespace(params=real.params, build=build),
    )
    await _draw(guest_client, _body(campaign_batch.batch))

    assert threads and threads[0] != loop_thread


@pytest.mark.asyncio
async def test_the_scope_zone_is_the_figures(guest_client, campaign_batch):
    """tz names the zone the figure's times are in; instrument, the default,
    is the files' acquisition zone."""
    data = await _draw(
        guest_client,
        _body(campaign_batch.batch, params={"species": "tic"}, tz="UTC"),
    )
    figure = Figure.from_dict(data["figure"])

    assert figure.context.tz == data["provenance"]["scope"]["tz"] == "UTC"
    assert str(figure.data["t"].dt.tz) == "UTC"
