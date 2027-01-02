- **The assignment bench reads truth sets on a card of their own.** A set the
  manifest marks as a truth set stays off the default card and sits in a batch
  of its own, which `bench.py init` makes. `bench.py run <ref> --sets truth`
  runs each sample's engine once and one pass of the batch stages, then scores
  the batch ledger, the reference's batch and the reference's archived run with
  the set's pinned scorer: precision and recall at level 4 or above, the tier
  figures beside them, units above truth and the truth lines with a peak on the
  bench. A weekly user unit reads them on develop
  (`tooling/assignment_bench/README.md`, "Truth sets").
