"""Which sources a set of regimes reads: the four rules of ``read_for``."""

from types import SimpleNamespace

import pytest

from mascope_reference.selection import UNDECLARED, SourceSelection


TERPENES = SourceSelection(applies_to_contexts=("monoterpene_ox", "biogenic_soa"))
ALWAYS = SourceSelection(applies_to_contexts=("isoprene_ox",), always_active=True)


@pytest.mark.parametrize("source", [UNDECLARED, TERPENES, ALWAYS])
def test_no_environment_in_play_reads_every_source(source):
    assert source.read_for(None)


@pytest.mark.parametrize("regimes", [frozenset(), frozenset({"isoprene_ox"})])
def test_a_source_that_declares_nothing_or_is_always_active_is_read(regimes):
    assert UNDECLARED.read_for(regimes)
    assert ALWAYS.read_for(regimes)


def test_a_list_is_read_only_where_its_regimes_meet_the_set():
    assert TERPENES.read_for({"biogenic_soa", "isoprene_ox"})
    assert not TERPENES.read_for({"isoprene_ox"})
    assert not TERPENES.read_for(frozenset())


def test_a_row_reads_as_its_two_columns_say():
    row = SimpleNamespace(applies_to_contexts=["monoterpene_ox"], always_active=None)
    assert SourceSelection.from_row(row) == SourceSelection(("monoterpene_ox",))
    # An empty array declares no regimes, as a null does.
    empty = SimpleNamespace(applies_to_contexts=[], always_active=False)
    assert SourceSelection.from_row(empty) == UNDECLARED
    always = SimpleNamespace(applies_to_contexts=None, always_active=True)
    assert SourceSelection.from_row(always) == SourceSelection(always_active=True)
