"""
Guards for the shards of the library suite: `libraries/conftest.py`'s
`--shard K/N`, by which CI's "Library tests" runs the suite on several
runners at once (#4024).

What it is for is that the shards together are the suite: a test in no shard
is a test CI never runs, and nothing says so. So each test must be in exactly
one shard, every xdist worker must cut the same way, and a shard spec that
cannot be read must stop the run rather than select nothing.

The conftest must also leave the checkout working. It is a module directly
under libraries/, so a pytest run over libraries/ writes its bytecode to
libraries/__pycache__, and uv's workspace takes every directory there for a
library.

The guards live in the CLI suite, which every pull request runs, rather than
among the library tests the option splits. They run pytest on a throwaway
suite, in this process but for the runs under xdist.
"""

import re
import tomllib
from pathlib import Path

import pytest


pytest_plugins = ["pytester"]

REPO_ROOT = Path(__file__).resolve().parents[3]
CONFTEST = REPO_ROOT / "libraries" / "conftest.py"

if not CONFTEST.is_file():
    pytest.skip(
        "repo-root libraries/conftest.py not available", allow_module_level=True
    )


#: The throwaway suite's modules and their numbers of tests: more than the
#: shards, fewer, and four modules of a single test.
SIZES = dict(big=11, three=3, two=2, one_a=1, one_b=1, one_c=1, one_d=1)


@pytest.fixture
def project(pytester) -> pytest.Pytester:
    pytester.makeconftest(CONFTEST.read_text())
    pytester.makepyfile(
        **{
            f"test_{name}": "\n".join(f"def test_{i}(): pass" for i in range(size))
            for name, size in SIZES.items()
        },
        # The parametrized form, which many of a module's tests take
        test_params="import pytest\n"
        "@pytest.mark.parametrize('n', range(7))\n"
        "def test_n(n): pass\n",
    )
    return pytester


def _collected(project: pytest.Pytester, *args: str) -> list[str]:
    result = project.runpytest("-p", "no:cacheprovider", "--collect-only", "-q", *args)
    assert result.ret == pytest.ExitCode.OK, result.outlines + result.errlines
    return [line for line in result.outlines if "::" in line]


@pytest.fixture
def suite(project) -> list[str]:
    tests = _collected(project)
    assert len(tests) == sum(SIZES.values()) + 7
    return tests


def _shards(project: pytest.Pytester, n: int) -> list[list[str]]:
    return [_collected(project, "--shard", f"{k}/{n}") for k in range(1, n + 1)]


@pytest.mark.parametrize("n", [1, 2, 3, 5])
def test_each_test_is_in_exactly_one_shard(project, suite, n):
    shards = _shards(project, n)
    assert sorted(test for shard in shards for test in shard) == sorted(suite)


@pytest.mark.parametrize("n", [2, 3])
def test_a_shard_takes_a_run_of_consecutive_tests_of_each_module(project, suite, n):
    modules = {test.split("::")[0] for test in suite}
    for shard in _shards(project, n):
        for module in modules:
            tests = [test for test in suite if test.startswith(f"{module}::")]
            taken = [i for i, test in enumerate(tests) if test in shard]
            if taken:
                assert taken == list(range(taken[0], taken[0] + len(taken)))
            # A module of at least as many tests as shards has some in each
            assert taken or len(tests) < n


def test_the_modules_of_a_single_test_spread_over_the_shards(project):
    ones = {f"test_{name}.py::test_0" for name in SIZES if name.startswith("one_")}
    assert [len(ones & set(shard)) for shard in _shards(project, 2)] == [2, 2]


def test_the_workers_of_a_shard_run_exactly_its_tests(project):
    """xdist's workers each collect and cut, and must cut alike: between them
    they run the shard and nothing else."""
    expected = _collected(project, "--shard", "1/3")
    result = project.runpytest_subprocess(
        "-p", "no:cacheprovider", "--shard", "1/3", "-n", "2", "-rA"
    )
    assert result.ret == pytest.ExitCode.OK, result.outlines + result.errlines
    ran = re.findall(r"^PASSED (\S+)", "\n".join(result.outlines), re.MULTILINE)
    assert sorted(ran) == sorted(expected)


def test_pandas_is_imported_before_the_workers_start(project):
    """xdist's main process imports the module of each warning a worker
    reports, in a thread per worker, and two threads importing pandas at once
    crash the run. So pandas must be there before the first worker is."""
    project.makepyfile(
        probe="import pathlib, sys, pytest\n"
        "@pytest.hookimpl(trylast=True)\n"
        "def pytest_xdist_setupnodes():\n"
        "    pathlib.Path('probe.txt').write_text(str('pandas' in sys.modules))\n"
    )
    result = project.runpytest_subprocess(
        "-p", "no:cacheprovider", "-p", "probe", "-n", "2"
    )
    assert result.ret == pytest.ExitCode.OK, result.outlines + result.errlines
    assert (project.path / "probe.txt").read_text() == "True"


@pytest.mark.parametrize("spec", ["0/2", "3/2", "two", "1/2/3"])
def test_a_shard_spec_that_cannot_be_read_stops_the_run(project, spec):
    result = project.runpytest("--collect-only", "-q", "--shard", spec)
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    assert any("--shard" in line for line in result.errlines)


def test_no_bytecode_folder_is_taken_for_a_workspace_member():
    """A member glob such as `libraries/*` takes every directory it matches
    for a library, and one with no pyproject.toml stops every `uv run` in the
    checkout. Where a module sits beside the libraries, as the conftest does,
    pytest writes a `__pycache__` there, which must be excluded."""
    pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    workspace = tomllib.loads(pyproject)["tool"]["uv"]["workspace"]
    beside = [
        member[: -len("/*")]
        for member in workspace["members"]
        if member.endswith("/*") and any((REPO_ROOT / member[:-2]).glob("*.py"))
    ]
    assert "libraries" in beside
    for parent in beside:
        assert f"{parent}/__pycache__" in workspace.get("exclude", [])
