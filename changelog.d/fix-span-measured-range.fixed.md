- **An isotope line past a sample's last listed peak is asked, not skipped,
  where the sample measured that far.** Peak assignment called a predicted
  isotope line *not tested* when it fell beyond the first or last peak of the
  sample's peak list, which the run took as the ends of the spectrum. That
  list leaves out the peaks detection flags weak or satellite, so on a TOF
  file with a raised baseline it could end hundreds of m/z before the
  spectrum did, and the lines of its last peaks went untested: their rows
  kept a tier and a level they had not earned. The run now reads a line up to
  the m/z range the sample measured - the scan range of the stream it reads,
  a stitched sample's segments together, or else its file's range, which on
  a TOF is the whole mass axis - widened to any peak beyond it, and only a
  sample that records no range is read to its first and last listed peak.
  The run's record of what it read its lines with says which of the two
  (`mz_range`). Tiering rule set 19.
