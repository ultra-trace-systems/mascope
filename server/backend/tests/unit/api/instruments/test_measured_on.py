"""What a file's props say of the instrument it was measured on."""

import pytest

from mascope_backend.api.new.instruments.registry import (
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
