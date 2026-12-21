"""``bench run <ref> --post <pr>``: the card as one comment on a pull request.

Step 6.6 of the assignment quality plan. A run that is given a pull request
posts what it made there, under the caller's own ``gh`` identity (the builder
App on the agent box, as for every comment the agents write):

- **a card**: its gate line, the headline table (the samples read and every
  gated reading), what moved since develop's baseline among those, and the
  whole card and each set's card in collapsed sections;
- **a refused card**: the refusal, the file that held the name and the kind
  of name it was, never the name;
- **a failed run**: the tail of its error.

A card reused from an earlier run of the same engine inputs is posted as a
card, with one line above its table that names the commit it was made at.

The PR carries one bench comment: the first comment that starts with
:data:`MARKER` is edited in place on a re-run, and one is made only when there
is none (or it cannot be edited). A run that has no card to post (it stopped,
failed, or its card was refused) does not replace that comment: it adds one
line under it, with the commit it ran (:func:`failure_line`), and posts its
whole failure only on a PR with no bench comment yet. ``bench.py post`` posts
a card that was written but not posted. A PR whose branch lives in a fork is refused
before anything runs. Everything posted is scrubbed with the bench's deny list
first (``run.py``); a body the scrub refuses is replaced by the refusal.

This module holds the PR's side and the comment's text; ``run.py`` decides
what to post and scrubs it.
"""

from __future__ import annotations

import datetime
import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


_HERE = Path(__file__).resolve().parent
REPO = _HERE.parents[1]

#: The bench comment's first line: how a re-run finds the comment to edit.
MARKER = "<!-- mascope-bench-card -->"

#: GitHub refuses a comment over 65,536 characters; the body stays under this.
LIMIT = 60_000

#: How much of an error a failed run posts.
TAIL_LINES = 30
TAIL_CHARS = 3_000

#: How much of an error a failure's line under an existing comment holds.
LINE_CHARS = 300

#: Seconds one ``gh`` call may take: a run that outlived its caller's
#: identity must not hang in its cleanup on GitHub.
GH_TIMEOUT_S = 120

#: The kinds of name the deny list holds, in the order a token is matched
#: against them: a refused card names the kind, never the name.
KINDS = (
    ("ids", "a sample, file or run id"),
    ("strict", "a raw file's name"),
    ("hosts", "a host name"),
    (
        "names",
        "a name the bench instance holds (a workspace, dataset, batch, "
        "instrument, ionization mode, collection or set label)",
    ),
)
UNKNOWN_KIND = "a name the deny list holds"

#: Where a refusal was made when it was the whole comment, not a card file.
COMMENT = "the comment"


class PostError(RuntimeError):
    """The PR cannot take the card (a fork), or ``gh`` failed; the message says why."""


# ----------------------------------------------------------------- the PR


@dataclass
class PullRequest:
    number: int
    url: str
    head_sha: str
    head_branch: str
    base_branch: str


class Gh(Protocol):
    """What posting asks of GitHub (a fake in the tests)."""

    def pull(self, number: int) -> dict:
        """``gh pr view``'s JSON: url, head and base, ``isCrossRepository``."""

    def marked(self, number: int) -> list[dict]:
        """The PR's comments that start with :data:`MARKER`, oldest first:
        ``{"id", "url", "body"}``."""

    def create(self, number: int, body: str) -> str:
        """Comment on the PR; the comment's URL."""

    def edit(self, comment_id: int, body: str) -> str:
        """Replace a comment's body; the comment's URL."""


class GhCli:
    """``gh`` as the caller is signed in, run in a checkout whose remote
    names the repository (``{owner}/{repo}`` in ``gh api`` paths)."""

    def __init__(self, cwd: Path = REPO, gh: str = "gh"):
        self.cwd = cwd
        self.gh = gh

    def _gh(self, *args: str, body: str | None = None) -> str:
        try:
            out = subprocess.run(
                [self.gh, *args],
                cwd=self.cwd,
                input=None if body is None else json.dumps({"body": body}),
                capture_output=True,
                text=True,
                check=False,
                timeout=GH_TIMEOUT_S,
            )
        except subprocess.TimeoutExpired:
            raise PostError(
                f"gh {' '.join(args[:2])} did not answer within {GH_TIMEOUT_S} s"
            ) from None
        except OSError as error:
            raise PostError(f"gh could not be run: {error}") from None
        if out.returncode != 0:
            raise PostError(
                f"gh {' '.join(args[:2])} failed: {out.stderr.strip()[-400:]}"
            )
        return out.stdout

    def pull(self, number: int) -> dict:
        return json.loads(
            self._gh(
                "pr",
                "view",
                str(number),
                "--json",
                "number,url,headRefOid,headRefName,baseRefName,isCrossRepository",
            )
        )

    def marked(self, number: int) -> list[dict]:
        out = self._gh(
            "api",
            "--paginate",
            f"repos/{{owner}}/{{repo}}/issues/{number}/comments",
            "--jq",
            f".[] | select(.body | startswith({json.dumps(MARKER)})) "
            "| {id: .id, url: .html_url, body: .body}",
        )
        return [json.loads(line) for line in out.splitlines() if line.strip()]

    def create(self, number: int, body: str) -> str:
        out = self._gh(
            "api",
            "-X",
            "POST",
            f"repos/{{owner}}/{{repo}}/issues/{number}/comments",
            "--input",
            "-",
            "--jq",
            ".html_url",
            body=body,
        )
        return out.strip()

    def edit(self, comment_id: int, body: str) -> str:
        out = self._gh(
            "api",
            "-X",
            "PATCH",
            f"repos/{{owner}}/{{repo}}/issues/comments/{comment_id}",
            "--input",
            "-",
            "--jq",
            ".html_url",
            body=body,
        )
        return out.strip()


@dataclass
class Poster:
    """One PR the run posts on.

    :ivar gh: GitHub (:class:`GhCli`, a fake in the tests).
    :ivar number: The PR's number.
    """

    gh: Gh
    number: int
    pr: PullRequest | None = None

    def open(self) -> PullRequest:
        """Read the PR; refuse one whose branch lives in a fork.

        :raises PostError: On a fork, or a PR ``gh`` cannot read.
        """
        found = self.gh.pull(self.number)
        if found.get("isCrossRepository"):
            raise PostError(
                f"PR #{self.number} comes from a fork: the bench posts only on a "
                f"PR whose branch is in this repository"
            )
        self.pr = PullRequest(
            number=int(found.get("number") or self.number),
            url=found.get("url") or "",
            head_sha=found.get("headRefOid") or "",
            head_branch=found.get("headRefName") or "",
            base_branch=found.get("baseRefName") or "develop",
        )
        return self.pr

    def refresh(self) -> PullRequest:
        """Read the PR again, just before a comment that names its head.

        A queued run reads the PR before it waits for the bench, which can be
        hours before it posts; the head may move meanwhile. The comment says
        whether the benched commit is the PR's head, so it compares with the
        head as it is when the comment is written.

        :raises PostError: On a PR ``gh`` cannot read (or now a fork).
        """
        return self.open()

    def post(self, body: str) -> tuple[str, bool]:
        """Edit the PR's bench comment, or make it when there is none.

        A marked comment that cannot be edited (another identity's, say) is
        passed over for the next; with none left, a new one is made.

        :return: The comment's URL, and whether an existing one was edited.
        """
        for comment in self.gh.marked(self.number):
            try:
                return self.gh.edit(comment["id"], body), True
            except PostError:
                continue
        return self.gh.create(self.number, body), False

    def add_line(self, line: str) -> str | None:
        """Add one line under the PR's bench comment, keeping what it holds.

        :return: The comment's URL, or None when the PR has no bench comment
            this caller may edit: the caller then posts the whole failure.
        """
        for comment in self.gh.marked(self.number):
            body = comment.get("body")
            if not isinstance(body, str):
                continue
            try:
                return self.gh.edit(comment["id"], body.rstrip("\n") + f"\n\n{line}\n")
            except PostError:
                continue
        return None


# ------------------------------------------------------------ the deny list


def _words(text: str) -> list[str]:
    return [w for w in re.split(r"[^A-Za-z0-9]+", str(text)) if w]


def token_kind(token: str, deny: dict[str, list[str]]) -> str:
    """The kind of name a refused token is, by the list that holds it (:data:`KINDS`).

    A token is a name whole or one word of it, so it is matched both ways.
    """
    wanted = token.strip().lower()
    for key, kind in KINDS:
        for entry in deny.get(key) or ():
            entry = str(entry or "").strip()
            if not entry:
                continue
            if wanted == entry.lower() or wanted in {w.lower() for w in _words(entry)}:
                return kind
    return UNKNOWN_KIND


def refused_token(text: str) -> tuple[str, str] | None:
    """The file and token of the comparison's own refusal, from its output.

    ``compare_runs.py`` prints ``card refused, nothing written: <file> holds
    '<token>', which the deny list names``. The token stays on the box: only
    its kind is posted.
    """
    import ast

    found = None
    for line in text.splitlines():
        match = re.search(
            r"card refused, nothing written: (\S+) holds (.+), which the deny list names",
            line,
        )
        if match:
            found = match
    if found is None:
        return None
    try:
        token = ast.literal_eval(found.group(2))
    except (ValueError, SyntaxError):
        token = found.group(2)
    return found.group(1), str(token)


def tail(text: str, lines: int = TAIL_LINES, chars: int = TAIL_CHARS) -> str:
    """The last lines of a text, at most ``chars`` of it."""
    kept = "\n".join(text.rstrip().splitlines()[-lines:])
    return kept[-chars:]


# -------------------------------------------------------------- the comment

#: What the comment says of a card's batch arm, around the sets it names.
BATCH_ARM_LEAD = "After the batch pass: read on"
BATCH_ARM_TAIL = (
    "The gate judges the control; the whole card sets the two side by side, "
    "with the rows that moved."
)


#: What the comment says of the decoy arms' rows per tier since the baseline.
DECOY_TIERS_LEAD = (
    "Decoy rows by tier that changed since develop's baseline, as counts "
    "(reporting only, no target):"
)
DECOY_TIERS_SAME = (
    "Decoy rows by tier: no count changed since develop's baseline, at any "
    "tier of any arm."
)
DECOY_TIERS_NONE = (
    "Decoy rows by tier: develop's baseline holds no counts per tier yet, so "
    "no change is read."
)

MERGE_BASE_UNKNOWN = (
    "This PR's merge base could not be found, so what develop merged between "
    "it and this baseline may count here as this PR's."
)


#: Every sentence the comment prints of its own. Their words are the
#: comment's own vocabulary: a name made of them alone names nothing the
#: comment would leak (``run.py`` gives them to the scrub).
TEXTS = (
    (
        MARKER,
        "Bench card: PASS FAIL",
        "Bench run failed",
        "Bench card refused",
        "at, the PR's head; not the PR's head, which is",
        "reference; decoy arms; min, finished",
        "Samples read: of",
        "Engine inputs unchanged since; this is that run's card.",
        "metric target",
        "Since develop's baseline at, made",
        MERGE_BASE_UNKNOWN,
        "some develop commit commits was were merged between this baseline and "
        "this PR's merge base: what it they changed counts here as this PR's.",
        "This baseline is ahead of this PR's merge base: a miss develop fixed in "
        "it them reads here as new.",
        "This baseline and this PR's merge base are on separate lines of develop: "
        "what either has that the other lacks counts here as this PR's.",
        "The headline readings among them:",
        "set metric was now",
        "None of the headline readings moved.",
        "No diff: develop's baseline, made, is older than this PR's merge base; "
        "the nightly run of develop's head makes a newer one.",
        "No diff: the merge base of this PR (and origin/) could not be found.",
        "No diff: there is no baseline of develop yet.",
        "Left out:",
        "The whole card",
        "Card",
        "cut to fit a comment; the whole card is on the agent box, cards/",
        "The card was refused by the scrub: the comment holds. Nothing of it was "
        "written or posted; the run log on the agent box names it.",
        "The card was written on the agent box, but the comment was not posted",
        "The comparison wrote no card (exit).",
        "No set could be read.",
        "The run stopped:",
        "The run was stopped: SIGTERM SIGHUP SIGINT KeyboardInterrupt, the "
        "process that started it went away.",
        "Bench run failed on",
        "The error holds.",
        "The error's text was refused by the scrub: it holds. It is printed where "
        "the run ran.",
        "The deny list could not be built to scrub the error, so its text is not "
        "posted.",
        "Posted by bench run --post on the agent box; a re-run edits this comment.",
        "details summary sub",
        "batch arm",
        BATCH_ARM_LEAD,
        BATCH_ARM_TAIL,
        "has none:",
        DECOY_TIERS_LEAD,
        DECOY_TIERS_SAME,
        DECOY_TIERS_NONE,
        "set arm tier main peaks was now change with isotope lines below "
        "assignability committed",
    )
    + tuple(kind for _, kind in KINDS)
    + (UNKNOWN_KIND,)
)
WORDS = frozenset(w.lower() for text in TEXTS for w in _words(text))


def _sha(sha: str | None) -> str:
    return str(sha or "?")[:9]


def _head(title: str, summary: dict, pr: PullRequest, full: bool = True) -> list[str]:
    """The comment's title and the line saying what was benched.

    :param full: Add the reference's pin and version, the decoy arms and the
        run's time. A refusal or a failure prints the ref and its commit
        alone: the reference's version string is the server's text, and a
        refusal must hold nothing the refused comment held.
    """
    sha = summary.get("sha")
    line = f"`{summary['ref']}` at `{_sha(sha)}`"
    if sha and pr.head_sha and sha != pr.head_sha:
        line += f", not the PR's head, which is `{_sha(pr.head_sha)}`"
    elif sha:
        line += ", the PR's head"
    if not full:
        return [MARKER, f"### {title}", "", line + "."]
    reference = summary.get("reference") or {}
    if reference.get("pin"):
        line += f"; reference {reference['pin']}"
        if reference.get("version"):
            line += f" ({reference['version']})"
        if reference.get("mode") == "batch":
            universe = reference.get("universe") or {}
            line += (
                f", batch with settings `{str(reference.get('settings'))[:12]}` and "
                f"universe {universe.get('version')} (lock "
                f"`{str(universe.get('lock'))[:12]}`)"
            )
    if summary.get("decoys"):
        line += "; decoy arms"
    if summary.get("batch"):
        line += "; batch arm"
    if summary.get("minutes") is not None:
        line += f"; {summary['minutes']} min"
    if summary.get("finished"):
        line += f", finished {summary['finished']}"
    return [MARKER, f"### {title}", "", line + "."] + config_lines(summary)


def config_lines(summary: dict) -> list[str]:
    """The run config the in-app runs were asked with, for a run given one
    (``bench run --config``, MAS-893); nothing for a run at the defaults."""
    config = summary.get("config")
    if not config:
        return []
    text = json.dumps(config, sort_keys=True, separators=(", ", ": "))
    return [
        "",
        f"**Run config:** `{text}`, on every in-app run of the card; the "
        "baseline is the engine's defaults.",
    ]


def _sets_line(summary: dict) -> str | None:
    parts = [
        f"{name} {s['read']} of {s['samples']}"
        for name, s in (summary.get("sets") or {}).items()
    ]
    return "Samples read: " + ", ".join(parts) + "." if parts else None


def headline_keys(card: dict, cr) -> list[str]:
    """The readings the comment's table shows: the samples read, and every
    reading a target gates or a set missed. With no gate, every reading."""
    keys: list[str] = []
    for column in card["columns"].values():
        keys += [k for k in column.get("readings", {}) if k not in keys]
    thresholds = card.get("thresholds")
    gate = card.get("gate") or {}
    if not thresholds:
        return keys
    missed = {
        k
        for marks in (gate.get("marks") or {}).values()
        for k, m in marks.items()
        if m == "miss"
    }
    return [
        k
        for k in keys
        if k == "samples"
        or k in missed
        or cr.target_for(thresholds, k, None, None) is not None
    ]


def headline_table(card: dict, cr) -> list[str]:
    """The card's table, a set per column, on the headline readings alone."""
    names = list(card["columns"])
    gate = card.get("gate") or {}
    thresholds = card.get("thresholds")
    head = "| metric | " + " | ".join(names) + " |"
    rule = "|---|" + "---|" * len(names)
    if thresholds:
        head += f" target ({gate.get('stage')}) |"
        rule += "---|"
    lines = [head, rule]
    for key in headline_keys(card, cr):
        unit = cr.unit_of(key)
        cells = []
        for name in names:
            one = card["columns"][name].get("readings", {}).get(key)
            cell = cr.format_value(one.get("value"), unit) if one else "-"
            if (gate.get("marks") or {}).get(name, {}).get(key) == "miss":
                cell += " MISS"
            cells.append(cell)
        row = f"| {cr.label_of(key)} | " + " | ".join(cells) + " |"
        if thresholds:
            row += (
                f" {cr.describe_target(cr.target_for(thresholds, key, None, None))} |"
            )
        lines.append(row)
    return lines


def _demote(markdown: str) -> str:
    """A card's headings, three levels down, so they sit under the comment's."""
    return "\n".join(
        "###" + line if line.startswith("#") else line
        for line in markdown.rstrip().splitlines()
    )


def _details(summary: str, markdown: str) -> list[str]:
    return [
        "",
        "<details>",
        f"<summary>{summary}</summary>",
        "",
        markdown,
        "",
        "</details>",
    ]


def batch_arm_lines(card: dict) -> list[str]:
    """One line under the headline table for a card with the batch arm: the
    sets it reads, and why each set that asked for it has none."""
    arm = card.get("batch_arm")
    if not arm:
        return []
    parts = []
    if arm.get("columns"):
        parts.append(f"{BATCH_ARM_LEAD} {', '.join(arm['columns'])}")
    parts += [f"{name} has none: {why}" for name, why in (arm.get("off") or {}).items()]
    return ["", f"**{'; '.join(parts)}.** {BATCH_ARM_TAIL}"]


def card_body(
    summary: dict,
    out: Path,
    pr: PullRequest,
    problems: list[str],
    cr,
    *,
    no_diff: str | None = None,
) -> str:
    """The comment for a run that wrote its card.

    :param summary: The run's ``run.json``.
    :param out: The card's folder: ``card.json``, ``card.md``, each set's
        ``card_<set>.md`` and, with a baseline, ``diff.json``.
    :param problems: What made the run exit 1 beside the gate.
    :param no_diff: Why the card was not diffed (an old baseline, none yet).
    """
    card = json.loads((out / "card.json").read_text(encoding="utf-8"))
    verdict = (summary.get("card") or {}).get("verdict")
    title = "Bench card" + (
        f": {verdict.upper()}" if verdict in ("pass", "fail") else ""
    )
    lines = _head(title, summary, pr)
    sets = _sets_line(summary)
    if sets:
        lines.append(sets)
    gate = (summary.get("card") or {}).get("gate")
    if gate:
        lines += ["", f"**{gate}**"]
    reused = summary.get("reused")
    if reused:
        lines += ["", reuse_line(reused)]
    lines += [""] + headline_table(card, cr)
    lines += batch_arm_lines(card)

    diff_file = out / "diff.json"
    if diff_file.exists():
        diff = json.loads(diff_file.read_text(encoding="utf-8"))
        base = diff.get("baseline") or {}
        lines += [
            "",
            f"**Since develop's baseline** (`{base.get('ref')}` at "
            f"`{_sha(base.get('sha'))}`, made {base.get('at')}): "
            f"{cr.baseline_line(diff)}.",
        ]
        apart = merge_base_line(base)
        if apart:
            lines += ["", apart]
        keys = set(headline_keys(card, cr))
        moved = [one for one in diff["moved"] if one["metric"] in keys]
        if moved:
            lines += [
                "",
                "The headline readings among them:",
                "",
                "| set | metric | was | now |",
                "|---|---|---|---|",
            ]
            for one in moved:
                unit = cr.unit_of(one["metric"])
                lines.append(
                    f"| {one['set']} | {cr.label_of(one['metric'])} | "
                    f"{cr.format_reading(one['was'], unit)} | "
                    f"{cr.format_reading(one['now'], unit)} |"
                )
        elif diff["moved"]:
            lines += ["", "None of the headline readings moved."]
        lines += decoy_tier_summary(diff, cr)
    elif no_diff:
        lines += ["", f"**{no_diff}**"]

    if problems:
        lines += ["", "**Left out:**", ""] + [f"- {one}" for one in problems]

    whole = (out / "card.md").read_text(encoding="utf-8")
    per_set = [
        (name, (out / f"card_{name}.md").read_text(encoding="utf-8"))
        for name in (summary.get("card") or {}).get("sets") or []
        if (out / f"card_{name}.md").exists()
    ]
    foot = [
        "",
        f"<sub>Posted by `bench run {summary['ref']} --post {pr.number}` on the agent box; a re-run edits this comment.</sub>",
    ]
    body = lines + _details("The whole card", _demote(whole))
    for name, text in per_set:
        body += _details(f"Card {name}", _demote(text))
    if len("\n".join(body + foot)) > LIMIT:
        # The sets' cards go first; the whole card is cut only if it alone is too long.
        body = lines + _details("The whole card", _demote(whole))
        room = LIMIT - len("\n".join(lines + foot)) - 400
        if len(whole) > room:
            note = f"\n\n(cut to fit a comment; the whole card is on the agent box, `cards/{out.parent.name}/{out.name}/`)"
            body = lines + _details(
                "The whole card", _demote(whole[: max(room, 0)]) + note
            )
    return "\n".join(body + foot) + "\n"


def _commits(count: int | None) -> str:
    if count is None:
        return "some develop commits"
    return f"{count} develop commit" + ("" if count == 1 else "s")


def merge_base_line(base: dict) -> str | None:
    """The sentence under "Since develop's baseline" when the baseline card
    is not at the PR's merge base, or None: at it, or for a ``diff.json``
    from before ``run.py`` recorded the merge base (#3362). What develop
    merged between the two reads on this card as the PR's own."""
    where = base.get("merge_base")
    if not isinstance(where, dict):
        return None
    side = where.get("side")
    if side == "at":
        return None
    if not where.get("sha"):
        return MERGE_BASE_UNKNOWN
    at = f"`{_sha(where['sha'])}`"
    count = where.get("commits")
    if side == "behind":
        were, they = ("was", "it") if count == 1 else ("were", "they")
        return (
            f"{_commits(count).capitalize()} {were} merged between this baseline "
            f"and this PR's merge base {at}: what {they} changed counts here as "
            f"this PR's."
        )
    if side == "ahead":
        them = "it" if count == 1 else "them"
        return (
            f"This baseline is {_commits(count)} ahead of this PR's merge base "
            f"{at}: a miss develop fixed in {them} reads here as new."
        )
    return (
        f"This baseline and this PR's merge base {at} are on separate lines of "
        f"develop: what either has that the other lacks counts here as this PR's."
    )


def decoy_tier_summary(diff: dict, cr) -> list[str]:
    """The decoy arms' rows per tier that changed since develop's baseline,
    as counts: the rows of the diff's table (``compare_runs.decoy_tier_lines``)
    whose count changed, or one line that none did. The whole table, every
    set, arm and tier, is in the cards below. Nothing for a card without the
    arms; reporting only, as the counts have no target."""
    entries = diff.get("decoy_tiers") or []
    if not entries:
        return []
    parts = ("main", "all")
    if all(one[part]["change"] is None for one in entries for part in parts):
        return ["", f"**{DECOY_TIERS_NONE}**"]
    changed = [one for one in entries if any(one[part]["change"] for part in parts)]
    if not changed:
        return ["", f"**{DECOY_TIERS_SAME}**"]
    return ["", f"**{DECOY_TIERS_LEAD}**", ""] + cr.decoy_tier_table(changed)


def reuse_line(reused: dict) -> str:
    """The line above a reused card's table: whose card it is (``run.py``,
    ``BenchRun.reuse``)."""
    return (
        f"*Engine inputs unchanged since `{_sha(reused.get('sha'))}`; "
        f"this is that run's card.*"
    )


def refused_body(summary: dict, pr: PullRequest, where: str, kind: str) -> str:
    """The comment for a card the scrub refused: the file and the kind of name."""
    lines = _head("Bench card refused", summary, pr, full=False)
    sets = _sets_line(summary)
    if sets:
        lines.append(sets)
    # The card's own files are refused before they are written; a comment
    # made of written files is refused before it is posted.
    unsaid = (
        "The card was written on the agent box, but the comment was not posted"
        if where == COMMENT
        else "Nothing of it was written or posted"
    )
    lines += [
        "",
        f"**The card was refused by the scrub:** {where} holds {kind}. "
        f"{unsaid}; the run log on the agent box names it.",
        "",
        f"<sub>Posted by `bench run {summary['ref']} --post {pr.number}` on the agent box; a re-run edits this comment.</sub>",
    ]
    return "\n".join(lines) + "\n"


def failure_line(summary: dict, what: str, text: str | None = None) -> str:
    """One line for a run that has no card, under the PR's bench comment.

    It names the commit the run was of, so that a card above it, which names
    its own, is not read as this head's; ``text`` adds the error's last line.
    """
    when = datetime.datetime.now().astimezone().isoformat(timespec="minutes")
    line = f"**Bench run failed on `{_sha(summary.get('sha'))}`** ({when}): {what}"
    last = next(
        (one.strip() for one in reversed((text or "").splitlines()) if one.strip()),
        None,
    )
    if last:
        last = last.replace("`", "'")[:LINE_CHARS]
        line += f" `{last}`"
    return line


def failed_body(
    summary: dict,
    pr: PullRequest,
    what: str,
    text: str | None,
    *,
    withheld: str | None = None,
) -> str:
    """The comment for a run that wrote no card: what stopped it and the tail
    of its error, or why the tail is not posted."""
    lines = _head("Bench run failed", summary, pr, full=False)
    lines += ["", f"**{what}**"]
    if text:
        fence = "````" if "```" in text else "```"
        lines += ["", fence, text, fence]
    elif withheld:
        lines += ["", withheld]
    lines += [
        "",
        f"<sub>Posted by `bench run {summary['ref']} --post {pr.number}` on the agent box; a re-run edits this comment.</sub>",
    ]
    return "\n".join(lines) + "\n"
