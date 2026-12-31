"""Tests: a scope's tables held in memory (:mod:`mascope_viz.data.frames`).

A server builds the store from the answers the two compact series routes
give, in process, and runs a chart kind over it. The store must read as a
synced campaign store reads, table by table, and a chart drawn from either
must be the same figure. The window's rule, a sample's start being its
file's start plus its own ``t0``, is pinned on a hand-made listing.
"""

import pandas as pd
import pytest
from fixtures.server import FakeClient

from mascope_viz.charts import registry
from mascope_viz.data import BatchFrames, Scope, frame_store, narrow
from mascope_viz.data import store as store_module
from mascope_viz.data.scope import resolve
from mascope_viz.data.store import _ledger_runs, _mode_names, sync


#: The batch both stores hold: one day of the campaign.
BATCH = "batch-03"
SCOPE = Scope(dataset="Campaign", batches=f"Campaign {BATCH}")


@pytest.fixture(scope="module")
def stores(halide_campaign, tmp_path_factory):
    """One batch of the halide month, synced into a campaign store and held
    in memory from the same server's answers: (campaign store, frame
    store)."""
    patch = pytest.MonkeyPatch()
    patch.setattr(store_module, "_now", lambda: pd.Timestamp("2026-08-01T00:00:00Z"))
    patch.setattr(store_module.time, "sleep", lambda seconds: None)
    try:
        client = FakeClient(halide_campaign)
        report = sync(client, SCOPE, root=tmp_path_factory.mktemp("stores"))
        resolved = resolve(client, SCOPE)
    finally:
        patch.undo()
    listed = client.batches.list("d1")
    batch = listed[listed["sample_batch_id"] == BATCH].iloc[0].to_dict()
    run, _ = _ledger_runs(client, BATCH)
    samples = resolved.samples[resolved.samples["sample_batch_id"] == BATCH]
    mechanisms = client.ionization.list()
    held = frame_store(
        [
            BatchFrames(
                batch=batch,
                samples=samples,
                ions=client.batches.ion_series(BATCH),
                points=client.batch_peaks.series(BATCH, run_id=run["run_id"]),
                anchors=client.batch_peaks.list(BATCH, run_id=run["run_id"]),
                run=run,
            )
        ],
        mechanisms=dict(
            zip(
                mechanisms["ionization_mechanism_id"],
                mechanisms["ionization_mechanism"],
            )
        ),
        modes=_mode_names(client),
        timezone=resolved.timezone,
        provenance=report.store.meta.get("provenance"),
    )
    return report.store, held


@pytest.mark.parametrize("table", ["samples", "ion_series", "peak_series", "species"])
def test_a_frame_store_reads_as_the_synced_store(stores, table):
    synced, held = stores

    pd.testing.assert_frame_equal(held.table(table), synced.table(table))
    assert held.table(table).attrs == synced.table(table).attrs
    assert held.status().rows[table] == synced.status().rows[table]


def test_a_frame_store_narrows_by_key_and_batch_as_the_synced_store(stores):
    synced, held = stores
    keys = list(synced.table("species")["series_key"].astype(str)[:3])

    for table in ("ion_series", "peak_series", "species"):
        pd.testing.assert_frame_equal(
            held.table(table, batches=[BATCH], keys=keys),
            synced.table(table, batches=[BATCH], keys=keys),
        )


def test_a_frame_store_states_its_batch_as_the_synced_store(stores):
    synced, held = stores
    columns = ["sample_batch_id", "polarity", "reading", "n_shared_keys", "state"]

    pd.testing.assert_frame_equal(
        held.status().batches[columns], synced.status().batches[columns]
    )
    assert held.status().run_changes == synced.status().run_changes
    assert held.status().path is None
    assert held.status().to_dict()["path"] is None


@pytest.mark.parametrize(
    ("kind", "params"),
    [
        ("species_series", {"species": "top:3"}),
        ("species_series", {"species": "top:2", "cadence": "10min"}),
        ("diurnal", {"species": "top:3"}),
        ("period_boxes", {"species": "top:3", "period": "day"}),
    ],
)
def test_a_chart_draws_the_same_figure_from_either_store(stores, kind, params):
    synced, held = stores
    build = registry.get(kind).build

    assert build(held, **params) == build(synced, **params)


def test_a_frame_store_bins_from_its_rows_where_a_store_reads_its_rollups(stores):
    """At 1 h a synced store's rollups give the bins; the frame store keeps
    none and bins its rows, to the same values."""
    synced, held = stores
    build = registry.get("species_series").build

    from_rows = build(held, species="top:2", cadence="1h")
    from_rollups = build(synced, species="top:2", cadence="1h")

    assert from_rollups.summary["source"] == "rollups"
    assert from_rows.summary["source"] == "rows"
    pd.testing.assert_frame_equal(from_rows.data, from_rollups.data)
    assert held.table("rollups").empty


def test_a_frame_store_of_two_batches_keeps_each_key_once(halide_campaign):
    """Two days: a table of one batch is that batch's rows, and a species
    both read is one row, the newer batch's."""
    client = FakeClient(halide_campaign)

    def frames(batch_id):
        return BatchFrames(
            batch={"sample_batch_id": batch_id},
            samples=client.samples_of(batch_id),
            ions=client.batches.ion_series(batch_id),
        )

    held = frame_store([frames("batch-04"), frames("batch-03")], mechanisms={})

    assert held.batch_ids() == ["batch-03", "batch-04"]
    samples = held.table("samples", batches=["batch-04"])
    assert set(samples["sample_batch_id"]) == {"batch-04"}
    assert len(held.table("samples")) == len(client.samples_of("batch-03")) + len(
        client.samples_of("batch-04")
    )
    species = held.table("species")
    assert species["series_key"].is_unique
    assert set(species["series_key"]) == set(
        held.table("species", batches=["batch-03"])["series_key"]
    )


def test_a_frame_store_without_rows_of_a_kind_is_empty_of_it(halide_campaign):
    """A batch without a ledger holds no batch-peak series, and one without
    a collection no ion series."""
    client = FakeClient(halide_campaign)
    samples = client.samples_of(BATCH).assign(instrument_id="i1")
    held = frame_store(
        [BatchFrames(batch={"sample_batch_id": BATCH}, samples=samples)],
        mechanisms={},
    )

    assert len(held.table("samples")) == len(samples)
    assert held.table("ion_series").empty
    assert held.table("peak_series").empty
    assert held.status().batches["reading"].isna().all()


def test_a_ledger_run_without_series_holds_no_batch_peak_series(halide_campaign):
    """A run and its batch peaks, but no series read: nothing to key."""
    client = FakeClient(halide_campaign)
    run, _ = _ledger_runs(client, BATCH)
    held = frame_store(
        [
            BatchFrames(
                batch={"sample_batch_id": BATCH},
                samples=client.samples_of(BATCH),
                anchors=client.batch_peaks.list(BATCH, run_id=run["run_id"]),
                run=run,
            )
        ],
        mechanisms={},
    )

    assert held.table("peak_series").empty
    assert held.status().batches["reading"].notna().all()


# --- the window's rule -------------------------------------------------------


def _listing() -> pd.DataFrame:
    """Two files a minute apart, two samples each, ``t0`` 0 and 30 s in."""
    return pd.DataFrame(
        {
            "sample_item_id": ["a0", "a1", "b0", "b1"],
            "datetime_utc": [
                "2026-06-01T10:00:00Z",
                "2026-06-01T10:00:00Z",
                "2026-06-01T10:01:00Z",
                "2026-06-01T10:01:00Z",
            ],
            "t0": [0.0, 30.0, 0.0, 30.0],
            "instrument_id": ["i1", "i1", "i2", "i2"],
            "ionization_mode_id": ["m1", "m2", "m1", "m2"],
            "polarity": ["+", "-", "+-", "-"],
        }
    )


def _kept(frame: pd.DataFrame) -> list[str]:
    return list(frame["sample_item_id"])


def test_a_window_keeps_the_samples_that_start_in_it():
    """A sample starts at its file's start plus its own t0; the window is
    [start, end)."""
    kept = narrow(_listing(), start="2026-06-01T10:00:30Z", end="2026-06-01T10:01:30Z")

    assert _kept(kept) == ["a1", "b0"]


def test_a_window_bound_without_a_zone_is_utc():
    kept = narrow(_listing(), start="2026-06-01T10:01:00", end=None)

    assert _kept(kept) == ["b0", "b1"]


def test_a_sample_without_a_t0_starts_at_its_file_start():
    listing = _listing()
    listing.loc[1, "t0"] = None

    assert _kept(narrow(listing, end="2026-06-01T10:00:10Z")) == ["a0", "a1"]


def test_a_scope_narrows_by_instrument_mode_and_polarity():
    listing = _listing()

    assert _kept(narrow(listing, instruments=["i2"])) == ["b0", "b1"]
    assert _kept(narrow(listing, modes=["m2"])) == ["a1", "b1"]
    # A polarity-switching sample is of both polarities
    assert _kept(narrow(listing, polarity="+")) == ["a0", "b0"]
    assert _kept(narrow(listing, polarity="-")) == ["a1", "b0", "b1"]
    assert _kept(narrow(listing, instruments=[], modes=None)) == _kept(listing)
