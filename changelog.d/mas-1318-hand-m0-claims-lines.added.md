- **A main peak assigned by hand claims its isotope peaks.** When you assign a
  peak as a compound's main peak, the isotope peaks the spectrum shows for it,
  where the run left them unassigned, are assigned to the compound too. They
  fold under the main peak in **Assignments**, with its tier and level.
  Assigning the compound again moves them to its new tier. A peak is claimed
  only as a run's match would take it: the nearest peak to the isotope's
  predicted m/z, with a mass error and a height that fit. The inspector says
  such a peak was claimed, not assigned by hand. A peak that another row holds,
  or that you or an earlier change left unassigned, is left as it is. The
  message lists the peaks claimed and the ones left, with what each reads now.
  Replacing the main peak's compound unassigns the peaks it claimed, and the
  undo puts them back. **Use** and **Assign** both do this. The message and
  its help page say *isotope* or *peak*, not *line*.
