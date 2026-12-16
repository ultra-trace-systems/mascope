- **A peak without a formula records why it has none.** Every unassigned row of
  a run keeps one reason from a closed list under `provenance.unexplained`: the
  search was off, the peak was under the height limit or past the peak limit,
  no formula of the opened elements lies in the mass window, every candidate
  was refused, a later step took its reading away (and which), or a person's
  edit cleared it. A peak from a signal-to-noise of 5 whose every candidate was
  refused also keeps the three closest of them, each with its mass error, its
  score and the test that refused it; they are never a reading. The run's
  config counts the rows per reason under `unexplained`. No view shows the
  record yet (MAS-1656).
