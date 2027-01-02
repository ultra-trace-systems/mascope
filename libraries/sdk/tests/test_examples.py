"""
Hermetic tests for the bundled example notebooks: the intensity unit they
label their axes with, and the clustering of notebook 08.

No CI job runs the notebooks, so these read the code out of them: the axis
titles name no unit of their own, and ``height_unit``, which each notebook
carries a copy of, answers for the samples the server lists. The clustering
cells run on a small matrix.
"""

import ast
import json
from importlib.resources import files
from types import SimpleNamespace

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import pytest


NOTEBOOKS = {
    path.name: [
        "".join(cell["source"])
        for cell in json.loads(path.read_text(encoding="utf-8"))["cells"]
        if cell["cell_type"] == "code"
    ]
    for path in files("mascope_sdk.examples").iterdir()
    if path.name.endswith(".ipynb")
}

ORBITRAP = {"spectrum": "counts", "height": "counts", "area": "counts·m/z"}
TOF = {"spectrum": "ions/s", "height": "ions/s", "area": "ions/s·ns"}


def _height_unit_definitions(name: str) -> list[str]:
    """The source of each ``height_unit`` a notebook defines."""
    return [
        ast.unparse(node)
        for cell in NOTEBOOKS[name]
        for node in ast.parse(cell).body
        if isinstance(node, ast.FunctionDef) and node.name == "height_unit"
    ]


WITH_HEIGHT_UNIT = sorted(name for name in NOTEBOOKS if _height_unit_definitions(name))


def _height_unit(name: str, samples: pd.DataFrame) -> str:
    """What a notebook's ``height_unit`` answers for these listed samples."""
    asked = []

    def _list(**query: str) -> pd.DataFrame:
        asked.append(query)
        return samples

    scope = {"mascope": SimpleNamespace(samples=SimpleNamespace(list=_list))}
    (source,) = _height_unit_definitions(name)
    exec(source, scope)
    answer = scope["height_unit"]("a dataset", "a batch")
    assert asked == [{"dataset": "a dataset", "batches": "a batch"}]
    return answer


#: Each notebook's intensity axes, in order, as they read when its unit
#: variables hold ``[unit]``, ``[RI unit]`` and ``[no-RI unit]``.
INTENSITY_AXES = {
    "01": ["Intensity [unit]"],
    "02": ["Intensity [unit]"] * 3 + ["Intensity (mean) [unit]"],
    "03": ["Intensity [unit]"] * 2 + ["Intensity (mean) [unit]"],
    "05": ["Intensity [unit]"] * 2,
    "06": [
        "TIC [unit]",
        "Intensity [unit]",
        # A ratio of two intensities has no unit
        "Height / TIC",
        "RI Intensity [RI unit]",
        "Intensity [no-RI unit]",
        "Height / RI intensity",
    ],
    "07": [
        "Intensity [unit]",
        "Intensity (bg-subtracted) [unit]",
        "Intensity (mean across samples) [unit]",
    ],
    "08": ["Intensity [unit]"] * 2,
    "09": ["Intensity [unit]"] * 2
    + ["Mean intensity [unit]"] * 2
    + ["Mean height / TIC"],
}


def _nodes(name: str, kind: type) -> list:
    """A notebook's syntax nodes of one kind, in the order they are written."""
    return [
        node
        for cell in NOTEBOOKS[name]
        for node in sorted(
            (n for n in ast.walk(ast.parse(cell)) if isinstance(n, kind)),
            key=lambda n: (n.lineno, n.col_offset),
        )
    ]


def _axis_titles(name: str) -> list[str]:
    """A notebook's y-axis titles, rendered with its unit variables set."""
    titles = []
    for call in _nodes(name, ast.Call):
        titles += [kw.value for kw in call.keywords if kw.arg == "yaxis_title"]
        if ast.unparse(call.func) == "plt.ylabel":
            titles.append(call.args[0])
    scope = {
        # Notebook 01 writes the brackets in the title itself
        "unit": "unit" if name.startswith("01") else " [unit]",
        "ri_unit": " [RI unit]",
        "no_ri_unit": " [no-RI unit]",
    }
    return [eval(ast.unparse(title), dict(scope)) for title in titles]


@pytest.mark.parametrize("name", sorted(NOTEBOOKS))
def test_no_notebook_spells_a_unit(name):
    """An intensity's unit is its instrument's, so no notebook may name one."""
    code = "\n".join(NOTEBOOKS[name])
    for unit in ("cps", "[counts", "[ions"):
        # height_unit's docstring gives one as its example
        assert unit not in code.replace('e.g. " [counts]"', "")


@pytest.mark.parametrize("number", sorted(INTENSITY_AXES))
def test_each_intensity_axis_carries_the_stated_unit(number):
    (name,) = (name for name in NOTEBOOKS if name.startswith(number))
    titles = [
        title
        for title in _axis_titles(name)
        if "intensity" in title.lower() or "TIC" in title
    ]
    assert titles == INTENSITY_AXES[number]


def test_the_spectrum_axis_reads_intensity_alone_when_no_unit_is_stated():
    (name,) = (name for name in NOTEBOOKS if name.startswith("01"))
    (title,) = (
        call.args[0]
        for call in _nodes(name, ast.Call)
        if ast.unparse(call.func) == "plt.ylabel" and "unit" in ast.unparse(call)
    )
    assert eval(ast.unparse(title), {"unit": None}) == "Intensity"


def test_the_normalisation_summaries_carry_the_unit():
    (name,) = (name for name in NOTEBOOKS if name.startswith("06"))
    endings = [
        ast.unparse(node.values[-1].value)
        for node in _nodes(name, ast.JoinedStr)
        if "std " in ast.unparse(node)
    ]
    assert endings == ["unit", "ri_unit"]


@pytest.mark.parametrize(
    ("number", "listing", "stated", "older"),
    [("01", "samples", "counts", None), ("05", "sample_list", " [counts]", "")],
)
def test_a_single_sample_notebook_reads_its_own_quantity(
    number, listing, stated, older
):
    """Notebook 01 draws a spectrum, 05 a sample's peak heights."""
    (name,) = (name for name in NOTEBOOKS if name.startswith(number))
    wanted = {"sample", "stated", "unit"}
    lines = [
        ast.unparse(node)
        for node in _nodes(name, ast.Assign)
        if {ast.unparse(target) for target in node.targets} <= wanted
    ]
    quantity = {"01": "spectrum", "05": "height"}[number]
    row = {"sample_item_id": "sample-1"}
    for units, answer in [
        ({"intensity_units": {quantity: "counts"}}, stated),
        ({}, older),
    ]:
        scope = {listing: pd.DataFrame([row | units])}
        exec("\n".join(lines), scope)
        assert scope["unit"] == answer


def test_the_batch_notebooks_ask_for_the_unit():
    assert [name[:2] for name in WITH_HEIGHT_UNIT] == [
        "02",
        "03",
        "06",
        "07",
        "08",
        "09",
    ]


def test_each_unit_is_asked_for_the_batch_it_labels():
    asked = {
        name[:2]: [
            ast.unparse(node)
            for node in _nodes(name, ast.Assign)
            if ast.unparse(node.value).startswith("height_unit(")
        ]
        for name in WITH_HEIGHT_UNIT
    }
    plain = ["unit = height_unit(dataset, batches)"]
    assert asked == {
        "02": plain,
        "03": plain,
        "06": [
            *plain,
            "ri_unit = height_unit(dataset_name, ri_batch)",
            "no_ri_unit = height_unit(dataset_name, no_ri_batch)",
        ],
        "07": plain,
        "08": plain,
        "09": ["unit = height_unit(dataset, batch)"],
    }


@pytest.mark.parametrize("name", WITH_HEIGHT_UNIT)
@pytest.mark.parametrize(
    ("stated", "label"),
    [
        ([ORBITRAP, ORBITRAP], " [counts]"),
        ([TOF], " [ions/s]"),
        ([ORBITRAP, TOF], ""),
        # An instrument type with no known unit, and a sample without the field
        ([{"height": None}], ""),
        ([ORBITRAP, {"height": None}], ""),
        ([ORBITRAP, None], ""),
    ],
)
def test_height_unit_is_what_every_sample_states(name, stated, label):
    samples = pd.DataFrame({"sample_item_id": range(len(stated))})
    samples["intensity_units"] = stated
    assert _height_unit(name, samples) == label


@pytest.mark.parametrize("name", WITH_HEIGHT_UNIT)
def test_height_unit_is_empty_for_an_older_server(name):
    """A release from before the field lists samples without it."""
    samples = pd.DataFrame({"sample_item_id": ["sample-1"]})
    assert _height_unit(name, samples) == ""


def test_the_clustering_runs_on_a_correlation_matrix(monkeypatch):
    """Pandas 3 hands out read-only views, and the cells zero a diagonal."""
    shown = []
    monkeypatch.setattr(go.Figure, "show", lambda figure: shown.append(figure))
    (name,) = (name for name in NOTEBOOKS if name.startswith("08"))
    cells = [cell for cell in NOTEBOOKS[name] if "dist_matrix" in cell]
    values = np.random.default_rng(0).random((8, 4))
    # A bin in too few samples has no correlation, not even with itself
    values[2:, 3] = np.nan
    scope = {
        "np": np,
        "min_periods": 3,
        "intensity_matrix": pd.DataFrame(values),
        "bin_mz": pd.Series([100.0, 101.0, 102.0, 103.0]),
        "bin_labels": pd.DataFrame({"target_ion_formula": []}),
    }
    for cell in cells:
        exec(cell, scope)
    assert not np.diagonal(scope["dist_matrix"]).any()
    # Four bins join in three merges, each drawn as one trace
    assert len(scope["Z"]) == 3
    (dendrogram,) = shown
    assert len(dendrogram.data) == 3
