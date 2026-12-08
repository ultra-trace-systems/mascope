- **The Thermo reader leaves out a centroid without a width, as OpenTFRaw
  does.** A stored centroid label can carry an infinite resolution beside a
  finite S:N. OpenTFRaw left it out of the per-scan and averaged centroids;
  the Thermo library backend kept it, in the averaged centroids with
  intensity 0. Both backends now keep a label only where its resolution
  and S:N are finite.
