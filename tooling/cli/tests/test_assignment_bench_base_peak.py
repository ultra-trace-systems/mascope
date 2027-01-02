"""``bench base-peak`` (``tooling/assignment_bench/base_peak.py``), on made-up
peaks.

No host, no server.
"""

import importlib.util
import io
import json
import re
import sys
from pathlib import Path

import numpy as np
import pytest


ROOT = Path(__file__).resolve().parents[3] / "tooling" / "assignment_bench"


def _load():
    spec = importlib.util.spec_from_file_location("assignment_bench", ROOT / "bench.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


bench = _load()
# The script's own folder is on the path once it is loaded.
import base_peak  # noqa: E402


START = "2026-12-31T01:30:03+02:00"
END = "2026-12-31T04:18:18+02:00"

CO3, HCOO, BR2, NH4 = "[M+CO3]-", "[M+HCOO]-", "[M+Br2]-", "[M+NH4]+"
NEGATIVE = ("[M+Br]-", "[M-H]-", CO3, HCOO, BR2)

#: The library's masses these tests use.
MZ = {
    c.label: c.mz
    for p in ("BR", "NO3", "UR", "EASYIC_POS")
    for c in base_peak.reagent_library(p)
}
FORMIC_DIMER = 91.00368


def _peak(mz, height, role="unassigned", tier="unassigned", **said) -> dict:
    return {"mz": mz, "height": height, "role": role, "tier": tier, **said}


def _row(mz, height, channel, tier="candidate") -> dict:
    return _peak(mz, height, "M0", tier, channel=channel)


def _file(peaks, profile="BR", mode=("[M+Br]-",), known=NEGATIVE, reach=3.0):
    peaks = sorted(peaks, key=lambda p: p["mz"])

    def column(name):
        return [p.get(name) for p in peaks]

    return base_peak.Spectrum(
        mz=np.array(column("mz")),
        height=np.array(column("height"), dtype=float),
        profile=profile,
        reach_ppm=reach,
        mode=tuple(base_peak.mechanism_key(n) for n in mode),
        known=frozenset(base_peak.mechanism_key(n) for n in known),
        recorded={},
        role=column("role"),
        tier=column("tier"),
        channel=[c and base_peak.mechanism_key(c) for c in column("channel")],
        ion=column("ion"),
        claim=column("claim"),
        line=column("line"),
    )


def _bromide(**heights) -> base_peak.Spectrum:
    """A full bromide scan: Br- at 1e6, and nothing above it over 1e5."""
    at = {
        "co3": MZ["[CO3]-"],
        "br": MZ["[Br]-"],
        "bro": MZ["[BrO]-"],
        "formate": FORMIC_DIMER,
        "br2": MZ["[Br2]-"],
        "top": 300.1,
    }
    heights = {"co3": 1e3, "br": 1e6, "top": 1e5, **heights}
    return _file([_peak(at[name], h) for name, h in heights.items()])


# ------------------------------------------------------------- the readings


def test_the_library_ions_are_where_the_tests_put_them():
    probes = {
        p.label: p.mz for c in base_peak.secondary_channels("BR") for p in c.probes
    }
    assert probes["[HCOO+HCOOH]-"] == pytest.approx(FORMIC_DIMER, abs=1e-4)
    assert [a.label for a in base_peak.anchors("BR")] == ["[Br]-", "[Br2]-"]


def test_a_scan_is_read_off_its_peaks():
    file = _file([_peak(100.0, 1.0), _peak(200.0, 3.0)])
    assert file.base == 3.0
    for mz, above, below in (
        (99.0, True, False),
        (100.0, False, False),
        (99.9995, False, False),  # within the channels' own tolerance
        (150.0, False, False),
        (200.0005, False, False),
        (201.0, False, True),
    ):
        assert (file.starts_above(mz), file.ends_below(mz)) == (above, below), mz
        assert file.holds(mz) is not (above or below)
    faint = _file([_peak(100.0 + i, float(i + 1)) for i in range(101)])
    assert faint.faintest == 6.0


def test_a_limit_is_a_share_of_what_the_scan_holds():
    file = _bromide(br2=50.0, bro=60.0)
    whole = base_peak.read(file)
    assert not whole.channels[BR2].present and whole.channels[CO3].present
    assert set(whole.ions.values()) == {"[Br]-", "[CO3]-"}
    # 50 and 60 are 0.005 % of Br-, and 0.05 % of the brightest above it.
    cut = base_peak.read(file, 81.5)
    assert cut.channels[BR2].present and not cut.channels[CO3].present
    assert cut.ions == {2: "[BrO]-", 3: "[Br2]-"}
    held = base_peak.read(file, 81.5, full_height=True)
    assert not held.channels[BR2].present and held.ions == {}
    assert base_peak.read(file, 400.0).claimed == set()


def test_a_cut_counts_what_the_lower_limit_lets_through():
    weak = _bromide(br2=50.0, bro=60.0)
    strong = _bromide(br2=5e3, bro=60.0)
    above_br, above_br2 = base_peak.cuts([weak, strong])
    assert (above_br.anchor, above_br.files) == ("[Br]-", 2)
    assert above_br.taller == [10.0, 10.0]
    assert vars(above_br.channels[BR2]) == {
        "full": 1,
        "cut": 2,
        "lower": 1,
        # The weak one's 50, over the 5th percentile of its five heights, 52.
        "over": [pytest.approx(50 / 52)],
        "unseen": 0,
        "wrong": 0,
        "other": 0,
        "closed": 0,
    }
    assert vars(above_br.channels[CO3])["closed"] == 2
    # BrO- in both, Br2- in the weak one; the strong one had its Br2- before.
    assert dict(above_br.labels) == {"[BrO]-": 2, "[Br2]-": 1}
    assert (above_br.full, above_br.new, above_br.new_lower) == (1, 3, 3)
    assert (above_br.lost, above_br.new_rungs, above_br.new_anchors) == (0, 0, 0)
    # The weak one's Br2- is no anchor at 0.05 %; the strong one's is.
    assert above_br.unanchored == 1
    assert (above_br2.anchor, above_br2.new, above_br2.unanchored) == ("[Br2]-", 0, 2)


def test_a_cut_counts_the_isotope_lines_it_claims():
    def file(bro):
        line = _peak(MZ["[BrO]-"] + 1.99795, 0.97 * bro)
        peaks = [_peak(MZ["[Br]-"], 1e6), _peak(MZ["[BrO]-"], bro), line]
        return _file([*peaks, _peak(300.1, 1e5)])

    # BrO- at 0.006 % of Br-: the cut claims it and its 81Br line. At 1 % the
    # whole scan has both.
    weak = base_peak.cuts([file(60.0)])[0]
    assert (weak.new, weak.new_lines) == (1, 1)
    strong = base_peak.cuts([file(1e4)])[0]
    assert (strong.full, strong.new, strong.new_lines) == (1, 0, 0)


def test_a_ladder_is_read_with_the_channels_the_run_searches():
    # Ethanol less a hydride and its dimer, a ladder of hydride loss alone. The
    # fluoranthene ion opens that channel where the deployment can express it.
    loss = "[M-H]+"
    ladder = [_peak(45.03349, 1e5), _peak(91.07536, 1e4)]
    for top, mode, known, rungs in (
        (MZ["[C16H10]+"], (), (loss,), {1: "[(C2H6O)2-H]+"}),
        (MZ["[C16H10]+"], (), (), {}),
        # Not found, and declared by the mode or not.
        (250.1, (loss,), (loss,), {1: "[(C2H6O)2-H]+"}),
        (250.1, (), (loss,), {}),
    ):
        said = _file([*ladder, _peak(top, 1e6)], "EASYIC_POS", mode, known)
        opened = base_peak.read(said)
        assert opened.channels[loss].present is (top != 250.1)
        assert opened.rungs == rungs, (top, mode, known)


def test_a_limit_off_the_noise_opens_and_shuts():
    # 20 peaks at 1 or 10 set the faint peaks. The probe that opens is 12 times
    # them, and the one that shuts 8 times.
    def file(br2, faint, top=1e6):
        floor = [_peak(200.0 + i, faint) for i in range(20)]
        at = [_peak(MZ["[Br]-"], top), _peak(MZ["[Br2]-"], br2)]
        return _file([*floor, *at])

    opened, shut = file(12.0, 1.0), file(80.0, 10.0, top=1e5)
    both, neither = file(5e3, 10.0), file(50.0, 10.0)
    blind = _file([_peak(200.0, 1.0), _peak(300.0, 1.0)])
    spectra = [opened, shut, both, both, neither, blind]
    assert vars(base_peak.faint_limit(spectra, BR2)) == {
        "files": 5,
        "now": 3,
        "then": 3,
        "opened": 1,
        "shut": 1,
    }


def test_faint_peaks_of_no_height_are_no_measure():
    file = _file([_peak(100.0 + i, 0.0) for i in range(20)] + [_peak(300.0, 1.0)])
    found = base_peak.evidence(_bromide(br2=5e3), BR2)
    assert base_peak.over_faint(file, found) == []


def test_a_cut_says_which_part_of_the_correction_the_limit_moved():
    def at(ppm, label):
        return MZ[label] * (1 + ppm * 1e-6)

    # Br2- is an anchor from 1e3 on the whole scan, from 1e2 on the cut. A strong
    # one is an anchor at either height.
    for height, new, whole, lower in ((500.0, 1, 1.0, 2.0), (5e5, 0, 0.5, 0.0)):
        file = _file(
            [
                _peak(at(1.0, "[Br]-"), 1e6),
                _peak(at(2.0, "[Br2]-"), height),
                _peak(300.1, 1e5),
            ]
        )
        cut = base_peak.cuts([file])[0]
        assert cut.new_anchors == new and cut.unanchored == 0
        assert cut.moved == pytest.approx([whole], abs=1e-6)
        assert cut.moved_lower == pytest.approx([lower], abs=1e-6)


def test_a_ladder_is_read_on_the_corrected_axis():
    def at(ppm, mz):
        return mz * (1 + ppm * 1e-6)

    trimer = MZ["[NO3+2xHNO3]-"]
    peaks = [
        _peak(at(2.0, MZ["[NO3]-"]), 1e6),
        _peak(at(2.0, MZ["[NO3+HNO3]-"]), 5e5),
        _peak(at(2.0, trimer), 1e4),
        _peak(at(4.0, trimer + 18.010565), 1e3),
    ]
    whole = base_peak.read(_file(peaks, "NO3", mode=("[M+NO3]-", "[M-H]-")))
    assert whole.rungs == {3: "[NO3+2xHNO3+H2O]-"}


def test_a_cut_counts_the_committed_rows_it_claims_and_the_ions_it_loses():
    bro = _row(MZ["[BrO]-"], 60.0, "[M+Br]-", "assigned")
    file = _file([_peak(MZ["[Br]-"], 1e6), bro, _peak(300.1, 1e5)])
    assert base_peak.cuts([file])[0].committed == 1
    refused = {**bro, "tier": "below_assignability"}
    file = _file([_peak(MZ["[Br]-"], 1e6), refused, _peak(300.1, 1e5)])
    assert base_peak.cuts([file])[0].committed == 0
    # 4 ppm off and corrected by an anchor 2 off, BrO- is in the window; the cut
    # takes the anchor.
    # 2 ppm to the other side, it is the cut that claims it, at either height.
    for ppm, counts in ((4, (1, 1, 0, 0)), (-2, (0, 0, 1, 0))):
        off = [
            _peak(MZ["[Br]-"] * (1 + 2e-6), 1e6),
            _peak(MZ["[BrO]-"] * (1 + ppm * 1e-6), 1e4),
            _peak(300.1, 1e5),
        ]
        cut = base_peak.cuts([_file(off)])[0]
        assert (cut.full, cut.lost, cut.new, cut.new_lower) == counts


def test_a_cut_above_the_probes_opens_a_nitrate_channel_unseen():
    peaks = [
        _peak(MZ["[CO3]-"], 1e4),
        _peak(MZ["[NO3]-"], 1e6),
        _peak(70.0, 10.0),  # the cut above nitrate still reaches the probes
        _peak(MZ["[NO3+HNO3]-"], 5e5),
        _peak(MZ["[NO3+2xHNO3]-"], 1e3),
        _peak(MZ["[NO3+2xHNO3]-"] + 18.010565, 20.0),
        _peak(300.1, 1e4),
    ]
    file = _file(peaks, "NO3", mode=("[M+NO3]-", "[M-H]-"))
    low, high = base_peak.cuts([file])
    assert low.channels[HCOO].cut == 0 and low.channels[CO3].closed == 1
    assert high.anchor == "[NO3+HNO3]-"
    seen = {n: (c.full, c.cut, c.unseen, c.wrong) for n, c in high.channels.items()}
    # The whole scan shows carbonate and no formate.
    assert seen == {CO3: (1, 1, 1, 0), HCOO: (0, 1, 1, 1)}
    assert not any(c.lower or c.other for c in high.channels.values())
    # A rung of the trimer's hydrates, 0.2 % of the cut's brightest peak.
    assert dict(high.labels) == {"[NO3+2xHNO3+H2O]-": 1}
    assert (high.new_rungs, high.new_lower) == (1, 1)


def test_an_estimate_is_how_much_taller_a_full_scan_is():
    full = [_bromide(top=t) for t in (1e5, 2e5, 5e5)]
    assert base_peak.estimate([_file([_peak(300.0, 1.0)])], 82.0) is None
    said = base_peak.estimate([*full, _file([_peak(300.0, 1.0)])], 82.0)
    assert said.files == 3 and said.above == 2e5
    assert said.taller == pytest.approx((2.6, 5.0, 9.0))
    assert said.opens == {CO3: 3, BR2: 0, HCOO: 0}
    # Starting between Br- and its isotope line, which would be the brightest.
    near = _file([_peak(79.5, 1.0), _peak(300.0, 1.0)])
    assert base_peak.scan_start([near]) == pytest.approx(MZ["[Br]-"] + 2.5)
    far = _file([_peak(120.0, 1.0), _peak(300.0, 1.0)])
    assert base_peak.scan_start([far]) == 120.0


def test_a_channel_opened_unseen_is_not_shown():
    blind = _file([_peak(130.0, 1.0), _peak(300.0, 1.0)], "NO3")
    assert base_peak.evidence(blind, HCOO).present
    assert base_peak.shown([blind], HCOO) == 0
    assert base_peak.on_a_probe([blind]) == {}
    assert base_peak.shown([_bromide()], CO3) == 1


def test_what_a_run_made_of_a_peak():
    roles = ("reagent", "iso_child", "M0", "unassigned")
    assert base_peak.mass_scatter.ROLE_ISOTOPE == roles[1]
    file = _file([_peak(100.0 + i, 1.0, role) for i, role in enumerate(roles)])
    assert [base_peak.read_as(file, 100.0 + i) for i in range(4)] == [
        "source ion",
        "isotope line of another ion",
        "analyte",
        "nothing",
    ]
    rows = _file(
        [
            _row(200.0, 1.0, HCOO, "assigned"),
            _row(201.0, 1.0, HCOO),
            _row(202.0, 1.0, HCOO),
            _row(203.0, 1.0, HCOO, "below_assignability"),
            _row(204.0, 1.0, BR2),
            {**_row(205.0, 1.0, HCOO), "role": "iso_child"},
        ]
    )
    assert rows.committed(HCOO) == {"assigned": 1, "candidate": 2}
    assert base_peak.commits([rows, rows], HCOO) == "2 + 4"
    assert rows.commits == 4
    assert base_peak.adds(rows, HCOO) and not base_peak.adds(rows, NH4)
    assert not base_peak.adds(_file([_peak(1.0, 1.0)], mode=(HCOO,)), HCOO)


# -------------------------------------------------------------- the command

MECHANISMS = [
    {"id": n, "notation": n, "polarity": n[-1]}
    for n in (*NEGATIVE, "[M+NO3]-", "[M+H]+", NH4)
]


def _ledger(run, peaks, evidence=(), **resolved) -> tuple[dict, dict]:
    """One run as the queries answer: what it resolved, and its peaks."""
    peaks = sorted(peaks, key=lambda p: p["mz"])
    profile = resolved.pop("profile", "BR")
    chemistry = {
        "run": run,
        "polarity": "+" if profile == "UR" else "-",
        "mode": resolved.pop("mode", ["[M+Br]-"]),
        "resolved": {
            "profile": profile,
            "mz_precision_ppm": 3.0,
            "channel_evidence": [
                {"channel": c, "status": s, "present": p} for c, s, p in evidence
            ],
            **resolved,
        },
    }
    columns = ("mz", "height", "role", "tier", "ion", "claim", "line")
    held = {name: [p.get(name) for p in peaks] for name in columns}
    held["mechanism"] = [p.get("channel") for p in peaks]
    return chemistry, {"run": run, **held}


def _source(label, height, mz=None) -> dict:
    at = MZ[label] if mz is None else mz
    return _peak(at, height, "reagent", claim=label, ion=label.strip("[]-") + "-")


def _card_ledgers() -> list[tuple[dict, dict]]:
    """A bromide scan from m/z 83, and a nitrate one from 130."""
    bromide = [
        _peak(83.0, 10.0),
        _row(FORMIC_DIMER, 60.0, "[M-H]-"),
        _source("[Br2]-", 5e3),
        _source("[Br3]-", 1e5),
        _row(300.1, 100.0, BR2, "assigned"),
        _row(301.1, 100.0, HCOO),
        _row(302.1, 100.0, "[M+Br]-"),
    ]
    nitrate = [
        _peak(130.0, 10.0),
        {**_row(250.1, 1e4, "[M-H]-"), "ion": "C12H19O6-"},
        _row(251.1, 50.0, HCOO, "assigned"),
    ]
    return [
        _ledger(
            "RA1",
            bromide,
            [
                (CO3, "unobservable", False),
                (BR2, "found", True),
                (HCOO, "found", True),
            ],
        ),
        _ledger(
            "RB1",
            nitrate,
            [(CO3, "unobservable", True), (HCOO, "not_found", False)],
            profile="NO3",
            mode=["[M+NO3]-", "[M-H]-"],
        ),
    ]


class FakeQuery:
    def __init__(self, ledgers, runs):
        self.sql = []
        self.ledgers = ledgers
        self.runs = runs
        self.newest = []

    def __call__(self, sql):
        self.sql.append(sql)
        if "from pg_class" in sql or "from pg_index" in sql:
            return [{"n": 1}] if "pg_index" in sql else []
        if "select peak_assignment_run_id as id" in sql:
            return [{"id": "RA1"}]
        if "distinct on (sample_item_id)" in sql:
            return [r for r in self.newest if f"'{r['sample']}'" in sql]
        if "as resolved" in sql:
            return [c for c, _ in self.ledgers if f"'{c['run']}'" in sql]
        if "from ionization_mechanism " in sql:
            return MECHANISMS
        if "json_agg" in sql:
            return [p for _, p in self.ledgers if f"'{p['run']}'" in sql]
        if "as run" in sql:
            return self.runs
        raise AssertionError(f"a query base-peak does not make: {sql}")


class FakeInstance:
    env = "bench"
    env_dir = None

    def __init__(self):
        self._query = FakeQuery(
            _card_ledgers(),
            [
                # An earlier run of the sample in the card's window: not read.
                {"run": "RA0", "sample": "S1"},
                {"run": "RA1", "sample": "S1"},
                {"run": "RB1", "sample": "S2"},
            ],
        )

    def checkout_revisions(self):
        raise AssertionError("not read")

    def private_names(self):
        return {"names": ["Harbour Campaign"], "ids": ["S1", "S9"]}


def _set(klass, sample) -> dict:
    items = [{"sample_item_id": sample}]
    return {
        "instrument_class": klass,
        "samples": {sample: {"name": "x.raw", "problems": [], "items": items}},
    }


@pytest.fixture
def rig(tmp_path, monkeypatch):
    home = bench.Home(tmp_path / "home")
    path = "origin-develop/20261231-013003"
    (home.cards / path).mkdir(parents=True)
    state = bench.new_state("bench")
    state.update(
        slot=1,
        api_port=8091,
        sets={"A": _set("orbitrap", "S1"), "B": _set("tof", "S2")},
        reference={
            "pin": "v9",
            "version": "9+x",
            "runs": {"A": {"S1": {"run_id": "P1"}}, "B": {"S2": {"run_id": "P2"}}},
        },
        baseline={"ref": "origin/develop", "sha": "c" * 40, "path": path},
    )
    home.state.write_text(json.dumps(state))
    (home.cards / path / "run.json").write_text(
        json.dumps(
            {
                "sha": "c" * 40,
                "started": START,
                "finished": END,
                "reference": {"pin": "v9", "version": "9+x"},
            }
        )
    )
    # A full bromide scan in another env, its Br- ten times its Br3-.
    full = [
        _peak(MZ["[CO3]-"], 1e4),
        _source("[Br]-", 1e6),
        _peak(FORMIC_DIMER, 500.0),
        _source("[Br3]-", 1e5),
    ]
    away = FakeQuery([_ledger("RF1", full)], [])
    away.newest = [{"sample": "S9", "run": "RF1"}]
    made = []

    def instance(home, env, read_only=False):
        made.append((env, read_only))
        return type("Other", (), {"_query": staticmethod(away)})

    monkeypatch.setattr(bench, "DevInstance", instance)
    more = tmp_path / "more.json"
    more.write_text(json.dumps({"env": "elsewhere", "sets": {"F1": ["S9"]}}))
    return home, FakeInstance(), more, away, made


def _print(home, instance, more=None):
    out = io.StringIO()
    return bench.base_peak(home, instance, more=more, out=out), out.getvalue()


def test_the_command_prints_each_reading(rig):
    home, instance, more, away, made = rig
    before = {p: p.read_bytes() for p in home.root.rglob("*") if p.is_file()}
    code, text = _print(home, instance, more)
    assert code == 0, text
    lines = text.splitlines()
    assert lines[0] == "bench base-peak: read-only; names scrubbed"
    assert "held back" not in text
    for line in (
        # Where the scans start.
        "| A | bromide | 1 | 83 to 83 | 1 | 0 | 0 | Br3- at 236.8, reagent (1) |",
        "| B | nitrate | 1 | 130 to 130 | 1 | 1 | 0 "
        "| C12H19O6- at 250.1, analyte (1) |",
        "| F1 | bromide | 1 | 60 to 60 | 0 | 0 | 0 | Br- at 78.9, reagent (1) |",
        # F1 cut above Br-: formate was open at 0.05 % already, carbonate closes.
        f"| F1 | [Br]- | 1 | {HCOO} | 1 | 1 | 0 | - | 0 | 0 | 0 | 0 |",
        f"| F1 | [Br]- | 1 | {CO3} | 1 | 0 | 0 | - | 0 | 0 | 0 | 1 |",
        "| F1 | [Br]- | 1 | 10.0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | - |",
        "| F1 | [Br]- | 1 | 1 | 0 | 0.00 | 0.00 | 0.00 | 0.00 | 3 |",
        # The channels on a probe.
        f"| A | {BR2} | 1 | 1 | 1 | 1 | 5 | 5 | 200.0 | 200.0 | 200.0 | 0.0 "
        "| source ion 1 | 1 + 0 | 4 |",
        # Ten times the faint peaks is 250 on A and 19,250 on F1, more than F1's
        # two probes. A's scan cannot show carbonate.
        f"| A | {BR2} | 1 | 1 | 1 | 0 | 0 |",
        f"| A | {HCOO} | 1 | 1 | 0 | 0 | 1 |",
        f"| F1 | {CO3} | 1 | 1 | 0 | 0 | 1 |",
        f"| F1 | {HCOO} | 1 | 1 | 0 | 0 | 1 |",
        # How much taller a full scan is, and A's probes at its limits.
        "| A | 83 | F1 | 1 | 10.0 | 10.0 | 10.0 | 1 |",
        f"| A | {BR2} | F1 | 0.1 | 0.1 | 0.1 | 1 | 0 | 0 | 0 "
        "| 0 + 0 | 0 + 0 | 0 + 0 | 0 of 1 |",
        f"| A | {HCOO} | F1 | 0.1 | 0.1 | 0.1 | 1 | 1 | 1 | 1 "
        "| 0 + 1 | 0 + 1 | 0 + 1 | 1 of 1 |",
        "| A | F1 | 2 | 0 | 0 | 0 |",
        # Opened unseen: bromide's carbonate stays shut, nitrate's opens.
        f"| A | {CO3} | 1 | 1 | 0 | 0 | 0 + 0 | 0 | F1 1 of 1 |",
        f"| B | {HCOO} | 1 | 1 | 0 | 1 | 1 + 0 | 2 | - |",
        f"| B | {CO3} | 1 | 1 | 0 | 1 | 0 + 0 | 2 | - |",
        "check A: 3 of 3 channel verdicts are the run's own; source ions claimed "
        "by both 2, here alone 0, by the run alone 0",
        # B's ledger records formate as not found, which its range cannot say.
        "check B: 1 of 2 channel verdicts are the run's own; source ions claimed "
        "by both 0, here alone 0, by the run alone 0",
        "check F1: 0 of 0 channel verdicts are the run's own; source ions claimed "
        "by both 2, here alone 1, by the run alone 0",
    ):
        assert line in lines, line + "\n" + text

    # No row where no file could show a probe.
    assert f"| B | {CO3} | 0 | 0 | 0 | 0 | 0 |" not in lines

    sql = instance._query.sql
    assert all(re.match(r"^select ", s) for s in (*sql, *away.sql))
    assert not any("'RA0'" in s for s in sql)
    assert made == [("elsewhere", True)]
    newest = next(s for s in away.sql if "distinct on" in s)
    assert "->> 'decoy' is null" in newest and "status = 'completed'" in newest
    assert "peak_assignment_run_utc_created desc" in newest
    assert _print(home, instance, more) == (code, text)
    assert {p: p.read_bytes() for p in home.root.rglob("*") if p.is_file()} == before


def test_the_cut_prints_how_tall_its_own_probes_are(rig):
    home, instance, more, away, _ = rig
    full = [_source("[Br]-", 1e6), _source("[Br3]-", 1e5), _peak(70.0, 1.0)]
    away.ledgers[:] = [
        _ledger("RF1", [*full, _peak(FORMIC_DIMER, 50.0)]),
        _ledger("RF2", [*full, _peak(FORMIC_DIMER, 90.0)]),
    ]
    away.newest = [{"sample": "S9", "run": "RF1"}, {"sample": "S8", "run": "RF2"}]
    more.write_text(json.dumps({"env": "elsewhere", "sets": {"F1": ["S9", "S8"]}}))
    # The 5th percentile of four peaks is 15 % of the way from the first, 1.
    low, high = (h / (1 + 0.15 * (h - 1)) for h in (50.0, 90.0))
    line = f"| F1 | [Br]- | 2 | {HCOO} | 0 | 2 | 2 | {low:.1f} to {high:.1f} | 0 "
    assert line in _print(home, instance, more)[1]


def test_the_card_alone_has_no_full_scan_to_estimate_from(rig):
    home, instance, _, away, made = rig
    code, text = _print(home, instance)
    assert code == 0 and "F1" not in text
    assert made == [] and away.sql == []
    assert f"| A | {HCOO} | 1 | 1 | 1 | 1 | 0.06 |" in text


def test_claims_are_read_in_the_class_window(rig):
    # BrO- 4 ppm off: outside the width the sample's own fit bounded, 3 ppm, and
    # inside its class's, 10, which the claims were made in.
    home, instance, *_ = rig
    query = instance._query
    chemistry, held = query.ledgers[0]
    off = _source("[Br2]-", 5e3, MZ["[Br2]-"] * (1 + 4e-6))
    for fitted, both in ((None, 1), ({"class_mz_precision_ppm": 10.0}, 2)):
        peaks = [off, _source("[Br3]-", 1e5), _peak(83.0, 10.0)]
        query.ledgers[0] = _ledger("RA1", peaks, fitted_window=fitted)
        text = _print(home, instance)[1]
        assert f"claimed by both {both}, here alone 0, by the run alone {2 - both}" in (
            next(line for line in text.splitlines() if line.startswith("check A"))
        )


def test_what_it_cannot_read_it_says(rig, tmp_path):
    home, instance, more, away, _ = rig
    query = instance._query

    away.newest = []
    code, text = _print(home, instance, more)
    assert code == 0 and "set F1: 1 of 1 samples have no run to read" in text

    more.write_text(json.dumps({"env": "elsewhere", "sets": {"A": ["S9"]}}))
    code, text = _print(home, instance, more)
    assert code == 2 and "names a set the bench has: A" in text

    away.ledgers.append(_ledger("RF2", [_peak(150.0, 1.0)], profile="NO3"))
    away.newest = [{"sample": "S9", "run": "RF1"}, {"sample": "S8", "run": "RF2"}]
    more.write_text(json.dumps({"env": "elsewhere", "sets": {"F1": ["S9", "S8"]}}))
    code, text = _print(home, instance, more)
    assert code == 2 and "set F1 mixes reagents" in text

    ledgers, query.ledgers = query.ledgers, []
    code, text = _print(home, instance)
    assert code == 2 and "hold no ledger" in text
    query.ledgers, query.runs = ledgers, []
    code, text = _print(home, instance)
    assert code == 2 and "no run of the card" in text


@pytest.mark.parametrize(
    "said",
    [
        None,
        "{",
        "[]",
        '{"env": "x"}',
        '{"env": 1, "sets": {"A": ["S1"]}}',
        '{"env": "x", "sets": {"A": []}}',
        '{"env": "x", "sets": {"A": "S1"}}',
        '{"env": "x", "sets": {"Harbour": ["S1"]}}',
    ],
)
def test_a_list_of_more_sets_it_cannot_use_is_refused(tmp_path, said):
    path = tmp_path / "more.json"
    if said is not None:
        path.write_text(said)
    with pytest.raises(base_peak.inspection.InspectError, match="^--more") as refused:
        base_peak.read_more(path)
    assert "Harbour" not in str(refused.value) and str(path) not in str(refused.value)


def test_the_command_runs_on_a_read_only_instance(tmp_path, monkeypatch):
    got = {}

    def command(home, instance, card=None, more=None, out=None):
        got.update(read_only=instance.read_only, card=card, more=more)
        return 0

    monkeypatch.setattr(bench, "base_peak", command)
    home = str(tmp_path / "home")
    argv = ["--home", home, "base-peak", "--card", "a/b", "--more", "m.json"]
    assert bench.main(argv) == 0
    assert got == {"read_only": True, "card": "a/b", "more": Path("m.json")}
