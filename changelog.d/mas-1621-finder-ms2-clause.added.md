- **The sample finder filters on MS2.** The filter of
  `POST /api/samples/search` and `POST /api/samples/facets` takes an `ms2`
  clause: `{"has": true}` or `{"has": false}` finds the samples with an MS2
  group or with none, and `{"precursor": {"mz": 137.096, "tolerance": 0.005}}`
  those that fragmented a precursor within the tolerance, optionally of one
  `activation_kind` and in an `nce` range. The tolerance is required. The
  facets gain `ms2`, the samples with an MS2 group and those without.
