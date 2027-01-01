"""
The narrative contract (``docs/dev/visual_digest.md``, section 2.7):
:mod:`mascope_viz.digest.findings`, which attaches the authored findings to
a bundle and lists their numbers that ``summary.json`` does not hold, on a
campaign digest of the short synthetic campaign (:mod:`fixtures.campaign`).
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pandas as pd
import pytest
from fixtures.campaign import generate
from fixtures.server import SCOPE
from test_views import SHORT, _sync

from mascope_viz import digest
from mascope_viz.digest import findings, recipes


#: The moment the module's digests are made.
NOW = pd.Timestamp("2026-08-02T09:30:15Z")

SKILL = Path(__file__).parents[1] / "src/mascope_viz/skill/SKILL.md"


@pytest.fixture(scope="module")
def short_store(tmp_path_factory):
    return _sync(generate(SHORT, seed=2), tmp_path_factory.mktemp("store"))


@pytest.fixture(scope="module")
def bundle(short_store, tmp_path_factory):
    """The campaign digest of the four days, with no findings."""
    made = recipes.digest("campaign", SCOPE, short_store, {"species": "top:5"})
    return digest.build(made, short_store, tmp_path_factory.mktemp("out"), now=NOW)


@pytest.fixture
def copy(bundle, tmp_path) -> Path:
    """A copy of the bundle a test may change."""
    return Path(shutil.copytree(bundle.path, tmp_path / bundle.path.name))


def _skill_example() -> str:
    """The findings of the skill's worked example."""
    match = re.search(r"```markdown\n(.*?)```", SKILL.read_text(), re.S)
    assert match, "SKILL.md has no example findings"
    return "\n".join(line[3:] for line in match.group(1).splitlines()) + "\n"


# --- the check -----------------------------------------------------------------


SUMMARY = {
    "n_samples": 4320,
    "coverage_fraction": 0.7531,
    "hours_missing": 24.0,
    "drift": -0.1234,
    "median": 1961630.4215,
    "big": 1234,
    "hour_max": 14,
    "species": [{"name": "compound 01", "formula": "C13H26O", "ratio": 3.8261}],
    "gaps": [{"start": "2026-06-03T03:00:00+03:00"}],
    "reading": "mascope 0.6.0",
    "flag": True,
}


def _missing(text: str, summary=SUMMARY) -> list[str]:
    return [number.text for number in findings.check(text, summary).missing]


@pytest.mark.parametrize(
    "text",
    [
        "4,320 samples",
        "4320 samples",
        "coverage of 75 %",
        "coverage of 75.3 percent",
        "a fraction of 0.75",
        "a gap of 24 h",
        "a median of 1.96 x 10^6",
        "a median of 1.96 × 10^6",
        "a median of 1.96e6",
        "about 2.0 million",
        "a median of 1,961,630",
        "1,200 of them",
        "a drift of -0.12",
        "a drift of −0.12",
        "a drift of 0.12",
        "a ratio of 3.8",
        "near 14:00",
        "on 2026-06-03",
        "from 2026-06-03 03:00",
        "from 2026-06-03T03:00:00",
        "in 2026",
        "compound 01",
        "read by mascope 0.6.0",
        "C13H26O and C10H16O3H+ and ion:ti0007",
        "1. First.\n2. Second.\n10) Tenth.",
        "over 2026-06-03..2026-06-03",
        "at hours 1..14",
        "24 x 10^0 of them",
    ],
)
def test_a_number_summary_json_holds_within_rounding_passes(text):
    assert _missing(text) == []


@pytest.mark.parametrize(
    ("text", "missing"),
    [
        ("4,321 samples", ["4,321"]),
        ("coverage of 76 %", ["76 %"]),
        ("a fraction of 0.76", ["0.76"]),
        ("a drift of +0.12", ["+0.12"]),
        ("a median of 1.97 x 10^6", ["1.97 x 10^6"]),
        ("about 3 million", ["3 million"]),
        ("1,300 of them", ["1,300"]),
        ("100 of them", ["100"]),
        ("a ratio of 3.9", ["3.9"]),
        ("near 15:00", ["15:00"]),
        ("near 14:30", ["14:30"]),
        ("on 2026-06-04", ["2026-06-04"]),
        ("from 2026-06-03 04:00", ["2026-06-03 04:00"]),
        ("rose by 37.5 % after 0.6.0", ["37.5 %"]),
        ("in 2025", ["2025"]),
        # A true value beside an invented one
        ("4,320 samples, 17 of them flagged", ["17"]),
        # A window's end, after ..
        ("over 2026-06-03..2026-06-07", ["2026-06-07"]),
        ("at hours 1..17", ["17"]),
        # No ^, no power of ten: 24 and 1000, not 24 x 10^0
        ("24 x 1000 bins", ["1000"]),
        ("1.96 x 106", ["1.96", "106"]),
    ],
)
def test_a_number_summary_json_does_not_hold_is_listed(text, missing):
    assert _missing(text) == missing


def test_a_time_of_day_is_one_a_summary_time_names_not_its_zone_offset():
    summary = {"at": "2026-06-03T05:00:00.25+03:00", "end": "2026-06-04T00:00:00Z"}
    assert _missing("at 05:00 on 2026-06-03, until 2026-06-04", summary) == []
    assert _missing("at 03:00", summary) == ["03:00"]
    assert _missing("an offset of 3", summary) == ["3"]


def test_a_bool_is_no_number():
    assert _missing("1 flag", {"flag": True}) == ["1"]


def test_the_numbers_of_summary_texts_and_keys_count():
    summary = {"by_hour": {"14": 2.5}, "cadence": "10min", "label": "week 23"}
    assert _missing("hour 14, 10 min, week 23, 2.5", {}) == ["14", "10", "23", "2.5"]
    assert _missing("hour 14, 10 min, week 23, 2.5", summary) == []


def test_every_number_is_counted_and_each_missing_one_located():
    text = "First line, 4,320.\n\n- then 999 and 75 %\n"
    found = findings.check(text, SUMMARY, first_line=5)
    assert [n.text for n in found.numbers] == ["4,320", "999", "75 %"]
    assert not found.ok
    (number,) = found.missing
    assert (number.text, number.kind, number.line, number.column) == (
        "999",
        "number",
        7,
        8,
    )
    assert number.excerpt == "- then 999 and 75 %"
    assert found.to_dict() == {
        "ok": False,
        "n_numbers": 3,
        "n_missing": 1,
        "missing": [number.to_dict()],
    }
    kinds = [n.kind for n in findings.check("2026-06-03 at 14:00", SUMMARY).numbers]
    assert kinds == ["date", "time"]


def test_no_numbers_pass():
    assert findings.check("The series shows a daily cycle.", SUMMARY).ok


# --- the file ------------------------------------------------------------------


def test_the_narrative_reads_without_the_head_it_was_written_under():
    text = "# Mine\n\n> a quote of my own\n\nBody.\n"
    written = findings.document(text, "A. Author")
    assert written.startswith("# Authored findings\n\n> **Authored by A. Author.** ")
    assert findings.narrative(written) == text
    assert findings.narrative(findings.document(text)) == text
    # A file written by hand is narrative whole
    assert findings.narrative("# Findings\n\nBy hand.\n") == "# Findings\n\nBy hand.\n"


# --- a bundle ------------------------------------------------------------------


def test_the_skills_example_findings_pass_on_the_fixture(bundle, copy):
    """The worked example of SKILL.md holds numbers of this digest only."""
    draft = copy.parent / "draft.md"
    draft.write_text(_skill_example())
    found = findings.check_bundle(copy, draft)
    assert found.ok, found.missing
    assert len(found.numbers) >= 8
    invented = _skill_example().replace("of 3.8", "of 4.2")
    draft.write_text(invented)
    assert [n.text for n in findings.check_bundle(copy, draft).missing] == ["4.2"]


def test_a_bundles_findings_are_checked_from_their_first_line(copy):
    findings.attach(copy, "Fine: 4,320.\n\nInvented: 123,456.789.\n", "A. Author")
    found = findings.check_bundle(copy)
    (number,) = found.missing
    assert number.text == "123,456.789"
    lines = (copy / "findings.md").read_text().split("\n")
    assert lines[number.line - 1] == "Invented: 123,456.789."


def test_a_bundle_without_findings_has_none_to_check(copy):
    with pytest.raises(findings.NoFindings, match="no findings.md"):
        findings.check_bundle(copy)


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (lambda p: (p / "manifest.json").unlink(), "no manifest.json"),
        (lambda p: (p / "summary.json").write_text("{"), "summary.json does not read"),
        (lambda p: (p / "manifest.json").write_text("[]"), "lists no sections"),
        (lambda p: (p / "summary.json").write_text("[]"), "no JSON object"),
    ],
)
def test_a_directory_that_is_no_bundle_is_refused(copy, change, why):
    change(copy)
    with pytest.raises(findings.NotABundle, match=why):
        findings.check_bundle(copy)
    with pytest.raises(findings.NotABundle, match=why):
        findings.attach(copy, "x")


def test_no_directory_is_no_bundle(tmp_path):
    with pytest.raises(findings.NotABundle, match="no directory"):
        findings.check_bundle(tmp_path / "nothing")


# --- attaching -----------------------------------------------------------------


def test_attaching_writes_the_findings_and_draws_the_report_and_page_again(
    bundle, copy
):
    before = json.loads((copy / "manifest.json").read_text())
    attached = findings.attach(copy, "The series shows 4,320 samples.\n", "A. Author")
    assert attached.path == copy
    assert (copy / "findings.md").read_text() == findings.document(
        "The series shows 4,320 samples.\n", "A. Author"
    )
    manifest = json.loads((copy / "manifest.json").read_text())
    assert manifest == attached.manifest
    assert manifest["findings"] == {
        "file": "findings.md",
        "authored": True,
        "author": "A. Author",
    }
    assert manifest["files"] == [
        "summary.json",
        "manifest.json",
        "findings.md",
        "figures/plotly.min.js",
        "dashboard.html",
        "report.pdf",
    ]
    # The rest of the manifest as it was; the report one page longer
    assert manifest["report"]["n_pages"] == before["report"]["n_pages"] + 1
    assert manifest["report"]["pages"][1]["kind"] == "findings"
    for key in set(before) - {"findings", "files", "report", "dashboard"}:
        assert manifest[key] == before[key], key
    assert manifest["dashboard"]["plotlyjs"] == before["dashboard"]["plotlyjs"]
    page = (copy / "dashboard.html").read_text(encoding="utf-8")
    assert '<h2 id="findings-title">Authored findings</h2>' in page
    assert "<strong>Authored by A. Author.</strong>" in page
    assert '<a href="#findings">Authored findings</a>' in page
    assert attached.summary == bundle.summary
    assert set(attached.figures) == set(bundle.figures)


def test_attaching_later_writes_the_report_a_build_with_them_writes(
    short_store, bundle, copy, tmp_path
):
    text, author = "The series shows 4,320 samples.\n", "A. Author"
    findings.attach(copy, text, author)
    made = recipes.digest(
        "campaign", SCOPE, short_store, {"species": "top:5"},
        findings=text, author=author,
    )  # fmt: skip
    built = digest.build(made, short_store, tmp_path / "built", now=NOW)
    assert (copy / "report.pdf").read_bytes() == (
        built.path / "report.pdf"
    ).read_bytes()
    assert (copy / "findings.md").read_bytes() == (
        built.path / "findings.md"
    ).read_bytes()
    manifest = json.loads((copy / "manifest.json").read_text())
    for key in ("findings", "files"):
        assert manifest[key] == built.manifest[key]


def test_attaching_again_replaces_the_findings(copy):
    findings.attach(copy, "First: 4,320.\n", "A. Author")
    findings.attach(copy, "Second: 4,320.\n", "B. Author")
    written = (copy / "findings.md").read_text()
    assert "Second" in written and "First" not in written
    manifest = json.loads((copy / "manifest.json").read_text())
    assert manifest["findings"]["author"] == "B. Author"
    assert manifest["files"].count("findings.md") == 1
    assert manifest["files"].count("report.pdf") == 1
    assert manifest["report"]["pages"][1]["kind"] == "findings"
    assert [p["kind"] for p in manifest["report"]["pages"]].count("findings") == 1


def test_attaching_the_bundles_own_findings_again_keeps_one_head(copy):
    findings.attach(copy, "The series shows 4,320 samples.\n", "A. Author")
    page = (copy / "dashboard.html").read_text(encoding="utf-8")
    heads = page.count(findings.HEADING)
    edited = (copy / "findings.md").read_text().replace("4,320", "4320")
    findings.attach(copy, edited, "B. Author")
    written = (copy / "findings.md").read_text()
    assert written == findings.document("The series shows 4320 samples.", "B. Author")
    page = (copy / "dashboard.html").read_text(encoding="utf-8")
    assert page.count(findings.HEADING) == heads and "A. Author" not in page
    assert page.count("Authored by") == 1


@pytest.mark.skipif(shutil.which("pdftotext") is None, reason="no poppler")
def test_the_reports_findings_page_names_the_author(copy):
    findings.attach(copy, "The series shows 4,320 samples.\n", "A. Author")
    text = subprocess.run(
        ["pdftotext", "-f", "2", "-l", "2", str(copy / "report.pdf"), "-"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert text.startswith("Authored findings\nAuthored by A. Author. This narrative")
    assert "The series shows 4,320 samples." in text


def test_attaching_draws_a_static_page_static_and_no_report_when_there_was_none(
    short_store, tmp_path
):
    made = recipes.digest("qa", SCOPE, short_store)
    built = digest.build(
        made, short_store, tmp_path, now=NOW, report=False, static=True
    )
    attached = findings.attach(built.path, "Text.", "A. Author")
    assert attached.manifest["report"] is None
    assert not (built.path / "report.pdf").exists()
    assert attached.manifest["dashboard"]["static"] is True
    page = (built.path / "dashboard.html").read_text(encoding="utf-8")
    assert "<script" not in page and "Authored by A. Author." in page
    assert attached.manifest["files"][-1] == "dashboard.html"


def test_attaching_writes_no_page_when_the_build_wrote_none(short_store, tmp_path):
    made = recipes.digest("qa", SCOPE, short_store)
    built = digest.build(made, short_store, tmp_path, now=NOW, dashboard=False)
    attached = findings.attach(built.path, "Text.", "A. Author")
    assert attached.manifest["dashboard"] is None
    assert not (built.path / "dashboard.html").exists()
    assert attached.manifest["report"]["pages"][1]["kind"] == "findings"
    assert attached.manifest["files"][-1] == "report.pdf"


def test_attaching_draws_the_report_and_page_as_the_build_did(short_store, tmp_path):
    made = recipes.digest("qa", SCOPE, short_store)
    built = digest.build(
        made, short_store, tmp_path, now=NOW, dpi=60, dashboard_plotlyjs="cdn",
        budget=1,
    )  # fmt: skip
    pictures = built.manifest["dashboard"]["pictures"]
    assert pictures
    attached = findings.attach(built.path, "Text.", "A. Author")
    assert attached.manifest["report"]["dpi"] == 60
    assert attached.manifest["dashboard"]["plotlyjs"] == "cdn"
    assert attached.manifest["dashboard"]["pictures"] == pictures


def test_attaching_without_an_author_says_authored_alone(copy):
    attached = findings.attach(copy, "Text.")
    assert attached.manifest["findings"]["author"] is None
    page = (copy / "dashboard.html").read_text(encoding="utf-8")
    assert "<strong>Authored.</strong>" in page


def test_a_bundle_without_its_figure_documents_is_refused_and_left_alone(copy):
    (copy / "figures/coverage.json").unlink()
    before = (copy / "manifest.json").read_bytes()
    with pytest.raises(findings.NoFigures, match="section.s. coverage"):
        findings.attach(copy, "Text.", "A. Author")
    assert not (copy / "findings.md").exists()
    assert (copy / "manifest.json").read_bytes() == before


@pytest.mark.parametrize(
    ("text", "author", "message"),
    [
        (None, "A. Author", "not text"),
        ("Text.", "", "empty"),
        ("Text.", "a\nb", "line"),
        ("Text.", "a\tb", "control character"),
        ("Text.", "a\x1bb", "control character"),
        ("Text.", "a\x7fb", "control character"),
    ],
)
def test_attaching_refuses_what_it_cannot_take(copy, text, author, message):
    with pytest.raises(findings.InvalidFindings, match=message):
        findings.attach(copy, text, author)
    assert not (copy / "findings.md").exists()
