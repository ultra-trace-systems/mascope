- **A span or rule label on a log x axis is placed where the axis draws it.**
  The label placement estimated a mark's place linearly in its x, so on a
  log x axis a label near the right edge was not turned and matplotlib cut
  it, and labels took lines by the wrong distances. The estimate now follows
  a log axis, its range and its widening included. A mark at 0 or below,
  which a log axis cannot draw, keeps the first line and its left side.
