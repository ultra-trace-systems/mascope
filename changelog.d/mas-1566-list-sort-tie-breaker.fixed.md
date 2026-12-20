- **Paged lists list each row once.** The paged list routes of datasets,
  sample batches, sample items, users, instrument configs, ionization
  mechanisms, attribute templates, target compounds, ions, isotopes and
  collections, their associations, and the match compound, ion, isotope,
  sample and collection lists break ties in their sort by the row's id, and
  order by the id when a paged request gives no sort. Paging through rows
  that share a value no longer repeats some and skips others. A request that
  gives neither a sort nor a page keeps its order.
