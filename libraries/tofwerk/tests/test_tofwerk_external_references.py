"""
``open_h5_file`` refuses a file that takes some of its contents from another
file: an external link, a dataset stored outside the file, a virtual dataset.
A soft link names a path inside the same file and stays allowed.
"""

import h5py
import numpy as np
import pytest

from mascope_tofwerk.tofwerk import ExternalReferenceError, open_h5_file


def _plain(h5_file):
    spectra = h5_file.create_group("FullSpectra")
    spectra.create_dataset("TofData", data=np.arange(12.0).reshape(3, 4))
    h5_file.attrs["IonMode"] = "positive"
    return spectra


@pytest.fixture
def other_file(tmp_path):
    """A second HDF5 file, and a plain one of bytes, for the links to name."""
    other = tmp_path / "other.h5"
    with h5py.File(other, "w") as h5_file:
        h5_file.create_dataset("TofData", data=np.ones((3, 4)))
    raw = tmp_path / "other.bin"
    raw.write_bytes(bytes(range(96)))
    return other, raw


def _external_link(h5_file, other, raw):
    _plain(h5_file)
    h5_file["Linked"] = h5py.ExternalLink(str(other), "/TofData")


def _external_link_nested(h5_file, other, raw):
    spectra = _plain(h5_file)
    inner = spectra.create_group("Inner")
    inner["Linked"] = h5py.ExternalLink(str(other), "/TofData")


def _external_storage_nested(h5_file, other, raw):
    spectra = _plain(h5_file)
    inner = spectra.create_group("Inner")
    inner.create_dataset(
        "Stored", shape=(12,), dtype="<f8", external=[(str(raw), 0, 96)]
    )


def _virtual(h5_file, other, raw):
    _plain(h5_file)
    layout = h5py.VirtualLayout(shape=(3, 4), dtype="f8")
    layout[:] = h5py.VirtualSource(str(other), "/TofData", shape=(3, 4))
    h5_file.create_virtual_dataset("Virtual", layout)


@pytest.mark.parametrize(
    "build, kind",
    [
        (_external_link, "an external link at /Linked"),
        (_external_link_nested, "an external link at /FullSpectra/Inner/Linked"),
        (
            _external_storage_nested,
            "a dataset stored outside the file at /FullSpectra/Inner/Stored",
        ),
        (_virtual, "a virtual dataset at /Virtual"),
    ],
    ids=["external link", "nested external link", "nested external storage", "vds"],
)
def test_refuses_a_file_that_refers_to_another(tmp_path, other_file, build, kind):
    path = tmp_path / "data.h5"
    with h5py.File(path, "w") as h5_file:
        build(h5_file, *other_file)

    body_ran = False
    with pytest.raises(ExternalReferenceError, match=f"\\({kind}\\)"):
        with open_h5_file(str(path)):
            body_ran = True
    # Refused before the caller could read anything.
    assert not body_ran


def test_refusal_closes_the_file(tmp_path, other_file, monkeypatch):
    path = tmp_path / "data.h5"
    with h5py.File(path, "w") as h5_file:
        _external_link(h5_file, *other_file)
    opened = []
    real_file = h5py.File
    monkeypatch.setattr(
        h5py, "File", lambda *a, **k: opened.append(real_file(*a, **k)) or opened[-1]
    )

    with pytest.raises(ExternalReferenceError):
        with open_h5_file(str(path)):
            pass

    assert opened and not opened[0].id.valid


def test_opens_a_plain_file(tmp_path):
    path = tmp_path / "data.h5"
    with h5py.File(path, "w") as h5_file:
        _plain(h5_file)

    with open_h5_file(str(path)) as h5_file:
        assert h5_file["FullSpectra/TofData"].shape == (3, 4)


def test_opens_a_file_with_a_soft_link_inside_itself(tmp_path):
    path = tmp_path / "data.h5"
    with h5py.File(path, "w") as h5_file:
        spectra = _plain(h5_file)
        spectra["Alias"] = h5py.SoftLink("/FullSpectra/TofData")
        # A dangling soft link names nothing, inside or outside the file.
        h5_file["Dangling"] = h5py.SoftLink("/Nowhere")

    with open_h5_file(str(path)) as h5_file:
        np.testing.assert_array_equal(
            h5_file["FullSpectra/Alias"][()], h5_file["FullSpectra/TofData"][()]
        )
