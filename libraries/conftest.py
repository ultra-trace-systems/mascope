"""
Shards of the library suite: ``pytest libraries/ --shard K/N`` runs the K-th
of N parts of it, so that CI's "Library tests" runs the parts on runners of
their own, side by side (#4024).

One runner no longer fits the suite in the job's limit. On four workers it
took 12 to 15 minutes, by the runner's speed alone, and runs that passed
every test were cancelled. Nine tenths of that is the viz suite, so a job of
its own for the viz suite would only move the problem there.

Each test module is cut into N runs of consecutive tests, one per shard, and
which run a shard takes turns from one module to the next. Every test is in
exactly one shard. Consecutive, because a module's tests share its fixtures
and neighbouring tests tend to need the same ones, so a run builds each of
them about once per worker, where taking every N-th test would have every
shard build all of them. Turning, so that the modules of a test or two
spread over the shards instead of all landing in the first.

The cut depends on the collection alone: every xdist worker makes the same
one, and a shard is the same tests on every run of a commit.
"""

import pytest


_SHARD = pytest.StashKey[tuple[int, int] | None]()


def pytest_addoption(parser):
    parser.addoption(
        "--shard",
        metavar="K/N",
        default=None,
        help="Run the K-th of N shards of the collected tests (1 <= K <= N).",
    )


def _parse(spec: str) -> tuple[int, int]:
    try:
        k, n = (int(part) for part in spec.split("/"))
    except ValueError:
        raise pytest.UsageError(f"--shard takes K/N, as 1/3, not {spec!r}") from None
    if not 1 <= k <= n:
        raise pytest.UsageError(f"--shard {spec}: K must be from 1 to N")
    return k, n


def pytest_configure(config):
    spec = config.getoption("shard", default=None)
    config.stash[_SHARD] = _parse(spec) if spec else None


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    shard = config.stash.get(_SHARD, None)
    if shard is None:
        return
    k, n = shard
    modules: dict[object, list[pytest.Item]] = {}
    for item in items:
        modules.setdefault(item.path, []).append(item)
    kept = set()
    for index, tests in enumerate(modules.values()):
        # The module's runs are numbered 0 to n - 1, and shard k takes run
        # (k - 1 - index) mod n: a different run for each k.
        run = (k - 1 - index) % n
        size = len(tests)
        kept.update(id(item) for item in tests[size * run // n : size * (run + 1) // n])
    deselected = [item for item in items if id(item) not in kept]
    if deselected:
        config.hook.pytest_deselected(items=deselected)
        items[:] = [item for item in items if id(item) in kept]


@pytest.hookimpl(optionalhook=True)
def pytest_xdist_setupnodes():
    """Import pandas before xdist starts its workers.

    For each warning a worker reports, xdist's main process imports the module
    that defines the warning's class, in a thread per worker. The first
    warnings of two workers could then import pandas twice at once: one
    through ``pandas.errors``, which defines ``Pandas4Warning``, and one
    through a library of ours that imports pandas. Each thread found a
    half-imported pandas, and the run crashed with an ImportError that no test
    had caused.

    Optional, so that this conftest still loads where xdist is not installed.
    """
    import pandas  # noqa: F401
