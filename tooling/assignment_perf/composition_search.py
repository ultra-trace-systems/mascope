"""What one composition search costs, by mass and by element box.

Runs the library's search of a single m/z
(``mascope_tools.composition.composition_search.find_compositions``) as the
backend's composition search calls it, and prints for each point the nodes its
enumeration visits and the seconds it takes. It needs no database, no server
and no data:

    uv run python tooling/assignment_perf/composition_search.py

Two sweeps (MAS-1908):

- ``mass``: the search's default element box, from m/z 100 to 1000;
- ``box``: boxes growing from the default one to a wide one, each holding the
  one before it, at a fixed m/z (``--box-mz``).

``--box`` with ``--mz`` measures points of your own instead of the sweeps.

A node is one call of ``walk`` in ``mascope_tools.composition.grid._enumerate``:
one partial composition, or at the last element one run of its counts. They are
counted in the library's own code with ``sys.monitoring``, in a run apart from
the timed ones, so that the counting is not in the seconds.

Each point is run ``--repeats`` times and the fastest is reported, each run in
a process of its own, one at a time. A run past ``--cap`` seconds is stopped.
The cap belongs to this measurement, not to the search: a point no timed run
finished reads ``capped``, never a time. Counting slows the walk, so a counted
run is given ``COUNT_CAP_FACTOR`` times the cap; one stopped even so gives the
nodes visited until then, written ``>N``. A run whose process dies is run again,
and the table's ``crashes`` column counts them.
"""

import argparse
import json
import os
import platform
import signal
import subprocess
import sys
import time


# The backend's defaults (`ChemInfoConfig.DEFAULT_FORMULA_RANGE` and
# `DEFAULT_MZ_PRECISION`), copied rather than imported: the boxes below grow
# from this very box, and would not if the default changed under them.
DEFAULT_BOX = "C0-80 H0-160 O0-50 N0-20"
DEFAULT_PPM = 3.0

MASS_SWEEP = tuple(float(mz) for mz in range(100, 1001, 100))

# Each box holds the one before it, so nodes can only grow down the list: new
# elements first, then the counts of the default box's own.
BOX_SWEEP = (
    DEFAULT_BOX,
    "C0-80 H0-160 O0-50 N0-20 S0-2",
    "C0-80 H0-160 O0-50 N0-20 S0-2 P0-2",
    "C0-80 H0-160 O0-50 N0-20 S0-5 P0-5",
    "C0-80 H0-160 O0-50 N0-20 S0-10 P0-10",
    "C0-80 H0-160 O0-50 N0-20 S0-20 P0-20",
    "C0-80 H0-160 O0-50 N0-20 S0-50 P0-50",
    "C0-80 H0-160 O0-50 N0-50 S0-50 P0-50",
    "C0-80 H0-160 O0-50 N0-100 S0-50 P0-50",
    "C0-200 H0-400 O0-100 N0-100 S0-50 P0-50",
)

# How much longer than a timed run a counted one may take, so that a point
# finishing just inside the cap still gets its exact count.
COUNT_CAP_FACTOR = 3

# Crashed runs allowed per point before it is given up.
MAX_CRASHES = 5


class Capped(Exception):
    """The run reached the measurement's time cap."""


def run_once(job: dict) -> dict:
    """Run one search in this process, timed or counted.

    :param job: ``mz``, ``box``, ``ppm``, ``ionizations``, ``cap`` (seconds)
        and ``count`` (count the nodes instead of timing a clean run).
    :return: ``capped``, ``seconds``, ``nodes`` (None in a timed run) and
        ``readings``, the compositions returned (None in a capped run).
    """
    from mascope_tools.composition import grid
    from mascope_tools.composition.composition_search import find_compositions
    from mascope_tools.composition.models import CompositionSearchConfig

    # As the backend's search builds it (`retrieve_compositions_by_mz`).
    config = CompositionSearchConfig(
        ionizations=job["ionizations"],
        mass_range_ppm=job["ppm"],
        element_count_ranges=job["box"],
        use_unsaturation=True,
        min_unsaturation=-1000.0,
        max_unsaturation=10000.0,
        max_result_rows=1000,
    )

    nodes = 0
    if job["count"]:
        # `walk` is a closure, so its code object is a constant of the function
        # that defines it.
        (walk,) = (
            const
            for const in grid._enumerate.__code__.co_consts
            if getattr(const, "co_name", None) == "walk"
        )

        def visited(_code, _offset) -> None:
            nonlocal nodes
            nodes += 1

        monitoring = sys.monitoring
        monitoring.use_tool_id(monitoring.PROFILER_ID, "composition_search")
        monitoring.register_callback(
            monitoring.PROFILER_ID, monitoring.events.PY_START, visited
        )
        monitoring.set_local_events(
            monitoring.PROFILER_ID, walk, monitoring.events.PY_START
        )

    def stop(_signum, _frame) -> None:
        raise Capped

    signal.signal(signal.SIGALRM, stop)
    readings = None
    capped = False
    started = time.perf_counter()
    try:
        signal.setitimer(signal.ITIMER_REAL, job["cap"])
        readings = len(find_compositions(job["mz"], config))
        signal.setitimer(signal.ITIMER_REAL, 0)
    except Capped:
        capped = True
    seconds = time.perf_counter() - started
    return {
        "capped": capped,
        "seconds": seconds,
        "nodes": nodes if job["count"] else None,
        "readings": readings,
    }


def run_apart(job: dict) -> tuple[dict | None, int]:
    """Run one search in a process of its own, again when that process dies.

    :return: The run, or None when every try crashed, and how many crashed.
    """
    for crashes in range(MAX_CRASHES):
        child = subprocess.run(
            [sys.executable, __file__, "--run-once", json.dumps(job)],
            capture_output=True,
            text=True,
        )
        if child.returncode == 0:
            return json.loads(child.stdout), crashes
        print(
            f"crashed (exit {child.returncode}): {job}\n{child.stderr[-2000:]}",
            file=sys.stderr,
        )
    return None, MAX_CRASHES


def measure(mz: float, box: str, args: argparse.Namespace) -> dict:
    """Measure one point: the timed runs, then the counted one.

    :return: The point with ``seconds``, the timed runs' (None for a capped
        one), ``nodes``, ``nodes_capped``, ``readings`` and ``crashes``.
    """
    job = {
        "mz": mz,
        "box": box,
        "ppm": args.ppm,
        "ionizations": args.ionizations,
        "cap": args.cap,
        "count": False,
    }
    runs = [run_apart(job) for _ in range(args.repeats)]
    counted, count_crashes = run_apart(
        job | {"count": True, "cap": args.cap * COUNT_CAP_FACTOR}
    )
    timed = [run for run, _ in runs if run is not None]
    return {
        "mz": mz,
        "box": box,
        "seconds": [None if run["capped"] else run["seconds"] for run in timed],
        "nodes": None if counted is None else counted["nodes"],
        "nodes_capped": counted is not None and counted["capped"],
        "readings": next(
            (run["readings"] for run in timed if run["readings"] is not None), None
        ),
        "crashes": count_crashes + sum(crashes for _, crashes in runs),
    }


def row(point: dict, cap: float) -> str:
    """One point as a row of the Markdown table."""
    finished = [seconds for seconds in point["seconds"] if seconds is not None]
    if finished:
        seconds = f"{min(finished):.3f}"
    elif point["seconds"]:
        seconds = f"capped ({cap:g} s)"
    else:
        seconds = "crashed"
    if point["nodes"] is None:
        nodes = "crashed"
    else:
        nodes = f"{'>' if point['nodes_capped'] else ''}{point['nodes']:,}"
    readings = "-" if point["readings"] is None else point["readings"]
    return (
        f"| {point['mz']:g} | {point['box']} | {nodes} | {seconds} "
        f"| {readings} | {point['crashes']} |"
    )


def machine() -> str:
    """The processor and the Python, without the host's name."""
    model = platform.processor() or platform.machine()
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as cpuinfo:
            model = next(
                line.split(":", 1)[1].strip()
                for line in cpuinfo
                if line.startswith("model name")
            )
    except (OSError, StopIteration):
        pass
    return f"{model}, {os.cpu_count()} threads, Python {platform.python_version()}"


def commit() -> str:
    """The checkout's commit, marked when its files were changed."""
    described = subprocess.run(
        ["git", "describe", "--always", "--dirty", "--abbrev=12", "--exclude=*"],
        cwd=os.path.dirname(os.path.abspath(__file__)),
        capture_output=True,
        text=True,
    )
    return described.stdout.strip() or "unknown"


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--sweep", choices=("mass", "box", "both"), default="both")
    parser.add_argument("--box-mz", type=float, default=900.0)
    parser.add_argument("--box", action="append", help="a box of your own")
    parser.add_argument("--mz", type=float, action="append", help="its m/z")
    parser.add_argument("--ppm", type=float, default=DEFAULT_PPM)
    parser.add_argument(
        "--ionizations", default="[M+H]+", help="comma-separated mechanisms"
    )
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--cap", type=float, default=20.0, help="seconds per run")
    parser.add_argument("--json", help="also write every run to this file")
    parser.add_argument("--run-once", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.run_once:
        print(json.dumps(run_once(json.loads(args.run_once))))
        return
    if bool(args.box) != bool(args.mz):
        parser.error("--box and --mz go together")
    if args.repeats < 1 or args.cap <= 0:
        parser.error("--repeats and --cap must be positive")

    if args.box:
        sweeps = {"points": [(mz, box) for box in args.box for mz in args.mz]}
    else:
        sweeps = {
            "mass": [(mz, DEFAULT_BOX) for mz in MASS_SWEEP],
            "box": [(args.box_mz, box) for box in BOX_SWEEP],
        }
        if args.sweep != "both":
            sweeps = {args.sweep: sweeps[args.sweep]}

    print(f"Commit {commit()}. {machine()}.")
    print(
        f"{args.ionizations}, {args.ppm:g} ppm; fastest of {args.repeats}, "
        f"each run capped at {args.cap:g} s."
    )
    measured = {}
    for name, points in sweeps.items():
        print(f"\n**{name}**\n")
        print("| m/z | element box | nodes | seconds | readings | crashes |")
        print("|---|---|---|---|---|---|", flush=True)
        measured[name] = []
        for mz, box in points:
            point = measure(mz, box, args)
            measured[name].append(point)
            print(row(point, args.cap), flush=True)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as out:
            json.dump(measured, out, indent=1)


if __name__ == "__main__":
    main()
