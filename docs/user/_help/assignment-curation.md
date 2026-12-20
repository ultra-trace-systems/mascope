When the engine's winner is not the right answer, you can assign a peak
yourself: **Use** on a close alternative in the peak inspector, or the
**hand button** on a result of **Find other formulas for this peak**, the
composition search. The close
alternatives are the other candidates that fit the peak but lost: a scored
runner-up shows its fit, an entry from the formula search's shortlist its
plausibility until it is measured. A shortlist entry is measured through every
channel the run searched, the secondary channels it opened included, as the
search proposed it. One that names no adduct cannot be used, as
an assignment without its adduct could not be verified; search the peak with
*Find other formulas for this peak* instead and assign the hit, which names its adduct.
Where the peak's formula is a molecule, a radical is no rival to it. It is marked
*radical, no rival*, listed last and not counted among the rivals, even where it is
the assignment a change replaced. You can still use it. Another reading of the same
ion, marked *same ion*, is no rival either: it is listed after the rivals and before the
radicals, and not counted. On a peak read from the batch
ledger no radical is marked: its alternatives are the batch's other identities, listed
in their own order and all counted.

The peak's row is edited in place and marked as assigned by hand, and the
assignment it replaced becomes its first close alternative, or one of the last where
it is a *radical, no rival*. *Use* on it, or *Undo* on the card's note of the change,
undoes the change. An assignment of the run comes back as the run left it: its
formula, ion, tier, level and close alternatives, with no hand mark and no note. Where
you had also assigned the replaced one by hand, that assignment comes back with its own
note, and you can undo it in turn. The server keeps a record of the change and its undo,
which marks nothing. Changes made before this version kept less: a main peak of the run
comes back without its level, and any other assignment comes back as a new hand
assignment. Assign the sample again to get the run's own back. When you assign a
peak, the tier is recalculated from the new formula's own evidence under
the run's thresholds, and the spectrum is asked for the isotopes the formula
predicts, as the run asked its own rows: a missing one holds the assignment at
*candidate* at most (*expected isotope absent*). *Use* on a batch peak asks a pin
the same in each sample, at what that sample's assignment run asked. A sample with no
such run, one only folded into the batch ledger, is asked at what a run of it would
ask, as a reading the batch carries into it is. A peak you assign as one
of a compound's isotopes is not asked, since the isotopes are read from the
compound's main peak. It is stored as that isotope, its ion named with the heavy
isotope (`[81Br]...`). *Use* on a close alternative read at an isotope stores it
the same way. When that alternative does not name its isotope, as in some older
runs, the peak is stored without an ion, and the message says so. Putting back
an isotope peak the run assigned keeps the ion it had, if the peak is linked to
its main peak again. When the run holds the main peak of that formula and
adduct, the peak is linked to it: it folds under that row in **Assignments**,
shows its level, and keeps the tier its own evidence gives it. The message
names the main peak's m/z. When the run holds no such main peak, or more than
one, the isotope peak is a row of its own, its isotope (`M+4`) beside the
formula, counted under its tier above the ledger, and the message says which
case it was. A main peak you assign later takes the run's isotope peaks of its
formula and adduct that you assigned by hand and that belong to no main peak.
A rebuild of the batch ledger reads an isotope peak whose ion names its isotope
as an isotope, not as the compound itself at the isotope's m/z. A peak stored
without an ion names none. If it has no main peak, and no other sample links that
batch peak to one, the batch ledger can still list it under the compound's
formula.

A main peak you assign also claims its isotope peaks: those the spectrum shows
for it on peaks the run left unassigned. Each folds under the main peak as a
run's own isotope peaks do, with its tier and level. If you assign the same
compound again, the isotope peaks it claimed before take its new tier and
level. A peak is claimed only as a run would take it. It is the nearest peak to
the isotope's predicted m/z, within the run's mass window, and its height fits
the isotope's predicted abundance. When a nearer peak is there, the message
names it and what it reads. A peak that another row holds is not taken: another
formula, a reagent, or a peak you or an earlier change left unassigned. Undoing the
change that claimed a peak leaves it as the run did. The message lists the peaks it claimed and the ones it left, with what each reads
now.

When you correct a main peak's formula, the old formula's isotope peaks are
unassigned, and the new formula claims those it predicts, by the same rules.
Formulas that differ in H, N or O often share their 13C and halogen isotope
peaks. The message names such a peak once, as claimed. The old formula's
peaks the new one does not predict stay unassigned, and the message counts
them.

The replaced compound's isotope peaks are unassigned with it and come back with
it, the ones its main peak claimed included, except any assigned by hand
since. *Undo* also takes back a peak the correction handed to the new formula:
it returns as the old formula's isotope peak, as the run had it. That holds
after further corrections of the same main peak too. An isotope peak you
assigned by hand is not unassigned with it: it keeps
its formula, stands on its own, and is linked again when the compound comes
back. The same holds when the batch claims the main peak as a source's ion,
under **Decide known species** or a water ladder: the claim leaves your isotope
peak as you assigned it, its message counts it, and withdrawing the claim
links it again.

The batch's passes respect what you decided. A peak you assigned by hand, and a
peak your change left unassigned, stay as you left them: **Strip isotopologue
rows** does not strip their batch peak, and **Decide known species** or a water
ladder does not claim them. An isotope peak your main peak claimed is different:
you chose the main peak's formula, not that peak's. So it does not stop
**Strip isotopologue rows** from stripping its batch peak in the other samples.
It still moves only with its main peak, and no pass rewrites it on its own.

Assigning a main peak as one of its own compound's isotopes does the same,
since the peak is no longer the main peak. Its other isotope peaks are
unassigned, or stand on their own if you assigned them by hand, and the message
names them by m/z. The run's own verdict on the main peak is cleared too.
*Undo* puts all of it back. Assigning the compound to the peak as its main peak
again brings back the isotope peaks, but not the run's verdict. Assigning the
compound as one of its isotopes never brings them back.

After the click, **Assignments** shows the row it wrote. The run is read again,
and the row can land under another one: an isotope peak folds under its
compound's main peak, and a main peak can gain isotope peaks. So the ledger opens that
family, selects the row and scrolls to it. A family you had open stays open.
A row you assigned by hand carries the hand mark to the right of its tier and
level, here and in the inspector. An isotope peak folded under its main peak
carries it beside its label when a change by hand wrote it. Hover it to see
whether you assigned that peak or your assignment of its main peak claimed it.
The inspector says the same of the peak. The ledger does not change your
filters: when a tier chip, the search, the **to verify** chip, the lens or a
choice under **Show** hides the row, a note under the filter bar names it. The
toast carries the server's whole message, which says what the change did.

A hand assignment lasts until the sample is next assigned, which recomputes the
ledger, so record a verification to keep the judgement. Assigning is not
verifying: nothing is confirmed on your behalf, and a verdict the row carried
stays with the formula it judged.
