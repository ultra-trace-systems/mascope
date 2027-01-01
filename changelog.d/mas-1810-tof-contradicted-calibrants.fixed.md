- **A TOF calibration no longer takes faint peaks for Br2- and Br3- over the
  bright bromide lines.** The calibrant search counted every ion an axis
  held alike, so faint chance peaks in the Br2- and Br3- windows could
  agree with Br- on a wrong axis and outnumber Br- and BrH2O- on the right
  one, moving the axis by hundreds of ppm above 300 Th. The search now
  checks each candidate against its ion's other lines: a peak whose partner
  line should show at the same offset, and does not, counts only after the
  ions no line contradicts. Such a peak can still be fitted on the axis that
  wins, so good files keep their calibrants, and a set of single-line ions,
  such as a nitrate one, is searched as before. TOF files fitted since get
  node version 4, which puts earlier TOF fits off target for the TOF
  re-calibration.
