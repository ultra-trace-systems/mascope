The **identification level** says what you may state of a peak's formula. It
uses the scale of the field (Schymanski et al. 2014) as peaky, the
reference engine, defines it: a number from 5 (a measured mass) to 1 (a
confirmed structure). At 4 and 5 the letter is a rank; at 2 and 3 it names
the kind of evidence. Mascope derives each letter by peaky's rules from what
the run measured:

- **5b** &mdash; rejected or untestable: the reading's own isotope lines
  contradict it, a batch check refutes it, its chemistry is implausible (a
  formula no molecule has, an oxygen lattice, an oxygen-free cluster on an
  oxygen-bound anion, a carbon-free formula no list names, a mass far off the
  run's calibration, a fluorine ladder its own lines refute), or nothing could
  be enumerated.
- **5a** &mdash; a competitor ion is left: another ion of the run's formula
  space lies inside the calibrated window, mu &plusmn; 3 sigma of the run's
  own mass errors, and no isotope test or series put it out. A ceiling holds a
  row at 5a too: evidence under 0.80 in every sample, a fluorine count no line
  can confirm, and on a TOF a reading off its calibrated window or silicon with
  no siloxane chain.
- **4c** &mdash; the ion's formula only: the ion is established, but which
  molecule and which reagent make it is open, or the channel reads the ion
  only. A compound seen only as its bromide cluster is usually here: the
  molecule with one more HBr, deprotonated, is the same ion. Its **why** says
  which; the SDK's ledger carries it as `ion_only_why`.
- **4b** &mdash; the neutral formula by exclusion: the split into molecule and
  reagent is pinned, with no positive fact.
- **4a** &mdash; the split is pinned and a positive fact supports the formula:
  an isotope line of an element the molecule carries, found in band, the 15N
  label, the batch's 13C carbon count, or two routes of the molecule that
  co-vary. Its **why** names the facts; the SDK's ledger carries their kinds
  as `fact_kind` and `fact_family`: *ion* facts confirm the ion, *split* facts
  which molecule made it.
- **3c** &mdash; a named candidate: the split is pinned and exactly one
  compound is known for the formula across the reference lists, named by a
  list that may name it. A batch peak in a CH2 series of four or more is
  left out: its name stays a candidate. While a list the rule needs is missing
  from the install, no formula is evaluated and no row reads 3c.
- **2c** &mdash; a 4a whose formula permits one structure, shown by
  enumeration (sulfuric acid, nitric acid).

Two words sit beside the levels and are no level: **reagent**, a neutral
made of the reagent's own molecules, and **NA**, not assessed on this
instrument class. A TOF sample alone reads NA; its batch assesses it.

The chip takes a colour per number, apart from the tier's: slate for 5 (a
mass), blue for 4 (a formula), plum from 3 up, always with its text.
Beside it, **why** says what earned the level and **would lift it** what is
missing. **Rivals** lists the competitors in the window, each *open* or put
out by isotopes or a series. An isotope line shows its main peak's level.
The level never changes the tier.

The batch levels each batch peak too, as one reading pooled over its
samples, with the facts only a batch has: its isotope checks, its series, the
13C count of its spectra and the routes that co-vary across them. The batch
ledger's **Level** column shows it. On a sample's row it shows under the
row's own, marked **the batch's**, where the two differ.

Where a verdict you or a colleague recorded states a level, the chip and the
**Level** column show that level instead, and the hover says *claim*; with
none, it says *engine*. A batch-level verdict's level wears the **#** too. A
claim recorded before the letters shows its number alone.

