- **`mascope env sync` keeps an SSH identity file on a path with a space
  whole.** The ssh command that rsync runs quotes each of its words for
  rsync's own splitter, so an identity file on a path with a space or a
  quote reaches ssh as one argument instead of failing the sync or asking
  for a password.
