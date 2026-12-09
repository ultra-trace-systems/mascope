- **TOF re-calibration transfers a calibration to the files of modes without
  calibrants.** `recalibrate_tof` gives an instrument's ambient and zero mode
  files a calibration transferred from their neighbours, once the refit of
  its reagent modes is done, from neighbours that are on target. The dry
  run counts what the step would do, a rollback undoes a transfer as it
  does a refit, and a second run does nothing.
