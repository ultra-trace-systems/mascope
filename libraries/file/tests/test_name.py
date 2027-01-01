"""Tests for the instrument name and class rules in ``mascope_file.name``.

The instrument name is the first segment of a stored file name. The class
("orbi" or "tof") used to be parsed from that name, which forced every
instrument to be called something containing "orbi" or "tof"; it is now
decided by the file itself: a ``.raw`` is an Orbitrap acquisition and a
``.h5`` a TOF one. The props record what the reader read, for a sample that
keeps no source file, and the name rule survives only as the last fallback,
for files converted before that field existed.
"""

import os
import pathlib

import pytest

from mascope_file import name as m_name
from mascope_file.io import write_props


@pytest.fixture(autouse=True)
def _forget_recorded_types():
    """The props cache is module state; no test may inherit another's."""
    m_name._INSTRUMENT_TYPE.clear()
    yield
    m_name._INSTRUMENT_TYPE.clear()


def _converted(filename: str, data: str | None = None, **props) -> None:
    """Lay down a converted sample under the temporary filestore.

    ``data`` is the source file's extension, when the sample keeps one.
    """
    path = m_name.parse_path_from_item_filename(filename)
    os.makedirs(path, exist_ok=True)
    write_props(filename, props)
    if data is not None:
        pathlib.Path(path, f"data{data}").write_bytes(b"")


@pytest.mark.parametrize("instrument", ["Test", "Orbi-Lab2", "tof3", "a" * 64])
def test_validate_instrument_name_accepts_any_well_formed_name(instrument):
    # The name no longer has to say which class it is.
    m_name.validate_instrument_name(instrument)


@pytest.mark.parametrize("instrument", ["", "orbi lab", "orbi_lab", "a" * 65, "x.raw"])
def test_validate_instrument_name_rejects_what_the_separator_rule_forbids(instrument):
    with pytest.raises(ValueError, match="Invalid instrument name"):
        m_name.validate_instrument_name(instrument)


def test_a_file_from_before_the_field_falls_back_to_its_name():
    # No props exist for these; the name alone answers, as it always did.
    assert m_name.get_instrument_type("Orbi-Lab2_2026.09.05-10h12m01s_x") == "orbi"
    assert m_name.get_instrument_type("tof3_2026.09.05-10h12m01s_x") == "tof"


def test_a_name_that_does_not_say_takes_the_type_the_reader_recorded():
    filename = "Test_2026.09.05-10h12m01s_ambient"
    _converted(filename, instrument_type="tof", polarity="-")
    assert m_name.get_instrument_type(filename) == "tof"


@pytest.mark.parametrize("instrument", ["Rapid", "Capillary", "Napier"])
def test_the_recorded_type_beats_a_name_that_only_looks_like_it_says(instrument):
    # An instrument may be called anything now, and plenty of ordinary words
    # carry "api" - so the reader's answer has to outrank the name's.
    assert m_name.resolve_instrument_type(instrument, throw=False) == "tof"
    filename = f"{instrument}_2026.09.05-13h12m01s_ambient"
    _converted(filename, instrument_type="orbi", polarity="+")
    assert m_name.get_instrument_type(filename) == "orbi"


def test_a_name_that_does_not_say_and_no_recorded_type_is_an_error():
    # A file from before the field whose name does not say cannot exist -
    # such a name was refused at upload - but a props file without the field
    # must still fail loudly rather than guess a class.
    filename = "Test_2026.09.05-11h12m01s_ambient"
    _converted(filename, polarity="-")
    with pytest.raises(
        ValueError, match="Failed to get instrument type for instrument Test"
    ):
        m_name.get_instrument_type(filename)


def test_a_missing_file_is_an_error_too():
    with pytest.raises(
        ValueError, match="Failed to get instrument type for instrument Test"
    ):
        m_name.get_instrument_type("Test_2026.09.05-12h12m01s_never-converted")


def test_the_reader_decides_the_class_by_what_it_reads():
    assert m_name.INSTRUMENT_TYPE_BY_EXTENSION == {".raw": "orbi", ".h5": "tof"}


def test_a_deleted_file_takes_its_remembered_class_with_it():
    # The name is free again once the file is gone, so a later file taking it
    # must not be read as the old one's class.
    filename = "Rapid_2026.09.05-14h12m01s_ambient"
    _converted(filename, instrument_type="orbi", polarity="+")
    assert m_name.get_instrument_type(filename) == "orbi"

    m_name.forget_instrument_type(filename)
    _converted(filename, instrument_type="tof", polarity="+")
    assert m_name.get_instrument_type(filename) == "tof"


@pytest.mark.parametrize("extension,expected", [(".raw", "orbi"), (".h5", "tof")])
def test_the_data_file_decides_the_class(extension, expected):
    # ".raw" is an Orbitrap acquisition, ".h5" a TOF one - the same rule the
    # reader applies when it converts the file.
    filename = f"Test_2026.09.06-10h12m01s_by{extension.strip('.')}"
    _converted(filename, data=extension)
    assert m_name.get_instrument_type(filename) == expected


def test_the_data_file_outranks_a_name_and_a_stale_props_record():
    # Nothing about a name or an old props entry may override the file that
    # is actually sitting there.
    filename = "Rapid_2026.09.06-11h12m01s_ambient"
    assert m_name.resolve_instrument_type("Rapid", throw=False) == "tof"
    _converted(filename, data=".raw", instrument_type="tof")
    assert m_name.get_instrument_type(filename) == "orbi"


def test_a_sample_without_its_source_file_falls_back_to_the_props():
    # The source file can be dropped once the zarr exists; the props still say.
    filename = "Test_2026.09.06-12h12m01s_zarronly"
    _converted(filename, instrument_type="tof")
    assert m_name.get_instrument_type(filename) == "tof"


def test_a_name_with_no_acquisition_time_still_answers_from_the_name():
    # Callers pass bare names that have no filestore path at all - an
    # instrument name on its own, a sample never converted here. Deriving the
    # path must not turn that into an error.
    assert m_name.get_instrument_type("orbitrap") == "orbi"
    assert m_name.get_instrument_type("tof3") == "tof"


# --- Which reader reads a stored file again ---------------------------------


@pytest.mark.parametrize(
    "extension,props,expected",
    [
        (".h5", {"source_format": "ionicon_h5"}, "ionicon_h5"),
        (".h5", {"source_format": "tofwerk_h5"}, "tof_h5"),
        # Converted before the field existed: the extension says
        (".h5", {}, "tof_h5"),
        (".raw", {"source_format": "thermo_raw"}, "orbi_raw"),
        (".raw", {}, "orbi_raw"),
        # Only a .h5 has two readers
        (".raw", {"source_format": "ionicon_h5"}, "orbi_raw"),
    ],
)
def test_the_source_format_says_which_reader_an_h5_file_has(extension, props, expected):
    filename = f"Lab_2026.09.07-10h12m01s_{expected}-{len(props)}"
    _converted(filename, data=extension, **props)

    assert m_name.get_sample_file_type(filename) == expected
    assert m_name.filename_to_datafile_path(filename) == os.path.join(
        m_name.parse_path_from_item_filename(filename), f"data{extension}"
    )


def test_an_h5_file_without_props_is_read_as_tofdaqs():
    filename = "Lab_2026.09.07-11h12m01s_bare"
    _converted(filename, data=".h5")
    os.remove(os.path.join(m_name.parse_path_from_item_filename(filename), ".props"))

    assert m_name.get_sample_file_type(filename) == "tof_h5"


def test_an_ionicon_file_is_a_tof():
    filename = "Lab_2026.09.07-12h12m01s_ptr"
    _converted(filename, data=".h5", source_format="ionicon_h5", instrument_type="tof")

    assert m_name.get_instrument_type(filename) == "tof"


def test_an_ionicon_file_whose_source_is_gone_is_a_zarr_like_any_tof():
    filename = "Lab_2026.09.07-13h12m01s_zarronly"
    _converted(filename, source_format="ionicon_h5", instrument_type="tof")

    assert m_name.get_sample_file_type(filename) == "tof_zarr"
    with pytest.raises(FileNotFoundError):
        m_name.filename_to_datafile_path(filename)


# --- A stored name stays inside its own instrument's folder -----------------


@pytest.mark.parametrize(
    "filename",
    [
        # A leading "." segment: the join normalises it away, into B's folder.
        "./B_2026.01.01-12h00m00s",
        # A separator anywhere: the name is a path, not a name.
        "a/x",
        "A_2026.01.01-12h00m00s/../../B/2026.01.01/B_2026.01.01-12h00m00s",
        "A_2026.01.01-12h00m00s\\x",
        # The first segment is not an instrument name.
        "x.raw_2026.01.01-12h00m00s",
        "bad instrument_2026.01.01-12h00m00s",
        "_2026.01.01-12h00m00s",
        "..",
        "",
    ],
)
def test_parse_path_refuses_a_name_that_is_not_one_segment_of_its_instrument(
    filename,
):
    with pytest.raises(m_name.FilestorePathError):
        m_name.parse_path_from_item_filename(filename)


def test_the_refusal_is_still_a_value_error_for_callers_that_fall_back():
    # Callers that treat an unparseable name as "no path" catch ValueError.
    assert issubclass(m_name.FilestorePathError, ValueError)
    assert m_name._data_file_extension("./B_2026.01.01-12h00m00s") is None


def test_parse_path_accepts_a_stored_name():
    path = m_name.parse_path_from_item_filename("Orbi-Lab2_2026.01.01-12h00m00s_x")
    parts = pathlib.Path(path).parts
    assert parts[-3:] == (
        "Orbi-Lab2",
        "2026.01.01",
        "Orbi-Lab2_2026.01.01-12h00m00s_x",
    )


def test_parse_path_checks_the_joined_path_even_behind_the_name_rule(monkeypatch):
    # The containment check stands on its own: with the name rule switched off,
    # the path "./B" would build still leaves the folder it was built for.
    monkeypatch.setattr(m_name, "validate_item_filename", lambda *a, **k: None)
    with pytest.raises(m_name.FilestorePathError, match="own instrument"):
        m_name.parse_path_from_item_filename("./B_2026.01.01-12h00m00s")


@pytest.mark.parametrize(
    ("filename", "instrument"),
    [
        ("./B_2026.01.01-12h00m00s", "A"),
        ("B_2026.01.01-12h00m00s", "A"),
        ("A-2_2026.01.01-12h00m00s", "A"),
        ("A", "B"),
        # The instrument part is right; the rest carries a path or a NUL.
        ("A_2026.01.01-12h00m00s/../../B/x", "A"),
        ("A_2026.01.01-12h00m00s\\x", "A"),
        ("A_2026.01.01-12h00m00s\0x", "A"),
    ],
)
def test_validate_item_filename_refuses_a_name_of_another_instrument(
    filename, instrument
):
    with pytest.raises(m_name.FilestorePathError):
        m_name.validate_item_filename(filename, instrument)


def test_validate_item_filename_accepts_a_name_of_its_instrument():
    m_name.validate_item_filename("A_2026.01.01-12h00m00s_x", "A")
    # No "_" at all: the whole name is the instrument part.
    m_name.validate_item_filename("A", "A")
