- **The assignment bench accepts one pre-release of the reference, by name.**
  `bench.py reference --pin` takes `v0.11.0b1`, the state peaky was handed
  over at, beside the release tags `vX.Y.Z`. Any other pre-release, and any
  branch, is still refused (`tooling/assignment_bench/README.md`).
