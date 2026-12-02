- **A rematch skips a sample whose polarity has no MS1 scan in its file.**
  A raw file whose MS1 scans are all of one polarity, and whose
  fragmentation scans include the other, makes a sample of each polarity.
  Matching the other polarity's sample failed its batch with "No scans
  found matching the specified filters". It is now skipped with the reason,
  as a blank is, read from the scan census the file was converted with; a
  file converted without one is matched as before.
