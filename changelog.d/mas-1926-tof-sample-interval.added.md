- **A report of the sample interval the stored TOF files record.**
  `mascope prod db script run report_tof_sample_intervals` counts, per TOF
  instrument, the files at each interval, the files that record none, and the
  files that record null. A TOF peak area is scaled by this interval. It
  writes nothing, and names instruments by letter only.
