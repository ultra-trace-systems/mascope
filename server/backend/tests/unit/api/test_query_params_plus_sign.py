"""
Unit tests: which query fields read a space as a plus sign.

A ``+`` written bare into a query string arrives as a space.
``QueryParamsModel`` reads it back as ``+`` in the two polarity fields, where
a space cannot be meant, and nowhere else: in a file name, a method file or a
mechanism a space can be meant, and a correct client's space must survive
(GitHub #1076).
"""

from mascope_backend.api.models.ionization_mechanisms.ionization_mechanism_pydantic_model import (
    GetIonizationMechanismsQueryParams,
)
from mascope_backend.api.models.sample.files.sample_file_pydantic_model import (
    GetRecentSampleFilesQueryParams,
    GetSampleFilesQueryParams,
)
from mascope_backend.api.models.samples.sample_pydantic_model import (
    GetSamplesQueryParams,
)
from mascope_backend.api.new.instrument_configs.schemas import (
    GetInstrumentConfigsQueryParams,
)


def test_a_polarity_of_one_space_reads_plus():
    assert GetSamplesQueryParams(polarity=[" "]).polarity == ["+"]


def test_each_polarity_in_a_list_reads_its_spaces_as_plus():
    assert GetSamplesQueryParams(polarity=["-", " "]).polarity == ["-", "+"]


def test_a_mechanism_polarity_of_one_space_reads_plus():
    params = GetIonizationMechanismsQueryParams(ionization_mechanism_polarity=" ")
    assert params.ionization_mechanism_polarity == "+"


def test_a_sample_file_filename_keeps_its_space():
    assert GetSampleFilesQueryParams(filename="a b.raw").filename == "a b.raw"


def test_a_recent_sample_file_filename_keeps_its_space():
    assert GetRecentSampleFilesQueryParams(filename="a b.raw").filename == "a b.raw"


def test_a_sample_filename_keeps_its_space():
    assert GetSamplesQueryParams(filename="a b.raw").filename == "a b.raw"


def test_an_instrument_config_filename_keeps_its_space():
    assert GetInstrumentConfigsQueryParams(filename="a b.raw").filename == "a b.raw"


def test_an_instrument_config_method_file_keeps_its_space():
    params = GetInstrumentConfigsQueryParams(method_file="method a b")
    assert params.method_file == "method a b"


def test_a_mechanism_keeps_its_space():
    params = GetIonizationMechanismsQueryParams(ionization_mechanism=["+H+ (a b)"])
    assert params.ionization_mechanism == ["+H+ (a b)"]


def test_a_plus_sign_sent_encoded_is_kept():
    """What both shipped clients send: ``%2B``, which arrives as ``+``."""
    assert GetSamplesQueryParams(filename="a+b.raw").filename == "a+b.raw"
    params = GetIonizationMechanismsQueryParams(ionization_mechanism=["+H+"])
    assert params.ionization_mechanism == ["+H+"]
