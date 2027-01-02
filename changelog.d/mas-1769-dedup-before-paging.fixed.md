- **Paging the match compound and match ion lists with `deduplicate` gives the
  right total and no repeated rows.** With `show_target_collection` and
  `deduplicate` both on, `results` was the size of one page and a compound or
  ion in two target collections could be on two pages. `results` is now the
  deduplicated total, each match is on one page, and `sort` orders the
  deduplicated list. An ion in several collections is now always shown with
  the first by type (targets, then diagnostics, then calibrants), as the
  option describes.
