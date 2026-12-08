- **A thin Orbitrap file's envelope pool reads another file only once.**
  When a file of the batch was put in it twice, as a copy or as two
  overlapping windows, the pool of a thin file nearby could read both and
  count that file's lines twice. Now the nearer of the two takes its place
  among the six neighbours and the next file is read for the other
  (#3453).
