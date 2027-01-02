- **Deleting a target compound or a target collection no longer scans whole
  tables.** The database had no index on the compound a target ion belongs
  to, nor on the collection side of a collection's compounds, so a deletion,
  and a query that starts from either, read every row. A migration adds both
  indexes in the normal upgrade.
