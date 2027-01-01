- **The SDK computes missing peak timeseries up to 500 per request.**
  A new route, `POST /api/samples/{sample_item_id}/peaks/timeseries/compute`,
  takes up to 500 peak ids. The server computes the missing series of all of
  them in one pass over the sample's data file, and answers with counts.
  `samples.compute_peak_timeseries` now sends the missing peaks in chunks of
  500, and keeps the old one-peak-per-request loop for servers without the
  route. On a demo sample, 242 peaks took 0.34 s in one request, against
  70 s in 242 requests before. A whole demo sample with 498 peaks missing took
  0.54 s. On recorded Orbitrap files of up to 160 scans, one pass took
  0.4-0.75 s for up to 2,100 peaks, where the old route took about 0.4 s for
  each peak.
