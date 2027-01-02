- **A failed conversion or rebuild of a stored file is put back before its
  peaks can be detected again.** When `reconvert_raw_files` fails on a file,
  a waiting **Detect peaks** or m/z calibration now starts only once the file
  is put back. Before, old matches could come back beside new peaks, and a
  file property that one of them or a weak-peak reflag wrote meanwhile could
  be lost. `rebuild_stale_peak_stores` now puts a file back the same way when
  its rebuild fails, where it used to leave the file's matches removed.
- **The MS2 store backfill leaves a file that is being converted.**
  `backfill_ms2_store` now takes each file's processing claim while it writes
  its store. A file that is being converted, processed or rebuilt is left and
  named, and the next run writes it (#4161).
