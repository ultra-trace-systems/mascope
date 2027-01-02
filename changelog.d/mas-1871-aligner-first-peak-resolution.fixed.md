- **Aligning a batch's spectra no longer mistakes an m/z for the resolution
  of each spectrum's lowest peak.** `MassAligner` gave that peak a matching
  window hundreds of times too wide, so peaks that do not belong together
  could become an alignment point, and it stopped with `IndexError` on a
  spectrum with only one or two peaks. The lowest peak now gets its window
  from its own resolution, as the others do.
