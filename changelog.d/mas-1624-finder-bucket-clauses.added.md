- **Every finder facet bucket now has a filter clause that selects it.**
  The sample filter's `mz_range` takes two more forms:
  `{"rounded": [low, high]}` compares a sample's m/z ends as the m/z facet
  rounds them, to the nearest 10, and `{"none": true}` finds the samples
  with no m/z range. `chemistry` and `polarity` accept a `null` in their
  list for the samples with none. A bucket sent back as its clause finds
  exactly the samples it counted. The filter stays version 1.
