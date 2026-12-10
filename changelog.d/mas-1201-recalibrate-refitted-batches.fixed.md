- **Recalibrating a batch also clears another batch it re-fitted every file
  of.** A batch waiting on a recalibration kept waiting after another
  batch's **Recalibrate** had fitted all of its files again, so a second
  **Recalibrate** re-fitted the same files for nothing. Such a batch is now
  flagged for a rematch instead, whether the recalibration finishes or ends
  with some files failed, when each of its samples is in the ionization
  mode its file was fitted in and neither that mode nor its calibration
  collection changed while the recalibration ran. A batch with a file the
  recalibration did not fit keeps waiting, as before.
