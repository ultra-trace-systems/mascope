"""The assignment bench's ``reference`` (``tooling/assignment_bench/reference.py``).

peaky at a release tag, installed into the bench's own tool environment and
run over every sample of every set, each run published into the instance.
The upstream is a local git repository with tags; ``uv`` is a fake on the
path that exports a tag's ``uv.lock`` as constraints and installs a fake
``peaky`` (and the tool environment's ``python``, which answers the probe)
from the exported tag, at the ``mascope-tools`` the constraints name; the fake ``peaky`` writes a
ledger per ``assign`` and answers ``publish`` as the real one does, logging
every call. No network, no server.
"""

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2] / "assignment_bench"


def _load():
    spec = importlib.util.spec_from_file_location("assignment_bench", ROOT / "bench.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


bench = _load()
ref = bench.bench_reference


# ------------------------------------------------------------- the fakes


FAKE_UV = """
import json, os, shutil, sys, tomllib
from pathlib import Path

args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps({"cmd": "uv", "argv": args}) + "\\n")
if args[0] == "export":
    lock = Path(args[args.index("--project") + 1]) / "uv.lock"
    if not lock.exists():
        print("error: Unable to find lockfile at `uv.lock`", file=sys.stderr)
        sys.exit(2)
    broken = os.environ.get("FAKE_EXPORT")
    if broken == "fail":
        # A partial export, then the error: the exit status alone says so.
        print("mascope-sdk==2026.9.30")
        print("error: unsupported lockfile version", file=sys.stderr)
        sys.exit(2)
    if broken == "empty":
        sys.exit(0)
    # The fake lock is written as the constraints it exports to.
    print(lock.read_text(), end="")
    sys.exit(0)
tools, bin_ = Path(os.environ["UV_TOOL_DIR"]), Path(os.environ["UV_TOOL_BIN_DIR"])
if args[:2] == ["tool", "uninstall"]:
    shutil.rmtree(tools / args[2], ignore_errors=True)
    (bin_ / "peaky").unlink(missing_ok=True)
    sys.exit(0)
assert args[:4] == ["tool", "install", "--python", "3.12"], args
src = Path(args[-1])
dist = tomllib.loads((src / "pyproject.toml").read_text())["project"]["name"]
env = tools / dist
(env / "bin").mkdir(parents=True)
bin_.mkdir(parents=True, exist_ok=True)
fake = json.loads((src / "fake.json").read_text())
pins = dict(
    line.split("==")
    for line in Path(args[args.index("--constraints") + 1]).read_text().splitlines()
)
fake["library"] = pins["mascope-tools"]
(env / "fake.json").write_text(json.dumps(fake))
for name, target in (("python", env / "bin" / "python"), ("peaky", bin_ / "peaky")):
    target.write_text("#!" + sys.executable + "\\n" + os.environ["FAKE_" + name.upper()])
    target.chmod(0o755)
"""

# The tool environment's python: answers the bench's probe from fake.json.
FAKE_PYTHON = """
import json, sys
from pathlib import Path

fake = json.loads((Path(__file__).parent.parent / "fake.json").read_text())
profiles = {p: (p.capitalize() if p.lower() in fake["profiles"] else None) for p in sys.argv[3:]}
print(json.dumps({"version": fake["version"], "library": fake["library"], "profiles": profiles}))
"""

FAKE_PEAKY = """
import csv, json, os, sys
from pathlib import Path

args = sys.argv[1:]
tools = Path(__file__).resolve().parent.parent / "tools"
fake = json.loads(next(tools.glob("*/fake.json")).read_text())
seen = {k: os.environ.get(k) for k in ("MASCOPE_URL", "MASCOPE_ACCESS_TOKEN", "MASCOPE_WORKSPACE", "HOME")}
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps({"cmd": "peaky", "argv": args, "env": seen, "version": fake["version"]}) + "\\n")

def opt(name):
    return args[args.index(name) + 1] if name in args else None

spec = json.loads(Path(os.environ["FAKE_SPEC"]).read_text())
command = args[2]
sample = opt("--sample-id")
if sample in spec.get("fail", []):
    print("ERROR: the sample would not load")
    sys.exit(1)
if command == "assign":
    rows = spec.get("ledgers", {}).get(fake["version"], {}).get(sample) or [
        ["p1", "M0", "C2H2O4", "[M+Br]-", "Assigned"],
        ["p2", "iso_child", "", "", ""],
        ["p3", "unexplained", "", "", ""],
    ]
    out = Path(opt("--output-dir"))
    with open(out / f"{sample}_20261112-0900_ledger.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["peak_id", "mz", "role", "neutral_formula", "adduct", "tier", "height"])
        for peak, role, formula, adduct, tier in rows:
            w.writerow([peak, "100.0", role, formula, adduct, tier, "1"])
    print("assigned 1 | iso 1 | reagent 0 | unexplained 1")
elif command == "publish":
    with open(args[3]) as fh:
        n = sum(1 for _ in fh) - 1
    status = spec.get("status", "completed")
    print(f"published run R-{sample}-{opt('--import-id')[-6:]} ({n} rows, {status})")
"""


LOCK = "mascope-sdk==2026.9.30\nmascope-tools==2026.9.30\nnumpy==2.5.0\n"


def _upstream(tmp_path):
    """peaky's repository: three release tags, a pre-release, and a tag with no lock."""
    repo = tmp_path / "upstream"
    repo.mkdir()

    def git(*args):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "t@example.org")
    git("config", "user.name", "t")
    for tag, version, profiles in (
        ("v1.0.0", "1.0.0+assign0.4", ["br", "ur"]),
        ("v1.1.0", "1.1.0+assign0.5", ["br", "ur"]),
        ("v1.2.0b1", "1.2.0b1", ["br", "ur"]),
        ("v2.0.0", "2.0.0", ["br", "ur"]),
    ):
        (repo / "pyproject.toml").write_text(
            f'[project]\nname = "mascope-peaky"\nversion = "{version}"\n'
        )
        lock = repo / "uv.lock"
        if tag == "v2.0.0":
            lock.unlink()
        else:
            lock.write_text(LOCK)
        (repo / "fake.json").write_text(
            json.dumps({"version": version, "profiles": profiles})
        )
        git("add", "-A")
        git("commit", "-q", "-m", tag)
        git("tag", tag)
    return repo


def _executable(path, body):
    path.write_text(f"#!{sys.executable}\n{textwrap.dedent(body)}")
    path.chmod(0o755)


class FakeInstance:
    """The bench env, as ``reference`` uses it."""

    env = "bench"

    def __init__(self):
        self.calls = []
        self.workspaces = {}

    def check_env(self):
        self.calls.append("check_env")

    def bind(self):
        self.calls.append("bind")
        return 3, 8093

    def start(self, peak_assignment=False):
        self.calls.append(("start", peak_assignment))
        return "http://localhost:8093"

    def stop(self):
        self.calls.append("stop")

    def sample_workspaces(self):
        return dict(self.workspaces)


def _record(name, samples, problems=()):
    return {
        "name": name,
        "sample_file_id": f"F-{name}",
        "status": "done",
        "items": [{"sample_item_id": s, "mode": "m", "peaks": 100} for s in samples],
        "problems": list(problems),
    }


def _state():
    state = bench.new_state("bench")
    state["sets"] = {
        "Db": {
            "mode": "Bromide",
            "instrument_class": "orbitrap",
            "profile": "BR",
            "reference_window_ppm": None,
            "samples": {
                "k1": _record("a.raw", ["S1"]),
                "k2": _record("b.raw", ["S2"]),
            },
        },
        "Et": {
            "mode": "Bromide TOF",
            "instrument_class": "tof",
            "profile": "BR",
            "reference_window_ppm": {"trust": 8.0, "search": 25.0},
            "samples": {"k3": _record("c.h5", ["S3"])},
        },
    }
    return state


class Rig:
    def __init__(self, tmp_path, monkeypatch):
        self.tmp = tmp_path
        self.upstream = _upstream(tmp_path)
        fakes = tmp_path / "fakes"
        fakes.mkdir()
        _executable(fakes / "uv", FAKE_UV)
        self.log = tmp_path / "calls.jsonl"
        self.spec_file = tmp_path / "spec.json"
        self.spec = {}
        monkeypatch.setenv("PATH", f"{fakes}{os.pathsep}{os.environ['PATH']}")
        monkeypatch.setenv("FAKE_LOG", str(self.log))
        monkeypatch.setenv("FAKE_SPEC", str(self.spec_file))
        monkeypatch.setenv("FAKE_PYTHON", FAKE_PYTHON)
        monkeypatch.setenv("FAKE_PEAKY", FAKE_PEAKY)
        self.home = bench.Home(tmp_path / "home")
        self.home.make()
        bench.save_state(self.home, _state())
        self.instance = FakeInstance()
        self.instance.workspaces = {"S1": "W1", "S2": "W1", "S3": "W2", "S4": "W1"}
        self.tokens = 0

    def connect(self, base):
        self.tokens += 1
        self.home.write_private(
            self.home.env_file,
            f"MASCOPE_URL={base}\nMASCOPE_ACCESS_TOKEN=tok{self.tokens}\n",
        )

    def runner(self, jobs=1):
        return ref.Reference(
            peaky=ref.Peaky(self.home.root / "reference", url=str(self.upstream)),
            instance=self.instance,
            connect=self.connect,
            env_file=self.home.env_file,
            load_state=lambda: bench.load_state(self.home, "bench"),
            save_state=lambda state: bench.save_state(self.home, state),
            jobs=jobs,
        )

    def run(self, pin="v1.0.0", **kwargs):
        self.spec_file.write_text(json.dumps(self.spec))
        self.instance.calls.clear()
        if self.log.exists():
            self.log.unlink()
        return self.runner(kwargs.pop("jobs", 1)).run(pin, **kwargs)

    def calls(self, cmd=None):
        if not self.log.exists():
            return []
        rows = [json.loads(line) for line in self.log.read_text().splitlines()]
        return [r for r in rows if cmd is None or r["cmd"] == cmd]

    def peaky(self, command):
        return [c for c in self.calls("peaky") if c["argv"][2] == command]

    def state(self):
        return bench.load_state(self.home, "bench")


@pytest.fixture
def rig(tmp_path, monkeypatch):
    return Rig(tmp_path, monkeypatch)


def _opt(argv, name):
    return argv[argv.index(name) + 1] if name in argv else None


# ---------------------------------------------------------------- tests


def test_a_first_call_installs_the_pin_and_publishes_every_sample(rig):
    assert rig.run("v1.0.0") == 0

    install = [c["argv"] for c in rig.calls("uv") if c["argv"][1:2] == ["install"]]
    assert len(install) == 1
    assert install[0][-1].endswith(str(Path("reference") / "src" / "v1.0.0"))
    # The tag's lock, exported without hashes or the project, constrains it.
    export = [c["argv"] for c in rig.calls("uv") if c["argv"][0] == "export"]
    assert len(export) == 1
    assert _opt(export[0], "--project") == install[0][-1]
    assert {"--frozen", "--no-dev", "--no-hashes", "--no-emit-workspace"} <= set(
        export[0]
    )
    assert Path(_opt(install[0], "--constraints")).read_text() == LOCK
    installed = json.loads((rig.home.root / "reference" / "installed.json").read_text())
    assert installed["locked"] is True and installed["lock"] == _digest(LOCK)
    assert (rig.home.root / "reference" / "bin" / "peaky").exists()
    assigns = {_opt(c["argv"], "--sample-id"): c["argv"] for c in rig.peaky("assign")}
    assert sorted(assigns) == ["S1", "S2", "S3"]
    assert _opt(assigns["S1"], "--reagent") == "BR"
    assert _opt(assigns["S1"], "--workspace") == "W1"
    assert "--ppm" not in assigns["S1"]
    # peaky's peak cache is keyed by sample id alone, whichever server.
    assert all("--no-cache" in argv for argv in assigns.values())
    assert _opt(assigns["S3"], "--workspace") == "W2"
    assert (_opt(assigns["S3"], "--ppm"), _opt(assigns["S3"], "--search-ppm")) == (
        "8",
        "25",
    )
    publishes = rig.peaky("publish")
    assert sorted(_opt(c["argv"], "--sample-id") for c in publishes) == [
        "S1",
        "S2",
        "S3",
    ]
    assert {_opt(c["argv"], "--engine-version") for c in publishes} == {
        "1.0.0+assign0.4"
    }
    assert rig.instance.calls == ["check_env", "bind", ("start", True), "stop"]

    reference = rig.state()["reference"]
    assert (reference["pin"], reference["version"], reference["library"]) == (
        "v1.0.0",
        "1.0.0+assign0.4",
        "2026.9.30",
    )
    assert reference["lock"] == _digest(LOCK)
    s1 = reference["runs"]["Db"]["S1"]
    assert s1["run_id"].startswith("R-S1-") and s1["rows"] == 3
    assert s1["key"] == {"pin": "v1.0.0", "library": "2026.9.30"}
    assert s1["import_id"].startswith("bench-") and len(s1["import_id"]) <= 64
    assert reference["unrunnable"] == {} and reference["changed"] is None


def test_peaky_reaches_the_bench_and_not_the_callers_server(rig, monkeypatch):
    monkeypatch.setenv("MASCOPE_URL", "http://the-testbed:8090")
    monkeypatch.setenv("MASCOPE_ACCESS_TOKEN", "testbed-token")
    monkeypatch.setenv("MASCOPE_WORKSPACE", "another")

    assert rig.run() == 0

    for call in rig.calls("peaky"):
        assert call["env"]["MASCOPE_URL"] == "http://localhost:8093"
        assert call["env"]["MASCOPE_ACCESS_TOKEN"] == "tok1"
        assert call["env"]["MASCOPE_WORKSPACE"] is None
        assert call["env"]["HOME"] == str(rig.home.root / "reference" / "home")


def test_a_second_call_at_the_same_pin_publishes_and_starts_nothing(rig, monkeypatch):
    assert rig.run() == 0
    before = rig.home.state.read_bytes()
    # A save would stamp another time.
    monkeypatch.setattr(bench, "now", lambda: "2099-01-01T00:00:00+00:00")

    assert rig.run() == 0

    assert rig.calls() == []
    assert rig.instance.calls == []
    assert rig.home.state.read_bytes() == before


def test_a_new_pin_publishes_every_set_again_and_lists_what_changed(rig, capsys):
    assert rig.run("v1.0.0") == 0
    rig.spec = {
        "ledgers": {
            "1.1.0+assign0.5": {"S2": [["p1", "M0", "C3H4O4", "[M+Br]-", "Assigned"]]}
        }
    }

    assert rig.run("v1.1.0") == 0

    assert sorted(_opt(c["argv"], "--sample-id") for c in rig.peaky("publish")) == [
        "S1",
        "S2",
        "S3",
    ]
    assert {c["version"] for c in rig.peaky("assign")} == {"1.1.0+assign0.5"}
    reference = rig.state()["reference"]
    assert reference["pin"] == "v1.1.0"
    assert reference["previous"]["pin"] == "v1.0.0"
    assert reference["changed"] == {
        "against": "v1.0.0",
        "sets": {
            "Db": {"changed": 1, "compared": 2},
            "Et": {"changed": 0, "compared": 1},
        },
    }
    assert "changed since v1.0.0: Db (1/2 samples)" in capsys.readouterr().out
    status = _status(rig)
    assert "reference v1.1.0  version 1.1.0+assign0.5" in status
    assert "changed since v1.0.0: Db 1/2" in status


def _digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _uv(rig):
    return [
        c["argv"][0] if c["argv"][0] == "export" else c["argv"][1]
        for c in rig.calls("uv")
    ]


def test_an_install_is_reused_and_a_reinstall_reproduces_it(rig):
    assert rig.run() == 0
    first = [c["argv"] for c in rig.calls("uv") if c["argv"][1:2] == ["install"]][0]
    assert rig.run() == 0
    assert rig.calls() == []

    assert rig.run(reinstall=True) == 0

    assert _uv(rig) == ["export", "uninstall", "install"]
    install = [c["argv"] for c in rig.calls("uv") if c["argv"][1:2] == ["install"]][0]
    assert "--refresh" in install
    # The same constraints from the same lock: the same environment, nothing
    # to publish again.
    assert _opt(install, "--constraints") == _opt(first, "--constraints")
    assert Path(_opt(install, "--constraints")).read_text() == LOCK
    assert rig.calls("peaky") == []
    assert rig.state()["reference"]["library"] == "2026.9.30"


def test_a_tag_without_a_lock_is_refused_not_resolved_afresh(rig):
    with pytest.raises(ref.ReferenceError, match="peaky v2.0.0 has no uv.lock"):
        rig.run("v2.0.0")

    assert rig.calls("uv") == []
    assert rig.calls("peaky") == []
    assert "reference" not in rig.state() or rig.state()["reference"] is None


@pytest.mark.parametrize("broken", ["fail", "empty"])
def test_an_export_that_fails_installs_nothing_and_records_nothing(
    rig, monkeypatch, broken
):
    assert rig.run() == 0
    root = rig.home.root / "reference"
    installed = (root / "installed.json").read_text()
    reference = rig.state()["reference"]
    monkeypatch.setenv("FAKE_EXPORT", broken)

    with pytest.raises(ref.ReferenceError, match="uv export of peaky v1.0.0"):
        rig.run(reinstall=True)

    # No unlocked install falls out of it: the old one is not even removed.
    assert _uv(rig) == ["export"]
    assert rig.calls("peaky") == []
    assert (root / "installed.json").read_text() == installed
    assert rig.state()["reference"] == reference


def _unlocked(rig, library):
    """The bench as an install made before pins were locked left it."""
    root = rig.home.root / "reference"
    record = json.loads((root / "installed.json").read_text())
    for key in ("locked", "lock"):
        record.pop(key)
    (root / "installed.json").write_text(json.dumps(record))
    state = rig.state()
    reference = state["reference"]
    reference.pop("lock")
    reference["library"] = library
    for runs in reference["runs"].values():
        for entry in runs.values():
            entry["key"]["library"] = library
    bench.save_state(rig.home, state)


@pytest.mark.parametrize("library", ["2026.11.4", "2026.9.30"])
def test_an_unlocked_install_is_not_reused(rig, capsys, library):
    assert rig.run() == 0
    first = _import_ids(rig)
    _unlocked(rig, library)
    rig.spec = {
        "ledgers": {
            "1.0.0+assign0.4": {"S2": [["p1", "M0", "C3H4O4", "[M+Br]-", "Assigned"]]}
        }
    }
    capsys.readouterr()

    assert rig.run() == 0

    assert _uv(rig) == ["export", "uninstall", "install"]
    installed = json.loads((rig.home.root / "reference" / "installed.json").read_text())
    assert installed["locked"] is True and installed["lock"] == _digest(LOCK)
    # Every set is published again, as new imports, and what moved is listed,
    # even when the unlocked install had resolved the same library.
    second = _import_ids(rig)
    assert sorted(second) == ["S1", "S2", "S3"]
    assert all(second[s] != first[s] for s in first)
    reference = rig.state()["reference"]
    assert (reference["library"], reference["lock"]) == ("2026.9.30", _digest(LOCK))
    assert reference["previous"]["library"] == library
    assert reference["changed"]["sets"]["Db"] == {"changed": 1, "compared": 2}
    out = capsys.readouterr().out
    assert f"(mascope-tools {library}, not locked) to v1.0.0" in out
    assert "changed since v1.0.0: Db (1/2 samples)" in out
    assert rig.run() == 0
    assert rig.calls() == []


@pytest.mark.parametrize("pin", ["v1.2.0b1", "main", "1.0.0", "v1.0"])
def test_a_pin_that_is_not_a_release_tag_is_refused(rig, pin):
    with pytest.raises(ref.ReferenceError, match="not a release tag"):
        rig.run(pin)
    assert rig.calls() == []


def test_the_handed_over_pre_release_is_a_pin():
    assert ref.check_pin("v0.11.0b1") == "v0.11.0b1"


@pytest.mark.parametrize("pin", ["v0.11.0b2", "v0.10.0b1", "0.11.0b1", "v0.11.0b1x"])
def test_naming_one_pre_release_lets_in_no_other(pin):
    with pytest.raises(ref.ReferenceError, match="other than v0.11.0b1"):
        ref.check_pin(pin)


def test_a_named_pre_release_is_published_as_a_release_is(rig, monkeypatch):
    monkeypatch.setattr(ref, "NAMED_PRERELEASES", frozenset({"v1.2.0b1"}))

    assert rig.run("v1.2.0b1") == 0

    reference = rig.state()["reference"]
    assert (reference["pin"], reference["version"]) == ("v1.2.0b1", "1.2.0b1")
    assert reference["lock"] == _digest(LOCK)
    assert "reference v1.2.0b1  version 1.2.0b1" in _status(rig)


def test_a_tag_peaky_does_not_have_is_named(rig):
    with pytest.raises(ref.ReferenceError, match="no tag v9.9.9"):
        rig.run("v9.9.9")


def test_a_set_whose_profile_the_pin_lacks_is_reported_not_skipped(rig, capsys):
    state = rig.state()
    state["sets"]["Kc"] = {
        "mode": "Charge transfer",
        "instrument_class": "orbitrap",
        "profile": "CT",
        "reference_window_ppm": None,
        "samples": {"k4": _record("d.raw", ["S4"])},
    }
    bench.save_state(rig.home, state)

    assert rig.run() == 1

    assert "S4" not in {_opt(c["argv"], "--sample-id") for c in rig.calls("peaky")}
    assert len(rig.peaky("publish")) == 3
    out = capsys.readouterr().out
    assert "set Kc not run: peaky v1.0.0 has no profile 'CT'" in out
    assert "Kc" in rig.state()["reference"]["unrunnable"]
    assert "Kc   not run: peaky v1.0.0 has no profile 'CT'" in _status(rig)


def test_a_set_the_pin_can_run_again_leaves_the_unrunnable_list(rig):
    state = rig.state()
    state["sets"]["Kc"] = {
        "mode": "Charge transfer",
        "instrument_class": "orbitrap",
        "profile": "CT",
        "reference_window_ppm": None,
        "samples": {"k4": _record("d.raw", ["S4"])},
    }
    bench.save_state(rig.home, state)
    assert rig.run() == 1
    assert rig.run(only=["Db"]) == 1

    state = rig.state()
    state["sets"]["Kc"]["profile"] = "UR"
    bench.save_state(rig.home, state)
    assert rig.run() == 0

    assert rig.state()["reference"]["unrunnable"] == {}
    assert [_opt(c["argv"], "--sample-id") for c in rig.peaky("assign")] == ["S4"]


def test_a_sample_that_fails_is_named_and_run_again_next_time(rig, capsys):
    rig.spec = {"fail": ["S2"]}

    assert rig.run() == 1

    assert "sample S2: peaky assign exited 1" in capsys.readouterr().out
    entry = rig.state()["reference"]["runs"]["Db"]["S2"]
    assert "run_id" not in entry and "would not load" in entry["error"]
    assert "3 sample(s) published" not in _status(rig)
    assert "1 failed" in _status(rig)

    rig.spec = {}
    assert rig.run() == 0
    assert [_opt(c["argv"], "--sample-id") for c in rig.peaky("assign")] == ["S2"]


def test_a_publish_that_did_not_complete_is_not_cached(rig):
    rig.spec = {"status": "assembling"}

    assert rig.run() == 1
    assert all(
        "error" in e
        for r in rig.state()["reference"]["runs"].values()
        for e in r.values()
    )

    rig.spec = {}
    assert rig.run() == 0
    assert len(rig.peaky("publish")) == 3


def test_a_sample_init_did_not_finish_is_reported_and_not_run(rig, capsys):
    state = rig.state()
    state["sets"]["Db"]["samples"]["k2"]["problems"] = ["has no peaks"]
    bench.save_state(rig.home, state)

    assert rig.run() == 1

    assert sorted(_opt(c["argv"], "--sample-id") for c in rig.peaky("assign")) == [
        "S1",
        "S3",
    ]
    assert "set Db: b.raw is not ready" in capsys.readouterr().out


def test_a_sample_the_instance_lacks_is_named(rig):
    del rig.instance.workspaces["S3"]

    assert rig.run() == 1

    assert "no such sample" in rig.state()["reference"]["runs"]["Et"]["S3"]["error"]


def test_set_runs_only_the_sets_named(rig):
    assert rig.run(only=["Et"]) == 0
    assert [_opt(c["argv"], "--sample-id") for c in rig.peaky("assign")] == ["S3"]

    with pytest.raises(ref.ReferenceError, match=r"no set \['Zz'\]"):
        rig.run(only=["Zz"])


def test_samples_run_side_by_side_all_land_in_the_state(rig):
    assert rig.run(jobs=3) == 0

    runs = rig.state()["reference"]["runs"]
    assert sorted(
        (s, e["run_id"][:5]) for r in runs.values() for s, e in r.items()
    ) == [
        ("S1", "R-S1-"),
        ("S2", "R-S2-"),
        ("S3", "R-S3-"),
    ]


def test_a_bench_without_sets_says_to_init_first(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch)
    bench.save_state(rig.home, bench.new_state("bench"))

    with pytest.raises(ref.ReferenceError, match="run `bench.py init` first"):
        rig.run()


def test_the_ledger_digest_reads_conclusions_not_row_order(tmp_path):
    a, b, c = (tmp_path / n for n in ("a.csv", "b.csv", "c.csv"))
    a.write_text("peak_id,mz,role,tier\np1,1,M0,Assigned\np2,2,iso_child,\n")
    b.write_text("mz,peak_id,role,tier\n2,p2,iso_child,\n1.5,p1,M0,Assigned\n")
    c.write_text("peak_id,mz,role,tier\np1,1,M0,Candidate\np2,2,iso_child,\n")

    assert ref.ledger_digest(a) == ref.ledger_digest(b) != ref.ledger_digest(c)
    job = ref.Job("Db", "S1", "BR", None)
    assert ref.import_id("b1", job, "d") == ref.import_id("b1", job, "d")
    assert ref.import_id("b1", job, "d") != ref.import_id("b1", job, "e")
    assert ref.import_id("b1", job, "d") != ref.import_id("b2", job, "d")


def _import_ids(rig):
    return {
        _opt(c["argv"], "--sample-id"): _opt(c["argv"], "--import-id")
        for c in rig.peaky("publish")
    }


def test_a_changed_window_or_profile_runs_that_set_again(rig, capsys):
    assert rig.run() == 0
    first = _import_ids(rig)
    state = rig.state()
    state["sets"]["Et"]["reference_window_ppm"] = {"trust": 5.0, "search": 20.0}
    bench.save_state(rig.home, state)

    assert rig.run() == 0

    assigns = rig.peaky("assign")
    assert [_opt(c["argv"], "--sample-id") for c in assigns] == ["S3"]
    assert (
        _opt(assigns[0]["argv"], "--ppm"),
        _opt(assigns[0]["argv"], "--search-ppm"),
    ) == (
        "5",
        "20",
    )
    assert "1 to run (1 again, at a profile or window" in capsys.readouterr().out
    # The ledger came out the same: the server must still make a new run.
    assert _import_ids(rig)["S3"] != first["S3"]
    entry = rig.state()["reference"]["runs"]["Et"]["S3"]
    assert (entry["profile"], entry["window"]) == ("BR", {"trust": 5.0, "search": 20.0})

    state = rig.state()
    state["sets"]["Db"]["profile"] = "UR"
    bench.save_state(rig.home, state)
    assert rig.run() == 0
    assigns = rig.peaky("assign")
    assert sorted(_opt(c["argv"], "--sample-id") for c in assigns) == ["S1", "S2"]
    assert {_opt(c["argv"], "--reagent") for c in assigns} == {"UR"}
    assert _import_ids(rig)["S1"] != first["S1"]

    assert rig.run() == 0
    assert rig.calls() == []


def test_back_at_an_earlier_pin_every_sample_is_a_new_import(rig):
    # Both pins write the same ledgers: only the block tells their imports apart.
    assert rig.run("v1.0.0") == 0
    first = _import_ids(rig)
    assert rig.run("v1.1.0") == 0
    second = _import_ids(rig)
    assert rig.run("v1.0.0") == 0
    third = _import_ids(rig)

    assert sorted(first) == sorted(second) == sorted(third) == ["S1", "S2", "S3"]
    for sample in first:
        assert len({first[sample], second[sample], third[sample]}) == 3
    reference = rig.state()["reference"]
    assert reference["pin"] == "v1.0.0" and reference["previous"]["pin"] == "v1.1.0"


def test_a_set_with_no_sample_at_both_pins_is_not_compared(rig, capsys):
    rig.spec = {"fail": ["S3"]}
    assert rig.run("v1.0.0") == 1
    rig.spec = {}
    capsys.readouterr()

    assert rig.run("v1.1.0") == 0

    assert rig.state()["reference"]["changed"]["sets"]["Et"] == {
        "changed": 0,
        "compared": 0,
    }
    out = capsys.readouterr().out
    assert "no set's reference changed since v1.0.0" in out
    assert "not compared with v1.0.0 (no sample published at both pins): Et" in out
    status = _status(rig)
    assert "changed since v1.0.0: none" in status
    assert "not compared with v1.0.0: Et" in status


def test_sets_run_at_only_one_pin_each_are_all_not_compared(rig, capsys):
    assert rig.run("v1.0.0", only=["Db"]) == 0
    capsys.readouterr()

    assert rig.run("v1.1.0", only=["Et"]) == 0

    assert rig.state()["reference"]["changed"]["sets"] == {
        "Et": {"changed": 0, "compared": 0},
        "Db": {"changed": 0, "compared": 0},
    }
    out = capsys.readouterr().out
    assert "reference changed" not in out
    assert "not compared with v1.0.0 (no sample published at both pins): Et, Db" in out
    status = _status(rig)
    assert "changed since" not in status
    assert "not compared with v1.0.0: Et, Db" in status


def _status(rig):
    import io

    out = io.StringIO()
    bench.Bench(home=rig.home, instance=rig.instance, connect=None).status(out)
    return out.getvalue()


def test_status_shows_the_pin_and_the_version_string(rig):
    assert "reference none yet" in _status(rig)
    assert rig.run() == 0

    assert (
        "reference v1.0.0  version 1.0.0+assign0.4, mascope-tools 2026.9.30, "
        f"lock {_digest(LOCK)[:12]}, 3 sample(s) published"
    ) in _status(rig)


def test_the_command_line_runs_the_reference(rig, monkeypatch, capsys):
    calls = []

    class Runner:
        def __init__(self, **kwargs):
            calls.append(kwargs)

        def run(self, pin, reinstall, only):
            calls.append((pin, reinstall, only))
            return 0

    monkeypatch.setattr(ref, "Reference", Runner)
    argv = ["--home", str(rig.home.root), "reference", "--pin", "v1.0.0"]

    assert bench.main(argv + ["--jobs", "4", "--set", "Db", "--reinstall"]) == 0

    assert calls[0]["jobs"] == 4
    assert calls[0]["peaky"].root == rig.home.root / "reference"
    assert calls[1] == ("v1.0.0", True, ["Db"])

    monkeypatch.undo()
    assert bench.main(["--home", str(rig.home.root), "reference", "--pin", "main"]) == 2
    assert "not a release tag" in capsys.readouterr().err


def test_the_reference_keeps_a_card_recorded_while_it_runs(rig, monkeypatch):
    # The writer the command line hands the reference, over a real run.
    real, given = ref.Reference, {}

    class Runner:
        def __init__(self, **kwargs):
            given.update(kwargs)

        def run(self, pin, reinstall, only):
            return 0

    monkeypatch.setattr(ref, "Reference", Runner)
    assert (
        bench.main(["--home", str(rig.home.root), "reference", "--pin", "v1.0.0"]) == 0
    )
    monkeypatch.setattr(ref, "Reference", real)

    def card_meanwhile(peak_assignment=False):
        # A reuse's record, while the reference holds the bench.
        with bench.bench_run.state_guard(rig.home.root):
            state = bench.load_state(rig.home, "bench")
            state["cards"].append({"sha": "d" * 40})
            bench.save_state(rig.home, state)
        return "http://localhost:8093"

    rig.instance.start = card_meanwhile
    runner = rig.runner(jobs=2)
    runner.save_state = given["save_state"]
    rig.spec_file.write_text(json.dumps(rig.spec))
    assert runner.run("v1.0.0") == 0

    state = rig.state()
    assert state["cards"] == [{"sha": "d" * 40}]
    assert sorted(state["reference"]["runs"]["Db"]) == ["S1", "S2"]
    assert state["reference"]["pin"] == "v1.0.0"


def test_the_dev_backend_starts_with_peak_assignment_when_asked(tmp_path, monkeypatch):
    home = bench.Home(tmp_path / "home")
    home.make()
    dev = bench.DevInstance(home, runtime=tmp_path)
    dev.api_port = 1
    seen = []

    class Stop(Exception):
        pass

    def popen(command, env, **kwargs):
        seen.append(env.get("MASCOPE_PEAK_ASSIGNMENT"))
        raise Stop

    monkeypatch.setattr(bench.subprocess, "Popen", popen)
    monkeypatch.delenv("MASCOPE_PEAK_ASSIGNMENT", raising=False)
    for flag in (False, True):
        with pytest.raises(Stop):
            dev.start(peak_assignment=flag)

    assert seen == [None, "1"]
