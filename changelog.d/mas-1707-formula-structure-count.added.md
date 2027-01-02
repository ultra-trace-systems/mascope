- **Each committed formula records how many structures it permits.** A
  committed monoisotopic row's `provenance.peak_facts` now carries
  `formula_structures`: how many structures its neutral formula permits by
  enumeration, under the rules of peaky's level 2c (standard valences, a
  connected closed-shell molecule, no O-O bond where a structure without one
  exists). A formula of more than 6 atoms other than H and F, or with more
  than 50 structures, is recorded as not enumerated, with the reason. The
  identification level reads it, for 2c; no tier or formula changes.
