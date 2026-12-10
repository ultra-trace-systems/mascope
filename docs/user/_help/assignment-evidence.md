Four tiles measure how well the formula explains the peak, each a value with a
caption in words:

- **mass error** &mdash; measured minus predicted m/z, in ppm, and under it how
  many widths of the run's measurement model it sits from the model's centre:
  the centre and width the fit was read at too.
- **isotope peaks found** &mdash; the peaks found of the isotopes the run asked
  for, with how far their abundances are from the prediction. An isotope whose
  peak this reading does not hold is not counted as found: the caption says
  whether another reading holds the peak or it is unassigned. The count is
  the run's: where a person assigned the peak of an isotope the run asked for
  and did not find, the isotope still counts as not found, and the caption
  names the peak apart (*1 assigned by hand*). A row with
  no record of which isotopes a run asked for shows the number found alone:
  nothing says which others were expected, so there is no total.
- **confidence** &mdash; the formula's share of the evidence among all
  candidates for the peak. A near-equal runner-up is written out as a *tie*
  rather than resolved by decree.
- **batch** &mdash; the samples the peak's batch peak is in, and how many of the
  batch's readings the card lists for it.

The **fit** (how well the peak and its isotope peaks match the prediction: a
pure measurement) and the **plausibility** (whether the formula is chemically
sensible) are in the Why box above, as the product line: fit &times;
plausibility is the **evidence**, the number the tier is read off and the one
the candidates for the peak competed on.
