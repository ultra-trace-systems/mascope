- **A TOF file's calibration keeps the square-root model, so files recorded
  minutes apart share one axis again.** The TOF calibration chose the
  three-parameter model file by file, where it predicted the calibrants
  better by more than 0.5 ppm. On most negative-ion TOFs the calibrants end
  at 188 to 240 Th, and that choice decided the axis far above them: on one
  instrument, files minutes apart sat 25 to 76 ppm apart at 300 to 500 Th.
  Every TOF fit now keeps the square-root model. The record still lists both
  models' held-out errors, and no longer has `min_gain_ppm`. The calibration
  node is version 4, so a TOF re-calibration fits again every file an
  earlier version fitted; until then a stored three-parameter fit applies and
  lends to a transfer as before. The cost is a few ppm at the low end: on
  one TOF, 41 to 58 Th reads about -8 ppm instead of -4 ppm.
