"""MS2 co-isolate attribution, `mascope_tools.composition.ms2.attribute`: which
window ion made each fragment across a window's energies.

Ported from peaky (https://github.com/ultra-trace-systems/peaky, main at
aa119ac): the attribution tests of `tests/test_ms2_breakdown.py` (peaky PR 80,
and PR 84's share weights). Each test names the peaky test it ports, and the
numbers are peaky's; what those tests assert of survival, E50s and the ion
budget is `ms2.breakdown`'s (MAS-400) and left out here.

Measured cases are peaky's public fixtures: `fixtures/ms2/peaky_attribution.json`
(written by `fixtures/ms2/make_peaky_attribution.py` with peaky's own code)
holds peaky's calls, weights and branching for every window it analyses, read
here over the spectra of `fixtures/ms2/peaky_hygiene.json`. The rest is
synthetic exact-mass chemistry, read as the readings route reads a window:
`read_window` at `k_max` `LADDER_K`, then `ladder_gate`.
"""

import hashlib
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from mascope_tools.composition import ms2 as M
from mascope_tools.composition.ms2 import attribute as AT


FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ms2"
DOC = Path(__file__).resolve().parents[1] / "docs" / "ms2.md"
NAN = float("nan")
_HYGIENE = json.loads((FIXTURES / "peaky_hygiene.json").read_text(encoding="utf-8"))
_PEAKY = json.loads((FIXTURES / "peaky_attribution.json").read_text(encoding="utf-8"))

#: the fragile target and a robust co-isolate (peaky's X, Y)
X, Y = "C10H20[15N]+", "C10H19O+"
NCE = (1, 10, 20, 30)
X_I = (1000.0, 700.0, 400.0, 100.0)
Y_I = (1000.0, 1000.0, 800.0, 400.0)
#: an organonitrate under the 15N reagent (14N + 15N) and a CHO co-isolate 15
#: mDa above it. C4H8[15N]N+ (the target's only) and C5H9O+ (either's) lie
#: 0.443 mDa apart, 5.2 ppm at m/z 85.
ON, ON_CO = "C10H21[15N]NO5+", "C15H22O3+"
ON_KEY = "C4H8[15N]N+ | C5H9O+"


def _mz(ion) -> float:
    return M.ion_mz(ion) if isinstance(ion, str) else float(ion)


def _key(parent: str, nce: float) -> str:
    return f"{round(_mz(parent), 4):.4f}@hcd{nce:.2f}"


def _window(parent: str, steps, *, resolution=None) -> dict:
    """One window's spectra from (nce, {ion or m/z: intensity}) steps, keyed as
    Mascope keys a group; every peak reports `resolution` when given."""
    out = {}
    for nce, peaks in steps:
        d = {
            "mz": [_mz(k) for k in peaks],
            "intensity": [float(v) for v in peaks.values()],
        }
        if resolution is not None:
            d["resolution"] = [float(resolution)] * len(peaks)
        out[_key(parent, nce)] = d
    return out


def _readings(parent: str, steps, ions, *, tolerance=M.DEFAULT_TOLERANCE, **kw):
    spectra = _window(parent, steps, **kw)
    rows = M.read_window(
        spectra, {i: i for i in ions}, k_max=M.LADDER_K, tolerance=tolerance
    )
    return M.ladder_gate(rows), list(spectra)


def _run(parent: str, steps, ions, ms1=None, *, tolerance=M.DEFAULT_TOLERANCE, **kw):
    """A window read as the readings route reads one, then attributed; the
    first ion is the target."""
    rows, spectra = _readings(parent, steps, ions, tolerance=tolerance, **kw)
    return M.attribute_window(
        rows, spectra, list(ions), ms1_shares=ms1, tolerance=tolerance
    )


def _frags(w) -> pd.DataFrame:
    return w.fragments.set_index("key")


def _sums(w, ion: str) -> tuple[list[float], list[float], list[float]]:
    """An ion's branching sum, products' gain and loss at each energy above the
    lowest (NaN where it has no row or no ratio), as the breakdown sums them."""
    b = w.branching[w.branching["ion"] == ion]
    sums, gains, losses = [], [], []
    for spec in w.spectra[1:]:
        g = b[b["spectrum"] == spec]
        sums.append(g["branching"].sum(min_count=1) if len(g) else NAN)
        gains.append(g["frag_gain"].sum(min_count=1) if len(g) else NAN)
        losses.append(g["ion_loss"].iloc[0] if len(g) else NAN)
    return sums, gains, losses


def _assert_same_sums(a, b, ion: str) -> None:
    """Two windows give an ion the same branching sums, gains and losses."""
    np.testing.assert_allclose(np.array(_sums(a, ion)), np.array(_sums(b, ion)))


def _flags(w, ion: str) -> list[bool]:
    """The mass-balance flag of an ion at every energy (the lowest: False)."""
    _, gains, losses = _sums(w, ion)
    return [False] + [M.branching_breach(g, ls) for g, ls in zip(gains, losses)]


def _mixture():
    """X loses dX and makes C10H17+ (0.5 dX; Y could make it too, -H2O),
    C5H10[15N]+ (0.3 dX, X only) and C6H9+ (0.2 dX; Y too). Y loses dY and
    makes C6H9O+ (Y only). C7H11+ (either) is in-source and constant; m/z 120.5
    is read by nothing. The TIC is constant (2080)."""
    steps = []
    for e, x, y in zip(NCE, X_I, Y_I):
        dx, dy = 1000 - x, 1000 - y
        peaks = {X: x, Y: y, "C7H11+": 50.0, 120.5: 30.0}
        for f, v in (
            ("C10H17+", 0.5 * dx),
            ("C5H10[15N]+", 0.3 * dx),
            ("C6H9+", 0.2 * dx),
            ("C6H9O+", dy),
        ):
            if v > 0:
                peaks[f] = v
        steps.append((e, peaks))
    return steps


# ------------------------------------------------------ synthetic windows ----
def test_two_precursor_mixture_with_known_branching():
    """peaky: test_two_precursor_mixture_with_known_branching (the attribution
    and the branching; its survival and E50s are ms2.breakdown's)."""
    w = _run(X, _mixture(), (X, Y))
    fr = _frags(w)
    # composition: one candidate each
    assert tuple(fr.loc["C5H10[15N]+", ["call", "basis"]]) == (X, "composition")
    assert tuple(fr.loc["C6H9O+", ["call", "basis"]]) == (Y, "composition")
    # the intact test: Y is still 100 % of itself where C10H17+ / C6H9+ appear
    for f in ("C10H17+", "C6H9+"):
        assert tuple(fr.loc[f, ["call", "basis", "excluded"]]) == (
            X,
            "intact test",
            Y,
        ), f
        assert fr.loc[f, "weights"] == {X: 1.0, Y: 0.0}
        assert fr.loc[f, "weight_source"] == "intact test"
    # in-source: no test, shares of the lowest-energy survivors (1000 : 1000)
    z = fr.loc["C7H11+"]
    assert (z["call"], z["weight_source"]) == ("ambiguous", "ms2 survivors")
    assert z["weights"] == {X: 0.5, Y: 0.5}
    assert z["test_note"].startswith("present at the lowest energy")
    # branching: X gives 0.5 + 0.3 + 0.2 of what it loses, Y all of it
    bx, _, _ = _sums(w, X)
    by, _, _ = _sums(w, Y)
    assert np.allclose(bx, 1.0)
    assert math.isnan(by[0]) and np.allclose(by[1:], 1.0)
    assert (w.branching["branching"].dropna() <= 1 + 1e-9).all()
    assert not any(_flags(w, X)) and not any(_flags(w, Y))
    br = w.branching[
        (w.branching["ion"] == X) & (w.branching["spectrum"] == w.spectra[2])
    ]
    assert dict(zip(br["key"], br["branching"].round(9))) == {
        "C10H17+": 0.5,
        "C5H10[15N]+": 0.3,
        "C6H9+": 0.2,
        "C7H11+": 0.0,
    }
    # the TIC and the budget's inputs
    assert np.allclose(w.tic, 2080) and tuple(w.tic.index) == w.spectra
    assert list(w.ion_int[X]) == list(X_I) and list(w.ion_int[Y]) == list(Y_I)
    assert (w.ion_n == 1).all().all()
    assert set(w.roles.loc[w.roles["role"] == "unexplained", "mz"].round(1)) == {120.5}
    # the losses follow the candidates, in window order
    assert fr.loc["C10H17+", "losses"] == f"{X}: H3[15N]; {Y}: H2O"
    assert fr.loc["C10H17+", "mz_theo"] == pytest.approx(_mz("C10H17+"))
    assert fr.loc["C10H17+", "mz"] == pytest.approx(_mz("C10H17+"), abs=1e-9)
    assert fr.loc["C10H17+", "compositions"] == "C10H17+"
    assert w.weights["C7H11+"] == {X: 0.5, Y: 0.5}
    assert w.absent == () and w.candidates["C6H9O+"] == (Y,)


def _assert_same_window(a, b) -> None:
    """Two attributions of one window agree in every table they hand out."""
    assert a.spectra == b.spectra and a.absent == b.absent
    assert a.candidates == b.candidates
    for name in ("fragments", "branching", "roles", "ion_int", "frag_int", "ion_n"):
        pd.testing.assert_frame_equal(getattr(a, name), getattr(b, name), obj=name)
    pd.testing.assert_series_equal(a.tic, b.tic)


@pytest.mark.parametrize("where", [0, 2, 4])
def test_a_spectrum_with_no_peaks_is_no_energy_of_the_window(where):
    """A key with no readings had no peaks: it measured nothing and is left out
    (peaky's ``_window_parents``), first, in the middle or last. Kept as the
    lowest energy, it would be the row the intact test, the split and the
    branching read: the mixture's intact-test calls would turn ambiguous and
    every branching row NaN."""
    rows, specs = _readings(X, _mixture(), (X, Y))
    ms1 = {X: 0.5, Y: 0.5}
    want = M.attribute_window(rows, specs, [X, Y], ms1_shares=ms1)
    keys = [*specs]
    keys.insert(where, _key(X, 5.0))
    got = M.attribute_window(rows, keys, [X, Y], ms1_shares=ms1)
    assert got.spectra == tuple(specs)
    _assert_same_window(got, want)
    assert _frags(got).loc["C10H17+", "basis"] == "intact test"
    assert not got.branching["branching"].isna().all()
    # read from a spectrum that holds no peak, as the route reads one
    steps = _mixture()
    steps.insert(where, (5.0, {}))
    rows, keys = _readings(X, steps, (X, Y))
    assert len(keys) == len(specs) + 1
    _assert_same_window(M.attribute_window(rows, keys, [X, Y], ms1_shares=ms1), want)
    # no spectrum measured anything: an empty window, no row anywhere
    w = M.attribute_window([], keys, [X, Y], ms1_shares=ms1)
    assert w.spectra == () and w.fragments.empty and w.branching.empty
    assert w.tic.empty and w.ion_int.empty


def test_the_guard_withdraws_a_call_the_ion_cannot_carry():
    """peaky: test_the_guard_withdraws_a_call_the_ion_cannot_carry. A 1 %
    co-isolate loses what the fragment holds at its onset while the main ion is
    intact; then the fragment grows far past anything the co-isolate held."""
    main, co = "C11H15O2+", "C11H16[15N]O+"
    steps = [
        (1, {main: 10000.0, co: 100.0}),
        (5, {main: 10000.0, co: 50.0, "C9H11+": 50.0}),
        (10, {main: 8000.0, "C9H11+": 2150.0}),
    ]
    r = _frags(_run(main, steps, (main, co))).loc["C9H11+"]
    assert (r["call"], r["basis"], r["excluded"]) == ("ambiguous", "ambiguous", "")
    assert r["test_note"].startswith(f"intact test withdrawn: it left {co}")
    assert r["weights"] == pytest.approx({main: 10000 / 10100, co: 100 / 10100})
    # without the late growth the intact test's call stands
    r = _frags(_run(main, steps[:2], (main, co))).loc["C9H11+"]
    assert (r["call"], r["basis"], r["excluded"]) == (co, "intact test", main)
    # the edge: the co-isolate held 100 / 10100 of the TIC; a fragment that
    # reaches 1.04x that share keeps the call, 1.07x withdraws it
    for frag, kept in ((104.0, True), (107.0, False)):
        st = [(1, {main: 10000.0, co: 100.0}), (5, {main: 10000.0, "C9H11+": frag})]
        r = _frags(_run(main, st, (main, co))).loc["C9H11+"]
        assert (r["basis"] == "intact test") is kept, frag
    # the guard reads EVERY energy, not the last: the fragment peaks at NCE 10
    # and has decayed to 60 counts by NCE 20, below the bound - still withdrawn
    decay = steps + [(20, {main: 10000.0, "C9H11+": 60.0})]
    r = _frags(_run(main, decay, (main, co))).loc["C9H11+"]
    assert (r["call"], r["basis"]) == ("ambiguous", "ambiguous")
    assert (
        "grew by 0.2118 at 179.1067@hcd10.00, more than the 0.009901"
        in (r["test_note"])
    )


def test_an_absent_named_ion_does_not_bypass_the_guard():
    """peaky: test_an_absent_named_ion_does_not_bypass_the_guard. A third named
    ion P the sample lacks (no MS2 survivor, an MS1 share of 0) that could make
    C9H11+ is set aside before the intact test: the guard withdraws the call
    exactly as without P."""
    main, co, P = "C11H15O2+", "C11H16[15N]O+", "C12H19O+"
    steps = [
        (1, {main: 10000.0, co: 100.0}),
        (5, {main: 10000.0, co: 50.0, "C9H11+": 50.0}),
        (10, {main: 8000.0, "C9H11+": 2150.0}),
    ]
    shares = {main: 10000 / 10100, co: 100 / 10100, P: 0.0}
    two = _run(main, steps, (main, co), shares)
    three = _run(main, steps, (main, co, P), shares)
    assert three.absent == (P,)
    a, b = _frags(two).loc["C9H11+"], _frags(three).loc["C9H11+"]
    assert b["candidates"] == f"{main};{co};{P}"
    for col in ("call", "basis", "excluded", "weight_source"):
        assert a[col] == b[col], col
    assert (b["call"], b["basis"]) == ("ambiguous", "ambiguous")
    assert b["weights"] == pytest.approx({main: 10000 / 10100, co: 100 / 10100, P: 0.0})
    assert a["test_note"].startswith(f"intact test withdrawn: it left {co}")
    assert b["test_note"] == (
        f"{P}: in no MS2 spectrum of the window nor in the MS1 window (absent "
        "from this sample): weight 0, set aside before the intact test; "
        + a["test_note"]
    )
    # the branching of the ions the sample holds is what it is without P
    pd.testing.assert_frame_equal(
        two.branching, three.branching[three.branching["ion"] != P]
    )
    assert three.branching[three.branching["ion"] == P].empty
    assert not any(_flags(three, co))
    # an absent ion is set aside only on a MEASURED 0: with no MS1 window P's
    # share is unknown, and P stays a candidate (an equal split, said)
    r = _frags(_run(main, steps, (main, co, P))).loc["C9H11+"]
    assert r["weight_source"] == "equal" and "set aside" not in r["test_note"]
    # the helper: no survivor AND a measured MS1 share of 0
    assert M.absent_ions(
        ["a", "b", "c", "d"], {"a": 5.0, "b": 0.0}, {"a": 0.0, "b": 0.0, "c": NAN}
    ) == ["b"]


def test_the_guard_counts_what_the_called_ion_made_in_source():
    """peaky: test_the_guard_counts_what_the_called_ion_made_in_source. X is
    mostly its in-source product C5H10[15N]+ at NCE 1; that product goes on to
    C6H9+, which the intact co-isolate Y could make. C6H9+ grows by 0.125 of
    the TIC at NCE 10, twice X's own precursor fraction but well within X +
    C5H10[15N]+: the intact test's call stands, and X's branching sums to 1."""
    G = "C5H10[15N]+"
    steps = [
        (1, {X: 100.0, G: 900.0, Y: 600.0}),
        (10, {X: 50.0, G: 750.0, "C6H9+": 200.0, Y: 600.0}),
        (20, {X: 20.0, G: 380.0, "C6H9+": 600.0, Y: 600.0}),
        (30, {X: 5.0, G: 95.0, "C6H9+": 900.0, Y: 600.0}),
    ]
    w = _run(X, steps, (X, Y))
    fr = _frags(w)
    assert tuple(fr.loc[G, ["call", "basis"]]) == (X, "composition")
    r = fr.loc["C6H9+"]
    assert (r["candidates"], r["call"], r["basis"], r["excluded"], r["test_note"]) == (
        f"{X};{Y}",
        X,
        "intact test",
        Y,
        "",
    )
    assert r["weights"] == {X: 1.0, Y: 0.0}
    # the bound, and why the precursor alone was not one
    frac = pd.DataFrame({X: [100 / 1600], Y: [600 / 1600]})
    phi = pd.DataFrame({G: [900 / 1600], "C6H9+": [0.0]})
    cands = {G: [X], "C6H9+": [X, Y]}
    assert M.held_at_lowest(X, frac, phi, cands) == pytest.approx(0.625)
    assert M.held_at_lowest(Y, frac, phi, cands) == pytest.approx(0.375)
    assert 200 / 1600 > M.BRANCHING_FLAG * 100 / 1600
    bx, _, _ = _sums(w, X)
    assert np.allclose(bx, 1.0)
    assert not any(_flags(w, X)) and not any(_flags(w, Y))
    assert w.branching[w.branching["ion"] == Y].empty  # Y is given nothing
    # a named ion the sample lacks that could make C5H10[15N]+ too does not
    # take it out of what X held: the bound and the call are the same
    Z = "C9H16[15N]O+"
    w = _run(X, steps, (X, Z, Y), {X: 0.2, Y: 0.8, Z: 0.0})
    fr = _frags(w)
    assert tuple(fr.loc[G, ["candidates", "call"]]) == (f"{X};{Z}", X)
    r = fr.loc["C6H9+"]
    assert (r["call"], r["basis"], r["excluded"]) == (X, "intact test", Y)
    assert "withdrawn" not in r["test_note"]


def test_the_guard_bound_is_what_the_ion_held_at_the_lowest_energy():
    """peaky: test_the_guard_bound_is_what_the_ion_held_at_the_lowest_energy.
    The bound is the called ion's share at the LOWEST energy, not its largest."""
    main, co = "C11H15O2+", "C11H16[15N]O+"
    steps = [
        (1, {main: 10000.0, co: 100.0}),
        (5, {main: 10000.0, co: 50.0, "C9H11+": 50.0}),
        (10, {main: 1700.0, co: 100.0, "C9H11+": 60.0}),
    ]
    r = _frags(_run(main, steps, (main, co))).loc["C9H11+"]
    assert (r["call"], r["basis"], r["excluded"]) == ("ambiguous", "ambiguous", "")
    assert (
        f"grew by {60 / 1860:.4g} at 179.1067@hcd10.00, more than the "
        f"{100 / 10100:.4g} {co} held at the lowest energy"
    ) in r["test_note"]
    assert r["weights"] == pytest.approx({main: 10000 / 10100, co: 100 / 10100})
    # the helper itself: row 0, whatever the later rows hold
    frac = pd.DataFrame({co: [0.0099, 0.05], main: [0.99, 0.9]})
    phi = pd.DataFrame({"G+": [0.01, 0.2], "H+": [0.3, 0.4]})
    assert M.held_at_lowest(co, frac, phi, {"G+": [co], "H+": [main, co]}) == (
        pytest.approx(0.0199)
    )


def test_the_intact_test_compares_with_the_lowest_energy():
    """peaky: test_the_intact_test_compares_with_the_lowest_energy. Y falls by
    45 % into its own C6H9O+ before the shared C6H9+ appears: against the lowest
    energy it is not intact, so the call is 'ambiguous' (survivors 1000 :
    1000), and Y's products then outgrow its loss: flagged."""
    steps = [
        (1, {X: 1000.0, Y: 1000.0}),
        (10, {X: 1000.0, Y: 550.0, "C6H9O+": 450.0}),
        (20, {X: 600.0, Y: 550.0, "C6H9O+": 450.0, "C6H9+": 400.0}),
        (30, {X: 200.0, Y: 550.0, "C6H9O+": 450.0, "C6H9+": 800.0}),
    ]
    w = _run(X, steps, (X, Y))
    r = _frags(w).loc["C6H9+"]
    assert (r["candidates"], r["call"], r["basis"], r["excluded"], r["test_note"]) == (
        f"{X};{Y}",
        "ambiguous",
        "ambiguous",
        "",
        "",
    )
    assert r["weight_source"] == "ms2 survivors"
    assert r["weights"] == {X: 0.5, Y: 0.5}
    by, _, _ = _sums(w, Y)
    assert _flags(w, Y) == [False, False, True, True]
    assert by[1] == pytest.approx((0.225 + 0.5 * 0.2) / 0.225)


def test_attribution_does_not_depend_on_the_spectrum_scale():
    """peaky: test_attribution_and_survival_do_not_depend_on_the_spectrum_scale.
    One spectrum scaled as a whole leaves every call, weight and branching as
    they were: the intact test, the guard and the branching read TIC
    fractions."""
    base = _run(X, _mixture(), (X, Y))
    for at, k in ((1, 0.5), (10, 0.5), (10, 2.0), (20, 0.5)):
        steps = [
            (e, {q: v * (k if e == at else 1.0) for q, v in pk.items()})
            for e, pk in _mixture()
        ]
        w = _run(X, steps, (X, Y))
        pd.testing.assert_frame_equal(w.fragments, base.fragments, obj=f"{at} x{k}")
        pd.testing.assert_frame_equal(w.branching, base.branching)
        assert not np.allclose(w.ion_int, base.ion_int)  # the scale is in the data


def _reading(spec, peak, parent, formula, name, rank, *, precursor=False) -> M.Reading:
    """One readings row: (spectrum, peak, parent, formula, loss name, rank)."""
    read = rank > 0
    return M.Reading(
        spectrum=spec,
        peak=peak,
        mz=50.0 + peak,
        mz_cal=50.0 + peak,
        intensity=10.0,
        parent=parent,
        parent_ion=parent,
        formula=formula,
        parity="EE" if read else "",
        dbe=1.5 if read else NAN,
        ppm=0.0 if read else NAN,
        loss="" if precursor else name,
        loss_pieces=0 if precursor or not read else 1,
        loss_name="" if precursor else name,
        unnamed_pieces=0,
        radical_loss=False,
        is_precursor=precursor,
        rank=rank,
        n_candidates=1 if read else 0,
        n_parents=1 if read else 0,
    )


def test_peak_roles():
    """peaky: test_peak_roles. One row per (spectrum, peak): a precursor reading
    wins; a fragment's key is its formula, or every window ion's formula joined
    when they differ."""
    rd = [
        _reading("s1", 0, "A", "F1+", "H2O", 1),
        _reading("s1", 0, "B", "F2+", "CO", 1),
        _reading("s1", 0, "B", "F3+", "C2H4", 2),
        _reading("s1", 1, "A", "F1+", "H2O", 1),
        _reading("s1", 1, "B", "F1+", "CH4", 1),
        _reading("s1", 2, "", "", "", 0),
        _reading("s1", 3, "B", "B+", "", 1, precursor=True),
    ]
    roles = M.peak_roles(rd)
    assert list(roles["role"]) == ["fragment", "fragment", "unexplained", "precursor"]
    assert list(roles["key"]) == ["F1+ | F2+", "F1+", "", ""]
    assert list(roles["candidates"]) == ["A;B", "A;B", "", "B"]
    assert roles["losses"].iloc[0] == "A: H2O; B: CO"
    assert roles["formulas"].iloc[0] == "A: F1+; B: F2+"
    assert roles["ion"].iloc[3] == "B"
    assert list(roles.columns) == list(M.ROLES_COLUMNS)
    pd.testing.assert_frame_equal(roles, M.peak_roles(M.readings_frame(rd)))
    assert M.fragment_key(["C6H9+", "C6H9+"]) == "C6H9+"
    assert M.fragment_key(["b+", "a+", "b+"]) == "a+ | b+"
    # window order, not first appearance: B reads the first peak alone, A is
    # the target - the candidates and their losses follow A, B
    late = [
        _reading("s1", 0, "B", "F5+", "CO2", 1),
        _reading("s1", 1, "A", "F6+", "H2O", 1),
        _reading("s1", 1, "B", "F6+", "C2H4", 1),
    ]
    assert M.peak_roles(late)["candidates"].iloc[1] == "B;A"  # first appearance
    r = M.peak_roles(late, ["A", "B"]).iloc[1]
    assert (r["candidates"], r["losses"]) == ("A;B", "A: H2O; B: C2H4")
    # a peak two window ions both read as their precursor: the first keeps it
    both = [
        _reading("s1", 0, "B", "X+", "", 1, precursor=True),
        _reading("s1", 0, "A", "Y+", "", 1, precursor=True),
    ]
    r = M.peak_roles(both, ["A", "B"]).iloc[0]
    assert (r["role"], r["ion"], r["candidates"]) == ("precursor", "A", "A;B")
    # a peak hygiene flagged keeps its flag: no ion, no fragment
    for flag in ("harmonic", "satellite"):
        row = M.Reading(
            **{**_reading("s1", 0, "", "", "", 0).__dict__, "role": flag},
        )
        r = M.peak_roles([row]).iloc[0]
        assert (r["role"], r["key"], r["candidates"]) == (flag, "", "")
    empty = M.peak_roles([])
    assert len(empty) == 0 and list(empty.columns) == list(M.ROLES_COLUMNS)


def test_fragment_losses_cover_every_candidate():
    """peaky: test_fragment_losses_cover_every_candidate. A fragment's losses
    are each candidate's, from the lowest energy at which it reads the fragment
    - and as one of its compositions where it does."""
    roles = pd.DataFrame(
        {
            "spectrum": ["s1", "s2"],
            "role": ["fragment"] * 2,
            "key": ["C6H9+"] * 2,
            "candidates": ["B", "A;B"],
            "formulas": ["B: C6H9+", "A: C6H9+; B: C6H9+"],
            "losses": ["B: CO", "A: H2O; B: C2H4"],
        }
    )
    spectra = ["s1", "s2"]
    assert M.fragment_losses(roles, spectra) == {"C6H9+": {"B": "CO", "A": "H2O"}}
    comps = {"C6H9+": ["C6H9+"]}
    assert M.fragment_losses(roles, spectra, comps)["C6H9+"] == {"B": "CO", "A": "H2O"}
    other = roles.assign(formulas=["B: C5H5O+", "A: C6H9+; B: C6H9+"])
    assert M.fragment_losses(other, spectra, comps)["C6H9+"] == {
        "B": "C2H4",
        "A": "H2O",
    }
    # no reading of a composition at all: the lowest-energy one
    got = M.fragment_losses(other, spectra, {"C6H9+": []})["C6H9+"]
    assert got == {"B": "CO", "A": "H2O"}
    # the lowest ENERGY, whatever order the rows come in
    assert M.fragment_losses(roles.iloc[::-1], spectra)["C6H9+"]["B"] == "CO"


def _jitter_steps():
    m = _mz("C4H8[15N]N+")
    return [
        (1, {ON: 1000.0, ON_CO: 1000.0, m: 20.0}),
        (10, {ON: 700.0, ON_CO: 800.0, m * (1 - 0.3e-6): 300.0, 120.5: 200.0}),
        (20, {ON: 400.0, ON_CO: 600.0, m: 600.0, 120.5: 400.0}),
        (30, {ON: 100.0, ON_CO: 400.0, m: 900.0, 120.5: 600.0}),
    ]


def test_a_fragment_whose_rank_1_formula_changes_with_the_energy_is_one_fragment():
    """peaky: test_a_fragment_whose_rank_1_formula_changes_with_the_energy_is_
    one_fragment. The peak reads C4H8[15N]N+ at NCE 1, 20 and 30 and C5H9O+ at
    NCE 10: one fragment, the target's by composition (its signal-weighted m/z
    is beyond the tolerance of C5H9O+), and a spectrum's scale moves nothing."""
    rows, _ = _readings(ON, _jitter_steps(), (ON, ON_CO))
    rd = M.readings_frame(rows)
    top = rd[(rd["parent"] == ON) & (rd["rank"] == 1) & ~rd["is_precursor"]]
    assert list(top["formula"]) == ["C4H8[15N]N+", "C5H9O+"] + ["C4H8[15N]N+"] * 2
    co = rd[(rd["parent"] == ON_CO) & (rd["rank"] > 0) & ~rd["is_precursor"]]
    assert set(co["spectrum"]) == {_key(ON, 10)}
    w = _run(ON, _jitter_steps(), (ON, ON_CO))
    (r,) = w.fragments.itertuples()
    assert (r.key, r.candidates, r.call, r.basis) == (ON_KEY, ON, ON, "composition")
    assert math.isnan(r.mz_theo) and r.weights == {ON: 1.0}
    assert r.losses.startswith(f"{ON}: ") and ON_CO not in r.losses
    assert r.compositions == "C4H8[15N]N+"
    assert r.test_note == (
        f"not a candidate: {ON_CO} reads it only as C5H9O+ (+5.16 ppm) -- beyond "
        "the reading tolerance of its signal-weighted m/z 85.06523"
    )
    # the position is a TIC-fraction mean: a spectrum's scale moves nothing
    m = M.fragment_mz(w.roles)[ON_KEY]
    assert (m / _mz("C4H8[15N]N+") - 1) * 1e6 == pytest.approx(
        -0.3 * 0.15 / (20 / 2020 + 0.9), abs=1e-3
    )
    assert r.mz == pytest.approx(m)
    scaled = [
        (e, {k: v * (20.0 if e == 10 else 1.0) for k, v in pk.items()})
        for e, pk in _jitter_steps()
    ]
    again = _run(ON, scaled, (ON, ON_CO))
    pd.testing.assert_frame_equal(again.fragments, w.fragments)


def test_the_window_reads_its_candidates_at_the_tolerance_given():
    """attribute_window merges and reads candidates at the tolerance given: the
    jitter case's readings, attributed at 5.3 ppm, make the co-isolate a
    candidate (C5H9O+ lies 5.16 ppm from where the fragment sits); at 0.2 ppm
    and no floor the NCE 10 peak, 0.3 ppm off the others, links to none: two
    fragments."""
    rows, spectra = _readings(ON, _jitter_steps(), (ON, ON_CO))
    wide = M.attribute_window(
        rows, spectra, [ON, ON_CO], tolerance=M.Tolerance(5.3, 0.3)
    )
    (r,) = wide.fragments.itertuples()
    assert (r.key, r.candidates) == (ON_KEY, f"{ON};{ON_CO}")
    assert r.compositions == ON_KEY
    tight = M.attribute_window(
        rows, spectra, [ON, ON_CO], tolerance=M.Tolerance(0.2, 0.0)
    )
    assert len(tight.fragments) == 2  # one fragment per formula: no m/z link
    assert set(tight.fragments["key"]) == {"C4H8[15N]N+", "C5H9O+"}


def test_a_precursor_or_fragment_over_two_peaks_of_one_spectrum_is_summed():
    """Two peaks of one spectrum that read as one ion's precursor, or that one
    fragment group holds, are summed in the matrices; the precursor peaks are
    counted."""
    roles = pd.DataFrame(
        [
            ("s1", "precursor", "A", "", 100.0),
            ("s1", "precursor", "A", "", 50.0),
            ("s1", "fragment", "", "F+", 30.0),
            ("s1", "fragment", "", "F+", 20.0),
            ("s2", "precursor", "A", "", 80.0),
            ("s2", "fragment", "", "F+", NAN),
        ],
        columns=["spectrum", "role", "ion", "key", "intensity"],
    )
    ion_i, frag_i, ion_n = M.intensity_matrices(roles, ["s1", "s2"], ["A", "B"])
    assert ion_i.to_dict("list") == {"A": [150.0, 80.0], "B": [0.0, 0.0]}
    assert frag_i.to_dict("list") == {"F+": [50.0, 0.0]}
    assert ion_n.to_dict("list") == {"A": [2, 1], "B": [0, 0]}


def _mirror_steps(stray=5.0, co=(1000.0, 700.0, 400.0, 100.0), other=None):
    """The organonitrate case mirrored: the CHO co-isolate falls into C5H9O+,
    centroided 1.2 ppm high (the target reads it as either, the co-isolate as
    C5H9O+), while the target never fragments. At NCE 1 a stray centroid of
    `stray` counts sits at the exact C4H8[15N]N+ m/z: only the target can read
    it. `other`: an unnamed m/z 120.5 per step."""
    n, hi = _mz("C4H8[15N]N+"), _mz("C5H9O+") * (1 + 1.2e-6)
    steps = []
    for i, (e, frag) in enumerate(zip(NCE, (stray, 300.0, 600.0, 900.0))):
        pk = {ON: 1000.0, ON_CO: co[i]}
        if frag > 0:
            pk[n if e == 1 else hi] = frag
        if other is not None:
            pk[120.5] = other[i]
        steps.append((e, pk))
    return steps


def test_a_stray_centroid_does_not_take_a_fragment_from_the_ion_that_made_it():
    """peaky: test_a_stray_centroid_does_not_take_a_fragment_from_the_ion_that_
    made_it. Both ions are candidates; every candidate reads the fragment from
    NCE 10, where the intact test reads its onset - the target is intact,
    excluded - and calls the co-isolate; the guard lets it stand."""
    w = _run(ON, _mirror_steps(), (ON, ON_CO))
    rd = M.readings_frame(_readings(ON, _mirror_steps(), (ON, ON_CO))[0])
    co_reads = rd[(rd["parent"] == ON_CO) & (rd["rank"] == 1) & ~rd["is_precursor"]]
    assert set(co_reads["spectrum"]) == {_key(ON, e) for e in (10, 20, 30)}
    assert set(co_reads["formula"]) == {"C5H9O+"}
    (r,) = w.fragments.itertuples()
    assert (r.key, r.candidates, r.call, r.basis, r.excluded) == (
        ON_KEY,
        f"{ON};{ON_CO}",
        ON_CO,
        "intact test",
        ON,
    )
    assert r.weights == {ON: 0.0, ON_CO: 1.0}
    assert r.test_note == (
        "the intact test reads its onset at 250.1415@hcd10.00, the first spectrum "
        "in which every candidate reads it (present from 250.1415@hcd1.00, read "
        "there by some of them only, holding at most 0.0166x its TIC fraction at "
        "250.1415@hcd10.00: a stray)"
    )
    m = M.fragment_mz(w.roles)[r.key]
    assert (m / _mz("C5H9O+") - 1) * 1e6 == pytest.approx(
        1.2 + 5 / 2005 / (5 / 2005 + 0.9) * (5.2105 - 1.2), abs=2e-3
    )
    bco, _, _ = _sums(w, ON_CO)
    assert np.allclose(
        bco,
        [
            (0.15 - 5 / 2005) / (1000 / 2005 - 0.35),
            (0.30 - 5 / 2005) / (1000 / 2005 - 0.20),
            (0.45 - 5 / 2005) / (1000 / 2005 - 0.05),
        ],
    )
    assert w.branching[w.branching["ion"] == ON].empty
    assert not any(_flags(w, ON_CO))
    assert r.losses == f"{ON}: C6H13O5; {ON_CO}: C10H13O2"
    # without the stray centroid: the same call
    clean = _run(ON, _mirror_steps(stray=0.0), (ON, ON_CO)).fragments.iloc[0]
    assert (clean["key"], clean["call"], clean["basis"], clean["test_note"]) == (
        "C5H9O+",
        ON_CO,
        "intact test",
        "",
    )


def test_a_fragment_where_both_compositions_read_it_has_both_candidates():
    """peaky: test_a_fragment_where_both_compositions_read_it_has_both_
    candidates. The 0.3 ppm jitter where the signal is: both ions are
    candidates; the NCE 1 peak only the target reads holds 0.066x the TIC
    fraction at the shared onset - more than a stray: in-source, split."""
    m = _mz("C4H8[15N]N+")
    lo = m * (1 - 0.3e-6)
    steps = [
        (1, {ON: 1000.0, ON_CO: 1000.0, m: 20.0}),
        (10, {ON: 700.0, ON_CO: 800.0, lo: 300.0, 120.5: 200.0}),
        (20, {ON: 400.0, ON_CO: 600.0, lo: 600.0, 120.5: 400.0}),
        (30, {ON: 100.0, ON_CO: 400.0, lo: 900.0, 120.5: 600.0}),
    ]
    w = _run(ON, steps, (ON, ON_CO))
    (r,) = w.fragments.itertuples()
    assert (r.candidates, r.call, r.basis, r.excluded, r.weight_source) == (
        f"{ON};{ON_CO}",
        "ambiguous",
        "ambiguous",
        "",
        "ms2 survivors",
    )
    assert r.weights == {ON: 0.5, ON_CO: 0.5}
    assert r.test_note.startswith(
        "present from 250.1415@hcd1.00, read there by some of its candidates only, "
        "but holding 0.066x its TIC fraction at 250.1415@hcd10.00"
    )
    pos = (M.fragment_mz(w.roles)[r.key] / m - 1) * 1e6
    assert pos == pytest.approx(-0.3 * 0.9 / (20 / 2020 + 0.9), abs=1e-3)
    assert r.compositions == "C4H8[15N]N+ | C5H9O+"


def test_an_in_source_fragment_one_candidate_reads_first_stays_in_source():
    """peaky: test_an_in_source_fragment_one_candidate_reads_first_stays_in_
    source. The NCE 1 peak only the target reads holds as much of the TIC as the
    fragment ever does: not a stray, so the fragment is in-source and split."""
    n = _mz("C4H8[15N]N+")

    def steps(jit):
        out = []
        for e, b in zip(NCE, (1000.0, 700.0, 400.0, 100.0)):
            pk = {ON: 1000.0, ON_CO: b, (n if e == 1 else n * (1 - jit)): 300.0}
            if b < 1000:
                pk["C11H13O+"] = 1000.0 - b
            out.append((e, pk))
        return out

    r = _frags(_run(ON, steps(0.5e-6), (ON, ON_CO))).loc[ON_KEY]
    assert r["candidates"] == f"{ON};{ON_CO}"
    assert (r["call"], r["basis"], r["excluded"], r["weight_source"]) == (
        "ambiguous",
        "ambiguous",
        "",
        "ms2 survivors",
    )
    assert r["weights"] == {ON: 0.5, ON_CO: 0.5}
    assert r["test_note"].startswith(
        "present from 250.1415@hcd1.00, read there by some of its candidates only, "
        "but holding 1x its TIC fraction at 250.1415@hcd10.00"
    )
    # no jitter: only the target reads it - its own, by composition
    c = _frags(_run(ON, steps(0.0), (ON, ON_CO))).loc["C4H8[15N]N+"]
    assert (c["candidates"], c["call"], c["basis"]) == (ON, ON, "composition")


def test_the_guard_still_reads_a_call_made_at_the_shared_onset():
    """peaky: test_the_guard_still_reads_a_call_made_at_the_shared_onset. The
    mirror case with a co-isolate of 1/40 the size: the test leaves the
    co-isolate, but the fragment grows past what it held: withdrawn, both notes
    kept, and the target's branching flagged."""
    steps = _mirror_steps(co=(50.0, 35.0, 20.0, 5.0), other=(945.0, 665.0, 380.0, 95.0))
    w = _run(ON, steps, (ON, ON_CO))
    (r,) = w.fragments.itertuples()
    assert (r.call, r.basis, r.excluded) == ("ambiguous", "ambiguous", "")
    assert r.test_note.startswith(
        "the intact test reads its onset at 250.1415@hcd10.00"
    )
    assert (
        "; intact test withdrawn: it left C15H22O3+, but the fragment's TIC fraction "
        "grew by 0.1475 at 250.1415@hcd10.00, more than the 0.025 C15H22O3+ held"
    ) in r.test_note
    assert r.weights == pytest.approx({ON: 1000 / 1050, ON_CO: 50 / 1050})
    assert _flags(w, ON) == [False, True, True, True]


def test_merge_fragment_peaks_links_by_mz_and_by_formula():
    """peaky: test_merge_fragment_peaks_links_by_mz_and_by_formula. At m/z 85
    the tolerance is 5 ppm = 0.425 mDa: s1 -> s2 is 0.21 mDa (an m/z link, two
    formulas), s2 -> s3 0.45 mDa (a formula link only)."""
    rows = [
        ("s1", "fragment", "C5H9O+", 85.06479, "A;B"),
        ("s2", "fragment", "C4H8[15N]N+", 85.06500, "A"),
        ("s3", "fragment", "C4H8[15N]N+", 85.06545, "A"),
        ("s1", "fragment", "C6H9+", 81.06988, "A"),
        ("s2", "fragment", "C6H9+", 81.07050, "A"),  # 0.62 mDa: by formula
        ("s2", "fragment", "C5H7O+", 83.04914, "A"),
        ("s3", "fragment", "C6H10+", 82.07770, "A"),
        ("s3", "fragment", "C6H10+ | C5H6O+", 82.07800, "A;B"),
        ("s3", "precursor", "", 155.1430, "B"),
    ]
    roles = pd.DataFrame(
        rows, columns=["spectrum", "role", "key", "mz_cal", "candidates"]
    )
    out = M.merge_fragment_peaks(roles)
    assert list(out["key"]) == [ON_KEY] * 3 + [
        "C6H9+",
        "C6H9+",
        "C5H7O+",
        "C5H6O+ | C6H10+",
        "C5H6O+ | C6H10+",
        "",
    ]
    assert out.drop(columns="key").equals(roles.drop(columns="key"))
    # 0.43 mDa apart at m/z 85, just beyond 5 ppm: two fragments, and an
    # unexplained peak 0.22 mDa from each does not join them
    apart = pd.DataFrame(
        [
            ("s1", "fragment", "C4H8[15N]N+", 85.06523, "A"),
            ("s2", "fragment", "C5H9O+", 85.06480, "A;B"),
            ("s3", "unexplained", "", 85.06501, ""),
        ],
        columns=roles.columns,
    )
    assert list(M.merge_fragment_peaks(apart)["key"]) == ["C4H8[15N]N+", "C5H9O+", ""]
    # the order of the rows does not change the names
    back = M.merge_fragment_peaks(roles.iloc[::-1])
    assert back.sort_index().equals(out)
    # the tolerance is the caller's: at 2 ppm and no floor the m/z link is gone
    tight = M.merge_fragment_peaks(roles, tolerance=M.Tolerance(2.0, 0.0))
    assert tight["key"].iloc[0] == "C5H9O+"
    assert M.merge_fragment_peaks(roles.iloc[[-1]]).equals(roles.iloc[[-1]])


def _alias_roles(peaks):
    """Hand-built roles of one fragment group: (spectrum, m/z, intensity,
    {window ion: formula}) per peak, each spectrum's TIC 2000 (a precursor peak
    holds the rest)."""
    rows = []
    for spec, mz, inten, reads in peaks:
        rows.append(
            (
                spec,
                "fragment",
                "G",
                ";".join(reads),
                "; ".join(f"{i}: {f}" for i, f in reads.items()),
                float(mz),
                float(inten),
            )
        )
    for spec in dict.fromkeys(p[0] for p in peaks):
        used = sum(p[2] for p in peaks if p[0] == spec)
        rows.append((spec, "precursor", "", "A", "", 250.0, 2000.0 - used))
    cols = ["spectrum", "role", "key", "candidates", "formulas", "mz_cal", "intensity"]
    return pd.DataFrame(rows, columns=cols)


def test_candidates_across_energies():
    """peaky: test_candidates_across_energies. A fragment's candidates are the
    window ions that read it as a formula within the reading tolerance of its
    signal-weighted m/z - not a vote of the spectra. N = C4H8[15N]N+, O =
    C5H9O+ (0.443 mDa below). A can make both, B only O."""
    n, o = _mz("C4H8[15N]N+"), _mz("C5H9O+")
    lo = n * (1 - 0.3e-6)
    both, a_n = {"A": "C5H9O+", "B": "C5H9O+"}, {"A": "C4H8[15N]N+"}
    # the jitter in a weak spectrum: the fragment sits at N, B is out, said
    weak = _alias_roles([("s1", n, 900, a_n), ("s2", lo, 100, both)])
    cand, notes = M.candidates_across(weak, ["A", "B"])
    assert cand == {"G": ["A"]}
    assert notes["G"].startswith(
        "not a candidate: B reads it only as C5H9O+ (+5.18 ppm) -- beyond the "
        "reading tolerance of its signal-weighted m/z"
    )
    assert M.fragment_compositions(weak)["G"][1] == ["C4H8[15N]N+"]
    # the same jitter where the signal is: both formulas read it, B is in
    strong = _alias_roles([("s1", n, 100, a_n), ("s2", lo, 900, both)])
    assert M.candidates_across(strong, ["A", "B"]) == ({"G": ["A", "B"]}, {})
    assert M.fragment_compositions(strong)["G"][1] == ["C4H8[15N]N+", "C5H9O+"]
    # a stray centroid of 5 counts at N, which only A reads, vetoes nobody
    hi = o * (1 + 1.2e-6)
    stray = _alias_roles(
        [("s1", n, 5, a_n), ("s2", hi, 900, both), ("s3", hi, 600, both)]
    )
    assert M.candidates_across(stray, ["A", "B"]) == ({"G": ["A", "B"]}, {})
    # the weights are TIC fractions: a spectrum's scale moves nothing
    tic_s2 = weak.assign(
        intensity=np.where(weak["spectrum"] == "s2", 50.0, 1.0) * weak["intensity"]
    )
    assert M.fragment_mz(tic_s2) == pytest.approx(M.fragment_mz(weak), rel=0, abs=1e-9)
    assert M.candidates_across(tic_s2, ["A", "B"])[0] == {"G": ["A"]}
    # the tolerance is the caller's; window order, not first appearance
    wide = M.Tolerance(5.3, 0.3)
    assert M.candidates_across(weak, ["B", "A"], tolerance=wide)[0] == {"G": ["B", "A"]}
    # no formula within the tolerance of the position: every reader, said
    apart = _alias_roles(
        [("s1", n + 0.8e-4, 500, a_n), ("s2", o - 0.8e-4, 500, {"B": "C5H9O+"})]
    )
    cand, notes = M.candidates_across(
        apart, ["A", "B"], tolerance=M.Tolerance(1.0, 0.1)
    )
    assert cand == {"G": ["A", "B"]}
    assert notes["G"].startswith(
        "no formula read in it lies within the reading tolerance of its "
        "signal-weighted m/z"
    )
    # a flagged peak is out of the TIC the position is weighed by
    flagged = pd.concat(
        [
            weak,
            pd.DataFrame(
                [("s2", "satellite", "", "", "", 300.0, 1e6)], columns=weak.columns
            ),
        ],
        ignore_index=True,
    )
    assert M.fragment_mz(flagged) == pytest.approx(M.fragment_mz(weak), rel=0, abs=1e-9)


def test_shared_presence():
    """peaky: test_shared_presence. Where every candidate of a fragment reads
    it: two peaks of one spectrum pool their readers; a spectrum without the
    fragment is False; an absent ion is not waited for."""
    roles = pd.DataFrame(
        [
            ("s1", "fragment", "K", "A"),
            ("s2", "fragment", "K", "A;B"),
            ("s2", "fragment", "L", "A"),
            ("s2", "fragment", "L", "B"),
            ("s3", "fragment", "M", "B"),
            ("s1", "precursor", "", "A"),
        ],
        columns=["spectrum", "role", "key", "candidates"],
    )
    cand = {"K": ["A", "B"], "L": ["A", "B"], "M": ["B"]}
    sh = M.shared_presence(roles, cand, ["s1", "s2", "s3"])
    assert list(sh.columns) == ["K", "L", "M"] and list(sh.index) == ["s1", "s2", "s3"]
    assert sh.to_dict("list") == {
        "K": [False, True, False],
        "L": [False, True, False],
        "M": [False, False, True],
    }
    assert M.live_candidates(cand, ["B"]) == {"K": ["A"], "L": ["A"], "M": ["B"]}
    sh = M.shared_presence(roles, cand, ["s1", "s2", "s3"], absent=["B"])
    assert sh.to_dict("list") == {
        "K": [True, True, False],
        "L": [False, True, False],
        "M": [False, False, True],
    }


def test_the_intact_test_reads_the_onset_every_candidate_shares():
    """peaky: test_the_intact_test_reads_the_onset_every_candidate_shares."""
    idx = ["e1", "e2", "e3"]
    ion = pd.DataFrame(
        {"A": [1000.0, 1000.0, 1000.0], "B": [1000.0, 700.0, 400.0]}, index=idx
    )
    frag = pd.DataFrame({"F": [5.0, 300.0, 600.0]}, index=idx)
    tic = ion.sum(axis=1) + frag["F"]
    shared = pd.DataFrame({"F": [False, True, True]}, index=idx)
    cands = {"F": ["A", "B"]}
    r = M.attribute_fragments(ion, frag, tic, cands, shared=shared).iloc[0]
    assert (r["call"], r["basis"], r["excluded"], r["weights"]) == (
        "B",
        "intact test",
        "A",
        {"A": 0.0, "B": 1.0},
    )
    assert r["test_note"] == (
        "the intact test reads its onset at e2, the first spectrum in which every "
        "candidate reads it (present from e1, read there by some of them only, "
        "holding at most 0.0166x its TIC fraction at e2: a stray)"
    )
    r = M.attribute_fragments(ion, frag, tic, cands).iloc[0]
    assert (r["call"], r["excluded"], r["weight_source"]) == (
        "ambiguous",
        "",
        "ms2 survivors",
    )
    assert r["test_note"].startswith("present at the lowest energy")
    # shared from the lowest energy on: in-source as before, no onset note
    r = M.attribute_fragments(ion, frag, tic, cands, shared=shared.assign(F=True))
    assert r.iloc[0]["call"] == "ambiguous"
    assert r.iloc[0]["test_note"].startswith("present at the lowest energy")
    r = M.attribute_fragments(ion, frag, tic, cands, shared=shared.assign(F=False))
    assert (r.iloc[0]["call"], r.iloc[0]["excluded"]) == ("ambiguous", "")
    assert r.iloc[0]["test_note"].startswith(
        "no spectrum in which every candidate reads it (present from e1"
    )
    # one candidate: composition, whatever `shared` says
    r = M.attribute_fragments(
        ion, frag, tic, {"F": ["B"]}, shared=shared.assign(F=False)
    )
    assert (r.iloc[0]["call"], r.iloc[0]["basis"]) == ("B", "composition")
    # a moved onset at which every candidate is intact: both notes
    flat = pd.Series(3000.0, index=idx)
    still = ion.assign(B=[1000.0, 1000.0, 700.0])
    r = M.attribute_fragments(still, frag, flat, cands, shared=shared).iloc[0]
    assert (r["call"], r["excluded"]) == ("ambiguous", "")
    assert r["test_note"] == (
        "the intact test reads its onset at e2, the first spectrum in which every "
        "candidate reads it (present from e1, read there by some of them only, "
        "holding at most 0.0167x its TIC fraction at e2: a stray); every candidate "
        "intact at the fragment's onset"
    )
    # absent at e1, shared at e2 only: the onset IS the fragment's own
    late = pd.DataFrame({"F": [0.0, 300.0, 600.0]}, index=idx)
    sh = pd.DataFrame({"F": [False, True, False]}, index=idx)
    r = M.attribute_fragments(ion, late, flat, cands, shared=sh).iloc[0]
    assert (r["call"], r["basis"], r["excluded"], r["test_note"]) == (
        "B",
        "intact test",
        "A",
        "",
    )
    # more than a stray before the shared onset: the fragment's own onset
    big = pd.DataFrame({"F": [300.0, 300.0, 600.0]}, index=idx)
    r = M.attribute_fragments(ion, big, flat, cands, shared=shared).iloc[0]
    assert (r["call"], r["excluded"], r["weight_source"]) == (
        "ambiguous",
        "",
        "ms2 survivors",
    )
    assert r["test_note"] == (
        "present from e1, read there by some of its candidates only, but holding 1x "
        "its TIC fraction at e2 (the first spectrum in which every candidate reads "
        "it) -- more than a stray (<= 0.05x): the intact test reads the fragment's "
        "own onset; present at the lowest energy (in-source, or formed below the "
        "lowest step)"
    )
    assert M.ONSET_STRAY_SHARE == 0.05
    for e1, moved in ((14.0, True), (16.0, False)):  # 0.047x and 0.053x
        f = pd.DataFrame({"F": [e1, 300.0, 600.0]}, index=idx)
        r = M.attribute_fragments(ion, f, flat, cands, shared=shared).iloc[0]
        assert (r["basis"] == "intact test") is moved, e1
        assert ("a stray)" in r["test_note"]) is moved, e1
    # exactly ONSET_STRAY_SHARE is still a stray: phi 0.025 then 0.5 divides
    # to 0.05 exactly (15 / 300 above rounds below it)
    half = pd.Series(2000.0, index=idx)
    edge = pd.DataFrame({"F": [50.0, 1000.0, 1000.0]}, index=idx)
    assert (50.0 / 2000.0) / (1000.0 / 2000.0) == M.ONSET_STRAY_SHARE
    r = M.attribute_fragments(ion, edge, half, cands, shared=shared).iloc[0]
    assert (r["call"], r["basis"], r["excluded"]) == ("B", "intact test", "A")
    assert r["test_note"].endswith(
        "holding at most 0.05x its TIC fraction at e2: a stray)"
    )
    edge = pd.DataFrame({"F": [np.nextafter(50.0, 100.0), 1000.0, 1000.0]}, index=idx)
    r = M.attribute_fragments(ion, edge, half, cands, shared=shared).iloc[0]
    assert (r["call"], r["basis"]) == ("ambiguous", "ambiguous")
    assert "more than a stray" in r["test_note"]
    # not at the lowest energy: the test runs at the fragment's own onset
    sh = pd.DataFrame({"F": [False, False, True]}, index=idx)
    r = M.attribute_fragments(ion, late, flat, cands, shared=sh).iloc[0]
    assert (r["call"], r["basis"], r["excluded"]) == ("B", "intact test", "A")
    assert r["test_note"].startswith(
        "present from e2, read there by some of its candidates only, but holding "
        "0.5x its TIC fraction at e3"
    )


def test_intact_test_and_share_weights():
    """peaky: test_intact_test_and_share_weights."""
    idx = ["e1", "e2", "e3"]
    frac = pd.DataFrame(
        {"a": [0.5, 0.5, 0.2], "b": [0.3, 0.2, 0.1], "c": [0.0, 0.0, 0.0]}, index=idx
    )
    present = pd.Series([False, True, True], index=idx)
    assert M.intact_test(["a", "b"], frac, present) == (["a"], "")
    # 98 %: 0.49 / 0.5 stays excluded, 0.489 does not
    f2 = frac.copy()
    f2.loc["e2", "a"] = 0.49
    assert M.intact_test(["a", "b"], f2, present)[0] == ["a"]
    f2.loc["e2", "a"] = 0.489
    assert M.intact_test(["a", "b"], f2, present)[0] == []
    # a candidate absent at the lowest energy cannot be tested: it stays
    assert M.intact_test(["a", "c"], frac, present) == (["a"], "")
    assert M.intact_test(["b", "c"], frac, present) == ([], "")
    # present at the lowest energy, never present, or every candidate intact
    always = pd.Series([True] * 3, index=idx)
    assert M.intact_test(["a", "b"], frac, always)[1].startswith(
        "present at the lowest energy"
    )
    never = pd.Series([False] * 3, index=idx)
    assert M.intact_test(["a", "b"], frac, never)[1] == "never present"
    f3 = frac.assign(b=[0.3, 0.3, 0.3])
    assert M.intact_test(["a", "b"], f3, present) == (
        [],
        "every candidate intact at the fragment's onset",
    )
    # weights, per candidate
    assert M.share_weights(["a", "b"], {"a": 3.0, "b": 1.0}) == (
        {"a": 0.75, "b": 0.25},
        "ms2 survivors",
        "",
    )
    w, src, note = M.share_weights(
        ["a", "b"], {"a": 3.0, "b": 0.0}, {"a": 0.2, "b": 0.6}
    )
    assert (w, src) == (
        pytest.approx({"a": 0.25, "b": 0.75}),
        "ms2 survivors + ms1 window",
    )
    assert note.startswith(
        "no MS2 survivor at the lowest energy for b (share 0.6): weighed by its MS1 "
        "window share on the survivors' scale (15 per unit share, from a)"
    )
    w, src, note = M.share_weights(
        ["a", "b"], {"a": 0.0, "b": 0.0}, {"a": 0.2, "b": 0.6}
    )
    assert (w, src) == (pytest.approx({"a": 0.25, "b": 0.75}), "ms1 window")
    assert note == (
        "no candidate has an MS2 survivor at the lowest energy: split by the MS1 "
        "window shares alone, a (share 0.2), b (share 0.6)"
    )
    w, src, note = M.share_weights(["a", "b"], {"a": 3.0}, {"a": 0.2})
    assert (w, src) == ({"a": 0.5, "b": 0.5}, "equal")
    assert (
        note
        == "b: in no MS2 spectrum of the window and no MS1 share known: an equal split"
    )
    # the equal split is over the candidates NOT absent
    w, src, note = M.share_weights(
        ["X", "Z", "P"], {"X": 1000.0}, {"X": 0.5, "Z": NAN, "P": 0.0}
    )
    assert (w, src) == ({"X": 0.5, "Z": 0.5, "P": 0.0}, "equal")
    assert note.startswith("Z: in no MS2 spectrum") and "P" not in note
    w, src, note = M.share_weights(
        ["X", "Z", "P"], {"X": 1000.0}, {"X": NAN, "Z": 0.4, "P": 0.0}
    )
    assert (w, src) == ({"X": 0.5, "Z": 0.5, "P": 0.0}, "equal")
    assert note.startswith(
        "Z: in no MS2 spectrum of the window, and no candidate with a survivor has "
        "an MS1 share"
    )
    # both kinds of unknown at once, each said
    _, src, note = M.share_weights(["X", "Z", "Q"], {"X": 1000.0}, {"X": NAN, "Z": 0.4})
    assert src == "equal" and note == (
        "Q: in no MS2 spectrum of the window and no MS1 share known; Z: in no MS2 "
        "spectrum of the window, and no candidate with a survivor has an MS1 share "
        "to set the scale: an equal split"
    )
    # every candidate absent: an equal split over them all, said
    w, src, note = M.share_weights(["Z", "P"], {}, {"Z": 0.0, "P": 0.0})
    assert (w, src) == ({"Z": 0.5, "P": 0.5}, "equal")
    assert note.startswith("every candidate")


def test_share_weights_read_absence_at_any_energy():
    """peaky: test_share_weights_read_absence_at_any_energy."""
    e2, e3 = ("e2", 1.0), ("e3", 3.0)
    w, src, note = M.share_weights(
        ["a", "b"], {"a": 3.0}, {"a": 0.2, "b": 0.0}, {"b": e2}
    )
    assert (w, src) == (
        pytest.approx({"a": 0.75, "b": 0.25}),
        "ms2 survivors + ms2 first seen",
    )
    assert note == (
        "no MS2 survivor at the lowest energy and no MS1 share that can weigh it for "
        "b (1 at e2; MS1 share 0): weighed by its precursor where first seen, as "
        "read (a lower bound: it may be fragmenting there already)"
    )
    # a faint MS1 share instead of 0: the share weighs it (a step at 0, kept)
    w, src, _ = M.share_weights(
        ["a", "b"], {"a": 3.0}, {"a": 0.2, "b": 1e-4}, {"b": e2}
    )
    assert (w["b"], src) == (
        pytest.approx(1e-4 * 15 / (3 + 1e-4 * 15)),
        "ms2 survivors + ms1 window",
    )
    # a candidate named twice counts once
    assert M.share_weights(["a", "b", "a"], {"a": 3.0}, {"a": 0.2})[:2] == (
        {"a": 0.5, "b": 0.5},
        "equal",
    )
    # ... and without a later precursor: absent, weight 0
    assert M.share_weights(["a", "b"], {"a": 3.0}, {"a": 0.2, "b": 0.0})[:2] == (
        {"a": 1.0, "b": 0.0},
        "ms2 survivors",
    )
    # an MS1 share with a scale: still the MS1 share (read before activation)
    w, src, _ = M.share_weights(["a", "b"], {"a": 3.0}, {"a": 0.2, "b": 0.6}, {"b": e2})
    assert (w, src) == (
        pytest.approx({"a": 0.25, "b": 0.75}),
        "ms2 survivors + ms1 window",
    )
    # an MS1 share with no scale, or none known: the later precursor
    for ms1, said in (
        ({"a": NAN, "b": 0.6}, "MS1 share 0.6, no scale"),
        ({"a": 0.2}, "MS1 share unknown"),
    ):
        w, src, note = M.share_weights(["a", "b"], {"a": 3.0}, ms1, {"b": e2})
        assert (w, src) == (
            pytest.approx({"a": 0.75, "b": 0.25}),
            "ms2 survivors + ms2 first seen",
        )
        assert said in note
    # no survivor at all: the later precursors alone
    w, src, _ = M.share_weights(
        ["a", "b"], {}, {"a": 0.0, "b": 0.0}, {"a": e3, "b": e2}
    )
    assert (w, src) == (pytest.approx({"a": 0.75, "b": 0.25}), "ms2 first seen")
    # one seen later (MS1 0), one in no MS2 spectrum with an MS1 share: no
    # common scale - an equal split, never the whole to the one never seen
    w, src, note = M.share_weights(["a", "b"], {}, {"a": 0.0, "b": 0.6}, {"a": e3})
    assert (w, src) == ({"a": 0.5, "b": 0.5}, "equal")
    assert note.startswith(
        "b: in no MS2 spectrum of the window, and no candidate with a survivor has "
        "an MS1 share"
    )
    # every candidate with an MS1 share and none with a survivor: the shares
    w, src, _ = M.share_weights(["a", "b"], {}, {"a": 0.2, "b": 0.6}, {"a": e3})
    assert (w, src) == (pytest.approx({"a": 0.25, "b": 0.75}), "ms1 window")
    # all three parts, each named in order; c (in no MS2 spectrum, MS1 0) absent
    w, src, note = M.share_weights(
        ["a", "b", "d", "c"],
        {"a": 3.0},
        {"a": 0.2, "b": 0.6, "d": 0.0, "c": 0.0},
        {"d": e2},
    )
    assert src == "ms2 survivors + ms2 first seen + ms1 window"
    assert w == pytest.approx({"a": 3 / 13, "b": 9 / 13, "d": 1 / 13, "c": 0.0})
    assert note.index("for d (1 at e2") < note.index("for b (share 0.6)")
    # a later precursor of no intensity is no sighting: b, whose MS1 share is
    # not known, is split equally, not weighed 0 where first "seen"
    w, src, _ = M.share_weights(["a", "b"], {"a": 3.0}, {"a": 0.2}, {"b": ("e2", 0.0)})
    assert (w, src) == ({"a": 0.5, "b": 0.5}, "equal")


def test_share_weights_come_from_the_lowest_energy():
    """peaky: test_share_weights_come_from_the_lowest_energy. Y is absent at the
    lowest energy and appears at NCE 10: its share of the in-source fragment
    comes from the MS1 window, on X's survivor scale (X 0.25, Y 0.75)."""
    steps = [
        (1, {X: 1000.0, "C7H11+": 50.0}),
        (10, {X: 600.0, Y: 300.0, "C7H11+": 450.0}),
        (20, {X: 300.0, Y: 300.0, "C7H11+": 750.0}),
    ]
    r = _frags(_run(X, steps, (X, Y), {X: 0.25, Y: 0.75})).loc["C7H11+"]
    assert (r["call"], r["weight_source"]) == (
        "ambiguous",
        "ms2 survivors + ms1 window",
    )
    assert r["weights"] == pytest.approx({X: 0.25, Y: 0.75})
    assert (
        f"no MS2 survivor at the lowest energy for {Y} (share 0.75)" in r["test_note"]
    )


def test_an_ion_first_seen_at_a_later_energy_is_weighed_where_first_seen():
    """peaky: test_an_ion_first_seen_at_a_later_energy_is_weighed_where_first_
    seen. Y is not in the lowest-energy spectrum, appears at NCE 10 (500) and
    has no MS1 centroid: no absent ion, so it is weighed by its precursor where
    first seen (X 1000 / Y 500), said; its products then outgrow it: flagged."""
    steps = [
        (1, {X: 1000.0, "C7H11+": 100.0}),
        (10, {X: 600.0, Y: 500.0, "C7H11+": 450.0}),
        (20, {X: 300.0, Y: 400.0, "C7H11+": 750.0}),
    ]
    w = _run(X, steps, (X, Y), {X: 1.0, Y: 0.0})
    assert w.absent == ()
    r = _frags(w).loc["C7H11+"]
    assert (r["call"], r["weight_source"]) == (
        "ambiguous",
        "ms2 survivors + ms2 first seen",
    )
    assert r["weights"] == pytest.approx({X: 2 / 3, Y: 1 / 3}, abs=1e-6)
    assert (
        "no MS2 survivor at the lowest energy and no MS1 share that can weigh it for "
        f"{Y} (500 at {_key(X, 10)}; MS1 share 0): weighed by its precursor where "
        "first seen"
    ) in r["test_note"]
    assert _flags(w, Y)[1:] == [True, True]


def test_a_later_seen_ion_with_no_ms1_share_is_not_made_absent():
    """peaky: test_a_later_seen_ion_with_no_ms1_share_is_not_made_absent. X (the
    key) is first seen at NCE 10 with no MS1 centroid; Y is in no MS2 spectrum
    but holds the MS1 window: no common scale, an equal split, said. Give X a
    faint MS1 centroid and the MS1 shares alone decide, said."""
    steps = [
        (1, {"C7H11+": 100.0}),
        (10, {X: 600.0, "C7H11+": 450.0}),
        (20, {X: 300.0, "C7H11+": 750.0}),
    ]
    r = _frags(_run(X, steps, (X, Y), {X: 0.0, Y: 1.0})).loc["C7H11+"]
    assert (r["call"], r["weight_source"]) == ("ambiguous", "equal")
    assert r["weights"] == {X: 0.5, Y: 0.5}
    assert r["test_note"].endswith(
        f"{Y}: in no MS2 spectrum of the window, and no candidate with a survivor "
        "has an MS1 share to set the scale: an equal split"
    )
    r = _frags(_run(X, steps, (X, Y), {X: 0.0001, Y: 0.9999})).loc["C7H11+"]
    assert r["weight_source"] == "ms1 window"
    assert r["weights"] == pytest.approx({X: 0.0001, Y: 0.9999})
    assert r["test_note"].endswith(
        f"split by the MS1 window shares alone, {X} (share 0.0001), {Y} (share 0.9999)"
    )


def test_a_missing_survivor_falls_back_to_the_ms1_window():
    """peaky: test_a_missing_survivor_falls_back_to_the_ms1_window."""
    steps = [(1, {X: 1000.0, "C7H11+": 50.0}), (10, {X: 600.0, "C7H11+": 450.0})]
    r = _frags(_run(X, steps, (X, Y), {X: 0.25, Y: 0.75})).loc["C7H11+"]
    assert r["weight_source"] == "ms2 survivors + ms1 window"
    assert r["weights"] == pytest.approx({X: 0.25, Y: 0.75})
    # no MS1 window at all: an equal split, said
    r = _frags(_run(X, steps, (X, Y))).loc["C7H11+"]
    assert r["weight_source"] == "equal"


def test_a_named_co_isolate_absent_from_the_sample_weighs_0():
    """peaky: test_a_named_co_isolate_absent_from_the_sample_weighs_0. Y is named
    but in no MS2 spectrum and not in the MS1 window: C10H17+ stays X's, the one
    candidate the sample holds, said."""
    steps = [
        (e, {X: x, **({"C10H17+": 1000 - x} if x < 1000 else {})})
        for e, x in zip(NCE, X_I)
    ]
    alone = _run(X, steps, (X,), {X: 1.0})
    both = _run(X, steps, (X, Y), {X: 1.0, Y: 0.0})
    assert both.absent == (Y,)
    r = _frags(both).loc["C10H17+"]
    assert (r["candidates"], r["call"], r["basis"], r["weight_source"]) == (
        f"{X};{Y}",
        X,
        "composition",
        "composition",
    )
    assert r["weights"] == {X: 1.0, Y: 0.0}
    assert r["test_note"].startswith(
        f"{Y}: in no MS2 spectrum of the window nor in the MS1 window (absent from "
        "this sample): weight 0, set aside"
    )
    pd.testing.assert_frame_equal(alone.branching, both.branching)
    # the weights: a measured MS1 share of 0 is a share; a missing one is not
    assert M.share_weights([X, Y], {X: 5.0, Y: 0.0}, {X: 0.3, Y: 0.0}) == (
        {X: 1.0, Y: 0.0},
        "ms2 survivors",
        "",
    )
    assert M.share_weights([X, Y], {X: 5.0}, {X: 0.0, Y: 0.0})[:2] == (
        {X: 1.0, Y: 0.0},
        "ms2 survivors",
    )
    assert M.share_weights([X, Y], {X: 5.0}, {X: 0.3, Y: NAN})[1] == "equal"


def test_a_fragment_only_absent_ions_can_make_is_no_ions():
    """peaky: test_a_fragment_only_absent_ions_can_make_is_no_ions. C5H9O+ is a
    fragment only the absent Y can make: no window ion takes it, said, and Y has
    no branching."""
    steps = [(e, {X: x, "C5H9O+": 50.0}) for e, x in zip(NCE, X_I)]
    alone = _run(X, steps, (X,), {X: 1.0})
    both = _run(X, steps, (X, Y), {X: 1.0, Y: 0.0})
    r = _frags(both).loc["C5H9O+"]
    assert (r["candidates"], r["call"], r["basis"], r["weight_source"]) == (
        Y,
        "",
        M.BASIS_ABSENT,
        "none",
    )
    assert r["weights"] == {Y: 0.0}
    assert r["test_note"] == (
        f"only {Y} reads it, and it is in no MS2 spectrum of the window nor in the "
        "MS1 window (absent from this sample): no window ion takes it"
    )
    assert both.branching[both.branching["ion"] == Y].empty
    pd.testing.assert_frame_equal(alone.branching, both.branching)
    # no held candidate, and the key stays
    assert both.candidates["C5H9O+"] == (Y,)
    assert both.held_candidates["C5H9O+"] == ()
    # two absent ions: said of both
    Z = "C9H17O+"
    w = _run(X, steps, (X, Y, Z), {X: 1.0, Y: 0.0, Z: 0.0})
    r = _frags(w).loc["C5H9O+"]
    assert (r["call"], r["basis"], r["weights"]) == (
        "",
        M.BASIS_ABSENT,
        {Y: 0.0, Z: 0.0},
    )
    assert r["test_note"].startswith(f"only {Y}, {Z} read it, and they are in no MS2")


def test_an_ion_located_only_at_a_later_energy_is_not_absent():
    """peaky: test_an_ion_located_only_at_a_later_energy_is_not_absent."""
    steps = [
        (1, {"C10H17+": 100.0}),
        (10, {X: 700.0, "C10H17+": 300.0}),
        (20, {X: 400.0, "C10H17+": 600.0}),
        (30, {X: 100.0, "C10H17+": 900.0}),
    ]
    w = _run(X, steps, (X,), {X: 0.0})
    assert w.absent == ()
    r = _frags(w).loc["C10H17+"]
    assert (r["call"], r["basis"]) == (X, "composition")


def test_an_absent_ion_is_in_no_curve_through_a_shared_fragment():
    """peaky: test_an_absent_ion_is_in_no_curve_through_a_shared_fragment."""
    steps = [
        (e, {X: x, "C10H17+": 1000.0 - x, "C5H9O+": 30.0}) for e, x in zip(NCE, X_I)
    ]
    w = _run(X, steps, (X, Y), {X: 1.0})
    assert w.absent == ()  # no MS1 share known for Y: not absent
    assert w.held_candidates == w.candidates
    assert w.held_candidates["C10H17+"] == (X, Y)
    w = _run(X, steps, (X, Y), {X: 1.0, Y: 0.0})
    assert w.absent == (Y,)
    assert _frags(w).loc["C10H17+", "call"] == X
    assert w.branching[w.branching["ion"] == Y].empty
    # `candidates` keeps Y, as the fragments table does; a curve reads the
    # held ones (peaky's `cand_c`), where Y is in none
    assert w.candidates["C10H17+"] == (X, Y)
    assert _frags(w).loc["C10H17+", "candidates"] == f"{X};{Y}"
    assert w.candidates["C5H9O+"] == (Y,)
    assert w.held_candidates == {"C10H17+": (X,), "C5H9O+": ()}


def test_an_excluded_candidate_weighs_0_among_three():
    """peaky: test_an_excluded_candidate_weighs_0_among_three."""
    Z = "C9H15O2+"
    steps = [
        (1, {X: 1000.0, Y: 1000.0, Z: 500.0}),
        (10, {X: 600.0, Y: 1000.0, Z: 300.0, "C6H9+": 600.0}),
        (20, {X: 200.0, Y: 1000.0, Z: 100.0, "C6H9+": 1200.0}),
    ]
    w = _run(X, steps, (X, Z, Y))
    r = _frags(w).loc["C6H9+"]
    assert (r["candidates"], r["call"], r["excluded"], r["weight_source"]) == (
        f"{X};{Z};{Y}",
        "ambiguous",
        Y,
        "ms2 survivors",
    )
    assert r["weights"] == pytest.approx({X: 2 / 3, Z: 1 / 3, Y: 0.0})
    assert w.branching[w.branching["ion"] == Y].empty


def test_a_precursor_that_does_not_fragment():
    """peaky: test_a_precursor_that_does_not_fragment. No fragment at all (and
    one unexplained peak): no row, no branching - not a crash."""
    for extra in ({}, {120.5: 30.0}):
        steps = [
            (e, {"C10H17+": v, **extra})
            for e, v in ((1, 1000.0), (10, 900.0), (20, 800.0))
        ]
        w = _run("C10H17+", steps, ("C10H17+",))
        assert len(w.fragments) == 0 and len(w.branching) == 0
        assert list(w.fragments.columns) == list(M.FRAGMENTS_COLUMNS)
        assert list(w.branching.columns) == list(M.BRANCHING_COLUMNS)
    rows, specs = _readings("C10H17+", steps, ("C10H17+",))
    roles = M.peak_roles(rows)
    assert set(roles["role"]) == {"precursor", "unexplained"}
    for sel in (roles, roles[roles["role"] == "unexplained"], roles.iloc[:0]):
        ion_i, frag_i, ion_n = M.intensity_matrices(sel, specs, ["C10H17+"])
        assert list(frag_i.columns) == [] and list(frag_i.index) == specs
        assert list(ion_i.columns) == ["C10H17+"] and list(ion_n.columns) == ["C10H17+"]
    ion_i, _, ion_n = M.intensity_matrices(roles, specs, ["C10H17+"])
    assert list(ion_i["C10H17+"]) == [1000.0, 900.0, 800.0]
    assert (ion_n["C10H17+"] == 1).all()
    fr = roles.assign(role="fragment", key="F+", candidates="C10H17+")
    _, frag_i, _ = M.intensity_matrices(fr[fr["mz"] < 130], specs, ["C10H17+"])
    assert list(frag_i.columns) == ["F+"]
    # a spectrum the window names but no reading holds measured nothing: no
    # energy of the window
    w = M.attribute_window(rows, [*specs, "empty"], ["C10H17+"])
    assert w.spectra == tuple(specs) and "empty" not in w.tic.index
    assert list(w.ion_int.index) == specs


def _shared_pair():
    """X and Y share the in-source C7H11+ (it grows by what both lose); their
    lowest-energy survivors are 1000 : 500."""
    return [
        (e, {X: x, Y: y, "C7H11+": 50.0 + (1000 - x) + (500 - y)})
        for e, x, y in zip(
            NCE, (1000.0, 800.0, 500.0, 200.0), (500.0, 450.0, 350.0, 200.0)
        )
    ]


def test_naming_an_absent_ion_moves_no_other_ions_weights():
    """peaky: test_naming_an_absent_ion_moves_no_other_ions_weights. A shared ion
    list names P (C11H23+), which this sample lacks: X and Y keep their survivor
    split, P weighs 0; with an MS1 trace of P, P takes that share on the
    survivors' scale and X and Y move by no more than it."""
    P = "C11H23+"
    shares = {X: 0.5, Y: 0.5}
    two = _run(X, _shared_pair(), (X, Y), shares)
    three = _run(X, _shared_pair(), (X, Y, P), {**shares, P: 0.0})
    a, b = _frags(two).loc["C7H11+"], _frags(three).loc["C7H11+"]
    assert b["candidates"] == f"{X};{Y};{P}"
    assert (a["weight_source"], b["weight_source"]) == (
        "ms2 survivors",
        "ms2 survivors",
    )
    assert a["weights"] == pytest.approx({X: 2 / 3, Y: 1 / 3})
    assert b["weights"] == pytest.approx({X: 2 / 3, Y: 1 / 3, P: 0.0})
    pd.testing.assert_frame_equal(two.branching, three.branching)
    trace = _run(X, _shared_pair(), (X, Y, P), {**shares, P: 1e-4})
    c = _frags(trace).loc["C7H11+"]
    assert c["weight_source"] == "ms2 survivors + ms1 window"
    assert c["weights"][P] == pytest.approx(1e-4 / (1.0 + 1e-4), rel=1e-6)
    assert (c["weights"][X], c["weights"][Y]) == pytest.approx((2 / 3, 1 / 3), rel=2e-4)
    assert (
        "no MS2 survivor at the lowest energy for C11H23+ (share 0.0001)"
        in (c["test_note"])
    )
    assert M.share_weights([X, Y], {X: 1000.0, Y: 500.0}, {X: 0.6, Y: 0.0})[:2] == (
        pytest.approx({X: 2 / 3, Y: 1 / 3}),
        "ms2 survivors",
    )


#: an N-bearing co-isolate of the organonitrate ON; ON_CO, the CHO ion, is named
#: by a shared ion list but absent from this sample
ON_N = "C13H17[15N]NO3+"


def _alias_edge(t_i, c_i, frag, own=None):
    """The shared fragment sits at the exact C4H8[15N]N+ m/z at NCE 10 - read
    there by the two N-bearing ions only - and 1.2 ppm above C5H9O+ at NCE 20 and
    30, where every named ion reads it, the absent CHO one too. `own`: a fragment
    only the co-isolate can make (C13H15[15N]NO2+, its -H2O)."""
    lo, hi = _mz("C4H8[15N]N+"), _mz("C5H9O+") * (1 + 1.2e-6)
    steps = []
    for i, e in enumerate(NCE):
        pk = {ON: t_i[i], ON_N: c_i[i]}
        if frag[i] > 0:
            pk[lo if e == 10 else hi] = frag[i]
        if own is not None and own[i] > 0:
            pk["C13H15[15N]NO2+"] = own[i]
        steps.append((e, pk))
    return steps


@pytest.mark.parametrize(
    "t_i, c_i, own, frag, call",
    [
        # the co-isolate falls only after NCE 10: read at NCE 10, the target
        # has fallen and the co-isolate is intact - the target's
        (
            (1000.0, 900.0, 500.0, 200.0),
            (300.0, 300.0, 200.0, 100.0),
            (0.0, 0.0, 100.0, 200.0),
            (0.0, 5.0, 500.0, 800.0),
            ON,
        ),
        # both intact at NCE 10: no test, the survivor split
        (
            (1000.0, 990.0, 500.0, 200.0),
            (300.0,) * 4,
            None,
            (0.0, 10.0, 500.0, 800.0),
            "ambiguous",
        ),
    ],
)
def test_an_absent_named_ion_does_not_move_the_intact_tests_onset(
    t_i, c_i, own, frag, call
):
    """peaky: test_an_absent_named_ion_does_not_move_the_intact_tests_onset.
    Set aside before the intact test, the absent CHO ion is not waited for: the
    call, basis, weights and branching are those without the name."""
    steps = _alias_edge(t_i, c_i, frag, own)
    shares = {ON: 0.6, ON_N: 0.4}
    two = _run(ON, steps, (ON, ON_N), shares)
    three = _run(ON, steps, (ON, ON_N, ON_CO), {**shares, ON_CO: 0.0})
    a, b = _frags(two).loc[ON_KEY], _frags(three).loc[ON_KEY]
    assert (a["candidates"], b["candidates"]) == (
        f"{ON};{ON_N}",
        f"{ON};{ON_N};{ON_CO}",
    )
    assert a["call"] == call
    for col in ("call", "basis", "weight_source", "excluded"):
        assert a[col] == b[col], col
    assert b["weights"] == pytest.approx({**a["weights"], ON_CO: 0.0})
    aside = (
        f"{ON_CO}: in no MS2 spectrum of the window nor in the MS1 window (absent "
        "from this sample): weight 0, set aside before the intact test"
    )
    assert b["test_note"] == "; ".join(s for s in (aside, a["test_note"]) if s)
    assert "reads its onset at" not in b["test_note"]
    # the branching of the ions the sample holds is what it is without the name
    # (the co-isolate's own fragment is named twice now: the absent ion reads it
    # as C14H16O3+, and takes none of it)
    for ion in (ON, ON_N):
        _assert_same_sums(two, three, ion)
        assert _flags(two, ion) == _flags(three, ion), ion
    assert three.branching[three.branching["ion"] == ON_CO].empty


def test_an_unobserved_energy_has_no_branching():
    """peaky: test_an_unobserved_energy_is_a_gap_for_s_too (its branching). A
    spectrum of the window holds only an unrelated peak: X is unobserved there,
    and its branching there is NaN, not a negative sum of everything it held."""
    steps = [
        (1, {X: 1000.0, "C10H17+": 100.0}),
        (5, {120.5: 30.0}),
        (10, {X: 200.0, "C10H17+": 800.0}),
    ]
    w = _run(X, steps, (X,))
    b = w.branching
    at5 = b[b["spectrum"] == _key(X, 5)]
    assert len(at5) and at5[["frag_gain", "ion_loss", "branching"]].isna().all().all()
    assert np.isfinite(b.loc[b["spectrum"] == _key(X, 10), "branching"]).all()
    assert not any(_flags(w, X))
    # without the candidates, the hole is a loss of everything X held
    raw = M.branching(w.ion_int, w.frag_int, w.tic, w.weights)
    assert raw.loc[raw["spectrum"] == _key(X, 5), "ion_loss"].iloc[0] > 0
    # one energy: no branching at all
    one = M.branching(
        w.ion_int.iloc[:1], w.frag_int.iloc[:1], w.tic.iloc[:1], w.weights
    )
    assert one.empty and list(one.columns) == list(M.BRANCHING_COLUMNS)


def test_a_breach_where_the_ion_lost_nothing_is_flagged():
    """peaky: test_a_breach_where_the_ion_lost_nothing_is_flagged. A co-isolate
    whose TIC fraction never moves takes its survivor share of the target's
    growing in-source fragment: its loss is 0, its ratio NaN - and flagged."""
    steps = [
        (e, {X: x, Y: 30.0, "C7H11+": 1050.0 - x})
        for e, x in zip(NCE, (1000.0, 700.0, 400.0, 100.0))
    ]
    w = _run(X, steps, (X, Y))
    r = _frags(w).loc["C7H11+"]
    assert (r["call"], r["weight_source"]) == ("ambiguous", "ms2 survivors")
    by, _, ly = _sums(w, Y)
    assert all(math.isnan(v) for v in by) and np.allclose(ly, 0.0)
    assert _flags(w, Y) == [False, True, True, True]
    bx, _, _ = _sums(w, X)
    assert np.allclose(bx, 1000 / 1030) and not any(_flags(w, X))
    for gain, loss, want in (
        (1.06, 1.0, True),
        (1.04, 1.0, False),
        (0.0205, -0.002, True),
        (1e-9, 0.0, True),
        (0.0, -0.1, False),
        (-0.01, 0.0, False),
        (-0.5, -0.1, False),
        (NAN, 0.0, False),
        (0.1, NAN, False),
        (math.inf, 1.0, False),
        (1.0, -math.inf, False),
    ):
        assert M.branching_breach(gain, loss) is want, (gain, loss)


def test_the_intact_test_reads_only_observed_products():
    """peaky: test_the_intact_test_reads_only_observed_products. A known limit:
    X loses 6 % of its signal to a product outside the observed range; the TIC
    falls with it, so Y's TIC fraction holds though it fragments: the intact
    test excludes Y and C6H9+ is called X's. Nothing is flagged."""
    steps = [
        (1, {X: 1000.0, Y: 200.0}),
        (10, {X: 930.0, Y: 190.0, "C6H9+": 20.0}),
        (20, {X: 800.0, Y: 170.0, "C6H9+": 60.0}),
    ]
    w = _run(X, steps, (X, Y))
    r = _frags(w).loc["C6H9+"]
    assert (r["call"], r["basis"], r["excluded"]) == (X, "intact test", Y)
    assert not any(_flags(w, X)) and not any(_flags(w, Y))


def test_a_weak_centroid_never_merges_two_resolved_fragments():
    """peaky: test_a_weak_centroid_never_merges_two_resolved_fragments. m/z 57:
    C2H4[15N]N+ (the target's only) and C3H5O+ (either's) are 0.443 mDa apart
    and resolved in the same spectra. A 5-count centroid midway joins neither
    group; placed nearer C2H4[15N]N+ it joins that one."""
    n, o = _mz("C2H4[15N]N+"), _mz("C3H5O+")

    def steps(bridge=None):
        out = []
        xs, ys = (1000.0, 1000.0, 600.0, 200.0), (1000.0, 700.0, 400.0, 100.0)
        for i, (e, x, y) in enumerate(zip(NCE, xs, ys)):
            s = (-1) ** i * 0.5e-6
            pk = {ON: x, ON_CO: y}
            if x < 1000:
                pk[n * (1 - s)] = 1000 - x
            if y < 1000:
                pk[o * (1 + s)] = 1000 - y
            if e == 1 and bridge is not None:
                pk[bridge] = 5.0
            out.append((e, pk))
        return out

    clean = _run(ON, steps(), (ON, ON_CO))
    mid = _frags(_run(ON, steps((n + o) / 2), (ON, ON_CO)))
    assert set(mid.index) == {"C2H4[15N]N+", "C3H5O+"}
    assert tuple(mid.loc["C2H4[15N]N+", ["candidates", "basis"]]) == (ON, "composition")
    assert mid.loc["C3H5O+", "candidates"] == f"{ON};{ON_CO}"
    near = _run(ON, steps(n - 0.00013), (ON, ON_CO))
    fr = _frags(near)
    assert set(fr.index) == {"C2H4[15N]N+", "C3H5O+"}
    assert tuple(fr.loc["C3H5O+", ["call", "basis"]]) == (ON_CO, "intact test")
    cols = ["call", "basis", "weights"]
    pd.testing.assert_frame_equal(
        _frags(clean)[cols].sort_index(), fr[cols].sort_index()
    )


def test_merge_fragment_peaks_never_joins_two_peaks_of_one_spectrum():
    """peaky: test_merge_fragment_peaks_never_joins_two_peaks_of_one_spectrum."""
    n, o = _mz("C2H4[15N]N+"), _mz("C3H5O+")
    N_, O_ = "C2H4[15N]N+", "C3H5O+"
    base = [
        ("s2", "fragment", N_, n, "A"),
        ("s3", "fragment", N_, n, "A"),
        ("s2", "fragment", O_, o, "A;B"),
        ("s3", "fragment", O_, o, "A;B"),
    ]
    cols = ["spectrum", "role", "key", "mz_cal", "candidates"]
    both = pd.DataFrame(
        base + [("s1", "fragment", f"{N_} | {O_}", (n + o) / 2, "A;B")], columns=cols
    )
    out = M.merge_fragment_peaks(both)
    assert list(out["key"]) == [N_, N_, O_, O_, f"{N_} | {O_}"]
    one = pd.DataFrame(
        base + [("s1", "fragment", O_, (n + o) / 2, "A;B")], columns=cols
    )
    assert list(M.merge_fragment_peaks(one)["key"]) == [N_, N_, O_, O_, O_]
    # the formula links are tried before the m/z ones: c reads F+ as a does
    # and lies nearer b (0.2 mDa) than a (0.3 mDa); joined to a first, it stays
    # a's, and their name says it read as H+ too (peaky's answer)
    order = pd.DataFrame(
        [
            ("s1", "fragment", "F+", 57.0000, "A"),
            ("s1", "fragment", "G+", 57.0005, "B"),
            ("s2", "fragment", "F+ | H+", 57.0003, "A;B"),
            ("s2", "fragment", "G+", 57.0008, "B"),
        ],
        columns=cols,
    )
    assert list(M.merge_fragment_peaks(order)["key"]) == [
        "F+ | H+",
        "G+",
        "F+ | H+",
        "G+",
    ]
    split = pd.DataFrame(
        [
            ("s1", "fragment", O_, o, "A;B"),
            ("s1", "fragment", O_, o + 0.0002, "A;B"),
            ("s2", "fragment", O_, o + 0.0001, "A;B"),
        ],
        columns=cols,
    )
    assert set(M.merge_fragment_peaks(split)["key"]) == {O_}


def test_an_organic_reading_outranks_a_carbon_poor_polyoxy_one():
    """peaky: test_an_organic_reading_outranks_a_carbon_poor_polyoxy_one. In
    15N-nitrate data C2F3 = H2[15N]O4 within 0.21 mDa: CF3COO- (C2F3O2-) reads
    as H2[15N]O6-, a sub-formula of every [M+[15N]O3]- cluster. The fluorinated
    co-isolate makes it; the nitrate cluster never fragments: an ion that reads
    it only as polyoxy is no candidate, said."""
    T_, FC = "C6H12[15N]O9-", "C9H14F3O4-"
    steps = [
        (e, {T_: 1000.0, FC: y, "C2F3O2-": 20.0 + (1000 - y)})
        for e, y in zip(NCE, (1000.0, 700.0, 400.0, 100.0))
    ]
    w = _run(T_, steps, (T_, FC))
    (r,) = w.fragments.itertuples()
    assert (r.key, r.candidates, r.call, r.basis) == (
        "C2F3O2- | H2[15N]O6-",
        FC,
        FC,
        "composition",
    )
    assert r.test_note == (
        f"not a candidate: {T_} reads it only as H2[15N]O6- -- a carbon-poor polyoxy "
        "composition, while C2F3O2- (organic) is read there too"
    )
    assert w.branching[w.branching["ion"] == T_].empty
    # organic means more than POLYOXY_MAX_C carbons: a C1 reading outranks
    # nothing (CHF2NO3- lies 7.2 mDa from H2[15N]O6-, read at 10 mDa here)
    c1, poly = "CHF2NO3-", "H2[15N]O6-"
    one_c = _alias_roles([("s1", (_mz(c1) + _mz(poly)) / 2, 500, {"A": c1, "B": poly})])
    cand, notes = M.candidates_across(
        one_c, ["A", "B"], tolerance=M.Tolerance(0.0, 10.0)
    )
    assert (cand, notes) == ({"G": ["A", "B"]}, {})
    for f, want in (
        ("H2[15N]O6-", True),
        ("CH4[15N]O6-", True),
        ("H[15N]NO6-", True),
        ("H2^NO6-", True),
        ("[15N]O3-", False),
        ("CHO3-", False),
        ("C2F3O2-", False),
        ("C3H2F3O2-", False),
        ("CH5N2O+", False),
        ("C2H4NO4-", False),
        ("H2O4S-", False),
    ):
        assert M.polyoxy_inorganic(f) is want, f


def test_an_absent_organic_reader_takes_nothing_by_the_polyoxy_rule():
    """peaky: test_an_absent_organic_reader_takes_nothing_by_the_polyoxy_rule.
    The polyoxy rule needs an organic reader the sample HOLDS: an absent
    fluorinated ion that reads the H2[15N]O6- peak as C2F3O2- cannot have made
    it, so the cluster keeps its fragment. The same ion present (an MS1
    centroid, no MS2 survivor) still outranks it."""
    T_, FC = "C6H12[15N]O9-", "C9H14F3O4-"
    steps = []
    for e, x in zip(NCE, (1000.0, 700.0, 400.0, 100.0)):
        pk = {T_: x}
        if x < 1000:
            pk.update({"[15N]O3-": 0.5 * (1000 - x), "H2[15N]O6-": 0.5 * (1000 - x)})
        steps.append((e, pk))
    one = _run(T_, steps, (T_,), {T_: 1.0})
    two = _run(T_, steps, (T_, FC), {T_: 1.0, FC: 0.0})
    a = one.fragments.sort_values("key", key=lambda k: k.str.len()).reset_index(
        drop=True
    )
    b = two.fragments.sort_values("key", key=lambda k: k.str.len()).reset_index(
        drop=True
    )
    assert list(a["key"]) == ["[15N]O3-", "H2[15N]O6-"]
    assert list(b["key"]) == ["[15N]O3-", "C2F3O2- | H2[15N]O6-"]
    assert list(a["call"]) == list(b["call"]) == [T_, T_]
    assert b.loc[1, "candidates"] == f"{T_};{FC}"
    assert b.loc[1, "weights"] == {T_: 1.0, FC: 0.0}
    assert (
        f"{FC} reads it as C2F3O2- (organic) but is absent from this sample: {T_}, "
        "which reads it only as carbon-poor polyoxy, stays a candidate"
    ) in b.loc[1, "test_note"]
    _assert_same_sums(one, two, T_)
    assert two.branching[two.branching["ion"] == FC].empty
    r = _frags(_run(T_, steps, (T_, FC), {T_: 0.9, FC: 0.1})).loc[
        "C2F3O2- | H2[15N]O6-"
    ]
    assert (r["candidates"], r["call"], r["basis"]) == (FC, FC, "composition")


def _lobe_steps(lobe_da=-0.0022, share=0.01):
    """The organonitrate target (it never fragments) and its CHO co-isolate
    falling into C11H13O+, whose line carries a weak centroid `lobe_da` beside
    it holding `share` of it - 2.2 mDa below, it reads as C7H14[15N]O3+, a
    sub-formula of the target only."""
    lobe = _mz("C11H13O+") + lobe_da
    steps = []
    for e, y in zip(NCE, (1000.0, 700.0, 400.0, 100.0)):
        pk = {ON: 1000.0, ON_CO: y}
        if y < 1000:
            pk["C11H13O+"] = (1 - share) * (1000 - y)
            pk[lobe] = share * (1000 - y)
        steps.append((e, pk))
    return steps


def test_a_side_lobe_of_a_brighter_line_is_not_a_fragment():
    """peaky: test_a_side_lobe_of_a_brighter_line_is_not_a_fragment, on the
    core's flags. read_window flags the centroid 2.2 mDa below a line 99x
    brighter a side lobe: it is no fragment, the target takes nothing and its
    branching is empty. Unlike peaky, a lobe is out of the TIC, as
    spectrum_counts counts it. With no resolution reported it is the target's
    by composition, and the target's products then outgrow what it lost."""
    w = _run(ON, _lobe_steps(), (ON, ON_CO), resolution=170000.0)
    assert list(w.fragments["key"]) == ["C11H13O+"]
    assert w.branching[w.branching["ion"] == ON].empty
    sat = w.roles[w.roles["role"] == "satellite"]
    assert len(sat) == 3 and (sat["key"] == "").all()
    # out of the TIC: the counts of spectrum_counts
    rows, _ = _readings(ON, _lobe_steps(), (ON, ON_CO), resolution=170000.0)
    counts = {c.spectrum: c.tic for c in M.spectrum_counts(rows)}
    assert w.tic.to_dict() == pytest.approx(counts)
    y = np.array([1000.0, 700.0, 400.0, 100.0])
    assert np.allclose(w.tic, 1000 + y + 0.99 * (1000 - y))
    # the co-isolate gives its line 99 % of what it loses (the lobe, the other
    # 1 %, is out of the TIC with which the fractions shrink): no breach
    bco, _, _ = _sums(w, ON_CO)
    t, y = w.tic.to_numpy()[1:], y[1:]
    assert np.allclose(bco, 0.99 * (1000 - y) / t / (1000 / 2000 - y / t))
    assert not any(_flags(w, ON_CO))
    # no resolution reported: no width, no test - the target's by composition
    bare = _run(ON, _lobe_steps(), (ON, ON_CO))
    r = _frags(bare).loc["C7H14[15N]O3+"]
    assert (r["call"], r["basis"]) == (ON, "composition")
    assert _flags(bare, ON)[1:] == [True, True, True]


# ----------------------------------------------- peaky's public fixtures ----
def _mascope(formula: str) -> str:
    """Peaky's fragment key in Mascope's notation, re-sorted."""
    return " | ".join(
        sorted(M.format_ion(*M.parse_ion(f)) for f in formula.split(" | "))
    )


def _nan(x):
    return NAN if x is None else x


def _attributed(window: dict) -> M.WindowAttribution:
    """A golden window read over its spectra in peaky_hygiene.json, as the
    readings route reads one, and attributed with peaky's MS1 shares."""
    (h,) = [
        w
        for w in _HYGIENE["windows"]
        if (w["fixture"], w["parent_mz"]) == (window["fixture"], window["parent_mz"])
    ]
    assert h["window_ions"] == window["window_ions"]
    spectra = {
        s["spectrum"]: {
            "mz": s["mz"],
            "intensity": s["intensity"],
            "signal_to_noise": [_nan(x) for x in s["signal_to_noise"]],
            "resolution": [_nan(x) for x in s["resolution"]],
        }
        for s in h["spectra"]
    }
    ions = window["window_ions"]
    rows = M.ladder_gate(
        M.read_window(
            spectra, {i: i for i in ions}, k_max=M.LADDER_K, offset_ppm=h["offset_ppm"]
        )
    )
    shares = {k: _nan(v) for k, v in window["ms1_shares"].items()}
    return M.attribute_window(rows, window["spectra"], ions, ms1_shares=shares)


@pytest.fixture(scope="module")
def golden():
    return [(g, _attributed(g)) for g in _PEAKY["windows"]]


def _peaky_tic(w) -> pd.Series:
    """The TIC as peaky counts it: a side lobe in (unexplained), a ghost out."""
    r = w.roles[w.roles["role"] != "harmonic"]
    r = r.assign(intensity=r["intensity"].fillna(0.0))
    tic = r.groupby("spectrum", sort=False)["intensity"].sum()
    return tic.reindex(list(w.spectra)).fillna(0.0)


def test_peaky_fixtures_give_peakys_calls_and_weights(golden):
    """Every fragment of every window peaky analyses on its three public
    fixtures: the same fragments, candidates, call, basis, weight source,
    excluded and weights, read by this core over the same spectra."""
    n = 0
    for g, w in golden:
        fr = _frags(w)
        assert set(fr.index) == {_mascope(f[0]) for f in g["fragments"]}, g["parent_mz"]
        for key, cands, call, basis, weights, src, excluded in g["fragments"]:
            r = fr.loc[_mascope(key)]
            got = (
                r["candidates"],
                r["call"],
                r["basis"],
                r["weight_source"],
                r["excluded"],
            )
            assert got == (cands, call, basis, src, excluded), (g["parent_mz"], key)
            assert r["weights"] == pytest.approx(weights, abs=1e-9), (
                g["parent_mz"],
                key,
            )
            n += 1
    assert n == 75
    calls = [r for _, w in golden for r in w.fragments.itertuples()]
    assert {r.basis for r in calls} == {"composition", "ambiguous"}
    assert sum(r.basis == "ambiguous" for r in calls) == 32


def test_peaky_fixtures_branching_differs_only_by_the_side_lobes_tic(golden):
    """Peaky keeps a side lobe's peaks in the TIC, unexplained; this core keeps
    every flagged peak out (ms2.md section 10). With peaky's TIC the branching
    is peaky's to 1e-9 in every window; with this core's it is too wherever
    no lobe is flagged, and the calls are the same under either TIC."""
    lobed = 0
    for g, w in golden:
        want = {
            (s, i, _mascope(f)): tuple(_nan(x) for x in v)
            for s, i, f, *v in g["branching"]
        }
        held = {k: [c for c in v if c not in w.absent] for k, v in w.candidates.items()}
        tic = _peaky_tic(w)
        for br, exact in (
            (M.branching(w.ion_int, w.frag_int, tic, w.weights, held), True),
            (w.branching, not (w.roles["role"] == "satellite").any()),
        ):
            got = {
                (r.spectrum, r.ion, r.key): (
                    r.weight,
                    r.frag_gain,
                    r.ion_loss,
                    r.branching,
                )
                for r in br.itertuples()
            }
            assert set(got) == set(want), g["parent_mz"]
            if exact:
                for k, v in want.items():
                    assert got[k] == pytest.approx(v, abs=1e-8, nan_ok=True), (g, k)
        lobed += (w.roles["role"] == "satellite").any()
        shared = M.shared_presence(w.roles, w.candidates, w.spectra, absent=w.absent)
        att = M.attribute_fragments(
            w.ion_int,
            w.frag_int,
            tic,
            {k: list(v) for k, v in w.candidates.items()},
            {k: _nan(v) for k, v in g["ms1_shares"].items()},
            shared=shared,
        )
        assert list(att["call"]) == list(w.fragments["call"])
    assert lobed == 5  # windows whose side lobes move this core's branching


def test_the_exploratory_file_calls(golden):
    """peaky: test_exploratory_file_calls (the calls). C9H11+ in the 179.107
    window: the intact test would hand it to the 0.55 % co-isolate, but the
    guard withdraws the call; a shared fragment's weights are the
    lowest-energy survivors; the losses follow the candidates. The guard's
    numbers are fractions of a TIC this core keeps the window's 11 side lobes
    out of; with them in, as peaky counts, they are peaky's."""
    w = {
        (g["fixture"], g["parent_mz"]): x
        for g, x in golden
        if g["fixture"] == "ms2_nh4_exploratory"
    }
    x179 = w["ms2_nh4_exploratory", 179.1069]
    assert (x179.roles["role"] == "satellite").sum() == 11
    withdrawn = (
        "intact test withdrawn: it left C11H16^NO+, but the fragment's TIC fraction "
        "grew by {} at 179.1069@hcd10.00, more than the {} C11H16^NO+ held at the "
        "lowest energy (its precursor and the fragments only it can make)"
    )
    c9 = _frags(x179).loc["C9H11+"]
    assert c9["test_note"] == withdrawn.format("0.008398", "0.005575")
    assert c9["excluded"] == "" and c9["weights"]["C11H15O2+"] > 0.99
    att = M.attribute_fragments(
        x179.ion_int,
        x179.frag_int,
        _peaky_tic(x179),
        {k: list(v) for k, v in x179.candidates.items()},
        shared=M.shared_presence(x179.roles, x179.candidates, x179.spectra),
    ).set_index("key")
    assert att.loc["C9H11+", "test_note"] == withdrawn.format("0.008291", "0.005528")
    w136 = _frags(w["ms2_nh4_exploratory", 136.0213])
    assert w136.loc["C2H3NS+", "weights"] == pytest.approx(
        {"C7H6NS+": 0.87152, "C4H10NS2+": 0.12848}, abs=1e-6
    )
    assert w136.loc["C2H3NS+", "weight_source"] == "ms2 survivors"
    assert tuple(w136.loc["C2H3NS+", ["candidates", "losses"]]) == (
        "C7H6NS+;C4H10NS2+",
        "C7H6NS+: C5H3; C4H10NS2+: H2S + C2H5",
    )
    w137 = _frags(w["ms2_nh4_exploratory", 137.0572])
    assert tuple(w137.loc["C4H8[15N]O3+", ["candidates", "losses"]]) == (
        "C4H10^NO4+;C5H14^NO3+",
        "C4H10^NO4+: H2O; C5H14^NO3+: H2 + CH4",
    )
    for x in w.values():
        for r in x.fragments.itertuples():
            assert [s.split(": ")[0] for s in r.losses.split("; ")] == (
                r.candidates.split(";")
            )


# ---------------------------------------------------------------- the fuzz ----
def _random_window(rng):
    n_spec, n_ion, n_frag = rng.integers(2, 7), rng.integers(1, 5), rng.integers(1, 6)
    idx = [f"e{i}" for i in range(n_spec)]
    ions = [f"I{i}" for i in range(n_ion)]

    def sparse(shape):
        v = rng.uniform(0, 1000, shape)
        v[rng.random(shape) < 0.4] = 0.0
        return v

    ion_int = pd.DataFrame(sparse((n_spec, n_ion)), index=idx, columns=ions)
    for c in ions:  # some ions in no MS2 spectrum at all
        if rng.random() < 0.25:
            ion_int[c] = 0.0
    keys = [f"F{i}" for i in range(n_frag)]
    frag_int = pd.DataFrame(sparse((n_spec, n_frag)), index=idx, columns=keys)
    cands = {
        k: list(rng.choice(ions, size=rng.integers(1, n_ion + 1), replace=False))
        for k in keys
    }
    tic = ion_int.sum(axis=1) + frag_int.sum(axis=1) + rng.uniform(0, 500, n_spec)
    if rng.random() < 0.2:
        tic.iloc[rng.integers(n_spec)] = 0.0
    shares = {}
    for c in ions:
        u = rng.random()
        if u < 0.3:
            shares[c] = 0.0
        elif u < 0.45:
            shares[c] = NAN
        elif u < 0.9:
            shares[c] = float(rng.uniform(0, 1))
    shared = None
    if rng.random() < 0.7:
        shared = pd.DataFrame(
            rng.random((n_spec, n_frag)) < 0.6, index=idx, columns=keys
        )
    return ion_int, frag_int, tic, cands, (shares or None), shared


def test_weights_sum_to_1_and_absent_ions_weigh_0_under_a_seeded_fuzz():
    """Random windows: every fragment's weights cover its candidates and sum to
    1 (to 0 for 'absent only', the only call no ion takes), an absent ion (no
    precursor at any energy, a measured MS1 share of 0) always weighs 0, a call
    on an ion gives it all, the basis and source are named ones - and the
    split alone keeps the same rules."""
    rng = np.random.default_rng(399)
    seen = set()
    for _ in range(400):
        ion_int, frag_int, tic, cands, shares, shared = _random_window(rng)
        att = M.attribute_fragments(
            ion_int, frag_int, tic, cands, shares, shared=shared
        )
        absent = set(
            M.absent_ions(list(ion_int.columns), ion_int.max().to_dict(), shares)
        )
        for r in att.itertuples():
            cs = r.candidates.split(";")
            assert list(r.weights) == cs
            assert r.basis in M.BASES and r.weight_source in M.WEIGHT_SOURCES
            seen.add((r.basis, r.weight_source))
            if r.basis == M.BASIS_ABSENT:
                assert r.call == "" and set(cs) <= absent
                assert sum(r.weights.values()) == 0
                continue
            assert sum(r.weights.values()) == pytest.approx(1.0, abs=1e-12)
            assert all(r.weights[c] == 0 for c in cs if c in absent)
            assert all(v >= 0 for v in r.weights.values())
            if r.call != "ambiguous":
                assert r.weights[r.call] == 1.0
            assert set(filter(None, r.excluded.split(";"))) <= set(cs)
            assert all(r.weights[c] == 0 for c in filter(None, r.excluded.split(";")))
        surv = ion_int.iloc[0].to_dict()
        first = {
            c: (str(ion_int.index[i]), float(ion_int[c].iloc[i]))
            for c in ion_int.columns
            for i in [int(np.argmax(ion_int[c].to_numpy() > 0))]
            if ion_int[c].iloc[i] > 0
        }
        for cs in cands.values():
            w, src, _ = M.share_weights(cs, surv, shares, first)
            assert src in M.WEIGHT_SOURCES and set(w) == set(cs)
            assert sum(w.values()) == pytest.approx(1.0, abs=1e-12)
            if any(c not in absent for c in cs):
                assert all(w[c] == 0 for c in cs if c in absent)
    # the fuzz reached every basis and most sources
    assert {b for b, _ in seen} == set(M.BASES)
    assert len({s for _, s in seen}) >= 7


# ---------------------------------------------------- inputs, determinism ----
def test_bad_windows_are_refused():
    rows, specs = _readings(X, _mixture(), (X, Y))
    with pytest.raises(ValueError, match="at least one window ion"):
        M.attribute_window(rows, specs, [])
    with pytest.raises(ValueError, match="spectra must be unique"):
        M.attribute_window(rows, [specs[0], specs[0]], [X, Y])
    with pytest.raises(ValueError, match="window ions must be unique"):
        M.attribute_window(rows, specs, [X, Y, X])
    with pytest.raises(ValueError, match="not in the order"):
        M.attribute_window(rows, specs, [X])
    # a spectrum the breakdown leaves out is read by nobody
    w = M.attribute_window(rows, specs[1:], [X, Y])
    assert list(w.tic.index) == specs[1:] and specs[0] not in set(w.roles["spectrum"])
    with pytest.raises(KeyError):
        M.table_frame([{"key": "a"}], M.ATTRIBUTION_COLUMNS)


def test_the_tables_are_typed():
    """Every table has its documented columns and dtypes, empty or not."""
    w = _run(X, _mixture(), (X, Y))
    empty = _run(
        "C10H17+", [(1, {"C10H17+": 1.0}), (5, {"C10H17+": 1.0})], ("C10H17+",)
    )
    for frame, columns in (
        (w.roles, M.ROLES_COLUMNS),
        (w.fragments, M.FRAGMENTS_COLUMNS),
        (w.branching, M.BRANCHING_COLUMNS),
        (empty.fragments, M.FRAGMENTS_COLUMNS),
        (empty.branching, M.BRANCHING_COLUMNS),
        (
            M.attribute_fragments(w.ion_int, w.frag_int, w.tic, w.candidates),
            M.ATTRIBUTION_COLUMNS,
        ),
    ):
        assert list(frame.columns) == list(columns)
        for col, want in columns.items():
            assert frame[col].dtype == pd.Series([], dtype=want).dtype, (col, want)
    assert M.format_weights({X: 2 / 3, Y: 1 / 3}) == f"{X}=0.666667;{Y}=0.333333"


_SEED_SCRIPT = r"""
import json, sys
sys.path.insert(0, sys.argv[2])
import test_ms2_attribute as T
for g in T._PEAKY["windows"]:
    w = T._attributed(g)
    print(w.fragments.to_json(orient="split", double_precision=12))
    print(w.branching.to_json(orient="split", double_precision=12))
"""


def test_the_same_input_gives_the_same_bytes_under_any_hash_seed(tmp_path):
    """Every golden window attributed in a process of its own per hash seed:
    the same bytes."""
    outs = []
    for seed in ("0", "8"):
        p = subprocess.run(
            [sys.executable, "-c", _SEED_SCRIPT, "", str(Path(__file__).parent)],
            cwd=tmp_path,
            env=dict(os.environ, PYTHONHASHSEED=seed),
            capture_output=True,
            timeout=300,
        )
        assert p.returncode == 0, p.stderr.decode()
        outs.append(p.stdout)
    assert outs[0] == outs[1] and outs[0].count(b"\n") == 2 * len(_PEAKY["windows"])


#: What the core attributes on peaky's public fixtures, by its version: a digest
#: of every golden window's fragments and branching. The breakdown route caches
#: under CORE_VERSION, so a change to a call, a weight or a branching has to
#: raise it, as a change to a reading does (test_ms2_hygiene.py).
_ATTRIBUTION_BY_VERSION = {
    1: "4b70cb456626bead495f3072f6bd2a51c3e1f1fde687c9728944784561f4f8a7",
}


def _attribution_digest() -> str:
    digest = hashlib.sha256()
    for g in _PEAKY["windows"]:
        w = _attributed(g)
        for r in w.fragments.itertuples(index=False):
            fields = r._asdict()
            fields["mz"] = f"{r.mz:.6f}"
            fields["weights"] = {k: f"{v:.9f}" for k, v in r.weights.items()}
            digest.update(repr(sorted(fields.items())).encode())
        for r in w.branching.itertuples(index=False):
            v = [f"{x:.9f}" for x in (r.weight, r.frag_gain, r.ion_loss, r.branching)]
            digest.update(repr((r.spectrum, r.ion, r.key, *v)).encode())
    return digest.hexdigest()


def test_the_cores_version_is_raised_with_what_it_attributes():
    """CORE_VERSION names what the core attributes too: on peaky's public
    fixtures, the calls and branching this version pins. A failure here is a
    change to an attribution: raise CORE_VERSION, and add the digest this test
    reads now under it."""
    assert _ATTRIBUTION_BY_VERSION.get(M.CORE_VERSION) == _attribution_digest(), (
        f"the attribution changed: raise CORE_VERSION ({M.CORE_VERSION}) and pin "
        f"{_attribution_digest()} under it"
    )


# --------------------------------------------------------------- the doc ----
def test_every_attribution_threshold_is_named_in_the_doc_with_its_value():
    """docs/ms2.md section 6 lists every constant of the attribution, by name,
    with the value the code holds; section 12 names every basis, weight source
    and column."""
    doc = DOC.read_text(encoding="utf-8")
    table = {
        m.group(1): m.group(2)
        for m in re.finditer(r"^\| `(\w+)` \| `([^`]+)`", doc, flags=re.MULTILINE)
    }
    for name in (
        "INTACT_FRACTION",
        "BRANCHING_FLAG",
        "ONSET_STRAY_SHARE",
        "POLYOXY_MAX_C",
        "POLYOXY_MIN_O",
    ):
        assert float(table[name]) == getattr(AT, name), name
    section = doc.split("## 12. ")[1].split("\n## ")[0]
    for name in (*M.BASES, *M.WEIGHT_SOURCES):
        assert f"`'{name}'`" in section, name
    for columns in (M.ROLES_COLUMNS, M.FRAGMENTS_COLUMNS, M.BRANCHING_COLUMNS):
        for col in columns:
            assert f"`{col}`" in section, col
