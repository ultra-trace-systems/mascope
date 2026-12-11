- **The calibration trend's CSV export lists the lines a fit did not get.**
  **Export CSV** now writes a row for each calibrant line a file's TOF fit
  did not get, after that file's points, and eight columns after `retained`:
  `missing`, `capped`, and each point's readings of what sits beside its
  peak (the nearest peak's distance and intensity ratio, the 13C line
  below's distance, ratio, centroid shift and whether that shift is an upper
  bound). The first 21 columns are unchanged. A script that counted a file's
  rows as its points now keeps the rows where `missing` is not true.
