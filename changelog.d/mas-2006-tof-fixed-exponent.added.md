- **A TOF instrument can carry the measured exponent of its mass curve.** A
  TOF file's m/z axis is fitted with a square root, which on some instruments
  reads tens of ppm off well above the calibrants, alike in every file. Once
  an operator has set the exponent measured on such an instrument
  (`set_tof_mass_curve`), every calibration of its files holds it and fits
  the other two terms. The files calibrated before are due for
  `recalibrate_tof`. The badge of a calibrated sample and its record name the
  value the file was calibrated with. An instrument without one is calibrated
  as before.
