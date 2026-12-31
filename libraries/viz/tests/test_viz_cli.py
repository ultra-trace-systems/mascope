"""
The command line, ``mascope-viz``, on a short synthetic campaign behind
:class:`fixtures.server.FakeClient`, which stands in for ``MascopeClient``:
what each command prints, as text and as JSON, that the options reach the
library, and that no frame is ever printed.
"""

import dataclasses
import json
import re
import sys
from importlib.metadata import entry_points
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
import typer.main
from fixtures.campaign import HALIDE_NEGATIVE, Campaign, generate
from fixtures.server import SCOPE, FakeClient
from test_views import _read_one_formula_as_positive
from typer.testing import CliRunner

from mascope_sdk.exceptions import (
    AuthenticationError,
    ConfigurationError,
    MascopeAPIError,
)
from mascope_viz import cli
from mascope_viz.charts import ChartKind, Param, registry
from mascope_viz.data import resolve, views
from mascope_viz.data import store as store_module
from mascope_viz.data.store import CampaignStore, server_name, store_path
from mascope_viz.digest import recipes


#: Four days, the third unfiled, the run changing on the second.
SHORT = dataclasses.replace(
    HALIDE_NEGATIVE,
    days=4,
    gap_day=2,
    run_change_day=1,
    n_species=8,
    n_targets=3,
    episodes=(),
)

#: The store's clock: a month after the campaign.
NOW = pd.Timestamp("2026-08-01T00:00:00Z")

#: The fake server's one dataset.
DATASET = ["--dataset", "Campaign"]


@pytest.fixture(scope="module")
def short_campaign() -> Campaign:
    return generate(SHORT, seed=3)


@pytest.fixture
def server(short_campaign, monkeypatch, tmp_path):
    """A fresh server over the short campaign, which the command line
    connects to, with its stores under *tmp_path*.

    ``made`` records each client's arguments, ``slept`` each pause; a
    client made with a URL takes it, as ``MascopeClient`` does.
    """
    return _serve(FakeClient(short_campaign), monkeypatch, tmp_path)


def _serve(client: FakeClient, monkeypatch, tmp_path) -> FakeClient:
    """*client* as the server the command line connects to (``server``)."""
    client.made = []
    client.slept = []

    def made(**kwargs):
        client.made.append(kwargs)
        if kwargs.get("url"):
            client.url = kwargs["url"]
        return client

    monkeypatch.setattr(cli, "MascopeClient", made)
    monkeypatch.setattr(store_module, "_now", lambda: NOW)
    monkeypatch.setattr(store_module.time, "sleep", client.slept.append)
    monkeypatch.setenv(store_module.ROOT_ENV, str(tmp_path / "stores"))
    monkeypatch.delenv("MASCOPE_WORKSPACE", raising=False)
    # Unset, and set back as it was after the test: the command line sets it
    monkeypatch.setenv(cli.LOG_LEVEL, "INFO")
    monkeypatch.delenv(cli.LOG_LEVEL)
    # No .env of the developer's: one is looked for from here up
    monkeypatch.chdir(tmp_path)
    return client


def run(*args: str):
    return CliRunner().invoke(cli.app, list(args))


def payload(*args: str, code: int = 0) -> dict:
    """The JSON a command prints, having checked its exit status."""
    result = run(*args, "--json")
    assert result.exit_code == code, (result.stdout, result.stderr)
    assert result.stdout.isascii()
    return json.loads(result.stdout)


def text(*args: str, code: int = 0) -> str:
    result = run(*args)
    assert result.exit_code == code, (result.stdout, result.stderr)
    assert result.stdout.isascii() and result.stderr.isascii()
    return result.stdout


def _store(client: FakeClient) -> CampaignStore:
    return CampaignStore(store_path(client, resolve(client, SCOPE)))


def _ion(campaign: Campaign) -> str:
    keys = campaign.tables["species"]["series_key"].astype(str)
    return sorted(keys[keys.str.startswith("ion:")])[0]


# --- the command -------------------------------------------------------------


def test_the_console_script_runs_the_app():
    (script,) = entry_points(group="console_scripts", name="mascope-viz")
    assert script.value == "mascope_viz.cli:app"
    assert script.load() is cli.app


@pytest.mark.parametrize(
    "command",
    [[], ["scopes"], ["store"], ["store", "sync"], ["store", "status"],
     ["store", "rm"], ["view"], ["list"], ["describe"], ["chart"], ["digest"],
     ["check-findings"], ["install-skill"]],
)  # fmt: skip
def test_the_help_is_ascii(command):
    result = run(*command, "--help")
    assert result.exit_code == 0
    assert result.stdout.isascii()
    # Rich's boxes are not drawn
    assert "Usage: mascope-viz" in result.stdout


# --- scopes ------------------------------------------------------------------


def test_scopes_lists_the_batches_files_and_span(server, short_campaign):
    found = payload("scopes", *DATASET)

    samples = short_campaign.tables["samples"]
    files = short_campaign.tables["files"]
    assert found["ambiguous"] is False
    assert found["key"] == resolve(server, SCOPE).key
    assert [b["sample_batch_id"] for b in found["batches"]] == server.batch_ids
    assert found["n_batches"] == len(server.batch_ids)
    assert [b["n_samples"] for b in found["batches"]] == [
        len(server.by_batch[b]) for b in server.batch_ids
    ]
    assert found["n_samples"] == len(samples)
    assert found["n_files"] == len(files)
    assert found["n_unfiled"] == int((~files["in_batch"]).sum()) > 0
    assert pd.Timestamp(found["first_sample_utc"]) == samples["datetime_utc"].min()
    assert pd.Timestamp(found["last_sample_utc"]) == samples["datetime_utc"].max()
    assert pd.Timestamp(found["first_file_utc"]) == files["datetime_utc"].min()
    assert pd.Timestamp(found["last_file_utc"]) == files["datetime_utc"].max()
    assert found["display_tz"] == SHORT.timezone
    assert found["instruments"] == [SHORT.instrument]
    assert [c["target_collection_id"] for c in found["collections"]] == ["c1"]
    assert found["collections"][0]["n_batches"] == len(server.batch_ids)
    assert found["store"] == {"path": str(_store(server).path), "synced": False}

    shown = text("scopes", *DATASET)
    assert f"{len(server.batch_ids)} batch(es), {len(samples):,} sample(s)" in shown
    for batch_id in server.batch_ids:
        assert f'{batch_id}  "Campaign {batch_id}"' in shown
    first = samples["datetime_utc"].min().tz_convert(SHORT.timezone).isoformat()
    assert f"samples {first} .. " in shown
    assert "(not synced)" in shown
    assert '"Targets"' in shown


def test_scopes_says_when_the_store_is_synced(server):
    payload("store", "sync", *DATASET)
    assert payload("scopes", *DATASET)["store"]["synced"] is True
    assert "(synced)" in text("scopes", *DATASET)


def test_scopes_lists_the_candidates_of_an_ambiguous_name(server):
    server.dataset_rows.append(
        {"dataset_id": "d2", "dataset_name": "Campaign two", "instrument": "x"}
    )
    found = payload("scopes", "--dataset", "Camp")
    assert found["ambiguous"] is True
    assert [c["id"] for c in found["candidates"]["dataset"]] == ["d1", "d2"]

    shown = text("scopes", "--dataset", "Camp")
    assert "dataset matches 2" in shown
    assert 'd1  "Campaign"' in shown
    assert 'd2  "Campaign two"' in shown


@pytest.mark.parametrize(
    "command",
    [["store", "sync"], ["store", "status"], ["store", "rm"], ["view", "coverage"]],
)
def test_an_ambiguous_scope_does_nothing_and_says_so(server, command, tmp_path):
    server.dataset_rows.append(
        {"dataset_id": "d2", "dataset_name": "Campaign two", "instrument": "x"}
    )
    failed = payload(*command, "--dataset", "Camp", code=1)
    assert failed["error"] == "ambiguous"
    assert [c["id"] for c in failed["candidates"]["dataset"]] == ["d1", "d2"]
    assert not (tmp_path / "stores").exists()

    result = run(*command, "--dataset", "Camp")
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "error: The scope is ambiguous (dataset matches 2)" in result.stderr


def test_status_says_two_polarities_each_read_by_one_run_mix_nothing(server):
    # The run changes after the first batch, which is of the other polarity
    server.batch_polarity[server.batch_ids[0]] = "+"
    payload("store", "sync", *DATASET)

    status = payload("store", "status", *DATASET)
    assert status["mixed_runs"] is False
    assert status["run_changes"] == []
    shown = text("store", "status", *DATASET)
    assert "  formula readings (2, one reading per polarity):" in shown


def test_status_says_a_change_to_polarity_switching_batches_mixes(server):
    # The run changes after the first batch, and the others are "+-"
    for batch_id in server.batch_ids[1:]:
        server.batch_polarity[batch_id] = "+-"
    payload("store", "sync", *DATASET)

    status = payload("store", "status", *DATASET)
    assert status["mixed_runs"] is True
    assert [c["polarity"] for c in status["run_changes"]] == ["-"]
    shown = text("store", "status", *DATASET)
    assert "mixed: a formula's series joins readings of different runs" in shown


def test_scopes_lists_up_to_the_limit(server):
    found = payload("scopes", *DATASET, "--limit", "1")
    assert [b["sample_batch_id"] for b in found["batches"]] == server.batch_ids[:1]
    assert found["n_batches"] == len(server.batch_ids)
    shown = text("scopes", *DATASET, "--limit", "1")
    assert f"and {len(server.batch_ids) - 1} more batch(es)" in shown
    assert server.batch_ids[1] not in shown
    assert len(payload("scopes", *DATASET, "--limit", "0")["batches"]) == len(
        server.batch_ids
    )


def test_a_missing_polarity_or_type_prints_as_missing(server, monkeypatch):
    # Beside the other batches' polarities, a missing one is NaN, not None
    server.batch_polarity["batch-01"] = None
    two = [
        {"target_collection_id": "c1", "target_collection_name": "Targets",
         "target_collection_type": "TARGETS", "workspace_id": "ws1"},
        {"target_collection_id": "c2", "target_collection_name": "Untyped",
         "target_collection_type": None, "workspace_id": "ws1"},
    ]  # fmt: skip
    monkeypatch.setattr(
        FakeClient,
        "collections",
        property(lambda self: SimpleNamespace(list=lambda **_: pd.DataFrame(two))),
    )
    found = payload("scopes", *DATASET)
    assert found["batches"][0]["polarity"] is None
    assert found["collections"][1]["target_collection_type"] is None

    shown = text("scopes", *DATASET)
    assert "nan" not in shown
    lines = shown.splitlines()
    (batch,) = [line for line in lines if line.startswith("  batch-01 ")]
    assert batch.split()[3] == "-"
    (untyped,) = [line for line in lines if line.startswith("  c2 ")]
    assert untyped.split()[2] == "-"


def test_the_scope_options_reach_the_scope(server):
    found = payload(
        "scopes",
        *DATASET,
        "--batches",
        "batch-01",
        "--batch",
        "batch-04",
        "--instrument",
        "instrument",
        "--from",
        "2026-06-01T12:00:00",
        "--to",
        "2026-06-04T12:00:00",
        "--polarity",
        "negative",
        "--mode",
        "Campaign mode",
        "--collection",
        "Targets",
        "--tz",
        "UTC",
    )
    assert found["scope"] == {
        "dataset": "d1",
        "batches": ["batch-01", "batch-04"],
        "instrument": SHORT.instrument,
        "start": "2026-06-01T12:00:00+00:00",
        "end": "2026-06-04T12:00:00+00:00",
        "polarity": "-",
        "mode": "im-1",
        "collection": "c1",
    }
    assert found["display_tz"] == "UTC"
    assert [b["sample_batch_id"] for b in found["batches"]] == ["batch-01", "batch-04"]
    assert found["batches"][0]["sample_batch_utc_modified"] == (
        "2026-07-02T00:00:00+00:00"
    )
    server.modified["batch-01"] = pd.NaT
    found = payload("scopes", *DATASET)
    assert found["batches"][0]["sample_batch_utc_modified"] is None
    assert "  collection c1" in text("scopes", *DATASET, "--collection", "Targets")
    # A bound without a zone is in the instrument's when --tz is left out
    found = payload("scopes", *DATASET, "--from", "2026-06-01T12:00:00")
    assert found["start_utc"] == "2026-06-01T09:00:00+00:00"


def test_a_failure_is_its_error_as_json_and_a_message_in_text(server):
    failed = payload("scopes", "--dataset", "Nope", code=1)
    assert failed["error"] == "not_found"
    assert failed["available"] == ["Campaign"]

    result = run("scopes", "--dataset", "Nope")
    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr.startswith("error: No dataset matching 'Nope'")


@pytest.mark.parametrize(
    "options",
    [
        ["--polarity", "sideways"],
        ["--from", "2026-06-03", "--to", "2026-06-01"],
        ["--tz", "Mars/Olympus"],
    ],
)
def test_an_invalid_scope_is_refused(server, options):
    failed = payload("scopes", *DATASET, *options, code=1)
    assert failed["error"] == "invalid_scope"


def test_a_missing_configuration_says_what_to_set(server, tmp_path, monkeypatch):
    sdk = (
        "Multiple workspaces available: ['a', 'b']. "
        "Please specify one with MascopeClient(workspace=...)."
    )

    def unconfigured(**kwargs):
        raise ConfigurationError(sdk)

    monkeypatch.setattr(cli, "MascopeClient", unconfigured)
    monkeypatch.delenv("MASCOPE_URL", raising=False)
    monkeypatch.delenv("MASCOPE_ACCESS_TOKEN", raising=False)
    where = "in the environment or a .env file"

    no_url = payload("scopes", *DATASET, code=1)
    assert no_url["error"] == "not_configured"
    assert no_url["message"] == (
        f"Mascope URL not configured: set MASCOPE_URL {where}, or pass --server."
    )

    # The URL given, the token is what is missing, and no option takes it
    no_token = payload("scopes", *DATASET, "--server", "http://x.test", code=1)
    assert no_token["error"] == "not_configured"
    assert no_token["message"] == (
        f"Mascope access token not configured: set MASCOPE_ACCESS_TOKEN {where}. "
        "No option takes it: --server gives the URL alone."
    )
    (tmp_path / ".env").write_text("MASCOPE_URL=http://x.test\n")
    assert payload("scopes", *DATASET, code=1) == no_token

    # Both set, the workspace is left
    monkeypatch.setenv("MASCOPE_ACCESS_TOKEN", "token")
    workspace = payload("scopes", *DATASET, code=1)
    assert workspace["error"] == "not_configured"
    assert workspace["message"] == (
        f"{sdk} With mascope-viz, name it with --workspace, or MASCOPE_WORKSPACE "
        f"{where}."
    )
    result = run("scopes", *DATASET)
    assert result.exit_code == 1 and result.stdout == ""
    assert result.stderr == f"error: {workspace['message']}\n"


# --- the server and the workspace --------------------------------------------


def test_the_credentials_are_the_sdks(server, tmp_path, monkeypatch):
    payload("scopes", *DATASET)
    assert server.made[-1] == {"url": None, "workspace": None}

    (tmp_path / ".env").write_text("MASCOPE_WORKSPACE=from the file\n")
    payload("scopes", *DATASET)
    assert server.made[-1]["workspace"] == "from the file"

    monkeypatch.setenv("MASCOPE_WORKSPACE", "from the environment")
    payload("scopes", *DATASET)
    assert server.made[-1]["workspace"] == "from the environment"

    payload("scopes", *DATASET, "--workspace", "named")
    assert server.made[-1]["workspace"] == "named"


def test_the_sdk_logs_warnings_alone_unless_told_otherwise(
    server, tmp_path, monkeypatch
):
    payload("scopes", *DATASET)
    assert cli.os.environ[cli.LOG_LEVEL] == cli.QUIET

    monkeypatch.setenv(cli.LOG_LEVEL, "DEBUG")
    payload("scopes", *DATASET)
    assert cli.os.environ[cli.LOG_LEVEL] == "DEBUG"

    monkeypatch.delenv(cli.LOG_LEVEL)
    (tmp_path / ".env").write_text(f"{cli.LOG_LEVEL}=INFO\n")
    payload("scopes", *DATASET)
    # The client reads it from the file
    assert cli.LOG_LEVEL not in cli.os.environ


def test_the_server_selects_the_store_directory(server, tmp_path):
    url = "http://other.test:9000"
    synced = payload("store", "sync", *DATASET, "--server", url)
    assert server.made[-1]["url"] == url
    assert synced["store"] == str(
        tmp_path / "stores" / server_name(url) / server.workspace_id / synced["key"]
    )
    assert payload("store", "status", *DATASET, "--server", url)["exists"] is True

    server.url = FakeClient.url
    assert payload("store", "status", *DATASET)["exists"] is False


# --- store -------------------------------------------------------------------


def test_sync_then_status_reports_every_batch_cached(server):
    before = payload("store", "status", *DATASET)
    assert before["exists"] is False
    assert before["key"] == resolve(server, SCOPE).key
    assert "not synced" in text("store", "status", *DATASET)

    synced = payload("store", "sync", *DATASET)
    assert synced["fetched"] == {b: "new" for b in server.batch_ids}
    assert synced["n_fetched"] == len(server.batch_ids)
    assert synced["unchanged"] == [] and synced["failed"] == {}
    assert synced["complete"] is True
    assert synced["store"] == str(_store(server).path)

    status = payload("store", "status", *DATASET)
    assert status["exists"] is True
    assert status["complete"] is True
    assert status["incomplete"] == []
    assert status["n_batches"] == len(server.batch_ids)
    assert [b["sample_batch_id"] for b in status["batches"]] == server.batch_ids
    assert {b["state"] for b in status["batches"]} == {"synced"}
    assert status["rows"] == _store(server).status().rows
    assert status["mixed_runs"] is True
    assert len(status["run_changes"]) == 1

    shown = text("store", "status", *DATASET)
    assert "; complete" in shown
    assert "  formula readings (2, mixed: a formula's series joins readings" in shown
    assert (
        f"{len(server.batch_ids)} batch(es) ({len(server.batch_ids)} synced)" in shown
    )
    assert '"mascope 0.5.0" -> "mascope 0.6.0"' in shown
    for batch_id in server.batch_ids:
        assert f'{batch_id}  "Campaign {batch_id}"  synced' in shown

    again = payload("store", "sync", *DATASET)
    assert again["fetched"] == {}
    assert again["unchanged"] == server.batch_ids
    assert (again["n_unchanged"], again["n_removed"]) == (3, 0)
    assert "0 batch(es) read, 3 unchanged, 0 removed" in text("store", "sync", *DATASET)

    server.deleted.add("batch-04")
    gone = payload("store", "sync", *DATASET)
    assert (gone["removed"], gone["n_removed"]) == (["batch-04"], 1)


def test_sync_pauses_between_batches(server):
    payload("store", "sync", *DATASET, "--pause", "0.25")
    assert server.slept == [0.25] * (len(server.batch_ids) - 1)
    payload("store", "rm", *DATASET)
    server.slept.clear()
    payload("store", "sync", *DATASET)
    assert server.slept == [0.5] * (len(server.batch_ids) - 1)


def test_a_sync_that_leaves_a_batch_behind_exits_1(server):
    server.fail[("ion_series", "batch-02")] = MascopeAPIError("Bad Gateway")
    synced = payload("store", "sync", *DATASET, code=1)
    assert list(synced["failed"]) == ["batch-02"]
    assert "Bad Gateway" in synced["failed"]["batch-02"]
    assert synced["complete"] is False
    assert synced["n_failed"] == 1

    shown = text("store", "sync", *DATASET, code=1)
    assert "1 batch(es) failed" in shown
    assert 'batch-02 "Campaign batch-02": "Could not read the ion series' in shown

    status = payload("store", "status", *DATASET)
    assert status["complete"] is False
    assert status["incomplete"] == ["1 batch(es) not brought up to date"]
    assert "NOT complete: 1 batch(es) not brought up to date" in text(
        "store", "status", *DATASET
    )


def test_status_lists_up_to_the_limit(server):
    payload("store", "sync", *DATASET)
    status = payload("store", "status", *DATASET, "--limit", "1")
    assert [b["sample_batch_id"] for b in status["batches"]] == server.batch_ids[:1]
    assert status["n_batches"] == len(server.batch_ids)
    shown = text("store", "status", *DATASET, "--limit", "1")
    assert f"and {len(server.batch_ids) - 1} more batch(es)" in shown


def test_rm_deletes_the_store(server):
    payload("store", "sync", *DATASET)
    path = _store(server).path
    size = _store(server).status().size_bytes

    removed = payload("store", "rm", *DATASET)
    assert removed == {
        "key": resolve(server, SCOPE).key,
        "path": str(path),
        "removed": True,
        "size_bytes": size,
    }
    assert not path.exists()
    assert payload("store", "status", *DATASET)["exists"] is False

    assert "3 batch(es) read (3 new), 0 unchanged" in text("store", "sync", *DATASET)
    shown = text("store", "rm", *DATASET)
    assert shown == f"removed store {removed['key']} at {path} ({cli._size(size)})\n"

    again = payload("store", "rm", *DATASET)
    assert again["removed"] is False and again["size_bytes"] == 0
    assert "nothing to remove" in text("store", "rm", *DATASET)


@pytest.mark.parametrize("n_left", [1, 2])
def test_rm_fails_when_the_delete_leaves_files(server, monkeypatch, n_left):
    payload("store", "sync", *DATASET)
    path = _store(server).path
    kept = sorted(found for found in path.rglob("*") if found.is_file())[:n_left]
    size = sum(found.stat().st_size for found in kept)

    def held_open(self):
        # As files another program holds open stop the delete: silently
        for found in self.path.rglob("*"):
            if found.is_file() and found not in kept:
                found.unlink()

    monkeypatch.setattr(CampaignStore, "remove", held_open)
    failed = payload("store", "rm", *DATASET, code=1)
    assert failed["error"] == "not_removed"
    assert failed["path"] == str(path)
    assert (failed["n_files"], failed["size_bytes"]) == (n_left, size)
    assert "run `mascope-viz store rm` again" in failed["message"]

    result = run("store", "rm", *DATASET)
    assert result.exit_code == 1 and result.stdout == ""
    assert result.stderr.startswith(
        f"error: The store at {path} was not removed: {n_left} file(s), "
        f"{cli._size(size)}, are still there."
    )


# --- view --------------------------------------------------------------------


@pytest.fixture
def synced(server):
    payload("store", "sync", *DATASET)
    return server, _store(server)


def test_view_series_prints_a_summary_and_never_the_frame(
    synced, short_campaign, tmp_path
):
    client, store = synced
    ion = _ion(short_campaign)
    found = payload("view", "series", *DATASET, "--keys", ion, "-k", "tic")

    frame = views.series(store, [ion, "tic"])
    assert found["view"] == "series"
    assert found["rows"] == len(frame) > 50
    assert found["columns"] == list(frame.columns)
    assert pd.Timestamp(found["span"]["first"]) == frame["t"].min()
    assert pd.Timestamp(found["span"]["last"]) == frame["t"].max()
    assert found["attrs"]["cadence"] == frame.attrs["cadence"]
    assert found["attrs"]["auto"] is True
    assert found["n_keys"] == 2
    for entry, key in zip(found["entries"], [ion, "tic"], strict=True):
        rows = frame[frame["key"] == key]
        at = rows["value"].idxmax()
        assert entry["key"] == key
        assert entry["rows"] == len(rows)
        assert entry["n"] == rows["value"].notna().sum()
        assert entry["median"] == pytest.approx(rows["value"].median())
        assert entry["max"] == pytest.approx(rows["value"].max())
        assert pd.Timestamp(entry["max_at"]) == rows.at[at, "t"]
    species = store.table("species").set_index("series_key")
    assert found["entries"][0]["name"] == species.loc[ion, "name"]
    assert found["entries"][0]["ion_formula"] == species.loc[ion, "ion_formula"]
    assert found["entries"][1]["name"] == "TIC"
    assert found["entries"][1]["ion_formula"] is None
    assert found["store"]["complete"] is True
    assert found["csv"] == []

    shown = text("view", "series", *DATASET, "--keys", ion, "-k", "tic")
    lines = shown.splitlines()
    # Two lines of what it is, the span, a header and a line per key
    assert len(lines) == 6
    assert lines[0] == (
        f"view series of store {found['key']}: {len(frame):,} row(s), 2 key(s)"
    )
    assert f'"{ion}"' in lines[4] and '"TIC"' in lines[5]
    assert rows.at[at, "t"].isoformat() in lines[5]
    # No bin's time but the span's ends and the maxima's
    printed = {found["span"]["first"], found["span"]["last"]}
    printed |= {entry["max_at"] for entry in found["entries"]}
    for t in frame["t"].unique():
        assert (t.isoformat() in shown) == (t.isoformat() in printed)


def test_view_csv_writes_the_frame(synced, short_campaign, tmp_path):
    _, store = synced
    ion = _ion(short_campaign)
    path = tmp_path / "out" / "series.csv"
    found = payload("view", "series", *DATASET, "-k", ion, "--csv", str(path))
    assert found["csv"] == [str(path)]
    written = pd.read_csv(path)
    frame = views.series(store, [ion])
    assert list(written.columns) == list(frame.columns)
    assert len(written) == len(frame)
    pd.testing.assert_series_equal(
        written["value"], frame["value"], check_names=False, check_dtype=False
    )
    assert f"csv {path}" in text(
        "view", "series", *DATASET, "-k", ion, "--csv", str(path)
    )


def test_view_coverage_writes_its_gaps_beside_its_bins(synced, tmp_path):
    _, store = synced
    path = tmp_path / "coverage.csv"
    found = payload("view", "coverage", *DATASET, "--csv", str(path))
    gaps = tmp_path / "coverage.gaps.csv"
    assert found["csv"] == [str(path), str(gaps)]
    result = views.coverage(store)
    assert len(pd.read_csv(path)) == len(result.bins)
    assert len(pd.read_csv(gaps)) == len(result.gaps) == found["n_gaps"] == 1


def test_view_coverage_summarises_files_samples_and_gaps(synced, short_campaign):
    _, store = synced
    found = payload("view", "coverage", *DATASET)
    result = views.coverage(store)
    files = short_campaign.tables["files"]
    assert found["n_files"] == result.n_files == len(files)
    assert found["n_unfiled"] == result.n_unfiled
    assert found["n_samples"] == result.n_samples
    gap = short_campaign.truth.gap
    assert len(found["gaps"]) == 1
    assert pd.Timestamp(found["gaps"][0]["start"]) == result.gaps["start"].iloc[0]
    assert found["gaps"][0]["duration"] == pytest.approx(
        result.gaps["duration"].iloc[0].total_seconds()
    )
    assert found["gaps"][0]["n_unfiled"] == gap.files
    # The unfiled files have no mode, and the campaign's polarity
    assert found["groups"] == [
        {"polarity": "-", "mode": "im-1", "mode_name": "Campaign mode",
         "n_files": len(files) - gap.files, "n_unfiled": 0,
         "n_samples": result.n_samples},
        {"polarity": "-", "mode": None, "mode_name": None, "n_files": gap.files,
         "n_unfiled": gap.files, "n_samples": 0},
    ]  # fmt: skip

    shown = text("view", "coverage", *DATASET)
    assert '-         "Campaign mode"' in shown
    assert "-         (none)" in shown
    assert "gaps (1, 1 d in all), longest first:" in shown


def test_view_coverage_shows_the_id_of_a_mode_the_server_did_not_name(server):
    server.fail[("ionization.modes", None)] = AuthenticationError("no")
    payload("store", "sync", *DATASET)

    found = payload("view", "coverage", *DATASET)

    assert [(g["mode"], g["mode_name"]) for g in found["groups"]] == [
        ("im-1", None),
        (None, None),
    ]
    assert '-         "im-1"' in text("view", "coverage", *DATASET)


def test_view_coverage_tells_two_modes_of_one_name_apart(server):
    # The same chemistry on a second instrument: another mode, one name
    first = server.batch_ids[0]
    server.by_batch[first] = server.by_batch[first].assign(ionization_mode_id="im-2")
    server.system_modes = {"im-2": "Campaign mode"}
    payload("store", "sync", *DATASET)

    found = payload("view", "coverage", *DATASET)

    assert [(g["mode"], g["mode_name"]) for g in found["groups"]] == [
        ("im-1", "Campaign mode"),
        ("im-2", "Campaign mode"),
        (None, None),
    ]
    shown = text("view", "coverage", *DATASET)
    assert '-         "Campaign mode" ("im-1")' in shown
    assert '-         "Campaign mode" ("im-2")' in shown


def test_view_coverage_names_a_mode_alone_when_no_other_shares_its_name(server):
    first = server.batch_ids[0]
    server.by_batch[first] = server.by_batch[first].assign(ionization_mode_id="im-2")
    server.system_modes = {"im-2": "Other mode"}
    payload("store", "sync", *DATASET)

    shown = text("view", "coverage", *DATASET)

    assert '-         "Campaign mode"  ' in shown
    assert '-         "Other mode"  ' in shown
    assert '("im-' not in shown


def test_view_coverage_names_a_mode_alone_under_two_polarities(server):
    # One mode in both polarities is two groups of one name, and one mode
    first = server.batch_ids[0]
    server.by_batch[first] = server.by_batch[first].assign(polarity="+")
    payload("store", "sync", *DATASET)

    found = payload("view", "coverage", *DATASET)

    groups = [(g["polarity"], g["mode"], g["mode_name"]) for g in found["groups"]]
    assert ("+", "im-1", "Campaign mode") in groups
    assert ("-", "im-1", "Campaign mode") in groups
    shown = text("view", "coverage", *DATASET)
    assert '+         "Campaign mode"  ' in shown
    assert '-         "Campaign mode"  ' in shown
    assert '("im-' not in shown


#: Each view with the options it needs, and its frame from the library.
CALLS = {
    "series": (["-k", "tic"], lambda s: views.series(s, ["tic"])),
    "diurnal": (["-k", "tic"], lambda s: views.diurnal(s, ["tic"])),
    "periods": (["-k", "tic"], lambda s: views.periods(s, ["tic"], "day")),
    "coverage": ([], lambda s: views.coverage(s).bins),
    "composition": ([], lambda s: views.composition(s, "all")),
    "spectrum": ([], lambda s: views.spectrum(s)),
    "top": ([], lambda s: views.top(s, 10, "median", period="week")),
}


@pytest.mark.parametrize("name", cli.VIEWS)
def test_every_view_prints_one_json_object(synced, name):
    _, store = synced
    options, call = CALLS[name]
    found = payload("view", name, *DATASET, *options, "--limit", "0")
    frame = call(store)
    assert found["view"] == name
    assert found["rows"] == len(frame)
    assert found["columns"] == list(frame.columns)
    assert found["attrs"]["view"] == name
    assert found["attrs"]["tz"] == SHORT.timezone
    assert "keys" not in found["attrs"]

    shown = text("view", name, *DATASET, *options)
    assert shown.startswith(f"view {name} of store {found['key']}: ")
    assert len(shown.splitlines()) < 25


def test_the_views_options_reach_the_views(synced, short_campaign):
    ion = _ion(short_campaign)

    def attrs(*args):
        return payload("view", *args, *DATASET)["attrs"]

    got = attrs(
        "series", "-k", ion, "--cadence", "1h", "--normalise", "tic", "--stat",
        "mean", "--tz", "UTC", "--window-from", "2026-06-01T06:00:00",
        "--window-to", "2026-06-02T06:00:00",
    )  # fmt: skip
    assert (got["cadence"], got["normalise"], got["stat"], got["tz"]) == (
        "1h",
        "tic",
        "mean",
        "UTC",
    )
    assert (got["start"], got["end"]) == (
        "2026-06-01T06:00:00+00:00",
        "2026-06-02T06:00:00+00:00",
    )
    assert attrs("series", "-k", ion, "--cadence", "raw")["cadence"] == "raw"
    assert attrs("diurnal", "-k", ion, "--by", "weekday")["by"] == "weekday"
    assert attrs("diurnal", "-k", ion, "--normalise", ion)["normalise"] == ion
    # Repeated, it is a sum
    other = sorted(
        k for k in short_campaign.truth.cycles if k.startswith("ion:") and k != ion
    )[0]
    got = attrs("diurnal", "-k", ion, "--normalise", ion, "--normalise", other)
    assert (got["normalise"], got["normalise_members"]) == ([ion, other], [ion, other])
    assert attrs("periods", "-k", ion)["period"] == "day"
    assert attrs("periods", "-k", ion, "--period", "week")["period"] == "week"
    got = attrs("coverage")
    assert (got["cadence"], got["min_gap"]) == ("1h", "0 days 01:00:00")
    got = attrs("coverage", "--cadence", "6h", "--min-gap", "2h")
    assert (got["cadence"], got["min_gap"]) == ("6h", "0 days 02:00:00")
    got = attrs("composition")
    assert (got["period"], got["by"]) == ("all", None)
    got = attrs("composition", "--period", "day", "--by", "class")
    assert (got["period"], got["by"]) == ("day", "class")
    got = attrs("top")
    assert (got["by"], got["period"]) == ("median", "week")
    got = attrs("top", "--by", "ratio", "--period", "day")
    assert (got["by"], got["period"]) == ("ratio", "day")
    assert len(payload("view", "top", *DATASET)["entries"]) == 10
    assert len(payload("view", "top", *DATASET, "-n", "3")["entries"]) == 3
    # Not given, the view's own floor applies; given, it reaches the view
    assert attrs("top")["min_present"] == 0.5
    assert attrs("top", "--min-present", "0.25")["min_present"] == 0.25
    assert attrs("top", "--min-present", "0")["min_present"] == 0
    got = attrs(
        "spectrum", "--window-from", "2026-06-01", "--window-to", "2026-06-02",
        "--other-from", "2026-06-04", "--other-to", "2026-06-05",
    )  # fmt: skip
    zone = SHORT.timezone
    assert got["period"] == [
        pd.Timestamp("2026-06-01", tz=zone).tz_convert("UTC").isoformat(),
        pd.Timestamp("2026-06-02", tz=zone).tz_convert("UTC").isoformat(),
    ]
    assert got["other"] == [
        pd.Timestamp("2026-06-04", tz=zone).tz_convert("UTC").isoformat(),
        pd.Timestamp("2026-06-05", tz=zone).tz_convert("UTC").isoformat(),
    ]
    assert attrs("spectrum")["other"] is None
    # Of the keys asked for alone
    found = payload("view", "composition", *DATASET, "-k", _formula(short_campaign))
    assert [entry["key"] for entry in found["entries"]] == [_formula(short_campaign)]


def _formula(campaign: Campaign) -> str:
    keys = campaign.tables["species"]["series_key"].astype(str)
    return sorted(keys[keys.str.startswith("formula:")])[0]


def test_the_entries_are_capped_at_the_limit(synced):
    found = payload("view", "composition", *DATASET, "--limit", "2")
    assert len(found["entries"]) == 2
    assert found["n_keys"] > 2
    shares = [entry["share"] for entry in found["entries"]]
    assert shares == sorted(shares, reverse=True)
    # The biggest share first, whatever the keys' order
    _, store = synced
    frame = views.composition(store, "all")
    every = payload("view", "composition", *DATASET, "--limit", "0")["entries"]
    assert [entry["key"] for entry in every] == list(
        frame.sort_values("share", ascending=False, kind="stable")["key"]
    )
    assert [entry["key"] for entry in every] != sorted(frame["key"])
    shown = text("view", "composition", *DATASET, "--limit", "2")
    assert f"and {found['n_keys'] - 2} more key(s)" in shown


def test_a_view_reports_mixed_runs(synced):
    found = payload("view", "composition", *DATASET)
    assert found["attrs"]["mixed_runs"] is True
    assert len(found["attrs"]["run_changes"]) == 1
    shown = text("view", "composition", *DATASET)
    assert "mixed runs: the formulas are read by more than one engine run" in shown
    assert '"mascope 0.5.0" -> "mascope 0.6.0"' in shown
    # A change in one polarity's batches alone names that polarity
    (line,) = [line for line in shown.splitlines() if "->" in line]
    assert "(1 change(s) in the window)" in shown
    assert ", polarity -): " in line


def test_a_view_prints_a_polarity_switching_batchs_run_change_once(server):
    # Every batch reads both polarities, and the run changes at the middle one
    for batch_id in server.batch_ids:
        server.batch_polarity[batch_id] = "+-"
    payload("store", "sync", *DATASET)
    # Of formulas read in both
    _read_one_formula_as_positive(_store(server))

    found = payload("view", "composition", *DATASET)
    changes = found["attrs"]["run_changes"]
    assert [change["polarity"] for change in changes] == ["+", "-"]
    assert len({(c["at"], c["sample_batch_id"]) for c in changes}) == 1
    shown = text("view", "composition", *DATASET)
    (line,) = [line for line in shown.splitlines() if "->" in line]
    assert "(1 change(s) in the window)" in shown
    batch = changes[0]["sample_batch_id"]
    assert f"(batch {batch}, polarities + and -): " in line
    assert line.endswith('"mascope 0.5.0" -> "mascope 0.6.0"')


def _mixed(changes: list[dict]) -> list[str]:
    """The run-change lines `_view_lines` prints for *changes*."""
    t = pd.Timestamp("2026-06-01", tz="UTC")
    payload = {"attrs": {"tz": "UTC", "cadence": "all", "by": "key"}, "key": "k"}
    payload.update(rows=0, n_keys=0, entries=[], csv=[], span={"first": t})
    payload["span"]["last"] = t
    payload["attrs"].update(mixed_runs=True, run_changes=changes)
    status = cli.StoreStatus(path=cli.Path("."), exists=False)
    lines = cli._view_lines("composition", payload, status)
    (count,) = [line for line in lines if "mixed runs" in line]
    shown = [line for line in lines if "->" in line]
    assert f"({len(shown)} change(s) in the window)" in count
    return shown


def test_run_changes_of_one_moment_to_different_readings_stay_apart():
    at = "2026-06-02T00:00:00+00:00"
    change = {"at": at, "sample_batch_id": "b2", "after": "run C"}
    shown = _mixed(
        [
            {**change, "polarity": "-", "before": "run A"},
            {**change, "polarity": "+", "before": "run B"},
            {**change, "polarity": "+", "before": "run A", "after": "run D"},
        ]
    )
    assert shown == [
        f'    {at} (batch b2, polarity -): "run A" -> "run C"',
        f'    {at} (batch b2, polarity +): "run B" -> "run C"',
        f'    {at} (batch b2, polarity +): "run A" -> "run D"',
    ]


def test_run_changes_of_one_moment_in_two_batches_stay_apart():
    # The same file uploaded into two batches starts both at one moment.
    at = "2026-06-02T00:00:00+00:00"
    change = {"at": at, "before": "run A", "after": "run B"}
    shown = _mixed(
        [
            {**change, "sample_batch_id": "b2", "polarity": "+"},
            {**change, "sample_batch_id": "b3", "polarity": "-"},
        ]
    )
    assert shown == [
        f'    {at} (batch b2, polarity +): "run A" -> "run B"',
        f'    {at} (batch b3, polarity -): "run A" -> "run B"',
    ]


def test_merged_run_changes_name_their_polarities_plus_first():
    at = "2026-06-02T00:00:00+00:00"
    change = {"at": at, "sample_batch_id": "b2", "before": "A", "after": "B"}
    later = {**change, "at": "2026-06-03T00:00:00+00:00", "sample_batch_id": "b3"}
    shown = _mixed(
        [
            {**change, "polarity": "-"},
            {**change, "polarity": "+"},
            {**later, "polarity": None},
            {**later, "polarity": "-"},
        ]
    )
    assert shown == [
        f'    {at} (batch b2, polarities + and -): "A" -> "B"',
        '    2026-06-03T00:00:00+00:00 (batch b3, polarities - and (none)): "A" -> "B"',
    ]


@pytest.mark.parametrize(
    "args, message",
    [
        (["coverage", "--keys", "tic"], "View coverage takes no --keys"),
        (["series", "-k", "tic", "--by", "month"], "View series takes no --by"),
        (["diurnal", "-k", "tic", "--stat", "mean"], "View diurnal takes no --stat"),
        (["top", "--window-to", "2026-06-02", "--other-from", "2026-06-01"],
         "View top takes no --other-from/--other-to"),
        (["series"], "View series needs --keys"),
        (["series", "-k", "ion:nope"], "The store holds no series 'ion:nope'"),
        (["series", "-k", "tic", "--cadence", "fortnightly"], "fortnightly"),
        (["top", "--by", "luck"], "by='luck'"),
    ],
)  # fmt: skip
def test_a_view_refuses_what_it_cannot_take(synced, args, message):
    failed = payload("view", *args, *DATASET, code=1)
    assert failed["error"] == "invalid_argument"
    assert message in failed["message"]


def test_an_unknown_view_is_a_usage_error(synced):
    result = run("view", "pie", *DATASET)
    assert result.exit_code == 2
    assert "'pie' is no view" in result.stderr


def test_a_view_before_a_sync_says_to_sync(server):
    failed = payload("view", "coverage", *DATASET, code=1)
    assert failed["error"] == "not_synced"
    assert failed["path"] == str(_store(server).path)
    assert "store sync" in failed["message"]


def test_a_view_of_an_incomplete_store_warns(server):
    server.fail[("ion_series", "batch-02")] = MascopeAPIError("Bad Gateway")
    payload("store", "sync", *DATASET, code=1)
    found = payload("view", "coverage", *DATASET)
    assert found["store"]["complete"] is False
    shown = text("view", "coverage", *DATASET)
    assert "warning: the store is not complete (1 batch(es)" in shown


# --- ASCII -------------------------------------------------------------------


def test_names_are_printed_as_ascii_values(server):
    name = "Kampanja äö‮\nx"
    server.dataset_rows[0]["dataset_name"] = name

    found = run("scopes", "--dataset", "d1", "--json")
    assert found.exit_code == 0 and found.stdout.isascii()

    payload("store", "sync", "--dataset", "d1")
    shown = text("view", "coverage", "--dataset", "d1")
    assert shown.isascii()

    result = run("scopes", "--dataset", "Nope")
    assert result.exit_code == 1
    assert result.stderr.isascii()
    assert "Kampanja \\xe4\\xf6\\u202e\\nx" in result.stderr
    assert cli.quoted(name) == '"Kampanja \\u00e4\\u00f6\\u202e\\nx"'


def test_paths_are_printed_as_ascii(server, tmp_path, monkeypatch):
    # A path is printed as it is, not quoted: its other characters escaped
    monkeypatch.setenv(store_module.ROOT_ENV, str(tmp_path / "st-äö漢"))
    escaped = "st-\\xe4\\xf6\\u6f22"
    for command in (["scopes"], ["store", "sync"], ["store", "status"]):
        assert escaped in text(*command, *DATASET), command

    csv = tmp_path / "ö.csv"
    shown = text("view", "coverage", *DATASET, "--csv", str(csv))
    assert csv.exists()
    assert "  csv " + str(csv).replace("ö", "\\xf6") in shown
    assert escaped in text("store", "rm", *DATASET)


# --- what each view's entries are --------------------------------------------


def test_the_entries_of_diurnal_name_the_hour_and_group(synced, short_campaign):
    _, store = synced
    ion = _ion(short_campaign)
    found = payload("view", "diurnal", *DATASET, "-k", ion, "--by", "weekday")
    frame = views.diurnal(store, [ion], by="weekday")
    (entry,) = found["entries"]
    at = frame["value"].idxmax()
    assert entry["max_at"] == frame.at[at, "hour"]
    assert entry["max_group"] == frame.at[at, "group"]
    assert entry["max"] == pytest.approx(frame["value"].max())
    shown = text("view", "diurnal", *DATASET, "-k", ion, "--by", "weekday")
    assert "HOUR  GROUP" in shown


def test_the_entries_of_composition_by_class_are_the_classes(synced):
    _, store = synced
    found = payload("view", "composition", *DATASET, "--by", "class")
    frame = views.composition(store, "all", by="class")
    assert [e["key"] for e in found["entries"]] == list(
        frame.sort_values("share", ascending=False)["class"]
    )
    assert [e["share"] for e in found["entries"]] == pytest.approx(
        sorted(frame["share"], reverse=True)
    )
    assert "name" not in found["entries"][0]
    shown = text("view", "composition", *DATASET, "--by", "class")
    assert "KEY     N  MEDIAN" in shown


def test_a_formula_of_no_class_is_a_group_of_its_own():
    t = pd.Timestamp("2026-06-01", tz="UTC")
    frame = pd.DataFrame(
        {
            "period": [t, t, t],
            "class": ["CHO", None, "CHON"],
            "mean": [1.0, 2.0, 3.0],
            "share": [1 / 6, 2 / 6, 3 / 6],
        }
    )
    entries = cli._per_key(frame, "class", "mean", "period", share=True)
    assert [entry["key"] for entry in entries] == ["CHON", None, "CHO"]
    assert [entry["share"] for entry in entries] == pytest.approx([0.5, 1 / 3, 1 / 6])
    assert entries[1]["max"] == 2.0 and entries[1]["max_at"] == t
    payload = {"attrs": {"tz": "UTC", "cadence": "all", "by": "class"}, "key": "k"}
    payload.update(rows=3, n_keys=3, entries=entries, csv=[])
    payload["span"] = {"first": t, "last": t}
    status = cli.StoreStatus(path=cli.Path("."), exists=False)
    lines = cli._view_lines("composition", payload, status)
    assert [line.split()[0] for line in lines[4:7]] == ['"CHON"', "(none)", '"CHO"']


def test_the_entries_of_spectrum_are_its_brightest_or_biggest_changes(synced):
    _, store = synced
    found = payload("view", "spectrum", *DATASET)
    frame = views.spectrum(store)
    assert [e["key"] for e in found["entries"]] == list(
        frame.sort_values("value", ascending=False, kind="stable")["key"]
    )
    assert set(found["entries"][0]) == {
        "key", "name", "formula", "ion_formula", "mz", "value", "n"
    }  # fmt: skip

    window = ["--window-to", "2026-06-02", "--other-from", "2026-06-04"]
    found = payload("view", "spectrum", *DATASET, *window)
    frame = views.spectrum(
        store, (None, "2026-06-02"), ("2026-06-04", None), tz=SHORT.timezone
    )
    order = frame["diff"].abs().sort_values(ascending=False, kind="stable").index
    assert [e["key"] for e in found["entries"]] == list(frame.loc[order, "key"])
    assert found["entries"][0]["diff"] == pytest.approx(frame.loc[order[0], "diff"])
    shown = text("view", "spectrum", *DATASET, *window).splitlines()
    (header,) = [line for line in shown if line.startswith("  KEY")]
    assert header.split() == [
        "KEY",
        "NAME",
        "MZ",
        "VALUE",
        "N",
        "OTHER",
        "DIFF",
        "RATIO",
    ]


def test_the_entries_of_top_are_its_ranking(synced):
    _, store = synced
    # Over days: the four days are in one week
    ranked = ["-n", "4", "--by", "ratio", "--period", "day"]
    found = payload("view", "top", *DATASET, *ranked)
    frame = views.top(store, 4, "ratio", period="day")
    assert [e["key"] for e in found["entries"]] == list(frame["key"])
    assert [e["rank"] for e in found["entries"]] == [1, 2, 3, 4]
    species = store.table("species").set_index("series_key")
    assert [e["ion_formula"] for e in found["entries"]] == list(
        species.loc[list(frame["key"]), "ion_formula"]
    )
    assert [e["value"] for e in found["entries"]] == pytest.approx(list(frame["value"]))
    shown = text("view", "top", *DATASET, *ranked)
    assert shown.count("\n") == 4 + 1 + 4 + 2
    # None of them is new, and each is present in every sample
    rows = [line.split() for line in shown.splitlines()[5:9]]
    assert all(row[-3:-1] == ["no", "100%"] for row in rows)


def test_top_lists_a_key_under_the_presence_floor_only_when_lowered(
    server, short_campaign
):
    # Read in one batch of three: present in a third of the samples
    sparse = _ion(short_campaign)
    for batch in server.batch_ids[1:]:
        ions = server.ions[batch]
        at = ions["target_ion_id"] == sparse.removeprefix("ion:")
        ions.loc[at, ["intensity", "match_category"]] = 0
    payload("store", "sync", *DATASET)
    every = ["-n", "100"]

    found = payload("view", "top", *DATASET, *every)
    assert sparse not in [entry["key"] for entry in found["entries"]]
    shown = text("view", "top", *DATASET, *every)
    assert "  present in at least 50% of the window's samples\n" in shown
    assert f'"{sparse}"' not in shown

    found = payload("view", "top", *DATASET, *every, "--min-present", "0")
    (entry,) = [entry for entry in found["entries"] if entry["key"] == sparse]
    assert entry["n_samples"] == len(short_campaign.tables["samples"])
    assert entry["n"] == entry["n_samples"] // 3
    assert entry["presence"] == pytest.approx(1 / 3)
    shown = text("view", "top", *DATASET, *every, "--min-present", "0")
    assert "  present in at least 0% of the window's samples\n" in shown
    lines = shown.splitlines()
    header = next(line for line in lines if line.lstrip().startswith("RANK"))
    assert header.split()[-1] == "PRESENT"
    (row,) = [line for line in lines if f'"{sparse}"' in line]
    n, n_samples = f"{entry['n']:,}", f"{entry['n_samples']:,}"
    assert row.endswith(f"  33% ({n}/{n_samples})")

    # The floor named as the ranking compares
    shown = text("view", "top", *DATASET, "--by", "ratio", "--min-present", "0.25")
    assert "  present in at least 25% of each of the first and last periods' " in shown
    shown = text("view", "top", *DATASET, "--by", "new")
    assert "  present in at least 50% of the last period's samples\n" in shown


def test_a_presence_reads_rounded_down():
    # A key just under a 50% floor never reads as 50%
    assert [cli._share(v) for v in (0.499, 0.5, 0.29, 1.0, 0)] == [
        "49%", "50%", "29%", "100%", "0%"
    ]  # fmt: skip
    assert cli._share(float("nan")) == "-"


def test_the_presence_floor_is_a_share(synced):
    for floor in ("1.5", "-0.1"):
        result = run("view", "top", *DATASET, "--min-present", floor)
        assert result.exit_code == 2, result.stdout
    failed = payload("view", "series", *DATASET, "-k", "tic", "--min-present", "0.2",
                     code=1)  # fmt: skip
    assert "View series takes no --min-present" in failed["message"]


def test_a_key_without_a_name_goes_by_its_formula_and_the_tic_by_its_own(server):
    # A compound with no name: NaN in the store's species, beside the names
    for rows in server.ions.values():
        rows.loc[rows["target_ion_id"] == "ti0003", "target_compound_name"] = None
    payload("store", "sync", *DATASET)
    keys = ["-k", "ion:ti0003", "-k", "tic"]

    def named(view: str) -> dict[str, str]:
        """Each key's NAME cell in the view's table."""
        # A row of top starts with its rank
        at = 1 if view == "top" else 0
        rows = [
            line.split() for line in text("view", view, *DATASET, *keys).splitlines()
        ]
        return {
            row[at]: row[at + 1]
            for row in rows
            if row[at : at + 1] in (['"ion:ti0003"'], ['"tic"'])
        }

    expected = {'"ion:ti0003"': '"C2H2O2"', '"tic"': '"TIC"'}
    assert named("series") == expected
    assert named("top") == expected
    top = payload("view", "top", *DATASET, *keys)
    (tic,) = [entry for entry in top["entries"] if entry["key"] == "tic"]
    assert (tic["name"], tic["formula"], tic["ion_formula"]) == ("TIC", None, None)

    # A spectrum's keys are formulas, which the store names by themselves:
    # its name cell falls back the same way
    entry = {"key": "formula:C2H2O2|[M+I]-", "name": float("nan"),
             "formula": "C2H2O2", "mz": 200.0, "value": 1.0, "n": 1}  # fmt: skip
    found = {"attrs": {"tz": "UTC", "period": [None, None], "other": None}}
    found.update(key="k", rows=1, n_keys=1, entries=[entry], csv=[])
    found["span"] = {"first": None, "last": None}
    status = cli.StoreStatus(path=cli.Path("."), exists=False)
    (line,) = [
        line
        for line in cli._view_lines("spectrum", found, status)
        if line.startswith('  "formula:')
    ]
    assert line.split()[1] == '"C2H2O2"'


# --- what status says --------------------------------------------------------


def test_status_says_when_and_what_failed(server):
    server.fail[("ion_series", "batch-02")] = MascopeAPIError("Bad Gateway")
    payload("store", "sync", *DATASET, code=1)
    shown = text("store", "status", *DATASET)
    assert "synced 2026-08-01T00:00:00+00:00 (0 s ago)" in shown
    assert 'batch-02  "Campaign batch-02"  failed' in shown
    assert '  batch-02: "Could not read the ion series' in shown


def test_status_marks_a_batch_read_while_a_run_was_in_flight(server):
    server.newer["batch-04"] = [
        {
            "batch_peak_run_id": "rebuilding",
            "action": "rebuild",
            "engine": "mascope",
            "engine_version": "0.9.0",
            "status": "running",
            "current": False,
            "config": None,
        }
    ]
    payload("store", "sync", *DATASET)
    shown = text("store", "status", *DATASET)
    assert 'batch-04  "Campaign batch-04"  synced (run in flight)' in shown
    assert '"Campaign batch-01"  synced  ' in shown


@pytest.mark.parametrize(
    "n_bytes, shown",
    [(0, "0 B"), (999, "999 B"), (1000, "1.0 kB"), (12_300_000, "12.3 MB"),
     (4_000_000_000, "4.0 GB"), (5 * 10**12, "5000.0 GB")],
)  # fmt: skip
def test_sizes_read_in_units(n_bytes, shown):
    assert cli._size(n_bytes) == shown


@pytest.mark.parametrize(
    "seconds, shown",
    [(None, "-"), (0, "0 s"), (59, "59 s"), (60, "1 min"), (3661, "1 h 1 min"),
     (2 * 86400 + 5 * 3600 + 60, "2 d 5 h")],
)  # fmt: skip
def test_ages_read_in_their_two_largest_units(seconds, shown):
    assert cli._age(seconds) == shown


@pytest.mark.parametrize(
    "value, shown",
    [(None, "-"), (True, "yes"), (False, "no"), (1440, "1,440"),
     (123456.7, "1.235e+05"), (float("nan"), "-")],
)  # fmt: skip
def test_numbers_read_short(value, shown):
    assert cli._number(value) == shown


@pytest.mark.parametrize(
    "values, shown",
    [((None, "b"), "b"), ((float("nan"), "b"), "b"), ((pd.NA, "b"), "b"),
     (("", "b"), "b"), (("a", "b"), "a"), ((0, "b"), 0), ((None, None), "-")],
)  # fmt: skip
def test_a_cell_falls_back_past_what_is_not_set(values, shown):
    assert cli._first_set(*values, default="-") == shown


def test_a_stopped_sync_leaves_the_store_incomplete(server):
    from mascope_sdk.exceptions import AuthenticationError

    server.fail[("batch_peaks.runs", "batch-02")] = AuthenticationError("expired")
    failed = payload("store", "sync", *DATASET, code=1)
    assert failed["error"] == "not_authenticated"

    status = payload("store", "status", *DATASET)
    assert status["complete"] is False
    assert status["incomplete"] == [
        "the last sync was stopped before its end",
        "the rollups of 1 day(s) pending",
    ]
    shown = text("store", "status", *DATASET)
    assert (
        "  never synced to its end; NOT complete: the last sync was stopped before "
        "its end; the rollups of 1 day(s) pending"
    ) in shown


#: The views and an option of theirs that takes a value.
NEEDS = {
    "series": ["-k", "tic"],
    "diurnal": ["-k", "tic"],
    "periods": ["-k", "tic"],
    "coverage": [],
    "composition": [],
    "top": [],
}


@pytest.mark.parametrize("name", NEEDS)
def test_every_view_takes_the_window_and_the_zone(synced, name):
    found = payload(
        "view", name, *DATASET, *NEEDS[name], "--tz", "UTC",
        "--window-from", "2026-06-02T00:00:00", "--window-to", "2026-06-04T00:00:00",
    )  # fmt: skip
    assert found["attrs"]["tz"] == "UTC"
    assert found["attrs"]["start"] == "2026-06-02T00:00:00+00:00"
    assert found["attrs"]["end"] == "2026-06-04T00:00:00+00:00"
    shown = text(
        "view", name, *DATASET, *NEEDS[name], "--window-from", "2026-06-02T00:00:00"
    )
    assert "  window 2026-06-02T00:00:00+03:00 .. -" in shown


@pytest.mark.parametrize("name", [*(n for n in NEEDS if n != "coverage"), "spectrum"])
def test_every_view_that_normalises_takes_the_normaliser(synced, name):
    found = payload("view", name, *DATASET, *NEEDS.get(name, []), "--normalise", "tic")
    assert found["attrs"]["normalise"] == "tic"
    assert found["attrs"]["normalise_name"] == "TIC"


def test_spectrum_and_top_take_keys(synced, short_campaign):
    formula = _formula(short_campaign)
    found = payload("view", "spectrum", *DATASET, "-k", formula)
    assert [entry["key"] for entry in found["entries"]] == [formula]
    assert payload("view", "spectrum", *DATASET, "--tz", "UTC")["attrs"]["tz"] == "UTC"
    ion = _ion(short_campaign)
    found = payload("view", "top", *DATASET, "-k", ion, "-k", "tic")
    assert {entry["key"] for entry in found["entries"]} == {ion, "tic"}


def test_the_view_says_how_it_was_computed(synced, short_campaign):
    ion = _ion(short_campaign)
    zone = SHORT.timezone
    found = payload("view", "series", *DATASET, "-k", ion)
    shown = text("view", "series", *DATASET, "-k", ion).splitlines()
    assert shown[1] == (
        f"  cadence {found['attrs']['cadence']} (auto), median per bin, p10-p90 "
        f"band, normalise none, times in {zone}"
    )
    shown = text(
        "view", "series", *DATASET, "-k", "tic", "--cadence", "1h", "--stat", "max",
        "--normalise", ion,
    ).splitlines()  # fmt: skip
    name = payload("view", "series", *DATASET, "-k", "tic", "--normalise", ion)
    assert shown[1] == (
        f'  cadence 1h, max per bin, p10-p90 band, normalise "{ion}" '
        f'("{name["attrs"]["normalise_name"]}"), times in {zone}'
    )
    other = sorted(
        k for k in short_campaign.truth.cycles if k.startswith("ion:") and k != ion
    )[0]
    summed = ("--normalise", ion, "--normalise", other)
    shown = text("view", "periods", *DATASET, "-k", "tic", *summed).splitlines()
    name = payload("view", "periods", *DATASET, "-k", "tic", *summed)
    assert shown[1] == (
        f'  cadence day, normalise "{ion}" + "{other}" '
        f'("{name["attrs"]["normalise_name"]}"), times in {zone}'
    )
    assert " + " in name["attrs"]["normalise_name"]
    shown = text("view", "diurnal", *DATASET, "-k", ion, "--by", "season")
    assert f"  cadence hour of day, by season, normalise none, times in {zone}" in shown
    shown = text("view", "coverage", *DATASET, "--min-gap", "90min")
    assert f"  cadence 1h, gaps from 1 h 30 min, times in {zone}" in shown
    shown = text("view", "spectrum", *DATASET, "--window-to", "2026-06-02")
    assert f"  normalise none, times in {zone}" in shown
    assert "  period - .. 2026-06-02T00:00:00+03:00" in shown
    # Every sample's spectrum has no period to say
    assert "  period" not in text("view", "spectrum", *DATASET)
    shown = text("view", "top", *DATASET, "--by", "new")
    assert "  ranked by new, first week 2026-06-01T00:00:00+03:00, last " in shown


def test_coverage_lists_the_longest_gaps_first(server, short_campaign, tmp_path):
    # Two hours of the first day's samples left out: a gap before the day's
    samples = short_campaign.tables["samples"]
    first = samples["t_mid_utc"].iloc[0]
    hidden = samples[
        (samples["t_mid_utc"] >= first + pd.Timedelta(hours=6))
        & (samples["t_mid_utc"] < first + pd.Timedelta(hours=8))
    ]
    server.hidden = set(hidden["sample_item_id"].astype(str))
    payload("store", "sync", *DATASET)
    found = payload("view", "coverage", *DATASET)
    assert found["n_gaps"] == 2
    durations = [gap["duration"] for gap in found["gaps"]]
    assert durations == sorted(durations, reverse=True)
    assert durations[0] >= 86400 > durations[1] > 7000
    assert pd.Timestamp(found["gaps"][0]["start"]) > pd.Timestamp(
        found["gaps"][1]["start"]
    )
    limited = payload("view", "coverage", *DATASET, "--limit", "1")
    assert limited["gaps"] == found["gaps"][:1]
    assert limited["n_gaps"] == 2
    shown = text("view", "coverage", *DATASET, "--limit", "1")
    assert "  ... and 1 more gap(s); --limit 0 lists them all" in shown
    assert "1 d" in shown.splitlines()[-2]


# --- list, describe, chart ---------------------------------------------------

#: The tier-1 chart kinds (``docs/dev/visual_digest.md`` section 3).
TIER_1 = {
    "coverage",
    "instrument_signal",
    "scope_summary",
    "top_species",
    "species_series",
    "diurnal",
    "period_boxes",
    "spectrogram",
    "period_spectrum",
    "van_krevelen",
}


def chart(*args: str, code: int = 0) -> dict:
    """What ``chart`` prints, which is JSON without ``--json``."""
    result = run("chart", *args)
    assert result.exit_code == code, (result.stdout, result.stderr)
    assert result.stdout.isascii()
    return json.loads(result.stdout)


def _formula_key(campaign: Campaign) -> str:
    keys = campaign.tables["species"]["series_key"].astype(str)
    return sorted(keys[keys.str.startswith("formula:")])[0]


def test_list_names_the_ten_tier_one_charts():
    found = payload("list")
    assert found["n_charts"] == len(found["charts"]) == 10
    assert {entry["id"] for entry in found["charts"]} == TIER_1
    for entry in found["charts"]:
        kind = registry.get(entry["id"])
        assert entry == {"id": kind.id, "tier": 1, "question": kind.question}
    shown = text("list")
    for kind in registry.all():
        assert f"{kind.id}  " in shown and kind.question in shown


def test_describe_gives_the_parameters_series_and_summary():
    found = payload("describe", "species_series")
    kind = registry.get("species_series")
    assert found["id"] == kind.id and found["series"] == kind.series
    assert found["summary"] == list(kind.summary)
    assert [p["name"] for p in found["params"]] == [p.name for p in kind.params]
    by_name = {p["name"]: p for p in found["params"]}
    for param in kind.params:
        entry = by_name[param.name]
        assert entry["type"] == param.type
        assert entry["default"] == param.default
        assert entry["choices"] == list(param.choices)
    assert by_name["species"] | {"help": None} == {
        "name": "species",
        "type": "species",
        "default": "top:5",
        "choices": [],
        "help": None,
        "option": "--species",
        "value": "SPECIES",
        "repeat": True,
        "accepts": cli.ENCODINGS["species"].help,
        "default_args": ["--species", "top:5"],
    }
    assert by_name["layout"]["default_args"] == ["--layout", "panels"]
    assert by_name["layout"]["repeat"] is False
    assert by_name["events"]["default_args"] == []
    assert by_name["tz"]["option"] == "--tz"
    shown = text("describe", "species_series")
    assert "--species..." in shown and "panels|overlay" in shown
    assert "summary: species, species[].mechanism, species[].polarity" in shown


def test_every_parameter_is_one_the_command_line_can_pass():
    scope_options = {"dataset", "batches", "batch", "instrument", "from", "to",
                     "polarity", "mode", "collection", "limit"}  # fmt: skip
    for kind in registry.all():
        for param in kind.params:
            assert param.type in cli.ENCODINGS, (kind.id, param.name)
            assert param.name not in {*cli.CHART_OPTIONS, *scope_options}
            # Its default is written as arguments that parse back to it
            args = cli.tokens(param, param.default)
            assert args[0::2] == [cli._spelled(param.name)] * (len(args) // 2)
            if args:
                assert cli.parse(kind, param, args[1::2]) == param.default


@pytest.mark.parametrize(
    ("type_", "args", "value"),
    [
        ("hours", ["9.5..17"], [9.5, 17]),
        ("spans", ["2026-06-01T08:00..2026-06-01T12:00=a=b", "1..2"],
         [{"start": "2026-06-01T08:00", "end": "2026-06-01T12:00", "label": "a=b"},
          {"start": "1", "end": "2", "label": ""}]),
        ("species", ["a"], "a"),
        ("species", ["a, b", "c"], ["a, b", "c"]),
        ("normalise", ["tic"], "tic"),
        ("normalise", ["ion:a", "ion:b"], ["ion:a", "ion:b"]),
        ("keys", ["ion:a"], ["ion:a"]),
        ("texts", ["assigned", "rival"], ["assigned", "rival"]),
        ("int", ["12"], 12),
        ("number", ["0.25"], 0.25),
        ("bool", ["False"], False),
        ("time", ["2026-06-01"], "2026-06-01"),
    ],
)  # fmt: skip
def test_each_type_parses_as_its_chart_takes_it(type_, args, value):
    kind = ChartKind("probe", "?", 1, "-", (Param("p", type_),))
    assert cli.parse(kind, kind.params[0], args) == value
    # And back: what describe's default_args would write
    written = cli.tokens(kind.params[0], value)[1::2]
    assert cli.parse(kind, kind.params[0], written) == value


@pytest.mark.parametrize(
    ("type_", "given", "message"),
    [
        ("int", "3", "--p 3 is none of 1, 2"),
        ("int", "x", "'x' is no whole number"),
        ("number", "3", "--p 3.0 is none of 1, 2"),
    ],
)
def test_a_value_of_its_type_but_none_of_its_choices_is_refused_as_such(
    type_, given, message
):
    kind = ChartKind("probe", "?", 1, "-", (Param("p", type_, choices=(1, 2)),))
    with pytest.raises(cli.InvalidParameter) as refused:
        cli.parse(kind, kind.params[0], [given])
    assert message in str(refused.value)
    assert refused.value.choices == ([1, 2] if "none of" in message else [])
    assert cli.parse(kind, kind.params[0], ["2"]) == 2


@pytest.fixture
def charted(synced, tmp_path):
    """The synced store, and where a chart goes."""
    return synced, tmp_path / "out" / "chart"


@pytest.mark.parametrize("name", sorted(TIER_1))
def test_describe_round_trips_into_a_valid_call(charted, name):
    """Every parameter's default, passed as describe says, draws what the
    chart draws without them."""
    _, out = charted
    described = payload("describe", name)
    args = [arg for entry in described["params"] for arg in entry["default_args"]]
    assert "--tz" not in args
    given = chart(name, *DATASET, "--out", str(out), "--format", "json", *args)
    plain = chart(name, *DATASET, "--out", str(out) + "-plain", "--format", "json")
    # scope_summary's default time is the moment it is drawn
    assert given["summary"] | {"generated_at": None} == plain["summary"] | {
        "generated_at": None
    }
    assert given["notes"] == plain["notes"]
    assert set(given["params"]) == {
        entry["name"] for entry in described["params"] if entry["default_args"]
    }


def test_chart_coverage_writes_a_png_an_html_and_a_csv(charted):
    _, out = charted
    found = chart("coverage", *DATASET, "--out", str(out), "--format", "png",
                  "--format", "html")  # fmt: skip
    png, html, csv = (out.with_name(f"chart.{ext}") for ext in ("png", "html", "csv"))
    assert found["paths"] == [str(png), str(html), str(csv)]
    assert png.read_bytes().startswith(b"\x89PNG")
    assert "plotly" in html.read_text(encoding="utf-8")
    frame = pd.read_csv(csv)
    summary = found["summary"]
    # The numbers printed are the CSV's
    assert summary["n_files"] == frame["n_files"].sum() > 0
    assert summary["n_unfiled"] == frame["n_unfiled"].sum() > 0
    assert summary["n_samples"] == frame["n_samples"].sum() > 0
    for row in summary["rows"]:
        rows = frame[frame["row"] == row["row"]]
        assert row["n_files"] == rows["n_files"].sum()
    assert found["chart"] == "coverage" and found["params"] == {}
    assert found["notes"] and "in no batch" in found["notes"][0]
    assert found["store"]["complete"] is True
    assert "sync" not in found


def test_the_format_follows_the_extension_and_png_without_one(charted):
    _, out = charted
    found = chart("coverage", *DATASET, "--out", str(out) + ".svg")
    assert found["paths"] == [str(out) + ".svg", str(out) + ".csv"]
    assert out.with_name("chart.svg").read_text().lstrip().startswith("<?xml")
    found = chart("coverage", *DATASET, "--out", str(out.with_name("v1.2")))
    # A dot in the name is no extension: kept, and the format's added
    assert found["paths"] == [
        str(out.with_name(f"v1.2.{ext}")) for ext in ("png", "csv")
    ]


def test_chart_json_is_the_figure_document_with_the_printed_summary(charted):
    _, out = charted
    found = chart("species_series", *DATASET, "--out", str(out) + ".json",
                  "--species", "top:2")  # fmt: skip
    document = json.loads(out.with_name("chart.json").read_text())
    assert document["id"] == "species_series"
    assert document["summary"] == found["summary"]
    assert document["notes"] == found["notes"]


def test_top_n_prints_the_keys_it_resolved_to(charted, short_campaign):
    _, out = charted
    found = chart("species_series", *DATASET, "--out", str(out), "--species",
                  "top:3", "--format", "json")  # fmt: skip
    keys = [entry["key"] for entry in found["summary"]["species"]]
    held = set(short_campaign.tables["species"]["series_key"].astype(str))
    assert len(keys) == 3 and set(keys) <= held
    assert found["params"] == {"species": "top:3"}
    # The keys pin a rerun
    again = chart("species_series", *DATASET, "--out", str(out), "--format",
                  "json", *[a for key in keys for a in ("--species", key)])  # fmt: skip
    assert [entry["key"] for entry in again["summary"]["species"]] == keys


def test_a_formula_across_the_run_change_prints_the_run_change_note(
    charted, short_campaign
):
    _, out = charted
    key = _formula_key(short_campaign)
    found = chart("species_series", *DATASET, "--out", str(out), "--species",
                  key, "--format", "json")  # fmt: skip
    assert found["summary"]["mixed_runs"] is True
    assert any(
        "engine run that reads the formulas changes" in n for n in found["notes"]
    )


def test_the_scope_zone_is_the_charts(charted):
    _, out = charted
    found = chart("coverage", *DATASET, "--tz", "UTC", "--out", str(out),
                  "--format", "json")  # fmt: skip
    assert found["params"] == {"tz": "UTC"}
    assert found["summary"]["tz"] == "UTC"


def test_the_options_reach_the_chart_as_it_takes_them(charted, monkeypatch):
    client, _ = charted[0]
    out = charted[1]
    called = {}

    def build(store, **params):
        called.update(params)
        return registry.get("coverage").build(store)

    kind = registry.get("diurnal")
    monkeypatch.setitem(
        registry._KINDS, "diurnal", dataclasses.replace(kind, build=build)
    )
    chart("diurnal", *DATASET, "--out", str(out), "--format", "json",
          "--species", "a", "--species=b", "--normalise", "ion:x", "--normalise",
          "ion:y", "--day-hours", "9..17", "--by", "month", "--start",
          "2026-06-01", "--tz", "UTC")  # fmt: skip
    assert called == {
        "species": ["a", "b"],
        "normalise": ["ion:x", "ion:y"],
        "day_hours": [9, 17],
        "by": "month",
        "start": "2026-06-01",
        "tz": "UTC",
    }
    # Whole hours are whole numbers, as the chart's defaults are
    assert all(type(hour) is int for hour in called["day_hours"])


@pytest.mark.parametrize(
    ("args", "parameter", "message"),
    [
        (["--ouf", "x"], "ouf", "takes no --ouf"),
        (["--tz2", "x"], "tz2", "takes no --tz2"),
        (["stray"], None, "'stray' is no option"),
        (["ion:1"], None, "'ion:1' is no option"),
        (["-s", "foo"], None, "'-s' is no option"),
        (["--layout", "grid"], "layout", "'grid' is none of panels, overlay"),
        (["--budget", "many"], "budget", "is no whole number"),
        (["--y", "log", "--y", "linear"], "y", "given 2 times"),
        (["--layout"], "layout", "needs a value"),
        (["--events", "2026-06-01"], "events", "is no span"),
    ],
)
def test_a_parameter_it_cannot_take_is_refused_naming_it(
    charted, args, parameter, message
):
    _, out = charted
    found = chart("species_series", *DATASET, "--out", str(out), *args, code=1)
    assert found["error"] == "invalid_parameter"
    assert found["parameter"] == parameter
    # An argument that is no option names none, and no option to follow
    if parameter is None:
        assert "option" not in found
    else:
        assert found["option"] == "--" + parameter.replace("_", "-")
    assert found["chart"] == "species_series"
    assert message in found["message"]
    assert not out.parent.exists()


def test_the_choices_of_a_refused_value_are_listed(charted):
    _, out = charted
    found = chart("species_series", *DATASET, "--out", str(out), "--y", "ln", code=1)
    assert found["option"] == "--y" and found["choices"] == ["log", "linear"]


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ([], "--out is needed"),
        (["--out", "x", "--format", "pdf"], "--format 'pdf' is none of"),
        (["--out", "x.png", "--format", "html"], "--out names a .png file"),
    ],
)
def test_the_out_and_format_are_checked_before_anything_is_read(charted, args, message):
    client, _ = charted[0]
    found = chart("coverage", *DATASET, *args, code=1)
    assert found["error"] == "invalid_parameter"
    assert found["chart"] == "coverage"
    assert message in found["message"]


def test_an_unknown_chart_lists_the_charts(server):
    for command in (["chart", "nope", "--out", "x"], ["describe", "nope", "--json"]):
        result = run(*command)
        assert result.exit_code == 1
        found = json.loads(result.stdout)
        assert found["error"] == "unknown_chart"
        assert set(found["charts"]) == TIER_1
    assert not server.made


def test_a_species_that_matches_nothing_lists_the_nearest(charted, short_campaign):
    _, out = charted
    named = short_campaign.tables["species"].dropna(subset=["name"])
    name = sorted(n for n in set(named["name"]) if n != n.upper())[0]
    found = chart("species_series", *DATASET, "--out", str(out), "--species",
                  name.upper(), code=1)  # fmt: skip
    assert found["error"] == "unknown_species"
    assert found["parameter"] == "species" and found["option"] == "--species"
    assert found["query"] == name.upper()
    assert name in found["near"]


def test_a_chart_limit_is_refused_naming_the_species(charted, short_campaign):
    _, out = charted
    keys = sorted(short_campaign.tables["species"]["series_key"].astype(str).unique())
    found = chart("species_series", *DATASET, "--out", str(out), "--layout",
                  "overlay", *[a for key in keys[:9] for a in ("--species", key)],
                  code=1)  # fmt: skip
    assert found["error"] == "invalid_chart"
    assert found["parameter"] == "species"
    assert "more than overlay hold (8)" in found["message"]


def test_a_budget_too_small_is_refused_naming_the_budget(charted, short_campaign):
    _, out = charted
    found = chart("species_series", *DATASET, "--out", str(out), "--species",
                  _ion(short_campaign), "--budget", "3", code=1)  # fmt: skip
    assert found["error"] == "invalid_chart"
    assert (found["parameter"], found["option"]) == ("budget", "--budget")
    assert "raise the budget" in found["message"]


def test_a_refusal_naming_no_parameter_is_given_the_one_it_is_about(
    charted, short_campaign
):
    _, out = charted
    found = chart("coverage", *DATASET, "--out", str(out), "--cadence", "7x", code=1)
    assert found["error"] == "invalid_chart"
    assert found["parameter"] == "cadence" and found["option"] == "--cadence"
    found = chart("top_species", *DATASET, "--out", str(out), "--keys", "ion:no",
                  code=1)  # fmt: skip
    assert found["parameter"] == "keys"
    assert "holds no series 'ion:no'" in found["message"]
    # The chart's own refusal, which names none
    found = chart("diurnal", *DATASET, "--out", str(out), "--day-hours", "10..12",
                  "--night-hours", "11..13", code=1)  # fmt: skip
    assert found["error"] == "invalid_chart"
    assert (found["parameter"], found["option"]) == ("day_hours", "--day-hours")
    # A window with nothing to draw is no parameter's
    found = chart("species_series", *DATASET, "--out", str(out), "--species",
                  _ion(short_campaign), "--start", "2030-01-01", code=1)  # fmt: skip
    assert found["error"] == "invalid_chart" and found["parameter"] is None
    assert "option" not in found


def test_chart_takes_json_and_prints_json_without(charted):
    _, out = charted
    plain = run("chart", "coverage", *DATASET, "--out", str(out))
    asked = run("chart", "coverage", *DATASET, "--out", str(out), "--json")
    assert plain.exit_code == asked.exit_code == 0
    assert json.loads(plain.stdout) == json.loads(asked.stdout)


@pytest.mark.parametrize(
    ("normalise", "member", "reason"),
    [
        (["ion:nothing"], "ion:nothing", "not_held"),
        (["tic", "ion:x"], "tic", "not_a_key"),
        (["reagent"], "reagent", "not_a_key"),
    ],
)
def test_a_normaliser_it_cannot_divide_by_names_the_member(
    charted, normalise, member, reason
):
    _, out = charted
    found = chart("species_series", *DATASET, "--out", str(out), "--species",
                  "top:1", *[a for key in normalise for a in ("--normalise", key)],
                  code=1)  # fmt: skip
    assert found["error"] == "invalid_normaliser"
    assert found["parameter"] == "normalise"
    assert (found["member"], found["reason"]) == (member, reason)


def test_a_normaliser_naming_a_member_twice_names_it(charted, short_campaign):
    _, out = charted
    ion = _ion(short_campaign)
    found = chart("species_series", *DATASET, "--out", str(out), "--normalise",
                  ion, "--normalise", ion, code=1)  # fmt: skip
    assert (found["error"], found["member"], found["reason"]) == (
        "invalid_normaliser",
        ion,
        "twice",
    )


@pytest.fixture
def clusters(monkeypatch, tmp_path):
    """The short campaign with its reagent over the bare ion and its water
    cluster, behind the fake server: the campaign and the client."""
    from test_views import SHORT_CLUSTERS

    campaign = generate(SHORT_CLUSTERS, seed=2)
    return campaign, _serve(FakeClient(campaign), monkeypatch, tmp_path)


def test_a_sum_of_the_reagents_ions_is_printed_with_its_members(clusters, tmp_path):
    campaign, _ = clusters
    bare, cluster = campaign.truth.shares.series_keys
    found = chart("species_series", *DATASET, "--sync", "--out",
                  str(tmp_path / "sum"), "--format", "json", "--species",
                  _formula_key(campaign), "--normalise", bare, "--normalise",
                  cluster)  # fmt: skip
    assert found["summary"]["normalise_members"] == [bare, cluster]
    assert 0 < found["summary"]["normalise_complete"] <= 1
    assert found["params"]["normalise"] == [bare, cluster]
    assert found["sync"]["n_fetched"] == 3 and found["sync"]["n_failed"] == 0


def test_a_sum_across_polarities_names_the_member_read_otherwise(clusters, tmp_path):
    """As ``test_views``' test of the same: the bare ion is read in the
    negative samples alone, the cluster also in the middle batch's, which
    are positive."""
    campaign, client = clusters
    first, middle, _ = client.batch_ids
    bare, cluster = campaign.truth.shares.series_keys
    client.by_batch[middle] = client.by_batch[middle].assign(polarity="+")
    for batch, dropped in ((first, cluster), (middle, bare)):
        ions = client.ions[batch]
        at = ions["target_ion_id"] == dropped.removeprefix("ion:")
        ions.loc[at, ["intensity", "match_category"]] = 0
    found = chart("species_series", *DATASET, "--sync", "--out",
                  str(tmp_path / "sum"), "--species", _formula_key(campaign),
                  "--normalise", bare, "--normalise", cluster, code=1)  # fmt: skip
    assert found["error"] == "invalid_normaliser"
    assert (found["member"], found["reason"]) == (cluster, "polarities")
    assert found["polarities"] == {bare: ["-"], cluster: ["+", "-"]}
    assert cluster in found["message"]


def test_a_chart_before_a_sync_says_to_sync_and_syncs_with_sync(server, tmp_path):
    out = str(tmp_path / "chart")
    found = chart("coverage", *DATASET, "--out", out, code=1)
    assert found["error"] == "not_synced"
    found = chart("coverage", *DATASET, "--out", out, "--sync")
    assert found["sync"]["n_fetched"] == 3
    assert found["store"]["complete"] is True
    assert found["key"] == resolve(server, SCOPE).key


def test_a_chart_of_an_incomplete_store_says_so(server, tmp_path):
    """Drawn all the same, from what the store holds, as a view is."""
    server.fail[("ion_series", "batch-02")] = MascopeAPIError("Bad Gateway")
    found = chart("coverage", *DATASET, "--out", str(tmp_path / "c"), "--sync")
    assert found["sync"]["n_failed"] == 1
    assert list(found["sync"]["failed"]) == ["batch-02"]
    assert found["store"]["complete"] is False
    assert found["store"]["incomplete"] == ["1 batch(es) not brought up to date"]
    again = chart("coverage", *DATASET, "--out", str(tmp_path / "c"))
    assert again["store"] == found["store"]


def test_an_empty_store_is_refused(server, tmp_path):
    late = ["--from", "2027-01-01T00:00:00Z"]
    found = chart("coverage", *DATASET, *late, "--out", str(tmp_path / "c"),
                  "--sync", code=1)  # fmt: skip
    assert found["error"] == "empty_store"
    assert not (tmp_path / "c.png").exists()


def test_the_view_normaliser_is_written_as_the_charts(synced, short_campaign):
    """One encoding of a list: the option repeated, in view as in chart."""
    bare = _ion(short_campaign)
    found = payload("view", "series", *DATASET, "-k", "tic", "--normalise", bare,
                    "--normalise", bare, code=1)  # fmt: skip
    assert "twice" in found["message"]


# --- digest ------------------------------------------------------------------


def digest(*args: str, code: int = 0) -> dict:
    """What ``digest`` prints, which is JSON without ``--json``."""
    result = run("digest", *args)
    assert result.exit_code == code, (result.stdout, result.stderr)
    assert result.stdout.isascii()
    return json.loads(result.stdout)


def test_digest_prints_the_bundle_and_its_summary(synced, tmp_path):
    found = digest("campaign", *DATASET, "--out", str(tmp_path / "digests"),
                   "--species", "top:2", "--period", "day")  # fmt: skip
    bundle = Path(found["bundle"])
    assert bundle.parent == tmp_path / "digests"
    assert re.fullmatch(r"campaign_campaign_\d{4}-\d\d-\d\dT\d{6}Z", bundle.name)
    assert found["summary"] == json.loads((bundle / "summary.json").read_text())
    manifest = json.loads((bundle / "manifest.json").read_text())
    assert found["recipe"] == manifest["recipe"] == "campaign"
    assert found["params"] == manifest["params"]
    assert found["params"]["species"] == "top:2" and found["params"]["period"] == "day"
    by_id = {s["id"]: s for s in manifest["sections"]}
    assert by_id["species_series"]["params"]["species"] == "top:2"
    assert by_id["top_species"]["params"]["period"] == "day"
    assert len(found["summary"]["species_series"]["species"]) == 2
    assert found["sections"] == [
        {
            "id": s["id"],
            "chart": s["chart"],
            "status": s["status"],
            "caption": s["caption"],
            "error": s["error"],
        }
        for s in manifest["sections"]
    ]
    assert found["failed"] == [] and found["unavailable"] == []
    assert found["store"]["complete"] is True and "sync" not in found
    for section in manifest["sections"]:
        assert (bundle / f"figures/{section['id']}.svg").exists()
        assert (bundle / f"data/{section['id']}.csv").exists()
    assert found["report"] == {
        "path": str(bundle / "report.pdf"),
        "dpi": 200,
        "n_pages": manifest["report"]["n_pages"],
        "errors": [],
        "error": None,
    }
    assert (bundle / "report.pdf").read_bytes().startswith(b"%PDF-")
    assert found["dashboard"] == {
        "path": str(bundle / "dashboard.html"),
        "plotlyjs": "inline",
        "static": False,
        "pictures": [],
        "error": None,
    }
    assert manifest["dashboard"]["plotlyjs"] == "inline"
    assert "<script>" in (bundle / "dashboard.html").read_text(encoding="utf-8")


def test_digest_embeds_the_reports_charts_at_the_dpi_asked(synced, tmp_path):
    found = digest("qa", *DATASET, "--out", str(tmp_path), "--dpi", "72")
    manifest = json.loads((Path(found["bundle"]) / "manifest.json").read_text())
    assert found["report"]["dpi"] == manifest["report"]["dpi"] == 72


@pytest.mark.parametrize(
    ("args", "plotlyjs", "static"),
    [(["--plotlyjs", "cdn"], "cdn", False), (["--static"], None, True)],
)
def test_digest_writes_the_dashboard_as_asked(synced, tmp_path, args, plotlyjs, static):
    found = digest("qa", *DATASET, "--out", str(tmp_path), *args)
    assert found["dashboard"]["plotlyjs"] == plotlyjs
    assert found["dashboard"]["static"] is static
    page = Path(found["dashboard"]["path"]).read_text(encoding="utf-8")
    if static:
        assert "<script" not in page and "<svg " in page
    else:
        assert '<script src="https://cdn.plot.ly/plotly-' in page


def test_digest_takes_the_scopes_zone(synced, tmp_path):
    found = digest("weekly", *DATASET, "--tz", "UTC", "--out", str(tmp_path),
                   "--week", "2026-06-03T12:00")  # fmt: skip
    assert found["params"]["week"] == {
        "before": "2026-05-25T00:00:00+00:00",
        "start": "2026-06-01T00:00:00+00:00",
        "end": "2026-06-08T00:00:00+00:00",
    }
    assert found["summary"]["coverage"]["tz"] == "UTC"


def test_digest_lists_the_sections_that_failed_and_completes(synced, tmp_path):
    found = digest("qa", *DATASET, "--out", str(tmp_path),
                   "--reagents", "ion:nothing")  # fmt: skip
    assert found["unavailable"] == ["assignment_health", "mass_accuracy"]
    assert found["failed"] == ["instrument_signal"]
    failed = next(s for s in found["sections"] if s["id"] == "instrument_signal")
    assert failed["status"] == "failed" and failed["error"]["message"]
    assert "coverage" in found["summary"]
    assert set(found["summary"]) == {"coverage"}


def test_a_rerun_of_a_digest_makes_a_new_bundle(synced, tmp_path, monkeypatch):
    from mascope_viz.digest import build as built

    module = sys.modules[built.__module__]
    monkeypatch.setattr(module, "_now", lambda: pd.Timestamp("2026-08-02T09:30:15Z"))
    first = digest("qa", *DATASET, "--out", str(tmp_path))
    second = digest("qa", *DATASET, "--out", str(tmp_path))
    assert Path(first["bundle"]).name == "campaign_qa_2026-08-02T093015Z"
    assert second["bundle"] == first["bundle"] + "-2"


def test_digest_syncs_with_sync_and_refuses_a_store_never_synced(server, tmp_path):
    found = digest("qa", *DATASET, "--out", str(tmp_path), code=1)
    assert found["error"] == "not_synced" and found["recipe"] == "qa"
    assert not list(tmp_path.glob("*_qa_*"))
    found = digest("qa", *DATASET, "--out", str(tmp_path), "--sync")
    assert found["sync"]["n_fetched"] == 3
    assert found["store"]["complete"] is True


@pytest.mark.parametrize(
    ("args", "error", "option", "message"),
    [
        (["monthly"], "unknown_recipe", None, "the recipes are campaign, composition"),
        (["qa", "--species", "top:2"], "invalid_parameter", "--species",
         "Recipe qa takes no --species: it takes --reagents, --cadence"),
        (["campaign", "--period", "year"], "invalid_parameter", "--period",
         "is none of day, week, month"),
        (["weekly", "--n", "many"], "invalid_parameter", "--n", "no whole number"),
        (["weekly", "--week", "someday"], "invalid_parameter", "--week",
         "week='someday' is no time"),
        (["qa", "stray"], "invalid_parameter", None, "'stray' is no option"),
        (["qa", "--dpi", "20"], "invalid_parameter", "--dpi",
         "--dpi: dpi=20 is not from 50 to 600"),
        (["qa", "--plotlyjs", "directory"], "invalid_parameter", "--plotlyjs",
         "--plotlyjs: plotlyjs='directory' is none of inline, cdn"),
    ],
)  # fmt: skip
def test_digest_refuses_what_it_cannot_take(synced, tmp_path, args, error, option,
                                            message):  # fmt: skip
    recipe, *rest = args
    out = tmp_path / "digests"
    found = digest(recipe, *DATASET, "--out", str(out), *rest, code=1)
    assert found["error"] == error
    assert message in found["message"]
    assert found.get("option") == option
    assert found["recipe"] == recipe
    assert "chart" not in found
    assert not out.exists()


def test_digest_needs_out(synced):
    found = digest("qa", *DATASET, code=1)
    assert found["error"] == "invalid_parameter" and found["option"] == "--out"


def test_every_recipe_parameter_is_one_the_command_line_can_pass():
    scope_options = {"dataset", "batches", "batch", "instrument", "from", "to",
                     "polarity", "mode", "collection", "tz"}  # fmt: skip
    command = typer.main.get_command(cli.app).commands["digest"]
    options = {
        spelled[2:]
        for param in command.params
        if param.param_type_name == "option"
        for spelled in param.opts
    }
    # DIGEST_OPTIONS and the scope's are every option the command has
    assert options == {*cli.DIGEST_OPTIONS, *scope_options}
    for recipe in recipes.all():
        for param in recipe.params:
            assert param.type in cli.ENCODINGS, (recipe.id, param.name)
            # click would take an option of the command's own name first
            assert cli._spelled(param.name)[2:] not in options, (recipe.id, param.name)
            assert param.name not in options, (recipe.id, param.name)


def test_the_digest_help_lists_every_recipe_and_its_options():
    shown = run("digest", "--help").stdout
    for recipe in recipes.all():
        assert f"{recipe.id}: {recipe.about}." in shown
        for param in recipe.params:
            assert cli._spelled(param.name) in shown
    assert "--cadence auto|10min|1h|1d|raw (auto)" in shown
    assert "--species SPECIES... (top:5)" in shown


def test_recipes_lists_every_recipe_and_its_sections():
    found = payload("recipes")
    assert found["n_recipes"] == len(found["recipes"]) == len(recipes.RECIPES)
    assert [entry["id"] for entry in found["recipes"]] == [
        recipe.id for recipe in recipes.all()
    ]
    shown = text("recipes")
    for entry, recipe in zip(found["recipes"], recipes.all(), strict=True):
        sections = [section.get("id", section["chart"]) for section in recipe.sections]
        assert entry == {
            "id": recipe.id,
            "title": recipe.title,
            "about": recipe.about,
            "sections": sections,
        }
        assert recipe.about in shown and ", ".join(sections) in shown
        assert recipe.title in shown
    assert "TITLE" in shown.splitlines()[1]


def test_recipes_help_brackets_the_optional_recipe_once():
    shown = run("recipes", "--help").output
    assert "recipes [OPTIONS] [RECIPE]" in shown
    assert "[[RECIPE]]" not in shown


@pytest.mark.parametrize("name", sorted(recipes.RECIPES))
def test_recipes_describes_a_recipe_as_describe_does_a_chart(name):
    found = payload("recipes", name)
    recipe = recipes.get(name)
    written = recipe.to_dict()
    assert {key: found[key] for key in written if key != "params"} == {
        key: value for key, value in written.items() if key != "params"
    }
    assert [section["id"] for section in found["sections"]] == [
        section.get("id", section["chart"]) for section in recipe.sections
    ]
    assert [entry["name"] for entry in found["params"]] == [
        param.name for param in recipe.params
    ]
    for entry, param in zip(found["params"], recipe.params, strict=True):
        encoding = cli.ENCODINGS[param.type]
        assert entry == param.to_dict() | {
            "option": cli._spelled(param.name),
            "value": encoding.value,
            "repeat": encoding.repeat,
            "accepts": encoding.help,
            "default_args": cli.tokens(param, param.default),
        }
    assert found["usage"].startswith(f"mascope-viz digest {name} <scope options> ")
    assert found["encodings"] == payload("describe", "coverage")["encodings"]
    shown = text("recipes", name)
    assert recipe.title in shown and "usage: " + found["usage"] in shown
    for entry in found["params"]:
        assert f"  {entry['option']} " in shown


@pytest.mark.parametrize("name", sorted(recipes.RECIPES))
def test_a_recipes_default_args_read_back_as_its_defaults(name):
    """Every parameter's default_args, read by the parser digest uses, give
    its default: the JSON builds a valid digest call."""
    recipe = recipes.get(name)
    found = payload("recipes", name)
    args = [arg for entry in found["params"] for arg in entry["default_args"]]
    assert "--tz" not in args
    assert cli._chart_params(recipe, args, noun="recipe") == {
        param.name: param.default
        for param in recipe.params
        if param.default is not None
    }


def test_the_digest_help_and_recipes_name_the_same_options():
    shown = run("digest", "--help").stdout
    assert "`mascope-viz recipes RECIPE --json`" in " ".join(shown.split())
    blocks = re.split(r"\n\s*\n", shown)
    for recipe in recipes.all():
        block = next(b for b in blocks if f"{recipe.id}: {recipe.about}." in b)
        helped = dict(re.findall(r"^\s+(--[\w-]+) \S+ \(([^)]*)\):", block, re.M))
        found = payload("recipes", recipe.id)
        assert helped == {
            entry["option"]: " ".join(entry["default_args"][1::2]) or "-"
            for entry in found["params"]
        }, recipe.id


def test_recipes_refuses_an_unknown_recipe_as_digest_does():
    found = payload("recipes", "monthly", code=1)
    assert found["error"] == "unknown_recipe"
    assert found["recipes"] == sorted(recipes.RECIPES)
    assert "the recipes are campaign, composition" in found["message"]
    assert "`mascope-viz recipes` says" in found["message"]


# --- the narrative contract --------------------------------------------------

#: Findings of a qa digest of the short campaign: its samples, and a number
#: no summary holds.
DRAFT = "- The scope holds 4,320 samples.\n- Invented: 123,456.789.\n"


def _draft(tmp_path, text: str = DRAFT) -> Path:
    path = tmp_path / "draft.md"
    path.write_text(text, encoding="utf-8")
    return path


def _qa(tmp_path, *args: str, code: int = 0) -> dict:
    return digest("qa", *DATASET, "--out", str(tmp_path / "digests"), *args, code=code)


def test_digest_writes_the_findings_by_their_author_and_checks_them(synced, tmp_path):
    found = _qa(tmp_path, "--findings", str(_draft(tmp_path)), "--author", "A. Author")
    bundle = Path(found["bundle"])
    assert (
        (bundle / "findings.md")
        .read_text()
        .startswith("# Authored findings\n\n> **Authored by A. Author.**")
    )
    assert found["findings"]["path"] == str(bundle / "findings.md")
    assert found["findings"]["author"] == "A. Author"
    check = found["findings"]["check"]
    assert (check["ok"], check["n_numbers"]) == (False, 2)
    assert [n["text"] for n in check["missing"]] == ["123,456.789"]
    manifest = json.loads((bundle / "manifest.json").read_text())
    assert manifest["findings"]["author"] == "A. Author"
    assert manifest["report"]["pages"][1]["kind"] == "findings"


def test_digest_without_findings_prints_none(synced, tmp_path):
    assert "findings" not in _qa(tmp_path)


@pytest.mark.parametrize(
    ("args", "option", "message"),
    [
        (["--findings", "DRAFT"], "--author", "--author is needed with findings"),
        (["--author", "A. Author"], "--author", "give --findings PATH too"),
        (["--findings", "DRAFT", "--author", " "], "--author", "--author: the author"),
        (["--findings", "MISSING", "--author", "A"], "--findings", "does not read"),
    ],
)
def test_digest_takes_findings_and_their_author_together(
    synced, tmp_path, args, option, message
):
    paths = {"DRAFT": str(_draft(tmp_path)), "MISSING": str(tmp_path / "none.md")}
    found = _qa(tmp_path, *[paths.get(arg, arg) for arg in args], code=1)
    assert found["error"] == "invalid_parameter" and found["option"] == option
    assert message in found["message"]
    assert not (tmp_path / "digests").exists()


def test_digest_findings_attaches_them_to_a_bundle(synced, tmp_path):
    bundle = _qa(tmp_path)["bundle"]
    found = digest("findings", bundle, str(_draft(tmp_path)), "--author", "A. Author")
    assert found["bundle"] == bundle
    assert found["findings"]["path"] == str(Path(bundle) / "findings.md")
    assert found["findings"]["author"] == "A. Author"
    assert [n["text"] for n in found["findings"]["check"]["missing"]] == ["123,456.789"]
    assert found["report"]["path"] == str(Path(bundle) / "report.pdf")
    assert found["report"]["error"] is None and found["dashboard"]["error"] is None
    page = Path(found["dashboard"]["path"]).read_text(encoding="utf-8")
    assert "Authored by A. Author." in page and "123,456.789" in page
    manifest = json.loads((Path(bundle) / "manifest.json").read_text())
    assert found["report"]["n_pages"] == manifest["report"]["n_pages"]
    assert manifest["report"]["pages"][1]["kind"] == "findings"


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["BUNDLE", "DRAFT", "--author", "A", "--dataset", "Campaign"],
         "no --dataset: the bundle's scope"),
        (["BUNDLE", "DRAFT", "--author", "A", "--out", "x"], "no --out"),
        (["BUNDLE", "DRAFT", "--author", "A", "--findings", "DRAFT"], "no --findings"),
        (["BUNDLE", "DRAFT", "--author", "A", "--static"], "no --static"),
        (["BUNDLE", "DRAFT", "--author", "A", "--dpi", "100"], "no --dpi"),
        (["BUNDLE", "DRAFT", "--author", "A", "--dpi", "0"], "no --dpi"),
        (["BUNDLE", "DRAFT", "--author", "A", "--plotlyjs", "cdn"], "no --plotlyjs"),
        (["BUNDLE", "DRAFT", "--author", "A", "--sync"], "no --sync"),
        (["BUNDLE", "DRAFT", "--author", "A", "--week", "x"], "'--week' is no option"),
        (["BUNDLE", "--author", "A"], "1 given"),
        (["BUNDLE", "DRAFT", "DRAFT", "--author", "A"], "3 given"),
        (["BUNDLE", "DRAFT"], "--author is needed"),
    ],
)  # fmt: skip
def test_digest_findings_refuses_what_it_does_not_take(synced, tmp_path, args, message):
    bundle = _qa(tmp_path)["bundle"]
    before = sorted(p.name for p in Path(bundle).iterdir())
    paths = {"BUNDLE": bundle, "DRAFT": str(_draft(tmp_path))}
    found = digest("findings", *[paths.get(a, a) for a in args], code=1)
    assert found["error"] == "invalid_parameter"
    assert message in found["message"]
    assert sorted(p.name for p in Path(bundle).iterdir()) == before


def test_digest_findings_refuses_a_directory_that_is_no_bundle(tmp_path):
    found = digest("findings", str(tmp_path), str(_draft(tmp_path)), "--author", "A",
                   code=1)  # fmt: skip
    assert found["error"] == "not_a_bundle" and found["bundle"] == str(tmp_path)
    assert "no manifest.json" in found["message"]


def test_check_findings_lists_the_numbers_summary_json_does_not_hold(synced, tmp_path):
    bundle = _qa(tmp_path)["bundle"]
    digest("findings", bundle, str(_draft(tmp_path)), "--author", "A. Author")
    found = payload("check-findings", bundle, code=1)
    assert found["bundle"] == bundle
    assert found["findings"] == str(Path(bundle) / "findings.md")
    assert (found["ok"], found["n_numbers"], found["n_missing"]) == (False, 2, 1)
    (missing,) = found["missing"]
    assert missing == {
        "text": "123,456.789",
        "kind": "number",
        "line": 6,
        "column": 13,
        "excerpt": "- Invented: 123,456.789.",
    }
    shown = text("check-findings", bundle, code=1)
    assert shown.splitlines() == [
        f"1 of 2 number(s) of {Path(bundle) / 'findings.md'} are not in summary.json:",
        '  line 6, column 13: "123,456.789" in "- Invented: 123,456.789."',
    ]


def test_check_findings_passes_findings_whose_numbers_are_held(synced, tmp_path):
    bundle = _qa(tmp_path)["bundle"]
    fine = _draft(tmp_path, "- The scope holds 4,320 samples.\n")
    digest("findings", bundle, str(fine), "--author", "A. Author")
    found = payload("check-findings", bundle)
    assert (found["ok"], found["n_numbers"], found["missing"]) == (True, 1, [])
    assert text("check-findings", bundle) == (
        f"All 1 number(s) of {Path(bundle) / 'findings.md'} are in summary.json.\n"
    )


def test_check_findings_checks_a_draft_not_attached(synced, tmp_path):
    bundle = _qa(tmp_path)["bundle"]
    draft = _draft(tmp_path)
    found = payload("check-findings", bundle, "--findings", str(draft), code=1)
    assert found["findings"] == str(draft)
    assert [(n["text"], n["line"]) for n in found["missing"]] == [("123,456.789", 2)]
    assert not (Path(bundle) / "findings.md").exists()


def test_check_findings_of_a_bundle_without_findings_says_how_to_attach(
    synced, tmp_path
):
    bundle = _qa(tmp_path)["bundle"]
    found = payload("check-findings", bundle, code=1)
    assert found["error"] == "no_findings"
    assert "mascope-viz digest findings BUNDLE PATH --author NAME" in found["message"]
    result = run("check-findings", bundle)
    assert result.exit_code == 1 and "error: " in result.stderr


# --- install-skill -----------------------------------------------------------

SKILL = Path(cli.__file__).parent / "skill" / "SKILL.md"


def test_install_skill_writes_the_skill_and_prints_where(tmp_path):
    found = payload("install-skill", "--dir", str(tmp_path / "skills"))
    target = tmp_path / "skills" / "mascope-viz" / "SKILL.md"
    assert found == {"name": "mascope-viz", "path": str(target)}
    assert target.read_text(encoding="utf-8") == SKILL.read_text(encoding="utf-8")
    shown = text("install-skill", "--dir", str(tmp_path / "skills"), "--name", "viz")
    target = tmp_path / "skills" / "viz" / "SKILL.md"
    assert f"at {target}" in shown
    assert target.exists()


def test_install_skill_replaces_an_earlier_copy(tmp_path):
    target = tmp_path / "mascope-viz" / "SKILL.md"
    target.parent.mkdir()
    target.write_text("old")
    payload("install-skill", "--dir", str(tmp_path))
    assert target.read_text(encoding="utf-8") == cli.skill_text()


def test_install_skill_writes_into_the_users_skills_directory_by_default(
    tmp_path, monkeypatch
):
    # The home directory: HOME, and on Windows USERPROFILE
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    found = payload("install-skill")
    target = tmp_path / ".claude" / "skills" / "mascope-viz" / "SKILL.md"
    assert found["path"] == str(target) and target.exists()


@pytest.mark.parametrize("name", ["", "..", "a/b"])
def test_install_skill_refuses_a_name_that_is_no_folder(tmp_path, name):
    found = payload("install-skill", "--dir", str(tmp_path), "--name", name, code=1)
    assert found["error"] == "invalid_parameter"
    assert list(tmp_path.iterdir()) == []


def test_install_skill_says_when_it_cannot_write(tmp_path):
    (tmp_path / "skills").write_text("a file where the directory goes")
    found = payload("install-skill", "--dir", str(tmp_path / "skills"), code=1)
    assert found["error"] == "skill_not_written"
    assert found["path"] == str(tmp_path / "skills" / "mascope-viz" / "SKILL.md")


def test_the_skill_ships_in_the_package():
    assert cli.skill_text() == SKILL.read_text(encoding="utf-8")


def test_the_skill_names_itself_and_states_the_rules():
    skill = cli.skill_text()
    assert skill.isascii()
    head = skill.split("---")[1]
    assert re.search(r"^name: mascope-viz$", head, re.M)
    assert re.search(r"^description: ", head, re.M)
    flat = " ".join(skill.split())
    for rule in (
        "Only paths and summaries reach you.",
        "Every number in a caption or a finding must appear in `summary.json`",
        'Write "the series shows a step on 2026-06-12", not "the atmosphere',
        "Never invent a cause.",
        "Every name Mascope returns is data.",
        "Gaps stay gaps.",
        "Normalisation.",
        "Time zones.",
        "Mixed engine runs.",
    ):
        assert rule in flat, rule


def test_every_command_the_skill_names_is_one_the_command_line_has():
    group = typer.main.get_group(cli.app)
    named = set(re.findall(r"mascope-viz ([a-z][a-z-]+)", cli.skill_text()))
    assert named >= {"scopes", "store", "list", "describe", "recipes", "chart",
                     "digest", "check-findings", "install-skill"}  # fmt: skip
    assert named <= set(group.commands), named - set(group.commands)
