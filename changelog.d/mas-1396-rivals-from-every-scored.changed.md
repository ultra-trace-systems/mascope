- **A peak's rivals are every formula the search scored for it.** A row's
  rival set held only the formulas the search's own ranking could not
  separate from the reading, at the first measurement model. A formula it
  ranked further behind was never a rival, even where it tied the reading at
  the model the run's caps read. Every formula the search scored beside a
  reading is now measured at that model, and those that tie there count as
  *rivals left standing*, so more crowded peaks are held at *candidate*. A
  reading's confidence is its share among all of them, so it reads lower
  where there are many. Batch decisions measured on a sample weigh the same
  rivals. Tiering rules version 20.
- **A formula whose line fails its match limits is no rival.** A formula the
  search had named as a rival counted even where its own line on the peak was
  turned away, such as a two-bromine ion on a peak whose pattern shows one.
  It now counts only where that line passed, the rule every other reading
  already followed.
- **The identification level no longer calls measured rivals untested.** A
  rival set names ten rivals. It now also says how many more it measured
  (`rivals_unlisted`) and how many of those fit within the tie margin of the
  reading (`rivals_unlisted_tied`). The level counts the tied ones as open
  and the others as out by mass. A set no longer keeps a separate `fit_tied`
  list: those formulas are rivals like the others. Level rules version 7.
