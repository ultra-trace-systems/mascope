- **Re-flagging stored TOF peaks takes files it refused for a close call.**
  `reflag_tof_weak_peaks` flags a file's peaks on the m/z axis they were
  fitted on, which it finds by how many peaks each axis misses. Where a file
  has two possible axes, it now takes the better one up to 3 % of the peaks
  missed, not 1 %. On production files the right axis often misses a little
  more than 1 %, and on the 96 refused files checked, the better axis gave
  the same flags as a fresh detection. A file with one possible axis keeps
  the 1 % bound. A file refused by an earlier run is read again by the next
  one, without `REFLAG_RETRY=1` (`docs/maintaining.md`).
