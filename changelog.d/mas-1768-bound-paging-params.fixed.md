- **A paged list answers 422, not 500, to a negative `page` or `limit`.** The
  REST lists passed such a value on to the database, which refused it. A
  `limit` of 0, which answered an empty list, is now refused with 422 too, as
  the newer lists already did.
