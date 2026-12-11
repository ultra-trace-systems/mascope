- **A new env's first start leaves the filestore writable.** `mascope env
  create` made only the env's directory, so the first `mascope prod up` left
  Docker to create the filestore owned by root, where the backend cannot
  write: the deployment id was not recorded and every upload failed.
  `mascope env create` now makes the env's `filestore` and `logs`, locally
  and on a remote, and `mascope prod up` makes the env's own ones when they
  are missing before the stack starts. A filestore configured as a path of
  its own is never made, as it may be a volume not mounted yet: `prod up` and
  `prod doctor` name it as missing, with a fix line that makes it and gives
  it to uid 1000 (#3953).
