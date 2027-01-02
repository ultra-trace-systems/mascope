- **The charts offer *sum* on TOF data only.** The *average* and *sum* switch
  in the settings of the sample, batch and match charts multiplies each value
  by the sample's length in seconds. That gives ions on a TOF, and a number
  with no physical meaning (counts·s) on an Orbitrap. The charts of Orbitrap
  samples, and of a batch that holds both instruments, now show averages and
  have no switch. In a sample row's `intensity_units`, `spectrum_sum` and
  `intensity_sum` are null for an Orbitrap sample.
