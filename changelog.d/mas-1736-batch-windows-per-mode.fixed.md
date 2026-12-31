- **A batch of both polarities records each polarity's calibrated window.**
  The batch's level stage stated one set of calibrated windows over every
  sample, so a negative batch peak was read in a window the positive files
  also moved, and a sample short of its own window could borrow the other
  polarity's. Each ionization mode now gets windows of its own samples
  alone, and the pass's step names each mode's run window. Nothing reads
  them yet: no tier, level or formula moves.
