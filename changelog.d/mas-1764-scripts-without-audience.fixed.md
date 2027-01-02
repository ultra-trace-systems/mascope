- **Maintenance scripts that remove matches no longer fill error monitoring.**
  `reflag_tof_weak_peaks`, `reflag_orbitrap_weak_peaks`,
  `rebuild_stale_peak_stores`, `redetect_tof_borrowed_peaks` and
  `reconvert_raw_files` logged one warning per sample about a notification
  nobody could receive, and error reporting sent each to GlitchTip (#4263).
