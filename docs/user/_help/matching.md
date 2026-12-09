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

The colour says how confident the match is and nothing more, on every list.
A *Screening* collection lists compounds that should not be present at all:
its match at the possible threshold or above also carries a red **alarm**
mark, a siren, and a sample without one is clear of that list. A *Targets*
collection's match is a finding and never alarms, and neither do diagnostic
and calibrant collections.

In the **Batch** chart, an ion's square is filled where it is a probable match
in at least one sample, and open otherwise.
