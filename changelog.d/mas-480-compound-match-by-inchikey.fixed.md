- **A pasted compound with another InChIKey is created, not merged into a
  stored one of the same name.** Saving a target collection, or adding
  compounds through the API or the SDK, matched a compound to a stored one by
  CAS number or by name and formula alone. A row the collection dialog showed
  as *Create*, an isomer with its own InChIKey, was saved as the stored
  compound and its structure dropped. The InChIKey now decides when both
  carry one, so isomers under one generic name are kept apart. A compound
  whose CAS number belongs to a stored compound with another InChIKey is
  refused, naming both. A reused compound keeps its structure as it is, also
  when it has none: give it one with *Find structure* in *Edit compound*. The
  save's message counts the compounds created and those reused, and the
  compounds route says `created` or `reused` for each one sent
  (mascope#2606).
