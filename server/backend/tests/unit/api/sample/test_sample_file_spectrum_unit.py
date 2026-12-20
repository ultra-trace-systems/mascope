"""A sample file's averaged spectrum is served in its instrument's unit.

``GET /api/sample/files/{id}/spectrum`` names the unit of its intensities by
the file's recorded instrument type (``mascope_backend.api.lib.intensity_units``):
counts on an Orbitrap, ions/s on a TOF, and none for a file whose class it does
not know. No DB or file I/O: the file's record and its spectrum are stubbed.
"""

from unittest.mock import AsyncMock, patch

import pytest

from mascope_backend.api.controllers.sample.files import sample_files_controller


_MOD = "mascope_backend.api.controllers.sample.files.sample_files_controller"


async def _spectrum(instrument_type):
    record = {"data": {"filename": "file", "instrument_type": instrument_type}}
    with (
        patch(f"{_MOD}.get_sample_file", AsyncMock(return_value=record)),
        patch(f"{_MOD}._sync_get_sum_spectrum", return_value=([100.0], [2.0])),
    ):
        return await sample_files_controller.get_sample_file_spectrum("file-id")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("instrument_type", "unit"), [("orbi", "counts"), ("tof", "ions/s"), (None, None)]
)
async def test_the_spectrum_names_its_instruments_unit(instrument_type, unit):
    result = await _spectrum(instrument_type)

    assert result["data"]["intensity"] == [2.0]
    assert result["data"]["intensity_unit"] == unit
