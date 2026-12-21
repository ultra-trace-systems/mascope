- **The isotope pattern names the isotopes a run did not ask for.** The
  inspector card's **Isotope pattern** section now lists each isotope of a
  row's predicted pattern that the run did not look for, reading *not asked*,
  with its predicted share and expected signal-to-noise on hover, and draws it
  dashed in the plot. Isotopes under 0.1 % of M0 are counted, not listed. The
  section's summary names the tallest of them, and a line under the list says
  what share of the whole predicted pattern the found peaks carry: for a
  bromide with only M0 found, about half. The run records these isotopes from
  0.1 % of M0 up, how many lie under it, and the pattern's total on each
  monoisotopic row (`provenance.predicted_envelope.not_asked`,
  `not_asked_left_out` and `pattern_share_total`); no tier or level moves. A
  run made before shows the card as it did.
