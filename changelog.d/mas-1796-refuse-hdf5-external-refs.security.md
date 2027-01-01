- **TOF files that use HDF5 features referencing other files are refused.**
  The converter and the calibration routes no longer read such a file. It
  fails with a message that names what was found, and it lands in
  `failed_files` like any file that could not be read.
