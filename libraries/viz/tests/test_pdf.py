"""
The report (``docs/dev/visual_digest.md``, sections 1.4 and 2.6):
``report.pdf``, which :func:`mascope_viz.digest.build` writes into a
bundle with :func:`mascope_viz.digest.pdf.build`, on the synthetic month
(:mod:`fixtures.campaign`).

The ``campaign`` bundle is drawn twice for the module, into two
directories, to compare the two reports' bytes: each build takes most of a
minute on the month. The other tests draw small digests, or the report
again from the first bundle, which holds its figures.
"""

import dataclasses
import re
import shutil
import subprocess

import numpy as np
import pandas as pd
import pytest
from fixtures.server import SCOPE
from test_views import _sync

from mascope_viz import digest
from mascope_viz.charts import registry
from mascope_viz.digest import Bundle, Cover, Digest, Section, pdf, recipes
from mascope_viz.render import theme as themes


#: The moment the module's digests are made.
NOW = pd.Timestamp("2026-08-02T09:30:15Z")

FINDINGS = """# What the month shows

The series shows the reagent ion falling over the month.

- C15H28O6 peaks once, in the third week.
- A name with a dollar sign, $5 and $\\notacommand$, is text.
"""

PORTRAIT = b"/MediaBox [ 0 0 595.2755905512 841.8897637795 ]"
LANDSCAPE = b"/MediaBox [ 0 0 841.8897637795 595.2755905512 ]"


@pytest.fixture(scope="module")
def month(halide_campaign, tmp_path_factory):
    """The halide month, synced."""
    return _sync(halide_campaign, tmp_path_factory.mktemp("store"))


def _campaign(month, out):
    made = recipes.digest(
        "campaign", SCOPE, month, findings=FINDINGS, author="A. Author"
    )
    return digest.build(made, month, out, now=NOW, dashboard=False)


@pytest.fixture(scope="module")
def campaign_bundles(month, tmp_path_factory):
    """The campaign digest of the month, built twice."""
    return [_campaign(month, tmp_path_factory.mktemp(f"out{n}")) for n in (1, 2)]


@pytest.fixture(scope="module")
def campaign_bundle(campaign_bundles):
    return campaign_bundles[0]


def _small(month, tmp_path, sections, **kwargs) -> Bundle:
    made = Digest(SCOPE, sections, Cover("A digest", section=None), **kwargs)
    return digest.build(made, month, tmp_path, now=NOW, dashboard=False)


def _page_count(data: bytes) -> int:
    return len(re.findall(rb"/Type /Page\b(?!s)", data))


def _report(bundle: Bundle) -> bytes:
    return (bundle.path / "report.pdf").read_bytes()


def _kinds(pages) -> list[tuple[str, str]]:
    return [(page.kind, page.section) for page in pages]


# --- determinism -------------------------------------------------------------


def test_two_builds_of_the_campaign_bundle_write_the_same_report(campaign_bundles):
    first, second = campaign_bundles
    assert first.path != second.path
    data = _report(first)
    assert data.startswith(b"%PDF-")
    assert data == _report(second)


def test_the_report_records_the_digests_date_and_no_other(campaign_bundle, tmp_path):
    data = _report(campaign_bundle)
    assert re.findall(rb"/(\w+Date) \(D:(\d+Z)\)", data) == [
        (b"CreationDate", b"20260802093015Z"),
        (b"ModDate", b"20260802093015Z"),
    ]
    # The date is the manifest's, whatever the environment says
    later = dataclasses.replace(
        campaign_bundle,
        manifest=campaign_bundle.manifest
        | {"generated_utc": "2026-09-01T00:00:00+00:00"},
    )
    moved = pdf.build(later, tmp_path / "later.pdf").path.read_bytes()
    assert b"/CreationDate (D:20260901000000Z)" in moved
    assert moved != data


def test_the_environments_source_date_epoch_changes_nothing(campaign_bundle, tmp_path,
                                                            monkeypatch):  # fmt: skip
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "0")
    again = pdf.build(campaign_bundle, tmp_path / "again.pdf").path.read_bytes()
    assert again == _report(campaign_bundle)


def test_the_fonts_are_embedded(campaign_bundle):
    data = _report(campaign_bundle)
    fonts = re.findall(rb"/BaseFont /([A-Z]{6}\+[\w-]+)", data)
    assert fonts, "no font"
    # TrueType, subset and embedded: one font file per font
    assert data.count(b"/FontFile2") == len(set(fonts))
    assert b"/Type3" not in data and b"/Subtype /Type1" not in data


# --- the pages ---------------------------------------------------------------


def test_the_pages_follow_the_recipe(campaign_bundle):
    report = campaign_bundle.manifest["report"]
    pages = [pdf.Page(**page) for page in report["pages"]]
    recipe = recipes.RECIPES["campaign"]
    after_cover = [s["chart"] for s in recipe["sections"]][1:]
    assert _kinds(pages) == [
        ("cover", "scope_summary"),
        ("findings", "findings"),
        *[("section", id_) for id_ in after_cover],
        ("methods", "methods"),
        ("appendix", "appendix"),
    ]
    assert report["n_pages"] == len(pages) == _page_count(_report(campaign_bundle))
    assert report["errors"] == [] and report["error"] is None
    assert report["file"] == "report.pdf" and report["dpi"] == pdf.DPI
    assert campaign_bundle.manifest["files"][-1] == "report.pdf"


def test_a_wide_chart_goes_landscape_and_the_others_stay_portrait(campaign_bundle):
    pages = [pdf.Page(**page) for page in campaign_bundle.manifest["report"]["pages"]]
    turned = [page.section for page in pages if page.landscape]
    # The daily cycle: five species, three to a row
    assert turned == ["diurnal"]
    figures = campaign_bundle.figures
    assert figures["diurnal"].columns == 3 and pdf.landscape(figures["diurnal"])
    assert figures["species_series"].columns == 2
    assert not pdf.landscape(figures["species_series"])
    data = _report(campaign_bundle)
    assert data.count(LANDSCAPE) == 1
    assert data.count(PORTRAIT) == len(pages) - 1


def test_a_tall_chart_is_split_at_its_rows(campaign_bundle):
    fig = campaign_bundle.figures["species_series"]
    assert len(fig.panels) == 5 and fig.notes
    theme = pdf._theme(themes.LIGHT, pdf._content(False)[0])
    assert pdf.parts(fig, theme, 100) == [fig]
    # Room for one row of 250 pixels and the header: three parts of a row
    split = pdf.parts(fig, theme, 400 / 96)
    assert [len(part.panels) for part in split] == [2, 2, 1]
    assert [panel for part in split for panel in part.panels] == fig.panels
    assert [part.title for part in split] == [
        f"{fig.title} ({n} of 3)" for n in (1, 2, 3)
    ]
    assert [part.notes for part in split] == [[], [], fig.notes]
    # Two rows fit: two parts
    split = pdf.parts(fig, theme, 650 / 96)
    assert [len(part.panels) for part in split] == [4, 1]


@pytest.mark.parametrize("lines", range(1, 9))
def test_a_chart_as_tall_as_the_room_keeps_its_caption_on_its_page(lines):
    """A chart shrunk to the page's height less its caption's, as a chart
    page places it: the caption's lines fill the page to its margin,
    however their heights round, and start no page of their own."""
    writer = pdf._Writer(themes.LIGHT)
    below = pdf.GAP + lines * pdf._line(pdf.BODY)
    writer.image(np.zeros((4, 4, 4)), 1.0, writer.height - below)
    writer.gap(pdf.GAP)
    writer.text("\n".join(["a caption's line"] * lines))
    assert len(writer.pages) == 1


@pytest.mark.parametrize(
    ("room", "placed"),
    [
        ((6.0, 4.0), (1.0, 4.0)),  # taller than the room: its height
        ((0.5, 9.0), (0.5, 2.0)),  # wider than the room: its width
        ((6.0, 9.0), (2.0, 8.0)),  # smaller: its own size
    ],
)
def test_a_raster_is_placed_at_its_own_size_shrunk_to_the_room(room, placed):
    """A raster 2 by 8 inches at its dpi is shrunk, its aspect kept, until
    it fits the room both ways: a part taller than the page never runs off
    it, whatever the estimate of its height said."""
    image = np.zeros((800, 200, 4))
    assert pdf._fit(image, 100, *room) == pytest.approx(placed)


def test_many_species_paginate_in_the_report(month, tmp_path):
    bundle = _small(
        month,
        tmp_path,
        [
            Section("species_series", {"species": "top:14"}, "{requested}"),
            Section("diurnal", {"species": "top:14"}),
        ],
    )
    pages = bundle.manifest["report"]["pages"]
    series = [p for p in pages if p["section"] == "species_series"]
    daily = [p for p in pages if p["section"] == "diurnal"]
    assert [(p["part"], p["parts"]) for p in series] == [(1, 3), (2, 3), (3, 3)]
    assert not any(p["landscape"] for p in series)
    assert len(daily) > 1 and all(p["landscape"] for p in daily)
    assert _page_count(_report(bundle)) == len(pages)


def test_a_section_whose_chart_failed_is_a_page_that_says_so(month, tmp_path,
                                                             monkeypatch):  # fmt: skip
    def raises(store, **params):
        raise RuntimeError("the coverage chart broke")

    kinds = dict(registry._KINDS)
    kinds["coverage"] = dataclasses.replace(kinds["coverage"], build=raises)
    monkeypatch.setattr(registry, "_KINDS", kinds)
    bundle = _small(
        month,
        tmp_path,
        [
            Section("scope_summary"),
            Section("coverage"),
            Section("instrument_signal"),
        ],
    )
    assert bundle.failed == ["coverage"]
    report = bundle.manifest["report"]
    assert _kinds(pdf.Page(**p) for p in report["pages"]) == [
        ("cover", "cover"),
        ("section", "scope_summary"),
        ("failed", "coverage"),
        ("section", "instrument_signal"),
        ("methods", "methods"),
        ("appendix", "appendix"),
    ]
    assert report["errors"] == []
    assert _page_count(_report(bundle)) == 6


def test_a_page_that_raises_is_an_error_page_and_the_rest_stands(campaign_bundle,
                                                                 tmp_path,
                                                                 monkeypatch):  # fmt: skip
    drawn = pdf._chart_pages

    def chart_pages(ctx, section_id, kind="section"):
        if section_id == "spectrogram":
            raise ValueError("a forced failure")
        return drawn(ctx, section_id, kind)

    monkeypatch.setattr(pdf, "_chart_pages", chart_pages)
    report = pdf.build(campaign_bundle, tmp_path / "report.pdf")
    expected = [
        ("error", "spectrogram") if page == ("section", "spectrogram") else page
        for page in _kinds(
            pdf.Page(**p) for p in campaign_bundle.manifest["report"]["pages"]
        )
    ]
    assert _kinds(report.pages) == expected
    assert report.errors == [
        {"section": "spectrogram", "type": "ValueError", "message": "a forced failure"}
    ]
    assert _page_count(report.path.read_bytes()) == len(expected)


def test_a_bundle_without_its_figures_is_error_pages_around_the_rest(
    campaign_bundle, tmp_path
):
    bare = Bundle(
        campaign_bundle.path, campaign_bundle.manifest, campaign_bundle.summary
    )
    report = pdf.build(bare, tmp_path / "bare.pdf")
    kinds = _kinds(report.pages)
    assert kinds[0] == ("error", "cover")
    assert kinds[1] == ("findings", "findings")
    assert all(kind == "error" for kind, _ in kinds[2:-2])
    assert kinds[-2:] == [("methods", "methods"), ("appendix", "appendix")]
    assert "its figure is not in the bundle" in report.errors[0]["message"]


def test_a_section_of_a_chart_not_built_is_a_page_that_says_so(month, tmp_path):
    made = recipes.digest("qa", SCOPE, month)
    bundle = digest.build(made, month, tmp_path, now=NOW, dashboard=False)
    pages = [pdf.Page(**p) for p in bundle.manifest["report"]["pages"]]
    assert _kinds(pages) == [
        ("cover", "cover"),
        ("section", "coverage"),
        ("section", "instrument_signal"),
        ("unavailable", "assignment_health"),
        ("unavailable", "mass_accuracy"),
        ("methods", "methods"),
        ("appendix", "appendix"),
    ]


def test_a_cover_chart_with_too_little_room_under_the_text_takes_its_own_page(
    month, tmp_path
):
    """A cover whose text leaves less than ``COVER_CHART`` inches puts its
    chart on a second cover page, at its full size, rather than squeezed
    under the text."""

    def made(about):
        cover = Cover("A digest", about=about, section="coverage")
        return Digest(SCOPE, [Section("coverage")], cover)

    def covers(bundle):
        pages = bundle.manifest["report"]["pages"]
        return [(p["part"], p["parts"]) for p in pages if p["kind"] == "cover"]

    short = digest.build(
        made("a short line"), month, tmp_path / "short", now=NOW, dashboard=False
    )
    assert covers(short) == [(1, 1)]
    # About 40 lines of the heading's size: less than COVER_CHART is left
    about = " ".join(["a cover whose line on what it is for runs on"] * 40)
    long = digest.build(made(about), month, tmp_path / "long", now=NOW, dashboard=False)
    assert covers(long) == [(1, 2), (2, 2)]
    assert _page_count(_report(long)) == len(long.manifest["report"]["pages"])


def test_no_findings_no_findings_page(month, tmp_path):
    bundle = _small(month, tmp_path, [Section("coverage")])
    kinds = _kinds(pdf.Page(**p) for p in bundle.manifest["report"]["pages"])
    assert ("findings", "findings") not in kinds and len(kinds) == 4


def test_the_findings_page_reads_the_narrative_without_the_bundles_head(
    campaign_bundle,
):
    """``findings.md`` opens with its own heading and the authored label;
    the findings page says both itself, so it takes the narrative alone."""
    path = campaign_bundle.path / "findings.md"
    assert path.read_text(encoding="utf-8").startswith(
        "# Authored findings\n\n> **Authored by A. Author.**"
    )
    assert pdf._findings_text(path) == FINDINGS


def test_findings_md_of_the_version_before_reads_without_its_head(tmp_path):
    path = tmp_path / "findings.md"
    path.write_text(
        "# Findings\n\n> **Authored.** This narrative was written ...\n\nText.\n",
        encoding="utf-8",
    )
    assert pdf._findings_text(path) == "Text.\n"


def test_findings_md_written_by_hand_is_read_whole(tmp_path):
    path = tmp_path / "findings.md"
    path.write_text("# Findings\n\nWritten by hand.\n", encoding="utf-8")
    assert pdf._findings_text(path) == "# Findings\n\nWritten by hand.\n"


def test_findings_with_dollar_signs_are_drawn_as_text(month, tmp_path):
    bundle = _small(month, tmp_path, [Section("coverage")], findings="$\\notacommand$")
    kinds = _kinds(pdf.Page(**p) for p in bundle.manifest["report"]["pages"])
    assert kinds[1] == ("findings", "findings")
    assert bundle.manifest["report"]["errors"] == []


class _Recording:
    """A writer that records what :func:`pdf._markdown` sets: each text
    with its bullet and its size."""

    def __init__(self):
        self.set: list[tuple[str, str, float]] = []

    def text(self, text, size=pdf.BODY, *, hanging="", **kwargs):
        self.set.append((hanging, text, size))

    def need(self, height):
        pass


@pytest.mark.parametrize(
    ("markdown", "expected"),
    [
        (
            "- The reagent ion fell by a third over the month,\n"
            "  steadily, with no step.\n"
            "- The TIC stepped down on 12 June.",
            [
                ("- ", "The reagent ion fell by a third over the month, "
                 "steadily, with no step."),
                ("- ", "The TIC stepped down on 12 June."),
            ],
        ),
        # A continuation not indented joins its item too, as Markdown's lazy
        # continuation does; a blank line ends the item
        (
            "1. First, wrapped\nhere.\n\nA paragraph\nof two lines.",
            [("1. ", "First, wrapped here."), ("", "A paragraph of two lines.")],
        ),
        (
            "Before the list\n* one\n+ two\n2) three\n## After",
            [
                ("", "Before the list"),
                ("- ", "one"),
                ("- ", "two"),
                ("2) ", "three"),
                ("", "After"),
            ],
        ),
    ],
)  # fmt: skip
def test_the_findings_markdown_is_set_item_by_item(markdown, expected):
    writer = _Recording()
    pdf._markdown(writer, markdown)
    assert [(bullet, text) for bullet, text, _ in writer.set] == expected


def test_a_findings_heading_is_set_at_its_size():
    writer = _Recording()
    pdf._markdown(writer, "# Top\n### Third\ntext")
    assert writer.set == [
        ("", "Top", pdf.HEADING),
        ("", "Third", pdf.BODY),
        ("", "text", pdf.BODY),
    ]


# --- size ----------------------------------------------------------------------


def _widths(data: bytes) -> list[int]:
    return [int(w) for w in re.findall(rb"/Subtype /Image .*?/Width (\d+)", data, re.S)]


def test_the_charts_are_rasters_of_the_dpi_asked(campaign_bundle, tmp_path):
    full = _report(campaign_bundle)
    small = pdf.build(campaign_bundle, tmp_path / "small.pdf", dpi=72)
    shrunk = small.path.read_bytes()
    assert small.dpi == 72 and len(shrunk) < len(full) / 3
    content = pdf._content(False)[0]
    # A portrait chart is the page's width inside its margins, at the dpi
    assert max(_widths(full), key=_widths(full).count) == round(content * pdf.DPI)
    assert max(_widths(shrunk), key=_widths(shrunk).count) == round(content * 72)
    assert _page_count(shrunk) == _page_count(full)


@pytest.mark.parametrize("dpi", [49, 601, 150.0, True, "200"])
def test_a_dpi_out_of_range_is_refused_before_anything_is_written(month, tmp_path,
                                                                   dpi):  # fmt: skip
    made = Digest(SCOPE, [Section("coverage")], Cover("A digest"))
    with pytest.raises(ValueError, match="dpi="):
        digest.build(made, month, tmp_path / "out", now=NOW, dpi=dpi)
    assert not (tmp_path / "out").exists()


# --- the bundle --------------------------------------------------------------


def test_a_report_that_cannot_be_written_is_recorded_and_the_bundle_stands(
    month, tmp_path, monkeypatch
):
    def fails(bundle, path, **kwargs):
        path.write_bytes(b"half")
        raise OSError("the disk is full")

    build_module = __import__("mascope_viz.digest.build", fromlist=["pdf"])
    monkeypatch.setattr(build_module.pdf, "build", fails)
    bundle = _small(month, tmp_path, [Section("coverage")])
    assert bundle.manifest["report"] == {
        "file": None,
        "dpi": pdf.DPI,
        "error": {"type": "OSError", "message": "the disk is full"},
    }
    assert "report.pdf" not in bundle.manifest["files"]
    assert (bundle.path / "data/coverage.csv").exists()


def test_a_partial_report_is_removed(campaign_bundle, tmp_path, monkeypatch):
    target = tmp_path / "report.pdf"

    def stop(ctx):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        pdf.build(campaign_bundle, target, order=[("cover", pdf.cover), ("x", stop)])
    assert not target.exists()


def test_no_report_when_none_is_asked(month, tmp_path):
    made = Digest(SCOPE, [Section("coverage")], Cover("A digest"))
    bundle = digest.build(made, month, tmp_path, now=NOW, report=False)
    assert bundle.manifest["report"] is None
    assert not (bundle.path / "report.pdf").exists()


def test_the_bundle_holds_each_drawn_sections_figure(campaign_bundle):
    figures = campaign_bundle.figures
    assert list(figures) == [s["id"] for s in campaign_bundle.manifest["sections"]]
    assert figures["coverage"].summary == campaign_bundle.summary["coverage"]


# --- in a reader -------------------------------------------------------------


@pytest.mark.skipif(shutil.which("pdftotext") is None, reason="no poppler")
def test_poppler_reads_the_cover_findings_methods_and_appendix(campaign_bundle):
    path = campaign_bundle.path / "report.pdf"
    text = subprocess.run(
        ["pdftotext", "-layout", str(path), "-"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    pages = text.split("\f")
    assert "Campaign digest" in pages[0] and "Recipe" in pages[0]
    assert "Europe/Helsinki (asked: instrument)" in pages[0]
    assert "Authored by A. Author." in pages[1] and "$5 and $\\notacommand$" in pages[1]
    assert pages[1].count("Authored findings") == 1 and pages[1].count("Authored") == 2
    assert "**" not in pages[1] and "# What" not in pages[1]
    assert "Gap handling" in pages[-3] and "mascope_viz" in pages[-3]
    assert "data/species_series.csv" in pages[-2]
    assert "figures/<section>.png, .svg, .html and .json for" in pages[-2]
    assert "Campaign digest - campaign - page 1" in pages[0]
