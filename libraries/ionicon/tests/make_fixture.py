"""
Trim an IoniTOF ``.h5`` file to its first few cycles, for a committed fixture.

    uv run python libraries/ionicon/tests/make_fixture.py SOURCE.h5 OUT.h5 [--cycles 5]

Made for ``test_files/zenodo13869976_test3_7_5cycles.h5`` (that folder's
``README.md`` says where the source comes from and under which licence). Every
group, dataset and attribute of the source is copied, attributes with their
stored types. A per-cycle dataset, one row per cycle, keeps only its first
``--cycles`` rows and all its columns, so the spectra keep every time bin. Every
other dataset is copied whole. Each dataset of ``COMPRESS_FROM`` bytes or more
is written chunked, with gzip level 9 and the shuffle filter; a smaller one,
such as a peak's two ``borders``, is written as it is, since a chunk index costs
it more than gzip saves.

The per-cycle datasets are those the file's layout keeps per cycle:
``SPECdata/*``, ``AddTraces/*/Data``,
``PROCESSED/MassCalibration/ParametersData`` and ``PROCESSED/TraceData/*Data``.
One of them is trimmed only when its first axis is as long as the file's cycle
count (the rows of ``SPECdata/Times``): ``PROCESSED/TraceData/PeakTableData``
matches the name but holds one row per peak, and is copied whole.

One dataset is left out: ``PROCESSED/AverageSpectrum/AverageSpectrum``, the
authors' average of every cycle of the source, each put on their common
``MassAxis`` first. It is not the kept cycles' average, and no trim makes it
one; 580,001 float64 of it take 3.7 MB compressed, twice the fixture's budget.
Its ``MassAxis`` is kept.
"""

import argparse
import fnmatch
from pathlib import Path

import h5py


PER_CYCLE = (
    "SPECdata/*",
    "AddTraces/*/Data",
    "PROCESSED/MassCalibration/ParametersData",
    "PROCESSED/TraceData/*Data",
)
LEFT_OUT = ("PROCESSED/AverageSpectrum/AverageSpectrum",)
DEFAULT_CYCLES = 5
COMPRESS_FROM = 4096


def is_per_cycle(path: str, shape: tuple[int, ...], n_cycles: int) -> bool:
    """Whether the dataset at ``path`` holds one row per cycle."""
    matched = any(fnmatch.fnmatchcase(path, pattern) for pattern in PER_CYCLE)
    return matched and len(shape) >= 1 and shape[0] == n_cycles


def copy_attrs(src: h5py.AttributeManager, dst: h5py.AttributeManager) -> None:
    """Copy every attribute with the type and shape it is stored with, so a
    fixed-length ``S256`` string stays one and is not rewritten at its length."""
    for name in src:
        attr = src.get_id(name)
        dst.create(name, src[name], shape=attr.shape, dtype=attr.dtype)


def _chunks(shape: tuple[int, ...], per_cycle: bool) -> tuple[int, ...] | bool:
    if per_cycle:
        # One row a chunk, as IoniTOF writes the spectra: a reader takes a
        # cycle by decompressing one chunk.
        return (1, *shape[1:])
    return True


def copy_dataset(
    src: h5py.Dataset, dst: h5py.Group, name: str, rows: int | None
) -> None:
    """Copy ``src`` as ``dst[name]``, its first ``rows`` rows when given."""
    data = src[()] if rows is None else src[:rows]
    kwargs: dict = {}
    if data.nbytes >= COMPRESS_FROM:
        kwargs = {
            "compression": "gzip",
            "compression_opts": 9,
            "shuffle": True,
            "chunks": _chunks(data.shape, rows is not None),
        }
        if src.maxshape != src.shape:
            kwargs["maxshape"] = src.maxshape
    out = dst.create_dataset(name, data=data, dtype=src.dtype, **kwargs)
    copy_attrs(src.attrs, out.attrs)


def trim(source: Path, out: Path, cycles: int = DEFAULT_CYCLES) -> None:
    """Write ``out`` as ``source`` trimmed to its first ``cycles`` cycles."""
    with h5py.File(source, "r") as src, h5py.File(out, "w") as dst:
        n_cycles = src["SPECdata/Times"].shape[0]
        if cycles > n_cycles:
            raise SystemExit(f"{source} has {n_cycles} cycles, fewer than {cycles}")
        copy_attrs(src.attrs, dst.attrs)

        def visit(path: str, obj) -> None:
            if isinstance(obj, h5py.Group):
                copy_attrs(obj.attrs, dst.require_group(path).attrs)
                return
            if path in LEFT_OUT:
                return
            parent, _, name = path.rpartition("/")
            group = dst.require_group(parent) if parent else dst
            rows = cycles if is_per_cycle(path, obj.shape, n_cycles) else None
            copy_dataset(obj, group, name, rows)

        src.visititems(visit)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--cycles", type=int, default=DEFAULT_CYCLES)
    args = parser.parse_args()
    trim(args.source, args.out, args.cycles)


if __name__ == "__main__":
    main()
