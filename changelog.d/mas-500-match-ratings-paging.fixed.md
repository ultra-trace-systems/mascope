- **Paged match ratings list each rating once.** `GET /api/match_ratings`
  breaks ties in its sort by the rating's id, and orders by the id when no
  sort is given, so paging through ratings that share a value no longer
  repeats some and skips others. The total is counted before sorting.
