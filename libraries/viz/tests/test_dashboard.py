"""
The dashboard (``docs/dev/visual_digest.md``, section 2.6): one HTML page
over a digest's bundle, interactive with plotly.js inlined or from the CDN,
or static with the SVGs and no script; :mod:`mascope_viz.digest.html`, and
the point budget :func:`mascope_viz.digest.build` keeps each figure to.

These test the page's structure, not its pixels: what it holds, where, and
that it is well-formed. The ``campaign`` bundle is drawn once for the
module, over the synthetic month (:mod:`fixtures.campaign`).
"""

import base64
import dataclasses
import hashlib
import html.parser
import importlib
import json
import re
from pathlib import Path

import pandas as pd
import pytest
from fixtures.campaign import HALIDE_NEGATIVE, generate
from fixtures.server import SCOPE, FakeClient
from test_views import _sync

from mascope_viz import digest
from mascope_viz.data.scope import Scope
from mascope_viz.digest import html as dashboard
from mascope_viz.digest import recipes
from mascope_viz.digest.model import Cover, Digest, Section
from mascope_viz.render import common, theme


build_module = importlib.import_module("mascope_viz.digest.build")

#: The moment the module's digests are made.
NOW = pd.Timestamp("2026-08-02T09:30:15Z")

#: Findings with markup in them, which the page shows as text.
FINDINGS = """# What the month shows

The **TIC** held _steady_ until the 12th; see `summary.json`.

- a step on the 12th <script>alert("findings")</script>
- the daily cycle of compound 07
"""

#: A name a server could hold, which must never become markup.
HOSTILE = '<script>alert("name")</script>'


@pytest.fixture(scope="module")
def month(halide_campaign, tmp_path_factory):
    """The halide month, synced."""
    return _sync(halide_campaign, tmp_path_factory.mktemp("store"))


@pytest.fixture(scope="module")
def campaign_bundle(month, tmp_path_factory):
    made = recipes.digest("campaign", SCOPE, month)
    made = dataclasses.replace(made, findings=FINDINGS, author=HOSTILE)
    return digest.build(
        made, month, tmp_path_factory.mktemp("out"), now=NOW, report=False
    )


@pytest.fixture(scope="module")
def page(campaign_bundle):
    return _Page((campaign_bundle.path / "dashboard.html").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def static(campaign_bundle, tmp_path_factory):
    path = tmp_path_factory.mktemp("static") / "static.html"
    written = dashboard.build(campaign_bundle, path, static=True)
    return written, _Page(path.read_text(encoding="utf-8"))


def _small(sections, **kwargs) -> Digest:
    return Digest(SCOPE, sections, Cover("A digest"), **kwargs)


# --- reading a page ------------------------------------------------------------


#: Elements with no end tag.
VOID = {"meta", "link", "br", "hr", "img", "input", "source", "col", "wbr"}


class _Page(html.parser.HTMLParser):
    """A page parsed: its elements in order, as ``(tag, attributes, text
    directly inside)``, every id, and every element closed in order, as a
    validator requires. SVG's self-closed elements are closed."""

    def __init__(self, text: str):
        super().__init__(convert_charrefs=True)
        self.text = text
        self.elements: list[tuple[str, dict[str, str], list[str]]] = []
        self.open: list[tuple[str, list[str]]] = []
        self.ids: list[str] = []
        self.errors: list[str] = []
        self.doctype = None
        self.feed(text)
        self.close()
        if self.open:
            self.errors.append(f"left open: {[tag for tag, _ in self.open]}")

    def handle_decl(self, decl):
        self.doctype = decl

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if len(attributes) != len(attrs):
            self.errors.append(f"<{tag}> has an attribute twice")
        texts: list[str] = []
        self.elements.append((tag, attributes, texts))
        if "id" in attributes:
            self.ids.append(attributes["id"])
        if tag not in VOID:
            self.open.append((tag, texts))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.open.pop()

    def handle_endtag(self, tag):
        if not self.open or self.open[-1][0] != tag:
            self.errors.append(f"</{tag}> closes {self.open[-1:] or 'nothing'}")
            return
        self.open.pop()

    def handle_data(self, data):
        if self.open:
            self.open[-1][1].append(data)

    def all(self, tag: str, **attributes) -> list[tuple[dict[str, str], str]]:
        """The elements *tag* with *attributes* (``class_`` for class): each
        one's attributes and the text directly inside it."""
        wanted = {k.rstrip("_"): v for k, v in attributes.items()}
        return [
            (attrs, "".join(texts))
            for name, attrs, texts in self.elements
            if name == tag and all(attrs.get(k) == v for k, v in wanted.items())
        ]

    def tags(self) -> set[str]:
        return {name for name, _, _ in self.elements}

    def figure(self, section_id: str) -> dict:
        (_, text), *more = self.all("script", id=f"figure-{section_id}")
        assert not more
        return json.loads(text)


def _section_ids(page: _Page) -> list[str]:
    return [a["id"].removeprefix("section-") for a, _ in page.all("section")]


def _merged(base, patch):
    """*patch* merged into *base* as the page's script merges it."""
    if isinstance(patch, dict) and isinstance(patch.get("__items__"), list):
        return [
            b if p is None else _merged(b, p) for b, p in zip(base, patch["__items__"])
        ]
    if isinstance(patch, dict) and isinstance(base, dict):
        out = dict(base)
        for key, value in patch.items():
            out[key] = _merged(base[key], value) if key in base else value
        return out
    return patch


# --- the page ------------------------------------------------------------------


def test_the_bundle_holds_its_dashboard(campaign_bundle):
    assert (campaign_bundle.path / "dashboard.html").exists()
    assert "dashboard.html" in campaign_bundle.manifest["files"]
    written = campaign_bundle.manifest["dashboard"]
    assert written["file"] == "dashboard.html"
    assert written["plotlyjs"] == "inline" and written["static"] is False
    assert written["error"] is None and written["pictures"] == []
    assert written["bytes"] == (campaign_bundle.path / "dashboard.html").stat().st_size
    manifest = json.loads((campaign_bundle.path / "manifest.json").read_text())
    assert manifest["dashboard"] == written


def test_the_page_is_well_formed(page, static):
    _, static_page = static
    for parsed in (page, static_page):
        assert parsed.errors == []
        assert parsed.doctype == "DOCTYPE html"
        assert len(parsed.ids) == len(set(parsed.ids))
        ((html_attrs, _),) = parsed.all("html")
        assert html_attrs["lang"] == "en"
        assert parsed.all("meta", name="viewport")
        assert [t for _, t in parsed.all("title")] == ["Campaign digest"]


def test_every_section_in_order_with_its_title_and_caption(campaign_bundle, page):
    sections = campaign_bundle.manifest["sections"]
    assert _section_ids(page) == [s["id"] for s in sections]
    headings = [t for a, t in page.all("h2") if a.get("id", "").startswith("section-")]
    assert headings == [s["title"] for s in sections]
    assert all(s["caption"] for s in sections)
    assert [t for _, t in page.all("figcaption")] == [s["caption"] for s in sections]
    # Each subtitle on the page, as the figure has it
    subtitles = [t for _, t in page.all("p", class_="subtitle")]
    assert subtitles == [s["subtitle"] for s in sections]
    assert any("coarsened from" in text for text in subtitles)


def test_the_contents_lead_with_the_findings_and_end_with_the_manifest(
    campaign_bundle, page
):
    links = [a["href"] for a, _ in page.all("a") if a.get("href", "").startswith("#")]
    sections = [f"#section-{s['id']}" for s in campaign_bundle.manifest["sections"]]
    contents = links[: len(sections) + 2]
    assert contents == ["#findings", *sections, "#manifest"]
    assert set(contents[1:-1]) <= set(f"#{i}" for i in page.ids)


def test_the_contents_number_each_section_as_its_heading(campaign_bundle, page):
    # An ordered list numbers an item by its value, else the one before
    # plus one: as a browser does, with Findings leading the list
    nav = page.text[page.text.index("<nav") : page.text.index("</nav>")]
    items = _Page(nav).all("li")
    shown, number = [], 0
    for attrs, _ in items:
        number = int(attrs["value"]) if "value" in attrs else number + 1
        shown.append((attrs.get("class"), number))
    headings = [int(t) for _, t in page.all("span", class_="number")]
    sections = campaign_bundle.manifest["sections"]
    assert headings == list(range(1, len(sections) + 1))
    # Findings and Manifest, unnumbered, around the sections
    assert [cls for cls, _ in shown] == ["aside", *[None] * len(sections), "aside"]
    assert [n for cls, n in shown if cls is None] == headings
    assert "nav li.aside { list-style: none; }" in page.text


def test_the_findings_lead_labelled_as_authored(page):
    text = page.text
    findings = text.index('id="findings"')
    assert findings < text.index('id="section-scope_summary"')
    assert "<strong>TIC</strong>" in text and "<em>steady</em>" in text
    assert "<code>summary.json</code>" in text
    assert '<h2 id="findings-title">Authored findings</h2>' in text
    # The author's name, a value: never markup
    assert (
        "<strong>Authored by &lt;script&gt;alert(&quot;name&quot;)&lt;/script&gt;."
        "</strong> This narrative was written"
    ) in text
    # The heading of findings.md and its label are the page's own
    assert "What the month shows</h3>" in text
    # once: findings.md's own heading and label are not repeated
    assert text.count("Authored by") == 1
    assert "<h3>Authored findings</h3>" not in text
    # Markup in the findings is text
    assert "&lt;script&gt;alert(&quot;findings&quot;)&lt;/script&gt;" in text


def test_the_manifest_is_the_footer(campaign_bundle, page):
    ((footer, _),) = page.all("footer", id="manifest")
    text = page.text[page.text.index('<footer id="manifest"') :]
    manifest = campaign_bundle.manifest
    assert manifest["name"] in text and manifest["generated_utc"] in text
    assert f"mascope_viz {manifest['versions']['mascope_viz']}" in text
    for section in manifest["sections"]:
        assert f'<a href="#section-{section["id"]}">{section["id"]}</a>' in text
    # The zone the figures are drawn in, and the scope's name for it
    assert "Europe/Helsinki (instrument)" in page.text


def test_plotlyjs_is_inlined_once_and_nothing_is_fetched(page):
    from plotly.offline import get_plotlyjs

    scripts = page.all("script")
    assert all("src" not in attrs for attrs, _ in scripts)
    assert page.text.count(get_plotlyjs()) == 1
    # No other resource either: the page opens offline
    own = page.text.replace(get_plotlyjs(), "")
    assert not re.search(r'\s(?:src|href)="(?!#)', own)


def test_the_page_ticks_its_time_axes_again_when_their_range_changes(page):
    """plotly.js keeps a list of ticks as it is: the page's script ticks
    each figure's time axes again, by the tick rule, after drawing it."""
    scripts = "".join(body for _, body in page.all("script"))
    source = Path(common.__file__).with_name("time_ticks.js").read_text()
    assert source in scripts
    assert "MascopeTimeTicks.follow(plot);" in scripts
    assert scripts.index("var MascopeTimeTicks") < scripts.index(
        "MascopeTimeTicks.follow(plot);"
    )


def test_each_figure_is_its_json_once_with_the_dark_themes_changes(
    campaign_bundle, page
):
    plots = page.all("div", class_="plot")
    figures = campaign_bundle.figures
    assert [a["data-figure"] for a, _ in plots] == [f"figure-{i}" for i in figures]
    for section_id, fig in figures.items():
        document = page.figure(section_id)
        assert set(document) == {"figure", "dark", "config"}
        light = document["figure"]
        assert light["layout"]["paper_bgcolor"] == theme.LIGHT.paper
        assert document["config"]["displaylogo"] is False
        # The page says the title, the subtitle and the notes
        assert light["layout"]["title"]["text"] == ""
        texts = [a.get("text") for a in light["layout"].get("annotations", [])]
        assert not any(
            fig.notes and note in (t or "") for t in texts for note in fig.notes
        )
        # Its height is the page's
        height = int(light["layout"]["height"])
        assert f'[id="plot-{section_id}"] {{ height: {height}px; }}' in page.text
        # The dark theme is a patch, without the data again
        dark = _merged(light, document["dark"])
        assert dark["layout"]["paper_bgcolor"] == theme.DARK.paper
        assert dark["layout"]["font"]["color"] == theme.DARK.text
        for patch in document["dark"].get("data", {}).get("__items__", []):
            assert patch is None or not {"x", "y", "z"} & set(patch)


def test_the_page_states_the_title_subtitle_and_notes_not_the_figure(campaign_bundle):
    from mascope_viz import render
    from mascope_viz.render import common

    fig = campaign_bundle.figures["instrument_signal"]
    assert fig.notes
    drawn = json.loads(render.plotly(fig).to_json())["layout"]
    bare, _ = dashboard._plotly(fig, theme.LIGHT)
    layout = bare["layout"]
    arrangement = common.arrange(fig, theme.LIGHT)
    header, footer = round(arrangement.header), round(arrangement.footer)
    assert layout["title"]["text"] == "" and fig.title in drawn["title"]["text"]
    assert layout["margin"]["t"] == drawn["margin"]["t"] - header
    # The notes' annotation alone is gone, and the room under it
    assert len(layout["annotations"]) == len(drawn["annotations"]) - 1
    assert layout["margin"]["b"] == drawn["margin"]["b"] - footer
    # The slider under the series takes its room within the plot
    assert layout["height"] == drawn["height"] - header - footer


def test_the_dark_patch_is_what_the_dark_theme_draws(campaign_bundle):
    fig = campaign_bundle.figures["instrument_signal"]
    light, _ = dashboard._plotly(fig, theme.LIGHT)
    dark, _ = dashboard._plotly(fig, theme.DARK)
    assert _merged(light, dashboard._diff(light, dark)) == dark
    assert dashboard._diff(light, light) == {}


def _unset(value):
    """*value* with every key whose value is None left out, as plotly
    reads a null: the attribute's default."""
    if isinstance(value, dict):
        return {k: _unset(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_unset(item) for item in value]
    return value


def test_the_dark_patch_unsets_a_key_the_dark_theme_drops():
    light = {
        "layout": {"bgcolor": "#fff", "shapes": [{"x": 1, "fillcolor": "#eee"}]},
        "data": [{"y": [1, 2]}],
    }
    dark = {"layout": {"shapes": [{"x": 1}]}, "data": [{"y": [1, 2]}]}
    patch = dashboard._diff(light, dark)
    assert patch == {
        "layout": {"shapes": {"__items__": [{"fillcolor": None}]}, "bgcolor": None}
    }
    assert _unset(_merged(light, patch)) == dark


def test_numbers_keep_six_significant_digits(page):
    values = page.figure("instrument_signal")["figure"]["data"][0]["y"]
    numbers = [v for v in values if isinstance(v, float)]
    assert numbers
    assert all(len(f"{abs(v):e}".split("e")[0].replace(".", "").rstrip("0")) <= 6
               for v in numbers)  # fmt: skip


def test_a_range_slider_under_every_series_longer_than_a_week(campaign_bundle, page):
    assert campaign_bundle.manifest["dashboard"]["sliders"] == [
        "instrument_signal",
        "species_series",
    ]

    def sliders(section_id):
        layout = page.figure(section_id)["figure"]["layout"]
        return sorted(
            name
            for name, axis in layout.items()
            if name.startswith("xaxis")
            and (axis.get("rangeslider") or {}).get("visible")
        )

    # The panels share their time axis: one slider, under the lowest panel
    assert len(sliders("species_series")) == 1
    species = page.figure("species_series")["figure"]["layout"]
    xaxes = sorted(
        (n for n in species if n.startswith("xaxis")),
        key=lambda n: species[n]["anchor"],
    )
    (axis,) = sliders("species_series")
    lowest = min(species[n.replace("xaxis", "yaxis")]["domain"][0] for n in xaxes)
    assert species[axis.replace("xaxis", "yaxis")]["domain"][0] == lowest
    # Hours of the day and categories are no time series
    for section_id in ("diurnal", "period_boxes", "van_krevelen", "coverage"):
        assert sliders(section_id) == []


def test_no_slider_under_a_week(month, tmp_path):
    week = {"start": "2026-06-10", "end": "2026-06-16"}
    made = _small([Section("instrument_signal", week)])
    bundle = digest.build(made, month, tmp_path, now=NOW, report=False)
    assert bundle.manifest["dashboard"]["sliders"] == []
    parsed = _Page((bundle.path / "dashboard.html").read_text(encoding="utf-8"))
    layout = parsed.figure("instrument_signal")["figure"]["layout"]
    assert not any(
        (axis.get("rangeslider") or {}).get("visible")
        for name, axis in layout.items()
        if name.startswith("xaxis")
    )


# --- the CDN form and the static form ------------------------------------------


def test_the_cdn_form_is_under_a_megabyte(campaign_bundle, tmp_path):
    from plotly.offline import get_plotlyjs, get_plotlyjs_version

    path = tmp_path / "cdn.html"
    written = dashboard.build(campaign_bundle, path, plotlyjs="cdn")
    assert written.plotlyjs == "cdn" and written.size == path.stat().st_size
    assert written.size < 1_000_000
    parsed = _Page(path.read_text(encoding="utf-8"))
    assert parsed.errors == []
    ((attrs, _),) = [s for s in parsed.all("script") if "src" in s[0]]
    assert attrs["src"] == f"https://cdn.plot.ly/plotly-{get_plotlyjs_version()}.min.js"
    integrity = base64.b64encode(hashlib.sha256(get_plotlyjs().encode()).digest())
    assert attrs["integrity"] == "sha256-" + integrity.decode()
    assert attrs["crossorigin"] == "anonymous"
    # The same page but for how it loads plotly.js
    inline = (campaign_bundle.path / "dashboard.html").read_text(encoding="utf-8")
    cdn = path.read_text(encoding="utf-8")
    assert cdn.replace(f"<script {_attributes(attrs)}></script>", "") == (
        inline.replace(f"<script>{get_plotlyjs()}</script>", "")
    )


def _attributes(attrs):
    return " ".join(f'{name}="{value}"' for name, value in attrs.items())


def test_the_static_form_has_no_script_and_the_same_structure(
    campaign_bundle, page, static
):
    written, parsed = static
    assert written.static is True and written.plotlyjs is None
    assert "script" not in parsed.tags()
    assert "<script" not in parsed.text.lower()
    # No handler that would run script either
    assert not re.search(r"\son[a-z]+\s*=", parsed.text, flags=re.I)
    assert "javascript:" not in parsed.text.lower()
    assert _section_ids(parsed) == _section_ids(page)
    assert [t for _, t in parsed.all("figcaption")] == [
        t for _, t in page.all("figcaption")
    ]
    assert [t for _, t in parsed.all("h2")] == [t for _, t in page.all("h2")]
    assert parsed.all("article", id="findings") and parsed.all("footer", id="manifest")
    # Every figure is its SVG, inline
    for section in campaign_bundle.manifest["sections"]:
        sid = section["id"]
        text = parsed.text
        part = text[text.index(f'id="section-{sid}"') :]
        part = part[: part.index("</section>")]
        assert part.count("<svg ") == 1, sid
        assert f'aria-label="{section["title"]}"' in part


def test_the_static_svgs_ids_are_their_own_and_their_references_kept(
    campaign_bundle, static
):
    _, parsed = static
    ids = set(parsed.ids)
    assert len(parsed.ids) == len(ids)
    references = re.findall(r'url\(#([^)]+)\)|href="#([^"]+)"', parsed.text)
    targets = {a or b for a, b in references}
    assert targets and targets <= ids
    # Each SVG's ids carry its section's id: two figures' never meet
    for section in campaign_bundle.manifest["sections"]:
        sid = section["id"]
        part = parsed.text[parsed.text.index(f'id="section-{sid}"') :]
        part = part[part.index("<svg ") : part.index("</svg>")]
        inner = re.findall(r'\sid="([^"]+)"', part)
        assert inner and all(i.startswith(f"{sid}-") for i in inner)
    assert "<?xml" not in parsed.text and "<metadata>" not in parsed.text


def test_the_static_form_is_written_by_build_when_asked(month, tmp_path):
    made = _small([Section("coverage", {}, "{n_files} files")])
    bundle = digest.build(made, month, tmp_path, now=NOW, static=True, report=False)
    assert bundle.manifest["dashboard"]["static"] is True
    assert bundle.manifest["dashboard"]["plotlyjs"] is None
    text = (bundle.path / "dashboard.html").read_text(encoding="utf-8")
    assert "<script" not in text and "<svg " in text
    assert "<figcaption>4320 files</figcaption>" in text


def test_no_dashboard_when_not_asked(month, tmp_path):
    made = _small([Section("coverage")])
    bundle = digest.build(made, month, tmp_path, now=NOW, dashboard=False, report=False)
    assert not (bundle.path / "dashboard.html").exists()
    assert bundle.manifest["dashboard"] is None
    assert "dashboard.html" not in bundle.manifest["files"]


def test_how_plotlyjs_loads_is_checked_before_anything_is_written(month, tmp_path):
    made = _small([Section("coverage")])
    with pytest.raises(ValueError, match="none of inline, cdn"):
        digest.build(made, month, tmp_path / "out", dashboard_plotlyjs="directory")
    assert not (tmp_path / "out").exists()
    with pytest.raises(ValueError, match="no whole number of marks"):
        digest.build(made, month, tmp_path / "out", budget=0)
    assert not (tmp_path / "out").exists()


def test_a_dashboard_that_cannot_be_written_leaves_the_bundle(
    month, tmp_path, monkeypatch
):
    def broken(bundle, path, **kwargs):
        path.write_text("<!DOCTYPE html><html><head>")
        raise RuntimeError("no page today")

    monkeypatch.setattr(dashboard, "build", broken)
    made = _small([Section("coverage")])
    bundle = digest.build(made, month, tmp_path, now=NOW, report=False)
    assert bundle.manifest["dashboard"] == {
        "file": None,
        "plotlyjs": "inline",
        "static": False,
        "error": {"type": "RuntimeError", "message": "no page today"},
    }
    assert "dashboard.html" not in bundle.manifest["files"]
    assert not (bundle.path / "dashboard.html").exists()
    assert (bundle.path / "figures/coverage.svg").exists()
    assert bundle.manifest["sections"][0]["status"] == "drawn"


# --- sections not drawn --------------------------------------------------------


def test_a_section_not_drawn_says_why(month, tmp_path):
    made = _small(
        [
            Section("coverage"),
            Section("instrument_signal", {"reagents": ["ion:nothing"]}),
            Section("mass_defect"),
        ]
    )
    bundle = digest.build(made, month, tmp_path, now=NOW, report=False)
    parsed = _Page((bundle.path / "dashboard.html").read_text(encoding="utf-8"))
    assert parsed.errors == []
    errors = [t for _, t in parsed.all("p", class_="error")]
    failed = bundle.manifest["sections"][1]["error"]
    assert errors == [
        f"This chart could not be drawn. {failed['type']}: {failed['message']}",
        "This chart is not in this version of mascope_viz. "
        + bundle.manifest["sections"][2]["error"]["message"],
    ]
    statuses = [t for _, t in parsed.all("span", class_="status")]
    assert statuses == ["(failed)", "(unavailable)"]
    assert [a["data-figure"] for a, _ in parsed.all("div", class_="plot")] == [
        "figure-coverage"
    ]


# --- names are text ------------------------------------------------------------


@pytest.fixture(scope="module")
def hostile(tmp_path_factory):
    """A month whose dataset, mode and species carry markup in their names,
    synced, and its digest drawn in both forms."""
    campaign = generate(HALIDE_NEGATIVE, seed=0)
    species = campaign.tables["species"]
    species["name"] = '<img src="x" onerror="alert(1)">' + species["name"].astype(str)
    client = FakeClient(campaign)
    client.dataset_rows[0]["dataset_name"] = HOSTILE
    client.mode_name = "<b>mode</b>"
    scope = Scope(dataset=HOSTILE)
    store = _sync(client, tmp_path_factory.mktemp("store"), scope=scope)
    made = Digest(
        scope,
        [
            Section("scope_summary", {}, "{n_samples} samples"),
            Section("coverage", {}, "{n_files} files"),
            Section("species_series", {"species": "top:2"}),
        ],
        Cover(HOSTILE, about=HOSTILE),
        findings=HOSTILE,
    )
    out = tmp_path_factory.mktemp("out")
    bundle = digest.build(made, store, out, now=NOW)
    static_path = out / "static.html"
    dashboard.build(bundle, static_path, static=True)
    return bundle, [
        (bundle.path / "dashboard.html").read_text(encoding="utf-8"),
        static_path.read_text(encoding="utf-8"),
    ]


def test_names_from_mascope_are_text_never_markup(hostile):
    bundle, pages = hostile
    assert bundle.failed == []
    for text in pages:
        parsed = _Page(text)
        assert parsed.errors == []
        # No element any name could have made
        assert not {"img", "b"} & parsed.tags()
        assert 'alert("name")' not in "".join(t for _, t in parsed.all("script"))
        assert "onerror" not in "".join(
            k for _, attrs, _ in parsed.elements for k in attrs
        )
        # The names are on the page, as text
        assert [t for _, t in parsed.all("title")] == [HOSTILE]
        assert [t for _, t in parsed.all("h1")] == [HOSTILE]
        assert "&lt;script&gt;alert(&quot;name&quot;)&lt;/script&gt;" in text
    # In a figure's JSON, nothing can close its element
    interactive = _Page(pages[0])
    bodies = [
        body
        for attrs, body in interactive.all("script")
        if attrs.get("type") == "application/json"
    ]
    assert len(bodies) == 3
    for body in bodies:
        assert "<" not in body and ">" not in body and "&" not in body
    # The names, escaped for plotly.js, which reads HTML in its texts
    assert "\\u0026lt;img" in "".join(bodies)
    document = interactive.figure("species_series")
    names = [trace.get("name") or "" for trace in document["figure"]["data"]]
    assert any(name.startswith("&lt;img") for name in names)


# --- the point budget ----------------------------------------------------------


def test_a_figure_over_the_budget_is_drawn_at_a_coarser_cadence(month, tmp_path):
    made = _small(
        [
            Section("instrument_signal"),
            Section("coverage"),
            Section("species_series", {"species": "top:2"}),
            Section("diurnal", {"species": "top:2"}),
        ]
    )
    bundle = digest.build(made, month, tmp_path, now=NOW, budget=600)
    assert bundle.manifest["budget"] == 600
    by_id = {s["id"]: s for s in bundle.manifest["sections"]}
    signal = by_id["instrument_signal"]
    # 720 hourly bins over the month, then 30 days
    assert signal["coarsened_from"] == "1h"
    assert signal["params"]["cadence"] == "1D"
    assert signal["marks"] == dashboard.marks(bundle.figures["instrument_signal"])
    assert signal["marks"] < 40
    assert signal["subtitle"].endswith(
        "; coarsened from 1h to 1D to keep within 600 marks"
    )
    fig = bundle.figures["instrument_signal"]
    assert fig.subtitle == signal["subtitle"] and fig.context.cadence == "1D"
    # The figure's files and summary are the coarser figure's
    assert len(pd.read_csv(bundle.path / "data/instrument_signal.csv")) == len(fig.data)
    assert bundle.summary["instrument_signal"] == fig.summary
    # coverage's cells: 1440 hourly, then by the day
    assert by_id["coverage"]["coarsened_from"] == "1h"
    assert by_id["coverage"]["marks"] <= 600
    # The series chart keeps to the budget itself, given it
    species = by_id["species_series"]
    assert species["params"]["budget"] == 600
    assert (
        species["coarsened_from"] == bundle.summary["species_series"]["coarsened_from"]
    )
    assert species["coarsened_from"] is not None and species["marks"] <= 600
    # Within it, nothing is coarsened
    assert by_id["diurnal"]["coarsened_from"] is None
    assert by_id["diurnal"]["marks"] <= 600


def test_the_budget_takes_the_first_coarser_cadence_that_fits(month, tmp_path):
    made = _small([Section("instrument_signal", {"cadence": "10min"})])
    bundle = digest.build(made, month, tmp_path, now=NOW, budget=1000)
    entry = bundle.manifest["sections"][0]
    # 4320 ten-minute bins, then 720 hourly ones: not on to the day
    assert entry["coarsened_from"] == "10min"
    assert entry["params"]["cadence"] == "1h" and entry["marks"] == 720


def test_a_figure_still_over_at_the_coarsest_cadence_says_so(month, tmp_path):
    made = _small([Section("spectrogram")])
    bundle = digest.build(made, month, tmp_path, now=NOW, budget=1000)
    entry = bundle.manifest["sections"][0]
    # Hourly, then by the day: still over, and drawn at the day
    assert entry["coarsened_from"] == "1h" and entry["params"]["cadence"] == "1D"
    assert entry["marks"] > 1000
    assert entry["subtitle"].endswith(
        "; coarsened from 1h to 1D; still over 1,000 marks"
    )
    assert "keep within" not in entry["subtitle"]
    parsed = _Page((bundle.path / "dashboard.html").read_text(encoding="utf-8"))
    assert [t for _, t in parsed.all("p", class_="subtitle")] == [entry["subtitle"]]
    assert [t for _, t in parsed.all("p", class_="over")] == [
        f"Drawn as a picture: its {entry['marks']:,} marks are more than the "
        "dashboard draws interactively (1,000)."
    ]


def test_a_figure_within_the_budget_is_drawn_as_asked(month, tmp_path):
    made = _small([Section("instrument_signal")])
    bundle = digest.build(made, month, tmp_path, now=NOW)
    entry = bundle.manifest["sections"][0]
    assert entry["coarsened_from"] is None and "cadence" not in entry["params"]
    assert entry["marks"] == 720 and "coarsened" not in entry["subtitle"]


def test_a_figure_still_over_the_budget_is_drawn_as_its_svg(campaign_bundle, tmp_path):
    path = tmp_path / "small.html"
    written = dashboard.build(campaign_bundle, path, budget=100)
    marks = {i: dashboard.marks(f) for i, f in campaign_bundle.figures.items()}
    over = [i for i, n in marks.items() if n > 100]
    assert over and len(over) < len(marks)
    assert written.pictures == over
    parsed = _Page(path.read_text(encoding="utf-8"))
    assert parsed.errors == []
    plotted = [
        a["data-figure"].removeprefix("figure-")
        for a, _ in parsed.all("div", class_="plot")
    ]
    assert plotted == [i for i in marks if i not in over]
    notes = [t for _, t in parsed.all("p", class_="over")]
    assert notes == [
        f"Drawn as a picture: its {marks[i]:,} marks are more than the dashboard "
        "draws interactively (100)."
        for i in over
    ]
    assert parsed.text.count('<div class="picture"><svg ') == len(over)
    # Every figure over it: plotly.js is not loaded at all
    sections = [s for s in campaign_bundle.manifest["sections"] if s["id"] in over]
    only_over = dataclasses.replace(
        campaign_bundle, manifest={**campaign_bundle.manifest, "sections": sections}
    )
    path = tmp_path / "none.html"
    written = dashboard.build(only_over, path, budget=100)
    assert written.pictures == over
    assert "<script" not in path.read_text(encoding="utf-8")


def test_a_bundle_without_its_figures_is_drawn_from_its_svgs(campaign_bundle, tmp_path):
    bare = dataclasses.replace(campaign_bundle, figures={})
    path = tmp_path / "bare.html"
    written = dashboard.build(bare, path)
    ids = [s["id"] for s in campaign_bundle.manifest["sections"]]
    assert written.pictures == ids and written.sliders == []
    parsed = _Page(path.read_text(encoding="utf-8"))
    assert parsed.errors == [] and "script" not in parsed.tags()
    assert [t for _, t in parsed.all("p", class_="over")] == [
        "Drawn as a picture: the bundle holds no figure to draw interactively."
    ] * len(ids)
    assert [t for _, t in parsed.all("p", class_="subtitle")] == [
        s["subtitle"] for s in campaign_bundle.manifest["sections"]
    ]
    assert parsed.text.count('<div class="picture"><svg ') == len(ids)


def test_a_missing_svg_is_said(campaign_bundle, tmp_path):
    import shutil

    copy = tmp_path / "copy"
    shutil.copytree(campaign_bundle.path, copy)
    (copy / "figures/coverage.svg").unlink()
    bare = dataclasses.replace(campaign_bundle, path=copy, figures={})
    parsed = _Page(dashboard.build(bare, static=True).path.read_text(encoding="utf-8"))
    assert [t for _, t in parsed.all("p", class_="error")] == [
        "figures/coverage.svg is missing."
    ]


def test_marks_count_every_plotted_row_and_no_table(campaign_bundle):
    figures = campaign_bundle.figures
    assert dashboard.marks(figures["scope_summary"]) == 0
    fig = figures["instrument_signal"]
    assert dashboard.marks(fig) == sum(len(fig.frame(p)) for p in fig.panels)


@pytest.mark.parametrize(
    ("cadence", "expected"),
    [("raw", pd.Timedelta(0)), ("1h", pd.Timedelta("1h")), ("1D", pd.Timedelta("1D")),
     ("auto", None), ("hour of day", None), ("week", None), (None, None)],
)  # fmt: skip
def test_a_cadence_as_a_duration(cadence, expected):
    assert build_module._duration(cadence) == expected


def test_a_coarser_cadence_as_the_chart_spells_it():
    from mascope_viz.charts.registry import Param

    assert build_module._spelled("1D", Param("cadence", "duration", "1h")) == "1D"
    choices = Param("cadence", "text", "auto", choices=("auto", "1h", "1d"))
    assert build_module._spelled("1D", choices) == "1d"
    assert build_module._spelled("1h", choices) == "1h"
    assert build_module._spelled("10min", choices) is None


# --- the findings' Markdown ----------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("# Head\n\nA *b* **c** `d`.", "<h3>Head</h3>\n<p>A <em>b</em> <strong>c</strong> <code>d</code>.</p>"),
        ("one\ntwo\n\nthree", "<p>one two</p>\n<p>three</p>"),
        ("- a\n- b\n  more\n\n1. c\n2. d", "<ul><li>a</li><li>b more</li></ul>\n<ol><li>c</li><li>d</li></ol>"),
        ("x <a href='y'>z</a> & [l](javascript:alert(1))",
         "<p>x &lt;a href=&#x27;y&#x27;&gt;z&lt;/a&gt; &amp; [l](javascript:alert(1))</p>"),
        ("2 * 3 * 4 and snake_case_name", "<p>2 * 3 * 4 and snake_case_name</p>"),
    ],
)  # fmt: skip
def test_the_findings_markdown(text, expected):
    assert dashboard.markdown(text) == expected


# --- the command line ----------------------------------------------------------


def test_build_writes_the_dashboard_of_a_bundle_again(campaign_bundle, tmp_path):
    path = tmp_path / "again" / "page.html"
    written = dashboard.build(campaign_bundle, path)
    assert path.read_bytes() == (campaign_bundle.path / "dashboard.html").read_bytes()
    assert written.to_dict() == {
        k: v for k, v in campaign_bundle.manifest["dashboard"].items() if k != "error"
    } | {"file": "page.html"}
