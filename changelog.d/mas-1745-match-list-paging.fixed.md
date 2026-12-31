- **The match compound, ion and isotope lists refuse half a page request.**
  A `limit` without a `page` on `GET /api/match/compounds`, `/api/match/ions`
  or `/api/match/isotopes` answered a server error; a `page` without a
  `limit` was ignored. Either now answers 400, as every other paged list does.
