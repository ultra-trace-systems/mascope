- **A script detects stored TOF ambient files again with a neighbour's peak
  width.** Files stored before TOF files could borrow their peak width and
  shape keep a blank or a peak list fitted on noise, which neither the
  re-calibration nor a re-processing repairs. `redetect_tof_borrowed_peaks`
  makes for each file of the instrument and modes named the choice ingest
  makes now, and detects again a blank with a neighbour or a file whose own
  width is more than 1.3 times off: the neighbour's function and its record,
  new peaks, the TIC read again, the matches removed and the batches set to
  rematch. It has a dry run with a time estimate, a limit, and gives way to
  live ingest. Run it before `recalibrate_tof` on an instrument with ambient
  files (`docs/maintaining.md`).
