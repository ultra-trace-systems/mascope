"""The assignment bench's ``run --post`` (``tooling/assignment_bench/post.py``).

A run of the bench rig of ``test_assignment_bench_run.py`` given a pull
request on a fake GitHub: the first post, a re-run that edits the comment in
place, a failed run, a refused card, a fork, a stale baseline. Then the
comment's text from a card, ``gh`` itself through a fake ``gh`` on the PATH,
and the nightly baseline's units. No host, no server, no GitHub.
"""

import json
import os
import shlex
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import test_assignment_bench_run as base


bench = base.bench
brun = base.brun
cr = base.cr
post = bench.bench_post

DEVELOP, BRANCH = base.DEVELOP, base.BRANCH
REPO = Path(__file__).resolve().parents[3]
SYSTEMD = REPO / "tooling" / "systemd"


# ------------------------------------------------------------- the fakes


class FakeGh:
    """A PR and its comments, as the poster reaches them through ``gh``."""

    def __init__(self, cross=False, head=BRANCH):
        self.cross = cross
        self.head = head
        #: The heads the next reads answer, in turn, before ``head``: a
        #: head pushed while a run waits or runs.
        self.heads = []
        #: Whether each read after the first fails, as an unreachable gh does.
        self.reread_fails = False
        self.comments = []
        self.calls = []
        #: Comment ids whose edit is refused, as another identity's would be.
        self.uneditable = set()

    def pull(self, number):
        if self.reread_fails and any(c[0] == "pull" for c in self.calls):
            self.calls.append(("pull", number))
            raise post.PostError("gh pr view failed")
        self.calls.append(("pull", number))
        head = self.heads.pop(0) if self.heads else self.head
        return {
            "number": number,
            "url": f"https://github.example/pull/{number}",
            "headRefOid": head,
            "headRefName": "topic",
            "baseRefName": "develop",
            "isCrossRepository": self.cross,
        }

    def marked(self, number):
        return [
            {"id": c["id"], "url": c["url"], "body": c["body"]}
            for c in self.comments
            if c["body"].startswith(post.MARKER)
        ]

    def create(self, number, body):
        self.calls.append(("create", number))
        one = {
            "id": 100 + len(self.comments),
            "url": f"https://github.example/c/{100 + len(self.comments)}",
            "body": body,
        }
        self.comments.append(one)
        return one["url"]

    def edit(self, comment_id, body):
        self.calls.append(("edit", comment_id))
        if comment_id in self.uneditable:
            raise post.PostError("gh api failed: 403")
        one = next(c for c in self.comments if c["id"] == comment_id)
        one["body"] = body
        return one["url"]

    def bench_comments(self):
        return [c for c in self.comments if c["body"].startswith(post.MARKER)]


@pytest.fixture
def rig(tmp_path):
    return base.Rig(tmp_path)


@pytest.fixture
def gh():
    return FakeGh()


def _post(rig, gh, ref="topic", number=7, **kwargs):
    poster = post.Poster(gh=gh, number=number)
    # A run, not a reuse: these tests are about what a run posts, and many
    # run one head twice (a reused card's post has tests of its own).
    kwargs.setdefault("fresh", True)
    return rig.run(ref, post=poster, **kwargs)


def test_a_batch_reference_is_named_on_the_card_by_its_digests(rig, gh):
    state = rig.state()
    state["reference"].update(
        {
            "mode": "batch",
            "settings": {"name": "a private name", "sha256": "e" * 64},
            "universe": {"version": "2026.11.1", "lock": "f" * 64},
        }
    )
    bench.save_state(rig.home, state)

    _post(rig, gh)

    body = gh.comments[0]["body"]
    assert (
        "reference v1.0.0 (1.0.0+assign0.4), batch with settings "
        f"`{'e' * 12}` and universe 2026.11.1 (lock `{'f' * 12}`)"
    ) in body
    assert "a private name" not in body


def _develop_baseline(rig):
    rig.instance.revisions[BRANCH] = rig.instance.revisions[DEVELOP]
    assert rig.run("origin/develop", baseline=True) == 0
    return rig.state()["baseline"]


# ------------------------------------------------------- posting a card


def test_the_first_run_posts_the_card_as_one_comment(rig, gh, capsys):
    _develop_baseline(rig)

    assert _post(rig, gh) == 0

    # Read before the run, and again just before the card is written.
    assert [c[0] for c in gh.calls] == ["pull", "pull", "create"]
    (comment,) = gh.comments
    body = comment["body"]
    assert body.startswith(post.MARKER + "\n### Bench card: PASS\n")
    assert f"`topic` at `{BRANCH[:9]}`, the PR's head" in body
    assert "reference v1.0.0 (1.0.0+assign0.4)" in body
    assert "Samples read: Db 2 of 2, Et 1 of 1." in body
    assert "**GATE stage3: PASS - 4 gated readings met**" in body
    assert "| metric | Db | Et | pooled |" in body
    assert "| samples read | 2 | 1 | 3 |" in body
    assert f"**Since develop's baseline** (`origin/develop` at `{DEVELOP[:9]}`" in body
    assert "0 of 3 readings moved" in body
    assert "<summary>The whole card</summary>" in body
    assert "<summary>Card Db</summary>" in body and "<summary>Card Et</summary>" in body
    assert "posted the bench comment on PR #7" in capsys.readouterr().out
    # --post diffs against the baseline, as --baseline does.
    assert rig.compare.calls[-1]["baseline"] is not None


def test_a_re_run_edits_the_comment_in_place(rig, gh, capsys):
    _develop_baseline(rig)
    assert _post(rig, gh) == 0
    first = gh.comments[0]["id"]
    gh.comments.append({"id": 50, "url": "u", "body": "a review comment"})

    rig.instance.shas["topic"] = gh.head = "c" * 40
    rig.instance.revisions["c" * 40] = rig.instance.revisions[DEVELOP]
    rig.compare.verdict = "fail"
    assert _post(rig, gh) == 1

    assert [c["id"] for c in gh.bench_comments()] == [first]
    assert ("edit", first) in gh.calls
    assert sum(1 for c in gh.calls if c[0] == "create") == 1
    body = gh.bench_comments()[0]["body"]
    assert "### Bench card: FAIL" in body and f"`{'c' * 9}`" in body
    assert "edited the bench comment on PR #7" in capsys.readouterr().out


def test_a_comment_that_cannot_be_edited_gets_a_new_one(rig, gh):
    gh.comments.append({"id": 9, "url": "u9", "body": post.MARKER + "\nold"})
    gh.uneditable.add(9)
    _post(rig, gh)
    assert ("edit", 9) in gh.calls
    assert len(gh.bench_comments()) == 2


def test_a_ref_that_is_not_the_pr_s_head_is_said_so(rig, gh):
    gh.head = "e" * 40
    _post(rig, gh)
    assert f"not the PR's head, which is `{'e' * 9}`" in gh.comments[0]["body"]


def test_a_head_pushed_while_the_run_waited_is_the_one_the_card_names(rig, gh):
    # Queued at an older head; the branch was amended before the run built it.
    gh.heads = ["f" * 40]
    _post(rig, gh)
    body = gh.comments[0]["body"]
    assert f"`topic` at `{BRANCH[:9]}`, the PR's head" in body
    assert "f" * 9 not in body


def test_a_head_pushed_after_the_build_is_not_called_the_pr_s_head(rig, gh):
    gh.heads = [BRANCH]
    gh.head = "e" * 40
    _post(rig, gh)
    assert f"not the PR's head, which is `{'e' * 9}`" in gh.comments[0]["body"]


def test_a_pr_that_cannot_be_read_again_leaves_the_card_written(rig, gh):
    gh.reread_fails = True
    with pytest.raises(post.PostError, match="the card is written: `bench.py post"):
        _post(rig, gh)
    assert gh.comments == []
    assert rig.state()["cards"][-1]["verdict"] in brun.WRITTEN


def test_a_run_that_left_samples_out_lists_them(rig, gh):
    rig.server.ends[("S1", None)] = ("failed", "x")
    assert _post(rig, gh) == 1
    body = gh.comments[0]["body"]
    assert "**Left out:**" in body and "- set Db: 1 sample(s) failed" in body
    assert "S1" not in body


# -------------------------------------------------------- the baseline


def test_no_baseline_yet_is_said_and_nothing_is_diffed(rig, gh):
    _post(rig, gh)
    assert rig.compare.calls[0]["baseline"] is None
    assert "No diff: there is no baseline of develop yet." in gh.comments[0]["body"]


def test_a_baseline_older_than_the_merge_base_is_not_diffed_against(rig, gh, capsys):
    first = _develop_baseline(rig)
    # The PR was cut from a develop newer than the baseline's commit.
    rig.instance.merge_bases[(BRANCH, "origin/develop")] = "f" * 40

    _post(rig, gh)

    assert ("merge_base", BRANCH, "origin/develop") in rig.instance.calls
    assert rig.compare.calls[-1]["baseline"] is None
    assert not (rig.card_dir() / "diff.json").exists()
    assert rig.state()["cards"][-1]["baseline"] is None
    why = (
        f"No diff: develop's baseline ({DEVELOP[:9]}, made {first['at']}) is older "
        f"than this PR's merge base {'f' * 9}"
    )
    assert why in gh.comments[0]["body"]
    assert why in capsys.readouterr().out


OLDER = "c" * 40


def _older_develop_card(rig):
    """A card of an older commit of develop, made after develop's baseline."""
    rig.instance.shas["older"] = OLDER
    rig.instance.revisions[OLDER] = rig.instance.revisions[DEVELOP]
    rig.instance.on_develop.add(OLDER)
    rig.instance.ancestry |= {(OLDER, DEVELOP), (OLDER, BRANCH)}
    assert rig.run("older") == 0
    return rig.state()["cards"][-1]


def test_a_stale_baseline_gives_way_to_the_newest_card_of_develop_behind_the_ref(
    rig, gh, capsys
):
    first = _develop_baseline(rig)
    older = _older_develop_card(rig)
    rig.instance.merge_bases[(BRANCH, "origin/develop")] = "f" * 40
    rig.instance.ancestry.add((DEVELOP, BRANCH))

    _post(rig, gh)

    # develop's card is behind the PR's head and newer than the older one,
    # though that one was made later.
    given = rig.compare.calls[-1]["baseline"]
    assert given == rig.home.cards / first["path"] / "card.json"
    assert rig.compare.calls[-1]["absolute"] is False
    printed = capsys.readouterr().out
    assert (
        f"baseline: develop's card of {first['at']} (origin/develop at "
        f"{DEVELOP[:9]}), the rolling baseline, as no newer card of develop is "
        f"behind topic. It is older than this PR's merge base {'f' * 9}: what "
        f"develop merged between the two counts as the branch's."
    ) in printed
    body = gh.comments[0]["body"]
    assert f"**Since develop's baseline** (`origin/develop` at `{DEVELOP[:9]}`" in body
    assert "No diff" not in body
    diff = json.loads((rig.card_dir() / "diff.json").read_text())
    assert diff["baseline"]["sha"] == DEVELOP
    assert rig.state()["cards"][-1]["baseline"] == first["path"]
    assert rig.state()["baseline"] == first

    # Where develop's card is not behind the ref, the older one is read.
    rig.instance.ancestry.discard((DEVELOP, BRANCH))
    _post(rig, gh)
    assert (
        rig.compare.calls[-1]["baseline"]
        == rig.home.cards / older["path"] / "card.json"
    )
    assert f"(`older` at `{OLDER[:9]}`" in gh.comments[0]["body"]
    assert (
        f"baseline: develop's card of {older['at']} (older at {OLDER[:9]}), the "
        f"newest card of develop behind topic, in place of the rolling baseline "
        f"({DEVELOP[:9]}, made {first['at']}). It is older than this PR's merge "
        f"base {'f' * 9}: what develop merged between the two counts as the "
        f"branch's."
    ) in capsys.readouterr().out

    # A card at the merge base itself leaves nothing of develop's out.
    rig.instance.merge_bases[(BRANCH, "origin/develop")] = OLDER
    rig.instance.ancestry.discard((OLDER, DEVELOP))
    _post(rig, gh)
    assert (
        f"baseline: develop's card of {older['at']} (older at {OLDER[:9]}), the "
        f"newest card of develop behind topic, at this PR's merge base."
    ) in capsys.readouterr().out

    # With no merge base found, the line says what that leaves open.
    rig.instance.merge_bases[(BRANCH, "origin/develop")] = None
    _post(rig, gh)
    assert (
        f"baseline: develop's card of {older['at']} (older at {OLDER[:9]}), the "
        f"newest card of develop behind topic. The merge base of this PR could "
        f"not be found, so what develop merged after that card may count as the "
        f"branch's."
    ) in capsys.readouterr().out


def test_of_the_cards_behind_the_ref_the_newest_commit_s_latest_is_read(rig, gh):
    older = _older_develop_card(rig)
    first = _develop_baseline(rig)
    # A second card of develop's commit, made later and not the baseline.
    assert rig.run("origin/develop") == 0
    again = rig.state()["cards"][-1]
    assert again["path"] != first["path"] and rig.state()["baseline"] == first
    rig.instance.merge_bases[(BRANCH, "origin/develop")] = "f" * 40
    rig.instance.ancestry.add((DEVELOP, BRANCH))

    _post(rig, gh)

    given = rig.compare.calls[-1]["baseline"]
    assert given == rig.home.cards / again["path"] / "card.json"
    assert given != rig.home.cards / older["path"] / "card.json"


def test_a_card_without_a_verdict_or_its_files_is_no_baseline_for_a_ref(rig, gh):
    first = _develop_baseline(rig)
    assert rig.run("origin/develop") == 0
    rig.instance.merge_bases[(BRANCH, "origin/develop")] = "f" * 40
    rig.instance.ancestry.add((DEVELOP, BRANCH))
    state = rig.state()
    again = state["cards"][-1]
    rolling = rig.home.cards / first["path"] / "card.json"

    state["cards"][-1]["verdict"] = "error"
    rig.runner().save_state(state)
    _post(rig, gh)
    assert rig.compare.calls[-1]["baseline"] == rolling

    state["cards"][-1]["verdict"] = "pass"
    rig.runner().save_state(state)
    (rig.home.cards / again["path"] / "card.json").unlink()
    _post(rig, gh)
    assert rig.compare.calls[-1]["baseline"] == rolling


def test_a_card_with_samples_left_out_is_no_baseline_for_a_ref(rig, gh):
    _develop_baseline(rig)
    older = _older_develop_card(rig)
    rig.instance.merge_bases[(BRANCH, "origin/develop")] = "f" * 40
    rig.instance.ancestry.add((DEVELOP, BRANCH))
    summary_file = rig.home.cards / rig.state()["baseline"]["path"] / "run.json"
    summary = json.loads(summary_file.read_text())
    summary["sets"]["Db"]["left_out"] = {"failed": 1}
    summary_file.write_text(json.dumps(summary))

    _post(rig, gh)

    assert (
        rig.compare.calls[-1]["baseline"]
        == rig.home.cards / older["path"] / "card.json"
    )


def test_a_card_of_other_sets_is_no_baseline_for_a_ref(rig, gh):
    _develop_baseline(rig)
    rig.instance.merge_bases[(BRANCH, "origin/develop")] = "f" * 40
    rig.instance.ancestry.add((DEVELOP, BRANCH))
    rig.instance.shas["older"] = OLDER
    rig.instance.revisions[OLDER] = rig.instance.revisions[DEVELOP]
    rig.instance.on_develop.add(OLDER)
    rig.instance.ancestry |= {(OLDER, BRANCH)}
    state = rig.state()
    state["cards"][-1]["sets"] = ["Db"]
    state["baseline"]["sets"] = ["Db"]
    rig.runner().save_state(state)

    _post(rig, gh)

    assert rig.compare.calls[-1]["baseline"] is None
    assert "No diff: develop's baseline" in gh.comments[0]["body"]


def test_a_card_of_a_commit_off_develop_is_no_baseline_for_a_ref(rig, gh):
    _develop_baseline(rig)
    rig.instance.merge_bases[(BRANCH, "origin/develop")] = "f" * 40
    rig.instance.ancestry.add((DEVELOP, BRANCH))
    rig.instance.on_develop.discard(DEVELOP)

    _post(rig, gh)

    assert rig.compare.calls[-1]["baseline"] is None


def test_a_baseline_at_or_after_the_merge_base_is_diffed_against(rig, gh):
    _develop_baseline(rig)
    rig.instance.merge_bases[(BRANCH, "origin/develop")] = "f" * 40
    rig.instance.ancestry.add(("f" * 40, DEVELOP))
    _post(rig, gh)
    assert rig.compare.calls[-1]["baseline"] is not None
    assert "Since develop's baseline" in gh.comments[0]["body"]


def test_a_merge_base_that_cannot_be_found_is_not_diffed_against(rig, gh):
    _develop_baseline(rig)
    rig.instance.merge_bases[(BRANCH, "origin/develop")] = None
    _post(rig, gh)
    assert rig.compare.calls[-1]["baseline"] is None
    assert "the merge base of this PR" in gh.comments[0]["body"]


def test_a_run_without_post_never_asks_for_the_merge_base(rig):
    _develop_baseline(rig)
    rig.run("topic", baseline=True)
    assert not [c for c in rig.instance.calls if c[0] == "merge_base"]


# ------------------------------------- the baseline beside the merge base

MERGE_BASE = "9" * 40


def _place(rig, side):
    """develop's baseline put on ``side`` of the PR's merge base (#3362)."""
    onto = (BRANCH, "origin/develop")
    if side == "at":
        rig.instance.merge_bases[onto] = DEVELOP
    elif side == "behind":
        # The baseline is older than the merge base: the newest card of
        # develop behind the head stands in, here the baseline itself.
        rig.instance.merge_bases[onto] = MERGE_BASE
        rig.instance.ancestry |= {(DEVELOP, BRANCH), (DEVELOP, MERGE_BASE)}
        rig.instance.counts[(DEVELOP, MERGE_BASE)] = 3
    elif side == "ahead":
        # The PR is only behind develop: the baseline is newer than its base.
        rig.instance.merge_bases[onto] = MERGE_BASE
        rig.instance.ancestry.add((MERGE_BASE, DEVELOP))
        rig.instance.counts[(MERGE_BASE, DEVELOP)] = 1
    elif side == "unknown":
        rig.instance.merge_bases[onto] = None
        rig.instance.ancestry.add((DEVELOP, BRANCH))


SENTENCES = {
    "at": None,
    "behind": (
        f"3 develop commits were merged between this baseline and this PR's merge "
        f"base `{MERGE_BASE[:9]}`: what they changed counts here as this PR's."
    ),
    "ahead": (
        f"This baseline is 1 develop commit ahead of this PR's merge base "
        f"`{MERGE_BASE[:9]}`: a miss develop fixed in it reads here as new."
    ),
    "unknown": post.MERGE_BASE_UNKNOWN,
}
RECORDS = {
    "at": {"sha": DEVELOP, "side": "at", "commits": 0},
    "behind": {"sha": MERGE_BASE, "side": "behind", "commits": 3},
    "ahead": {"sha": MERGE_BASE, "side": "ahead", "commits": 1},
    "unknown": {"sha": None, "side": None, "commits": None},
}


def _reading(rig, gh):
    """What a card's verdict and split are, beside its merge-base record."""
    out = rig.card_dir()
    diff = json.loads((out / "diff.json").read_text())
    summary = json.loads((out / "run.json").read_text())
    where = diff["baseline"].pop("merge_base")
    summary_where = summary["baseline"].pop("merge_base")
    assert summary_where == where
    body = gh.bench_comments()[0]["body"]
    since = body.split("**Since develop's baseline**")[1]
    return where, since, {"card": summary["card"], "diff": diff}


@pytest.mark.parametrize("side", ["behind", "ahead", "unknown"])
def test_a_baseline_off_the_merge_base_says_so_and_moves_no_verdict(rig, side):
    _develop_baseline(rig)
    gh = FakeGh()
    _place(rig, "at")
    assert _post(rig, gh) == 0
    at, at_since, at_read = _reading(rig, gh)
    assert at == RECORDS["at"]
    assert "this PR's merge base" not in at_since

    gh = FakeGh()
    _place(rig, side)
    assert _post(rig, gh) == 0
    where, since, read = _reading(rig, gh)
    assert where == RECORDS[side]
    # The sentence sits under the "Since develop's baseline" line.
    assert since.split("\n\n")[1] == SENTENCES[side]
    # The verdict, the gate line and the split are the same as at the base.
    assert read == at_read


def test_a_baseline_on_another_line_of_develop_says_so(rig, gh):
    _develop_baseline(rig)
    rig.instance.merge_bases[(BRANCH, "origin/develop")] = MERGE_BASE
    # Neither is behind the other, as after a develop rewritten; the stand-in
    # is read since the rolling baseline is behind the head.
    rig.instance.ancestry.add((DEVELOP, BRANCH))
    _post(rig, gh)
    where = json.loads((rig.card_dir() / "diff.json").read_text())["baseline"]
    assert where["merge_base"] == {"sha": MERGE_BASE, "side": "apart", "commits": None}
    assert "are on separate lines of develop" in gh.comments[0]["body"]
    assert not [c for c in rig.instance.calls if c[0] == "commits_between"]


def test_an_uncounted_gap_is_said_without_a_number():
    base = {"merge_base": {"sha": MERGE_BASE, "side": "behind", "commits": None}}
    assert post.merge_base_line(base).startswith(
        "Some develop commits were merged between this baseline"
    )
    base["merge_base"].update(side="ahead", commits=2)
    assert post.merge_base_line(base).startswith(
        "This baseline is 2 develop commits ahead"
    )
    at = f"`{MERGE_BASE[:9]}`"
    base["merge_base"].update(side="behind", commits=1)
    assert post.merge_base_line(base) == (
        f"1 develop commit was merged between this baseline and this PR's merge "
        f"base {at}: what it changed counts here as this PR's."
    )
    base["merge_base"].update(side="ahead", commits=1)
    assert post.merge_base_line(base) == (
        f"This baseline is 1 develop commit ahead of this PR's merge base {at}: "
        f"a miss develop fixed in it reads here as new."
    )


def test_a_diff_from_before_the_merge_base_was_recorded_posts_without_it(rig, gh):
    _develop_baseline(rig)
    _place(rig, "behind")
    assert _post(rig, gh) == 0
    out = rig.card_dir()
    diff = json.loads((out / "diff.json").read_text())
    del diff["baseline"]["merge_base"]
    (out / "diff.json").write_text(json.dumps(diff))
    summary = json.loads((out / "run.json").read_text())
    body = post.card_body(summary, out, PR, [], cr)
    assert "**Since develop's baseline**" in body
    assert SENTENCES["behind"] not in body
    assert "merge base" not in body.split("**Since develop's baseline**")[1]


def test_a_card_not_posted_records_no_merge_base(rig):
    _develop_baseline(rig)
    rig.run("topic", baseline=True)
    summary = json.loads((rig.card_dir() / "run.json").read_text())
    assert summary["baseline"]["sha"] == DEVELOP
    assert "merge_base" not in summary["baseline"]


# ------------------------------------------------------- refusals


def test_a_fork_is_refused_before_anything_runs(rig, capsys):
    gh = FakeGh(cross=True)
    with pytest.raises(post.PostError, match="comes from a fork"):
        _post(rig, gh)
    assert rig.instance.calls == []
    assert gh.comments == [] and not rig.compare.calls


def test_a_planted_name_posts_the_refusal_and_never_the_name(rig, gh):
    rig.compare.plant = ("card_Db.json", " Instrument9")
    assert _post(rig, gh) == 2
    body = gh.comments[0]["body"]
    assert "### Bench card refused" in body
    assert (
        "**The card was refused by the scrub:** card_Db.json holds a name the "
        "bench instance holds" in body
    )
    assert "Nothing of it was written or posted" in body
    assert "Instrument9" not in body


@pytest.mark.parametrize(
    "plant, kind",
    [
        ("sample S3", "a sample, file or run id"),
        (" a1.raw ", "a raw file's name"),
        (" localhost ", "a host name"),
    ],
)
def test_a_refusal_names_the_kind_of_name(rig, gh, plant, kind):
    rig.compare.plant = ("card.md", plant)
    _post(rig, gh)
    body = gh.comments[0]["body"]
    assert f"card.md holds {kind}." in body
    assert plant.strip().split()[-1] not in body


def test_the_comparison_s_own_refusal_posts_its_kind(rig, gh):
    def refusing(**kwargs):
        with open(kwargs["log"], "a") as fh:
            fh.write("$ compare_runs.py --sets x\n")
            fh.write(
                "card refused, nothing written: card_Et.md holds 'W2', which the "
                "deny list names\n"
            )
        return 2

    rig.compare = refusing
    assert _post(rig, gh) == 2
    body = gh.comments[0]["body"]
    assert "card_Et.md holds a sample, file or run id" in body
    assert "W2" not in body


def test_a_comment_the_scrub_refuses_is_replaced_by_its_refusal(rig, gh, capsys):
    # The reference's version string is the server's text, on the comment only.
    state = rig.state()
    state["reference"]["version"] = "1.0.0+Instrument9"
    bench.save_state(rig.home, state)
    for rows in rig.server.listing.values():
        rows[0]["engine_version"] = "1.0.0+Instrument9"

    assert _post(rig, gh) == 0

    body = gh.comments[0]["body"]
    assert "### Bench card refused" in body
    assert "the comment holds a name the bench instance holds" in body
    assert (
        "The card was written on the agent box, but the comment was not posted" in body
    )
    assert "Instrument9" not in body
    printed = capsys.readouterr().out
    assert "the comment was refused by the scrub" in printed
    assert "Instrument9" not in printed
    assert "the scrub refused the comment" in (rig.card_dir() / "run.log").read_text()


def test_the_comment_s_own_words_refuse_nothing(rig, gh):
    _develop_baseline(rig)
    rig.instance.merge_bases[(BRANCH, "origin/develop")] = "f" * 40
    # Every word of these is one the comment prints of its own, and prints here.
    rig.instance.names["names"] += ["Merge base", "Nightly", "Bench card", "PR head"]
    assert _post(rig, gh) == 0
    body = gh.comments[0]["body"]
    assert "### Bench card: PASS" in body and "the nightly run" in body
    # run.json keeps why there is no diff, in the same words, for `bench.py post`.
    summary = json.loads((rig.card_dir() / "run.json").read_text())
    assert summary["no_diff"].startswith("No diff: develop's baseline")


# ------------------------------------------------------- failures


def test_a_failed_run_posts_the_error_s_tail(rig, gh):
    rig.instance.db = ["r9"]
    with pytest.raises(brun.RunError, match="alembic revision r9"):
        _post(rig, gh)
    body = gh.comments[0]["body"]
    assert "### Bench run failed" in body
    assert "**The run stopped: RunError.**" in body
    assert "the bench database is at alembic revision r9" in body
    assert f"`topic` at `{BRANCH[:9]}`" in body
    # The stack is still taken down.
    assert rig.instance.calls[-2:] == ["stop", "remove_worktree"]


def test_a_failure_names_the_pr_s_head_as_it_is_when_it_is_posted(rig, gh):
    rig.instance.db = ["r9"]
    gh.heads = ["f" * 40]
    with pytest.raises(brun.RunError):
        _post(rig, gh)
    body = gh.comments[0]["body"]
    assert f"`topic` at `{BRANCH[:9]}`, the PR's head." in body
    assert "f" * 9 not in body


def test_a_failure_still_posts_when_the_pr_cannot_be_read_again(rig, gh, capsys):
    rig.instance.db = ["r9"]
    gh.head = "f" * 40
    gh.reread_fails = True
    with pytest.raises(brun.RunError, match="alembic revision r9"):
        _post(rig, gh)
    body = gh.comments[0]["body"]
    assert "### Bench run failed" in body
    # The head read first stands in.
    assert f"not the PR's head, which is `{'f' * 9}`" in body
    assert "the PR could not be read again" in capsys.readouterr().out


def test_a_run_that_fails_before_the_checkout_is_posted_too(rig, gh):
    state = rig.state()
    state["reference"] = None
    bench.save_state(rig.home, state)
    with pytest.raises(brun.RunError):
        _post(rig, gh)
    body = gh.comments[0]["body"]
    assert "no reference at a pin" in body and "`topic` at `?`" in body


def test_an_error_that_names_a_sample_is_not_posted(rig, gh):
    def broken(**kwargs):
        raise RuntimeError("compare broke on sample S2")

    rig.compare = broken
    with pytest.raises(RuntimeError):
        _post(rig, gh)
    body = gh.comments[0]["body"]
    assert "**The run stopped: RuntimeError.**" in body
    assert (
        "The error's text was refused by the scrub: it holds a sample, file or "
        "run id." in body
    )
    assert "S2" not in body


def test_an_error_that_names_this_run_s_run_is_not_posted(rig, gh):
    # Run ids of their own, apart from the sample's: only this run knows them.
    assign = rig.server.assign

    def renamed(sample, config):
        launch = assign(sample, config)
        if launch.run_id:
            row = rig.server.listing[sample][0]
            row["peak_assignment_run_id"] = launch.run_id = (
                f"Q{len(rig.server.assigned)}"
            )
        return launch

    def broken(**kwargs):
        raise RuntimeError("the comparison hung on Q2")

    rig.server.assign = renamed
    rig.compare = broken
    with pytest.raises(RuntimeError):
        _post(rig, gh, sets=["Db"])
    body = gh.comments[0]["body"]
    assert "it holds a sample, file or run id" in body and "Q2" not in body


def test_a_refusal_the_scrub_refuses_too_posts_nothing(rig, gh, monkeypatch):
    monkeypatch.setattr(
        post, "refused_body", lambda summary, pr, where, kind: "leaks Instrument9"
    )
    state = rig.state()
    state["reference"]["version"] = "1.0.0+Instrument9"
    bench.save_state(rig.home, state)
    for rows in rig.server.listing.values():
        rows[0]["engine_version"] = "1.0.0+Instrument9"
    with pytest.raises(post.PostError, match="nothing was posted"):
        _post(rig, gh)
    assert gh.comments == []


def test_an_error_whose_deny_list_cannot_be_built_posts_no_text(rig, gh):
    def no_database():
        raise RuntimeError("the database at db.example is down")

    # The card's deny list needs the database: the run stops there, and the
    # failure's own deny list cannot be built either.
    rig.instance.private_names = no_database
    with pytest.raises(RuntimeError, match="is down"):
        _post(rig, gh)
    body = gh.comments[0]["body"]
    assert "**The run stopped: RuntimeError.**" in body
    assert "The deny list could not be built to scrub the error" in body
    assert "db.example" not in body


def test_a_failure_that_cannot_be_posted_keeps_the_run_s_error(rig, gh, capsys):
    def broken(*args):
        raise post.PostError("gh api failed")

    rig.instance.db = ["r9"]
    gh.create = broken
    with pytest.raises(brun.RunError, match="alembic revision"):
        _post(rig, gh)
    assert "the failure could not be posted: gh api failed" in capsys.readouterr().out


def test_a_comparison_that_wrote_no_card_posts_its_output_s_tail(rig, gh):
    def failing(**kwargs):
        with open(kwargs["log"], "a") as fh:
            fh.write("$ compare_runs.py --sets x\n")
            fh.write("Traceback (most recent call last):\nValueError: no frame\n")
        return 1

    rig.compare = failing
    assert _post(rig, gh) == 2
    body = gh.comments[0]["body"]
    assert "**The comparison wrote no card (exit 1).**" in body
    assert "ValueError: no frame" in body
    assert "$ compare_runs.py" not in body


def test_a_comparison_that_wrote_no_card_posts_when_the_pr_cannot_be_read_again(
    rig, gh, capsys
):
    def failing(**kwargs):
        with open(kwargs["log"], "a") as fh:
            fh.write("Traceback (most recent call last):\nValueError: no frame\n")
        return 1

    rig.compare = failing
    gh.head = "f" * 40
    gh.reread_fails = True
    assert _post(rig, gh) == 2
    body = gh.comments[0]["body"]
    assert "**The comparison wrote no card (exit 1).**" in body
    # The head read first stands in: nothing could post this later.
    assert f"not the PR's head, which is `{'f' * 9}`" in body
    assert "the PR could not be read again" in capsys.readouterr().out


def test_a_refused_card_posts_when_the_pr_cannot_be_read_again(rig, gh):
    rig.compare.plant = ("card_Db.json", " Instrument9")
    gh.reread_fails = True
    assert _post(rig, gh) == 2
    assert "### Bench card refused" in gh.comments[0]["body"]


# ------------------------------------------- a failure under an existing card


def _card_then(rig, gh):
    """A PR whose bench comment holds a card, and that comment's text."""
    _develop_baseline(rig)
    assert _post(rig, gh) == 0
    (comment,) = gh.bench_comments()
    return comment["body"]


def _added(before, after):
    """The one line a post added under a comment, which kept what it held."""
    assert after.startswith(before.rstrip("\n") + "\n\n")
    added = after[len(before.rstrip("\n")) + 2 :]
    assert added.endswith("\n") and "\n" not in added[:-1], added
    return added[:-1]


def test_a_failed_run_on_a_pr_with_a_card_keeps_it_and_adds_one_line(rig, gh, capsys):
    card = _card_then(rig, gh)
    rig.instance.db = ["r9"]

    with pytest.raises(brun.RunError, match="alembic revision r9"):
        _post(rig, gh)

    (comment,) = gh.bench_comments()
    line = _added(card, comment["body"])
    assert line.startswith(f"**Bench run failed on `{BRANCH[:9]}`** (")
    assert (
        "The run stopped: RunError. `the bench database is at alembic revision r9"
        in line
    )
    assert "### Bench card: PASS" in comment["body"]
    assert [c[0] for c in gh.calls].count("create") == 1
    assert (
        "added the failure under the bench comment on PR #7" in capsys.readouterr().out
    )


def test_a_second_failure_adds_a_second_line(rig, gh):
    card = _card_then(rig, gh)
    rig.instance.db = ["r9"]
    for _ in range(2):
        with pytest.raises(brun.RunError):
            _post(rig, gh)
    body = gh.bench_comments()[0]["body"]
    assert body.startswith(card.rstrip("\n"))
    assert body.count("**Bench run failed on") == 2


def test_a_stopped_run_adds_its_stop_under_the_card(rig, gh):
    card = _card_then(rig, gh)

    def stopped(**kwargs):
        raise base.stopping.Stopped(15, "SIGTERM")

    rig.compare = stopped
    with pytest.raises(base.stopping.Stopped):
        _post(rig, gh)
    line = _added(card, gh.bench_comments()[0]["body"])
    assert line.endswith("The run was stopped: SIGTERM.")
    assert rig.state()["cards"][-1]["verdict"] == "stopped"


def test_a_stopped_run_with_no_comment_yet_posts_the_whole_failure(rig, gh):
    def stopped(**kwargs):
        raise base.stopping.Stopped(1, base.stopping.PARENT_GONE)

    rig.compare = stopped
    with pytest.raises(base.stopping.Stopped):
        _post(rig, gh)
    body = gh.bench_comments()[0]["body"]
    assert "### Bench run failed" in body
    assert "**The run was stopped: the process that started it went away.**" in body


def test_a_comparison_that_wrote_no_card_under_a_card_adds_its_last_line(rig, gh):
    card = _card_then(rig, gh)

    def failing(**kwargs):
        with open(kwargs["log"], "a") as fh:
            fh.write("$ compare_runs.py --sets x\n")
            fh.write("Traceback (most recent call last):\nValueError: no frame\n")
        return 1

    rig.compare = failing
    assert _post(rig, gh) == 2
    line = _added(card, gh.bench_comments()[0]["body"])
    assert line.endswith(
        "The comparison wrote no card (exit 1). `ValueError: no frame`"
    )


def test_a_refused_card_under_a_card_adds_its_refusal(rig, gh):
    card = _card_then(rig, gh)
    rig.compare.plant = ("card_Db.json", " Instrument9")
    assert _post(rig, gh) == 2
    line = _added(card, gh.bench_comments()[0]["body"])
    assert "The card was refused by the scrub: card_Db.json holds a name" in line
    assert "Instrument9" not in line


def test_a_run_that_reads_nothing_under_a_card_adds_its_line(rig, gh):
    card = _card_then(rig, gh)
    for sample in ("S1", "S2", "S3"):
        rig.server.refuse[(sample, None)] = ("sample_ineligible", "no peaks")
    assert _post(rig, gh) == 2
    line = _added(card, gh.bench_comments()[0]["body"])
    assert line.endswith("No set could be read.")


def test_a_failure_s_line_the_scrub_refuses_says_only_the_kind(rig, gh, monkeypatch):
    card = _card_then(rig, gh)
    line_of = post.failure_line
    calls = []

    def leaky(summary, what, text=None):
        calls.append(what)
        if len(calls) == 1:
            return line_of(summary, "it broke on Instrument9", text)
        return line_of(summary, what, text)

    monkeypatch.setattr(post, "failure_line", leaky)
    rig.instance.db = ["r9"]
    with pytest.raises(brun.RunError):
        _post(rig, gh)
    line = _added(card, gh.bench_comments()[0]["body"])
    assert "Instrument9" not in line
    assert line.endswith(
        "The error holds a name the bench instance holds (a workspace, dataset, "
        "batch, instrument, ionization mode, collection or set label)."
    )


def test_a_failure_whose_deny_list_cannot_be_built_adds_a_line_without_text(rig, gh):
    card = _card_then(rig, gh)

    def no_database():
        raise RuntimeError("the database at db.example is down")

    rig.instance.private_names = no_database
    with pytest.raises(RuntimeError):
        _post(rig, gh)
    line = _added(card, gh.bench_comments()[0]["body"])
    assert line.endswith("The run stopped: RuntimeError.")
    assert "db.example" not in line


def test_a_refused_card_that_cannot_be_posted_gives_no_post_hint(rig, gh):
    def refused(number, body):
        raise post.PostError("gh api failed: 401")

    gh.create = refused
    rig.compare.plant = ("card_Db.json", " Instrument9")
    with pytest.raises(post.PostError) as failed:
        _post(rig, gh)
    assert "bench.py post" not in str(failed.value)


def test_a_failure_s_line_goes_under_the_first_comment_it_may_edit(rig, gh):
    card = _card_then(rig, gh)
    gh.comments.insert(
        0, {"id": 9, "url": "u9", "body": post.MARKER + "\nanother identity's"}
    )
    gh.uneditable.add(9)
    rig.instance.db = ["r9"]
    with pytest.raises(brun.RunError):
        _post(rig, gh)
    assert gh.comments[0]["body"] == post.MARKER + "\nanother identity's"
    _added(card, gh.comments[1]["body"])


def test_a_failure_with_no_comment_it_may_edit_posts_the_whole_failure(rig, gh):
    _card_then(rig, gh)
    gh.uneditable.add(gh.comments[0]["id"])
    rig.instance.db = ["r9"]
    with pytest.raises(brun.RunError):
        _post(rig, gh)
    assert len(gh.bench_comments()) == 2
    assert "### Bench run failed" in gh.bench_comments()[1]["body"]


def test_a_failure_line_names_the_commit_and_the_error_s_last_line():
    line = post.failure_line(
        {"sha": BRANCH}, "The run stopped: X.", "first\nlast `one`\n\n"
    )
    assert line.startswith(f"**Bench run failed on `{BRANCH[:9]}`** (")
    assert line.endswith("The run stopped: X. `last 'one'`")
    assert post.failure_line({"sha": None}, "w").startswith(
        "**Bench run failed on `?`**"
    )
    long = post.failure_line({"sha": BRANCH}, "w", "x" * 1000)
    assert long.endswith("`" + "x" * post.LINE_CHARS + "`")


# ------------------------------------------------------- posting a made card


def test_post_posts_the_card_of_the_ref_s_head_without_running(rig, gh, capsys):
    _develop_baseline(rig)
    assert rig.run("topic", baseline=True) == 0
    rig.instance.calls.clear()
    compared = len(rig.compare.calls)

    assert rig.runner().post("topic", post.Poster(gh=gh, number=7)) == 0

    (comment,) = gh.bench_comments()
    body = comment["body"]
    assert body.startswith(post.MARKER + "\n### Bench card: PASS\n")
    assert f"`topic` at `{BRANCH[:9]}`, the PR's head" in body
    assert f"**Since develop's baseline** (`origin/develop` at `{DEVELOP[:9]}`" in body
    assert "<summary>Card Db</summary>" in body
    # Nothing ran: no build, no backend, no comparison.
    assert rig.instance.calls == [] and len(rig.compare.calls) == compared
    assert "posted the bench comment on PR #7" in capsys.readouterr().out
    assert "posting the card of topic" in (rig.card_dir() / "run.log").read_text()


def test_post_keeps_why_the_card_has_no_diff(rig, gh):
    lost = FakeGh()

    def refused(number, body):
        raise post.PostError("gh api failed: 401")

    # The run's own post failed, as it does once its starter's identity is gone.
    lost.create = refused
    with pytest.raises(post.PostError):
        _post(rig, lost)
    assert rig.runner().post("topic", post.Poster(gh=gh, number=7)) == 0
    assert "**No diff: there is no baseline of develop yet.**" in gh.comments[0]["body"]


def test_post_refuses_a_card_of_another_commit(rig, gh):
    assert rig.run("topic") == 0
    rig.instance.shas["topic"] = "c" * 40
    with pytest.raises(
        brun.RunError,
        match=f"the newest card of topic is of {BRANCH[:9]}, not of its head ccccccccc",
    ):
        rig.runner().post("topic", post.Poster(gh=gh, number=7))
    assert gh.comments == []


def test_post_takes_the_newest_written_card_past_a_later_stopped_run(rig, gh):
    assert rig.run("topic") == 0
    rig.compare.verdict = "fail"
    assert rig.run("topic", fresh=True) == 1

    def stopped(**kwargs):
        raise base.stopping.Stopped(15, "SIGTERM")

    rig.compare = stopped
    with pytest.raises(base.stopping.Stopped):
        rig.run("topic", fresh=True)
    assert [c["verdict"] for c in rig.state()["cards"]] == ["pass", "fail", "stopped"]

    assert rig.runner().post("topic", post.Poster(gh=gh, number=7)) == 0
    assert "### Bench card: FAIL" in gh.comments[0]["body"]


def test_post_refuses_a_ref_with_no_written_card(rig, gh):
    with pytest.raises(brun.RunError, match="no written card of topic"):
        rig.runner().post("topic", post.Poster(gh=gh, number=7))
    # A card of another ref is not this one's.
    assert rig.run("origin/develop") == 0
    with pytest.raises(brun.RunError, match="no written card of topic"):
        rig.runner().post("topic", post.Poster(gh=gh, number=7))


def test_post_refuses_a_card_that_was_not_written_whole(rig, gh):
    assert rig.run("topic") == 0
    # A run stopped once its card's files were in place, before its record.
    state = rig.state()
    state["cards"][-1]["verdict"] = "stopped"
    bench.save_state(rig.home, state)
    with pytest.raises(brun.RunError, match="no written card of topic"):
        rig.runner().post("topic", post.Poster(gh=gh, number=7))


@pytest.mark.parametrize("gone", ["card.json", "run.json"])
def test_post_refuses_a_card_whose_files_are_gone(rig, gh, gone):
    assert rig.run("topic") == 0
    (rig.card_dir() / gone).unlink()
    with pytest.raises(brun.RunError, match="no written card of topic"):
        rig.runner().post("topic", post.Poster(gh=gh, number=7))


def test_a_card_s_level_block_passes_the_scrub_beside_a_name_of_its_words(rig, gh):
    """The batch arm's level block (MAS-1307) is the card's own text: a batch
    named with its words leaves the comment posted, the block in it."""
    cr = brun._compare_module()
    rig.instance.names["names"].append("Level lock members moved")
    counts = {
        "anchors_read": 835,
        "levels": {"4a": 211, "4b": 115, "5a": 478, "5b": 31},
        "lifted": 6,
        "refuted": 3,
        "members_moved": 147,
        "by_halogen_lock": 6,
    }
    block = cr.level_lines(
        {"columns": {"Db": {"level": cr.level_reading(counts)}}}, ["Db"]
    )
    rig.compare.plant = ("card_Db.md", "\n".join(block + ["", cr.BATCH_ARM_COVERS]))
    assert _post(rig, gh, batch=True) == 0
    body = gh.comments[0]["body"]
    assert "refused" not in body
    assert f"### {cr.LEVEL_HEAD}" in body
    assert (
        "| Db | 835 | 4a 211 / 4b 115 / 5a 478 / 5b 31 | 6 | 6 | - | - | 3 | 147 |"
        in (body)
    )


def test_post_scrubs_the_comment_again(rig, gh):
    assert rig.run("topic") == 0
    # A name the instance came to hold since the card was made.
    rig.instance.names["names"].append("Acquisitions Instrument7")
    card = rig.card_dir() / "card_Db.md"
    card.write_text(card.read_text() + "\nInstrument7\n")
    assert rig.runner().post("topic", post.Poster(gh=gh, number=7)) == 0
    body = gh.comments[0]["body"]
    assert "### Bench card refused" in body and "Instrument7" not in body


def test_a_card_that_could_not_be_posted_says_how_to_post_it_later(rig, gh):
    def refused(number, body):
        raise post.PostError("gh api failed: 401")

    gh.create = refused
    with pytest.raises(
        post.PostError,
        match="gh api failed: 401; the card is written: `bench.py post topic --pr 7` posts it",
    ):
        _post(rig, gh)
    assert rig.state()["cards"][-1]["verdict"] == "pass"


def test_the_command_line_posts_a_made_card(tmp_path, monkeypatch):
    calls = []
    gh = FakeGh()

    class Runner:
        def __init__(self, **kwargs):
            pass

        def post(self, ref, poster):
            calls.append((ref, poster.number, poster.pr.head_sha))
            return 0

    monkeypatch.setattr(brun, "BenchRun", Runner)
    monkeypatch.setattr(post, "GhCli", lambda: gh)
    home = bench.Home(tmp_path / "home")
    # It takes no lock: a run may hold it meanwhile.
    with home.lock():
        argv = ["--home", str(home.root), "post", "topic", "--pr", "7"]
        assert bench.main(argv) == 0
    assert calls == [("topic", 7, BRANCH)]


def test_the_command_line_post_refuses_a_fork(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(post, "GhCli", lambda: FakeGh(cross=True))
    argv = ["--home", str(tmp_path / "home"), "post", "topic", "--pr", "7"]
    assert bench.main(argv) == 2
    assert "comes from a fork" in capsys.readouterr().err


def test_a_card_that_cannot_be_posted_is_a_refusal_on_the_command_line(
    tmp_path, monkeypatch, capsys
):
    class Gh(FakeGh):
        def create(self, number, body):
            raise post.PostError("gh api failed: 502")

    class Runner:
        def __init__(self, **kwargs):
            pass

        def reuse(self, ref, **kwargs):
            return None

        def run(self, ref, sets, decoys, baseline, post, fresh, batch, config):
            post.post("x")

    monkeypatch.setattr(brun, "BenchRun", Runner)
    monkeypatch.setattr(post, "GhCli", lambda: Gh())
    home = str(tmp_path / "home")
    assert bench.main(["--home", home, "run", "topic", "--post", "7"]) == 2
    assert "bench: gh api failed: 502" in capsys.readouterr().err


# ------------------------------------------------------- the command line


def test_the_command_line_posts_and_diffs_against_the_baseline(tmp_path, monkeypatch):
    calls = []
    gh = FakeGh()

    class Runner:
        def __init__(self, **kwargs):
            pass

        def reuse(self, ref, sets, decoys, baseline, post, batch, config):
            calls.append(("reuse", ref, baseline, post.number, post.pr.head_sha))
            return None

        def run(self, ref, sets, decoys, baseline, post, fresh, batch, config):
            calls.append((ref, baseline, post.number, post.pr.head_sha))
            return 0

    monkeypatch.setattr(brun, "BenchRun", Runner)
    monkeypatch.setattr(post, "GhCli", lambda: gh)
    home = str(tmp_path / "home")
    assert bench.main(["--home", home, "run", "topic", "--post", "7"]) == 0
    assert calls == [("reuse", "topic", True, 7, BRANCH), ("topic", True, 7, BRANCH)]


def test_the_command_line_refuses_a_fork_before_it_takes_the_lock(
    tmp_path, monkeypatch, capsys
):
    class Runner:
        def __init__(self, **kwargs):
            pass

        def run(self, *args, **kwargs):
            raise AssertionError("a fork never runs")

    monkeypatch.setattr(brun, "BenchRun", Runner)
    monkeypatch.setattr(post, "GhCli", lambda: FakeGh(cross=True))
    home = bench.Home(tmp_path / "home")
    home.make()
    with home.lock():
        argv = ["--home", str(home.root), "run", "topic", "--post", "7", "--no-wait"]
        assert bench.main(argv) == 2
    err = capsys.readouterr().err
    assert "comes from a fork" in err and "holds the lock" not in err


# ------------------------------------------------------- the comment's text


def _card(tmp_path, *, missed=False, moved=()):
    """A card folder as a run writes it, gated by the shipped thresholds."""
    thresholds = cr.load_thresholds(cr.DEFAULT_THRESHOLDS)
    readings = {
        "samples": {"value": 80, "n": None},
        "peaks": {"value": 67845, "n": None},
        "G6_assigned": {"value": 47 if missed else 2, "n": 12208},
    }
    card = {
        "format": cr.CARD_FORMAT,
        "engines": {"a": "mascope", "b": "peaky"},
        "columns": {"Db": {"instrument": "orbitrap", "readings": readings}},
        "gate": {
            "stage": "stage3",
            "verdict": "fail" if missed else "pass",
            "marks": {"Db": {"G6_assigned": "miss" if missed else "ok"}},
        },
        "thresholds": thresholds,
        "baseline": None,
    }
    out = tmp_path / "cards" / "topic" / "20261113-010000"
    out.mkdir(parents=True)
    (out / "card.json").write_text(json.dumps(card))
    (out / "card.md").write_text(
        "# Gate card: mascope against peaky\n\nthe whole card\n"
    )
    (out / "card_Db.md").write_text("# Card Db\n\nthe set's card\n")
    if moved is not None:
        diff = {
            "baseline": {
                "ref": "origin/develop",
                "sha": DEVELOP,
                "at": "then",
                "path": "p",
            },
            "compared": 3,
            "by_column": {"Db": 3},
            "moved": list(moved),
            "only_baseline": [],
            "only_card": [],
        }
        (out / "diff.json").write_text(json.dumps(diff))
    summary = {
        "ref": "topic",
        "sha": BRANCH,
        "reference": {"pin": "v0.9.0", "version": "0.9.0"},
        "decoys": False,
        "minutes": 93.8,
        "finished": "now",
        "sets": {"Db": {"samples": 80, "read": 80}},
        "card": {
            "verdict": card["gate"]["verdict"],
            "gate": "GATE line",
            "sets": ["Db"],
        },
    }
    return summary, out


PR = post.PullRequest(7, "url", BRANCH, "topic", "develop")


def test_the_headline_table_holds_the_samples_and_the_gated_readings(tmp_path):
    summary, out = _card(tmp_path, missed=True)
    body = post.card_body(summary, out, PR, [], cr)
    head = body.split("<details>")[0]
    assert "| metric | Db | target (stage3) |" in head
    assert "| samples read | 80 | - |" in head
    assert "| G6 on the tier: of them at assigned | 47 MISS | <= 5, a reading |" in head
    # A reading no target gates is in the whole card only.
    assert "| peaks |" not in head
    assert "### Bench card: FAIL" in head and "**GATE line**" in head


def test_a_reading_a_set_missed_is_a_headline_one_without_a_target_of_its_own(
    tmp_path,
):
    # A set held to a target of its own misses where the metric has none.
    summary, out = _card(tmp_path)
    card = json.loads((out / "card.json").read_text())
    card["gate"]["marks"]["Db"]["peaks"] = "miss"
    (out / "card.json").write_text(json.dumps(card))
    head = post.card_body(summary, out, PR, [], cr).split("<details>")[0]
    assert "| peaks | 67845 MISS | - |" in head


def test_the_moved_headline_readings_are_listed_and_the_rest_counted(tmp_path):
    moved = [
        {
            "set": "Db",
            "metric": "G6_assigned",
            "was": {"value": 11, "n": 11698},
            "now": {"value": 47, "n": 12208},
        },
        {
            "set": "Db",
            "metric": "peaks",
            "was": {"value": 1, "n": None},
            "now": {"value": 2, "n": None},
        },
    ]
    summary, out = _card(tmp_path, moved=moved)
    head = post.card_body(summary, out, PR, [], cr).split("<details>")[0]
    assert "2 of 3 readings moved." in head
    assert (
        "| Db | G6 on the tier: of them at assigned | 11 of 11698 | 47 of 12208 |"
        in head
    )
    assert "| Db | peaks |" not in head

    summary, out = _card(tmp_path / "2", moved=moved[1:])
    head = post.card_body(summary, out, PR, [], cr).split("<details>")[0]
    assert "None of the headline readings moved." in head


def test_the_whole_card_and_the_set_s_cards_are_collapsed(tmp_path):
    summary, out = _card(tmp_path, moved=None)
    body = post.card_body(summary, out, PR, [], cr, no_diff="No diff: none yet.")
    assert "**No diff: none yet.**" in body
    whole = body.split("<summary>The whole card</summary>")[1]
    assert "#### Gate card: mascope against peaky" in whole
    assert "<summary>Card Db</summary>" in whole and "#### Card Db" in whole


def test_a_card_too_long_for_a_comment_drops_the_set_s_cards_then_cuts(tmp_path):
    summary, out = _card(tmp_path)
    (out / "card_Db.md").write_text("x" * 40_000)
    (out / "card.md").write_text("y" * 30_000)
    body = post.card_body(summary, out, PR, [], cr)
    assert len(body) <= post.LIMIT and "<summary>Card Db</summary>" not in body
    assert "y" * 30_000 in body

    (out / "card.md").write_text("y" * 70_000)
    body = post.card_body(summary, out, PR, [], cr)
    assert len(body) <= post.LIMIT
    assert "cut to fit a comment; the whole card is on the agent box" in body


def test_a_refusal_and_a_failure_print_the_ref_and_its_commit_alone():
    summary = {
        "ref": "topic",
        "sha": BRANCH,
        "reference": {"pin": "v1", "version": "1+leak"},
        "sets": {},
    }
    for body in (
        post.refused_body(summary, PR, "card.md", "a host name"),
        post.failed_body(summary, PR, "The run stopped: X.", "a\n```b```"),
    ):
        assert body.startswith(post.MARKER + "\n")
        assert "leak" not in body and "v1" not in body
    assert "````\na\n```b```\n````" in post.failed_body(summary, PR, "w", "a\n```b```")


@pytest.mark.parametrize(
    "token, kind",
    [
        ("S3", "a sample, file or run id"),
        ("a1.raw", "a raw file's name"),
        ("ingest", "a raw file's name"),
        ("box", "a host name"),
        ("Instrument9", "a name the bench instance holds"),
        ("elsewhere", post.UNKNOWN_KIND),
    ],
)
def test_a_token_is_named_by_its_kind(token, kind):
    deny = {
        "ids": ["S3"],
        "strict": ["a1.raw", "ingest_2025.raw"],
        "hosts": ["box.lan"],
        "names": ["Acquisitions Instrument9"],
    }
    assert post.token_kind(token, deny).startswith(kind)


def test_the_comparison_s_refusal_is_read_off_its_output():
    text = (
        "x\ncard refused, nothing written: card.md holds 'S1', which the deny list names\n"
        'card refused, nothing written: card_Db.md holds "it\'s", which the deny list names\n'
    )
    assert post.refused_token(text) == ("card_Db.md", "it's")
    assert post.refused_token("nothing\n") is None


def test_the_tail_keeps_the_last_lines_within_its_size():
    text = "\n".join(f"line {n}" for n in range(100))
    assert post.tail(text, lines=3) == "line 97\nline 98\nline 99"
    assert post.tail(text, chars=7) == "line 99"


def test_the_comparison_s_output_is_what_follows_its_command(tmp_path):
    log = tmp_path / "run.log"
    log.write_text(
        "12:00 before\n$ compare_runs.py --sets a\nfirst\n$ compare_runs.py --sets b\nsecond\n"
    )
    assert brun._compare_output(log) == "second\n"
    assert brun._compare_output(tmp_path / "none") == ""


# ------------------------------------------------------- gh itself


@pytest.fixture
def fake_gh(tmp_path):
    """A ``gh`` that records its arguments and stdin and answers from a file."""
    log = tmp_path / "gh.jsonl"
    answers = tmp_path / "answers.json"
    script = tmp_path / "gh"
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        f"log = open({str(log)!r}, 'a')\n"
        "log.write(json.dumps({'argv': sys.argv[1:], 'stdin': sys.stdin.read()}) + '\\n')\n"
        f"answers = json.load(open({str(answers)!r}))\n"
        "key = ' '.join(sys.argv[1:3])\n"
        "code, out = answers.get(key, [0, ''])\n"
        "sys.stdout.write(out)\n"
        "sys.stderr.write('' if code == 0 else 'HTTP 403: refused')\n"
        "sys.exit(code)\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)

    def calls():
        return [json.loads(line) for line in log.read_text().splitlines()]

    def answer(**by_key):
        answers.write_text(
            json.dumps({k.replace("_", " "): v for k, v in by_key.items()})
        )

    answer()
    return post.GhCli(cwd=tmp_path, gh=str(script)), calls, answer


def test_gh_reads_the_pr(fake_gh):
    gh, calls, answer = fake_gh
    answer(pr_view=[0, json.dumps({"number": 7, "isCrossRepository": False})])
    assert gh.pull(7)["number"] == 7
    assert calls()[0]["argv"][:3] == ["pr", "view", "7"]
    assert "isCrossRepository" in calls()[0]["argv"][-1]


def test_gh_lists_the_marked_comments_and_posts_and_edits_with_a_json_body(fake_gh):
    gh, calls, answer = fake_gh
    answer(
        **{"api --paginate": [0, '{"id": 5, "url": "u5"}\n{"id": 6, "url": "u6"}\n']}
    )
    assert gh.marked(7) == [{"id": 5, "url": "u5"}, {"id": 6, "url": "u6"}]
    argv = calls()[0]["argv"]
    assert argv[2] == "repos/{owner}/{repo}/issues/7/comments"
    assert json.dumps(post.MARKER) in argv[-1]
    # The body comes too: a failure's line goes under it, keeping it.
    assert "body: .body" in argv[-1]

    answer(**{"api -X": [0, "https://c/1\n"]})
    body = post.MARKER + '\n"quotes" and `ticks`\n'
    assert gh.create(7, body) == "https://c/1"
    assert gh.edit(5, body) == "https://c/1"
    create, edit = calls()[1:]
    assert create["argv"][:4] == [
        "api",
        "-X",
        "POST",
        "repos/{owner}/{repo}/issues/7/comments",
    ]
    assert edit["argv"][:4] == [
        "api",
        "-X",
        "PATCH",
        "repos/{owner}/{repo}/issues/comments/5",
    ]
    assert json.loads(create["stdin"]) == {"body": body} == json.loads(edit["stdin"])


def test_a_gh_that_fails_is_a_post_error(fake_gh, tmp_path):
    gh, _, answer = fake_gh
    answer(**{"api -X": [1, ""]})
    with pytest.raises(post.PostError, match="HTTP 403: refused"):
        gh.edit(5, "x")
    with pytest.raises(post.PostError, match="could not be run"):
        post.GhCli(cwd=tmp_path, gh=str(tmp_path / "no-gh")).pull(7)


def test_a_gh_that_does_not_answer_is_a_post_error(tmp_path, monkeypatch):
    slow = tmp_path / "slow-gh"
    slow.write_text("#!/bin/sh\nsleep 30\n")
    slow.chmod(0o755)
    monkeypatch.setattr(post, "GH_TIMEOUT_S", 0.2)
    with pytest.raises(post.PostError, match="did not answer within 0.2 s"):
        post.GhCli(cwd=tmp_path, gh=str(slow)).pull(7)


def test_the_dev_instance_reads_the_merge_base_and_the_history(tmp_path, monkeypatch):
    dev, seen = base._dev(
        tmp_path,
        monkeypatch,
        {
            ("merge-base", BRANCH): (0, "f" * 40 + "\n"),
            ("merge-base", "--is-ancestor"): (0, ""),
        },
    )
    assert dev.merge_base(BRANCH, "origin/develop") == "f" * 40
    assert seen[-1][3:] == ["merge-base", BRANCH, "origin/develop"]
    assert dev.contains("f" * 40, DEVELOP) is True
    assert seen[-1][3:] == ["merge-base", "--is-ancestor", "f" * 40, DEVELOP]

    dev, _ = base._dev(
        tmp_path,
        monkeypatch,
        {("merge-base", BRANCH): (1, ""), ("merge-base", "--is-ancestor"): (1, "")},
    )
    assert dev.merge_base(BRANCH, "origin/develop") is None
    assert dev.contains("f" * 40, DEVELOP) is False


def test_the_dev_instance_counts_the_commits_between_two(tmp_path, monkeypatch):
    span = f"{'f' * 40}..{DEVELOP}"
    dev, seen = base._dev(tmp_path, monkeypatch, {("rev-list", "--count"): (0, "4\n")})
    assert dev.commits_between("f" * 40, DEVELOP) == 4
    assert seen[-1][3:] == ["rev-list", "--count", span]
    # A failed git is no count, whatever it printed.
    for answer in ((128, "0\n"), (0, "no number\n")):
        dev, _ = base._dev(tmp_path, monkeypatch, {("rev-list", "--count"): answer})
        assert dev.commits_between("f" * 40, DEVELOP) is None


# ------------------------------------------------------- the nightly units


def _unit(name):
    return (SYSTEMD / name).read_text(encoding="utf-8")


def test_the_nightly_baseline_runs_develop_s_head_from_develop_s_tool():
    service = _unit("bench-baseline.service")
    assert "Type=oneshot" in service
    assert "EnvironmentFile=%h/.config/mascope/bench-baseline.env" in service
    run = next(line for line in service.splitlines() if line.startswith("ExecStart="))
    assert "checkout -q --force --detach origin/develop" in run
    assert "uv sync --frozen --all-groups" in run
    assert "tooling/assignment_bench/bench.py run origin/develop --baseline" in run
    # A failed gate still made the baseline; only a run that wrote no card fails.
    assert "SuccessExitStatus=1" in service.splitlines()
    timer = _unit("bench-baseline.timer")
    assert "OnCalendar=" in timer and "Persistent=true" in timer
    assert "WantedBy=timers.target" in timer


def _nightly_script():
    """The unit's shell line, as systemd hands it to bash: ``$$`` is a ``$``."""
    run = next(
        line
        for line in _unit("bench-baseline.service").splitlines()
        if line.startswith("ExecStart=")
    )
    return run.split("-lc '", 1)[1].rsplit("'", 1)[0].replace("$$", "$")


def test_the_nightly_baseline_s_command_is_one_bash_can_read(tmp_path):
    script = _nightly_script()
    assert "$BENCH_CHECKOUT" in script and "$$" not in script
    subprocess.run(["bash", "-n", "-c", script], check=True)


#: A stand-in for git and uv: it notes the command's first two words, and exits
#: ``$CODE`` if they are ``$AT``.
TOOL = """#!/bin/sh
did="$(basename "$0") $1"
echo "$did" >> "$RAN"
if [ "$did" = "$AT" ]; then exit "$CODE"; fi
"""


def _night(tmp_path, at="", code=0, checkout="."):
    """Run the unit's shell line with stand-ins for git and uv.

    The login shell has a ``.bash_logout`` that fails, as Ubuntu's does where
    there is no terminal: bash runs it on ``exit``.

    :param checkout: ``BENCH_CHECKOUT``, or None to leave it unset.
    :return: The line's exit code, and the commands it ran.
    """
    tools, ran = tmp_path / "tools", tmp_path / "ran"
    tools.mkdir()
    for name in ("git", "uv"):
        (tools / name).write_text(TOOL)
        (tools / name).chmod(0o755)
    (tmp_path / ".profile").write_text(f'PATH="{tools}:$PATH"\n')
    (tmp_path / ".bash_logout").write_text("false\n")
    ran.touch()
    env = {"HOME": tmp_path, "PATH": os.environ["PATH"], "RAN": ran}
    env |= {"AT": at, "CODE": str(code)}
    if checkout is not None:
        env["BENCH_CHECKOUT"] = checkout
    done = subprocess.run(
        ["/bin/bash", "-lc", _nightly_script()],
        cwd=tmp_path,
        env=env,
        stdin=subprocess.DEVNULL,
    )
    return done.returncode, ran.read_text().splitlines()


@pytest.mark.parametrize("step", ["git fetch", "git checkout", "uv sync"])
def test_a_night_that_fails_before_its_run_is_not_taken_for_a_card(tmp_path, step):
    code, ran = _night(tmp_path, at=step, code=1)
    assert ran[-1] == step  # and nothing after it
    assert code == 2


@pytest.mark.parametrize("checkout", ["gone", None])
def test_a_night_with_no_checkout_is_not_taken_for_a_card(tmp_path, checkout):
    code, ran = _night(tmp_path, checkout=checkout)
    assert ran == []
    assert code not in (0, 1)


@pytest.mark.parametrize("code", [0, 1, 2, 143])
def test_a_night_ends_as_its_run_does(tmp_path, code):
    ended, ran = _night(tmp_path, at="uv run", code=code)
    assert ran == ["git fetch", "git checkout", "uv sync", "uv run"]
    assert ended == code


def test_the_nightly_baseline_waits_for_its_turn_and_has_a_limit_from_there(
    monkeypatch,
):
    """A limit of the unit's would count the wait behind the runs queued before
    it: eight hours of it ended three of 46 nights with no card."""
    assert "TimeoutStartSec=infinity" in _unit("bench-baseline.service").splitlines()
    # The command's options, as the bench itself reads them.
    asked = []
    monkeypatch.setattr(bench, "_main", lambda args: asked.append(args) or 0)
    assert bench.main(shlex.split(_nightly_script().split("bench.py ", 1)[1])) == 0
    (args,) = asked
    assert (args.command, args.ref) == ("run", "origin/develop")
    assert args.baseline and args.decoys and args.fresh
    assert not args.no_wait
    # The slowest card with the decoy arms by 2027-01-02 took 322 minutes: a
    # shorter limit would end a night that only needed its time.
    assert args.turn_limit_min > 322


def test_the_bench_s_units_are_not_a_deployment_s(monkeypatch):
    from mascope_cli.cmd.prod import units

    assert not {"bench-baseline.service", "bench-baseline.timer"} & set(units.UNITS)
    assert os.path.exists(SYSTEMD / "bench-baseline.timer")


# ------------------------------------------- decoy rows per tier (MAS-1516)


def _tier_card(main, every, *, arms=True):
    """A one-set card whose arm ``x9`` holds the tier counts given, per tier
    of ``DECOY_TIERS``; ``arms=False`` makes it a card without the arms."""
    readings = {"samples": {"value": 2, "n": None}}
    if arms:
        for tier, m, a in zip(cr.metrics.DECOY_TIERS, main, every):
            readings[f"decoy x9 {tier}_main"] = {"value": m, "n": None}
            readings[f"decoy x9 {tier}_all"] = {"value": a, "n": None}
    return {
        "format": cr.CARD_FORMAT,
        "engines": {"a": "mascope", "b": "peaky"},
        "columns": {"A": {"instrument": "orbitrap", "readings": readings}},
        "gate": None,
        "thresholds": None,
        "baseline": None,
    }


def _comment(tmp_path, old, new):
    """The comment ``post.card_body`` makes of a card diffed against ``old``."""
    out = tmp_path / "card"
    out.mkdir()
    diff = cr.diff_cards(old, new)
    (out / "card.json").write_text(json.dumps(new))
    (out / "card.md").write_text(cr.card_markdown(new))
    (out / "diff.json").write_text(json.dumps({**diff, "baseline": {"ref": "develop"}}))
    pr = post.PullRequest(
        7, "https://github.example/pull/7", BRANCH, "topic", "develop"
    )
    return post.card_body({"ref": "topic", "sha": BRANCH}, out, pr, [], cr), diff


def test_the_comment_gives_the_decoy_rows_per_tier_that_changed(tmp_path):
    body, _ = _comment(
        tmp_path, _tier_card((3, 5, 0), (4, 9, 0)), _tier_card((3, 7, 0), (4, 9, 0))
    )
    assert post.DECOY_TIERS_LEAD in body
    assert "| A | x9 | candidate | 5 | 7 | +2 | 9 | 9 | 0 |" in body
    # A tier whose counts did not change is in the whole card, not the top.
    top = body.split("<details>")[0]
    assert "| A | x9 | assigned |" not in top
    assert "| A | x9 | candidate |" in top


def test_the_comment_says_when_no_decoy_count_changed(tmp_path):
    card = _tier_card((3, 5, 0), (4, 9, 0))
    body, _ = _comment(tmp_path, card, json.loads(json.dumps(card)))
    assert post.DECOY_TIERS_SAME in body
    assert post.DECOY_TIERS_LEAD not in body


def test_the_comment_says_a_baseline_from_before_the_counts_reads_no_change(tmp_path):
    old = _tier_card((), (), arms=True)
    old["columns"]["A"]["readings"]["decoy x9 held"] = {"value": 3.0, "n": 10}
    body, _ = _comment(tmp_path, old, _tier_card((3, 7, 0), (4, 9, 0)))
    assert post.DECOY_TIERS_NONE in body


def test_a_card_without_the_arms_says_nothing_of_decoy_rows(tmp_path):
    body, _ = _comment(
        tmp_path, _tier_card((3, 5, 0), (4, 9, 0)), _tier_card((), (), arms=False)
    )
    assert "Decoy rows by tier" not in body


def test_the_bench_diff_gives_every_decoy_row_per_tier(tmp_path):
    _, diff = _comment(
        tmp_path, _tier_card((3, 5, 0), (4, 9, 0)), _tier_card((3, 7, 0), (4, 9, 0))
    )
    text = brun.diff_markdown({**diff, "baseline": {"ref": "develop"}})
    assert cr.DECOY_TIERS_HEAD in text
    assert "| A | x9 | assigned | 3 | 3 | 0 | 4 | 4 | 0 |" in text
    assert "| A | x9 | candidate | 5 | 7 | +2 | 9 | 9 | 0 |" in text
