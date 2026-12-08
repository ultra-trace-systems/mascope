- **A bench card on a PR says when develop's baseline is not at the PR's
  merge base.** The comment adds one sentence under its "Since develop's
  baseline" line: how many develop commits lie between the baseline and the
  merge base, and on which side, since what develop changed in them reads
  on the card as the PR's. `diff.json` records it as `baseline.merge_base`.
  The gate's verdict is unchanged (#3362).
