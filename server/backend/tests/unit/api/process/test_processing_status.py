"""
Unit tests for the sample file processing status helpers.

The status a stage records carries a detail for a person. For a file whose
MS1 scans of one polarity come from more than one scan stream, the detail
says that peak detection pools them, read from the converter's census in the
file's ``.props``. Of a PTR file whose reagent ion changed it says that the
spectrum pools the reagents. Writing the status is best effort: a failure to write it
must never fail the processing it reports on.
"""

from unittest.mock import AsyncMock, patch

import h5py
import pytest
from ionitof_acquisition import ionicon_test_support  # the tests root, on sys.path
from test_utils import captured_logs

from mascope_backend.api.controllers.sample.files.process import status
from mascope_backend.api.models.sample.files.config import (
    IN_PROGRESS,
    ProcessingStatus,
)
from mascope_ionicon.metadata import get_acquisition_params


def _stream(key: str, polarity: str, ms_order: int = 1) -> dict:
    return {"key": key, "signature": {"polarity": polarity, "ms_order": ms_order}}


LOW = "FTMS - p NSI Full ms [40.0000-160.0000] R=120000"
HIGH = "FTMS - p NSI Full ms [128.0000-600.0000] R=120000"


# ---------------------------------------------------------------------------
# The pooled-streams note
# ---------------------------------------------------------------------------


def test_one_stream_per_polarity_pools_nothing():
    streams = [_stream(LOW, "-"), _stream(HIGH.replace("- p", "+ p"), "+")]

    assert status.pooled_streams_note(streams) is None


def test_two_ms1_streams_in_a_polarity_are_named():
    note = status.pooled_streams_note([_stream(LOW, "-"), _stream(HIGH, "-")])

    assert note == (
        f"Polarity - pools 2 MS1 scan streams into one peak list: {LOW}; {HIGH}."
    )


def test_fragmentation_streams_are_not_pooled_with_ms1():
    """Only MS1 scans reach the peak list."""
    streams = [
        _stream(LOW, "-"),
        _stream("FTMS - c NSI d Full ms2 188.93@hcd30", "-", 2),
    ]

    assert status.pooled_streams_note(streams) is None


def test_each_pooled_polarity_gets_its_own_sentence():
    streams = [
        _stream(LOW, "-"),
        _stream(HIGH, "-"),
        _stream("pos low", "+"),
        _stream("pos high", "+"),
    ]

    note = status.pooled_streams_note(streams)

    assert note.count("pools 2 MS1 scan streams") == 2
    assert "Polarity + pools" in note and "Polarity - pools" in note


def test_an_empty_census_pools_nothing():
    """TofDaq files and files converted before the census have none."""
    assert status.pooled_streams_note([]) is None


def test_streams_the_store_stitched_are_not_called_pooled():
    """A file whose peaks were detected per stream and stitched: the detail
    says so, not the opposite."""
    note = status.pooled_streams_note(
        [_stream(LOW, "-"), _stream(HIGH, "-")], stitched=[LOW, HIGH]
    )

    # Each by its scan range, as the sample's views name a segment
    assert note == (
        "Polarity - stitches 2 MS1 scan streams into one spectrum: "
        "m/z 40-160; m/z 128-600."
    )


def test_pooled_streams_are_still_named_by_their_whole_key():
    """Nothing else says which experiments a pooled peak list mixes."""
    note = status.pooled_streams_note([_stream(LOW, "-"), _stream(HIGH, "-")])

    assert note == (
        f"Polarity - pools 2 MS1 scan streams into one peak list: {LOW}; {HIGH}."
    )


def test_a_polarity_is_only_stitched_when_every_stream_of_it_is():
    """Where the store does not hold a list for each stream the census
    names, the polarity is described as it is safest to read it."""
    note = status.pooled_streams_note(
        [_stream(LOW, "-"), _stream(HIGH, "-")], stitched=[LOW]
    )

    assert note.startswith("Polarity - pools 2 MS1 scan streams")


def test_each_polarity_says_what_was_done_with_its_own_streams():
    streams = [
        _stream(LOW, "-"),
        _stream(HIGH, "-"),
        _stream("pos low", "+"),
        _stream("pos high", "+"),
    ]

    note = status.pooled_streams_note(streams, stitched=[LOW, HIGH])

    assert "Polarity - stitches 2 MS1 scan streams into one spectrum" in note
    assert "Polarity + pools 2 MS1 scan streams into one peak list" in note


def _store(keys, stitched=True, overlaps=None, functions=None):
    """A peak store's header, as the signal library reads it off the store's
    metadata, with these keys."""
    from mascope_signal.compute import PeakStoreHeader

    attrs = {}
    if stitched:
        attrs["stitch_map"] = {"rule": 1}
    if overlaps is not None:
        attrs["stitch_overlaps"] = overlaps
    if functions is not None:
        attrs["instrument_functions"] = functions
    header = PeakStoreHeader(keys, attrs, has_composite=bool(keys) and stitched)
    return patch.object(status.m_compute, "read_peak_store_header", return_value=header)


@pytest.mark.asyncio
async def test_the_streams_a_store_stitched_are_read_off_the_store():
    with _store([LOW, HIGH]):
        assert (await status.read_store_stitch("x.raw")).keys == [LOW, HIGH]


@pytest.mark.asyncio
async def test_a_pooled_store_names_no_stitched_streams():
    with _store([]):
        assert (await status.read_store_stitch("x.raw")).keys == []


@pytest.mark.asyncio
async def test_a_per_stream_store_without_a_map_is_not_stitched():
    with _store([LOW, HIGH], stitched=False, overlaps=[{"shared": 3}]):
        assert await status.read_store_stitch("x.raw") == status.StoreStitch()


@pytest.mark.asyncio
async def test_a_file_with_no_store_names_no_stitched_streams():
    """Nothing that reads this may cost a file its processing."""
    with patch.object(
        status.m_compute,
        "read_peak_store_header",
        side_effect=FileNotFoundError("none"),
    ):
        assert await status.read_store_stitch("x.raw") == status.StoreStitch()


@pytest.mark.asyncio
async def test_the_note_knows_a_stitched_file_from_its_store():
    props = {"scan_streams": [_stream(LOW, "-"), _stream(HIGH, "-")]}

    with patch.object(status, "read_props", return_value=props), _store([LOW, HIGH]):
        note = await status.read_pooled_streams_note("Orbi_2026.09.21_x.raw")

    assert note.startswith("Polarity - stitches 2 MS1 scan streams")


@pytest.mark.asyncio
async def test_the_note_is_read_from_the_files_props():
    props = {"scan_streams": [_stream(LOW, "-"), _stream(HIGH, "-")]}

    with patch.object(status, "read_props", return_value=props) as read:
        note = await status.read_pooled_streams_note("Orbi_2026.09.21_x.raw")

    read.assert_called_once_with("Orbi_2026.09.21_x.raw")
    assert note.startswith("Polarity - pools 2 MS1 scan streams")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure", [FileNotFoundError("no .props"), ValueError("not JSON"), KeyError("x")]
)
async def test_a_census_that_cannot_be_read_reports_nothing(failure):
    with patch.object(status, "read_props", side_effect=failure):
        assert await status.read_pooled_streams_note("x.raw") is None


@pytest.mark.asyncio
async def test_props_without_a_census_report_nothing():
    with patch.object(status, "read_props", return_value={"polarity": "-"}):
        assert await status.read_pooled_streams_note("x.raw") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("census", [["not a stream"], "not a list of streams"])
async def test_a_census_of_the_wrong_shape_reports_nothing(census):
    """Registration reads the note too, and must not fail on it."""
    with patch.object(status, "read_props", return_value={"scan_streams": census}):
        assert await status.read_pooled_streams_note("x.raw") is None


@pytest.mark.asyncio
async def test_the_census_read_drops_what_is_not_a_stream():
    """Every caller walks the census without guarding each field."""
    good = {"key": "FTMS - p NSI Full ms", "signature": {"ms_order": 1}}
    with patch.object(
        status, "read_props", return_value={"scan_streams": [good, "junk", None]}
    ):
        assert await status.read_scan_streams("x.raw") == [good]


@pytest.mark.asyncio
async def test_an_unreadable_props_is_told_apart_from_no_census():
    """None is a fault worth reporting; [] is an ordinary pre-census file.

    Every Orbitrap file predating the census records none, and those get
    re-processed in bulk, so collapsing the two made the caller warn about a
    `.props` that was perfectly fine.
    """
    with patch.object(status, "read_props", side_effect=OSError("gone")):
        assert await status.read_scan_streams("x.raw") is None
    with patch.object(status, "read_props", return_value={"polarity": "-"}):
        assert await status.read_scan_streams("x.raw") == []


@pytest.mark.asyncio
async def test_the_note_still_reads_an_unreadable_props_as_nothing():
    """Registration reads it too, and must not fail on it."""
    with patch.object(status, "read_props", side_effect=OSError("gone")):
        assert await status.read_pooled_streams_note("x.raw") is None


# ---------------------------------------------------------------------------
# The reagents a PTR file pools
# ---------------------------------------------------------------------------


def _reagents(*reagents) -> dict:
    """The acquisition summary of a file with these ``(index, name)`` reagents."""
    return {
        "reagent": {"reagents": [{"index": i, "reagent": name} for i, name in reagents]}
    }


SWITCHED = (
    "The instrument switched its reagent ion during the file, and the file's "
    "spectrum pools them: "
)


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"source": "opentfraw", "constant": {}, "varying": []},
        {"reagent": None},
        _reagents(),
        _reagents((0, "H3O+")),
    ],
)
def test_a_file_of_one_reagent_or_none_pools_none(params):
    assert status.pooled_reagents_note(params) is None


@pytest.mark.parametrize(
    "reagents, listed",
    [
        (((0, "H3O+"), (1, "O2+")), "H3O+, O2+"),
        (((0, "H3O+"), (3, "NO+"), (1, "O2+")), "H3O+, NO+, O2+"),
        # Told apart by its index where the file has no name, or one for two
        (((0, "H3O+"), (7, None)), "H3O+, unnamed (7)"),
        (((0, "H3O+"), (4, "H3O+")), "H3O+ (0), H3O+ (4)"),
    ],
)
def test_a_file_of_more_reagents_names_each_once(reagents, listed):
    assert status.pooled_reagents_note(_reagents(*reagents)) == f"{SWITCHED}{listed}."


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reagent, unwritten, note",
    [
        ((0, 0, 1, 1), (), f"{SWITCHED}H3O+, O2+."),
        ((0, 0, 0, 0), (), None),
        # There and back again
        ((0, 1, 0, 1), (), f"{SWITCHED}H3O+, O2+."),
        # Cycles the index was not written for are no switch, and hide none
        ((0, 0, 0, 0), (1,), None),
        ((0, 0, 1, 1), (1,), f"{SWITCHED}H3O+, O2+."),
        # Past the 100 segments the summary lists: a third reagent, and the
        # only switch of a file with every other cycle unwritten
        ((0, 3) * 51 + (1,) * 5, (), f"{SWITCHED}H3O+, NO+, O2+."),
        ((0,) * 120 + (1,) * 60, range(1, 180, 2), f"{SWITCHED}H3O+, O2+."),
    ],
)
async def test_the_note_of_an_ionitof_file_is_read_from_its_props(
    tmp_path, reagent, unwritten, note
):
    """Of the summary its converter stores, as :func:`get_acquisition_params`
    writes it."""
    support = ionicon_test_support()
    path = support.write_ionitof_file(
        tmp_path / "ptr.h5",
        cycles=len(reagent),
        bins=30_000,
        peaks=(support.Peak(21.0221, 1000.0, 4000.0),),
        reagent=reagent,
    )
    with h5py.File(path, "r+") as h5_file:
        for cycle in unwritten:
            h5_file["AddTraces/PTR-Reaction/Data"][cycle] = 0.0
    with h5py.File(path, "r") as h5_file:
        props = {
            "scan_streams": [],
            "acquisition_params": get_acquisition_params(h5_file),
        }

    with patch.object(status, "read_props", return_value=props) as read:
        assert await status.read_pooled_streams_note("Ptr_x") == note
        assert await status.read_pooled_reagents_note("Ptr_x") == note

    read.assert_called_with("Ptr_x")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "params", ["not a summary", {"reagent": {"reagents": ["no reagent", "nor this"]}}]
)
async def test_a_summary_of_the_wrong_shape_reports_nothing(params):
    """Registration reads it too, and must not fail on it."""
    with patch.object(
        status, "read_props", return_value={"acquisition_params": params}
    ):
        assert await status.read_pooled_reagents_note("x.h5") is None


# ---------------------------------------------------------------------------
# The detail
# ---------------------------------------------------------------------------


def test_a_detail_joins_the_sentences_it_has():
    assert status.compose_detail("Matched 1 sample.", None, " ", "Note.") == (
        "Matched 1 sample. Note."
    )


def test_a_detail_with_nothing_to_say_is_none():
    assert status.compose_detail(None, "", "  ") is None


def test_a_long_detail_is_clipped():
    detail = status.compose_detail("x" * 5000)

    assert len(detail) == status._DETAIL_LIMIT
    assert detail.endswith("...")


# ---------------------------------------------------------------------------
# The vocabulary
# ---------------------------------------------------------------------------


def test_in_progress_statuses_are_the_ones_a_run_passes_through():
    """Every other status ends a run; a restart must never reset those."""
    assert IN_PROGRESS == {
        ProcessingStatus.CONVERTED,
        ProcessingStatus.QUEUED,
        ProcessingStatus.BOUND,
        ProcessingStatus.CALIBRATED,
    }


def test_statuses_fit_their_column():
    """``sample_file.processing_status`` is a String(24)."""
    assert all(len(value) <= 24 for value in ProcessingStatus)


# ---------------------------------------------------------------------------
# The writer
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [RuntimeError("no engine"), OSError("gone")])
async def test_a_status_that_cannot_be_written_is_logged_not_raised(failure):
    """The file is named at INFO and the WARNING names none.

    Error monitoring groups issues by the message, and an outage fails this
    write for every file in flight: one issue, not one per file.
    """
    emit = AsyncMock()
    with (
        patch.object(status, "async_session", side_effect=failure),
        patch.object(status, "emit_record_updated", emit),
        captured_logs() as records,
    ):
        await status.record_processing_status("sf-1", ProcessingStatus.DONE, "Done.")

    emit.assert_not_called()
    lines = [(r["level"].name, r["message"]) for r in records]
    warnings = [message for level, message in lines if level == "WARNING"]
    assert len(warnings) == 1 and "'done'" in warnings[0], lines
    assert "sf-1" not in warnings[0], lines
    assert any(level == "INFO" and "sf-1" in message for level, message in lines)


# -- what a stitched file's ranges read where they overlap --------------------------

REAGENT_KEY = "FTMS - p NSI Full ms [40.0000-138.0000] R=120000"
LOW_KEY = "FTMS - p NSI Full ms [66.0000-124.0000] R=120000"
MID_KEY = "FTMS - p NSI Full ms [132.0000-460.0000] R=120000"
HIGH_KEY = "FTMS - p NSI Full ms [440.0000-1200.0000] R=120000"
STORE_KEYS = [REAGENT_KEY, LOW_KEY, MID_KEY, HIGH_KEY]


def _overlap(first, second, shared, ppm=None, ratio=None):
    """An overlap reading as the store records it: quartiles over the ions
    two ranges share, None where they share none."""
    return {
        "streams": [first, second],
        "shared": shared,
        "ppm": None if ppm is None else [ppm - 0.2, ppm, ppm + 0.2],
        "ratio": None if ratio is None else [ratio * 0.9, ratio, ratio * 1.1],
    }


def test_an_overlap_says_how_far_apart_and_how_high_its_two_ranges_read():
    note = status.overlap_readings_note(
        STORE_KEYS,
        [_overlap(0, 1, 26, -0.417, 1.37), _overlap(2, 3, 33, 0.611, 1.25)],
    )

    assert note == (
        "Where two scan ranges overlap: m/z 66-124 reads the 26 ions it shares "
        "with m/z 40-138 0.42 ppm lower, at 1.37 times the intensity; m/z 440-1200 "
        "reads the 33 ions it shares with m/z 132-460 0.61 ppm higher, at 1.25 "
        "times the intensity."
    )


def test_the_reading_is_the_median_over_the_ions_shared():
    reading = {
        "streams": [0, 1],
        "shared": 3,
        "ppm": [-9.0, 0.5, 9.0],
        "ratio": [0.1, 2.0, 30.0],
    }

    note = status.overlap_readings_note(STORE_KEYS, [reading])

    assert "0.50 ppm higher, at 2.00 times" in note


def test_one_shared_ion_is_one_ion():
    note = status.overlap_readings_note(STORE_KEYS, [_overlap(2, 3, 1, 0.4, 0.8)])

    assert "reads the 1 ion it shares with m/z 132-460" in note


def test_two_ranges_that_share_no_ion_say_nothing():
    """The reagent scan and the mid window overlap over two m/z and hold no
    ion in common: there is nothing to read."""
    readings = [_overlap(0, 2, 0), _overlap(0, 1, 26, -0.4, 1.4)]

    note = status.overlap_readings_note(STORE_KEYS, readings)

    assert "m/z 132-460" not in note
    assert note.count("reads the") == 1


def test_a_file_stitched_in_both_polarities_says_which_reads_what():
    """A reading pairs two streams of one polarity, and the ranges are named
    by their scan ranges, which a layout run in both polarities repeats."""
    positive = [key.replace("FTMS - p", "FTMS + p") for key in STORE_KEYS[:2]]
    keys = [*positive, *STORE_KEYS[:2]]
    readings = [_overlap(0, 1, 9, -0.31, 1.10), _overlap(2, 3, 14, 0.52, 0.95)]

    note = status.overlap_readings_note(keys, readings)

    assert note == (
        "Where two scan ranges of polarity + overlap: m/z 66-124 reads the 9 ions "
        "it shares with m/z 40-138 0.31 ppm lower, at 1.10 times the intensity. "
        "Where two scan ranges of polarity - overlap: m/z 66-124 reads the 14 ions "
        "it shares with m/z 40-138 0.52 ppm higher, at 0.95 times the intensity."
    )


def test_a_file_stitched_in_one_polarity_does_not_name_it():
    note = status.overlap_readings_note(STORE_KEYS, [_overlap(0, 1, 26, -0.4, 1.4)])

    assert note.startswith("Where two scan ranges overlap: ")
    assert "polarity" not in note


def test_a_file_whose_ranges_share_nothing_has_no_overlap_note():
    assert status.overlap_readings_note(STORE_KEYS, [_overlap(0, 2, 0)]) is None
    assert status.overlap_readings_note(STORE_KEYS, []) is None


@pytest.mark.asyncio
async def test_the_overlap_readings_are_read_off_the_store():
    readings = [_overlap(0, 1, 26, -0.417, 1.37)]
    with _store(STORE_KEYS, overlaps=readings):
        stitch = await status.read_store_stitch("x.raw")

    assert stitch == status.StoreStitch(STORE_KEYS, readings)


@pytest.mark.asyncio
async def test_a_pooled_store_has_no_overlap_readings():
    """Whatever its attributes hold: it has no streams to read against each
    other."""
    with _store([], overlaps=[_overlap(0, 1, 26, -0.4, 1.4)]):
        assert (await status.read_store_stitch("x.raw")).overlaps == []


@pytest.mark.asyncio
async def test_a_stitched_store_that_recorded_no_readings_has_none():
    with _store(STORE_KEYS), captured_logs() as records:
        stitch = await status.read_store_stitch("x.raw")

    assert stitch == status.StoreStitch(STORE_KEYS, [])
    # Nothing went wrong: a store with nothing to read is not a failure
    assert not [r["message"] for r in records if "peak store" in r["message"]]


@pytest.mark.asyncio
async def test_a_store_that_cannot_be_read_says_so_quietly():
    with (
        patch.object(
            status.m_compute, "read_peak_store_header", side_effect=OSError("disk")
        ),
        captured_logs() as records,
    ):
        assert await status.read_store_stitch("x.raw") == status.StoreStitch()

    lines = [(r["level"].name, r["message"]) for r in records]
    assert [level for level, message in lines if "peak store" in message] == [
        "DEBUG"
    ], lines


@pytest.mark.asyncio
async def test_a_stored_files_note_says_its_streams_and_then_what_they_read():
    streams = [_stream(REAGENT_KEY, "-"), _stream(LOW_KEY, "-")]
    readings = [_overlap(0, 1, 26, -0.417, 1.37)]
    with (
        patch.object(status, "read_scan_streams", AsyncMock(return_value=streams)),
        _store([REAGENT_KEY, LOW_KEY], overlaps=readings) as header,
    ):
        note = await status.read_pooled_streams_note("x.raw")

    assert note.startswith("Polarity - stitches 2 MS1 scan streams into one spectrum")
    assert note.endswith(
        " Where two scan ranges overlap: m/z 66-124 reads the 26 ions it shares "
        "with m/z 40-138 0.42 ppm lower, at 1.37 times the intensity."
    )
    # The keys and the readings come off one read of the store's metadata
    header.assert_called_once_with("x.raw")


# -- which ranges run on a neighbour's calibration -----------------------------------


def _segment(label, source, origin=None, shared=None, note=None):
    return {
        "label": label,
        "source": source,
        "origin": origin,
        "shared_ions": shared,
        "note": note,
    }


def _calibrated(*segments):
    return {"status": "ok", "verified": True, "quality": {"segments": list(segments)}}


def test_a_range_calibrated_across_an_overlap_says_from_which_and_over_how_many():
    note = status.carried_calibration_note(
        _calibrated(
            _segment("m/z 40-138", "anchors"),
            _segment("m/z 66-124", "overlap", "m/z 40-138", 26),
        )
    )

    assert note == (
        "m/z 66-124 has no fit of its own: calibrated from m/z 40-138 across the "
        "26 ions both measure."
    )


def test_a_range_given_a_neighbours_calibration_says_whose():
    note = status.carried_calibration_note(
        _calibrated(
            _segment("m/z 40-138", "anchors"),
            _segment("m/z 132-460", "borrowed", "m/z 40-138"),
        )
    )

    assert note == (
        "m/z 132-460 has no fit of its own: given the calibration of m/z 40-138 "
        "as it is."
    )


def test_every_range_without_a_fit_of_its_own_is_named():
    note = status.carried_calibration_note(
        _calibrated(
            _segment("m/z 40-138", "anchors"),
            _segment("m/z 66-124", "overlap", "m/z 40-138", 6),
            _segment("m/z 132-460", "borrowed", "m/z 40-138"),
        )
    )

    assert note.count("has no fit of its own") == 2
    assert "across the 6 ions both measure." in note
    assert "m/z 40-138 has" not in note


def test_the_reason_the_fit_recorded_for_a_range_is_quoted():
    """A range with no fit of its own need not lack calibrants: the ones it
    holds can have disagreed. Which it was is the fit's to say, so that a
    site is not sent to extend a collection that reaches the window."""
    note = status.carried_calibration_note(
        _calibrated(
            _segment(
                "m/z 66-124",
                "overlap",
                "m/z 40-138",
                26,
                note="No calibration peaks found",
            ),
            _segment(
                "m/z 132-460",
                "borrowed",
                "m/z 40-138",
                note="No suitable subset of calibration peaks found; skipping calibration.",
            ),
        )
    )

    # What the note goes on to say the range's own fit did next, "skipping
    # calibration", is not quoted: the range was given another's instead
    assert note == (
        "m/z 66-124 has no fit of its own (no calibration peaks found): calibrated "
        "from m/z 40-138 across the 26 ions both measure. m/z 132-460 has no fit of "
        "its own (no suitable subset of calibration peaks found): given the "
        "calibration of m/z 40-138 as it is."
    )


def _block(points, ions, residual, correction):
    """A fit's quality block, as ``fit_quality`` records it."""
    return {
        "n_points": points,
        "n_ions": ions,
        "pre_fit_mz_error_ppm": correction,
        "post_fit_mz_error_ppm": residual,
        "calibrant_to_tic": 0.1,
        "axis_correction_ppm": correction,
    }


def test_a_stitched_files_whole_detail_fits_the_bound():
    """Everything a file of the settled four-range layout can have to say at
    once, each sentence written by the code that writes it: what bound the
    file, a fit below the bar on two counts, the ranges on a neighbour's
    calibration, the streams, and the three overlaps a layout can have. The
    overlap readings come last, so they are what a detail longer than its
    bound loses."""
    from mascope_backend.api.controllers.calibration.lib.calibration_mz_fit import (
        calibration_quality_issues,
    )
    from mascope_backend.api.controllers.sample.files.process.service import (
        _calibration_failure_detail,
    )

    # The reagent scan fitted on two calibrants that disagree; one window on
    # a single calibrant far off; the other two on a neighbour's calibration.
    # The file's block is over both fitted ranges' rows.
    segments = [
        {
            "key": REAGENT_KEY,
            "label": "m/z 40-138",
            "source": "anchors",
            "quality": _block(2, 2, 2.0, 2.0),
        },
        {
            "key": LOW_KEY,
            "label": "m/z 66-124",
            "source": "overlap",
            "origin": "m/z 40-138",
            "shared_ions": 26,
            "note": "No calibration peaks found",
            "quality": None,
        },
        {
            "key": MID_KEY,
            "label": "m/z 132-460",
            "source": "anchors",
            "quality": _block(1, 1, 0.0, 30.0),
        },
        {
            "key": HIGH_KEY,
            "label": "m/z 440-1200",
            "source": "overlap",
            "origin": "m/z 132-460",
            "shared_ions": 33,
            "note": "No suitable subset of calibration peaks found; skipping calibration.",
            "quality": None,
        },
    ]
    quality = {**_block(3, 3, 1.33, 11.0), "segments": segments}
    record = {
        "status": "poor",
        "verified": True,
        "quality": quality,
        "quality_issues": calibration_quality_issues(quality, "Orbi_2026.09.21_x.raw"),
    }
    streams = [_stream(key, "-") for key in STORE_KEYS]

    detail = status.compose_detail(
        "Matched 1 sample.",
        "Bound to 'Bromide RI' (-) by its acquisition record.",
        _calibration_failure_detail(record),
        status.carried_calibration_note(record),
        status.pooled_streams_note(streams, stitched=STORE_KEYS),
        status.overlap_readings_note(
            STORE_KEYS,
            [
                _overlap(0, 1, 26, -0.417, 1.37),
                _overlap(0, 2, 4, 0.2, 0.9),
                _overlap(2, 3, 33, 0.611, 1.25),
            ],
        ),
        status.stream_widths_note(STORE_KEYS, _widths(thin={HIGH_KEY: MID_KEY})),
    )

    # The file's residual, the reagent scan's, and the lone point's
    assert [issue["code"] for issue in record["quality_issues"]] == [
        "residual",
        "residual",
        "points",
    ]
    # More than the bound of 1,000 the detail had, which clipped the readings
    assert len(detail) > 1000
    assert len(detail) < status._DETAIL_LIMIT
    assert not detail.endswith("...")
    assert "0.61 ppm higher, at 1.25 times the intensity." in detail
    assert detail.endswith("The fit over the whole file reads 120,000.")
    assert (
        "Polarity - stitches 4 MS1 scan streams into one spectrum: m/z 40-138; "
        "m/z 66-124; m/z 132-460; m/z 440-1200."
    ) in detail


@pytest.mark.parametrize(
    "record",
    [
        None,
        {"status": "failed"},
        {"status": "ok", "quality": {"n_points": 3}},
        {"status": "ok", "quality": None},
        {
            "status": "ok",
            "quality": {"segments": [{"label": "a", "source": "anchors"}]},
        },
    ],
)
def test_a_file_whose_ranges_all_hold_calibrants_has_nothing_to_say(record):
    assert status.carried_calibration_note(record) is None


# -- how wide each range's peaks are -------------------------------------------------


#: The coefficient of an Orbitrap resolution function that reads ``r`` at
#: m/z 200: r = a / sqrt(200)
def _a(resolution):
    return resolution * 200**0.5


def _widths(thin=None, file=120_000, resolutions=None):
    """A store's record of its instrument functions: each range fitted at
    its own resolution, those in ``thin`` given another's."""
    resolutions = resolutions or {
        REAGENT_KEY: 141_000,
        LOW_KEY: 132_000,
        MID_KEY: 118_500,
        HIGH_KEY: 101_000,
    }
    thin = thin or {}
    streams = {}
    for key, resolution in resolutions.items():
        origin = thin.get(key, key)
        streams[key] = {
            "resolution_function": [_a(resolutions.get(origin, file))],
            "peakshape": {"x": [0.0], "y": [1.0]},
            "source": "fitted"
            if key not in thin
            else ("file" if origin is None else "sibling"),
            "origin": None if key not in thin else origin,
            "peaks": None if key in thin else 40,
            "note": "Not enough quality peaks to evaluate instrument functions"
            if key in thin
            else None,
        }
    for key, origin in thin.items():
        if origin is None:
            streams[key]["resolution_function"] = [_a(file)]
    return {"file": {"resolution_function": [_a(file)]}, "streams": streams}


def test_each_ranges_width_is_said_as_its_resolution_at_mz_200():
    note = status.stream_widths_note(STORE_KEYS, _widths())

    assert note == (
        "Peak widths per scan range, as the resolution at m/z 200: "
        "m/z 40-138 reads 141,000; m/z 66-124 reads 132,000; "
        "m/z 132-460 reads 118,500; m/z 440-1200 reads 101,000. "
        "The fit over the whole file reads 120,000."
    )


def test_a_range_too_thin_to_fit_says_whose_function_it_takes_and_why():
    note = status.stream_widths_note(
        STORE_KEYS, _widths(thin={HIGH_KEY: MID_KEY, LOW_KEY: None})
    )

    assert (
        "m/z 66-124 has no fit of its own (not enough quality peaks to evaluate "
        "instrument functions) and takes the whole file's, 120,000"
    ) in note
    assert (
        "m/z 440-1200 has no fit of its own (not enough quality peaks to "
        "evaluate instrument functions) and takes that of m/z 132-460, 118,500"
    ) in note


def test_a_file_stitched_in_both_polarities_says_whose_widths_are_whose():
    positive = REAGENT_KEY.replace("FTMS - p", "FTMS + p")
    keys = [REAGENT_KEY, positive]
    record = _widths(resolutions={REAGENT_KEY: 141_000, positive: 139_000})

    note = status.stream_widths_note(keys, record)

    assert "Peak widths per scan range of polarity -, " in note
    assert "Peak widths per scan range of polarity +, " in note


# -- streams of one range at two resolutions ---------------------------------------

#: The low window at another resolution: a stitched file whose window runs
#: at one and then at the other, beside the reagent scan.
SLOW_KEY = "FTMS - p NSI Full ms [66.0000-124.0000] R=60000"
TWO_RESOLUTION_KEYS = [REAGENT_KEY, SLOW_KEY, LOW_KEY]


def test_a_stitched_files_streams_of_one_range_are_named_by_resolution():
    streams = [_stream(key, "-") for key in TWO_RESOLUTION_KEYS]

    note = status.pooled_streams_note(streams, stitched=TWO_RESOLUTION_KEYS)

    assert note == (
        "Polarity - stitches 3 MS1 scan streams into one spectrum: "
        "m/z 40-138; m/z 66-124, R=60000; m/z 66-124, R=120000."
    )


def test_two_streams_of_one_range_that_overlap_say_which_reads_what():
    note = status.overlap_readings_note(
        TWO_RESOLUTION_KEYS, [_overlap(1, 2, 12, 0.1, 1.02)]
    )

    assert note == (
        "Where two scan ranges overlap: m/z 66-124, R=120000 reads the 12 ions "
        "it shares with m/z 66-124, R=60000 0.10 ppm higher, at 1.02 times the "
        "intensity."
    )


def test_a_stream_of_one_range_says_which_of_the_two_it_takes_its_width_from():
    record = _widths(
        thin={LOW_KEY: SLOW_KEY},
        resolutions={REAGENT_KEY: 141_000, SLOW_KEY: 132_000, LOW_KEY: 125_000},
    )

    note = status.stream_widths_note(TWO_RESOLUTION_KEYS, record)

    assert "m/z 66-124, R=60000 reads 132,000" in note
    assert (
        "m/z 66-124, R=120000 has no fit of its own (not enough quality peaks "
        "to evaluate instrument functions) and takes that of m/z 66-124, "
        "R=60000, 132,000"
    ) in note


@pytest.mark.parametrize(
    "record",
    [
        {},
        {"streams": {}},
        # A TOF's function has no resolution at m/z 200 to state
        {"streams": {REAGENT_KEY: {"resolution_function": [1e-5, 1.0]}}},
    ],
)
def test_a_store_with_no_orbitrap_function_per_range_says_nothing(record):
    assert status.stream_widths_note(STORE_KEYS, record) is None


@pytest.mark.asyncio
async def test_the_widths_are_read_off_the_store_into_the_detail():
    record = _widths()
    streams = [_stream(key, "-") for key in STORE_KEYS]
    with (
        _store(STORE_KEYS, functions=record),
        patch.object(status, "read_scan_streams", AsyncMock(return_value=streams)),
    ):
        assert (await status.read_store_stitch("x.raw")).instrument_functions == (
            record
        )
        note = await status.read_pooled_streams_note("x.raw")

    assert note.endswith("The fit over the whole file reads 120,000.")
    assert "m/z 40-138 reads 141,000" in note
