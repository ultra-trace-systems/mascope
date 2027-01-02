"""The source format and the vendor a processor records in the props: which
reader converted the file, and so which one reads it again once it is stored
(``mascope_file.name.get_sample_file_type``), and who made the instrument.
"""

from typing import get_args

import pytest

from mascope_backend.file_converter.base_processor import BaseFileProcessor
from mascope_backend.file_converter.schema import SampleFileProps
from mascope_file.name import (
    IONICON_H5,
    THERMO_RAW,
    TOFWERK_H5,
    VENDOR_BY_SOURCE_FORMAT,
)
from mascope_ionicon.processor import IoniconProcessor, TofDaqPtrProcessor
from mascope_thermo.processor import RawProcessor
from mascope_tofwerk.processor import H5Processor


@pytest.mark.parametrize(
    "processor, source_format",
    [
        (H5Processor, "tofwerk_h5"),
        (IoniconProcessor, "ionicon_h5"),
        (TofDaqPtrProcessor, "tofwerk_h5"),
        (RawProcessor, "thermo_raw"),
    ],
)
def test_each_processor_records_the_format_it_reads(processor, source_format):
    assert processor.__new__(processor).source_format == source_format


def test_every_processor_answers_for_it():
    """``SampleFileProps`` names it, so the metaclass makes it abstract, and a
    processor that does not answer cannot be made."""
    assert "source_format" in BaseFileProcessor.__abstractmethods__


def test_the_props_take_the_formats_the_readers_go_by():
    field = SampleFileProps.model_fields["source_format"]

    assert set(get_args(field.annotation)) == {TOFWERK_H5, IONICON_H5, THERMO_RAW}


@pytest.mark.parametrize(
    "processor, vendor",
    [
        (H5Processor, "TOFWERK"),
        (IoniconProcessor, "IONICON Analytik"),
        (TofDaqPtrProcessor, "IONICON Analytik"),
        (RawProcessor, "Thermo Fisher Scientific"),
    ],
)
def test_each_processor_records_who_made_the_instrument(processor, vendor):
    assert processor.__new__(processor).vendor == vendor


def test_every_processor_answers_for_the_vendor():
    assert "vendor" in BaseFileProcessor.__abstractmethods__


def test_every_format_implies_a_vendor_the_props_take():
    formats = get_args(SampleFileProps.model_fields["source_format"].annotation)
    vendors = get_args(SampleFileProps.model_fields["vendor"].annotation)

    assert set(VENDOR_BY_SOURCE_FORMAT) == set(formats)
    assert set(VENDOR_BY_SOURCE_FORMAT.values()) == set(vendors)
