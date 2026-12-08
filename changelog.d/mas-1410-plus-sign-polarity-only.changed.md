- **A space in a name filter is a space again.** The `filename` filter of
  `GET /api/sample/files`, `/api/sample/files/recent`, `/api/samples` and
  `/api/instrument_configs`, the latter's `method_file` filter and the
  `ionization_mechanism` filter of `GET /api/ionization_mechanisms` no
  longer rewrite every space to `+`, so a name that holds a space can be
  found by it. A hand-written query string that leaves a plus in these
  fields bare now matches nothing, and the route answers an empty list:
  send the plus as `%2B`. The app and the SDK always do. A bare `+` in
  `polarity` and `ionization_mechanism_polarity` is still read as the
  plus sign (#1076).
