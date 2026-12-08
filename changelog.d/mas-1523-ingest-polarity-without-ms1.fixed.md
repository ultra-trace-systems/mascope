- **A file with MS1 scans of one polarity only no longer fails its import.**
  When such a file is bound to a mode of each polarity, the sample of the
  polarity with no MS1 scans is held back from calibration, matching and
  peak assignment, as a blank is. The file is calibrated and matched through
  its other sample and ends `done`, where the import used to stop on that
  sample and leave the other polarity unmatched, or calibrate the file
  through the sample with nothing to fit.
