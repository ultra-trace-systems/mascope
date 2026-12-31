- **A TOF file is calibrated at its own m/z error tolerance only.** The
  automatic calibration retried a TOF file with too few calibrants at twice
  the tolerance, up to 960 ppm, and at 120 ppm a peak that was no
  calibrant's could pass as the missing third one. The fit was applied,
  below the quality bar but still verified under the default `warn` gate.
  Since the calibrant search covers a drifted axis by itself, a retry could
  only do that. Now such a file ends with *Not enough calibration peaks* and
  keeps the axis it has, at ingest and in the `recalibrate_tof` script and
  its dry run alike. Orbitrap files are retried as before. A fit made at the
  first attempt is unchanged, and so is the node version, so re-calibrated
  files stay on target.
