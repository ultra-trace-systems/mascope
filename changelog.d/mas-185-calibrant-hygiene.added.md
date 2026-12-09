- **A TOF calibration names the calibrant lines it did not get, and reads
  what sits beside each one it did.** The record lists every line of the
  collection the fit had no point for (`quality.missing`): not matched, or
  left out by the brightest-calibrant cap. Each point also reads its nearest
  other peak, in peak widths and intensity, and the 13C line of the peak
  1.003 Th below: how far it sits, in peak widths, and the centroid shift
  it would cause if unresolved, an upper bound where that peak is no line
  of the collection. The calibration dialog lists the
  missing lines and shows the readings as columns; the calibration trend
  says in what share of the files each line was matched; the calibration
  audit reports the readings per calibrant beside its presence. They are
  readings only: nothing is flagged by them, and the fit is unchanged.
