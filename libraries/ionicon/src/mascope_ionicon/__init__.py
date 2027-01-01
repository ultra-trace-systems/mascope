"""
Reading Ionicon PTR-TOF data: the HDF5 files Ionicon's acquisition software
IoniTOF writes.

The layouts are documented in ``docs/dev/ptr_tof_support.md``, section 2. The
reader is written on h5py from that record alone: nothing is taken from
Ionicon's PyTRMS (GPL-2.0) or from any other reader of these files.
"""
