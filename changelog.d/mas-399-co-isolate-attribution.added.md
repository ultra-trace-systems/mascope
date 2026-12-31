- **The MS2 core says which window ion made each fragment.** In a stepped
  collision-energy acquisition, `mascope_tools.composition.ms2` now decides
  which window ion each fragment came from: `attribute_window` takes a
  window's readings across its energies. A fragment only one window ion can
  make by composition is that ion's. One that several can make goes to the
  intact test on precursor fractions, then a mass-balance guard, else it is
  split by the ions' survivors at the lowest energy, their MS1 window
  shares, or where each was first seen. Each fragment records where its
  weights came from, and a named ion the sample lacks weighs nothing. The
  branching of each ion into its fragments is reported per energy. These
  are peaky's rules, and on peaky's public fixtures every call and weight
  is peaky's. Nothing in the app reads them yet: the breakdown route will.
