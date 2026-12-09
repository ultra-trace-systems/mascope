Matching links a predefined list of target compositions to detected peaks in a
sample, using each target's ionization and its isotopic envelope to establish
high-confidence assignments. Match metrics &mdash; intensity, m/z error and
isotope abundance error &mdash; score every assignment, and you can tune the
matching parameters to refine the fit.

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
