"""
Guards for the bullet check in `tooling/docs/build_help_content.py`.

Python-Markdown reads a `- ` line after a paragraph as more of the paragraph,
so a bullet after a list item's two-space continuation paragraph renders as
running text that opens with a literal `- `, and `mkdocs build --strict` warns
of nothing. The script reads the built site's HTML for such lines and fails the
Docs job and the frontend image's docs stage on one. These tests build a small
site of their own in `tmp_path` and read no doc, so they hold in every
checkout, also where the docs are not built.
"""

import importlib.util
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "tooling" / "docs" / "build_help_content.py"

if not SCRIPT.is_file():
    pytest.skip(
        "repo-root tooling/docs/build_help_content.py not available",
        allow_module_level=True,
    )


def _load():
    spec = importlib.util.spec_from_file_location("build_help_content", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def script():
    return _load()


def _site(tmp_path: Path, pages: dict[str, str]) -> Path:
    site = tmp_path / "site"
    for name, html in pages.items():
        page = site / name
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(html, encoding="utf-8")
    return site


# The shape the build gave the bullets after a two-space paragraph: running
# text whose lines open with `- `, before bold, plain text, a link and, from a
# nested bullet, an indent.
BROKEN = """<html><body>
<ul>
<li>A list item.</li>
</ul>
<p>A continuation paragraph
- <strong>The tier bar</strong> draws a bar,
- plain text after the dash,
- <a href="#x">a link</a> first,
  - <em>Rows</em>: a nested bullet.</p>
</body></html>
"""


def test_a_literal_bullet_is_found_with_its_page_and_line(script, tmp_path):
    site = _site(tmp_path, {"how-it-works/page/index.html": BROKEN})

    problems = script.literal_bullets(site)

    assert problems == [
        "how-it-works/page/index.html:6: - <strong>The tier bar</strong> draws a bar,",
        "how-it-works/page/index.html:7: - plain text after the dash,",
        'how-it-works/page/index.html:8: - <a href="#x">a link</a> first,',
        "how-it-works/page/index.html:9: - <em>Rows</em>: a nested bullet.</p>",
    ]


def test_dashes_inside_code_scripts_math_and_comments_pass(script, tmp_path):
    html = """<html><head>
<style>
- a style line
</style>
<script>
- a script line
</script>
</head><body>
<div class="highlight"><pre><span></span><code>- yaml: item
- <span>another</span>
</code></pre></div>
<pre class="mermaid"><code>flowchart LR
- not a bullet</code></pre>
<div class="arithmatex">\\[
<div>
- x
</div>
- y
\\]</div>
<textarea>
- typed</textarea>
<!-- TODO Phase 3. Outline:
- a comment line
-->
<ul>
<li>A bullet that rendered as one.</li>
</ul>
<p>A dash in a sentence - like this one - is no bullet.</p>
<p>After a tag mid-line, <em>this</em>- is no bullet either.</p>
</body></html>
"""
    site = _site(tmp_path, {"index.html": html})

    assert script.literal_bullets(site) == []


def test_text_after_a_skipped_element_is_read_again(script, tmp_path):
    html = "<pre>\n- code\n</pre>\n<p>text\n- a bullet</p>\n"
    site = _site(tmp_path, {"index.html": html})

    assert script.literal_bullets(site) == ["index.html:5: - a bullet</p>"]


def test_only_html_pages_are_read(script, tmp_path):
    site = _site(tmp_path, {"notes.txt": "x\n- y\n", "search.json": '"\n- z"'})

    assert script.literal_bullets(site) == []


def test_main_fails_on_a_literal_bullet_and_names_it(
    script, tmp_path, monkeypatch, capsys
):
    site = _site(tmp_path, {"guides/page/index.html": BROKEN})
    monkeypatch.setattr(script, "build", lambda src, out: {})

    assert script.main([str(tmp_path / "help"), str(site / "help.json")]) == 1

    err = capsys.readouterr().err
    assert "4 line(s) of the built docs open with a literal '- '" in err
    assert "guides/page/index.html:6: - <strong>The tier bar</strong>" in err


def test_main_passes_on_a_site_without_one(script, tmp_path, monkeypatch, capsys):
    site = _site(tmp_path, {"index.html": "<pre>\n- code\n</pre>\n<p>Text.</p>\n"})
    monkeypatch.setattr(script, "build", lambda src, out: {})

    assert script.main([str(tmp_path / "help"), str(site / "help.json")]) == 0
    assert capsys.readouterr().err == ""
