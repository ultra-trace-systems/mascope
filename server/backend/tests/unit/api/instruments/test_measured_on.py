"""What a file's props say of the instrument it was measured on: who made it,
and whether it ionized by proton transfer reaction.
"""

import pytest

from mascope_backend.api.new.instruments.registry import (
    ionized_by_ptr,
    vendor_in_props,
)


IONICON = "IONICON Analytik"
TOFWERK = "TOFWERK"
THERMO = "Thermo Fisher Scientific"


@pytest.mark.parametrize(
    ("props", "instrument_type", "vendor"),
    [
        # What the file says comes before what its format implies
        ({"vendor": IONICON, "source_format": "tofwerk_h5"}, "tof", IONICON),
        ({"source_format": "ionicon_h5"}, "tof", IONICON),
        ({"source_format": "tofwerk_h5"}, "tof", TOFWERK),
        ({"source_format": "thermo_raw"}, "orbi", THERMO),
        ({"vendor": None, "source_format": "ionicon_h5"}, "tof", IONICON),
        ({"vendor": "  ", "source_format": "ionicon_h5"}, "tof", IONICON),
        # Converted before either was recorded, or with no props left
        ({}, "tof", TOFWERK),
        ({}, "orbi", THERMO),
        (None, "tof", TOFWERK),
        (None, "orbi", THERMO),
        ({}, None, None),
        ({}, "quad", None),
    ],
)
def test_the_vendor_is_the_files_or_the_one_its_format_implies(
    props, instrument_type, vendor
):
    assert vendor_in_props(props, instrument_type) == vendor


def _switched_to(*reagents):
    named = [{"index": i, "reagent": name} for i, name in enumerate(reagents)]
    return {"vendor": IONICON, "acquisition_params": {"reagent": {"reagents": named}}}


@pytest.mark.parametrize(
    ("props", "ptr"),
    [
        (_switched_to("H3O+"), True),
        (_switched_to("NO+"), False),
        (_switched_to("H3O+", "O2+"), False),
        # A switch, whether or not the file names what it was between
        (_switched_to(None, None), False),
        (_switched_to("H3O+", None), False),
        # Files that do not name their one reagent
        (_switched_to(None), True),
        ({"vendor": IONICON, "acquisition_params": {"reagent": None}}, True),
        ({"source_format": "ionicon_h5", "acquisition_params": {"cycles": 9}}, True),
        # Files whose reagent was not read: TofDaq's, and an unreadable summary
        (
            {
                "vendor": IONICON,
                "source_format": "tofwerk_h5",
                "acquisition_params": {},
            },
            False,
        ),
        (
            {
                "vendor": IONICON,
                "source_format": "ionicon_h5",
                "acquisition_params": {},
            },
            False,
        ),
        ({"vendor": IONICON}, False),
        ({"vendor": TOFWERK}, False),
        ({"vendor": THERMO}, False),
        ({}, False),
        (None, False),
    ],
)
def test_an_ionicon_file_is_ptrs_when_nothing_read_says_otherwise(props, ptr):
    assert ionized_by_ptr(props) is ptr
