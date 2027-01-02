- **Each Orbitrap batch peak records its isotope lines read across the
  batch.** The batch's level step now pools each batch peak's isotope lines
  over every sample it stands in, at a predicted signal-to-noise of 10 and
  over. It judges each line against the batch's own band for that line and
  signal-to-noise, as the reference engine does. It records which lines lie
  in band, the elements they confirm, and the carbon counts its 13C line
  allows. Each sample's run also records whether each committed formula's
  13C line lies in that sample's own band. The identification level reads
  them; no tier or formula moves.
