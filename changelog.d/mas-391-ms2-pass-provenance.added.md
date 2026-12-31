- **An assignment run records what a sample's MS2 spectra say of each formula.**
  On a sample whose file holds fragmentation spectra, a run reads each
  isolation window over the ions its ledger and its batch name: the assigned
  and candidate rows in the window, the rivals the run could not separate
  from them, and the batch's target ions. Each row in a window records its
  products, the diagnostic ones no other ion explains, and its named losses,
  per energy, and the same for its rivals (`provenance.ms2_support`). The run
  records the groups read and why others were not. Nothing moves a tier, a
  tie or a level, and a run on a sample with no MS2 is unchanged.
