"""The bench's truth sets (MAS-1632): off the default card, a batch of their
own, and a card section scored by each set's pinned scorer.

Over the run's fake instance and server (``test_assignment_bench_run.py``)
and a stand-in wrapper, a small script that answers as a scorer's wrapper
does. No host, no server, no hand-over file.
"""

import hashlib
import json
import os
import sys
import textwrap

import pytest
import test_assignment_bench_run as base


bench = base.bench
brun = base.brun
mf = bench.bench_manifest
truth = brun.bench_truth


# ---------------------------------------------------------------- manifest


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _truth_set(**extra):
    return {
        "instrument_class": "orbitrap",
        "mode": "Uronium",
        "profile": "UR",
        "seed": {"file": "seed.json"},
        "files": [{"path": "raw/a.raw", "sha256": "a" * 64}],
        **extra,
    }


def _pins(tmp_path):
    folder = tmp_path / "m"
    (folder / "truth" / "run").mkdir(parents=True)
    wrapper = folder / "truth" / "score.py"
    wrapper.write_text("print('wrapper')\n")
    table = folder / "truth" / "table.csv"
    table.write_text("line,mz\n")
    ledger = folder / "truth" / "run" / "merged_ledger.csv"
    ledger.write_text("mz\n")
    scorer = {
        "code": "U40 zero-air",
        "wrapper": {"path": "truth/score.py", "sha256": _sha(wrapper)},
        "files": [{"path": "truth/table.csv", "sha256": _sha(table)}],
        "archived": {"path": "truth/run/merged_ledger.csv", "sha256": _sha(ledger)},
    }
    return folder, scorer


def _manifest(folder, sets):
    path = folder / "manifest.json"
    path.write_text(json.dumps({"schema": mf.SCHEMA, "name": "t", "sets": sets}))
    return path


def test_a_truth_set_is_named_only_with_a_batch_of_its_own_and_a_scorer(tmp_path):
    folder, scorer = _pins(tmp_path)
    path = _manifest(
        folder,
        {"Ua": _truth_set(named_only=True, own_batch=True, scorer=scorer)},
    )
    m = mf.load(path)
    s = m.sets["Ua"]
    assert s.named_only and s.own_batch
    assert s.scorer.code == "U40 zero-air"
    assert s.scorer.wrapper == mf.Pinned("truth/score.py", scorer["wrapper"]["sha256"])
    read = mf.read_scorers(m)["Ua"]
    assert read["code"] == "U40 zero-air"
    assert read["wrapper"] == str((folder / "truth" / "score.py").resolve())
    assert read["archived"] == str((folder / "truth" / "run").resolve())
    # The wrapper, the table and the archived ledger, each by its hash.
    assert len(read["files"]) == 3
    # The scorer's pins are in the digest: a table that moves is a new manifest.
    other = json.loads(path.read_text())
    other["sets"]["Ua"]["scorer"]["files"][0]["sha256"] = "b" * 64
    assert mf.parse(other).digest != m.digest


@pytest.mark.parametrize(
    "extra, message",
    [
        ({"own_batch": True}, "named_only and own_batch"),
        ({"named_only": True}, "named_only and own_batch"),
        ({"named_only": "yes", "scorer": None}, "true or false"),
    ],
)
def test_a_scorer_needs_both_flags(tmp_path, extra, message):
    _, scorer = _pins(tmp_path)
    with pytest.raises(mf.ManifestError, match=message):
        mf.parse(
            {
                "schema": mf.SCHEMA,
                "name": "t",
                "sets": {"Ua": _truth_set(**{"scorer": scorer, **extra})},
            }
        )


def test_a_scorer_file_that_moved_stops_init_before_anything(tmp_path):
    folder, scorer = _pins(tmp_path)
    path = _manifest(
        folder, {"Ua": _truth_set(named_only=True, own_batch=True, scorer=scorer)}
    )
    (folder / "truth" / "table.csv").write_text("line,mz\n1,100\n")
    with pytest.raises(mf.ManifestError, match="hashes to something other"):
        mf.read_scorers(mf.load(path))
    (folder / "truth" / "table.csv").unlink()
    with pytest.raises(mf.ManifestError, match="truth/table.csv is not in"):
        mf.read_scorers(mf.load(path))


# --------------------------------------------------------- the sets a run reads


def _state_with_truth():
    state = base._state()
    state["sets"]["Ua"] = {
        "mode": "Uronium",
        "instrument_class": "orbitrap",
        "profile": "UR",
        "reference_window_ppm": None,
        "named_only": True,
        "own_batch": True,
        "scorer": {"code": "U40 zero-air", "wrapper": "w.py", "files": {}},
        "samples": {"k4": base._record("d4.raw", ["S4"])},
    }
    return state


def test_the_default_card_leaves_the_truth_sets_out():
    state = _state_with_truth()
    assert brun.choose_sets(state, None) == ["Db", "Et"]
    assert brun.choose_sets(state, ["Ua"]) == ["Ua"]
    # The weekly card names them by one word, whatever their letters.
    assert brun.choose_sets(state, ["truth"]) == ["Ua"]
    with pytest.raises(brun.RunError, match="no truth set"):
        brun.choose_sets(base._state(), ["truth"])


def test_a_baseline_reads_the_default_sets_and_no_truth_set():
    sets = _state_with_truth()["sets"]
    assert brun.not_whole(["Db", "Et"], sets, []) is None
    assert brun.not_whole(["Db", "Et", "Ua"], sets, []) is not None
    assert brun.not_whole(["Db"], sets, []) is not None


# ----------------------------------------------------------- the in-app ledger


def _anchor(bp, mz, formula, mech="m-h", tier="assigned", level="4a", **extra):
    return {
        "batch_peak_id": bp,
        "batch_mz": mz,
        "consensus_formula": formula,
        "consensus_role": None,
        "consensus_ionization_mechanism_id": mech,
        "consensus_tier": tier,
        "n_present": 3,
        "isotopologue_of": None,
        "batch_level": level,
        **extra,
    }


def test_the_in_app_ledger_is_one_row_per_batch_peak_that_reads_a_formula():
    anchors = [
        _anchor("b1", 100.0, "C2H4O2"),
        _anchor("b2", 200.0, "C5H8O4", mech="urea", tier="candidate", level="5a"),
        # The same reading on a second batch peak (MAS-1732): a row of its own.
        _anchor("b3", 100.00001, "C2H4O2"),
        # A reagent, an isotopologue, an unassigned peak and no formula: no row.
        _anchor("b4", 150.0, "HNO3", consensus_role="reagent"),
        _anchor("b5", 101.0, "C2H4O2", isotopologue_of="b1"),
        _anchor("b6", 160.0, "C3H6O3", tier="unassigned"),
        _anchor("b7", 170.0, None),
    ]
    notation = {"m-h": "[M-H]-", "urea": "[M+CH4N2O+H]+"}
    # The reference's own spelling of the urea adduct, as its scorer parses it.
    spelled = truth.spellings([{"adduct": "[M+(CH4N2O)H]+"}, {"adduct": "[M-H]-"}])
    rows, facts = truth.inapp_rows(anchors, notation, spelled)
    assert [(r["mz"], r["neutral_formula"], r["adduct"], r["tier"]) for r in rows] == [
        (100.0, "C2H4O2", "[M-H]-", "Assigned"),
        (100.00001, "C2H4O2", "[M-H]-", "Assigned"),
        (200.0, "C5H8O4", "[M+(CH4N2O)H]+", "Candidate"),
    ]
    # Its own level beside a blank peaky level: its scale is Mascope's.
    assert [r["level_own"] for r in rows] == ["4a", "4a", "5a"]
    assert {r["evidence_level"] for r in rows} == {""}
    assert facts == {"batch_peaks": 7, "rows": 3, "shared_readings": 1, "on_shared": 2}


def test_a_reference_ledger_with_a_field_past_csv_s_default_limit_reads(tmp_path):
    # A field TOF run of the hand-over carries an evidence text of more than
    # 128 KiB, csv's default limit, which the module keeps per process.
    import csv

    long = "x" * (200 * 1024)
    (tmp_path / "merged_ledger.csv").write_text(
        "mz,neutral_formula,adduct,tier,evidence_level,evidence\n"
        f'100.5,C2H4O2,[M-H]-,Assigned,4b,"{long}"\n',
        encoding="utf-8",
    )
    before = csv.field_size_limit(128 * 1024)
    try:
        rows = truth.reference_rows(tmp_path)
    finally:
        csv.field_size_limit(max(before, csv.field_size_limit()))
    assert [(r["mz"], r["level_own"]) for r in rows] == [("100.5", "4b")]


@pytest.mark.parametrize(
    "code, klass, four",
    [
        ("4b", 4, True),
        ("4c", 4, True),
        ("3c", 3, True),
        ("1", 1, True),
        ("2a", 2, True),
        ("5a", 5, False),
        ("", None, False),
        ("NA", None, False),
        ("reagent", None, False),
    ],
)
def test_level_4_or_above_is_class_4_or_less_on_either_scale(code, klass, four):
    assert truth.level_class(code) == klass
    assert truth.at_level_4(code) is four


def test_the_in_app_engine_s_units_above_truth_read_a_dash():
    answer = {"above_truth": 7, "level4": {"precision": 0.5, "precision_n": 10}}
    assert truth.cell({"answer": answer}, "above_truth", inapp=True) == "-"
    assert truth.cell({"answer": answer}, "above_truth") == "7"
    assert truth.cell({"answer": answer}, "level4.precision") == "0.5000 (10)"
    assert truth.cell({"answer": answer}, "level4.recall") == "-"
    assert truth.cell({"error": "boom"}, "level4.precision") == "not read"
    assert truth.cell(None, "files") == "-"


# ---------------------------------------------------------------- a truth run

WRAPPER = textwrap.dedent(
    """
    import argparse, csv, json, sys
    ap = argparse.ArgumentParser()
    for name in ("--code", "--run", "--out", "--peaks"):
        ap.add_argument(name)
    a = ap.parse_args()
    rows = list(csv.DictReader(open(a.run + "/merged_ledger.csv")))
    four = [r for r in rows if r["level_own"][:1].isdigit() and int(r["level_own"][0]) <= 4]
    top = [r for r in rows if r["tier"] == "Assigned"]
    answer = {
        "scorer": "stand-in 1.0",
        "tier": {"precision": len(top) / max(len(rows), 1), "precision_n": len(rows)},
        "level4": {"precision": len(four) / max(len(rows), 1), "precision_n": len(rows)},
        "above_truth": 2,
    }
    if a.peaks:
        n = sum(1 for _ in open(a.peaks)) - 1
        answer["ceiling"] = {"lines": 10, "with_peak": n}
    json.dump(answer, open(a.out, "w"))
    """
)


@pytest.fixture
def rig(tmp_path):
    r = base.Rig(tmp_path)
    folder = tmp_path / "truth"
    folder.mkdir()
    wrapper = folder / "score.py"
    wrapper.write_text(WRAPPER)
    archived = folder / "archived"
    archived.mkdir()
    (archived / "merged_ledger.csv").write_text(
        "mz,neutral_formula,adduct,tier,evidence_level\n"
        "100.0,C2H4O2,[M-H]-,Assigned,4b\n"
        "200.0,C5H8O4,[M-H]-,Candidate,5a\n"
    )
    (archived / "batch_summary.json").write_text(
        json.dumps({"n_files": 26, "selection": {"n_samples": 197}})
    )
    state = _state_with_truth()
    state["sets"]["Ua"]["scorer"] = {
        "code": "U40 zero-air",
        "wrapper": str(wrapper),
        "files": {str(wrapper): _sha(wrapper)},
        "archived": str(archived),
    }
    bench.save_state(r.home, state)
    # The reference's tool environment, whose Python runs the wrapper.
    tools = r.home.root / "reference" / "tools" / "mascope-peaky" / "bin"
    tools.mkdir(parents=True)
    os.symlink(sys.executable, tools / "python")
    (r.home.root / "reference" / "installed.json").write_text(
        json.dumps({"pin": "v1.0.0", "dist": "mascope-peaky"})
    )
    # S4 sits alone in the set's own batch.
    r.instance.batches["S4"] = "B9"
    r.instance.mechanisms = lambda: {"m-h": "[M-H]-"}
    r.server.batch_anchors = lambda batch: [
        _anchor("b1", 100.0, "C2H4O2", level="4b"),
        _anchor("b2", 300.0, "C9H14O4", tier="candidate", level="5a"),
    ]
    r.server.peak_mzs = lambda sample: [100.0, 300.0, 400.0]
    return r


def test_a_truth_run_passes_the_set_s_batch_and_scores_three_columns(rig):
    assert rig.run("topic", sets=["Ua"]) == 0

    # One engine run a sample, then one pass on its own batch, folding it:
    # no run after the pass, no decoy arm, no per-sample comparison.
    assert [s for s, _, _ in rig.server.assigned] == ["S4"]
    assert [(b, fold) for b, fold, _ in rig.server.passes] == [("B9", "always")]
    assert rig.compare.calls == []
    # The pass wrote decisions: the database goes back after the run.
    assert "snapshot" in rig.instance.calls

    out = rig.card_dir()
    readings = json.loads((out / "truth.json").read_text())["sets"]["Ua"]
    assert readings["scorer"] == "stand-in 1.0"
    inapp = readings["inapp"]
    assert inapp["ledger"] == {
        "batch_peaks": 2,
        "rows": 2,
        "shared_readings": 0,
        "on_shared": 0,
    }
    assert inapp["files"] == {"assigned": 1, "of": 1}
    assert inapp["ceiling"] == {"lines": 10, "with_peak": 3}
    assert inapp["answer"]["level4"]["precision"] == 0.5
    # No batch reference at the pin: the live column says why.
    assert "no live reference" in readings["reference"]["why"]
    archived = readings["archived"]
    assert archived["files"] == {"assigned": 26, "of": 197}
    assert archived["answer"]["tier"]["precision"] == 0.5

    card = (out / "card.md").read_text()
    assert "## Truth sets" in card and "**Set Ua**" in card
    # The scorer's code and the set's files stay in the run log.
    assert "U40" not in card and "d4.raw" not in card
    summary = json.loads((out / "run.json").read_text())
    assert summary["card"]["verdict"] == "written"
    assert summary["sets"]["Ua"]["truth"]["on_card"] is True
    one = summary["sets"]["Ua"]["truth"]["passes"][0]
    assert one["status"] == "completed"
    # What the pass cost, stage by stage, as the batch arm keeps it.
    assert one["stages"] == brun.stage_minutes({"stages": rig.server.pass_stages})
    assert any(s["minutes"] is not None for s in one["stages"].values())


def test_a_scorer_whose_file_moved_is_not_read(rig):
    wrapper = rig.home.root.parent / "truth" / "score.py"
    wrapper.write_text(WRAPPER + "\n# changed\n")
    assert rig.run("topic", sets=["Ua"]) == 0
    readings = json.loads((rig.card_dir() / "truth.json").read_text())["sets"]["Ua"]
    assert readings["error"].endswith("changed since `init` (run.log names them)")
    assert "not read" not in readings  # the whole set says why, once


def _rewrap(rig, text):
    """Give Ua's scorer another wrapper, pinned again as `init` would."""
    wrapper = rig.home.root.parent / "truth" / "score.py"
    wrapper.write_text(text)
    state = bench.load_state(rig.home, "bench")
    state["sets"]["Ua"]["scorer"]["files"] = {str(wrapper): _sha(wrapper)}
    bench.save_state(rig.home, state)


def _label(rig, label):
    state = bench.load_state(rig.home, "bench")
    state["sets"]["Ua"]["label"] = label
    bench.save_state(rig.home, state)


def test_a_failed_scorer_s_own_words_stay_in_the_run_log(rig):
    _rewrap(rig, "import sys\nsys.exit('cannot open /private/where/it/lies.csv')\n")
    assert rig.run("topic", sets=["Ua"]) == 0
    out = rig.card_dir()
    inapp = json.loads((out / "truth.json").read_text())["sets"]["Ua"]["inapp"]
    assert inapp["error"] == "the scorer exited 1 (run.log has its last line)"
    # The card is posted: a path the private scorer printed stays on the box.
    for name in ("card.md", "truth.md", "truth.json"):
        assert "/private/where" not in (out / name).read_text()
    assert "/private/where/it/lies.csv" in (out / "run.log").read_text()


def test_a_moved_scorer_file_is_named_in_the_run_log_alone(rig):
    wrapper = rig.home.root.parent / "truth" / "score.py"
    wrapper.write_text(WRAPPER + "\n# changed\n")
    assert rig.run("topic", sets=["Ua"]) == 0
    out = rig.card_dir()
    assert "score.py" not in (out / "card.md").read_text()
    assert "not scored: score.py" in (out / "run.log").read_text()


def test_a_label_word_the_section_s_own_text_holds_does_not_refuse_the_card(rig):
    # The notes say the scorers are the hand-over's; a label says so too.
    _label(rig, "hand-over lab truth set, uronium, campaign pool")
    assert rig.run("topic", sets=["Ua"]) == 0
    out = rig.card_dir()
    assert json.loads((out / "run.json").read_text())["card"]["verdict"] == "written"
    assert "hand-over's" in (out / "card.md").read_text()


def test_a_label_word_in_the_scorer_s_name_refuses_the_card(rig):
    # The scorer's name is the wrapper's to give, not the bench's wording.
    _rewrap(rig, WRAPPER.replace("stand-in 1.0", "stand-in (chamber)"))
    _label(rig, "hand-over chamber set, day 4")
    rig.run("topic", sets=["Ua"])
    summary = json.loads((rig.card_dir() / "run.json").read_text())
    assert summary["card"]["verdict"] == "refused"
    assert not (rig.card_dir() / "card.md").exists()


def test_beside_a_default_set_the_section_s_own_words_pass_the_scrub_too(rig):
    _label(rig, "hand-over lab truth set, uronium, campaign pool")
    assert rig.run("topic", sets=["Db", "Ua"]) == 0
    card = (rig.card_dir() / "card.md").read_text()
    assert "## Truth sets" in card and "hand-over's" in card


def test_a_scorer_answer_that_is_not_json_is_said_so(rig):
    _rewrap(
        rig,
        "import argparse\nap = argparse.ArgumentParser()\n"
        "for n in ('--code', '--run', '--out', '--peaks'):\n    ap.add_argument(n)\n"
        "open(ap.parse_args().out, 'w').write('not json')\n",
    )
    assert rig.run("topic", sets=["Ua"]) == 0
    out = rig.card_dir()
    inapp = json.loads((out / "truth.json").read_text())["sets"]["Ua"]["inapp"]
    assert inapp["error"] == "the scorer's answer is not JSON (run.log says why)"
    assert "Expecting value" in (out / "run.log").read_text()


def test_a_pass_that_left_a_stage_stale_is_read_and_the_card_says_so(rig):
    rig.server.status = {
        "state": "behind",
        "stale_stages": ["known_species"],
        "stages": [
            {"stage": "known_species", "state": "stale", "stale_reason": "consensus"},
            {"stage": "search", "state": "current", "stale_reason": None},
        ],
        "behind": [{"reason": "stages_stale", "count": 1}],
    }
    assert rig.run("topic", sets=["Ua"]) == 0
    out = rig.card_dir()
    inapp = json.loads((out / "truth.json").read_text())["sets"]["Ua"]["inapp"]
    # The ledger the pass left is read, and the column says where it stood.
    assert inapp["answer"]["level4"]["precision"] == 0.5
    assert inapp["note"] == (
        "read as the pass left it: the pass left known_species stale (consensus)"
    )
    assert "- in-app: read as the pass left it" in (out / "card.md").read_text()
    summary = json.loads((out / "run.json").read_text())["sets"]["Ua"]["truth"]
    assert summary["on_card"] is True
    assert summary["behind"] == "the pass left known_species stale (consensus)"
    # Why, in full, in the run log.
    log = (out / "run.log").read_text()
    assert "behind its pass" in log and '"stages_stale"' in log
    # The console line names the stage and its mark.
    assert "stale: known_species (consensus)" in log


def test_a_pass_behind_for_another_reason_says_the_state(rig):
    rig.server.status = {"state": "behind", "stale_stages": []}
    assert rig.run("topic", sets=["Ua"]) == 0
    inapp = json.loads((rig.card_dir() / "truth.json").read_text())["sets"]["Ua"][
        "inapp"
    ]
    assert inapp["note"].endswith("the batch's state after the pass is behind")


def test_a_truth_set_has_a_budget_and_a_pass_limit_of_its_own(rig):
    runner = rig.runner(budget_s=None)
    assert runner.budget() == brun.BUDGET_MIN * 60
    assert runner.budget(truth=True) == brun.TRUTH_BUDGET_MIN * 60
    assert runner.pass_limit() == brun.PASS_LIMIT_MIN * 60
    assert runner.pass_limit(truth=True) == brun.TRUTH_PASS_LIMIT_MIN * 60
    # One named on the command line is every set's.
    named = rig.runner(budget_s=60.0, pass_limit_s=30.0)
    assert named.budget(truth=True) == named.budget() == 60.0
    assert named.pass_limit(truth=True) == named.pass_limit() == 30.0


def test_a_truth_pass_past_the_default_limits_is_waited_for(rig):
    # Ends after the default set budget and pass limit, inside the truth ones.
    ends_s = (brun.BUDGET_MIN + 5) * 60
    launch = rig.server.assign_batch

    def slow(batch, fold):
        # The pass alone: a sample's run keeps its own limit.
        rig.server.polls = int(ends_s / 60) + 2
        return launch(batch, fold)

    rig.server.assign_batch = slow
    runner = rig.runner(budget_s=None, poll_s=60.0)
    assert runner.run("topic", sets=["Ua"]) == 0
    assert rig.clock() > ends_s > brun.PASS_LIMIT_MIN * 60
    readings = json.loads((rig.card_dir() / "truth.json").read_text())["sets"]["Ua"]
    assert "answer" in readings["inapp"]


def test_a_truth_pass_the_server_never_ends_is_stalled_at_the_truth_limit(rig):
    rig.server.pass_end = None
    runner = rig.runner(budget_s=None, poll_s=60.0)
    assert runner.run("topic", sets=["Ua"]) == 1
    summary = json.loads((rig.card_dir() / "run.json").read_text())
    truth = summary["sets"]["Ua"]["truth"]
    assert truth["on_card"] is False and truth["off"] == "stalled"
    assert truth["passes"][0]["minutes"] >= brun.TRUTH_PASS_LIMIT_MIN
    log = (rig.card_dir() / "run.log").read_text()
    assert f"past the {brun.TRUTH_PASS_LIMIT_MIN:g} min limit" in log
    assert f"within {brun.TRUTH_BUDGET_MIN:.0f} min" in log


def test_a_truth_set_beside_a_default_set_adds_its_section_to_the_card(rig):
    assert rig.run("topic", sets=["Db", "Ua"]) == 0
    call = rig.compare.calls[-1]
    # The per-sample comparison reads the default set alone.
    assert sorted(call["manifest"]["sets"]) == ["Db"]
    card = (rig.card_dir() / "card.md").read_text()
    assert "## Truth sets" in card


def test_a_truth_run_of_develop_s_head_still_puts_the_database_back(rig):
    assert rig.run("origin/develop", sets=["Ua"]) == 0
    calls = rig.instance.calls
    # Develop's head takes no restore point for a migration; the pass's
    # decisions take one all the same.
    assert "migrate" not in calls
    assert calls.index("snapshot") < calls.index(("start", True))
    assert ("restore", "bench_0.dump") in calls


def test_a_truth_set_runs_no_decoy_arm(rig):
    assert rig.run("topic", sets=["Db", "Ua"], decoys=True) in (0, 1)
    assigned = [(s, c) for s, _, c in rig.server.assigned]
    assert [c for s, c in assigned if s == "S4"] == [None]
    # The default set beside it still runs its arms.
    assert len([c for s, c in assigned if s == "S1"]) > 1


def test_a_per_sample_reference_leaves_the_truth_sets_to_the_batch_mode():
    state = _state_with_truth()
    reference = {"pin": "v1.0.0", "runs": {}, "unrunnable": {}}
    import reference as bench_reference

    for record in state["sets"]["Db"]["samples"].values():
        record["problems"] = []
    todo = bench_reference.plan(state, reference, {"BR": True, "UR": True})
    assert todo.truth == ["Ua"]
    assert {j.set_name for j in todo.jobs} == {"Db", "Et"}
    assert "Ua" not in todo.unrunnable


# ------------------------------------------------------ init: a batch of its own


def test_init_gives_a_set_one_batch_of_its_own_and_reads_its_samples(tmp_path):
    import test_assignment_bench as ib

    instance = ib.FakeInstance(tmp_path)
    api = ib.FakeApi(instance)
    home = bench.Home(tmp_path / "home")
    b = bench.Bench(
        home=home,
        instance=instance,
        connect=lambda base: api,
        bundle_dir=ib._bundle(tmp_path),
        poll_s=0,
        upload_pause_s=0,
        sleep=lambda s: None,
    )
    names = ["T9_neg_Br_x.h5", "T9_neg_Br_y.h5"]
    path = ib._folder(
        tmp_path,
        names,
        lambda f: {
            "Nc": ib._set(
                "Bromide",
                [f[n] for n in names],
                seed={"file": "seed.json"},
                instrument_class="tof",
                own_batch=True,
            )
        },
    )
    # The instance's side: each sample's fields, its workspace and its batch.
    items = {}
    batches = {}

    def sample_items(ids):
        return [dict(items[i]) for i in ids if i in items]

    instance.sample_items = sample_items
    instance.sample_batches = lambda: dict(batches)
    instance.sample_workspaces = lambda: {"S1": "W1", "S2": "W1"}
    made = []
    post = api.post

    def answer(path, payload):
        if path == "/api/workspaces/W1/datasets":
            made.append(("dataset", payload))
            return {"dataset_id": "D9"}
        if path == "/api/sample/batches":
            made.append(("batch", payload))
            return {"sample_batch_id": "B9"}
        if path == "/api/sample/batches/B9/import":
            made.append(("import", payload))
            for n, item in enumerate(payload["sample_items"], 1):
                new = f"I{n}"
                items[new] = {**item, "sample_item_id": new}
                batches[new] = "B9"
                row = next(
                    r
                    for r in instance.rows.values()
                    if r["sample_file_id"] == item["sample_file_id"]
                )
                row["items"].append(
                    {"sample_item_id": new, "mode": "Bromide", "batch": "B9"}
                )
            return {}
        return post(path, payload)

    api.post = answer
    ingest = instance.ingest

    def ingest_and_list(file):
        ingest(file)
        for row in instance.rows.values():
            for item in row["items"]:
                sid = item["sample_item_id"]
                items.setdefault(
                    sid,
                    {
                        "sample_item_id": sid,
                        "sample_file_id": row["sample_file_id"],
                        "sample_item_name": row["filename"],
                        "sample_item_type": "SAMPLE",
                        "sample_item_attributes": {},
                        "filter_id": None,
                        "tic": 1.0,
                        "polarity": "-",
                        "ionization_mode_id": "mode-b",
                        "t0": 0.0,
                        "t1": 60.0,
                    },
                )
                batches.setdefault(sid, "acq")

    instance.ingest = ingest_and_list

    assert b.init(path) == 0

    kinds = [k for k, _ in made]
    assert kinds == ["dataset", "batch", "import"]
    assert made[0][1]["dataset_type"] == "ANALYSIS"
    assert made[1][1]["sample_batch_type"] == "ANALYSIS"
    assert made[1][1]["dataset_id"] == "D9"
    imported = made[2][1]["sample_items"]
    # Every sample of the set, copied as the database holds it, into the batch.
    assert sorted(i["sample_file_id"] for i in imported) == ["F1", "F2"]
    assert {i["sample_batch_id"] for i in imported} == {"B9"}
    assert all("sample_item_id" not in i for i in imported)
    assert {(i["t0"], i["t1"]) for i in imported} == {(0.0, 60.0)}

    state = json.loads(home.state.read_text())
    held = state["sets"]["Nc"]
    assert held["own_batch"] is True and held["own_batch_id"] == "B9"
    records = list(held["samples"].values())
    # The set reads the samples of its own batch, each naming where it came from.
    assert sorted(i["sample_item_id"] for r in records for i in r["items"]) == [
        "I1",
        "I2",
    ]
    assert sorted(i["from"] for r in records for i in r["items"]) == ["S1", "S2"]
    assert sorted(
        i["sample_item_id"] for r in records for i in r["acquisition_items"]
    ) == ["S1", "S2"]
    # A second init imports nothing again.
    made.clear()
    assert b.init(path) == 0 and made == []


def test_a_batch_reference_of_the_set_is_its_live_column(rig):
    state = rig.state()
    state["reference"].update(
        {
            "mode": "batch",
            "sets": {"Ua": {"batches": {"B9": {"run": "run-1"}}}},
        }
    )
    state["reference"]["runs"]["Ua"] = {"S4": {"run_id": "P-S4", "status": "completed"}}
    bench.save_state(rig.home, state)
    live = (
        rig.home.root
        / "reference"
        / "runs"
        / "v1.0.0"
        / "batch"
        / "Ua"
        / "B9"
        / "run-1"
    )
    live.mkdir(parents=True)
    (live / "merged_ledger.csv").write_text(
        "mz,neutral_formula,adduct,tier,evidence_level\n"
        "100.0,C2H4O2,[M-H]-,Assigned,4c\n"
    )
    (live / "batch_summary.json").write_text(json.dumps({"n_files": 1}))
    # The reference's own samples: the batch read the set's one sample.
    assert rig.run("topic", sets=["Ua"]) in (0, 1)
    readings = json.loads((rig.card_dir() / "truth.json").read_text())["sets"]["Ua"]
    column = readings["reference"]
    assert column["files"] == {"assigned": 1, "of": 1}
    assert column["answer"]["tier"]["precision"] == 1.0
    assert column["answer"]["level4"]["precision"] == 1.0
    # What the wrapper read: the reference's level as its own.
    written = (
        rig.card_dir() / "work" / "truth" / "Ua" / "reference" / "merged_ledger.csv"
    )
    assert "4c,4c" in written.read_text()
