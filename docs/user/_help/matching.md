Matching looks for the compounds of your target collections in a sample. It
pairs each target ion's predicted isotope lines with detected peaks and scores
each pair by its m/z error and its isotope abundance error. The **Match** tab
shows one ion: a table of its isotope lines, and the peaks matched to them in
the spectrum and over time. Open **Match parameters** to change the tolerances
a match is judged by.

Each match carries its score on a chip, coloured by its category. The
thresholds are the match parameters' defaults; an ion's own parameters, set in
the **Match** tab, can move them.

- **green** &mdash; a *probable* match: score at or above 80 %.
- **amber** &mdash; a *possible* match: score from 70 % up to 80 %.
- **grey** &mdash; below: score under 70 %.

A chip in **bold** is a match of a *Targets* collection; the chips of
diagnostic and calibrant collections are drawn plain.

In the **Batch** chart, an ion's square is filled where it is a probable match
in at least one sample, and open otherwise.
