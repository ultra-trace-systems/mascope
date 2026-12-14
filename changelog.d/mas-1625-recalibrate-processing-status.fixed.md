- **TOF re-calibration updates the processing status of the files it
  calibrates.** A file ingest could not calibrate kept `calibration_failed`
  and *Not m/z calibrated* in the Raw files view after `recalibrate_tof` had
  refit it or given it a transferred calibration, and its instrument's
  notification stayed open. The pass now writes each file's status and
  detail from its new record once its samples are matched: `done`,
  `calibration_failed` or `failed`, as ingest would end its run. The ledger
  keeps the status the file had, and a rollback puts it back.
