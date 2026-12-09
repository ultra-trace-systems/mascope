- **A TOF calibration no longer loses its calibrants to Min. match score.**
  The match score is built from a line's error on the acquisition axis, which
  the TOF search looks past by up to 500 ppm, so any floor above 0 dropped the
  very lines a drifted file's search found. A TOF fit now ignores the minimum
  match score. The calibration dialog shows a TOF sample neither **Min. match
  score** nor **Refine window**, which did nothing on a TOF, and shows the
  search window and the residual tolerance read-only instead.
