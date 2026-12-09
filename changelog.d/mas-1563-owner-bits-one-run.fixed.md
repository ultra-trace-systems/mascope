- **The uid 1000 ownership fix converges in one run on a path another uid
  owns with closed owner bits.** `mascope init`, `mascope prod up` and
  `mascope prod doctor` named only a `chown` for a path another uid owns,
  so a directory at `555` or a secret at `0200` was handed to uid 1000 and
  still refused the write or the read, and the next run named the `chmod`.
  The one fix command now names both for such a path, the `chown` first,
  and the warning and the doctor's row say its own bits are closed too.
