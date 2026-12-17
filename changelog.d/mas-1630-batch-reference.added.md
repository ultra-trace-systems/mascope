- **The assignment bench runs the reference as its owner runs it.**
  `bench.py reference --pin vX.Y.Z --settings FILE` runs peaky's batch on
  each batch of a set with the switches, level options and name universe a private
  settings file names, and publishes the merged rows per sample with their
  levels. The settings file's digest and the universe's version and lock are
  part of the reference's key and named on the card. Without `--settings`
  the reference runs per sample as before (`tooling/assignment_bench/README.md`).
