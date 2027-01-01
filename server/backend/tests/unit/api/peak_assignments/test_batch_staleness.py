"""The log line of the records a consensus recompute leaves stale."""

from types import SimpleNamespace

from mascope_backend.api.new.peak_assignments.batch_staleness import (
    LEFT_BEHIND_NAMED,
    describe_left_behind,
    left_behind,
)


def _peak(peak_id, keys, old="C6H12O6", new="C7H14O6"):
    def reading(formula, role, mechanism):
        return SimpleNamespace(
            sample_batch_id="batch-1",
            batch_peak_id=peak_id,
            consensus_role=role,
            consensus_formula=formula,
            consensus_ion_formula=f"{formula}-",
            ionization_mechanism_id=mechanism,
        )

    return left_behind(reading(old, "reagent", "m1"), reading(new, "M0", "m2"), keys)


def test_the_line_names_the_key_both_readings_and_the_running_stages():
    line = describe_left_behind(
        "batch-1", [_peak("bp-1", {"known_species"})], ["search", "level"]
    )
    assert line == (
        "Consensus recompute left records stale on batch 'batch-1' "
        "| running stages: level, search "
        "| known_species on 1 batch peak(s): 'bp-1' "
        "[role=reagent, formula=C6H12O6, ion_formula=C6H12O6-, "
        "ionization_mechanism_id=m1] -> "
        "[role=M0, formula=C7H14O6, ion_formula=C7H14O6-, "
        "ionization_mechanism_id=m2]"
    )


def test_no_stage_running_reads_none():
    line = describe_left_behind("batch-1", [_peak("bp-1", {"series"})], [])
    assert "| running stages: none |" in line


def test_a_key_on_many_peaks_is_cut_and_does_not_crowd_out_another():
    many = [_peak(f"many-{i}", {"series"}) for i in range(LEFT_BEHIND_NAMED + 3)]
    line = describe_left_behind(
        "batch-1", [*many, _peak("few-0", {"known_species", "series"})], ["search"]
    )
    assert f"series on {len(many) + 1} batch peak(s)" in line
    assert line.count("'many-") == LEFT_BEHIND_NAMED
    assert "known_species on 1 batch peak(s): 'few-0'" in line
