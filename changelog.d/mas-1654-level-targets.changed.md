- **The assignment bench's card has targets on the level.** A PR now fails the
  gate when a decoy arm puts more than 1 % of its committed rows at level 4 or
  above on an Orbitrap set, when more than 5 rows of a set state a formula at 4
  or above on another compound's isotope line, when a row at 4 or above sits
  beyond 3 sigma with no isotope line behind it, or when a peak the
  reference states at 4 or above was never searched on an Orbitrap set. A miss
  develop already has fails a PR only when the PR makes it worse. Every other
  reading on the level stays a reading.
