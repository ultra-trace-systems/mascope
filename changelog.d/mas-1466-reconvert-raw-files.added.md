- **Stored raw Orbitrap files can be converted again in place, keeping their
  samples.** Only a file's conversion reads its scan events, so a file an
  earlier reader misread kept its wrong polarity, range and scan streams, and
  one whose MS1 scans store centroids alone stayed a blank. The only repair
  was to delete the file and upload it again, which lost its uploader and its
  samples. `reconvert_raw_files` converts it again from the raw file the
  server keeps. It takes the files by id, or with `BLANK_CENTROID=1` every
  blank whose MS1 scans store centroids. The file keeps its id, its uploader
  and every sample. The samples' matches are removed, and their batches are
  set to rematch. A sample that reads a polarity or a scan stream the file no
  longer has is kept and named in the report. A file that fails before its
  new peaks are stored is put back as it was. `DRY_RUN=1` shows what would
  change and writes nothing (`docs/maintaining.md`, *Raw files an earlier
  reader misread*).
