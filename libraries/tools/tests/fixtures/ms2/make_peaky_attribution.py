"""Write peaky_attribution.json: peaky's attribution of its public MS2 fixtures.

Not a test, and not run by one: the generator of the golden that
``test_ms2_attribute.py`` reads, kept so the golden can be remade. It needs a
peaky checkout (https://github.com/ultra-trace-systems/peaky; the golden was
made at main aa119ac, as ``peaky_readings.json`` and ``peaky_hygiene.json``)
whose dependencies are installed, which this repository's environment provides:

    uv run python libraries/tools/tests/fixtures/ms2/make_peaky_attribution.py \
        <peaky checkout> libraries/tools/tests/fixtures/ms2/peaky_attribution.json

The windows are those of ``make_peaky_hygiene.py``, whose golden holds their
spectra (peaky's three public fixtures, read against the window ions peaky's
own tests name, and the exploratory file's 179.1069 window in the S/N-3
spectra). ``peaky ms2 analyze`` reads each window; the golden holds, per window
it analysed, the spectra of its breakdown in energy order, the MS1 window
shares it gave the attribution (captured at the call), and its fragments
(candidates, call, basis, weights, weight source, excluded) and branching rows,
in peaky's notation, the weights at full precision.
"""

import json
import math
import sys
from pathlib import Path

import numpy as np


peaky_root = Path(sys.argv[1])
out_path = Path(sys.argv[2])
sys.path.insert(0, str(peaky_root))
from peaky.ms2 import analyze as AN  # noqa: E402
from peaky.ms2 import attribute as AT  # noqa: E402
from peaky.ms2 import sources as S  # noqa: E402


FIX = peaky_root / "tests" / "fixtures" / "ms2"
NAN = float("nan")
#: the window ions peaky's tests name (test_ms2_breakdown.py's MT_IONS and
#: NH4_IONS, test_ms2_replicates.py's 179 window)
MT_IONS = ("C10H17+", "C10H20^N+", "C10H19O+")
NH4_IONS = (
    "C7H6NS+",
    "C4H10NS2+",
    "C8H10NO+",
    "C4H10^NO4+",
    "C8H9O2+",
    "C5H14^NO3+",
    "C6H18^NO2+",
    "C9H14^N+",
    "C11H13O+",
    "C11H15O2+",
    "C11H16^NO+",
    "C11H18^NO2+",
    "C12H21O2+",
    "C12H22^NO2+",
    "C8H28^NO4Si4+",
)
X179_IONS = ("C11H15O2+", "C11H16^NO+")


def _load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def _tables(stem):
    """What `ms2 extract` builds for a fixture (peaky's tests' `_tables`)."""
    cent = _load(f"{stem}_centroids.json")
    p = FIX / f"{stem}_summary.json"
    summ = _load(p.name) if p.exists() else None
    spectra = S.spectra_table("S", cent, summ)
    parents = S.parents_table("S", cent, summ)
    width = (summ or {}).get("isolation_width")
    window = (
        S.window_table(
            "S", _load(f"{stem}_ms1.json"), sorted(set(parents["parent_mz"])), width
        )
        if width
        else S._frame({}, S.WINDOW_COLUMNS)
    )
    return AN.RunTables(
        spectra=spectra,
        parents=parents,
        window=window,
        manifest={"sample_id": "S", "parameters": {"isolation_width_used": width}},
    )


def _x179():
    """The exploratory file's 179.1069 window in the S/N-3 spectra (peaky's
    tests/test_ms2_replicates.py `_x179`)."""
    cen = _load("ms2_nh4_exploratory_179_sn3.json")
    summ = _load("ms2_nh4_exploratory_summary.json")
    summ = {
        **summ,
        "parent_peaks": [179.1069],
        "groups": [
            g for g in summ["groups"] if np.isclose(g["parent_peak_mz"], 179.1069)
        ],
    }
    par = S.parents_table("S", cen, summ)
    win = S.window_table(
        "S",
        _load("ms2_nh4_exploratory_ms1.json"),
        [179.1069],
        summ["isolation_width"],
    )
    return AN.RunTables(
        spectra=S.spectra_table("S", cen, summ),
        parents=par,
        window=win,
        manifest={
            "sample_id": "S",
            "parameters": {"isolation_width_used": summ["isolation_width"]},
        },
    )


def _ions(*formulas):
    return AN.collect_ions((f, NAN, AN.ion_mz(f)) for f in formulas)


def _num(x):
    x = float(x)
    return None if math.isnan(x) else round(x, 9)


# the MS1 shares analyze_window gives the attribution, captured at the call
calls = []
_attribute = AT.attribute_fragments


def _capture(ion_int, frag_int, tic, candidates, ms1_shares=None, shared=None):
    att = _attribute(ion_int, frag_int, tic, candidates, ms1_shares, shared=shared)
    weights = dict(zip(att["key"], att["weights"]))
    calls.append((list(frag_int.index), dict(ms1_shares or {}), weights))
    return att


AT.attribute_fragments = _capture

out = {"windows": []}
for stem, t, ions in (
    ("ms2_nh4_exploratory", _tables("ms2_nh4_exploratory"), NH4_IONS),
    ("ms2_monoterpene_a", _tables("ms2_monoterpene_a"), MT_IONS),
    ("ms2_monoterpene_b", _tables("ms2_monoterpene_b"), ("C10H17+",)),
    ("ms2_nh4_exploratory_179_sn3", _x179(), X179_IONS),
):
    calls.clear()
    res = AN.analyze_run(t, _ions(*ions))
    analysed = [w for w in res.windows if w.status == "analysed"]
    assert len(calls) == len(analysed), stem
    for w, (spectra, shares, weights) in zip(analysed, calls):
        assert list(dict.fromkeys(w.roles["spectrum"])) == spectra, (stem, w.parent_mz)
        fr = res.fragments[res.fragments["parent_mz"] == w.parent_mz]
        br = res.branching[res.branching["parent_mz"] == w.parent_mz]
        out["windows"].append(
            {
                "fixture": stem,
                "parent_mz": float(w.parent_mz),
                "window_ions": [w.target] + list(w.co_isolates),
                "spectra": spectra,
                "ms1_shares": {k: _num(v) for k, v in shares.items()},
                "fragments": [
                    [
                        r.fragment,
                        r.candidates,
                        r.call,
                        r.basis,
                        {k: float(v) for k, v in weights[r.fragment].items()},
                        r.weight_source,
                        r.excluded,
                    ]
                    for r in fr.itertuples()
                ],
                "branching": [
                    [
                        r.spectrum,
                        r.ion,
                        r.fragment,
                        _num(r.weight),
                        _num(r.frag_gain),
                        _num(r.ion_loss),
                        _num(r.branching),
                    ]
                    for r in br.itertuples()
                ],
            }
        )
out_path.write_text(json.dumps(out, separators=(",", ":")) + "\n")
