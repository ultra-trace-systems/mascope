- **A pin made while a pass judges its sample keeps its own tier.** A pass of the
  batch stages judges a sample, then writes the tiers seconds later. A batch peak
  pinned with *Use* in between could take the tier judged for the reading the pin
  replaced, and its consensus was recomputed from it. The pass now writes a tier,
  like a level, only onto members that still read what it judged and that it still
  judges (#3742).
