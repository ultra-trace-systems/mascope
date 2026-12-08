- **`GET /api/params` no longer answers `cheminfo_config.BASE_URL` and
  `cheminfo_config.REQUEST_TIMEOUT`.** Neither had any effect: the composition
  search runs in Mascope and asks no outside service. A client that read them
  gets nothing.
