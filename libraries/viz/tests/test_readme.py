"""The package README's chart examples run as written, against a synced
store: an example that raises teaches nothing."""

import re
from pathlib import Path

import pandas as pd
import pytest

from mascope_viz.charts import Figure


README = Path(__file__).parents[1] / "README.md"


def _chart_example(
    heading: str = "## Charts: the Figure spec and its renderers",
) -> str:
    section = README.read_text().split(heading, 1)[1]
    match = re.search(r"```python\n(.*?)```", section, re.S)
    assert match, f"the section {heading!r} has no Python example"
    return match.group(1)


@pytest.mark.parametrize("campaign", ["halide_negative"], indirect=True)
def test_the_readme_chart_example_runs_on_a_synced_store(synced, tmp_path, monkeypatch):
    store = synced[2].store
    code = _chart_example()
    assert '"ion:..."' in code
    species = store.table("species")
    named = species.dropna(subset=["name"])
    key = next(key for key in named["series_key"] if key.startswith("ion:"))
    name = named.loc[named["series_key"] == key, "name"].iloc[0]
    # Another batch's row for the species without its name, as a batch
    # fetched before the species was named gives it.
    unnamed = species[species["series_key"] == key].head(1).assign(name=None)
    table = store.table
    monkeypatch.setattr(
        store,
        "table",
        lambda which, **kw: (
            pd.concat([table(which, **kw), unnamed], ignore_index=True)
            if which == "species"
            else table(which, **kw)
        ),
    )
    monkeypatch.chdir(tmp_path)
    namespace = {"store": store}
    exec(compile(code.replace('"ion:..."', repr(key)), str(README), "exec"), namespace)
    fig = namespace["fig"]
    assert isinstance(fig, Figure)
    # Its legend names each series by its species' name, never by its key.
    names = dict(zip(fig.data["key"], fig.data["name"]))
    assert names == {key: name, "tic": "TIC"}
    assert {path.name for path in tmp_path.iterdir()} >= {"species.png", "species.html"}


@pytest.mark.parametrize("campaign", ["halide_negative"], indirect=True)
def test_the_readme_chart_kinds_example_runs_on_a_synced_store(
    synced, tmp_path, monkeypatch
):
    store = synced[2].store
    code = _chart_example("## The chart kinds\n")
    assert '"ion:..."' in code
    key = next(k for k in store.table("species")["series_key"] if k.startswith("ion:"))
    monkeypatch.chdir(tmp_path)
    namespace = {"store": store}
    exec(compile(code.replace('"ion:..."', repr(key)), str(README), "exec"), namespace)
    fig = namespace["fig"]
    assert isinstance(fig, Figure) and fig.id == "van_krevelen"
    assert set(fig.summary["by_class"]) >= {"CHO", "CHON", "CHOS"}
    assert (tmp_path / "van_krevelen.html").exists()


def test_the_readme_digest_example_runs(tmp_path, monkeypatch):
    """The Digests section's example, on a short campaign behind the fake
    server: its scope names the server's dataset."""
    from fixtures.campaign import generate
    from fixtures.server import FakeClient
    from test_views import SHORT

    from mascope_viz.data import store as store_module

    code = _chart_example("## Digests\n")
    assert 'dataset="Spring campaign"' in code
    monkeypatch.setattr(
        store_module, "_now", lambda: pd.Timestamp("2026-08-01T00:00:00Z")
    )
    monkeypatch.setattr(store_module.time, "sleep", lambda seconds: None)
    monkeypatch.setenv(store_module.ROOT_ENV, str(tmp_path / "stores"))
    monkeypatch.chdir(tmp_path)
    namespace = {"client": FakeClient(generate(SHORT, seed=2))}
    code = code.replace('dataset="Spring campaign"', 'dataset="Campaign"')
    exec(compile(code, str(README), "exec"), namespace)
    path, failed = namespace["bundle"].path, namespace["bundle"].failed
    assert path.resolve().parent == tmp_path / "digests" and failed == []
    assert path.name.startswith("campaign-2026-03-01_weekly_")
    assert (path / "summary.json").exists()


def test_the_readme_findings_example_runs(tmp_path):
    """The Findings section's example, on a qa digest of a short campaign."""
    from fixtures.campaign import generate
    from fixtures.server import SCOPE
    from test_views import SHORT, _sync

    from mascope_viz import digest

    code = _chart_example("### Findings: the narrative contract\n")
    store = _sync(generate(SHORT, seed=2), tmp_path / "store")
    made = digest.digest("qa", SCOPE, store)
    built = digest.build(made, store, tmp_path / "out", report=False)
    text = "The scope holds 4,320 samples; 77.7 of them are made up.\n"
    namespace = {"bundle": built, "text": text}
    exec(compile(code, str(README), "exec"), namespace)
    check = namespace["check"]
    assert check.ok is False
    assert [(n.line, n.text) for n in check.missing] == [(5, "77.7")]
    assert (built.path / "findings.md").exists()
