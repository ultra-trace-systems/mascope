- **TOF ambient files take their peak width from a neighbouring file.** A TOF
  file in an ambient or zero-air mode rarely holds enough clean peaks to fit
  its own peak width and shape: it was stored as a blank, or given a width
  narrower than any ion's and a peak list of noise. Such a file now takes the
  instrument function of the nearest file of its instrument and polarity
  within 30 minutes whose mode has a calibration collection, where its own fit
  fails or its width is more than 1.3 times off that file's at 60, 200 or
  400 Th. With such a neighbour, a file is a blank only when no peak is
  detected, so a zero-air file lists a few peaks instead of none. The file's
  instrument function record names the file it was taken from. Files of modes
  with calibrants keep their own, and Orbitrap files are not touched.
