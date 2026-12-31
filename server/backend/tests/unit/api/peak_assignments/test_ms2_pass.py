"""The MS2 pass: a sample's fragmentation spectra read over its ledger.

``ms2_pass.record_ms2_support`` reads each MS2 window of a sample over the
window ions its ledger and its batch name, through the readings route's own
read, and records on each row a window holds what its spectra say of the
row's formula and of its rivals'. Pinned on the hermetic MS2 fixture
(``tests/ms2_fixture.py``), whose spectra carry known answers:

- the injected fragments back the injected precursor's row and no other row,
  as products and as diagnostic ones, at shares of the spectrum after its
  harmonic ghost;
- a tied pair in a window both get their support recorded, and a product
  both read is diagnostic of neither; an alias is read once and said;
- a sample whose groups hold no ledger row records "no window ion", and
  every other window not read says why;
- the readings are cached where the route caches them, and the route then
  answers the same;
- nothing but the record changes on a row, and a sample whose file records no
  MS2 records nothing at all.

Neither needs a running stack or a site file: the batch's target ions, read
from the database, are stood in for (``test_ms2_pass_targets`` in the
integration tests reads them).
"""

import copy
import os
import shutil
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from ms2_fixture import answers, converted, scan_time_s

import mascope_file.io as m_io
from mascope_backend.api.new.ms2 import service as ms2_service
from mascope_backend.api.new.peak_assignments import ms2_pass, pipeline, run_config
from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
from mascope_backend.api.new.peak_assignments.row_terms import MS2_KEY
from mascope_backend.api.new.peak_assignments.run_context import (
    DECOY,
    PATHS,
    RUN,
)
from mascope_signal import ms2_store


ANSWERS = answers()
A = ANSWERS["precursors"]["A"]
B = ANSWERS["precursors"]["B"]
A_ION, A_CO, B_ION = A["formula"], A["co_isolate"]["formula"], B["formula"]
A_KEY = "195.0877@hcd10.00"
B_KEY = "163.1230@hcd30.00"
#: A rival of A's ion 2.68 mDa below it, beyond the reading tolerance there
#: (0.98 mDa), so read beside it: two of A's three fragments are its
#: sub-formulas as well.
A_RIVAL = "C5H13N3O5+"
#: A rival 1.34 mDa above A's ion that reads none of its fragments.
A_FAR_RIVAL = "C10H13NO3+"
#: An alias of A's ion: N[15N] in the place of CHO, 0.44 mDa above it,
#: inside the reading tolerance.
A_ALIAS = "C7H10[15N]N5O+"
#: An ion of no window of the fixture.
ELSEWHERE = "C6H13O6+"
#: An ion 0.97 Da above B's: in B's window drawn at the 2.0 Da its interleaved
#: group also took, outside one drawn at its 1.0 Da.
NEAR_B = "C6H14NO4+"
#: An ion the core cannot read: it holds no table for sodium.
SODIATED = "C8H24O4Si4Na+"


def _convert(shape, filestore):
    with converted(shape, filestore) as done:
        yield SimpleNamespace(
            filename=done.props.filename,
            sample_dir=done.sample_dir,
            groups=ANSWERS["shapes"][shape]["answers"]["groups"],
        )


@pytest.fixture(scope="module")
def stepped(tmp_path_factory):
    """The stepped-energy shape: A at four energies, B at one."""
    yield from _convert("stepped", tmp_path_factory.mktemp("filestore_stepped"))


@pytest.fixture
def interleaved(tmp_path):
    """The interleaved shape: B's group isolated at 1.0 and 2.0 Da. For one
    test at a time: a shape presented inside another reads its own filestore
    until it is left."""
    yield from _convert("interleaved", tmp_path)


@pytest.fixture(autouse=True)
def _cold_cache(request):
    """Every test starts with nothing cached in its file's store."""
    for name in ("stepped", "interleaved"):
        if name in request.fixturenames:
            filename = request.getfixturevalue(name).filename
            shutil.rmtree(
                f"{ms2_store.store_path(filename)}/{ms2_store.READINGS_CACHE}",
                ignore_errors=True,
            )


def _sample(stored, polarity="+", t0=None, t1=None):
    return SimpleNamespace(
        sample_item_id="si-ms2-pass",
        sample_file_id="sf-ms2-pass",
        sample_batch_id="sb-ms2-pass",
        filename=stored.filename,
        sample_item_name="MS2 fixture",
        t0=t0,
        t1=t1,
        polarity=polarity,
    )


def _mz(ion: str) -> float:
    return ms2_pass._named(ion).mz


def _row(peak, ion, *, tier="assigned", intensity=1e4, role="M0", mz=None, **prov):
    return {
        "sample_peak_id": peak,
        "sample_peak_mz": _mz(ion) if mz is None else mz,
        "sample_peak_intensity": intensity,
        "role": role,
        "assigned_formula": ion.rstrip("+-"),
        "ion_formula": ion,
        "tier": tier,
        "is_tie": prov.pop("is_tie", False),
        "level": "5a",
        "provenance": {"fit_score": 0.9, **prov},
    }


def _rival_set(*ions, unseparated=True):
    return {
        "rival_set": {
            "rivals": [{"ion_formula": ion, "unseparated": unseparated} for ion in ions]
        }
    }


async def _pass(sample, rows, targets=(), mechanism_ids=("im-1",)):
    read = AsyncMock(return_value=[ms2_pass._named(t) for t in targets])
    with patch.object(ms2_pass, "batch_target_ions", read):
        summary = await ms2_pass.record_ms2_support(sample, rows, list(mechanism_ids))
    return summary, read


def _windows(row) -> list[dict]:
    return row["provenance"][MS2_KEY]["windows"]


def _spectrum(group_key: str) -> dict:
    """The fixture's spectrum of the stepped shape's group ``group_key``."""
    (group,) = [
        g
        for g in ANSWERS["shapes"]["stepped"]["answers"]["groups"]
        if ms2_store.group_key(g["parent_peak_mz"], g["activation"]) == group_key
    ]
    return ANSWERS["spectra"][group["spectrum"]]


def _keys(stored, parent: float) -> list[str]:
    return [
        ms2_store.group_key(g["parent_peak_mz"], g["activation"])
        for g in stored.groups
        if g["parent_peak_mz"] == parent
    ]


@contextmanager
def _props(stored, **changes):
    """The file's props with ``changes``, for the test's duration."""
    props = m_io.read_props(stored.filename)
    m_io.update_props(stored.filename, changes)
    try:
        yield
    finally:
        m_io.update_props(
            stored.filename, {key: props.get(key) for key in changes} or {}
        )


class TestTheFixturesFragments:
    """The injected fragments back the injected precursor's row and no
    other."""

    @pytest.mark.asyncio
    async def test_back_the_precursors_row_and_no_other(self, stepped):
        rows = [
            _row("pa", A_ION, intensity=2e5),
            _row("pco", A_CO, tier="candidate", intensity=5e4),
            _row("pb", B_ION, intensity=1e5),
            _row("pelse", ELSEWHERE),
        ]
        summary, _ = await _pass(_sample(stepped), rows, targets=[A_ION, B_ION])

        a, co, b, elsewhere = rows
        (window,) = _windows(a)
        assert window["group"] == A_KEY
        assert window["read"] is True
        assert (window["ion"], window["role"]) == (A_ION, "target")
        assert [e["group"] for e in window["energies"]] == _keys(stepped, 195.0877)
        fragments = sorted(f["formula"] for f in A["fragments"])
        for energy in window["energies"]:
            assert energy["products"] == 3
            assert sorted(energy["diagnostic_products"]) == fragments
            assert energy["diagnostic"] == 3
            assert energy["diagnostic_share"] == energy["products_share"]

        (window,) = _windows(co)
        assert (window["ion"], window["role"]) == (A_CO, "co_isolate")
        assert all(e["products"] == 0 for e in window["energies"])
        assert all(e["diagnostic_products"] == [] for e in window["energies"])

        (window,) = _windows(b)
        assert window["group"] == B_KEY
        (energy,) = window["energies"]
        assert sorted(energy["diagnostic_products"]) == sorted(
            f["formula"] for f in B["fragments"]
        )

        assert MS2_KEY not in elsewhere["provenance"]
        assert summary["groups"] == summary["groups_read"] == 5
        assert summary["windows_read"] == 2
        assert summary["rows"] == 3
        assert summary["groups_not_read"] == {}
        # A target ion that is a row's is named once
        assert summary["ions_left_out"] == 0

    @pytest.mark.asyncio
    async def test_a_row_with_no_provenance_yet_gains_one(self, stepped):
        rows = [{**_row("pa", A_ION), "provenance": None}]
        await _pass(_sample(stepped), rows)

        assert _windows(rows[0])[0]["role"] == "target"

    @pytest.mark.asyncio
    async def test_share_the_spectrum_after_its_harmonic_ghost(self, stepped):
        rows = [_row("pa", A_ION)]
        await _pass(_sample(stepped), rows)

        noise = ANSWERS["noise"]
        for energy in _windows(rows[0])[0]["energies"]:
            centroids = [
                c
                for c in _spectrum(energy["group"])["centroids"]
                if c["intensity"] / noise >= ms2_pass.NOISE_THRESHOLD
            ]
            ions = sum(
                c["intensity"] for c in centroids if c["role"] != "harmonic_ghost"
            )
            fragments = sum(
                c["intensity"] for c in centroids if c["role"] == "fragment"
            )
            assert energy["products_share"] == round(fragments / ions, 4)

    @pytest.mark.asyncio
    async def test_name_the_losses_whose_every_piece_is_named(self, stepped):
        rows = [_row("pb", B_ION)]
        await _pass(_sample(stepped), rows)

        (energy,) = _windows(rows[0])[0]["energies"]
        # CH7N is ammonia and methane; the other two losses hold a piece no
        # library names (``docs/ms2.md`` of the tools library)
        assert energy["losses"] == [{"loss": "CH7N", "pieces": ["H3N", "CH4"]}]


class TestATie:
    """Both sides of a tie are on record, and an alias is said."""

    @pytest.mark.asyncio
    async def test_a_tied_pair_in_a_window_both_get_their_support(self, stepped):
        rows = [_row("pa", A_ION, is_tie=True, **_rival_set(A_RIVAL))]
        await _pass(_sample(stepped), rows)

        (window,) = _windows(rows[0])
        (rival,) = window["rivals"]
        assert (rival["ion"], rival["role"]) == (A_RIVAL, "co_isolate")
        for own, theirs in zip(window["energies"], rival["energies"], strict=True):
            assert own["products"] == 3
            assert theirs["products"] == 2
            # The two products both read are diagnostic of neither
            assert own["diagnostic_products"] == ["C6H8N3O+"]
            assert theirs["diagnostic"] == 0

    @pytest.mark.asyncio
    async def test_the_grid_rivals_are_named_too(self, stepped):
        rows = [_row("pa", A_ION, grid_rivals={"rivals": [{"ion_formula": A_RIVAL}]})]
        await _pass(_sample(stepped), rows)

        (window,) = _windows(rows[0])
        assert [r["ion"] for r in window["rivals"]] == [A_RIVAL]

    @pytest.mark.asyncio
    async def test_a_rival_the_run_separated_is_not_named(self, stepped):
        rows = [_row("pa", A_ION, **_rival_set(A_RIVAL, unseparated=False))]
        await _pass(_sample(stepped), rows)

        (window,) = _windows(rows[0])
        assert window["rivals"] == []
        assert all(e["diagnostic"] == 3 for e in window["energies"])

    @pytest.mark.asyncio
    async def test_a_rival_that_explains_nothing_is_recorded_so(self, stepped):
        rows = [_row("pa", A_ION, **_rival_set(A_FAR_RIVAL))]
        await _pass(_sample(stepped), rows)

        (rival,) = _windows(rows[0])[0]["rivals"]
        assert rival["ion"] == A_FAR_RIVAL
        assert [e["products"] for e in rival["energies"]] == [0, 0, 0, 0]

    @pytest.mark.asyncio
    async def test_a_rival_outside_the_window_is_not_named(self, stepped):
        rows = [_row("pa", A_ION, **_rival_set(ELSEWHERE))]
        await _pass(_sample(stepped), rows)

        assert _windows(rows[0])[0]["rivals"] == []

    @pytest.mark.asyncio
    async def test_the_rows_own_ion_is_not_its_rival(self, stepped):
        # Another spelling of the same ion, as another neutral and mechanism
        # can make it
        rows = [_row("pa", A_ION, **_rival_set("C8H11O2N4+"))]
        await _pass(_sample(stepped), rows)

        assert _windows(rows[0])[0]["rivals"] == []

    @pytest.mark.asyncio
    async def test_an_alias_is_read_once_and_said(self, stepped):
        rows = [_row("pa", A_ION, **_rival_set(A_ALIAS))]
        summary, _ = await _pass(_sample(stepped), rows)

        (rival,) = _windows(rows[0])[0]["rivals"]
        assert rival == {"ion": A_ALIAS, "role": None, "alias_of": A_ION}
        assert summary["ions_left_out"] == 1

    @pytest.mark.asyncio
    async def test_an_assigned_row_is_named_before_a_candidate(self, stepped):
        rows = [
            _row("pa", A_ION, tier="candidate", intensity=1e6),
            _row("palias", A_ALIAS, tier="assigned", intensity=1e3),
        ]
        await _pass(_sample(stepped), rows)

        candidate, assigned = rows
        assert _windows(assigned)[0]["role"] == "target"
        assert _windows(candidate)[0]["alias_of"] == A_ALIAS

    @pytest.mark.asyncio
    async def test_a_brighter_row_is_named_before_a_fainter_one(self, stepped):
        # Their peak ids in the other order
        rows = [
            _row("p1", A_ALIAS, intensity=1e3),
            _row("p2", A_ION, intensity=1e6),
        ]
        await _pass(_sample(stepped), rows)

        fainter, brighter = rows
        assert _windows(brighter)[0]["role"] == "target"
        assert _windows(fainter)[0]["alias_of"] == A_ION


class TestNothingMoves:
    @pytest.mark.asyncio
    async def test_a_row_gains_its_record_and_nothing_else(self, stepped):
        rows = [
            _row("pa", A_ION, is_tie=True, **_rival_set(A_RIVAL)),
            _row("pco", A_CO, tier="candidate"),
            _row("pelse", ELSEWHERE),
        ]
        before = copy.deepcopy(rows)
        await _pass(_sample(stepped), rows)

        for row in rows:
            row["provenance"].pop(MS2_KEY, None)
        assert rows == before

    @pytest.mark.asyncio
    async def test_a_sample_whose_file_records_no_ms2_records_nothing(self, stepped):
        rows = [_row("pa", A_ION)]
        before = copy.deepcopy(rows)
        streams = m_io.read_props(stepped.filename)["scan_streams"]
        ms1 = [s for s in streams if s["signature"].get("ms_order") == 1]
        with _props(stepped, scan_streams=ms1):
            summary, targets = await _pass(_sample(stepped), rows)

        assert summary is None
        assert rows == before
        targets.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_a_sample_that_holds_no_group_records_nothing(self, stepped):
        rows = [_row("pa", A_ION)]
        before = copy.deepcopy(rows)
        summary, _ = await _pass(_sample(stepped, polarity="-"), rows)

        assert summary is None
        assert rows == before

    @pytest.mark.asyncio
    async def test_a_file_that_is_not_in_the_filestore_records_nothing(self):
        sample = SimpleNamespace(
            filename="KORBI2_2026.01.09-17h43m57s_GONE.raw",
            sample_item_name="gone",
            t0=None,
            t1=None,
            polarity="+",
        )
        rows = [_row("pa", A_ION)]
        summary, _ = await _pass(sample, rows)

        assert summary is None
        assert MS2_KEY not in rows[0]["provenance"]

    @pytest.mark.asyncio
    async def test_a_file_whose_props_cannot_be_read_records_nothing(self, stepped):
        props = stepped.sample_dir / ".props"
        os.rename(props, f"{props}.away")
        try:
            summary, _ = await _pass(_sample(stepped), [_row("pa", A_ION)])
        finally:
            os.rename(f"{props}.away", props)

        assert summary is None

    @pytest.mark.asyncio
    async def test_a_file_of_another_instrument_class_records_nothing(self):
        sample = SimpleNamespace(
            filename="tof_2026.01.09-17h43m57s_sample.h5",
            sample_item_name="tof",
            t0=None,
            t1=None,
            polarity="+",
        )
        with patch.object(ms2_service, "_ms2_props") as props:
            summary, _ = await _pass(sample, [_row("pa", A_ION)])

        assert summary is None
        props.assert_not_called()


class TestWindowsNotRead:
    @pytest.mark.asyncio
    async def test_groups_that_hold_no_ledger_row_record_no_window_ion(self, stepped):
        rows = [_row("pelse", ELSEWHERE)]
        summary, _ = await _pass(_sample(stepped), rows)

        assert summary["groups"] == 5
        assert summary["groups_read"] == 0
        assert summary["groups_not_read"] == {"no_window_ion": 5}
        assert sorted(summary["not_read"]["no_window_ion"]) == sorted(
            _keys(stepped, 195.0877) + _keys(stepped, 163.123)
        )
        assert summary["windows_read"] == 0
        assert MS2_KEY not in rows[0]["provenance"]

    @pytest.mark.asyncio
    async def test_a_window_with_no_ion_at_its_key_is_not_read(self, stepped):
        rows = [_row("pco", A_CO), _row("pb", B_ION)]
        summary, _ = await _pass(_sample(stepped), rows)

        assert summary["groups_not_read"] == {"no_target": 4}
        assert summary["not_read"]["no_target"] == _keys(stepped, 195.0877)
        assert summary["groups_read"] == 1
        (window,) = _windows(rows[0])
        assert window["read"] is False
        assert window["reason"] == "no_target"
        assert "No named ion is the precursor" in window["note"]
        assert summary["rows"] == 1

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "row",
        [
            {"tier": "below_assignability"},
            {"role": "iso_child"},
        ],
        ids=["below candidate", "an isotopologue"],
    )
    async def test_a_row_that_is_no_assigned_or_candidate_reading_names_none(
        self, stepped, row
    ):
        rows = [_row("pa", A_ION, **row)]
        summary, _ = await _pass(_sample(stepped), rows)

        assert summary["groups_not_read"] == {"no_window_ion": 5}

    @pytest.mark.asyncio
    async def test_a_row_without_a_formula_names_none(self, stepped):
        rows = [{**_row("pa", A_ION), "assigned_formula": None}]
        summary, _ = await _pass(_sample(stepped), rows)

        assert summary["groups_not_read"] == {"no_window_ion": 5}

    @pytest.mark.asyncio
    async def test_a_row_whose_ion_the_core_cannot_read_says_so(self, stepped):
        rows = [
            _row("pna", SODIATED, mz=A["mz"], **_rival_set(A_ION)),
            _row("pb", B_ION),
        ]
        summary, _ = await _pass(_sample(stepped), rows)

        (window,) = _windows(rows[0])
        assert window["group"] == A_KEY
        assert window["read"] is False
        assert window["reason"] == "unreadable_ion"
        assert window["ion"] == SODIATED
        # Its rivals weigh against a reading the window cannot read: none
        assert summary["groups_not_read"] == {"no_window_ion": 4}
        assert summary["rows_unreadable"] == 1
        assert summary["rows"] == 1

    @pytest.mark.asyncio
    async def test_a_read_that_fails_leaves_the_run_as_it_is(self, stepped):
        rows = [_row("pa", A_ION)]
        failing = AsyncMock(side_effect=RuntimeError("the store went away"))
        with patch.object(ms2_service, "read_group_window", failing):
            summary, _ = await _pass(_sample(stepped), rows)

        assert summary["groups_not_read"] == {"failed": 4, "no_window_ion": 1}
        (window,) = _windows(rows[0])
        assert (window["read"], window["reason"]) == (False, "failed")
        assert window["note"] == "The read failed: RuntimeError."
        assert summary["rows"] == 0

    @pytest.mark.asyncio
    async def test_a_read_that_takes_too_long_is_given_up(self, stepped):
        rows = [_row("pa", A_ION)]
        with patch.object(ms2_pass, "WINDOW_TIMEOUT", 0.0):
            summary, _ = await _pass(_sample(stepped), rows)

        assert summary["groups_not_read"] == {"failed": 4, "no_window_ion": 1}
        assert _windows(rows[0])[0]["note"] == "The read failed: TimeoutError."


class TestTheBatchsTargets:
    @pytest.mark.asyncio
    async def test_a_target_ion_names_a_window_no_row_lies_in(self, stepped):
        summary, read = await _pass(
            _sample(stepped), [], targets=[A_ION, B_ION, ELSEWHERE]
        )

        assert summary["groups_read"] == 5
        assert summary["rows"] == 0
        read.assert_awaited_once()
        sample, mechanisms = read.await_args.args
        assert sample.sample_batch_id == "sb-ms2-pass"
        assert mechanisms == ["im-1"]

    @pytest.mark.asyncio
    async def test_the_rows_ions_are_named_before_the_targets(self, stepped):
        rows = [_row("palias", A_ALIAS)]
        await _pass(_sample(stepped), rows, targets=[A_ION])

        assert _windows(rows[0])[0]["role"] == "target"


class TestTheStore:
    @pytest.mark.asyncio
    async def test_the_readings_are_cached_where_the_route_reads_them(self, stepped):
        sample = _sample(stepped)
        first = [_row("pa", A_ION, **_rival_set(A_RIVAL)), _row("pco", A_CO)]
        cold, _ = await _pass(sample, first)
        again = [_row("pa", A_ION, **_rival_set(A_RIVAL)), _row("pco", A_CO)]
        warm, _ = await _pass(sample, again)

        assert cold["windows_cached"] == 0
        assert warm["windows_cached"] == warm["windows_read"] == 1
        assert again == first

        # The route, asked for the window's group over the same ions in the
        # same order, is served the entry the pass cached, and reads it alike
        with patch.object(ms2_service, "fetch_sample", AsyncMock(return_value=sample)):
            served = await ms2_service.get_ms2_readings(
                "si-ms2-pass", group=A_KEY, ions=",".join([A_ION, A_CO, A_RIVAL])
            )
        assert served["cached"] is True
        supported = ms2_pass.support(served["data"])
        (window,) = _windows(first[0])
        assert supported[A_ION] == window["energies"]
        assert supported[A_RIVAL] == window["rivals"][0]["energies"]

    @pytest.mark.asyncio
    async def test_a_read_names_its_group_by_its_key_as_the_route_does(self, stepped):
        """A parent m/z the store holds to more places than the key's four is
        described by the key, as the route describes the group it is asked
        for."""
        sample = _sample(stepped)
        held = await ms2_service.stored_groups(sample)
        found = next(g for g in held.groups if g["activation"] == "hcd10.00")
        key = (found["parent_peak_mz"], found["activation"])
        longer = {**found, "parent_peak_mz": found["parent_peak_mz"] + 4e-8}
        spectra, source = await ms2_service._stored_spectra(
            sample, held.store, True, found["parent_peak_mz"]
        )
        moved = {
            (longer["parent_peak_mz"] if pp == key[0] else pp, act): peaks
            for (pp, act), peaks in spectra.items()
        }
        precursors = {
            **held.precursors,
            (longer["parent_peak_mz"], key[1]): held.precursors[key],
        }
        with patch.object(
            ms2_service, "_stored_spectra", AsyncMock(return_value=(moved, source))
        ):
            data, _, _ = await ms2_service.read_group_window(
                sample,
                longer,
                [ms2_pass._named(A_ION)],
                ms2_pass.NOISE_THRESHOLD,
                store=held.store,
                raw=None,
                groups=held.groups,
                precursors=precursors,
            )

        assert (data["group"], data["parent_peak_mz"]) == (A_KEY, 195.0877)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("recorded", "reason"),
        [
            ({}, "not_written"),
            ({"layout": ms2_store.LAYOUT, "version": 999}, "other_version"),
            (
                {"layout": "another.store", "version": ms2_store.VERSION},
                "other_version",
            ),
        ],
        ids=["none written", "another version", "another layout"],
    )
    async def test_a_file_whose_store_is_not_read_says_why(
        self, stepped, recorded, reason
    ):
        rows = [_row("pa", A_ION)]
        before = copy.deepcopy(rows)
        with _props(stepped, ms2_store=recorded):
            summary, targets = await _pass(_sample(stepped), rows)

        assert summary["unread"]["reason"] == reason
        assert summary["unread"]["note"]
        assert (summary["groups"], summary["groups_read"]) == (0, 0)
        assert rows == before
        targets.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_a_store_that_cannot_be_opened_says_why(self, stepped):
        path = ms2_store.store_path(stepped.filename)
        os.rename(path, f"{path}.away")
        try:
            summary, _ = await _pass(_sample(stepped), [_row("pa", A_ION)])
        finally:
            os.rename(f"{path}.away", path)

        assert summary["unread"]["reason"] == "unreadable"

    @pytest.mark.asyncio
    async def test_a_sample_whose_window_holds_no_scan_records_nothing(self, stepped):
        rows = [_row("pa", A_ION)]
        sample = _sample(stepped, t0=1e6, t1=2e6)
        summary, _ = await _pass(sample, rows)

        assert summary is None
        assert MS2_KEY not in rows[0]["provenance"]

    @pytest.mark.asyncio
    async def test_a_sample_whose_window_holds_survey_scans_alone_records_nothing(
        self, stepped
    ):
        rows = [_row("pa", A_ION)]
        first_survey = scan_time_s(1)
        sample = _sample(stepped, t0=first_survey - 0.01, t1=first_survey + 0.01)
        summary, _ = await _pass(sample, rows)

        assert summary is None
        assert MS2_KEY not in rows[0]["provenance"]

    @pytest.mark.asyncio
    async def test_a_spectrum_with_no_peak_above_the_floor_has_no_share(self, stepped):
        rows = [_row("pa", A_ION)]
        with patch.object(ms2_pass, "NOISE_THRESHOLD", 1e12):
            summary, _ = await _pass(_sample(stepped), rows)

        (window,) = _windows(rows[0])
        assert summary["noise_threshold"] == 1e12
        for energy in window["energies"]:
            assert (energy["products"], energy["products_share"]) == (0, None)
            assert energy["diagnostic_share"] is None

    @pytest.mark.asyncio
    async def test_groups_that_cannot_be_read_leave_the_run_as_it_is(self, stepped):
        rows = [_row("pa", A_ION)]
        broken = AsyncMock(side_effect=OSError("a chunk is gone"))
        with patch.object(ms2_service, "stored_groups", broken):
            summary, targets = await _pass(_sample(stepped), rows)

        assert summary["unread"] == {
            "reason": "failed",
            "note": "Its MS2 groups could not be read: OSError.",
        }
        assert MS2_KEY not in rows[0]["provenance"]
        targets.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_a_sample_with_no_polarity_says_why(self, stepped):
        summary, _ = await _pass(_sample(stepped, polarity=None), [_row("pa", A_ION)])

        assert summary["unread"]["reason"] == "no_polarity"


class TestTheWindows:
    def test_a_window_is_read_under_its_widest_group(self):
        def group(mz, activation, *widths):
            return {
                "parent_peak_mz": mz,
                "activation": activation,
                "isolation_widths": [{"isolation_width": w} for w in widths],
            }

        narrow, wide, wide_too = (
            group(195.0877, "hcd10.00", 1.0),
            group(195.0877, "hcd20.00", 1.0, 2.0),
            group(195.0877, "hcd30.00", 2.0),
        )
        none, some = group(163.123, "hcd30.00"), group(163.123, "hcd40.00", 0.4)
        assert ms2_pass._windows([narrow, wide, wide_too, none, some]) == [
            (wide, [narrow, wide, wide_too]),
            (some, [none, some]),
        ]
        assert ms2_pass._windows([none]) == [(none, [none])]

    @pytest.mark.asyncio
    async def test_a_window_is_drawn_at_the_widest_width_its_scans_used(
        self, interleaved
    ):
        rows = [_row("pb", B_ION), _row("pnear", NEAR_B, tier="candidate")]
        await _pass(_sample(interleaved), rows)

        (window,) = _windows(rows[1])
        assert window["group"] == "163.1230@hcd30.00"
        assert window["role"] == "co_isolate"


class TestTheSupport:
    """What a window ion's readings explain of a spectrum
    (``ms2_pass.support``), on readings as the route serves them."""

    @staticmethod
    def _reading(peak, mz, ion, formula, **fields):
        return {
            "peak": peak,
            "mz": mz,
            "intensity": fields.pop("intensity", 100.0),
            "role": fields.pop("role", "fragment"),
            "window_ion": ion,
            "formula": formula,
            "loss": fields.pop("loss", None),
            "pieces": fields.pop("pieces", []),
            "unnamed_pieces": fields.pop("unnamed_pieces", 0),
            "rank": fields.pop("rank", 1),
            "n_parents": fields.pop("n_parents", 1),
        }

    def test_reads_each_product_by_its_best_reading(self):
        r = self._reading
        data = {
            "ions": [
                {"ion": "X+", "role": "target"},
                {"ion": "Y+", "role": "co_isolate"},
            ],
            "left_out": [],
            "spectra": [
                {
                    "group": "100.0000@hcd10.00",
                    "tic": 1000.0,
                    "readings": [
                        r(0, 90.0, "X+", "P+", loss="H2O", pieces=["H2O"], rank=1),
                        r(0, 90.0, "X+", "Q+", loss="CH2", pieces=["CH2"], rank=2),
                        # Read by both: diagnostic of neither
                        r(
                            1,
                            60.0,
                            "X+",
                            "R+",
                            n_parents=2,
                            loss="C2O",
                            pieces=["C2O"],
                            unnamed_pieces=1,
                        ),
                        r(1, 60.0, "Y+", "S+", n_parents=2, intensity=None),
                        r(2, 50.0, "X+", "T+", loss="H2O", pieces=["H2O"]),
                        r(3, 100.0, "X+", "X+", role="precursor"),
                        r(4, 70.0, None, None, role="unexplained", rank=0),
                    ],
                }
            ],
        }

        supported = ms2_pass.support(data)

        (x,) = supported["X+"]
        assert x == {
            "group": "100.0000@hcd10.00",
            "products": 3,
            "products_share": 0.3,
            "diagnostic": 2,
            "diagnostic_share": 0.2,
            "diagnostic_products": ["T+", "P+"],
            "losses": [{"loss": "H2O", "pieces": ["H2O"]}],
        }
        (y,) = supported["Y+"]
        assert (y["products"], y["products_share"], y["diagnostic"]) == (1, 0.0, 0)


class TestTheStage:
    def test_only_a_run_reads_ms2(self):
        assert [path.name for path in PATHS if path.reads_ms2] == [RUN.name]

    @pytest.mark.asyncio
    async def test_a_run_records_what_the_pass_read(self):
        rows = [_row("pa", A_ION)]
        ctx = SimpleNamespace(
            path=RUN,
            sample=SimpleNamespace(),
            judged=SimpleNamespace(rows=rows),
            mechanism_ids=["im-1", "im-2"],
            ms2=None,
        )
        record = AsyncMock(return_value={"groups": 1})
        with patch.object(ms2_pass, "record_ms2_support", record):
            await pipeline.ms2(ctx)

        assert ctx.ms2 == {"groups": 1}
        record.assert_awaited_once_with(ctx.sample, rows, ["im-1", "im-2"])

    @pytest.mark.asyncio
    async def test_a_path_that_reads_no_ms2_records_none(self):
        ctx = SimpleNamespace(path=DECOY, ms2=None)
        record = AsyncMock()
        with patch.object(ms2_pass, "record_ms2_support", record):
            await pipeline.ms2(ctx)

        assert ctx.ms2 is None
        record.assert_not_awaited()


class TestTheRunRecord:
    """What the pass read is on the run's config, and only where it read."""

    @staticmethod
    async def _stored(ms2) -> tuple[dict, dict]:
        """The config written on the run with ``ms2``, and the one the run
        would have stored before the pass."""
        written = []

        class Session:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def execute(self, statement):
                written.append(statement.compile().params["config"])

            async def commit(self):
                pass

        config = PeakAssignmentConfig()
        with (
            patch.object(run_config, "async_session", Session),
            patch.object(run_config, "reference_license_gate", return_value=None),
        ):
            await run_config._record_resolved_profile("run-1", config, None, ms2=ms2)
            before = run_config._stored_run_config(config)
        (stored,) = written
        return stored, before

    @pytest.mark.asyncio
    async def test_under_its_key_where_the_pass_read(self):
        stored, before = await self._stored({"groups": 5, "groups_read": 4})

        assert stored == {**before, MS2_KEY: {"groups": 5, "groups_read": 4}}

    @pytest.mark.asyncio
    async def test_absent_where_it_read_nothing(self):
        stored, before = await self._stored(None)

        assert stored == before
