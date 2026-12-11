#!/usr/bin/env python3
"""Render the shared help snippets to a keyed JSON the frontend loads at runtime,
and check the built docs site for bullets that did not render as bullets.

Each `docs/user/_help/<key>.md` snippet becomes `{ "<key>": "<html>" }` in
help-content.json. The very same snippet files are pulled into the full docs
pages via pymdownx.snippets (`--8<-- "_help/<key>.md"`), so a help blurb is
authored once, in the docs tree, and shown both in the docs and in the in-app
help popover.

Run after `mkdocs build`; defaults write into the built site so nginx serves
the JSON next to the docs at /docs/help-content.json.

    python tooling/docs/build_help_content.py [SRC_DIR] [OUT_FILE]

Then it reads every `*.html` under the out file's directory, the built site,
and exits non-zero, naming each page and line, where a line of rendered text
begins with a literal `- `. That is a Markdown bullet the build read as running
text: Python-Markdown keeps a paragraph inside a list item only at a four-space
indent, and a list cannot interrupt a paragraph, so the `- ` lines after a
two-space continuation paragraph join it. `mkdocs build --strict` warns of
nothing. Text inside `<pre>`, `<script>`, `<style>`, `<textarea>`, a math block
and an HTML comment is not read: a `- ` line there is meant.
"""

import json
import sys
from html.parser import HTMLParser
from pathlib import Path


# Elements whose text is not prose: code, scripts, styles and form text.
_SKIP_TAGS = frozenset({"pre", "script", "style", "textarea"})
# Elements skipped by class: a math block's TeX can open a line with a minus.
_SKIP_CLASSES = frozenset({"arithmatex"})


def build(src: Path, out: Path) -> dict[str, str]:
    # Imported here: markdown is in the docs group only, and the bullet check
    # below is tested from the CLI suite, whose environment does not have it.
    import markdown

    md = markdown.Markdown(extensions=["extra", "sane_lists"])
    content: dict[str, str] = {}
    for path in sorted(src.glob("*.md")):
        md.reset()
        content[path.stem] = md.convert(path.read_text(encoding="utf-8")).strip()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(content, indent=2, sort_keys=True), encoding="utf-8")
    return content


class _LiteralBullets(HTMLParser):
    """Collect the source lines of a page whose rendered text opens with `- `."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: list[int] = []
        self._skip_tag: str | None = None
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._skip_tag is not None:
            if tag == self._skip_tag:
                self._skip_depth += 1
            return
        classes = set((dict(attrs).get("class") or "").split())
        if tag in _SKIP_TAGS or classes & _SKIP_CLASSES:
            self._skip_tag, self._skip_depth = tag, 1

    def handle_endtag(self, tag: str) -> None:
        if tag == self._skip_tag:
            self._skip_depth -= 1
            if self._skip_depth == 0:
                self._skip_tag = None

    def handle_data(self, data: str) -> None:
        if self._skip_tag is not None:
            return
        line = self.getpos()[0]
        # Every piece after a newline opens a source line. A newline is text, so
        # a line's first text always follows one.
        for i, piece in enumerate(data.split("\n")[1:], start=1):
            if piece.lstrip(" \t").startswith("- "):
                self.found.append(line + i)


def literal_bullets(site: Path) -> list[str]:
    """`page:line: text` for every line of rendered text that opens with `- `."""
    problems: list[str] = []
    for page in sorted(site.rglob("*.html")):
        html = page.read_text(encoding="utf-8")
        parser = _LiteralBullets()
        parser.feed(html)
        parser.close()
        lines = html.split("\n")  # as the parser counts them
        rel = page.relative_to(site).as_posix()
        problems.extend(
            f"{rel}:{n}: {lines[n - 1].strip()[:100]}" for n in parser.found
        )
    return problems


def main(argv: list[str]) -> int:
    src_dir = Path(argv[0]) if len(argv) > 0 else Path("docs/user/_help")
    out_file = Path(argv[1]) if len(argv) > 1 else Path("site/help-content.json")
    result = build(src_dir, out_file)
    print(f"wrote {out_file} ({len(result)} snippet(s): {', '.join(result) or 'none'})")
    problems = literal_bullets(out_file.parent)
    if not problems:
        return 0
    print(
        f"{len(problems)} line(s) of the built docs open with a literal '- ': "
        "a Markdown bullet rendered as running text. Indent a paragraph inside "
        "a list item four spaces and end it with a blank line.",
        file=sys.stderr,
    )
    for problem in problems:
        print(f"  {problem}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
