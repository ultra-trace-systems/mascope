"""The assignment repeats script's own logic.

``tooling/assignment_perf/repeats.py`` counts how much of a pass's envelope
work asks a question the pass already answered. The pass is exercised by
running it; here: what tells two files apart, what makes two questions one,
the count itself, and the table. No database, no backend.
"""

import importlib.util
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np


ROOT = Path(__file__).resolve().parents[3] / "tooling" / "assignment_perf"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(
        f"assignment_perf_{name}", ROOT / f"{name}.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


repeats = _load("repeats")


@dataclass(frozen=True)
class Power:
    """A resolving power as a file's instrument function gives one."""

    at_200: float

    def __call__(self, mz: float) -> float:
        return self.at_200 * (200.0 / mz) ** 0.5


# --- telling files apart --------------------------------------------------------


def test_two_objects_of_one_resolving_power_are_one_file():
    assert repeats.fingerprint(Power(140_000.0)) == repeats.fingerprint(
        Power(140_000.0)
    )


def test_two_resolving_powers_are_two_files():
    assert repeats.fingerprint(Power(140_000.0)) != repeats.fingerprint(
        Power(120_000.0)
    )


def test_no_resolving_power_and_a_constant_one():
    assert repeats.fingerprint(None) is None
    assert repeats.fingerprint(5000) == ("constant", 5000.0)


def test_a_resolving_power_that_cannot_be_read_is_still_told_apart():
    def broken(mz):
        raise ValueError("no instrument function")

    assert repeats.fingerprint(broken) == ("function", None, None, None, None)


def test_the_audit_numbers_files_by_fingerprint_not_by_object():
    audit = repeats.Audit()
    first, again, other = Power(140_000.0), Power(140_000.0), Power(90_000.0)
    assert audit.file_of(first) == audit.file_of(again) == 0
    assert audit.file_of(other) == 1
    assert audit.file_of(None) is None


# --- what makes two questions one -----------------------------------------------


def test_equal_arrays_digest_alike_and_unequal_ones_apart():
    a = np.array([100.0, 101.0033])
    assert repeats.digest((a, 0.01)) == repeats.digest((a.copy(), 0.01))
    assert repeats.digest((a, 0.01)) != repeats.digest((a + 1e-9, 0.01))
    assert repeats.digest((a, 0.01)) != repeats.digest((a, 0.02))


def test_a_list_and_its_flattening_digest_apart():
    assert repeats.digest([["a"], "b"]) != repeats.digest(["a", "b"])


def test_a_dict_digests_whatever_its_order():
    assert repeats.digest({"C": 6, "H": 12}) == repeats.digest({"H": 12, "C": 6})


def test_an_unlabelled_ion_reads_no_purity():
    plain, _ = repeats._fine_structure("C6H12O6", 1, purity=0.98)
    assert plain == ("C6H12O6", 1, None, None)
    labelled, _ = repeats._fine_structure("C6H12^NO6", 1, purity=0.98)
    assert labelled == ("C6H12^NO6", 1, 0.98, None)


def test_the_resolved_envelope_is_asked_at_its_file():
    power = Power(140_000.0)
    ion, file = repeats._resolved("C6H13O6+", 1, 0.01, power)
    assert ion == ("C6H13O6+", 1, 0.01, None)
    assert file is power


# --- the count ---------------------------------------------------------------------


def test_a_repeat_is_a_call_for_an_ion_at_a_file_it_was_asked_at():
    tally = repeats.Tally()
    tally.count(ion=1, file=0, took=2.0, answer=10)
    tally.count(ion=1, file=0, took=3.0, answer=10)
    tally.count(ion=2, file=0, took=5.0, answer=20)
    row = tally.row()
    assert (row["calls"], row["questions"], row["ions"]) == (3, 2, 2)
    assert (row["repeat_calls"], row["repeat_s"]) == (1, 3.0)
    assert row["other_file_calls"] == 0
    assert row["seconds"] == 10.0


def test_a_repeat_a_memo_answered_is_told_from_one_worked_out_again():
    tally = repeats.Tally()
    tally.count(ion=1, file=0, took=0.004, answer=10)
    tally.count(ion=1, file=0, took=0.000002, answer=10)
    tally.count(ion=1, file=0, took=0.003, answer=10)
    row = tally.row()
    assert row["repeat_calls"] == 2
    assert (row["again_calls"], row["again_s"]) == (1, 0.003)


def test_a_function_whose_answers_are_not_compared_says_so():
    tally = repeats.Tally(compared=False)
    tally.count(ion=1, file=0, took=1.0, answer=0)
    tally.count(ion=1, file=1, took=1.0, answer=0)
    row = tally.row()
    assert row["ions_at_several_files"] == 1
    assert row["ions_with_one_answer"] is None
    table = repeats.render({"repeats": [{"function": "a.b.c", **row}]})
    assert table.splitlines()[-1].endswith("| 1 | not compared |")


def test_an_ion_asked_at_another_file_is_counted_apart_from_a_repeat():
    tally = repeats.Tally()
    tally.count(ion=1, file=0, took=1.0, answer=10)
    tally.count(ion=1, file=1, took=4.0, answer=10)
    tally.count(ion=1, file=1, took=2.0, answer=10)
    row = tally.row()
    assert (row["repeat_calls"], row["repeat_s"]) == (1, 2.0)
    assert (row["other_file_calls"], row["other_file_s"]) == (1, 4.0)
    assert row["files"] == 2


def test_ions_asked_at_several_files_are_split_by_whether_the_answer_held():
    tally = repeats.Tally()
    for ion, file, answer in [
        (1, 0, 10),
        (1, 1, 10),
        (2, 0, 20),
        (2, 1, 21),
        (3, 0, 30),
    ]:
        tally.count(ion=ion, file=file, took=1.0, answer=answer)
    row = tally.row()
    assert row["ions_at_several_files"] == 2
    assert row["ions_with_one_answer"] == 1


def test_a_wrapped_function_answers_as_before_and_is_counted():
    audit = repeats.Audit()
    target = repeats.Target(
        "m", "f", lambda formula, resolution: (formula, resolution), "a test"
    )
    calls = []

    def real(formula, resolution):
        calls.append(formula)
        return formula.lower()

    counted = audit.wrap(target, real)
    power = Power(140_000.0)
    assert counted("C6H12", power) == "c6h12"
    assert counted("C6H12", Power(140_000.0)) == "c6h12"
    assert counted("C7H14", resolution=power) == "c7h14"
    assert calls == ["C6H12", "C6H12", "C7H14"]
    (row,) = audit.rows()
    assert row["function"] == "m.f"
    assert (row["calls"], row["questions"], row["repeat_calls"]) == (3, 2, 1)


def test_a_call_the_key_cannot_read_is_still_a_call():
    audit = repeats.Audit()

    def unreadable(*args, **kwargs):
        raise TypeError("not the arguments this was written for")

    counted = audit.wrap(repeats.Target("m", "g", unreadable, "a test"), lambda x: x)
    assert counted(1) == 1
    assert audit.rows()[0]["calls"] == 1


def test_every_target_names_a_key_with_the_functions_own_parameters():
    # The keys mirror the signatures of the functions they read; a target
    # whose key no longer accepts the call counts nothing useful. The
    # library's are importable here, so their signatures are held to.
    import inspect

    for target in repeats.TARGETS:
        if not target.module.startswith("mascope_tools"):
            continue
        real = getattr(importlib.import_module(target.module), target.name)
        assert list(inspect.signature(target.key).parameters) == list(
            inspect.signature(real).parameters
        ), target.name


# --- the table ----------------------------------------------------------------------


def test_the_table_ranks_by_seconds_and_gives_the_repeat_share():
    tally = repeats.Tally()
    tally.count(ion=1, file=0, took=1.0, answer=1)
    tally.count(ion=1, file=0, took=3.0, answer=1)
    slow = {"function": "pkg.line_model.resolve_lines", **tally.row()}
    fast = {**slow, "function": "pkg.line_model.predict_isotopes", "seconds": 1.0}
    table = repeats.render(
        {
            "use": "repeats, whole",
            "n": 4,
            "commit": "abc",
            "pass_s": 12.0,
            "repeats": [fast, slow],
        }
    )
    rows = [line for line in table.splitlines() if line.startswith("| `")]
    assert rows[0].startswith(
        "| `line_model.resolve_lines` | 2 | 4.0 | 1 | 1 (50 %) | 3.0 (75 %)"
    )
    assert rows[1].startswith("| `line_model.predict_isotopes`")
