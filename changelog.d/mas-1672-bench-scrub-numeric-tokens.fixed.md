- **The assignment bench no longer refuses a card over a dataset named by its year.**
  The bench gave the comparison every name its instance holds as names to
  deny whole, whatever they were made of. The app names an acquisition
  dataset by its year, so a card with a reading of 2026 was refused at the
  end of a run of hours, and nothing was written. The comparison now takes
  those names with `--deny-names` and reads them as its own names: a name
  that is a number alone denies nothing, and a name with a word in it is
  still denied whole and word by word. Ids, the samples' file names and the
  names of `--deny` are still denied whole, whatever they are made of.
