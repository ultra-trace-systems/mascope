- **A TOF calibration keeps a strong calibrant that the peak list holds as
  several peaks.** A line that is wider than the file's peak shape is stored as
  two or more overlapping peaks, and the calibration dropped them all. On one
  TOF in bromide mode that was Br3-, the heaviest calibrant, in nearly every
  file, and the axis ran off above 162 Th. The calibration now reads such peaks
  as one line at their centre, where the ion's isotope lines show that they are
  one. Two ions side by side are still dropped, and the peak list is unchanged.
  Stored calibrations change when the files are calibrated again
  (`recalibrate_tof`).
