- **A night on which the assignment bench made no card shows as a failed unit.**
  An error `bench.py` did not expect ended it with exit 1, the code of a card
  that failed its gate, which `bench-baseline.service` counts as a success. It
  now exits 2, with its traceback. The unit also exits 2 when the fetch, the
  checkout or the `uv sync` before the run fails; install it again to get this
  (`docs/dev/assignment_bench.md`, "Operations").
