- **A pin of the assignment bench's reference installs the release's locked
  dependencies.** `tooling/assignment_bench/bench.py reference --pin vX.Y.Z`
  installs peaky with the tag's own `uv.lock` as constraints, so
  `mascope-tools` and `mascope-sdk` are the versions the release was cut with,
  not the newest in peaky's ranges, and `--reinstall` reproduces the same
  environment. A tag without a `uv.lock` is refused. An install made before
  this change is installed again, locked, and every set is published again
  (#3158).
