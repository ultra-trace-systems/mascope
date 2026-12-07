"""
Tests for mascope_file.io module.
"""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import threading
from contextlib import contextmanager
from unittest.mock import patch

import numpy as np
import pytest
import xarray as xr
import zarr
from file_test_support import TEST_FILENAME, TEST_MZ_SIZE, TEST_TIME_SIZE

import mascope_file.io as m_io
import mascope_file.name as m_name
from mascope_file.io import ensure_sparsity_exists, write_peaks


class TestWritePeaks:
    """Tests for write_peaks function and related helpers."""

    @pytest.mark.asyncio
    async def test_full_overwrite_creates_new_zarr(
        self,
        create_peak_timeseries_dataset,
        peak_timeseries_zarr_path,
    ):
        """Test that write_peaks creates a new zarr file when none exists."""
        # Ensure no existing file
        if os.path.exists(peak_timeseries_zarr_path):
            shutil.rmtree(peak_timeseries_zarr_path)

        # Create dataset
        ds = create_peak_timeseries_dataset(fill_with_nan=True)

        # Write peaks (should trigger full overwrite since file doesn't exist)
        await write_peaks(ds, TEST_FILENAME, overwrite=False)

        # Verify file was created
        assert os.path.exists(peak_timeseries_zarr_path)

        # Verify structure
        z = zarr.open(peak_timeseries_zarr_path, mode="r")
        assert "mz" in z
        assert "time" in z
        assert "peak_areas" in z
        assert "peak_heights" in z
        assert "is_timeseries_computed" in z
        assert "is_satellite" in z
        assert "is_weak" in z
        assert "sum_peak_areas" in z
        assert "sum_peak_heights" in z
        assert "signal_to_noise" in z
        assert "polarity" in z

        # Verify dimensions
        assert z["mz"].shape == (TEST_MZ_SIZE,)
        assert z["time"].shape == (TEST_TIME_SIZE,)
        assert z["peak_areas"].shape == (TEST_MZ_SIZE, TEST_TIME_SIZE)

        # Cleanup
        shutil.rmtree(peak_timeseries_zarr_path)

    @pytest.mark.asyncio
    async def test_full_overwrite_with_flag(
        self,
        create_peak_timeseries_dataset,
        peak_timeseries_zarr_path,
    ):
        """Test that write_peaks overwrites existing file when overwrite=True."""
        # Create initial file with specific values
        initial_ds = create_peak_timeseries_dataset(fill_with_nan=True)
        await write_peaks(initial_ds, TEST_FILENAME, overwrite=True)

        # Verify initial file
        initial_zarr = zarr.open(peak_timeseries_zarr_path, mode="r")
        original_mz = initial_zarr["mz"][:]

        # Create new dataset with different m/z values
        new_mz = np.linspace(200.0, 600.0, TEST_MZ_SIZE)  # Different range
        overwritten_ds = create_peak_timeseries_dataset(
            mz_values=new_mz, fill_with_nan=True
        )

        # Overwrite
        await write_peaks(overwritten_ds, TEST_FILENAME, overwrite=True)

        # Verify file was overwritten
        overwritten_zarr = zarr.open(peak_timeseries_zarr_path, mode="r")
        new_mz_stored = overwritten_zarr["mz"][:]

        assert not np.allclose(original_mz, new_mz_stored)
        np.testing.assert_allclose(new_mz, new_mz_stored)

        # Cleanup
        shutil.rmtree(peak_timeseries_zarr_path)

    @pytest.mark.asyncio
    async def test_an_overwrite_that_fails_keeps_the_store_that_was_there(
        self,
        create_peak_timeseries_dataset,
        peak_timeseries_zarr_path,
        monkeypatch,
    ):
        """A file's peaks are detected again over a store its samples read.
        A write that fails part-way, on a full disk say, leaves that store
        as it was and nothing of the new one beside it."""
        await write_peaks(
            create_peak_timeseries_dataset(fill_with_nan=True),
            TEST_FILENAME,
            overwrite=True,
        )
        original_mz = zarr.open(peak_timeseries_zarr_path, mode="r")["mz"][:]
        replacement = create_peak_timeseries_dataset(
            mz_values=np.linspace(200.0, 600.0, TEST_MZ_SIZE), fill_with_nan=True
        )
        staged_path = peak_timeseries_zarr_path + ".staged"

        def out_of_space(self, store, **kwargs):
            os.makedirs(store)
            with open(os.path.join(store, "half-written"), "w") as f:
                f.write("mz")
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(type(replacement), "to_zarr", out_of_space)
        with pytest.raises(OSError, match="No space left on device"):
            await write_peaks(replacement, TEST_FILENAME, overwrite=True)

        np.testing.assert_array_equal(
            zarr.open(peak_timeseries_zarr_path, mode="r")["mz"][:], original_mz
        )
        assert not os.path.exists(staged_path)

    @pytest.mark.asyncio
    async def test_an_overwrite_clears_what_a_cut_short_one_left(
        self,
        create_peak_timeseries_dataset,
        peak_timeseries_zarr_path,
    ):
        """A write whose process ended leaves its half beside the store. The
        next write starts over, and the store it leaves is its own, whole."""
        await write_peaks(
            create_peak_timeseries_dataset(fill_with_nan=True),
            TEST_FILENAME,
            overwrite=True,
        )
        staged_path = peak_timeseries_zarr_path + ".staged"
        os.makedirs(os.path.join(staged_path, "leftover"))
        new_mz = np.linspace(200.0, 600.0, TEST_MZ_SIZE)

        await write_peaks(
            create_peak_timeseries_dataset(mz_values=new_mz, fill_with_nan=True),
            TEST_FILENAME,
            overwrite=True,
        )

        stored = zarr.open(peak_timeseries_zarr_path, mode="r")
        np.testing.assert_allclose(stored["mz"][:], new_mz)
        assert "leftover" not in os.listdir(peak_timeseries_zarr_path)
        assert not os.path.exists(staged_path)

    @pytest.mark.asyncio
    async def test_partial_update_single_mz(
        self,
        existing_peak_timeseries_zarr,
        create_update_dataset,
    ):
        """Test partial update of a single m/z value."""
        # Load existing data to get coordinates
        existing = xr.open_zarr(existing_peak_timeseries_zarr)
        base_mz = existing["mz"].values
        time_vals = existing["time"].values

        # Verify initial state - all NaN
        assert np.all(np.isnan(existing["peak_areas"].values))
        existing.close()

        # Create update for a single m/z (index 5)
        update_indices = [5]
        update_ds = create_update_dataset(base_mz, time_vals, update_indices)

        # Perform partial update
        await write_peaks(update_ds, TEST_FILENAME, overwrite=False)

        # Verify the update
        updated = xr.open_zarr(existing_peak_timeseries_zarr)

        # Index 5 should have non-NaN values
        assert not np.any(np.isnan(updated["peak_areas"].isel(mz=5).values))
        assert not np.any(np.isnan(updated["peak_heights"].isel(mz=5).values))
        assert updated["is_timeseries_computed"].isel(mz=5).values

        # Other indices should still be NaN
        for idx in [0, 1, 2, 3, 4, 6, 7, 8, 9]:
            assert np.all(np.isnan(updated["peak_areas"].isel(mz=idx).values))

        updated.close()

    @pytest.mark.asyncio
    async def test_partial_update_multiple_mz(
        self,
        existing_peak_timeseries_zarr,
        create_update_dataset,
    ):
        """Test partial update of multiple m/z values."""
        # Load existing data
        existing = xr.open_zarr(existing_peak_timeseries_zarr)
        base_mz = existing["mz"].values
        time_vals = existing["time"].values
        existing.close()

        # Create update for multiple m/z values (scattered across chunks)
        update_indices = [2, 7, 12, 18]
        update_ds = create_update_dataset(base_mz, time_vals, update_indices)

        # Perform partial update
        await write_peaks(update_ds, TEST_FILENAME, overwrite=False)

        # Verify the updates
        updated = xr.open_zarr(existing_peak_timeseries_zarr)

        for idx in update_indices:
            assert not np.any(np.isnan(updated["peak_areas"].isel(mz=idx).values)), (
                f"Index {idx} should have non-NaN values"
            )
            assert updated["is_timeseries_computed"].isel(mz=idx).values

        # Verify non-updated indices remain NaN
        non_updated = [i for i in range(TEST_MZ_SIZE) if i not in update_indices]
        for idx in non_updated[:5]:  # Check first few
            assert np.all(np.isnan(updated["peak_areas"].isel(mz=idx).values)), (
                f"Index {idx} should still be NaN"
            )

        updated.close()

    @pytest.mark.asyncio
    async def test_partial_update_preserves_existing_data(
        self,
        existing_peak_timeseries_zarr,
        create_update_dataset,
    ):
        """Test that partial update preserves previously computed values."""
        # Load existing data
        existing = xr.open_zarr(existing_peak_timeseries_zarr)
        base_mz = existing["mz"].values
        time_vals = existing["time"].values
        existing.close()

        # First update: indices 0-4
        update1_indices = [0, 1, 2, 3, 4]
        update1_ds = create_update_dataset(base_mz, time_vals, update1_indices)
        await write_peaks(update1_ds, TEST_FILENAME, overwrite=False)

        # Read the values we just wrote
        after_first = xr.open_zarr(existing_peak_timeseries_zarr)
        first_update_values = (
            after_first["peak_areas"].isel(mz=slice(0, 5)).values.copy()
        )
        after_first.close()

        # Second update: indices 5-9
        update2_indices = [5, 6, 7, 8, 9]
        update2_ds = create_update_dataset(base_mz, time_vals, update2_indices)
        await write_peaks(update2_ds, TEST_FILENAME, overwrite=False)

        # Verify first update values are preserved
        final = xr.open_zarr(existing_peak_timeseries_zarr)

        np.testing.assert_array_equal(
            first_update_values,
            final["peak_areas"].isel(mz=slice(0, 5)).values,
            err_msg="First update values should be preserved after second update",
        )

        # Verify second update was applied
        for idx in update2_indices:
            assert not np.any(np.isnan(final["peak_areas"].isel(mz=idx).values))

        final.close()

    @pytest.mark.asyncio
    async def test_partial_update_data_integrity(
        self,
        existing_peak_timeseries_zarr,
        create_update_dataset,
    ):
        """Test that partial update writes correct values."""
        # Load existing data
        existing = xr.open_zarr(existing_peak_timeseries_zarr)
        base_mz = existing["mz"].values
        time_vals = existing["time"].values
        existing.close()

        # Create update with known values
        update_indices = [10]
        update_ds = create_update_dataset(base_mz, time_vals, update_indices)

        # Store the values we're about to write
        expected_areas = update_ds["peak_areas"].values.copy()
        expected_heights = update_ds["peak_heights"].values.copy()

        # Perform update
        await write_peaks(update_ds, TEST_FILENAME, overwrite=False)

        # Verify exact values
        updated = xr.open_zarr(existing_peak_timeseries_zarr)

        np.testing.assert_array_almost_equal(
            expected_areas,
            updated["peak_areas"].isel(mz=10).values.reshape(1, -1),
            err_msg="peak_areas values should match exactly",
        )
        np.testing.assert_array_almost_equal(
            expected_heights,
            updated["peak_heights"].isel(mz=10).values.reshape(1, -1),
            err_msg="peak_heights values should match exactly",
        )

        updated.close()


class TestWritePeaksEdgeCases:
    """Edge case tests for write_peaks."""

    @pytest.mark.asyncio
    async def test_update_all_mz_values(
        self,
        existing_peak_timeseries_zarr,
        create_update_dataset,
    ):
        """Test updating all m/z values at once."""
        existing = xr.open_zarr(existing_peak_timeseries_zarr)
        base_mz = existing["mz"].values
        time_vals = existing["time"].values
        existing.close()

        # Update all indices
        update_indices = list(range(TEST_MZ_SIZE))
        update_ds = create_update_dataset(base_mz, time_vals, update_indices)

        await write_peaks(update_ds, TEST_FILENAME, overwrite=False)

        # Verify all values are now non-NaN
        updated = xr.open_zarr(existing_peak_timeseries_zarr)
        assert not np.any(np.isnan(updated["peak_areas"].values))
        assert not np.any(np.isnan(updated["peak_heights"].values))
        assert np.all(updated["is_timeseries_computed"].values)

        updated.close()

    @pytest.mark.asyncio
    async def test_update_first_and_last_mz(
        self,
        existing_peak_timeseries_zarr,
        create_update_dataset,
    ):
        """Test updating boundary m/z values (first and last)."""
        existing = xr.open_zarr(existing_peak_timeseries_zarr)
        base_mz = existing["mz"].values
        time_vals = existing["time"].values
        existing.close()

        # Update first and last indices
        update_indices = [0, TEST_MZ_SIZE - 1]
        update_ds = create_update_dataset(base_mz, time_vals, update_indices)

        await write_peaks(update_ds, TEST_FILENAME, overwrite=False)

        updated = xr.open_zarr(existing_peak_timeseries_zarr)

        # First and last should be updated
        assert not np.any(np.isnan(updated["peak_areas"].isel(mz=0).values))
        assert not np.any(np.isnan(updated["peak_areas"].isel(mz=-1).values))

        # Middle values should still be NaN
        assert np.all(np.isnan(updated["peak_areas"].isel(mz=10).values))

        updated.close()

    @pytest.mark.asyncio
    async def test_repeated_updates_same_mz(
        self,
        existing_peak_timeseries_zarr,
        create_update_dataset,
    ):
        """Test that repeated updates to the same m/z overwrite previous values."""
        existing = xr.open_zarr(existing_peak_timeseries_zarr)
        base_mz = existing["mz"].values
        time_vals = existing["time"].values
        existing.close()

        # First update with seed=42
        update_indices = [5]
        update1_ds = create_update_dataset(base_mz, time_vals, update_indices, seed=42)
        await write_peaks(update1_ds, TEST_FILENAME, overwrite=False)

        # Read first values
        after_first = xr.open_zarr(existing_peak_timeseries_zarr)
        first_values = after_first["peak_areas"].isel(mz=5).values.copy()
        after_first.close()

        # Second update with different seed for different values
        update2_ds = create_update_dataset(base_mz, time_vals, update_indices, seed=99)
        await write_peaks(update2_ds, TEST_FILENAME, overwrite=False)

        # Read second values
        after_second = xr.open_zarr(existing_peak_timeseries_zarr)
        second_values = after_second["peak_areas"].isel(mz=5).values
        after_second.close()

        # Values should have changed
        assert not np.allclose(first_values, second_values)


class TestPeaksSharingAnMz:
    """Peaks of one file that sit on the same m/z.

    A raw Orbitrap file's polarities are detected apart and stored on one m/z
    axis, and a scan's centroids are single precision, so a peak of each that
    was seen in one scan only can hold exactly the same value. The store is
    read and filled by m/z, and neither may count on its axis being unique.
    """

    # Rows 1 and 2 share an m/z
    MZ = np.array([100.0, 200.0, 200.0, 300.0, 400.0])
    SHARED_ROWS = (1, 2)

    @staticmethod
    def _fill(mz: float, time: np.ndarray) -> xr.Dataset:
        """One peak's timeseries, as a fill of the store writes it."""
        rising = np.arange(1.0, time.size + 1.0)
        return xr.Dataset(
            data_vars={
                "peak_areas": (["mz", "time"], 7.0 * rising[np.newaxis, :]),
                "peak_heights": (["mz", "time"], rising[np.newaxis, :]),
                "is_timeseries_computed": (["mz"], np.array([True])),
                "sparsity": (["mz"], np.array([0.25])),
            },
            coords={"mz": np.array([mz]), "time": time},
        )

    @pytest.mark.parametrize(
        ("weak", "satellite"),
        [
            pytest.param((1, 5, 6), (2, 6, 19), id="some"),
            pytest.param((), (), id="none"),
            pytest.param(tuple(range(TEST_MZ_SIZE)), (), id="all"),
        ],
    )
    @pytest.mark.asyncio
    async def test_a_unique_axis_loads_as_a_selection_by_mz_does(
        self,
        weak,
        satellite,
        create_peak_timeseries_dataset,
        peak_timeseries_zarr_path,
    ):
        """Dropping by position hands out what selecting the kept m/z values does.

        On an axis without a shared m/z, which is nearly every store's, the
        two cannot differ: the rows, their order, every variable and
        coordinate and the attributes all come out the same.
        """
        ds = create_peak_timeseries_dataset(fill_with_nan=False)
        ds["is_weak"].values[list(weak)] = True
        ds["is_satellite"].values[list(satellite)] = True
        await write_peaks(ds, TEST_FILENAME, overwrite=True)

        loaded = m_io.load_peak_data(TEST_FILENAME)

        everything = m_io.load_peak_data(TEST_FILENAME, drop_bad_peaks=False)
        kept = ~(everything.is_weak | everything.is_satellite).values
        xr.testing.assert_identical(
            loaded, everything.sel(mz=everything.mz.values[kept])
        )
        assert loaded.mz.size == TEST_MZ_SIZE - len({*weak, *satellite})

    @pytest.mark.asyncio
    async def test_two_dropped_peaks_sharing_an_mz_do_not_stop_the_load(
        self,
        create_peak_timeseries_dataset,
        peak_timeseries_zarr_path,
    ):
        """One shared m/z must not cost the file every one of its peaks.

        Selecting by m/z needs the whole axis to be unique, whatever is asked
        of it, so it fails on a pair that is dropped anyway: two noise peaks
        of opposite polarity, which is what such a pair usually is.
        """
        ds = create_peak_timeseries_dataset(mz_values=self.MZ)
        ds["is_weak"].values[1] = True
        ds["is_satellite"].values[2] = True
        await write_peaks(ds, TEST_FILENAME, overwrite=True)

        loaded = m_io.load_peak_data(TEST_FILENAME)

        assert loaded.peak_id.values.tolist() == ["peak_0000", "peak_0003", "peak_0004"]
        assert loaded.mz.values.tolist() == [100.0, 300.0, 400.0]

    @pytest.mark.parametrize("dropped", SHARED_ROWS)
    @pytest.mark.asyncio
    async def test_a_kept_peak_loads_beside_a_dropped_one_at_its_mz(
        self,
        dropped,
        create_peak_timeseries_dataset,
        peak_timeseries_zarr_path,
    ):
        """The kept peak of a pair is loaded, and the axis it is on is unique."""
        kept = sum(self.SHARED_ROWS) - dropped
        ds = create_peak_timeseries_dataset(mz_values=self.MZ)
        ds["is_weak"].values[dropped] = True
        await write_peaks(ds, TEST_FILENAME, overwrite=True)

        loaded = m_io.load_peak_data(TEST_FILENAME)

        assert loaded.peak_id.values.tolist() == [
            f"peak_{row:04d}" for row in (0, kept, 3, 4)
        ]
        assert loaded.peak_id.sel(mz=200.0).values.item() == f"peak_{kept:04d}"

    @pytest.mark.parametrize("flag", ["is_weak", "is_satellite"])
    @pytest.mark.parametrize("dropped", SHARED_ROWS)
    @pytest.mark.parametrize(
        "rows_per_chunk",
        [
            pytest.param(None, id="one chunk"),
            pytest.param(2, id="pair across chunks"),
        ],
    )
    @pytest.mark.asyncio
    async def test_a_fill_lands_on_the_kept_peak_of_a_shared_mz(
        self,
        rows_per_chunk,
        dropped,
        flag,
        create_peak_timeseries_dataset,
        peak_timeseries_zarr_path,
    ):
        """A fill is for the peak a load hands out, whichever row that is.

        A search of the axis finds the first row holding the m/z. With the
        kept peak on the second, a fill written there lands on the dropped
        peak, and the kept one reads as never computed on every ask.

        The chunk a fill is written in is worked out from its row too, so the
        pair is also put either side of a chunk boundary. Sent to the first
        row's chunk and addressed to the second row, a fill is written
        nowhere, and nothing says so.
        """
        kept = sum(self.SHARED_ROWS) - dropped
        ds = create_peak_timeseries_dataset(mz_values=self.MZ)
        ds[flag].values[dropped] = True
        if rows_per_chunk:
            # Rows 0-1 | 2-3 | 4: the pair is the last row of one chunk and
            # the first of the next
            ds = ds.chunk({"mz": rows_per_chunk})
        await write_peaks(ds, TEST_FILENAME, overwrite=True)
        if rows_per_chunk:
            store = zarr.open(peak_timeseries_zarr_path, mode="r")
            assert store["peak_areas"].chunks[0] == rows_per_chunk
        fill = self._fill(200.0, ds.time.values)

        await write_peaks(fill, TEST_FILENAME, overwrite=False)

        stored = xr.open_zarr(peak_timeseries_zarr_path)
        assert np.flatnonzero(stored.is_timeseries_computed.values).tolist() == [kept]
        np.testing.assert_array_equal(
            stored.peak_heights.values[kept], fill.peak_heights.values[0]
        )
        np.testing.assert_array_equal(
            stored.peak_areas.values[kept], fill.peak_areas.values[0]
        )
        assert stored.sparsity.values[kept] == 0.25
        assert np.isnan(stored.peak_heights.values[dropped]).all()
        stored.close()
        # And the load that named the peak reads its fill back
        loaded = m_io.load_peak_data(TEST_FILENAME)
        assert loaded.is_timeseries_computed.sel(mz=200.0).values.item()

    @pytest.mark.parametrize(
        "weak",
        [
            pytest.param((), id="both kept"),
            pytest.param(SHARED_ROWS, id="neither kept"),
        ],
    )
    @pytest.mark.asyncio
    async def test_a_fill_that_names_no_single_peak_is_refused(
        self,
        weak,
        create_peak_timeseries_dataset,
        peak_timeseries_zarr_path,
    ):
        """An m/z two kept peaks share names neither, and so with two dropped.

        Written to the first row found, the fill of one would pass for the
        fill of the other. Nothing is written instead.
        """
        ds = create_peak_timeseries_dataset(mz_values=self.MZ)
        ds["is_weak"].values[list(weak)] = True
        await write_peaks(ds, TEST_FILENAME, overwrite=True)

        with pytest.raises(ValueError, match="names no single peak"):
            await write_peaks(
                self._fill(200.0, ds.time.values), TEST_FILENAME, overwrite=False
            )

        stored = xr.open_zarr(peak_timeseries_zarr_path)
        assert not stored.is_timeseries_computed.values.any()
        assert np.isnan(stored.peak_heights.values).all()
        stored.close()

    @pytest.mark.asyncio
    async def test_a_peak_alone_at_its_mz_is_filled_whatever_its_flags(
        self,
        create_peak_timeseries_dataset,
        peak_timeseries_zarr_path,
    ):
        """Only the rows sharing an m/z are told apart by their flags.

        A weak peak alone at its m/z is the row its m/z names, in a store
        that holds a shared m/z elsewhere as in one that holds none.
        """
        ds = create_peak_timeseries_dataset(mz_values=self.MZ)
        ds["is_weak"].values[[1, 3]] = True
        await write_peaks(ds, TEST_FILENAME, overwrite=True)

        await write_peaks(
            self._fill(300.0, ds.time.values), TEST_FILENAME, overwrite=False
        )

        stored = xr.open_zarr(peak_timeseries_zarr_path)
        assert np.flatnonzero(stored.is_timeseries_computed.values).tolist() == [3]
        stored.close()


class TestAnMzOffTheAxis:
    """A fill for an m/z the store's axis does not hold.

    A fill's m/z values are read off the store, so they are on its axis to the
    last bit, unless the axis was rewritten after they were read: an m/z
    calibration moves every peak of a file. Such a fill is for no row of the
    store as it then stands, and the nearest one is no stand-in. Two peaks of
    a file can be a few ppm apart, and a per-stream store sets two rows a part
    in a trillion apart, so the row found for an m/z that is off the axis is
    as likely the next peak's.
    """

    # Rows 1 and 2 are 5 ppm apart
    MZ = np.array([100.0, 200.0, 200.001, 300.0])

    @pytest.mark.parametrize(
        "mz",
        [
            # 2 ppm above row 1 and 3 ppm below row 2, the first row at or
            # above it: within a tolerance it is written there
            pytest.param(200.0004, id="between two rows"),
            # 7 ppm above row 3, with no row at or above it at all
            pytest.param(300.002, id="above the last row"),
            # Row 1 is the first row at or above it, and no tolerance however
            # tight tells the two apart
            pytest.param(np.nextafter(200.0, 0.0), id="the last bit below a row"),
        ],
    )
    @pytest.mark.asyncio
    async def test_a_fill_naming_an_mz_off_the_axis_is_refused_whole(
        self,
        mz,
        create_peak_timeseries_dataset,
        create_update_dataset,
        peak_timeseries_zarr_path,
    ):
        """One m/z off the axis refuses the fill, the peaks it does name included.

        The fill is for two peaks, and row 0 is named exactly. Written to the
        row found for the other, it would be scaled to another peak's summed
        intensity and flag that peak computed, until the file's peaks are
        detected again.
        """
        ds = create_peak_timeseries_dataset(mz_values=self.MZ)
        await write_peaks(ds, TEST_FILENAME, overwrite=True)
        before = xr.open_zarr(peak_timeseries_zarr_path).load()
        fill = create_update_dataset(np.array([100.0, mz]), ds.time.values, [0, 1])

        with pytest.raises(m_io.MzNotOnAxisError, match="not present in existing"):
            await write_peaks(fill, TEST_FILENAME, overwrite=False)

        after = xr.open_zarr(peak_timeseries_zarr_path).load()
        xr.testing.assert_identical(after, before)
        assert not after.is_timeseries_computed.values.any()

    @pytest.mark.asyncio
    async def test_a_fill_of_a_store_without_peaks_is_refused(
        self,
        create_peak_timeseries_dataset,
        create_update_dataset,
        peak_timeseries_zarr_path,
    ):
        """A blank measurement's store has no row to hold an m/z up against."""
        ds = create_peak_timeseries_dataset(mz_values=np.array([]))
        await write_peaks(ds, TEST_FILENAME, overwrite=True)
        fill = create_update_dataset(np.array([100.0]), ds.time.values, [0])

        with pytest.raises(m_io.MzNotOnAxisError, match="not present in existing"):
            await write_peaks(fill, TEST_FILENAME, overwrite=False)

        stored = zarr.open(peak_timeseries_zarr_path, mode="r")
        assert stored["mz"].shape == (0,)
        assert stored["peak_heights"].shape == (0, TEST_TIME_SIZE)

    def test_the_refusal_is_a_value_error(self):
        """The API layer maps a ValueError to a client-class failure."""
        assert issubclass(m_io.MzNotOnAxisError, ValueError)

    @pytest.mark.asyncio
    async def test_a_fill_naming_no_single_peak_is_another_refusal(
        self,
        create_peak_timeseries_dataset,
        create_update_dataset,
        peak_timeseries_zarr_path,
    ):
        """Two kept peaks at one m/z: the m/z is on the axis, and reading the
        store again tells the two no better apart. What computes a fill again
        for an m/z off the axis must not take this for one."""
        ds = create_peak_timeseries_dataset(mz_values=np.array([100.0, 200.0, 200.0]))
        await write_peaks(ds, TEST_FILENAME, overwrite=True)
        fill = create_update_dataset(np.array([200.0]), ds.time.values, [0])

        with pytest.raises(ValueError, match="names no single peak") as refusal:
            await write_peaks(fill, TEST_FILENAME, overwrite=False)

        assert not isinstance(refusal.value, m_io.MzNotOnAxisError)


class TestAFillMeetingANewDetection:
    """A fill in flight while the file's peaks are detected again.

    A detection writes a new store in the old one's place, its rows those of
    other peaks. A fill finds its rows by m/z and writes them by number, so
    the rows it writes have to be found in the store it writes them into:
    the old store's row numbers are other peaks' rows in the new one, and a
    fill written there flags those peaks computed with another peak's
    timeseries, with nothing to say so until the next detection.
    """

    MZ = np.array([100.0, 200.0, 300.0])
    # The fill's m/z is on the new axis, one row further down
    MZ_WITH_A_NEW_PEAK = np.array([50.0, 100.0, 200.0, 300.0])
    # A calibration-like shift: the fill's m/z is on no row of it
    MZ_SHIFTED = MZ * (1 + 3e-6)

    @staticmethod
    def _detect_again(mz: np.ndarray, create_peak_timeseries_dataset) -> None:
        ds = create_peak_timeseries_dataset(mz_values=mz, seed=7)
        asyncio.run(write_peaks(ds, TEST_FILENAME, overwrite=True))

    @pytest.mark.asyncio
    async def test_a_detection_during_the_lookup_waits_for_the_fill(
        self,
        create_peak_timeseries_dataset,
        create_update_dataset,
        peak_timeseries_zarr_path,
    ):
        """The fill's rows are found under the store's lock, so a detection
        that arrives once they are found waits until they are written. The
        fill lands in the old store, which the detection then replaces whole.
        """
        ds = create_peak_timeseries_dataset(mz_values=self.MZ)
        await write_peaks(ds, TEST_FILENAME, overwrite=True)
        fill = create_update_dataset(self.MZ, ds.time.values, [1])
        lookup = m_io._get_chunk_metadata
        detection = threading.Thread(
            target=self._detect_again,
            args=(self.MZ_WITH_A_NEW_PEAK, create_peak_timeseries_dataset),
        )
        waited = []

        def _lookup_then_detect(*args, **kwargs):
            chunk_info = lookup(*args, **kwargs)
            detection.start()
            # Long enough for an unhindered detection of three peaks to end
            detection.join(timeout=2.0)
            waited.append(detection.is_alive())
            return chunk_info

        with patch.object(m_io, "_get_chunk_metadata", _lookup_then_detect):
            await write_peaks(fill, TEST_FILENAME, overwrite=False)
        detection.join(timeout=30)

        assert waited == [True]
        stored = xr.open_zarr(peak_timeseries_zarr_path).load()
        np.testing.assert_array_equal(stored.mz.values, self.MZ_WITH_A_NEW_PEAK)
        assert not stored.is_timeseries_computed.values.any()
        assert np.isnan(stored.peak_heights.values).all()

    @pytest.mark.parametrize(
        ("new_mz", "row"),
        [
            pytest.param(MZ_WITH_A_NEW_PEAK, 2, id="the m/z on another row"),
            pytest.param(MZ_SHIFTED, None, id="the m/z on no row"),
        ],
    )
    @pytest.mark.asyncio
    async def test_a_detection_before_the_lock_is_the_store_the_fill_reads(
        self,
        new_mz,
        row,
        create_peak_timeseries_dataset,
        create_update_dataset,
        peak_timeseries_zarr_path,
    ):
        """A detection that ends before the fill takes the store's lock
        leaves the fill to find its rows in the new store: on the row that
        now holds its m/z, or refused when no row holds it."""
        ds = create_peak_timeseries_dataset(mz_values=self.MZ)
        await write_peaks(ds, TEST_FILENAME, overwrite=True)
        fill = create_update_dataset(self.MZ, ds.time.values, [1])
        take_the_lock = m_io.zarr_write_lock
        armed = [True]

        @contextmanager
        def _detect_then_lock(*args, **kwargs):
            if armed[0]:
                armed[0] = False
                self._detect_again(new_mz, create_peak_timeseries_dataset)
            with take_the_lock(*args, **kwargs):
                yield

        with patch.object(m_io, "zarr_write_lock", _detect_then_lock):
            if row is None:
                with pytest.raises(m_io.MzNotOnAxisError):
                    await write_peaks(fill, TEST_FILENAME, overwrite=False)
            else:
                await write_peaks(fill, TEST_FILENAME, overwrite=False)

        stored = xr.open_zarr(peak_timeseries_zarr_path).load()
        np.testing.assert_array_equal(stored.mz.values, new_mz)
        computed = np.flatnonzero(stored.is_timeseries_computed.values).tolist()
        assert computed == ([] if row is None else [row])
        if row is not None:
            np.testing.assert_array_equal(
                stored.peak_heights.values[row], fill.peak_heights.values[0]
            )


def test_the_calibration_lock_is_named_beside_the_samples_stores(sample_file_path):
    """Beside them and none of them: taking it must not collide with the
    lock of a store the apply it guards goes on to write."""
    path = m_io.mz_calibration_lock_path(TEST_FILENAME)

    assert path == os.path.join(sample_file_path, "mz_calibration")
    assert not path.endswith(".zarr")


def test_the_detection_lock_is_named_beside_the_samples_stores(sample_file_path):
    """Beside them and none of them, as the calibration lock is - and not
    among what deleting a sample's peaks sweeps away, which is every
    ``peak_*`` beside them: a detection holds its lock across the write of
    the store it guards."""
    path = m_io.peak_detection_lock_path(TEST_FILENAME)

    assert path == os.path.join(sample_file_path, "detection")
    assert not path.endswith(".zarr")
    assert not os.path.basename(path).startswith("peak_")
    assert path != m_io.mz_calibration_lock_path(TEST_FILENAME)


class TestEnsureSparsityExists:
    """Tests for ensure_sparsity_exists backwards compatibility function."""

    def test_returns_false_when_sparsity_already_present(
        self,
        existing_peak_timeseries_zarr,
    ):
        """Test that no migration occurs if sparsity already exists."""
        # The fixture now includes sparsity, so it should already be present
        result = ensure_sparsity_exists(TEST_FILENAME)
        assert result is False

    def test_creates_sparsity_for_zarr_without_it(
        self,
        peak_timeseries_zarr_path,
        create_peak_timeseries_dataset,
    ):
        """Test that sparsity is created when missing from zarr file."""
        # Create a dataset WITHOUT sparsity to simulate an old zarr
        ds = create_peak_timeseries_dataset(fill_with_nan=True)
        ds = ds.drop_vars("sparsity")
        ds.to_zarr(peak_timeseries_zarr_path, mode="w")

        # Verify sparsity is missing
        z = zarr.open(peak_timeseries_zarr_path, mode="r")
        assert "sparsity" not in z

        # Run migration
        result = ensure_sparsity_exists(TEST_FILENAME)
        assert result is True

        # Verify sparsity was created
        z = zarr.open(peak_timeseries_zarr_path, mode="r")
        assert "sparsity" in z
        assert z["sparsity"].shape == (TEST_MZ_SIZE,)
        assert z["sparsity"].dtype == np.float64

        # All should be 0.0 since no timeseries was computed
        assert np.all(z["sparsity"][:] == 0.0)

        # Verify xarray dimension metadata
        assert z["sparsity"].attrs["_ARRAY_DIMENSIONS"] == ["mz"]

        # Cleanup
        shutil.rmtree(peak_timeseries_zarr_path)

    def test_computes_sparsity_for_computed_peaks_with_gaps(
        self,
        peak_timeseries_zarr_path,
        create_peak_timeseries_dataset,
    ):
        """Test that sparsity=True for computed peaks with heights <= 0."""
        ds = create_peak_timeseries_dataset(fill_with_nan=False)
        ds = ds.drop_vars("sparsity")

        # Mark some peaks as computed
        ds["is_timeseries_computed"].values[0] = True
        ds["is_timeseries_computed"].values[1] = True
        ds["is_timeseries_computed"].values[2] = True

        # Make peak 0 have a zero height (sparse)
        ds["peak_heights"].values[0, 5] = 0.0

        # Make peak 1 have a negative height (sparse)
        ds["peak_heights"].values[1, 3] = -1.0

        # Peak 2 remains all positive (not sparse)
        ds["peak_heights"].values[2, :] = np.abs(ds["peak_heights"].values[2, :]) + 1.0

        # Make peak 0 also have a NaN height (counts as sparse)
        ds["peak_heights"].values[0, 6] = np.nan

        ds.to_zarr(peak_timeseries_zarr_path, mode="w")

        # Run migration
        result = ensure_sparsity_exists(TEST_FILENAME)
        assert result is True

        # Verify results
        z = zarr.open(peak_timeseries_zarr_path, mode="r")
        sparsity = z["sparsity"][:]
        n_time = ds.sizes["time"]

        assert sparsity[0] == pytest.approx(2.0 / n_time)  # 1 zero + 1 NaN height
        assert sparsity[1] == pytest.approx(1.0 / n_time)  # 1 negative height
        assert sparsity[2] == 0.0  # all positive
        # Uncomputed peaks default to 0.0
        assert np.all(sparsity[3:] == 0.0)

        # Cleanup
        shutil.rmtree(peak_timeseries_zarr_path)

    def test_returns_false_when_zarr_does_not_exist(
        self,
        sample_file_path,
        peak_timeseries_zarr_path,
    ):
        """Test that no error is raised when zarr file doesn't exist."""
        # Ensure the zarr file does not exist
        if os.path.exists(peak_timeseries_zarr_path):
            shutil.rmtree(peak_timeseries_zarr_path)
        result = ensure_sparsity_exists(TEST_FILENAME)
        assert result is False

    @pytest.mark.asyncio
    async def test_partial_update_includes_sparsity(
        self,
        existing_peak_timeseries_zarr,
        create_update_dataset,
    ):
        """Test that partial updates correctly write sparsity values."""
        existing = xr.open_zarr(existing_peak_timeseries_zarr)
        base_mz = existing["mz"].values
        time_vals = existing["time"].values
        existing.close()

        # Create update where some peaks are sparse
        update_indices = [3, 7]
        update_ds = create_update_dataset(base_mz, time_vals, update_indices)

        # Make peak at index 0 of the update (mz index 3) sparse
        update_ds["peak_heights"].values[0, 2] = -1.0

        # Add sparsity to the update dataset
        sparsity_vals = (
            np.sum(update_ds["peak_heights"].values <= 0, axis=1)
            / update_ds.sizes["time"]
        )
        update_ds["sparsity"] = (["mz"], sparsity_vals)

        await write_peaks(update_ds, TEST_FILENAME, overwrite=False)

        # Verify
        updated = xr.open_zarr(existing_peak_timeseries_zarr)
        assert updated["sparsity"].isel(mz=3).values > 0.0  # has negative height
        assert updated["sparsity"].isel(mz=7).values == 0.0  # all positive
        updated.close()


class TestZarrV2Format:
    """Guards that the filestore keeps its zarr v2 on-disk format.

    zarr 3 reads and updates v2 stores in place but creates new ones as v3, so
    mascope_file.io pins the default. A regression here would split the
    filestore across two formats and block a downgrade to zarr 2.
    """

    @pytest.mark.asyncio
    async def test_full_overwrite_creates_v2_store(
        self,
        create_peak_timeseries_dataset,
        peak_timeseries_zarr_path,
    ):
        """A newly created peak_timeseries store must be zarr v2."""
        if os.path.exists(peak_timeseries_zarr_path):
            shutil.rmtree(peak_timeseries_zarr_path)

        ds = create_peak_timeseries_dataset(fill_with_nan=True)
        await write_peaks(ds, TEST_FILENAME, overwrite=True)

        z = zarr.open(peak_timeseries_zarr_path, mode="r")
        assert z.metadata.zarr_format == 2
        # v2 keeps its metadata in dot-files; v3 would write zarr.json instead
        assert ".zgroup" in os.listdir(peak_timeseries_zarr_path)
        assert "zarr.json" not in os.listdir(peak_timeseries_zarr_path)

        shutil.rmtree(peak_timeseries_zarr_path)

    @pytest.mark.asyncio
    async def test_partial_update_keeps_v2_format(
        self,
        existing_peak_timeseries_zarr,
        create_update_dataset,
    ):
        """Updating an existing v2 store must not migrate it to v3."""
        existing = xr.open_zarr(existing_peak_timeseries_zarr)
        base_mz = existing["mz"].values
        time_vals = existing["time"].values
        existing.close()

        update_ds = create_update_dataset(base_mz, time_vals, [2, 5])
        await write_peaks(update_ds, TEST_FILENAME, overwrite=False)

        z = zarr.open(existing_peak_timeseries_zarr, mode="r")
        assert z.metadata.zarr_format == 2

    def test_sparsity_migration_keeps_v2_format(
        self,
        peak_timeseries_zarr_path,
        create_peak_timeseries_dataset,
    ):
        """The sparsity backfill must add a v2 array to a v2 store.

        Covers the zarr 3 port of this path: Group.create_dataset was removed,
        so it now uses create_array plus an explicit assignment.
        """
        ds = create_peak_timeseries_dataset(fill_with_nan=True)
        ds = ds.drop_vars("sparsity")
        ds.to_zarr(peak_timeseries_zarr_path, mode="w")

        assert ensure_sparsity_exists(TEST_FILENAME) is True

        z = zarr.open(peak_timeseries_zarr_path, mode="r")
        assert z.metadata.zarr_format == 2
        assert z["sparsity"].metadata.zarr_format == 2
        # The backfilled variable must be visible through xarray, which needs
        # both the consolidated metadata and the _ARRAY_DIMENSIONS attribute
        reopened = xr.open_zarr(peak_timeseries_zarr_path)
        assert "sparsity" in reopened.data_vars
        assert reopened["sparsity"].dims == ("mz",)
        reopened.close()

        shutil.rmtree(peak_timeseries_zarr_path)


class TestZarrWriteLock:
    """Guards the cross-process write lock that replaced zarr's synchronizer.

    zarr 3 removed ProcessSynchronizer, and still accepts a ``synchronizer=``
    argument that it silently ignores, so a regression here would be invisible
    at runtime: the backend workers and the file converter would stop being
    serialized against each other.
    """

    def test_lock_file_lives_beside_the_store(self, peak_timeseries_zarr_path):
        """The lock must not sit inside the store, which gets overwritten."""
        lock_path = os.fsdecode(
            m_io.get_zarr_process_lock(peak_timeseries_zarr_path).path
        )
        assert not lock_path.startswith(peak_timeseries_zarr_path + os.sep)
        assert os.path.dirname(lock_path) == os.path.dirname(peak_timeseries_zarr_path)

    @staticmethod
    def _probe_other_process(lock_path: str) -> str:
        """Ask a separate OS process whether it can take the lock right now.

        The probe has to be a real subprocess. A second lock object inside
        *this* process proves nothing on POSIX: fcntl record locks are owned
        per process, not per descriptor, so the same process can always
        re-acquire a lock it already holds - and closing the second descriptor
        would silently drop the original lock as well.
        """
        probe = (
            "import sys, fasteners;"
            "lock = fasteners.InterProcessLock(sys.argv[1]);"
            "acquired = lock.acquire(blocking=False);"
            "print('ACQUIRED' if acquired else 'BLOCKED');"
            "lock.release() if acquired else None"
        )
        return subprocess.run(
            [sys.executable, "-c", probe, lock_path],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    def test_lock_excludes_another_process(self, peak_timeseries_zarr_path):
        """A second OS process must not hold the lock at the same time."""
        lock_path = os.fsdecode(
            m_io.get_zarr_process_lock(peak_timeseries_zarr_path).path
        )

        with m_io.zarr_write_lock(peak_timeseries_zarr_path):
            assert self._probe_other_process(lock_path) == "BLOCKED"

        # Released again once the context manager exits
        assert self._probe_other_process(lock_path) == "ACQUIRED"

    def test_lock_is_released_between_sequential_writes(
        self, peak_timeseries_zarr_path
    ):
        """The lock must be free again after each write, not just not deadlock.

        The inter-process lock is not reentrant, so the property worth pinning
        is that leaving the context manager really releases the file lock
        rather than leaking it to the next writer. Checked from a subprocess,
        because an in-process probe cannot observe this on POSIX at all.
        """
        lock_path = os.fsdecode(
            m_io.get_zarr_process_lock(peak_timeseries_zarr_path).path
        )
        for _ in range(3):
            with m_io.zarr_write_lock(peak_timeseries_zarr_path):
                pass
            assert self._probe_other_process(lock_path) == "ACQUIRED", (
                "lock was not released"
            )

    def test_lock_times_out_instead_of_waiting_forever(self, peak_timeseries_zarr_path):
        """A lock held by another process must not block a writer indefinitely.

        fasteners waits forever by default, and these writes are entered from
        async request handlers, so an unbounded wait pins a worker's event
        loop behind an unrelated process.
        """
        lock_path = os.fsdecode(
            m_io.get_zarr_process_lock(peak_timeseries_zarr_path).path
        )
        holder = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import sys, time, fasteners;"
                "lock = fasteners.InterProcessLock(sys.argv[1]);"
                "lock.acquire();"
                "print('HELD', flush=True);"
                "time.sleep(30)",
                lock_path,
            ],
            stdout=subprocess.PIPE,
            text=True,
        )
        try:
            assert holder.stdout.readline().strip() == "HELD"
            with pytest.raises(TimeoutError):
                with m_io.zarr_write_lock(peak_timeseries_zarr_path, timeout=0.5):
                    pass
        finally:
            holder.kill()
            holder.wait()


class TestStaleConsolidatedMetadata:
    """Guards the sparsity backfill against a stale .zmetadata.

    zarr 2 always listed the store to answer membership; zarr 3 answers from
    .zmetadata when it is present. A sparsity array can exist on disk while
    .zmetadata does not list it - the backfill is interrupted between creating
    the array and reconsolidating - and reading the consolidated view there
    reports it missing, so the backfill tries to create it again and the store
    becomes permanently unreadable.
    """

    @staticmethod
    def _make_store_with_stale_metadata(path, create_peak_timeseries_dataset):
        """Create a store whose sparsity array is absent from .zmetadata."""
        ds = create_peak_timeseries_dataset(fill_with_nan=True).drop_vars("sparsity")
        ds.to_zarr(path, mode="w")
        zmetadata_path = os.path.join(path, ".zmetadata")
        with open(zmetadata_path) as f:
            without_sparsity = f.read()

        # Real backfill: creates the array on disk and reconsolidates
        assert ensure_sparsity_exists(TEST_FILENAME) is True
        assert os.path.isdir(os.path.join(path, "sparsity"))

        # Roll .zmetadata back, as an interrupted backfill would leave it
        with open(zmetadata_path, "w") as f:
            f.write(without_sparsity)
        return zmetadata_path

    def test_backfill_repairs_stale_metadata(
        self,
        peak_timeseries_zarr_path,
        create_peak_timeseries_dataset,
    ):
        """A sparsity array missing only from .zmetadata is repaired, not recreated."""
        self._make_store_with_stale_metadata(
            peak_timeseries_zarr_path, create_peak_timeseries_dataset
        )

        # Must report "already present" and reconsolidate, not raise
        assert ensure_sparsity_exists(TEST_FILENAME) is False

        # And the repair must make it visible to xarray again
        reopened = xr.open_zarr(peak_timeseries_zarr_path)
        assert "sparsity" in reopened.data_vars
        reopened.close()

        shutil.rmtree(peak_timeseries_zarr_path)

    def test_peak_load_survives_stale_metadata(
        self,
        peak_timeseries_zarr_path,
        create_peak_timeseries_dataset,
    ):
        """load_peak_data must not be permanently broken by a stale .zmetadata."""
        self._make_store_with_stale_metadata(
            peak_timeseries_zarr_path, create_peak_timeseries_dataset
        )

        # Reading twice matters: the first call is what repairs the metadata,
        # and a store that cannot self-heal fails identically every time.
        first = m_io.load_peak_data(TEST_FILENAME)
        assert "sparsity" in first.data_vars
        first.close()
        second = m_io.load_peak_data(TEST_FILENAME)
        assert "sparsity" in second.data_vars
        second.close()

        shutil.rmtree(peak_timeseries_zarr_path)


def _drop_from_consolidated_metadata(store_path: str, prefix: str) -> None:
    """Rewrite .zmetadata so entries under ``prefix`` are no longer listed.

    Reproduces the interrupted-backfill state: the array or group is on disk,
    but the consolidated metadata written before it does not mention it.
    """
    zmetadata_path = os.path.join(store_path, ".zmetadata")
    with open(zmetadata_path) as f:
        meta = json.load(f)
    meta["metadata"] = {
        key: value
        for key, value in meta["metadata"].items()
        if not key.startswith(prefix)
    }
    with open(zmetadata_path, "w") as f:
        json.dump(meta, f)


class TestLiveStoreListing:
    """Guards every membership test and store listing against a stale .zmetadata.

    zarr 2 always listed the store to answer ``in`` / ``group_keys()`` /
    ``groups()``; zarr 3 answers from .zmetadata when it is present. On the
    write paths that difference is silent - a group or variable that exists on
    disk but is missing from a stale .zmetadata simply does not get written,
    with no exception and no log line. mascope_file.io.open_zarr_store exists
    to keep every one of those call sites reading the live store.
    """

    def test_open_zarr_store_sees_an_unlisted_array(
        self,
        peak_timeseries_zarr_path,
        create_peak_timeseries_dataset,
    ):
        """The helper itself must bypass .zmetadata."""
        ds = create_peak_timeseries_dataset(fill_with_nan=True)
        ds.to_zarr(peak_timeseries_zarr_path, mode="w")
        _drop_from_consolidated_metadata(peak_timeseries_zarr_path, "sparsity/")

        consolidated = zarr.open(peak_timeseries_zarr_path, mode="r")
        assert "sparsity" not in consolidated
        live = m_io.open_zarr_store(peak_timeseries_zarr_path)
        assert "sparsity" in live

        shutil.rmtree(peak_timeseries_zarr_path)

    @pytest.mark.asyncio
    async def test_partial_update_writes_a_variable_absent_from_zmetadata(
        self,
        existing_peak_timeseries_zarr,
        create_update_dataset,
    ):
        """_process_chunk_sync must not silently drop a variable's write.

        Its ``if var_name not in z: continue`` guard is answered from
        .zmetadata under zarr 3, so a stale one turns a real update into a
        no-op that no caller can detect.
        """
        existing = xr.open_zarr(existing_peak_timeseries_zarr)
        base_mz = existing["mz"].values
        time_vals = existing["time"].values
        existing.close()

        _drop_from_consolidated_metadata(existing_peak_timeseries_zarr, "peak_heights/")

        update_ds = create_update_dataset(base_mz, time_vals, [2, 5])
        await write_peaks(update_ds, TEST_FILENAME, overwrite=False)

        zarr.consolidate_metadata(existing_peak_timeseries_zarr)
        updated = xr.open_zarr(existing_peak_timeseries_zarr)
        try:
            written = updated["peak_heights"].isel(mz=2).values
            expected = update_ds["peak_heights"].isel(mz=0).values
            assert not np.isnan(written).all(), "peak_heights update was dropped"
            np.testing.assert_allclose(written, expected)
        finally:
            updated.close()

    def test_update_zarr_array_coord_reaches_a_group_absent_from_zmetadata(
        self, sample_file_path
    ):
        """update_zarr_array_coord must recalibrate every group on disk.

        Skipping one leaves a store whose groups sit on two different m/z
        axes - silent corruption of the calibration, not a visible failure.
        """
        signal_path = m_name.filename_to_zarr_path(TEST_FILENAME, "signal")
        old_mz = np.linspace(100.0, 110.0, 4)
        for group in range(3):
            xr.Dataset(
                {"signal": (("time", "mz"), np.full((2, 4), float(group)))},
                coords={"time": np.arange(2) + group * 2, "mz": old_mz},
            ).to_zarr(signal_path, group=f"{group:04d}", mode="a")
        # A multi-file store also carries the coordinate at the root, which is
        # what load_coord reads before falling back to the groups.
        root = zarr.open_group(signal_path, mode="a")
        root_mz = root.create_array("mz", shape=old_mz.shape, dtype=old_mz.dtype)
        root_mz[:] = old_mz
        zarr.consolidate_metadata(signal_path)
        _drop_from_consolidated_metadata(signal_path, "0002/")

        new_mz = np.linspace(200.0, 210.0, 4)
        m_io.update_zarr_array_coord(TEST_FILENAME, "signal", "mz", new_mz)

        live = m_io.open_zarr_store(signal_path)
        for group in ("0000", "0001", "0002"):
            np.testing.assert_allclose(
                live[group]["mz"][:],
                new_mz,
                err_msg=f"group {group} kept the old m/z axis",
            )

        shutil.rmtree(signal_path)


class TestWritePathsTakeTheLock:
    """Every store-mutating path must serialize through zarr_write_lock.

    Pinning the lock in isolation is not enough: removing it from a write path
    is invisible at runtime (zarr 3 accepts and ignores a ``synchronizer=``
    argument, and nothing else complains), so the property worth asserting is
    that each write path actually enters it, and with which store.
    """

    @pytest.fixture
    def recorded_locks(self, monkeypatch):
        """Record the paths zarr_write_lock is entered with."""
        entered: list[str] = []
        original = m_io.zarr_write_lock

        @contextmanager
        def recording(zarr_path, *args, **kwargs):
            entered.append(zarr_path)
            with original(zarr_path, *args, **kwargs):
                yield

        monkeypatch.setattr(m_io, "zarr_write_lock", recording)
        return entered

    @pytest.mark.asyncio
    async def test_full_overwrite_takes_the_lock(
        self,
        recorded_locks,
        create_peak_timeseries_dataset,
        peak_timeseries_zarr_path,
    ):
        ds = create_peak_timeseries_dataset(fill_with_nan=True)
        await write_peaks(ds, TEST_FILENAME, overwrite=True)
        assert peak_timeseries_zarr_path in recorded_locks

    @pytest.mark.asyncio
    async def test_partial_update_takes_the_lock(
        self,
        recorded_locks,
        existing_peak_timeseries_zarr,
        create_update_dataset,
    ):
        existing = xr.open_zarr(existing_peak_timeseries_zarr)
        base_mz = existing["mz"].values
        time_vals = existing["time"].values
        existing.close()

        update_ds = create_update_dataset(base_mz, time_vals, [2, 5])
        await write_peaks(update_ds, TEST_FILENAME, overwrite=False)
        assert existing_peak_timeseries_zarr in recorded_locks

    def test_sparsity_backfill_takes_the_lock(
        self,
        recorded_locks,
        create_peak_timeseries_dataset,
        peak_timeseries_zarr_path,
    ):
        ds = create_peak_timeseries_dataset(fill_with_nan=True).drop_vars("sparsity")
        ds.to_zarr(peak_timeseries_zarr_path, mode="w")

        assert ensure_sparsity_exists(TEST_FILENAME) is True
        assert peak_timeseries_zarr_path in recorded_locks

        shutil.rmtree(peak_timeseries_zarr_path)

    def test_update_zarr_array_coord_takes_the_lock(
        self, recorded_locks, create_peak_timeseries_dataset, peak_timeseries_zarr_path
    ):
        ds = create_peak_timeseries_dataset(fill_with_nan=True)
        ds.to_zarr(peak_timeseries_zarr_path, mode="w")

        m_io.update_zarr_array_coord(
            TEST_FILENAME, "peak_timeseries", "mz", ds["mz"].values
        )
        assert peak_timeseries_zarr_path in recorded_locks

        shutil.rmtree(peak_timeseries_zarr_path)

    def test_write_batch_cache_takes_the_lock(self, recorded_locks):
        batch_id = "test-batch-lock"
        ds = xr.Dataset(
            {"intensity": (("mz",), np.arange(4, dtype=np.float64))},
            coords={"mz": np.linspace(100.0, 200.0, 4)},
        )
        m_io.write_batch_cache(batch_id, "batch_peaks", ds)

        var_path = os.path.join(
            m_name.get_batch_cache_path(batch_id), "batch_peaks.zarr"
        )
        assert var_path in recorded_locks

        m_io.delete_batch_cache(batch_id)


class TestSideCarCleanup:
    """The lock is a file where zarr 2's synchronizer left a directory.

    The glob-and-delete sweeps over a sample directory match a store's side-car
    as well as the store, and rmtree raises NotADirectoryError on a plain file.
    """

    def test_delete_peaks_removes_store_and_lock(
        self, sample_file_path, create_peak_timeseries_dataset
    ):
        peak_path = m_name.filename_to_zarr_path(TEST_FILENAME, "peak_timeseries")
        create_peak_timeseries_dataset(fill_with_nan=True).to_zarr(peak_path, mode="w")
        # Taking the lock once is what puts the side-car file on disk
        with m_io.zarr_write_lock(peak_path):
            pass
        lock_path = os.fsdecode(m_io.get_zarr_process_lock(peak_path).path)
        assert os.path.isfile(lock_path)

        m_io.delete_peaks(TEST_FILENAME)

        assert not os.path.exists(peak_path)
        assert not os.path.exists(lock_path)

    def test_remove_path_handles_both_kinds(self, sample_file_path):
        a_dir = os.path.join(sample_file_path, "some.zarr")
        a_file = os.path.join(sample_file_path, "some.lock")
        os.makedirs(a_dir)
        open(a_file, "w").close()

        m_io.remove_path(a_dir)
        m_io.remove_path(a_file)
        m_io.remove_path(a_file)  # already gone - must not raise

        assert not os.path.exists(a_dir)
        assert not os.path.exists(a_file)


class TestBatchCacheStore:
    """Covers write_batch_cache, the remaining store-creating path.

    It creates a store from scratch, so it is subject to the same zarr v3
    default as write_peaks. That it takes the write lock is asserted
    separately, in TestWritePathsTakeTheLock.
    """

    @pytest.fixture
    def batch_dataset(self):
        return xr.Dataset(
            {"intensity": (("mz",), np.arange(8, dtype=np.float64))},
            coords={"mz": np.linspace(100.0, 200.0, 8)},
        )

    def test_write_batch_cache_creates_v2_store(self, batch_dataset):
        """A batch cache store must be created as zarr v2, like every other."""
        batch_id = "test-batch-v2"
        m_io.write_batch_cache(batch_id, "batch_peaks", batch_dataset)

        var_path = os.path.join(
            m_name.get_batch_cache_path(batch_id), "batch_peaks.zarr"
        )
        store = zarr.open(var_path, mode="r")
        assert store.metadata.zarr_format == 2
        assert "zarr.json" not in os.listdir(var_path)

        m_io.delete_batch_cache(batch_id)

    def test_batch_cache_roundtrips(self, batch_dataset):
        """Values written must come back unchanged through load_batch_cache."""
        batch_id = "test-batch-roundtrip"
        m_io.write_batch_cache(batch_id, "batch_peaks", batch_dataset)

        loaded = m_io.load_batch_cache(batch_id, "batch_peaks")
        assert np.allclose(
            loaded["intensity"].values, batch_dataset["intensity"].values
        )
        assert np.allclose(loaded["mz"].values, batch_dataset["mz"].values)
        loaded.close()

        m_io.delete_batch_cache(batch_id)

    def test_delete_batch_cache_removes_the_store(self, batch_dataset):
        """Deleting the cache must remove the directory it created."""
        batch_id = "test-batch-delete"
        m_io.write_batch_cache(batch_id, "batch_peaks", batch_dataset)
        batch_path = m_name.get_batch_cache_path(batch_id)
        assert os.path.isdir(batch_path)

        m_io.delete_batch_cache(batch_id)
        assert not os.path.exists(batch_path)


class TestMissingStoreRaisesFileNotFound:
    """Pins the exception type callers catch for an absent store.

    zarr 2 raised zarr.errors.PathNotFoundError, a ValueError, which did not
    cover the FileNotFoundError load_coord raises for a path that is not there.
    zarr 3 removed that class and raises GroupNotFoundError, a subclass of
    FileNotFoundError, so a single except FileNotFoundError covers both. The
    calibration handlers depend on exactly that.
    """

    def test_load_coord_raises_file_not_found(self, sample_file_path):
        """A variable with no directory at all raises FileNotFoundError."""
        with pytest.raises(FileNotFoundError):
            m_io.load_coord(TEST_FILENAME, "peak_timeseries", "mz")

    def test_load_array_raises_file_not_found(self, sample_file_path):
        with pytest.raises(FileNotFoundError):
            m_io.load_array(TEST_FILENAME, "peak_timeseries")

    def test_empty_store_directory_is_a_file_not_found(self, sample_file_path):
        """A directory that exists but holds no zarr store raises the same kind.

        This is the case load_coord's own os.path.exists guard does not catch,
        and the one that used to surface as PathNotFoundError. Asserted through
        mascope's own loaders rather than zarr.open directly, because it is
        their contract the calibration handlers rely on.
        """
        not_a_store = os.path.join(sample_file_path, "peak_timeseries.zarr")
        os.makedirs(not_a_store, exist_ok=True)
        try:
            with pytest.raises(FileNotFoundError):
                m_io.load_coord(TEST_FILENAME, "peak_timeseries", "mz")
            with pytest.raises(FileNotFoundError):
                m_io.load_array(TEST_FILENAME, "peak_timeseries")
        finally:
            shutil.rmtree(not_a_store, ignore_errors=True)


class TestUpdateProps:
    """Tests for update_props: what it keeps, and what a failed write leaves."""

    def _write(self, sample_file_path, props):
        with open(os.path.join(sample_file_path, ".props"), "w") as f:
            json.dump(props, f)

    def _read(self, sample_file_path):
        with open(os.path.join(sample_file_path, ".props"), "r") as f:
            return json.load(f)

    def _temporaries(self, sample_file_path):
        """Leftover temporary props.

        Not the whole listing: the filestore fixture is session-scoped, so
        what else is in the directory depends on which tests ran first.
        """
        return [n for n in os.listdir(sample_file_path) if n.endswith(".tmp")]

    def test_updates_the_named_fields_and_keeps_the_rest(self, sample_file_path):
        self._write(sample_file_path, {"range": [1, 2], "mz_calibration": {"a": 1}})

        m_io.update_props(TEST_FILENAME, {"scan_streams": [{"key": "s"}]})

        assert self._read(sample_file_path) == {
            "range": [1, 2],
            "mz_calibration": {"a": 1},
            "scan_streams": [{"key": "s"}],
        }

    def test_a_failed_write_leaves_the_previous_props_intact(self, sample_file_path):
        """The reason the write goes through a temporary file.

        .props carries a sample's calibration fit, so a half-written file
        costs a refit rather than a reread. Writing in place truncated it
        before the new content was known to be complete. The rename's own
        details are tested in libraries/runtime/tests/test_atomic.py.
        """
        before = {"range": [1, 2], "mz_calibration": {"a": 1}}
        self._write(sample_file_path, before)

        with patch(
            "mascope_runtime.atomic.json.dump", side_effect=OSError("disk full")
        ):
            with pytest.raises(OSError):
                m_io.update_props(TEST_FILENAME, {"scan_streams": [{"key": "s"}]})

        assert self._read(sample_file_path) == before
        assert self._temporaries(sample_file_path) == []

    def test_a_reader_does_not_cost_an_update_its_write(self, sample_file_path):
        """Mascope reads .props often; a read must not fail a calibration write.

        On Windows the rename raises PermissionError while another handle
        holds the destination open, where the in-place write this replaced
        succeeded.
        """
        self._write(sample_file_path, {"range": [1, 2]})
        holder = open(os.path.join(sample_file_path, ".props"), "r")
        threading.Timer(0.05, holder.close).start()
        try:
            m_io.update_props(TEST_FILENAME, {"scan_streams": [{"key": "s"}]})
        finally:
            if not holder.closed:
                holder.close()

        assert self._read(sample_file_path)["scan_streams"] == [{"key": "s"}]

    def test_write_props_replaces_the_whole_document(self, sample_file_path):
        self._write(sample_file_path, {"range": [1, 2], "gone": True})

        m_io.write_props(TEST_FILENAME, {"range": [3, 4]})

        assert self._read(sample_file_path) == {"range": [3, 4]}
        assert self._temporaries(sample_file_path) == []


class TestLoadPeakDataOfAPerStreamStore:
    """A store that holds a peak list per scan stream answers its composite.

    Such a store labels each peak with its stream and says which peaks its
    polarity's composite takes - one reading of each m/z, from the stream
    that owns it - and keeps the other streams' readings of the same ions.
    Read as "the file's peaks" it answers the composite's; the whole store
    is answered on request. A pooled store has nothing to leave out.
    """

    STREAMS = [
        "FTMS - p NSI Full ms [40.0000-600.0000] R=120000 event=1",
        "FTMS - p NSI Full ms [40.0000-600.0000] R=120000 event=2",
    ]
    STITCH_MAP = {
        "rule": 1,
        "runs": {"-": [[40, 600, 1]]},
        "sources": {"-": "default"},
        "notes": [],
    }

    @staticmethod
    def _per_stream(ds: xr.Dataset) -> xr.Dataset:
        """Label a pooled dataset's peaks with two streams of one range: the
        second stream owns everything, and each ion was read by both."""
        n = ds.mz.size
        stream = np.arange(n) % 2
        ds = ds.assign(
            stream=("mz", stream),
            composite=("mz", stream == 1),
            scan_stream=("time", np.arange(ds.time.size) % 2),
        )
        ds.attrs["streams"] = list(TestLoadPeakDataOfAPerStreamStore.STREAMS)
        ds.attrs["stitch_map"] = dict(TestLoadPeakDataOfAPerStreamStore.STITCH_MAP)
        return ds

    @pytest.mark.asyncio
    async def test_a_per_stream_store_answers_its_composite(
        self, create_peak_timeseries_dataset, peak_timeseries_zarr_path
    ):
        ds = self._per_stream(create_peak_timeseries_dataset(fill_with_nan=False))
        await write_peaks(ds, TEST_FILENAME, overwrite=True)

        loaded = m_io.load_peak_data(TEST_FILENAME, drop_bad_peaks=False)
        whole = m_io.load_peak_data(
            TEST_FILENAME, drop_bad_peaks=False, composite=False
        )

        assert whole.mz.size == TEST_MZ_SIZE
        assert loaded.mz.size == TEST_MZ_SIZE // 2
        assert loaded.composite.values.all()
        assert loaded.stream.values.tolist() == [1] * loaded.mz.size
        assert loaded.attrs["streams"] == self.STREAMS
        assert loaded.attrs["stitch_map"] == self.STITCH_MAP
        assert loaded.scan_stream.size == whole.scan_stream.size
        xr.testing.assert_identical(
            loaded, whole.isel(mz=np.flatnonzero(whole.composite.values))
        )

    @pytest.mark.asyncio
    async def test_bad_peaks_and_the_other_readings_are_dropped_together(
        self, create_peak_timeseries_dataset, peak_timeseries_zarr_path
    ):
        ds = self._per_stream(create_peak_timeseries_dataset(fill_with_nan=False))
        ds["is_weak"].values[1] = True  # a composite peak, weak
        ds["is_weak"].values[2] = True  # a reading the composite leaves out
        await write_peaks(ds, TEST_FILENAME, overwrite=True)

        loaded = m_io.load_peak_data(TEST_FILENAME)

        assert loaded.mz.size == TEST_MZ_SIZE // 2 - 1
        assert not loaded.is_weak.values.any()
        assert loaded.composite.values.all()

    @pytest.mark.asyncio
    async def test_a_pooled_store_answers_the_same_either_way(
        self, create_peak_timeseries_dataset, peak_timeseries_zarr_path
    ):
        ds = create_peak_timeseries_dataset(fill_with_nan=False)
        await write_peaks(ds, TEST_FILENAME, overwrite=True)

        xr.testing.assert_identical(
            m_io.load_peak_data(TEST_FILENAME),
            m_io.load_peak_data(TEST_FILENAME, composite=False),
        )
