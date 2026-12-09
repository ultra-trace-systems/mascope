- **A TOF fit flagged only for extrapolating now lends its calibration to a file in a mode without
  calibrants.** Before, a calibration transfer took its sources only from fits that cleared the
  whole quality bar, and the coverage check flags most negative-mode fits, so most ambient and zero
  files would have found no source. Any other quality issue still keeps a fit from lending. Where
  a source extrapolates, the transferred record carries an `extrapolated` issue that names the
  source and the m/z span it was calibrated on, and the badge's tooltip, the calibration dialog
  and the file's processing detail say that this file's axis outside that span is not checked. A
  transfer from sources that cleared the bar reads as before. (#3512)
