"""
Digests (``docs/dev/visual_digest.md``, section 2.6): the model, the
captions, the four recipes and the bundle :func:`mascope_viz.digest.build`
writes, on the synthetic month (:mod:`fixtures.campaign`).

The ``campaign`` bundle is drawn once for the module: every tier-1 chart in
three files takes most of a minute on the month.
"""

import dataclasses
import datetime
import importlib
import json
import re
import shutil
import subprocess

import numpy as np
import pandas as pd
import pytest
from fixtures.server import SCOPE
from test_views import _sync

from mascope_viz import digest, render
from mascope_viz.charts import Figure, registry
from mascope_viz.data.scope import Scope
from mascope_viz.data.store import CampaignStore
from mascope_viz.digest import findings, recipes
from mascope_viz.digest.model import MISSING, Cover, Digest, Section, caption, slug
from mascope_viz.errors import InvalidChart


# The module: the package's ``build`` is the function of that name
build_module = importlib.import_module("mascope_viz.digest.build")

#: The moment the module's digests are made.
NOW = pd.Timestamp("2026-08-02T09:30:15Z")

#: The fixture's display zone.
ZONE = "Europe/Helsinki"

TIER_1 = sorted(kind.id for kind in registry.all() if kind.tier == 1)


@pytest.fixture(scope="module")
def month(halide_campaign, tmp_path_factory):
    """The halide month, synced."""
    return _sync(halide_campaign, tmp_path_factory.mktemp("store"))


@pytest.fixture(scope="module")
def campaign_bundle(month, tmp_path_factory):
    made = recipes.digest("campaign", SCOPE, month)
    return digest.build(made, month, tmp_path_factory.mktemp("out"), now=NOW)


def _small(**kwargs) -> Digest:
    """A digest of two quick sections."""
    sections = kwargs.pop(
        "sections",
        [
            Section("coverage", {}, "{n_files} files"),
            Section("scope_summary", {}, "{n_samples} samples"),
        ],
    )
    return Digest(SCOPE, sections, Cover("A digest"), **kwargs)


def _json(path):
    return json.loads(path.read_text())


# --- the campaign bundle -----------------------------------------------------


def test_the_campaign_recipe_draws_every_tier_1_chart(campaign_bundle):
    manifest = campaign_bundle.manifest
    assert len(TIER_1) == 10
    assert sorted(s["chart"] for s in manifest["sections"]) == TIER_1
    assert all(s["status"] == "drawn" for s in manifest["sections"])
    assert campaign_bundle.failed == campaign_bundle.unavailable == []
    # In the note's order, the scope on the cover
    order = [s["id"] for s in manifest["sections"]]
    assert order[:3] == ["scope_summary", "coverage", "instrument_signal"]
    assert order[-1] == "top_species"
    assert manifest["cover"] == {
        "title": "Campaign digest",
        "about": recipes.RECIPES["campaign"]["about"],
        "section": "scope_summary",
    }


def test_every_figure_is_written_in_both_forms_with_its_frame(campaign_bundle):
    path = campaign_bundle.path
    for section in campaign_bundle.manifest["sections"]:
        id_ = section["id"]
        assert section["files"] == [
            f"figures/{id_}.png",
            f"figures/{id_}.svg",
            f"figures/{id_}.html",
            f"figures/{id_}.json",
            f"data/{id_}.csv",
        ]
        assert (path / f"figures/{id_}.png").read_bytes().startswith(b"\x89PNG")
        # The Figure's document, which the report is drawn again from
        document = Figure.from_json((path / f"figures/{id_}.json").read_bytes())
        assert document == campaign_bundle.figures[id_]
        assert b"<svg" in (path / f"figures/{id_}.svg").read_bytes()[:400]
        page = (path / f"figures/{id_}.html").read_text(encoding="utf-8")
        assert f'id="figure-{id_}"' in page
        # plotly.js once, beside the figures, so they open offline
        assert '<script charset="utf-8" src="plotly.min.js"></script>' in page
        assert not pd.read_csv(path / f"data/{id_}.csv").empty
    assert (path / "figures/plotly.min.js").stat().st_size > 1_000_000
    assert sorted(p.name for p in path.iterdir()) == [
        "dashboard.html",
        "data",
        "figures",
        "manifest.json",
        "report.pdf",
        "summary.json",
    ]
    assert campaign_bundle.manifest["files"] == [
        "summary.json",
        "manifest.json",
        "figures/plotly.min.js",
        "dashboard.html",
        "report.pdf",
    ]


@pytest.mark.skipif(shutil.which("pdftotext") is None, reason="no poppler")
def test_the_report_lists_the_dashboard_written_before_it(campaign_bundle):
    text = subprocess.run(
        ["pdftotext", "-layout", str(campaign_bundle.path / "report.pdf"), "-"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    appendix = text.split("\f")[-2]
    assert "Appendix: the data files" in appendix
    assert "dashboard.html" in appendix


def test_summary_json_is_each_charts_summary_and_the_csv_its_frame(
    campaign_bundle, month
):
    path = campaign_bundle.path
    summary = _json(path / "summary.json")
    assert summary == campaign_bundle.summary
    assert list(summary) == [s["id"] for s in campaign_bundle.manifest["sections"]]
    for section in campaign_bundle.manifest["sections"]:
        fig = registry.get(section["chart"]).build(month, **section["params"])
        assert summary[section["id"]] == json.loads(json.dumps(fig.summary))
        written = pd.read_csv(path / f"data/{section['id']}.csv")
        expected = fig.data.copy()
        assert list(written.columns) == list(expected.columns)
        assert len(written) == len(expected)


def test_summary_json_numbers_equal_the_csvs(campaign_bundle):
    path = campaign_bundle.path
    summary = _json(path / "summary.json")

    def csv(id_):
        return pd.read_csv(path / f"data/{id_}.csv")

    coverage = csv("coverage")
    for field in ("n_files", "n_unfiled", "n_samples"):
        assert summary["coverage"][field] == coverage[field].sum() > 0
    assert summary["scope_summary"]["n_samples"] == coverage["n_samples"].sum()

    series = csv("species_series")
    for entry in summary["species_series"]["species"]:
        values = series.loc[series["key"] == entry["key"], "value"]
        assert entry["median"] == pytest.approx(values.median())
        assert entry["max"] == pytest.approx(values.max())
        assert entry["n_present"] == values.notna().sum()

    top = csv("top_species")
    for listed in ("median", "ratio"):
        rows = top[top["list"] == listed].sort_values("rank")
        entries = summary["top_species"][listed]
        assert [e["key"] for e in entries] == list(rows["key"])
        assert [e[listed] for e in entries] == pytest.approx(list(rows[listed]))

    van_krevelen = csv("van_krevelen")
    assert summary["van_krevelen"]["n_points"] == len(van_krevelen)
    assert summary["van_krevelen"]["n_hollow"] == van_krevelen["hollow"].sum()

    spectrum = csv("period_spectrum")
    assert (
        summary["period_spectrum"]["n_peaks"] == (spectrum["part"] == "spectrum").sum()
    )

    grid = csv("spectrogram")
    assert summary["spectrogram"]["n_rows"] == grid["mz"].nunique()
    assert summary["spectrogram"]["n_cells"] == grid["value"].notna().sum()


def test_every_caption_is_filled_from_its_summary(campaign_bundle):
    summary = campaign_bundle.summary
    for section in campaign_bundle.manifest["sections"]:
        written = recipes.RECIPES["campaign"]["sections"]
        template = next(s for s in written if s["chart"] == section["chart"])["caption"]
        assert section["caption"] == caption(template, summary[section["id"]])
        assert MISSING not in section["caption"]
        assert "caption_error" not in section
    coverage = summary["coverage"]
    by_id = {s["id"]: s for s in campaign_bundle.manifest["sections"]}
    assert by_id["coverage"]["caption"] == (
        f"Acquiring in {coverage['hours_acquired']:.0f} of the "
        f"{coverage['hours_span']:.0f} hours ({coverage['coverage_fraction']:.0%}); "
        f"{coverage['n_files']} files, {coverage['n_unfiled']} of them in no batch."
    )


def test_the_manifest_says_what_was_drawn_from_what(campaign_bundle, month):
    manifest = _json(campaign_bundle.path / "manifest.json")
    assert manifest == campaign_bundle.manifest
    assert manifest["manifest_version"] == 1
    assert manifest["name"] == campaign_bundle.path.name
    assert manifest["generated_utc"] == "2026-08-02T09:30:15+00:00"
    assert manifest["recipe"] == "campaign"
    assert manifest["params"] == {
        "species": "top:5",
        "cadence": "auto",
        "normalise": "none",
        "reagents": None,
        "period": "week",
        "spectrum_start": None,
        "spectrum_end": None,
        "other_start": None,
        "other_end": None,
    }
    assert manifest["scope"] == {"requested": SCOPE.content(), "tz": "instrument"}
    status = month.status()
    store = manifest["store"]
    assert store["key"] == status.key
    assert store["provenance"] == status.provenance and store["provenance"]
    assert store["synced_utc"] == status.to_dict()["synced_utc"]
    assert store["complete"] is True
    assert store["mixed_runs"] is True and store["run_changes"]
    assert store["datasets"] == month.meta["datasets"]
    assert "path" not in store
    assert manifest["versions"]["mascope_viz"] == build_module._version("mascope_viz")
    assert set(manifest["versions"]) == {"python", *build_module.VERSIONED}
    assert manifest["seconds"] > 0
    assert manifest["findings"] is None
    for section in manifest["sections"]:
        assert section["seconds"]["draw"] > 0 and section["seconds"]["write"] > 0
        assert section["error"] is None
        assert section["title"]
        # Each chart drawn in the scope's zone; the cover dated by the build
        assert section["params"]["tz"] == "instrument"
    by_id = {s["id"]: s for s in manifest["sections"]}
    assert by_id["scope_summary"]["params"]["generated_at"] == NOW.isoformat()
    assert campaign_bundle.summary["scope_summary"]["generated_at"] == (
        NOW.tz_convert(ZONE).isoformat()
    )
    # A recipe parameter at None leaves the chart's own default
    assert "reagents" not in by_id["instrument_signal"]["params"]
    assert by_id["species_series"]["params"]["species"] == "top:5"


def test_a_section_records_its_figures_notes(campaign_bundle):
    by_id = {s["id"]: s for s in campaign_bundle.manifest["sections"]}
    # The month's run changes mid-month: the formula charts say so
    assert any("run" in note for note in by_id["van_krevelen"]["notes"])


# --- the bundle's name -------------------------------------------------------


def test_the_bundle_is_named_by_scope_recipe_and_time(campaign_bundle):
    assert campaign_bundle.path.name == "campaign_campaign_2026-08-02T093015Z"


def test_a_rerun_never_writes_over_a_bundle(month, tmp_path):
    first = digest.build(_small(), month, tmp_path, now=NOW)
    written = {p: p.read_bytes() for p in first.path.rglob("*") if p.is_file()}
    second = digest.build(_small(), month, tmp_path, now=NOW)
    third = digest.build(_small(), month, tmp_path, now=NOW)
    assert first.path.name == "campaign_digest_2026-08-02T093015Z"
    assert second.path.name == first.path.name + "-2"
    assert third.path.name == first.path.name + "-3"
    assert {p: p.read_bytes() for p in first.path.rglob("*") if p.is_file()} == written
    assert second.manifest["name"] == second.path.name


def test_a_build_without_a_moment_takes_the_clock(month, tmp_path, monkeypatch):
    monkeypatch.setattr(build_module, "_now", lambda: NOW)
    bundle = digest.build(_small(), month, tmp_path)
    assert bundle.path.name.endswith("_2026-08-02T093015Z")
    # A moment without a zone is UTC
    bundle = digest.build(_small(), month, tmp_path, now="2026-08-02T10:00:00")
    assert bundle.path.name.endswith("_2026-08-02T100000Z")


@pytest.mark.parametrize(
    ("scope", "expected"),
    [
        (Scope(dataset="Spring campaign"), "spring-campaign"),
        (Scope(dataset="Kevät 2026 / Säätiö"), "kevat-2026-saatio"),
        (
            Scope(dataset="X", batches=["b1", re.compile("^day-")], polarity="neg"),
            "x-b1-day-negative",
        ),
        (
            Scope(instrument="TOF 1", start="2026-06-01", end="2026-06-08T12:30"),
            "tof-1-2026-06-01-2026-06-08t1230",
        ),
        (Scope(dataset="X", mode="Mode A", collection="Set 1"), "x-mode-a-set-1"),
        (Scope(dataset=re.compile("^Spring")), "spring"),
        (Scope(dataset="x" * 80), "x" * 60),
        (Scope(dataset="a" * 59 + " b"), "a" * 59),
    ],
)
def test_the_slug_is_the_scopes_names_in_ascii(scope, expected):
    assert slug(scope) == expected


def test_a_scope_of_no_ascii_name_is_slugged_by_its_key():
    scope = Scope(dataset="试验")
    assert slug(scope) == f"scope-{scope.key}"


# --- sections that fail ------------------------------------------------------


def _boom(store, **params):
    raise RuntimeError("the chart broke")


@pytest.fixture
def broken(monkeypatch):
    """A chart kind ``broken`` whose build raises, and one ``refusing``
    that refuses its parameter as a chart does."""

    def refuse(store, **params):
        raise InvalidChart("species 'x' is none", parameter="species")

    kinds = dict(registry._KINDS)
    kinds["broken"] = registry.ChartKind("broken", "?", 1, "-", (), (), _boom)
    kinds["refusing"] = registry.ChartKind(
        "refusing", "?", 1, "-", (registry.Param("species", "species"),), (), refuse
    )
    monkeypatch.setattr(registry, "_KINDS", kinds)


def test_a_section_whose_chart_raises_is_recorded_and_the_bundle_completes(
    month, tmp_path, broken
):
    made = _small(
        sections=[
            Section("broken", {}, "{x}"),
            Section("coverage", {}, "{n_files} files"),
            Section("refusing", {"species": "x"}),
            Section("scope_summary"),
        ]
    )
    bundle = digest.build(made, month, tmp_path, now=NOW)
    assert bundle.failed == ["broken", "refusing"]
    manifest = _json(bundle.path / "manifest.json")
    by_id = {s["id"]: s for s in manifest["sections"]}
    assert by_id["broken"]["status"] == "failed"
    assert by_id["broken"]["error"] == {
        "type": "RuntimeError",
        "message": "the chart broke",
    }
    assert by_id["broken"]["files"] == [] and by_id["broken"]["caption"] is None
    assert by_id["broken"]["seconds"]["draw"] >= 0
    # A package error keeps its particulars
    assert by_id["refusing"]["error"] == {
        "type": "InvalidChart",
        "error": "invalid_chart",
        "message": "species 'x' is none",
        "parameter": "species",
    }
    assert [by_id[i]["status"] for i in ("coverage", "scope_summary")] == ["drawn"] * 2
    assert set(_json(bundle.path / "summary.json")) == {"coverage", "scope_summary"}
    assert sorted(p.name for p in (bundle.path / "figures").iterdir()) == [
        "coverage.html",
        "coverage.json",
        "coverage.png",
        "coverage.svg",
        "plotly.min.js",
        "scope_summary.html",
        "scope_summary.json",
        "scope_summary.png",
        "scope_summary.svg",
    ]


def test_a_figure_that_cannot_be_written_fails_its_section_alone(
    month, tmp_path, monkeypatch
):
    save = render.save

    def svg_fails(fig, path, **kwargs):
        if fig.id == "coverage" and str(path).endswith(".svg"):
            raise ValueError("no SVG today")
        return save(fig, path, **kwargs)

    monkeypatch.setattr(render, "save", svg_fails)
    bundle = digest.build(_small(), month, tmp_path, now=NOW)
    assert bundle.failed == ["coverage"]
    entry = bundle.manifest["sections"][0]
    assert entry["error"] == {"type": "ValueError", "message": "no SVG today"}
    assert entry["seconds"]["write"] >= 0
    # Its PNG, written before the SVG failed, is removed: no half a section
    assert not list(bundle.path.glob("*/coverage.*"))
    assert (bundle.path / "figures/scope_summary.svg").exists()
    assert "coverage" not in bundle.summary


def test_a_section_of_a_chart_kind_not_built_is_unavailable(month, tmp_path):
    made = _small(sections=[Section("mass_defect"), Section("coverage")])
    bundle = digest.build(made, month, tmp_path, now=NOW)
    assert bundle.unavailable == ["mass_defect"] and bundle.failed == []
    entry = bundle.manifest["sections"][0]
    assert entry["status"] == "unavailable"
    assert "no chart kind 'mass_defect' yet" in entry["error"]["message"]
    assert entry["files"] == []


@pytest.mark.parametrize(
    ("template", "error", "message"),
    [
        ("{no_such_field}", "KeyError", "no_such_field"),
        # A field the template converts or formats, which caption() refuses
        ("{n_files!r}", "ValueError", "!r"),
    ],
)
def test_a_caption_that_cannot_be_filled_is_recorded_and_the_figure_kept(
    month, tmp_path, template, error, message
):
    made = _small(sections=[Section("coverage", {}, template)])
    bundle = digest.build(made, month, tmp_path, now=NOW)
    entry = bundle.manifest["sections"][0]
    assert entry["status"] == "drawn" and entry["caption"] is None
    assert entry["caption_error"]["type"] == error
    assert message in entry["caption_error"]["message"]
    assert (bundle.path / "figures" / "coverage.png").exists()


def test_a_section_without_a_caption_has_none(month, tmp_path):
    bundle = digest.build(
        _small(sections=[Section("coverage")]), month, tmp_path, now=NOW
    )
    entry = bundle.manifest["sections"][0]
    assert entry["caption"] is None and "caption_error" not in entry


def test_times_among_the_parameters_reach_the_manifest_as_iso_text(month, tmp_path):
    # The Python API passes parameters as given: datetime, date and NumPy
    # values are written as JSON, not left to end the build without a manifest
    start = datetime.datetime(2026, 6, 10, tzinfo=datetime.timezone.utc)
    made = _small(
        sections=[Section("coverage", {"start": start})],
        params={
            "start": start,
            "day": datetime.date(2026, 6, 10),
            "utc": np.datetime64("2026-06-10T12:00:00"),
            "never": np.datetime64("NaT", "s"),
            "every": datetime.timedelta(hours=1),
            "step": np.timedelta64(90_000_000_000, "ns"),
        },
    )
    bundle = digest.build(made, month, tmp_path, now=NOW)
    manifest = _json(bundle.path / "manifest.json")
    assert bundle.manifest == manifest
    assert manifest["params"] == {
        "start": "2026-06-10T00:00:00+00:00",
        "day": "2026-06-10",
        "utc": "2026-06-10T12:00:00+00:00",
        "never": None,
        "every": 3600.0,
        "step": 90.0,
    }
    entry = manifest["sections"][0]
    assert entry["status"] == "drawn"
    assert entry["params"]["start"] == "2026-06-10T00:00:00+00:00"


# --- findings ----------------------------------------------------------------


def test_the_findings_are_a_file_of_their_own_labelled_as_authored(month, tmp_path):
    text = "The series shows a step on the 12th.\n"
    made = _small(findings=text, author="A. Author")
    bundle = digest.build(made, month, tmp_path, now=NOW)
    written = (bundle.path / "findings.md").read_text()
    assert written == (
        "# Authored findings\n\n> **Authored by A. Author.** "
        f"{findings.LABEL}\n\nThe series shows a step on the 12th.\n"
    )
    assert bundle.manifest["findings"] == {
        "file": "findings.md",
        "authored": True,
        "author": "A. Author",
    }
    assert "findings.md" in bundle.manifest["files"]
    # Never in a caption or the summary
    assert "step" not in json.dumps(bundle.summary)
    assert all("step" not in (s["caption"] or "") for s in bundle.manifest["sections"])


def test_findings_without_an_author_say_authored_alone(month, tmp_path):
    bundle = digest.build(_small(findings="Text."), month, tmp_path, now=NOW)
    written = (bundle.path / "findings.md").read_text()
    assert written.startswith("# Authored findings\n\n> **Authored.** This narrative")
    assert bundle.manifest["findings"]["author"] is None


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"author": "A. Author"}, "give findings"),
        ({"findings": "x", "author": ""}, "empty"),
        ({"findings": "x", "author": "two\nlines"}, "line break"),
        ({"findings": "x", "author": "x" * 201}, "at most 200"),
        ({"findings": "x", "author": 7}, "not text"),
    ],
)
def test_a_digest_refuses_an_author_it_cannot_name(kwargs, message):
    with pytest.raises(ValueError, match=message):
        _small(**kwargs)


def test_an_authors_name_is_stripped(month):
    assert _small(findings="x", author="  A. Author ").author == "A. Author"


def test_the_recipe_passes_the_author_on(month):
    made = recipes.digest("qa", SCOPE, month, findings="x", author="A. Author")
    assert (made.findings, made.author) == ("x", "A. Author")


def test_no_recipe_is_called_findings():
    """``digest findings BUNDLE PATH`` takes the word in a recipe's place."""
    assert "findings" not in recipes.RECIPES


def test_no_findings_no_file(month, tmp_path):
    bundle = digest.build(_small(), month, tmp_path, now=NOW)
    assert not (bundle.path / "findings.md").exists()
    assert "findings.md" not in bundle.manifest["files"]


def test_the_figures_load_plotlyjs_as_asked(month, tmp_path):
    made = _small(sections=[Section("coverage")])
    bundle = digest.build(made, month, tmp_path, now=NOW, plotlyjs="cdn")
    page = (bundle.path / "figures/coverage.html").read_text(encoding="utf-8")
    assert 'src="https://cdn.plot.ly/' in page
    assert not (bundle.path / "figures/plotly.min.js").exists()
    assert "figures/plotly.min.js" not in bundle.manifest["files"]


# --- the weekly recipe -------------------------------------------------------


def test_the_week_is_monday_to_monday_in_the_zone(month, tmp_path):
    # The month's last sample is on Wednesday 1 July, local: its week
    assert recipes.week(month, None, ZONE) == {
        "before": "2026-06-22T00:00:00+03:00",
        "start": "2026-06-29T00:00:00+03:00",
        "end": "2026-07-06T00:00:00+03:00",
    }
    # A time without a zone is in the zone; one with is converted to it
    assert recipes.week(month, "2026-06-28T23:30", ZONE)["start"] == (
        "2026-06-22T00:00:00+03:00"
    )
    assert recipes.week(month, "2026-06-28T21:30Z", ZONE)["start"] == (
        "2026-06-29T00:00:00+03:00"
    )
    assert recipes.week(month, "2026-06-28T21:30Z", "UTC")["start"] == (
        "2026-06-22T00:00:00+00:00"
    )
    # Across a clock change: each Monday at local midnight
    assert recipes.week(month, "2026-11-02", ZONE) == {
        "before": "2026-10-26T00:00:00+02:00",
        "start": "2026-11-02T00:00:00+02:00",
        "end": "2026-11-09T00:00:00+02:00",
    }
    with pytest.raises(ValueError, match="no time"):
        recipes.week(month, "Tuesday-ish", ZONE)
    # No sample to take the week from: say so, rather than fail on NaT
    with pytest.raises(ValueError, match="holds no sample"):
        recipes.week(CampaignStore(tmp_path / "empty"), None, ZONE)


def test_weekly_compares_the_fixtures_last_week_with_the_week_before(month, tmp_path):
    made = recipes.digest("weekly", SCOPE, month, {"week": "2026-06-24"})
    bundle = digest.build(made, month, tmp_path, now=NOW)
    assert bundle.failed == bundle.unavailable == []
    assert bundle.path.name == "campaign_weekly_2026-08-02T093015Z"
    before, start, end = (
        "2026-06-15T00:00:00+03:00",
        "2026-06-22T00:00:00+03:00",
        "2026-06-29T00:00:00+03:00",
    )
    assert bundle.manifest["params"]["week"] == {
        "before": before,
        "start": start,
        "end": end,
    }
    summary = bundle.summary
    assert [s["id"] for s in bundle.manifest["sections"]] == [
        "scope_summary",
        "coverage",
        "instrument_signal",
        "species_series",
        "changers",
    ]
    # The changers: this week over the week before, and nothing else
    changers = summary["changers"]
    assert changers["first_period"] == before and changers["last_period"] == start
    assert changers["period"] == "week"
    frame = pd.read_csv(bundle.path / "data/changers.csv")
    assert (frame["list"] == "ratio").sum() == len(changers["ratio"]) > 0
    # The series over the two weeks, this week shaded
    series = summary["species_series"]
    assert series["start"] >= before and series["end"] <= end
    times = pd.to_datetime(
        pd.read_csv(bundle.path / "data/species_series.csv")["t"], utc=True
    )
    assert times.min() >= pd.Timestamp(before) and times.max() < pd.Timestamp(end)
    entry = next(s for s in bundle.manifest["sections"] if s["id"] == "species_series")
    assert entry["params"]["events"] == [
        {"start": start, "end": end, "label": "this week"}
    ]
    figure = _json(bundle.path / "summary.json")
    assert figure == summary
    for id_ in ("coverage", "instrument_signal"):
        assert summary[id_]["start"] >= before and summary[id_]["end"] <= end
    caption_ = next(s for s in bundle.manifest["sections"] if s["id"] == "changers")
    assert caption_["caption"].startswith(f"The changers: the week of {start}")


def test_weekly_takes_the_week_of_the_last_sample_by_default(month):
    made = recipes.digest("weekly", SCOPE, month)
    assert made.params["week"]["start"] == "2026-06-29T00:00:00+03:00"
    changers = next(s for s in made.sections if s.id == "changers")
    assert changers.chart_id == "top_species"
    assert changers.params["start"] == "2026-06-22T00:00:00+03:00"
    assert changers.params["end"] == "2026-07-06T00:00:00+03:00"


def test_the_week_is_taken_in_the_scopes_zone(month):
    utc = dataclasses.replace(SCOPE, tz="UTC")
    made = recipes.digest("weekly", utc, month, {"week": "2026-06-24"})
    assert made.params["week"]["start"] == "2026-06-22T00:00:00+00:00"


# --- the recipes -------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(recipes.RECIPES))
def test_every_recipe_section_is_a_chart_kind_or_one_planned(name):
    recipe = recipes.get(name)
    takes = {param.name for param in recipe.params}
    for section in recipe.sections:
        chart = section["chart"]
        assert chart in registry.ids() or chart in recipes.PLANNED
        if chart in registry.ids():
            known = {p.name for p in registry.get(chart).params}
            assert set(section["params"]) <= known
            assert section["caption"]
        # Every reference names a parameter of the recipe
        text = json.dumps(section["params"])
        for reference in re.findall(r'"\$(\w+)', text):
            assert reference in takes
    assert len({s.get("id", s["chart"]) for s in recipe.sections}) == len(
        recipe.sections
    )
    assert recipe.to_dict()["id"] == name


def test_the_planned_charts_are_not_registered_yet():
    assert not set(recipes.PLANNED) & set(registry.ids())


@pytest.mark.parametrize("name", ["qa", "composition"])
def test_qa_and_composition_draw_what_is_built(month, name):
    made = recipes.digest(name, SCOPE, month)
    assert [s.chart_id for s in made.sections] == [
        s["chart"] for s in recipes.RECIPES[name]["sections"]
    ]
    assert made.cover.title == recipes.RECIPES[name]["title"]


def _sections(name, month, params, scope=SCOPE):
    made = recipes.digest(name, scope, month, params)
    return made, {section.id: section.params for section in made.sections}


def test_the_campaigns_parameters_reach_its_sections(month):
    made, params = _sections(
        "campaign",
        month,
        {
            "species": ["ion:a", "ion:b"],
            "cadence": "1h",
            "normalise": "tic",
            "reagents": ["ion:r"],
            "period": "day",
            "spectrum_start": "2026-06-01",
            "spectrum_end": "2026-06-02",
            "other_start": "2026-06-03",
            "other_end": "2026-06-04",
        },
    )
    species = ["ion:a", "ion:b"]
    assert params == {
        "scope_summary": {"reagents": ["ion:r"], "normalise": "tic", "cadence": "1h"},
        "coverage": {},
        "instrument_signal": {"reagents": ["ion:r"]},
        "species_series": {"species": species, "cadence": "1h", "normalise": "tic"},
        "diurnal": {"species": species, "normalise": "tic"},
        "period_boxes": {"species": species, "period": "day", "normalise": "tic"},
        "spectrogram": {"normalise": "tic"},
        "period_spectrum": {
            "start": "2026-06-01",
            "end": "2026-06-02",
            "other_start": "2026-06-03",
            "other_end": "2026-06-04",
            "normalise": "tic",
        },
        "van_krevelen": {"normalise": "tic"},
        "top_species": {"period": "day", "normalise": "tic"},
    }
    assert made.params["species"] == species
    assert made.recipe == "campaign"
    # Parameters left at None leave the charts' own defaults
    _, plain = _sections("campaign", month, {})
    assert plain["instrument_signal"] == {} and plain["period_spectrum"] == {
        "normalise": "none"
    }


def test_the_weeklys_parameters_reach_its_sections(month):
    _, params = _sections(
        "weekly",
        month,
        {
            "week": "2026-06-10",
            "species": "top:3",
            "normalise": "tic",
            "reagents": ["ion:r"],
            "n": 4,
        },
    )
    before, start, end = (
        "2026-06-01T00:00:00+03:00",
        "2026-06-08T00:00:00+03:00",
        "2026-06-15T00:00:00+03:00",
    )
    assert params == {
        "scope_summary": {"reagents": ["ion:r"], "normalise": "tic"},
        "coverage": {"start": before, "end": end},
        "instrument_signal": {"reagents": ["ion:r"], "start": before, "end": end},
        "species_series": {
            "species": "top:3",
            "normalise": "tic",
            "start": before,
            "end": end,
            "events": [{"start": start, "end": end, "label": "this week"}],
        },
        "changers": {
            "n": 4,
            "period": "week",
            "normalise": "tic",
            "start": before,
            "end": end,
        },
    }


def test_the_qa_and_composition_parameters_reach_their_sections(month):
    _, params = _sections("qa", month, {"reagents": ["ion:r"], "cadence": "10min"})
    assert params == {
        "coverage": {},
        "instrument_signal": {"reagents": ["ion:r"], "cadence": "10min"},
        "assignment_health": {},
        "mass_accuracy": {},
    }
    _, params = _sections(
        "composition",
        month,
        {
            "spectrum_start": "2026-06-01",
            "spectrum_end": "2026-06-02",
            "other_end": "2026-06-04",
            "normalise": "tic",
            "top_n": 3,
        },
    )
    assert params == {
        "period_spectrum": {
            "start": "2026-06-01",
            "end": "2026-06-02",
            "other_end": "2026-06-04",
            "top_n": 3,
            "normalise": "tic",
        },
        "van_krevelen": {
            "start": "2026-06-01",
            "end": "2026-06-02",
            "top_n": 3,
            "normalise": "tic",
        },
        "mass_defect": {},
        "oxidation_state": {},
        "class_series": {},
    }


def test_a_recipe_refuses_what_it_does_not_take(month):
    with pytest.raises(ValueError, match="recipe qa takes no species: it takes"):
        recipes.digest("qa", SCOPE, month, {"species": "top:3"})
    with pytest.raises(recipes.UnknownRecipe, match="the recipes are campaign"):
        recipes.digest("monthly", SCOPE, month)


def test_a_section_parameter_its_chart_does_not_take_is_refused(month, monkeypatch):
    written = dict(recipes.RECIPES["qa"])
    written["sections"] = [{"chart": "coverage", "params": {"x": 1}, "caption": None}]
    monkeypatch.setitem(recipes.RECIPES, "qa", written)
    with pytest.raises(ValueError, match="chart coverage takes no x"):
        recipes.digest("qa", SCOPE, month)


def test_a_reference_to_no_parameter_is_refused(month, monkeypatch):
    written = dict(recipes.RECIPES["qa"])
    written["sections"] = [
        {"chart": "coverage", "params": {"start": "$nothing"}, "caption": None}
    ]
    monkeypatch.setitem(recipes.RECIPES, "qa", written)
    with pytest.raises(ValueError, match="'\\$nothing' names no parameter"):
        recipes.digest("qa", SCOPE, month)
    written["sections"] = [
        {"chart": "coverage", "params": {"start": "$reagents.x"}, "caption": None}
    ]
    with pytest.raises(ValueError, match="names no field of reagents"):
        recipes.digest("qa", SCOPE, month)


# --- the model ---------------------------------------------------------------


def test_a_sections_id_is_its_charts_unless_given():
    assert Section("coverage").id == "coverage"
    assert Section("top_species", id="changers").id == "changers"
    with pytest.raises(ValueError, match="not a name"):
        Section("coverage", id="a/b")
    with pytest.raises(ValueError, match="chart kind's id"):
        Section("../coverage")


def test_a_digest_refuses_sections_it_cannot_write():
    with pytest.raises(ValueError, match="coverage are used twice"):
        _small(sections=[Section("coverage"), Section("coverage")])
    with pytest.raises(ValueError, match="at least one section"):
        _small(sections=[])
    with pytest.raises(ValueError, match="no section"):
        Digest(SCOPE, [Section("coverage")], Cover("A", section="scope_summary"))
    with pytest.raises(ValueError, match="needs a title"):
        Cover(" ")
    with pytest.raises(TypeError, match="not a Scope"):
        Digest("Campaign", [Section("coverage")], Cover("A"))


@pytest.mark.parametrize(
    ("template", "expected"),
    [
        ("{n} samples", "41760 samples"),
        ("{share:.0%} of them", "97% of them"),
        ("{missing:.2f} and {missing}", f"{MISSING} and {MISSING}"),
        ("{names}", "a, b"),
        ("{species[0][median]:.1f}", "12.3"),
        ("{species[0][name]} and {species[1][name]}", "x and None"),
        ("{species[1][median]:.1f}", MISSING),
        ("{{literal}}", "{literal}"),
    ],
)
def test_a_caption_is_filled_from_the_summary(template, expected):
    summary = {
        "n": 41760,
        "share": 0.9666,
        "missing": None,
        "names": ["a", "b"],
        "species": [{"median": 12.34, "name": "x"}, {"median": None, "name": "None"}],
    }
    assert caption(template, summary) == expected


@pytest.mark.parametrize(
    ("template", "error", "message"),
    [
        ("{absent}", KeyError, "no field 'absent'"),
        ("{species[5]}", KeyError, "has no [5]"),
        ("{n.__class__}", ValueError, "not .__class__"),
        ("{0}", ValueError, "no summary field"),
        ("{n!r}", ValueError, "no !r"),
        ("{species}", ValueError, "not a list or a mapping"),
    ],
)
def test_a_caption_cites_the_summarys_values_and_nothing_else(template, error, message):
    summary = {"n": 1, "species": [{"median": 1.0}]}
    with pytest.raises(error, match=re.escape(message)):
        caption(template, summary)
