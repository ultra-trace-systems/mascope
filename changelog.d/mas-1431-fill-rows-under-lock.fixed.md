- **A timeseries fill no longer lands on another peak's row after a new
  peak detection.** A fill of a file's peak store found its rows before it
  took the store's write lock, so a detection of the file's peaks that
  replaced the store in between left the fill writing the old store's row
  numbers into the new one. It now finds its rows under the lock: it either
  finishes before the detection replaces the store, or reads the new store
  and is refused where that store no longer holds its m/z. (#2289)
