"""Why a committed row holds the tier it holds.

The evidence bands (``engine.tier_for_evidence``) bucket a row on one number:
its fit times the chemical plausibility of the formula. That number is the floor
and stays the floor - nothing here promotes anything. What it cannot say is
whether the peak had competitors the fit could not separate, whether the neutral
is a molecule at all, or whether anything but this one reading ever saw it. This
pass asks those questions of every committed row, records the answer as
``provenance.tier_reasons``, and caps at ``candidate`` the rows whose answer is
that the top tier was not earned.

Every rule is a DEMOTE. A row's tier after this pass is never above what the
bands gave it, so the pass cannot rescue a bad commit and cannot be tuned into
promoting one. And every committed row leaves with at least one reason, whether
it was capped or not: a row that keeps its tier says what it kept it on, which
is the difference between a ledger a reader can audit and one they have to take
on trust.

A row under the top band names its band first (``evidence_band``, from the run's
``tier_bands``). The band is not a rule of this pass - it is the floor the rules
lower from, so it never ``caps`` - and it is named because nothing else says why
such a row stands where it does: without it, a row its evidence holds below
assignability lists only what it stands on, a second channel or no close rival,
and reads as a row with nothing against it.

The rules, and what each is worth on the 43-sample assignment gate
-----------------------------------------------------------------

``odd_electron`` - the committed neutral breaks the nitrogen rule, so it names a
radical rather than a molecule. Measured on the gate, this is the sharpest rule
the engine has and it needs no condition at all: of 1,794 assigned-tier rows
whose neutral is odd-electron, across all eight sets, the reference engine
confirms **none**. It is symmetric - the reference commits 629 such rows of its
own - and wherever both engines commit an M0 on one peak, a radical on either
side never matches: not on the 954 peaks where this engine's commit is
odd-electron, not on the 462 where the reference's is, not on the 151 where both
are. Decision 9 already prefers the closed-shell reading when two
readings make one ion; this says the same thing about a reading with no rival:
a radical is a tie-break, and a tie-break is not evidence.

Which rows a formula-shape cap asks is one rule (``formula_shape.exempt``,
MAS-979): a cap on the compound's composition spares a row a reference list
names, a cap on the ion asks every row, and a row only the target library names
is spared nothing; it still shows its match, capped like any other.

``oxygen_free_cluster`` - the row reads the peak as nitrate clustered with a
neutral that carries no oxygen, which the nitrate has nothing to hold on to
(:func:`oxygen_free_cluster_reason`). On the gate it names 134 rows, all on the
three nitrate sets, and takes the top tier from 10 of them, all on the TOF
nitrate set: the reference engine commits the same formula on one of the ten
and nothing on the other nine. Carbonate clusters are not asked, on the same
measurement.

``polyhalide_cluster`` - the row reads the peak as a halide attached to a
neutral made of halogens only, a polyhalide anion (IBr through bromide is
IBr2-) that a halide source makes from the air's halogens and from its own
(:func:`polyhalide_cluster_reason`). On the gate it names 10 rows, all from the
reactive iodine list on the three bromide sets - IBr on eight peaks and ICl on
two - and takes the top tier from six of them, none a row either reference
engine confirms. Neither reads IBr on any of the eight: the frozen one reads all
eight as the bromide source's own cluster and the refreshed one six, both by a
mass-defect rule rather than an identification. Both commit ICl on one of the
two ICl peaks, where the row already stood at candidate.

``candidate_density`` - the run could not separate this peak's winner from other
formulas, and nothing outside the peak corroborates it. The density is read off
the row's rival set (``rival_set.measure_rival_sets``): every other ion the run
measured on the peak, at the model the caps read, counted by ``arbitration``'s
tie rule. Not off the row's stored ``alternatives``, which hold at most
``max_alternatives`` of the competitors, so counting those counts the cap. A
list hit's set holds the known set's formulas and, in a run that searches, the
formula search's closed-shell rivals for its peak, measured in the hit's own
frame, so the rule reaches a list hit as it reaches an election; the reason
names the search's rivals.

The implausibility signatures - ``oxygen_lattice`` and ``carbon_free``; the
carbon cluster was withdrawn on the measurement - are named formula shapes that
are the product of a mass search rather than of a source
(``mascope_tools.composition.implausibility``). They are guards rather than
levers: on the gate they reach a few hundred rows in total, and the value of
writing them is that a row demoted on one can say which shape it has. A row a
reference list names is not asked: a cap on the compound's composition.

``envelope_neighbour`` - decision 11's rider. An M0 committed on a peak that a
committed neighbour's envelope predicts a line for, at a height that could
account for the peak, is more likely to be that line than a compound of its own.
The neighbour has to be a formula the run stands behind - candidate tier or
above - because the line is predicted FROM its formula, and a reading the run
itself calls below assignability is no ground for taking another row's tier.
A line is a peak the file can resolve, as in the envelope match: where the run
read the file's resolving power, the lines one peak of that width holds are
one line, so a TOF neighbour's M+1 peak is its 13C, 15N, 2H and 17O lines
together (:func:`predicted_envelope`).

``envelope_claim`` - where that neighbour is held at ``assigned``, the peak is
read as its line (:func:`find_envelope_claims`, :mod:`envelope_claims`): an
isotopologue of the neighbour at ``candidate``, or at the tier the run held the
row at where that is lower, by its evidence or by a cap such as the mass gate's,
with the reading it displaced first among its alternatives. Not where a second
channel committed its neutral, where the neighbour already holds a line there,
or where the peak's mass error does not follow the neighbour's even allowing
for what the line can deliver; the row then stays as it was and its envelope
reason says which. A compound of the target library is not held (MAS-1250).

``lone_peak`` - decision 25: the assigned tier needs a second observation. A row
the formula search elected, or only the target library names (MAS-1250), on one
peak, with no line of its own isotope pattern committed beside it, no second
channel committing its neutral, no homologous series of its batch anchoring it
and no reference list naming it, is a candidate at most, whatever its fit
(:func:`lone_peak_reason`). The bands cannot ask this: a lone line at the noise
floor scores a perfect abundance error, because M0 is the only line the pattern
had to match, and on a TOF the mass error is judged against a width of
several ppm. Measured on the chamber sets before the rule, such rows were 5 to
44% of a set's assigned rows and under 5% of its assigned intensity, the dim
ones. A row that keeps its tier names the observation it stands on
(``second_line``, ``corroborated``, ``series_anchor``, ``on_a_list``), so every
assigned row says what saw it twice. A series is one only on a peak of S/N 4
or more, or with no S/N recorded (:data:`SERIES_LIFT_MIN_SNR`, MAS-1270).

``context_prior`` - step 3.6: the run's chemistry context holds the row's
formula shape only on corroboration. Every atmospheric context carries a sulfur
prior and an odd-nitrogen prior (``profiles.CONTEXT_PRIORS``; uronium the
sulfur one alone, since reduced-nitrogen bases are its analytes): a neutral
carrying sulfur, or two or more nitrogens and fewer than two oxygens per
nitrogen, that the formula search elected or only the target library names is a
candidate at most until a second channel, a series of its batch, or a line of
the doubted element's own heavy isotope (34S, 15N) committed with it saw it
(:func:`context_prior_reason`).
Stricter than ``lone_peak`` on purpose: a 13C line proves the carbon count,
and the shapes this rule asks about are the ones a mass fit reaches by
spending the same mass on another element. Measured before the rule, sulfur
formulas were 5% of the assigned neutrals in the gate's nitrate batches, 2% in
uronium and 22% on the TOF, with no sulfur source in the chamber; the
nitrogen-rich C2 family was 21 to 34% of the assigned rows on the certified
cylinder sets, a nitrogen-free mixture.

``series_anchor`` - step 4.1: the batch's series detection
(``batch_series.py``) found the row's formula one repeat unit from a reading
the batch holds at assigned, in a family whose proposals beat the decoys, and
the run copied that record onto the row (:data:`SERIES`). It is evidence from
outside the peak, as a second channel is - a homologue predicted this formula
at this mass before the peak was read - so it is an escape from the two rules
that ask whether anything outside the peak saw the reading, ``lone_peak`` and
``candidate_density``, and a reason a row keeps its tier on. From
``lone_peak`` only on a peak of S/N 4 or more (above); from
``candidate_density`` at any S/N. It lifts nothing else: a radical, an absent
line or a mass off the calibration is still what it was, whatever series it
sits in. Nor does it hold a row against being read
as a neighbour's isotope line, which a second channel does: a series says the
formula has homologues, not that the peak is not a line.

``persistence_only`` - step 4.2b, a batch peak's rule rather than this pass's.
The batch's untargeted search takes a peak present in more of its partition's
spectra than the batch's split of their occurrence distribution, however faint
(``batch_untargeted.py``): persistence says an ion is there. It does not say
which formula, so a reading the search elected on that admission alone is held
at candidate on its batch peak until a line of its isotope pattern, another
channel or a series of the batch sees it - this pass's second observations,
read across the batch (``batch_peaks.hold_persistence_only``). It is named here
so the batch ledger's reasons and a run's share one vocabulary.

``absent_line`` - step 3.4e: a line the spectrum should have shown is not
there. Each committed monoisotopic row's envelope is predicted as the claims
read it (:func:`predicted_envelope`), and a line is asked where the fit's own
detectability gate would charge its absence: its expected signal-to-noise, the
row's peak's times the line's share, at or above the threshold the file's own
response curve sets (step 3.5b), else ``line_model.DETECT_SNR_K``; on a peak with no
signal-to-noise, a share of at least ``REL_DETECT_NO_SNR``; and only where the
peak list could hold it, its predicted height at or above the smallest the list
keeps near it (``line_reading.list_floor``). Each asked line is found, absent,
or cannot be read (``line_reading.read_line``): the window is the run's match
window, or half the file's peak width where that is wider, and a line a taller
peak sits within a peak width of cannot be read. Only an absent line caps the
row at candidate (:func:`absent_line_reason`); one that cannot be read is named
(``unread_line``) and caps nothing. Every source is asked and nothing lifts it: a
second channel says the neutral is in the sample, and cannot put a bromine line
into a spectrum that lacks one. The fit charges the same absence weighted by
the line's share, which is how a bromide row whose 81Br line was half its
signal could still clear the band. An artifact confirms no line and refutes
none, so a window only artifact rows' peaks hold is untestable rather than
absent, and so is a line beyond the m/z the spectrum measured: the sample's
recorded range, or its peak list's ends where it records none
(``SpectrumLines.span``). So is a line every peak of whose window that reads as
it is an isotope line of another neutral the run committed, at any tier,
which the reader finds there and the gate kept (MAS-1518, case A's test,
``shared_lines.line_owners``): that peak is the other neutral's evidence, and
a row's line is read past it, unless the run commits the peak as an isotope
of the row's own neutral. On a TOF a bromine or chlorine reading must show its
ion's own M+2 line whatever the gate says, as the reference engine's 0.10 line
holds it. The row records what was asked of which line
(:data:`PREDICTED_ENVELOPE`), which the inspector lists and the spectrum chart
draws. The run records the gate it asked at (:class:`LineGate`), and a hand
assignment on the run is asked at that gate when it is made
(``curation.curate_assignment``), the one rule of this pass a hand row meets.

``unresolved_peak`` - step 3.4f: the instrument did not separate the row's peak
from a neighbouring one. Two lines of one width show as two peaks only once
their sum has two maxima, and how far apart that takes depends on their
heights: 0.85 widths at half maximum for equal ones, 1.65 for a pair at 1:50
(the bimodality criterion, :func:`separated`). A peak picker that fits the
lines, as a TOF's does, can still report both; their centroids and heights then
carry neither the mass nor the intensity the fit scored. Each committed
monoisotopic row's peak is read against every other peak of the spectrum at the
width the file's resolving power gives at its m/z, its own envelope's lines
aside (:func:`peak_separation`), and a peak not separated from one caps the row
at candidate, naming the nearest such neighbour. A neighbour under 0.3 of the
peak's height does not count (:data:`NEIGHBOUR_HEIGHT_FLOOR`): the shorter line
of a pair is always asked, the taller only beside one at least 0.3 of its own.
A smaller shoulder moves the taller line's maximum by about the line's own mass
error, and can be its own tail or ringing split off. One escape: another channel
committing the neutral on a peak the same test calls separated. A list is none,
for the absent-line rule's reason: the statement is about the measurement; nor
is a series of the batch, which vouches for the formula, not the peak. A
spectrum whose widths the run did not read asks nothing, and a hand assignment
is not asked.

``in_source_fragment`` - step 4.16: the row's ion is another committed ion less
a small neutral an ion sheds in the source (water, carbon monoxide or dioxide,
formic acid, methanol, nitric acid, sulfur trioxide), the two read through one
channel, so the peak may be that ion's in-source fragment rather than a compound
of its own (the cross-channel pass's ``in_source_fragment_of``). It is a
grouping, not evidence, so it caps nothing and keeps nothing: on the anchor-swap
benchmark a peak one loss below a real ion is nearly as likely as one the same
neutral above it, which is the spectrum's lattice of related formulas rather than
fragmentation. It is named on every monoisotopic row it reaches, capped or not.

Rules the earlier passes already applied
----------------------------------------

The mass gate (step 2.2) and the cross-channel pass (step 2.3) demote rows too,
and did so before this module existed. They keep their own provenance blocks,
which the inspector and the SDK read; this pass reads those blocks and folds
what they say into the same ``tier_reasons`` list, so a reader asking "why is
this row a candidate" gets one answer wherever the demote came from. It does not
re-apply them - a row they capped is already capped. That includes what the
gate found of an isotopologue's line: that it tracks its parent only within
what its noise and neighbours explain, or not at all.

The cross-channel pass's same-ion rule (``ambiguous_nitrogen``,
``ambiguous_adduct``) is folded in wherever it found a rival molecule, whether
or not it lowered the tier. On a row a second channel corroborates, it also says
where the sample shows the rival's molecule, which is why that channel did not
settle it. Where another reading of the row's ion is settled - by a second
channel, by the stronger partner, or by being a
radical - the row says so among what it stands on (``same_ion_settled``), and
its ``no_close_rival`` says the evidence separates the ion from the peak's other
candidates, not the readings of the ion from each other. A second channel that
settled the mode's own reading against a rival the sample shows too, short of
the margin, says so.

``shared_isotope_lines`` - a channel that commits the row's neutral and does
not count: both peaks are isotope lines of one other neutral (``shared_lines``).
It caps nothing, and says why the row lacks that channel's support.
"""

from __future__ import annotations

import bisect
import math
import re
from collections import Counter, defaultdict
from collections.abc import Callable
from functools import partial
from typing import Any, Iterable, Sequence

import numpy as np

from mascope_backend.api.new.peak_assignments import envelope_memo
from mascope_backend.api.new.peak_assignments.cross_channel import (
    AMBIGUITY_REASONS,
    CHANNELS_FOR_CORROBORATION,
    IN_SOURCE_FRAGMENT_OF,
    REASON_AMBIGUOUS_ADDUCT,
    REASON_AMBIGUOUS_NITROGEN,
    SAME_ION_SETTLED,
    SETTLED_BY_PARTNER,
    SETTLED_BY_RADICAL,
    SETTLED_BY_SECOND_CHANNEL,
    nitrogen_count,
)
from mascope_backend.api.new.peak_assignments.engine import (
    is_target_library_row,
    named_by_a_list,
    tier_under_ceiling,
)
from mascope_backend.api.new.peak_assignments.envelope_claims import (
    ENVELOPE_CLAIM,
    ClaimedLine,
    EnvelopeClaim,
    claimed_tier,
)

# The absent-line rule's line reading lives in its own module; its names are
# re-exported here, where the rule's readers have always imported them.
from mascope_backend.api.new.peak_assignments.line_reading import (
    DETECT_DEFAULT,
    DETECT_FROM_CURVE,
    LINE_ABSENT,
    LINE_UNTESTABLE,
    LineGate,
    read_line,
    under_list_floor,
    unread_line_detail,
)
from mascope_backend.api.new.peak_assignments.line_reading import (
    LINE_FOUND as LINE_FOUND,
)
from mascope_backend.api.new.peak_assignments.line_reading import (
    UNTESTABLE_ARTIFACT as UNTESTABLE_ARTIFACT,
)
from mascope_backend.api.new.peak_assignments.line_reading import (
    UNTESTABLE_NEIGHBOUR as UNTESTABLE_NEIGHBOUR,
)
from mascope_backend.api.new.peak_assignments.line_reading import (
    UNTESTABLE_RANGE as UNTESTABLE_RANGE,
)
from mascope_backend.api.new.peak_assignments.mass_gate import (
    REASON_ISOTOPOLOGUE_IN_DOUBT,
    REASON_ISOTOPOLOGUE_UNTRACKED,
    TRACKING_IN_DOUBT,
    TRACKING_UNTRACKED,
    UNREAD_LINE,
    SpectrumLines,
    tracking_of,
)
from mascope_backend.api.new.peak_assignments.partner_gate import PARTNER_MARGIN
from mascope_backend.api.new.peak_assignments.rival_set import FRAME_SEARCH, RIVAL_SET
from mascope_backend.api.new.peak_assignments.row_evidence import (
    SERIES as SERIES,
)
from mascope_backend.api.new.peak_assignments.row_evidence import (
    corroborating_channels,
    density_escaped,
    is_corroborated,
    series_anchor,
)
from mascope_backend.api.new.peak_assignments.row_evidence import (
    provenance_of as _provenance,
)
from mascope_backend.api.new.peak_assignments.row_terms import (
    ROLE_ISO_CHILD,
    ROLE_M0,
    SOURCE_DATABASE,
    SOURCE_UNTARGETED,
)
from mascope_backend.api.new.peak_assignments.tiers import (
    TIER_ASSIGNED,
    TIER_BELOW_ASSIGNABILITY,
    TIER_CANDIDATE,
)
from mascope_backend.api.new.peak_assignments.uncounted_partners import (
    no_second_channel,
    shared_lines_reason,
    uncounted_ids,
)
from mascope_tools.composition.arbitration import CANDIDATE_DENSITY
from mascope_tools.composition.diagnostic_isotopologues import ion_charge
from mascope_tools.composition.envelope_tolerance import EnvelopeTolerance
from mascope_tools.composition.formula_shape import FORMULA_SHAPE_VERSION, exempt
from mascope_tools.composition.heuristic_filter import (
    context_skeleton_groups,
    element_counts,
    neutral_is_closed_shell,
    nox_skeletons,
    oxygen_free_cluster,
    polyhalide_cluster,
)
from mascope_tools.composition.implausibility import (
    implausible_signatures,
    skeleton_spared_signatures,
)
from mascope_tools.composition.line_model import (
    anchor_on_monoisotopic,
    height_within,
    line_detectable,
    predict_resolved_isotopes,
)
from mascope_tools.composition.profiles import (
    PRIOR_ELEMENT,
    PRIOR_ODD_NITROGEN,
    PRIOR_SULFUR,
    ChemistryContext,
)
from mascope_tools.composition.utils import formula_identity


#: Bumped whenever a rule is added, removed or re-thresholded. Recorded on the
#: run, because a tier is only comparable across runs together with the rules
#: that produced it - the same statement the tier BANDS carry, for the same
#: reason. 21 (MAS-1288): the absent-line rule reads a line's window and its
#: neighbours at the file's peak width, asks a line only where the peak list
#: could hold it, and names a line it cannot read without capping on it. 22
#: (MAS-1288): a list hit no line of whose isotope pattern was read, and that
#: nothing else corroborates, stays at candidate (:data:`REASON_NO_LINE_READ`);
#: and a bromine ion's own 81Br line is asked on every instrument wherever the
#: peak list could hold it, whatever its expected signal-to-noise. 23
#: (MAS-1518): a committed row's line found only on peaks that are another
#: committed neutral's isotope lines cannot be read
#: (``line_reading.UNTESTABLE_OWNER``).
TIERING_RULES_VERSION = 23

#: The row's evidence is under the band its tier would need. Not a rule of
#: this pass: the band is the floor every rule here lowers from, and naming it
#: first is what lets a row's reasons explain the tier it holds. So it never
#: ``caps``: that flag marks a rule that would take the top tier, and a reader
#: counting capped rows counts rules.
REASON_EVIDENCE_BAND = "evidence_band"

#: The row names a radical rather than a molecule.
REASON_ODD_ELECTRON = "odd_electron"

#: The row clusters an anion that holds on to oxygen with a neutral that has
#: none.
REASON_OXYGEN_FREE_CLUSTER = "oxygen_free_cluster"

#: The row attaches a halide to a neutral made of halogens only.
REASON_POLYHALIDE_CLUSTER = "polyhalide_cluster"

#: The peak is a line another committed reading's envelope predicts.
REASON_ENVELOPE_NEIGHBOUR = "envelope_neighbour"

#: The peak was committed as a compound of its own and is read as an assigned
#: neighbour's line instead.
REASON_ENVELOPE_CLAIM = "envelope_claim"

#: Why a row on an assigned neighbour's line was not read as that line.
HELD_NEIGHBOUR_NOT_ASSIGNED = "neighbour_not_assigned"
HELD_CORROBORATED = "corroborated"
HELD_LINE_TAKEN = "line_taken"
HELD_UNTRACKED = "untracked"

#: What each of those says on the row, after the envelope reason's own sentence.
_HELD_SENTENCES = {
    HELD_NEIGHBOUR_NOT_ASSIGNED: "that reading is not held at assigned",
    HELD_CORROBORATED: "another channel of this run committed its neutral",
    HELD_LINE_TAKEN: "that reading already holds a line there",
    HELD_UNTRACKED: (
        "its mass error does not follow that reading's, even allowing for what "
        "its line can deliver"
    ),
}

#: The peak's own evidence could not separate the winner from other formulas,
#: and no second channel saw the neutral.
REASON_CANDIDATE_DENSITY = "candidate_density"

#: The formula search elected the row on one peak, and nothing else in the run
#: saw its neutral: no line of its own isotope pattern, no second channel, no
#: list.
REASON_LONE_PEAK = "lone_peak"

#: A list hit no line of whose isotope pattern was read, and that nothing else
#: corroborates: no second channel, no series of its batch. The list it was
#: matched from is no second observation of the peak (decision MAS-1347).
REASON_NO_LINE_READ = "no_line_read"

#: The batch's untargeted search took the peak because it is present in more
#: of its partition's spectra than the batch's split of their occurrence
#: distribution, not because of its height (step 4.2b), and nothing besides
#: the peak saw the reading it elected there: no line of its isotope pattern
#: in a sample, no other channel of the batch, no series. A batch peak's rule,
#: applied by its consensus (``batch_peaks.hold_persistence_only``), which
#: records it in this vocabulary and lifts it on the second observations
#: :data:`REASON_LONE_PEAK` reads.
REASON_PERSISTENCE_ONLY = "persistence_only"

#: A line of the row's predicted envelope that the detectability gate says the
#: spectrum should have shown, and that the spectrum does not hold.
REASON_ABSENT_LINE = "absent_line"

#: Lines of the row's predicted envelope the gate asked for that the spectrum
#: could not show apart (``line_reading.read_line``): named, and capping
#: nothing, since a line that could not be read is no evidence against the
#: reading.
REASON_UNREAD_LINE = "unread_line"

#: Step 3.6: a formula the run's context holds only on corroboration
#: (:func:`context_prior_reason`).
REASON_CONTEXT_PRIOR = "context_prior"

#: Step 3.6: a formula only the carbon skeleton of its organonitrate groups
#: admits (:func:`nox_skeleton_reason`).
REASON_NOX_SKELETON = "nox_skeleton"

#: The provenance block a monoisotopic row carries: the lines of its predicted
#: envelope the absent-line rule asked about, and what the spectrum held at
#: each, so the inspector can list the lines that were not found and the chart
#: draw them.
PREDICTED_ENVELOPE = "predicted_envelope"

#: The halogens whose reading on a TOF must show the ion's own M+2 line, in
#: the order a reason names them, each with the word it is named by.
M2_HALOGENS = {"Br": "bromine", "Cl": "chlorine"}

#: A row's peak the instrument did not separate from a neighbouring peak, so
#: neither its centroid nor its height is the ion's own.
REASON_UNRESOLVED_PEAK = "unresolved_peak"

#: The provenance block a monoisotopic row carries where the run read its
#: peak's width: whether the instrument separated the peak from every peak
#: beside it that counts (:data:`NEIGHBOUR_HEIGHT_FLOOR`), and the nearest one
#: it did not.
PEAK_SEPARATION = "peak_separation"

#: How tall against a peak a shorter neighbour must be to count against it, so
#: the shorter line of an unseparated pair is always asked and the taller only
#: beside one at least 0.3 of its height. Below 0.3 the blend moves the taller
#: line by about its own mass error: read as two Gaussians at their distance,
#: the TOF pairs of the gate's sets put the blend's maximum a median 1.5 ppm
#: off the taller line, where their rows' mass errors are about 1 ppm. From 0.3
#: to half it moves it a median 7 ppm, and for one pair in ten by the whole
#: 15 ppm match window. A flat mass error does not clear such a row: the rows
#: beside a neighbour of half their height or more, 23 ppm off by the same
#: reading, show the lowest errors of all, so the stored error cannot tell the
#: picker's own centroid from a formula that followed the blend. A smaller
#: shoulder can also be the line's own tail split off by a TOF picker's fit,
#: or an Orbitrap's ringing.
NEIGHBOUR_HEIGHT_FLOOR = 0.3

#: What the tiering pass adds to a row's cross-channel record: the run's other
#: channels that commit the row's neutral on a peak the instrument separated.
SEPARATED_THROUGH = "separated_through"

#: A Gaussian line's full width at half maximum, in its standard deviations.
FWHM_IN_SIGMA = 2.0 * math.sqrt(2.0 * math.log(2.0))

#: Reasons a row KEEPS its tier, so that every committed row carries one.
#: ``no_close_rival`` and not "unique": a density of 1 says the evidence
#: SEPARATED the winner from the peak's other candidates, not that the run's
#: element box held no other formula for the mass. Uniqueness over a box is what
#: ``mascope_tools.composition.degeneracy`` measures, and it is a wider question
#: than this pass asks.
REASON_NO_CLOSE_RIVAL = "no_close_rival"
REASON_CORROBORATED = "corroborated"
REASON_INHERITED = "inherited_from_owner"

#: The second observations a row keeps the top tier on besides a second
#: channel, which ``corroborated`` names: a line of its own isotope pattern
#: committed with it, a homologous series of its batch, and the reference list
#: that names it, which the target library alone is not (MAS-1250).
REASON_SECOND_LINE = "second_line"
REASON_SERIES_ANCHOR = "series_anchor"
REASON_ON_A_LIST = "on_a_list"

#: A row whose ion reads another way, where something settled which reading it
#: is (the cross-channel pass's record of the same name).
REASON_SAME_ION_SETTLED = SAME_ION_SETTLED

#: Reasons the earlier passes recorded, folded into this list rather than
#: re-derived. ``off_calibration`` is the mass gate's (step 2.2) and
#: ``minor_channel`` the reagent-channel cap's.
REASON_OFF_CALIBRATION = "off_calibration"
REASON_MINOR_CHANNEL = "minor_channel"

#: How many formulas the evidence may leave unseparated before a lone reading
#: stops being assignable. Two: the winner and one rival the run ranked its
#: equal is already a coin toss, and the corroboration escape is what keeps a
#: contested peak that something else saw.
DENSITY_LIMIT = 2

#: The rules another pass already applied, listed so this one records them
#: without capping a second time.
_EARLIER_RULES = frozenset(
    {
        REASON_OFF_CALIBRATION,
        REASON_AMBIGUOUS_NITROGEN,
        REASON_AMBIGUOUS_ADDUCT,
        REASON_MINOR_CHANNEL,
        REASON_ISOTOPOLOGUE_IN_DOUBT,
        REASON_ISOTOPOLOGUE_UNTRACKED,
    }
)

#: How much taller than a neighbour's predicted line a peak may be and still
#: be read as that line. A predicted isotope line and the peak it lands on rarely
#: agree closely - the matcher's own intensity tolerance is 40% - so the test is
#: deliberately one that only fires when the line could account for the peak
#: OUTRIGHT, not when it merely contributes to it.
ENVELOPE_HEIGHT_TOLERANCE = 2.0

#: The row's ion is another committed ion less a small neutral the source can
#: shed, through one channel: a grouping the run records, which caps nothing
#: and keeps nothing.
REASON_IN_SOURCE_FRAGMENT = "in_source_fragment"

#: What a row says when it was committed before this pass existed, or by an
#: engine that measures none of what the rules read. Honest about being an
#: absence rather than a finding, and it keeps "every committed row carries a
#: reason" true rather than nearly true.
REASON_NOT_MEASURED = "not_measured"


def _reason(rule: str, detail: str, *, caps: bool) -> dict:
    """One entry of ``tier_reasons``.

    ``caps`` rather than "demoted" because a rule that fires on a row already
    below the top tier changes nothing and still has something to say about it:
    the flag records what the rule WOULD take, and the row's tier records what
    was actually taken.
    """
    return {"rule": rule, "detail": detail, "caps": caps}


def inherited_reason(*, caps: bool) -> dict:
    """An isotopologue's reason: its tier is its owner's, ``caps`` where the
    owner was capped. This pass's and the batch's isotope lines' (MAS-1325)."""
    return _reason(
        REASON_INHERITED,
        "an isotopologue of a reading judged on its own monoisotopic row",
        caps=caps,
    )


def earlier_reasons(row: dict) -> list[dict]:
    """What the passes that ran before this one already decided about a row.

    They record their own provenance blocks, which the inspector and the SDK
    read; this restates them in one vocabulary so a reader asking why a row is a
    candidate does not have to know which pass to ask.
    """
    provenance = _provenance(row)
    reasons: list[dict] = []
    mass_gate = provenance.get("mass_gate") or {}
    if mass_gate.get("capped") and mass_gate.get("reason", REASON_OFF_CALIBRATION) == (
        REASON_OFF_CALIBRATION
    ):
        z = mass_gate.get("mass_z", provenance.get("mass_z"))
        reasons.append(
            _reason(
                REASON_OFF_CALIBRATION,
                f"mass error sits {z} widths off the run's own fitted centre "
                "at its m/z with nothing corroborating the reading",
                caps=True,
            )
        )
    # What the gate found of an isotopologue's line, whether or not it lowered
    # the tier: a finding about the line, like every rule here.
    if mass_gate.get("tracking") == TRACKING_IN_DOUBT:
        reasons.append(
            _reason(
                REASON_ISOTOPOLOGUE_IN_DOUBT,
                "its mass error misses its monoisotopic row's by more than the "
                "instrument's precision, and by no more than this line's own "
                "noise and the peaks close beside it explain",
                caps=True,
            )
        )
    elif mass_gate.get("tracking") == TRACKING_UNTRACKED:
        reasons.append(
            _reason(
                REASON_ISOTOPOLOGUE_UNTRACKED,
                "its mass error does not follow its monoisotopic row's, even "
                "allowing for this line's own noise and the peaks close beside it",
                caps=True,
            )
        )
    cross_channel = provenance.get("cross_channel") or {}
    # Recorded whether or not the pass lowered the tier: a row its evidence
    # already put lower says what the reading is in doubt with all the same.
    for rule in AMBIGUITY_REASONS:
        ambiguity = cross_channel.get(rule)
        if isinstance(ambiguity, dict):
            reasons.append(
                _reason(rule, ambiguity_detail(row, rule, ambiguity), caps=True)
            )
    # An isotopologue the pass capped with its monoisotopic row carries the
    # row's reason and not its record.
    if cross_channel.get("inherited_from") and cross_channel.get("reason"):
        reasons.append(
            _reason(
                str(cross_channel["reason"]),
                "its monoisotopic row's ion reads as another molecule too, which "
                "the sample also commits through one of the mode's own channels, "
                "so a second channel does not settle which"
                if cross_channel.get("shown") is True
                else "its monoisotopic row's ion reads as another molecule too, "
                "and no second channel of this run settles which",
                caps=True,
            )
        )
    minor_channel = provenance.get("minor_channel") or {}
    if minor_channel.get("capped"):
        reasons.append(
            _reason(REASON_MINOR_CHANNEL, minor_channel_detail(row), caps=True)
        )
    shared = shared_lines_reason(row)
    return reasons + ([shared] if shared else [])


def minor_channel_detail(row: dict) -> str:
    """What the minor-channel cap says about a row it held at candidate.

    A list's reading through a channel the run opened is held for want of an
    isotopologue or a second channel (``engine.LIST_READING_RULE``); a search row
    for want of a second channel or a list, its isotopologue being no answer
    to which neutral clustered (step 3.4, ``engine.SEARCH_READING_RULE``), both by
    the second-channel cap (``engine.cap_second_channel``).

    :param row: A row the cap holds.
    :return: The reason's sentence.
    """
    through = "committed through a channel this mode treats as secondary"
    if row.get("source") == SOURCE_DATABASE:
        return f"{through}, with no isotopologue and no second channel behind it"
    detail = f"{through}, with no second channel and no list behind it"
    if (_provenance(row).get("minor_channel") or {}).get("isotopologue"):
        detail += (
            "; its isotopologue gives the ion's carbon count, not which neutral "
            "clustered"
        )
    return detail


def _count_word(count: int) -> str:
    return {1: "one", 2: "two", 3: "three"}.get(count, str(count))


def ambiguity_detail(row: dict, rule: str, ambiguity: dict) -> str:
    """What a reading its ion shares with another molecule says about the row.

    :param row: A committed monoisotopic row.
    :param rule: One of the cross-channel pass's ambiguity reasons.
    :param ambiguity: Its record: the rival molecule and its channel, and on a
        corroborated row the sample's own showing of the rival (``shown``) and
        the ratio of the two molecules' partners, the row's over the rival's.
    :return: The reason's sentence.
    """
    alternative = ambiguity.get("alternative") or "another molecule"
    via = ambiguity.get("via") or "another channel"
    if rule == REASON_AMBIGUOUS_NITROGEN:
        difference = nitrogen_count(alternative) - nitrogen_count(
            row.get("assigned_formula")
        )
        moved = (
            f", which puts {_count_word(abs(difference))} "
            f"{'more' if difference > 0 else 'fewer'} nitrogen on the analyte"
            if difference
            else ""
        )
        reading = f"the same ion reads as {alternative} through {via}{moved}"
        question = "the count"
    else:
        reading = (
            f"the same ion reads as {alternative} through {via}, another molecule "
            "the spectrum cannot tell from this one"
        )
        question = "which"
    if ambiguity.get("shown") is not True:
        return f"{reading}, and no second channel of this run settles {question}"
    # The sample commits the rival's molecule too, so a second channel of the
    # row's own is no longer the whole of the evidence.
    ratio = ambiguity.get("ratio")
    if not isinstance(ratio, (int, float)):
        return (
            f"{reading}, and the sample also commits {alternative} through one of "
            f"the mode's own channels, so a second channel does not settle {question}"
        )
    both = f"{reading}; the sample commits both molecules through the mode's own "
    if ratio < 1:
        return (
            f"{both}channels, {alternative} on the brighter peak, so a second "
            f"channel does not settle {question}"
        )
    # Rounded down, so a ratio short of the margin never reads as it.
    shown = math.floor(ratio * 10) / 10
    return (
        f"{both}channels, {row.get('assigned_formula')} on a peak only {shown:.1f} "
        f"times as bright as {alternative}'s, short of the {PARTNER_MARGIN:g} "
        f"times that would settle {question}"
    )


def settled_detail(row: dict, settled: dict) -> str:
    """Why another reading of the row's ion takes nothing from it.

    :param row: A committed monoisotopic row.
    :param settled: The cross-channel pass's record: the other reading, its
        channel, what settled it and, for a second channel, which; for the
        stronger partner, and for a second channel that settled the mode's own
        reading against a rival the sample shows too, the ratio of the two
        molecules' partners.
    :return: The reason's sentence.
    """
    other = settled.get("alternative") or "another neutral"
    reading = (
        f"the same ion also reads as {other}"
        f" through {settled.get('via') or 'another channel'}"
    )
    by = settled.get("by")
    if by == SETTLED_BY_RADICAL:
        return f"{reading}, a radical rather than a molecule, so it is no rival"
    if by == SETTLED_BY_PARTNER:
        ratio = settled.get("ratio")
        strength = (
            f"on a peak {math.floor(ratio)} times as bright as {other}'s"
            if isinstance(ratio, (int, float))
            else f"more strongly than {other}"
        )
        return (
            f"{reading}; the sample commits {row.get('assigned_formula')} through "
            f"one of the mode's own channels {strength}, which settles it"
        )
    through = ", ".join(settled.get("through") or []) or "another channel"
    if by == SETTLED_BY_SECOND_CHANNEL:
        formula = row.get("assigned_formula")
        channel = f"{reading}; {formula} is also committed through {through}"
        if "ratio" not in settled:
            return f"{channel}, which settles it"
        # The mode's own reading, against a rival the sample shows too. The
        # ratio is the row's over the rival's, rounded down, and is not
        # inverted into a number here: the margin was read from the rival's
        # side, and an inverted rounded ratio could read as the margin.
        ratio = settled.get("ratio")
        rival = f"the sample commits {other} through one of the mode's own channels"
        if isinstance(ratio, (int, float)) and ratio >= 1:
            return (
                f"{channel}, which settles it: {rival} too, on a peak no brighter "
                f"than {formula}'s"
            )
        peak = (
            "on a brighter peak but not one"
            if isinstance(ratio, (int, float))
            else "but not on a peak"
        )
        return (
            f"{channel}, which settles it: {rival} too, {peak} "
            f"{PARTNER_MARGIN:g} times as bright as {formula}'s, which it would "
            "take to doubt the mode's own reading"
        )
    return reading


def _digits(value: float, against: float) -> int:
    """How many decimals a percentage needs not to read as ``against``."""
    for digits in (0, 1):
        if f"{value:.{digits}%}" != f"{against:.{digits}%}":
            return digits
    return 2


def band_reason(row: dict, tier_bands: dict | None) -> dict | None:
    """The evidence band a row sits in, where it is under the top one.

    The tier is read off the evidence first (``engine.tier_for_evidence``) and
    every rule of this pass only lowers it from there, so a row under the top
    band is where it is for this reason before any other. Named first on the
    row, because without it the reasons a row keeps say what it stands on and
    not why it stands low. It does not ``cap``: no rule took anything, and the
    band it names is carried beside the sentence.

    :param row: A committed monoisotopic row.
    :param tier_bands: The run's bands, ``assigned`` and ``candidate``, or None
        where the caller has none to state.
    :return: The reason, carrying the band the evidence reaches, or None where
        the evidence clears the top band or the row has none.
    """
    provenance = _provenance(row)
    evidence = provenance.get("evidence")
    if not tier_bands or not isinstance(evidence, (int, float)):
        return None
    assigned = float(tier_bands["assigned"])
    candidate = float(tier_bands["candidate"])
    if evidence >= assigned:
        return None
    if evidence >= candidate:
        band, name, edge = TIER_CANDIDATE, "assigned", assigned
    else:
        band, name, edge = TIER_BELOW_ASSIGNABILITY, "candidate", candidate
    # One precision for every number in the sentence, as fine as it takes for
    # the evidence not to read as the band it misses.
    digits = _digits(evidence, edge)
    fit, plausibility = row.get("fit_score"), provenance.get("plausibility")
    product = (
        f" (fit {fit:.{digits}%} x plausibility {plausibility:.{digits}%})"
        if isinstance(fit, (int, float)) and isinstance(plausibility, (int, float))
        else ""
    )
    return {
        **_reason(
            REASON_EVIDENCE_BAND,
            f"evidence {evidence:.{digits}%}{product} is under the {name} band of "
            f"{edge:.{digits}%}",
            caps=False,
        ),
        "band": band,
    }


def odd_electron_reason(row: dict) -> dict | None:
    """A committed neutral that breaks the nitrogen rule names a radical.

    No corroboration rescues one, so no corroboration escape: on the gate the
    reference confirms 0 of 1,794 such rows whether or not a second channel saw
    the neutral, and it commits 629 of its own that this engine never agrees
    with either.

    Every row is asked, a list's and the target library's too: it is a cap on
    the ion, not on the compound's composition (``formula_shape.exempt``,
    decision MAS-979). A list's row used to be spared, on the principle that
    it was matched to an identity somebody authored rather than elected; on
    the gate that spared 12 assigned rows, none of which the reference
    confirms - the dibromide and carbonate reagent ions, trisulfur.

    Fails open on a formula that cannot be parsed, like every other chemistry
    rule here.
    """
    if exempt(REASON_ODD_ELECTRON, list_named=named_by_a_list(row)):
        return None
    formula = row.get("assigned_formula")
    if not formula or neutral_is_closed_shell(str(formula)):
        return None
    return _reason(
        REASON_ODD_ELECTRON,
        f"{formula} is an odd-electron neutral - a radical rather than a "
        "molecule, and the reading that made it was elected over a "
        "closed-shell one rather than measured against it",
        caps=True,
    )


def oxygen_free_cluster_reason(
    row: dict, notation_by_id: dict[str, str]
) -> dict | None:
    """A cluster of an anion that holds on to oxygen, around a neutral with none.

    Nitrate holds on to a neutral by hydrogen bonds from its oxygen-bearing
    groups (``heuristic_filter.OXYGEN_BOUND_ANIONS``), so a reading that puts
    nitrate on a neutral with no oxygen names an ion the source is unlikely to
    make. What was measured on the peak - its mass and its envelope - still fits
    the reading, so the row keeps it at candidate. Refusing the reading in the
    search instead hands the peak to its next one, and on the gate's unlabelled
    nitrate set that is mostly the same ion without its proton, an organic
    nitrate the doubt does not reach: the refusal was measured, and it put more
    such readings at assigned than the cap takes.

    No corroboration lifts it, for the radical rule's reason: the doubt is
    about the ion, and a second channel's reading of the neutral says nothing
    about whether nitrate holds on to it.

    Every row is asked: a cap on the ion, which no list and no target names
    (``formula_shape.exempt``). A target's row used to be spared, as the
    workspace's name for the compound; a target can hold anything (MAS-885).

    :param row: A committed monoisotopic row.
    :param notation_by_id: The run's mechanisms, by the id the rows carry.
    :return: The reason, or None where the reading is not such a cluster.
    """
    if exempt(REASON_OXYGEN_FREE_CLUSTER, list_named=named_by_a_list(row)):
        return None
    formula = row.get("assigned_formula")
    notation = notation_by_id.get(str(row.get("ionization_mechanism_id")))
    if not oxygen_free_cluster(formula, notation):
        return None
    return _reason(
        REASON_OXYGEN_FREE_CLUSTER,
        f"{formula} carries no oxygen, and a {notation} cluster holds on to a "
        "neutral by hydrogen bonds from its oxygen-bearing groups, so the source "
        "is unlikely to make this ion",
        caps=True,
    )


def polyhalide_cluster_reason(row: dict, notation_by_id: dict[str, str]) -> dict | None:
    """A halide attached to a neutral made of halogens only.

    The ion is a polyhalide anion, and a halide source makes those from any
    halogen molecule that reaches it: the air's, which is how a bromide source
    measures I2, IBr and ICl, and its own, from impurities of a halogen supply
    and from species the walls give back
    (``heuristic_filter.polyhalide_cluster``). The mass and the envelope fit
    both origins alike, so the reading is kept at candidate rather than refused:
    only how the peak moves over time can tell the air from the source.

    No corroboration lifts it, for the oxygen-free cluster's reason: the doubt
    is about where the ion came from, and a second channel's reading of the
    neutral does not say.

    Every row is asked, as of the oxygen-free cluster: a cap on the ion
    (``formula_shape.exempt``).

    :param row: A committed monoisotopic row.
    :param notation_by_id: The run's mechanisms, by the id the rows carry.
    :return: The reason, or None where the reading is not such a cluster.
    """
    if exempt(REASON_POLYHALIDE_CLUSTER, list_named=named_by_a_list(row)):
        return None
    formula = row.get("assigned_formula")
    notation = notation_by_id.get(str(row.get("ionization_mechanism_id")))
    if not polyhalide_cluster(formula, notation):
        return None
    return _reason(
        REASON_POLYHALIDE_CLUSTER,
        f"{formula} is made of halogens only, and through {notation} it makes a "
        "polyhalide anion that a halide source also makes from its own halogens, "
        "so the peak cannot say whether it came from the air or from the source",
        caps=True,
    )


def density_reason(row: dict) -> dict | None:
    """The evidence left rivals standing, and nothing else saw the neutral.

    The escapes are a second channel and a series of the batch
    (:func:`series_anchor`). A committed isotopologue envelope is
    one of the corroboration flags the plan lists, and it is deliberately not
    an escape here, on the measurement: of the 2,636 assigned rows this rule
    takes on the assignment gate, 54 own a committed isotopologue row, and the
    reference confirms 6 of those and contradicts 13. An envelope is already
    inside the fit that failed to separate the rivals, so it cannot break a tie
    the fit left; a second channel is evidence from outside the peak, and so
    is a homologue one unit away, which names this formula among the rivals.
    """
    density = _provenance(row).get(CANDIDATE_DENSITY)
    if not isinstance(density, int) or density < DENSITY_LIMIT:
        return None
    if density_escaped(row):
        return None
    searched = ""
    rival_set = _provenance(row).get(RIVAL_SET)
    if row.get("source") == SOURCE_DATABASE and isinstance(rival_set, dict):
        # On a list's row, the rivals the search named and the run measured.
        named = [
            str(rival.get("formula"))
            for rival in rival_set.get("rivals") or []
            if isinstance(rival, dict)
            and rival.get("frame") == FRAME_SEARCH
            and rival.get("unseparated")
        ]
        if named:
            searched = (
                f", {len(named)} of them from the formula search "
                f"({', '.join(named[:3])}{', ...' if len(named) > 3 else ''})"
            )
    return _reason(
        REASON_CANDIDATE_DENSITY,
        f"{density} formulas this peak's evidence could not separate{searched}, "
        f"and {no_second_channel(row)}",
        caps=True,
    )


def isotope_lines(committed: Iterable[dict]) -> dict[str, list[dict]]:
    """Each monoisotopic row's committed isotopologue rows, by the row's id.

    Read off the ledger as it stands, as the minor-channel cap reads it
    (``engine.cap_second_channel``): a line the run committed as the
    row's own is one the fit expected the spectrum to show and found there.

    :param committed: The run's committed rows.
    :return: Owner id -> its isotopologue rows, in ledger order.
    """
    lines: dict[str, list[dict]] = defaultdict(list)
    for row in committed:
        owner_id = row.get("owner_peak_assignment_id")
        if row.get("role") == ROLE_ISO_CHILD and owner_id:
            lines[str(owner_id)].append(row)
    return lines


def follows_its_owner(line: dict) -> bool:
    """Whether an isotopologue row is a second observation of its owner's ion.

    Every committed line is, unless the mass gate found its error does not
    follow its owner's even allowing for its own noise and the peaks beside it
    (``mass_gate.TRACKING_UNTRACKED``). The gate's word for such a line is that
    it corroborates nothing, including itself: a peak inside the matching window
    by coincidence, which on a TOF's window is common. A line in doubt still
    counts - a faint line placed as well as its noise lets it be is still a line
    - and so does one no gate has read.
    """
    gate = _provenance(line).get("mass_gate") or {}
    return gate.get("tracking") != TRACKING_UNTRACKED


#: The S/N under which a series of the batch is no escape from ``lone_peak``
#: (MAS-1270). Read off MAS-1265's table, its S/N 3 to 4 bin: there the rows a
#: series lifted agreed with the reference clearly worse than the engine's own
#: assigned rows on the demo's bromide and uronium batches (65 % against 84 %,
#: 81 % against 88 %); from 4 up they were level or within two standard errors.
#: Two batches of one instrument type: read again on a third chemistry.
SERIES_LIFT_MIN_SNR = 4.0


def series_under_floor(row: dict) -> float | None:
    """The recorded S/N of a series-anchored row's peak where it is under
    :data:`SERIES_LIFT_MIN_SNR`, or None: no series, no finite S/N recorded
    (the floor fails open, as the lone-peak rule does on a row with no channel
    record), or one at the floor or above it."""
    snr = _provenance(row).get("base_snr")
    if series_anchor(row) is None or not isinstance(snr, (int, float)):
        return None
    if isinstance(snr, bool) or not math.isfinite(snr) or snr >= SERIES_LIFT_MIN_SNR:
        return None
    return float(snr)


def lone_peak_reason(row: dict, lines: Sequence[dict]) -> dict | None:
    """One peak is all that saw the row's neutral (decision 25).

    Four things are a second observation, and each is an escape: a line of the
    row's own isotope pattern the run committed with it; a second channel of
    the run committing the same neutral, read off the cross-channel pass's
    record as the density rule reads it; a homologous series of the batch
    (:func:`series_anchor`); and a reference list, so a row a list names is not
    asked (:func:`on_a_list_reason`). Unlike the density
    rule this one counts an isotopologue, because it asks a different question:
    density asks whether the envelope can break a tie the fit left, which it
    cannot, and this asks whether anything besides the one line was seen at all,
    which a second line of the envelope is.

    A series is no escape under :data:`SERIES_LIFT_MIN_SNR`
    (:func:`series_under_floor`): the reason then names it, and the row
    keeps its series record.

    Asks the formula search's rows and those only the target library names
    (MAS-1250), and fails open on a row whose channels were never recorded,
    since without that record it cannot tell a lone peak from one a second
    channel saw.

    :param row: A committed monoisotopic row.
    :param lines: Its committed isotopologue rows (:func:`isotope_lines`).
    :return: The reason, or None where the row has a second observation or is
        neither the search's nor only the target library's.
    """
    target = is_target_library_row(row) and not named_by_a_list(row)
    if row.get("source") != SOURCE_UNTARGETED and not target:
        return None
    cross_channel = _provenance(row).get("cross_channel")
    if not isinstance(cross_channel, dict) or not isinstance(
        cross_channel.get("channels"), list
    ):
        return None
    faint_series = series_under_floor(row)
    if is_corroborated(row) or (
        series_anchor(row) is not None and faint_series is None
    ):
        return None
    if any(follows_its_owner(line) for line in lines):
        return None
    if faint_series is None:
        series = "no series of its batch anchors it"
    else:
        series = (
            "a series of its batch names it, but its peak's signal-to-noise of "
            f"{faint_series:g} is under the {SERIES_LIFT_MIN_SNR:g} a series lifts "
            "a lone peak from"
        )
    if lines:
        one = len(lines) == 1
        seen = (
            f"the {'line' if one else f'{_count_word(len(lines))} lines'} of its "
            f"isotope pattern committed with it {'does' if one else 'do'} not "
            "follow its mass error, even allowing for the line's own noise and the "
            "peaks close beside it"
        )
    else:
        seen = "no other line of its isotope pattern is committed"
    listed = "it was not matched from a list"
    if target:
        listed = "only the target library names it, which is no second observation"
    return _reason(
        REASON_LONE_PEAK,
        f"one peak is all that saw {row.get('assigned_formula')}: {seen}, "
        f"{no_second_channel(row)}, {series}, and {listed}",
        caps=True,
    )


def no_line_read_reason(
    row: dict, lines: Sequence[dict], expected: dict | None, *, read: bool = True
) -> dict | None:
    """A list hit with no isotope evidence stays at candidate (MAS-1288).

    A reference list names the row (:func:`on_a_list_reason`), and no line of
    its isotope pattern was read: the absent-line rule found none of the lines it asked, each being
    unreadable or absent, and the rest were too faint to ask; and no line of
    its pattern is committed with it (:func:`follows_its_owner`). Then the mass
    and the list are all that stand behind it. The list says the compound is
    expected, not that this peak is it, so it is no second observation: only
    a second channel of the run (:func:`is_corroborated`) or a series of its
    batch at the lone-peak rule's floor (:data:`SERIES_LIFT_MIN_SNR`) is. The
    formula search's rows, and those only the target library names (MAS-1250),
    meet the same question in :func:`lone_peak_reason`, so this rule leaves
    them to it and no row is held twice for one want.

    Asked on every instrument, and only on a run that read the sample's peaks
    (``read``): without them the rule cannot tell a row no line was read for
    from one nobody looked at. A row the absent-line rule recorded nothing for
    there, an ion with no isotope line such as iodide's, has no line to read
    either, and is held. It sets no level: holding a row
    for want of evidence refutes nothing, and an absent line among those asked
    is the absent-line rule's to read.

    :param row: A committed monoisotopic row.
    :param lines: Its committed isotopologue rows (:func:`isotope_lines`).
    :param expected: What :func:`expected_lines` read for it, or None.
    :param read: Whether the run read the sample's peaks.
    :return: The reason, or None where a line was read, something else
        corroborates the row, no reference list names it, or no peaks were
        read.
    """
    if row.get("source") != SOURCE_DATABASE or not read:
        return None
    if is_target_library_row(row) and not named_by_a_list(row):
        return None
    if any(follows_its_owner(line) for line in lines):
        return None
    asked = (expected or {}).get("lines") or []
    if any(line.get("state") == LINE_FOUND for line in asked):
        return None
    if is_corroborated(row) or (
        series_anchor(row) is not None and series_under_floor(row) is None
    ):
        return None
    said = []
    for state, word in (
        (LINE_UNTESTABLE, "could not be read"),
        (LINE_ABSENT, "absent"),
    ):
        count = sum(line.get("state") == state for line in asked)
        if count:
            said.append(f"{_count_word(count)} {word}")
    if said:
        why = f"of the lines it was asked for, {' and '.join(said)}"
    elif expected is None:
        why = "its ion predicts no isotope line the file could show"
    else:
        why = "every line is predicted too faint for the file to show"
    return _reason(
        REASON_NO_LINE_READ,
        f"no isotope line of {row.get('assigned_formula')} could be read ({why}), "
        "and nothing else corroborates the reading: no second channel of this run "
        "committed the same neutral and no series of its batch anchors it. The "
        "list it was matched from says the compound is expected, not that this "
        "peak is it",
        caps=True,
    )


#: One part of an isotopologue's label (``"34S"``, ``"13C2"``): its mass number
#: and its element. A label is its parts joined by ``+`` (``"13C+34S"``), and a
#: line merged at the file's resolving power is ``"M+2"``, which names none.
_LABEL_PART = re.compile(r"^(\d+)([A-Z][a-z]?)\d*$")

#: Each element's lightest isotope, whose mass number never names a line.
_LIGHTEST = {"S": 32, "N": 14}

#: How each prior is named in a reason.
_PRIOR_WORDS = {
    PRIOR_SULFUR: "carries sulfur",
    PRIOR_ODD_NITROGEN: "carries two or more nitrogens and fewer than two "
    "oxygens per nitrogen",
}


def names_element(label: str | None, element: str) -> bool:
    """Whether an isotopologue's label names a heavy isotope of ``element``.

    ``"34S"`` and ``"13C+34S"`` name sulfur; ``"13C"`` does not, and neither
    does a line merged at the file's resolving power (``"M+2"``), which holds
    every isotopologue two units up and cannot say which of them it is.

    :param label: The row's ``isotope_label``.
    :param element: An element symbol.
    :return: True where a part of the label is a heavy isotope of it.
    """
    for part in str(label or "").split("+"):
        match = _LABEL_PART.match(part.strip())
        if (
            match
            and match.group(2) == element
            and int(match.group(1)) != _LIGHTEST.get(element)
        ):
            return True
    return False


def context_prior_reason(
    row: dict, lines: Sequence[dict], context: ChemistryContext | None
) -> dict | None:
    """The run's context holds this formula's shape only on corroboration.

    Step 3.6 of the assignment plan: every atmospheric context carries a
    sulfur prior and an odd-nitrogen prior (``profiles.CONTEXT_PRIORS``), and
    a formula meeting one reaches the top tier only where something beyond its
    mass fit saw it. Three things are that: a second channel of the run
    committing the same neutral, a homologous series of the batch, and a line
    of the doubted element's own heavy isotope committed with the row - 34S for
    sulfur, 15N for nitrogen. A 13C line is not: it proves the carbon count,
    which the mass fit had already spent, and is what :func:`lone_peak_reason`
    takes as a second observation. A row a reference list names is not asked:
    a cap on the compound's composition (``formula_shape.exempt``). A row only
    the target library names is, as the search's are.

    Fails open on a row whose channels were never recorded, as the lone-peak
    rule does.

    :param row: A committed monoisotopic row.
    :param lines: Its committed isotopologue rows (:func:`isotope_lines`).
    :param context: The run's chemistry context; None asks nothing.
    :return: The reason, or None where the row meets no prior of the context
        or something corroborates it.
    """
    if context is None or not _asked(REASON_CONTEXT_PRIOR, row):
        return None
    met = context.priors_met(row.get("assigned_formula"))
    if not met:
        return None
    cross_channel = _provenance(row).get("cross_channel")
    if not isinstance(cross_channel, dict) or not isinstance(
        cross_channel.get("channels"), list
    ):
        return None
    if is_corroborated(row) or series_anchor(row) is not None:
        return None
    unseen = [
        prior
        for prior in met
        if not any(
            follows_its_owner(line)
            and names_element(line.get("isotope_label"), PRIOR_ELEMENT[prior])
            for line in lines
        )
    ]
    if not unseen:
        return None
    shapes = " and ".join(_PRIOR_WORDS[prior] for prior in unseen)
    own = " or ".join("34S" if prior == PRIOR_SULFUR else "15N" for prior in unseen)
    return _reason(
        REASON_CONTEXT_PRIOR,
        f"{row.get('assigned_formula')} {shapes}, which the {context.label.lower()} "
        f"context holds only on corroboration: {no_second_channel(row)}, no series "
        f"of its batch anchors it, and no {own} line of its own is committed with it",
        caps=True,
    )


def _asked(rule: str, row: dict) -> bool:
    """Whether a formula-shape cap asks a search or Stage A row (``exempt``)."""
    return row.get("source") in (SOURCE_UNTARGETED, SOURCE_DATABASE) and not exempt(
        rule, list_named=named_by_a_list(row)
    )


def _hill(counts: dict[str, int]) -> str:
    """A formula's counts in Hill order: carbon, hydrogen, then the rest."""
    order = ["C", "H"] if counts.get("C") else []
    order += sorted(element for element in counts if element not in order)
    return "".join(
        f"{element}{counts[element] if counts[element] > 1 else ''}"
        for element in order
        if counts.get(element)
    )


def skeleton_reading(
    formula: str | None, context: ChemistryContext | None
) -> dict | None:
    """How the carbon skeleton of a formula's organonitrate groups changed it.

    Step 3.6's rider: where a run reads the skeleton
    (``profiles.nox_skeleton_applies``), the context's windows and the
    implausibility signatures judge it beside the formula, and a reading
    either one admits only on the skeleton is one the skeleton changed.

    :param formula: The neutral formula.
    :param context: The run's chemistry context.
    :return: ``groups`` (how many groups the windows needed taken off, 0 where
        the formula passed them as it is), ``skeleton`` (the skeleton they
        passed, or None), ``spared`` (the signatures only the skeleton
        spares); None where the skeleton changed nothing.
    """
    counts = element_counts(formula or "")
    if not counts or context is None:
        return None
    groups = context_skeleton_groups(counts, context.ratio_windows()) or 0
    spared = skeleton_spared_signatures(formula)
    if not groups and not spared:
        return None
    skeleton = None
    if groups:
        nitrogen = counts.get("N", 0)
        skeleton = next(
            _hill(reading)
            for reading in nox_skeletons(counts)
            if nitrogen - reading.get("N", 0) == groups
        )
    return {"groups": groups, "skeleton": skeleton, "spared": list(spared)}


def nox_skeleton_reason(
    row: dict, context: ChemistryContext | None, nox_skeleton: bool
) -> dict | None:
    """The row stands on the carbon skeleton of its organonitrate groups.

    An -ONO2 or -NO2 group adds a nitrogen, two oxygens and one
    ring-or-double-bond to its skeleton, so a dinitrate, a trinitrate or a
    nitroaromatic fails windows written for CHO skeletons. Where the run reads
    the skeleton, such a formula is searched, and a row whose outcome the
    skeleton changed - the context's windows admit it only on the skeleton, or
    an implausibility signature is spared only there - is a candidate at most:
    the reading widens what the run commits, not what it stands behind. On
    the reference engine's NOx-chemistry nitrate batch, the 59 rows its own
    skeleton reading admitted were all judged right at that tier.

    Asks the formula search's rows and the target library's; a row a
    reference list names is spared, a cap on the compound's composition
    (``formula_shape.exempt``). The windows grade every formula of the run
    (``ResolvedProfile.graded``), so a target's skeleton changes its outcome
    as a search reading's does.

    :param row: A committed monoisotopic row.
    :param context: The run's chemistry context.
    :param nox_skeleton: Whether the run reads the skeleton.
    :return: The reason, or None where the run does not read it or it changed
        nothing about the row.
    """
    if not nox_skeleton or not _asked(REASON_NOX_SKELETON, row):
        return None
    reading = skeleton_reading(row.get("assigned_formula"), context)
    if reading is None:
        return None
    said = []
    if reading["groups"]:
        groups = reading["groups"]
        said.append(
            f"passes the {context.label.lower()} context's windows only as the "
            f"carbon skeleton of its {_count_word(groups)} organonitrate "
            f"{'group' if groups == 1 else 'groups'}, {reading['skeleton']}"
        )
    if reading["spared"]:
        names = " and ".join(name.replace("_", " ") for name in reading["spared"])
        said.append(f"is spared the {names} signature only on that skeleton")
    return _reason(
        REASON_NOX_SKELETON,
        f"{row.get('assigned_formula')} {', and '.join(said)}: a reading the "
        "skeleton admits is a candidate at most",
        caps=True,
    )


def _halogens_of(ion: str) -> list[str]:
    """The halogens of :data:`M2_HALOGENS` an ion carries, in its order."""
    counts = element_counts(ion.rstrip("+-")) or {}
    return [element for element in M2_HALOGENS if counts.get(element)]


def _m2_line(mzs: np.ndarray, shares: np.ndarray) -> int | None:
    """The ion's own M+2 line: its tallest predicted line two mass units up."""
    base = float(mzs[0])
    best = None
    for index in range(1, len(mzs)):
        if round(float(mzs[index]) - base) == 2 and (
            best is None or shares[index] > shares[best]
        ):
            best = index
    return best


def _halogen_m2(
    ion: str, mzs: np.ndarray, shares: np.ndarray, gate: LineGate
) -> tuple[int | None, bool]:
    """The ion's own M+2 line its halogen asks whatever the gate says.

    On a TOF a bromine or chlorine ion's (``tof_m2``), past the S/N gate and
    the list's floor. Elsewhere a bromine ion's, its 81Br line at 97 % of its
    own, past the S/N gate but where the list could hold it (``bromine_m2``
    on a line the S/N gate alone would have left, where the gate asks so):
    it can be read wherever the row's own line is,
    and a gate set for faint lines would leave a bromide at that gate's S/N
    or under it with no line of its pattern asked.

    :return: The line's index, or None; and whether it is a TOF's.
    """
    halogens = _halogens_of(ion)
    if gate.tof and halogens:
        return _m2_line(mzs, shares), True
    if gate.bromine_m2 and "Br" in halogens:
        return _m2_line(mzs, shares), False
    return None, False


def expected_lines(
    row: dict,
    spectrum: SpectrumLines,
    gate: LineGate,
    *,
    resolution: Callable[[float], float] | None = None,
    artifact_peak_ids: frozenset[str] = frozenset(),
    owner_of: Callable[[str], dict | None] | None = None,
) -> dict | None:
    """The lines of a row's envelope the spectrum should show, and what it holds.

    The envelope is the one the claims read (:func:`predicted_envelope`), a line per
    peak the file resolves. A line is asked where the fit's detectability gate would
    charge its absence: its expected signal-to-noise, the row's peak's times its
    share, at or above the gate's ``detect_snr``, or, on a peak the file records no
    signal-to-noise for, a share of at least its ``rel_detect_no_snr``; and where
    the peak list could hold it, its predicted height at or above the list's floor
    near it (``line_reading.list_floor``), where the gate reads one. A halogen ion's
    own M+2 line is asked as :func:`_halogen_m2` says. Each asked line is read by
    ``line_reading.read_line``.

    :param row: A committed monoisotopic row.
    :param spectrum: The sample's peaks.
    :param gate: What the run asks lines at (:class:`LineGate`).
    :param resolution: The file's resolving power as a function of m/z, or None.
    :param artifact_peak_ids: The peaks the artifact pre-pass claimed.
    :param owner_of: Whose line a peak is, as ``line_reading.read_line`` takes it.
    :return: The record (:data:`PREDICTED_ENVELOPE`): the gate it asked at,
        the lines the list's floor left unasked (``under_list_floor``), and
        each line asked: its predicted m/z, share and signal-to-noise, and its
        ``state`` (``line_reading.read_line``); None where the ion predicts no
        line or the spectrum does not hold the row's own peak.
    """
    own_peak = str(row.get("sample_peak_id"))
    if not spectrum.holds(own_peak):
        return None
    ion = str(row.get("ion_formula") or "")
    envelope = predicted_envelope(ion, gate.abundance_floor, resolution)
    if envelope is None:
        return None
    mzs, shares, labels = envelope
    snr = spectrum.of(own_peak).snr
    if snr is not None and snr <= 0:
        snr = None
    m2, tof_m2 = _halogen_m2(ion, mzs, shares, gate)
    own_intensity = float(row.get("sample_peak_intensity") or 0.0)
    error = row.get("mz_error_ppm")
    finite = isinstance(error, (int, float)) and math.isfinite(float(error))
    shift_ppm = float(error) if finite else 0.0
    asked: list[dict] = []
    under_floor = 0
    for index in range(1, len(mzs)):
        share, line_mz = float(shares[index]), float(mzs[index])
        expected = None if snr is None else share * snr
        detectable = line_detectable(
            share,
            snr,
            detect_snr=gate.detect_snr,
            rel_detect_no_snr=gate.rel_detect_no_snr,
        )
        if index != m2 and not detectable:
            continue
        if not (index == m2 and tof_m2) and under_list_floor(
            spectrum, gate, line_mz, share * own_intensity, own_peak
        ):
            under_floor += 1
            continue
        entry: dict = {
            "line": str(labels[index]),
            "predicted_mz": round(line_mz, 6),
            "predicted_share": round(share, 6),
        }
        if expected is not None:
            entry["expected_snr"] = round(expected, 2)
        if index == m2 and (tof_m2 or not detectable):
            entry["tof_m2" if tof_m2 else "bromine_m2"] = True
        entry.update(
            read_line(
                spectrum,
                line_mz,
                share=share,
                shift_ppm=shift_ppm,
                tolerance_ppm=gate.mz_tolerance_ppm,
                own_peak=own_peak,
                own_intensity=own_intensity,
                artifact_peak_ids=artifact_peak_ids,
                width_window=gate.width_window,
                owner_of=owner_of,
            )
        )
        asked.append(entry)
    return {
        "snr": None if snr is None else round(snr, 2),
        "detect_snr": None if snr is None else gate.detect_snr,
        "asks_share": round(
            gate.rel_detect_no_snr if snr is None else gate.detect_snr / snr, 6
        ),
        "under_list_floor": under_floor,
        "lines": asked,
    }


def _percent(value: float) -> str:
    """A share as a percentage, finer where it is under one."""
    return f"{value:.1%}" if value >= 0.01 else f"{value:.2%}"


def absent_line_reason(
    row: dict, record: dict | None, *, detect_from: str = DETECT_DEFAULT
) -> dict | None:
    """A line the spectrum should have shown is not there (step 3.4e).

    Asked of every committed monoisotopic row, whoever named its formula: the
    statement is about the spectrum. No second channel and no list lifts it:
    a second channel says the neutral is in the sample, and cannot put a
    bromine line into a spectrum that lacks one. A line the window holds no
    peak of is absent; one only an artifact's peak sits on, or one beyond the
    m/z the spectrum measured, is untestable and takes nothing.

    Names the tallest absent line, with its predicted share and the share the
    gate asked lines from, and carries them beside the sentence.

    :param row: A committed monoisotopic row.
    :param record: What :func:`expected_lines` read for it, or None.
    :param detect_from: Where the gate's threshold came from
        (``line_reading.detect_threshold``).
    Where no asked line is absent and some could not be read, the reason is
    :data:`REASON_UNREAD_LINE`, which names them and caps nothing.

    :return: The reason, or None where every asked line is found.
    """
    asked = (record or {}).get("lines") or []
    absent = [line for line in asked if line.get("state") == LINE_ABSENT]
    if not absent:
        unread = [line for line in asked if line.get("state") == LINE_UNTESTABLE]
        if not unread:
            return None
        unread.sort(key=lambda line: -float(line["predicted_share"]))
        more = f"; and {len(unread) - 3} more" if len(unread) > 3 else ""
        return {
            **_reason(
                REASON_UNREAD_LINE,
                "; ".join(unread_line_detail(line) for line in unread[:3]) + more,
                caps=False,
            ),
            "lines": [line["line"] for line in unread],
        }
    absent.sort(key=lambda line: -float(line["predicted_share"]))
    lead = absent[0]
    share = float(lead["predicted_share"])
    asks = float(record["asks_share"])
    detail = (
        f"its {lead['line']} line, predicted at m/z {lead['predicted_mz']:.4f} at "
        f"{_percent(share)} of its own line, is not in the spectrum"
    )
    if lead.get("tof_m2"):
        halogens = " and ".join(
            M2_HALOGENS[element]
            for element in _halogens_of(str(row.get("ion_formula") or ""))
        )
        detail += f", and on a TOF a {halogens} reading must show its own M+2 line"
    elif lead.get("bromine_m2"):
        detail += (
            ", and a bromine reading must show its own 81Br line, predicted nearly "
            "as tall as its own, wherever the peak list could hold it"
        )
    elif record.get("snr") is None:
        detail += (
            ", where the file records no signal-to-noise for this peak and the gate "
            f"asks for every line from {_percent(asks)} of its own up"
        )
    else:
        source = (
            "the file's own detection curve"
            if detect_from == DETECT_FROM_CURVE
            else "the default"
        )
        detail += (
            f", where at this peak's signal-to-noise of {float(record['snr']):.0f} "
            f"the gate asks for every line from {_percent(asks)} of its own up (an "
            f"expected signal-to-noise of {float(record['detect_snr']):g}, {source})"
        )
    others = absent[1:]
    if others:
        named = ", ".join(str(line["line"]) for line in others[:3])
        more = ", ..." if len(others) > 3 else ""
        detail += (
            f"; nor {'is' if len(others) == 1 else 'are'} {_count_word(len(others))} "
            f"more of its lines the gate asks for ({named}{more})"
        )
    return {
        **_reason(REASON_ABSENT_LINE, detail, caps=True),
        "line": lead["line"],
        "line_mz": lead["predicted_mz"],
        "predicted_share": lead["predicted_share"],
        "asks_share": record["asks_share"],
        "absent": len(absent),
    }


def ask_absent_line(
    row: dict,
    spectrum: SpectrumLines,
    gate: LineGate,
    *,
    resolution: Callable[[float], float] | None = None,
    artifact_peak_ids: frozenset[str] = frozenset(),
    owner_of: Callable[[str], dict | None] | None = None,
) -> tuple[dict | None, dict | None]:
    """Ask one monoisotopic row whether the spectrum holds its expected lines.

    Records what was asked on the row (:data:`PREDICTED_ENVELOPE`) and leaves
    its tier and its other reasons to the caller: the tiering pass for the
    rows a run commits, the curation path for a hand assignment.

    :param row: A committed monoisotopic row.
    :param spectrum: The sample's peaks.
    :param gate: What the run asks lines at.
    :param resolution: The file's resolving power as a function of m/z, or None.
    :param artifact_peak_ids: The peaks the artifact pre-pass claimed.
    :param owner_of: As :func:`expected_lines` takes it: the tiering pass's
        own rows only, never a rival or a hand assignment.
    :return: What :func:`expected_lines` read, and the reason
        (:func:`absent_line_reason`); each None where there is none.
    """
    expected = expected_lines(
        row,
        spectrum,
        gate,
        resolution=resolution,
        artifact_peak_ids=artifact_peak_ids,
        owner_of=owner_of,
    )
    if expected is not None:
        _provenance(row)[PREDICTED_ENVELOPE] = expected
    return expected, absent_line_reason(row, expected, detect_from=gate.detect_from)


def _lopsided(ratio: float) -> float:
    """A height ratio as the smaller line over the taller, in (0, 1]."""
    ratio = float(ratio)
    return ratio if ratio <= 1.0 else 1.0 / ratio


def _bimodality_margin(sigmas: float, ratio: float) -> float:
    """How far past turning into two peaks two Gaussian lines are.

    Two Gaussians of one standard deviation, ``sigmas`` of it apart, sum to a
    curve with two maxima exactly where ``sigmas`` exceeds 2 and

        sigmas * s / 2 - 2 ln((sigmas + s) / 2),  s = sqrt(sigmas**2 - 4),

    exceeds ``|ln ratio|``, the log of their height ratio (Robertson and
    Fryer 1969; Schilling, Watkins and Watkins 2002). At equal heights that
    is any separation over 2 standard deviations. The left side grows with
    the separation, its derivative being ``s``, so the difference is
    positive past the one separation where the pair turns bimodal and
    negative short of it.

    :param sigmas: The lines' distance, in their standard deviations.
    :param ratio: The smaller line's height over the taller's, in (0, 1].
    :return: The difference, positive for two maxima; -inf at or under 2.
    """
    if sigmas <= 2.0:
        return -math.inf
    s = math.sqrt(sigmas * sigmas - 4.0)
    return sigmas * s / 2.0 - 2.0 * math.log((sigmas + s) / 2.0) + math.log(ratio)


def separated(widths: float, ratio: float) -> bool:
    """Whether two lines show as two peaks: the bimodality criterion.

    Two lines of one shape, one width at half maximum, show as two peaks
    only once their sum has two maxima. Short of that the sum is one peak
    with a shoulder, whatever a fit of it reports: its centroid lies between
    the two lines and its height holds some of both. Where that separation
    lies depends on the heights (:func:`critical_separation`); the lines are
    read as Gaussians.

    :param widths: Their distance, in full widths at half maximum.
    :param ratio: One's height over the other's, either way round.
    :return: True where the sum of the two has two maxima.
    """
    return _bimodality_margin(widths * FWHM_IN_SIGMA, _lopsided(ratio)) > 0.0


def critical_separation(ratio: float) -> float:
    """The distance at which two lines turn into two peaks, in widths.

    Equal heights at 2 standard deviations, 0.85 widths at half maximum (1.70
    half widths); a pair at 1:50 at 1.65 widths; and the further apart the
    heights, the further: a small line on a tall one's flank is a shoulder
    until it stands well clear of it. Found by bisection on
    :func:`_bimodality_margin`, which rises with the distance.

    :param ratio: One line's height over the other's, either way round,
        greater than zero.
    :return: The distance in full widths at half maximum.
    """
    lopsided = _lopsided(ratio)
    low, high = 2.0, 4.0 + 2.0 * math.sqrt(-math.log(lopsided))
    for _ in range(64):
        middle = (low + high) / 2.0
        if _bimodality_margin(middle, lopsided) > 0.0:
            high = middle
        else:
            low = middle
    return high / FWHM_IN_SIGMA


def separation_reach(spectrum: SpectrumLines) -> float:
    """How far, in widths, a peak of this spectrum can be from one it merges with.

    The criterion at the most lopsided pair the spectrum holds, its least
    intense peak beside its most intense: no two of its peaks further apart
    than this can fail to show as two.

    :param spectrum: The sample's peaks.
    :return: The distance in full widths at half maximum; 0 for a spectrum
        with no peak of any height.
    """
    span = spectrum.intensity_span()
    return 0.0 if span is None else critical_separation(span[0] / span[1])


def _significant(value: float, digits: int = 4) -> float:
    return float(f"{value:.{digits}g}")


def peak_separation(
    peak_id,
    spectrum: SpectrumLines,
    *,
    reach_fwhm: float,
    envelope_mzs: Sequence[float] = (),
    line_window_ppm: float = 0.0,
) -> dict | None:
    """How the instrument separated one peak from the peaks beside it.

    The width is the one the file's own resolving power gives at the peak's
    m/z (``SpectrumLines.fwhm_ppm``), what detection fitted the file's lines
    to, and every other peak of the spectrum at least
    :data:`NEIGHBOUR_HEIGHT_FLOOR` of its height is asked against it
    (:func:`separated`): a source's ion and a peak nothing explains merge
    with it as surely as a committed one. A taller neighbour always counts, a
    shorter one from 0.3 of the peak's height: a smaller shoulder moves the
    peak's maximum by about its own mass error. A peak within the run's
    match window of one of the row's own predicted lines is not asked, since
    the envelope is one ion's and the fit scored its lines together.

    :param peak_id: The peak.
    :param spectrum: The sample's peaks, with their widths.
    :param reach_fwhm: How far to look (:func:`separation_reach`).
    :param envelope_mzs: The row's own predicted lines, its own line left out.
    :param line_window_ppm: The run's match window about each of those.
    :return: The record (:data:`PEAK_SEPARATION`): the width read, whether
        the peak is separated from every neighbour that counts, how many of
        those it is not separated from, and the nearest of them, in widths,
        with its height against the peak's and the distance the two would
        need; None where the spectrum does not hold the peak, the peak has no
        height, or the file gives no width at its m/z.
    """
    read = spectrum.peak(peak_id)
    if read is None:
        return None
    mz, height = read
    fwhm_ppm = spectrum.fwhm_ppm(mz)
    if fwhm_ppm is None or height <= 0:
        return None
    width = mz * fwhm_ppm * 1e-6
    merged: list[tuple[float, str, float, float]] = []
    for other_id, other_mz, other_height in spectrum.around(mz, reach_fwhm * width):
        ratio = other_height / height
        # Under the floor, a peak with no height among them, no neighbour.
        if other_id == str(peak_id) or ratio < NEIGHBOUR_HEIGHT_FLOOR:
            continue
        if any(
            abs(other_mz - line) <= line * line_window_ppm * 1e-6
            for line in envelope_mzs
        ):
            continue
        widths = abs(other_mz - mz) / width
        if not separated(widths, ratio):
            merged.append((widths, other_id, other_mz, ratio))
    record: dict = {
        "fwhm_ppm": round(fwhm_ppm, 3),
        "separated": not merged,
        "unseparated": len(merged),
    }
    if merged:
        widths, other_id, other_mz, ratio = min(merged)
        record["neighbour"] = {
            "peak_id": other_id,
            "mz": round(other_mz, 6),
            "widths": round(widths, 3),
            "height_ratio": _significant(ratio),
            "critical_widths": round(critical_separation(ratio), 3),
        }
    return record


def _height_against(ratio: float) -> str:
    """A neighbour's height against the peak's, as a reason words it."""
    if ratio >= 1.0:
        return f"{ratio:.1f} times as tall"
    return f"at {_percent(ratio)} of its height"


def unresolved_peak_reason(
    row: dict,
    record: dict | None,
    *,
    separated_through: Sequence[str] = (),
    unseparated_through: Sequence[str] = (),
) -> dict | None:
    """The instrument did not separate the row's peak from a neighbour's.

    A centroid and a height read off two lines the instrument did not
    separate carry neither the mass nor the intensity the fit scored, and
    nothing in the evidence bands can know. Asked of every committed
    monoisotopic row, whoever named its formula: a list naming the compound
    says what the peak may be, not that its mass was measured, and a series
    of the batch says the formula has homologues. One escape:
    a second channel of the run committing the neutral on a peak the
    instrument did separate, read by the same test, whose mass and height
    were measured. A partner the instrument did not separate either is no
    escape: it corroborates a mass it did not measure. A shorter neighbour
    counts only from 0.3 of the peak's height (:data:`NEIGHBOUR_HEIGHT_FLOOR`),
    so the taller line of a lopsided pair keeps its tier, and as a partner
    lifts one.

    Names the nearest such neighbour, its distance and height against the
    peak's and the distance the pair would need, and carries them beside the
    sentence.

    :param row: A committed monoisotopic row.
    :param record: What :func:`peak_separation` read for its peak, or None.
    :param separated_through: The run's other channels committing its
        neutral on a separated peak.
    :param unseparated_through: Those committing it on a peak the instrument
        did not separate either.
    :return: The reason, or None where the peak is separated, could not be
        read, or a separated partner commits the neutral.
    """
    if not record or record.get("separated") is not False or separated_through:
        return None
    neighbour = record["neighbour"]
    ratio = float(neighbour["height_ratio"])
    detail = (
        f"its peak sits {float(neighbour['widths']):.2f} widths from a peak at m/z "
        f"{float(neighbour['mz']):.4f} {_height_against(ratio)}, short of the "
        f"{float(neighbour['critical_widths']):.2f} widths two lines of these "
        "heights need to show as two peaks: the instrument did not separate "
        "them, so neither the peak's mass nor its height is the ion's own"
    )
    others = int(record.get("unseparated") or 1) - 1
    if others:
        detail += (
            f"; nor {'is' if others == 1 else 'are'} {_count_word(others)} more "
            f"{'peak' if others == 1 else 'peaks'} beside it"
        )
    if unseparated_through:
        one = len(unseparated_through) == 1
        detail += (
            f"; {row.get('assigned_formula')} is also committed through "
            f"{', '.join(unseparated_through)}, on "
            f"{'a peak' if one else 'peaks'} the instrument did not separate either"
        )
    return {
        **_reason(REASON_UNRESOLVED_PEAK, detail, caps=True),
        "neighbour_peak_id": neighbour["peak_id"],
        "neighbour_mz": neighbour["mz"],
        "widths": neighbour["widths"],
        "height_ratio": neighbour["height_ratio"],
        "critical_widths": neighbour["critical_widths"],
        "unseparated": record.get("unseparated"),
    }


def held_for_its_one_peak(row: dict) -> bool:
    """Whether one peak being all that saw a row is all that holds it at candidate.

    Read off the reasons :func:`apply_tiering` left: every pass that lowers a
    tier leaves one that caps, and a row its evidence put under the top band
    names the band. A neighbour held so is one whose line may be committed as a
    compound of its own, which is exactly what a claim reads back as its line.

    :param row: A committed monoisotopic row, after :func:`apply_tiering`.
    :return: True where the lone-peak rule is the only thing holding the row
        under ``assigned``.
    """
    if row.get("tier") != TIER_CANDIDATE:
        return False
    holding = {
        reason.get("rule")
        for reason in _provenance(row).get("tier_reasons") or []
        if reason.get("caps") or reason.get("rule") == REASON_EVIDENCE_BAND
    }
    return holding == {REASON_LONE_PEAK}


def second_line_reason(lines: Sequence[dict]) -> dict | None:
    """The lines of its own isotope pattern a row keeps its tier on.

    :param lines: The row's committed isotopologue rows.
    :return: The reason naming them, or None where none counts.
    """
    seen = [line for line in lines if follows_its_owner(line)]
    if not seen:
        return None
    named = [
        f"{line.get('isotope_label') or 'an isotope'} at m/z {_mz(line):.4f}"
        for line in seen[:3]
    ]
    if len(seen) == 1:
        detail = (
            f"a second line of its isotope pattern is committed with it, {named[0]}"
        )
    else:
        more = ", ..." if len(seen) > 3 else ""
        detail = (
            f"{_count_word(len(seen))} other lines of its isotope pattern are "
            f"committed with it ({', '.join(named)}{more})"
        )
    return _reason(REASON_SECOND_LINE, detail, caps=False)


def series_anchor_reason(row: dict) -> dict | None:
    """The homologous series a row keeps its tier on.

    :param row: A committed monoisotopic row.
    :return: The reason naming the unit and the assigned homologue its chain
        starts at, or None where no series anchors the row.
    """
    block = series_anchor(row)
    if block is None:
        return None
    unit = block.get("unit") or "repeat unit"
    root = block.get("root_formula")
    depth = block.get("depth")
    if not root or not isinstance(depth, int) or depth < 1:
        return _reason(
            REASON_SERIES_ANCHOR,
            f"a homologous series of its batch anchors it, in {unit}",
            caps=False,
        )
    steps = "one" if depth == 1 else _count_word(depth)
    heavier = "heavier" if block.get("step") == 1 else "lighter"
    return _reason(
        REASON_SERIES_ANCHOR,
        f"a homologous series of its batch anchors it: {steps} {unit} {heavier} "
        f"than {root}, which the batch holds at assigned",
        caps=False,
    )


def on_a_list_reason(row: dict) -> dict | None:
    """The reference list a Stage A row was matched from, which the search did
    not elect. None on a row only the target library names, which a user wrote
    and which can hold anything (MAS-885, MAS-1250).

    :param row: A committed monoisotopic row.
    :return: The reason, or None for a row no reference list names.
    """
    if row.get("source") != SOURCE_DATABASE:
        return None
    if is_target_library_row(row) and not named_by_a_list(row):
        return None
    names = [
        str(identity.get("name"))
        for identity in _provenance(row).get("reference_identities") or []
        if isinstance(identity, dict) and identity.get("name")
    ]
    named = ""
    if len(names) == 1:
        named = f", as {names[0]}"
    elif names:
        named = f", as {names[0]} and {len(names) - 1} more"
    detail = f"matched from a reference list{named}"
    return _reason(REASON_ON_A_LIST, detail, caps=False)


def envelope_neighbours(
    m0_rows: list[dict],
    *,
    mz_tolerance_ppm: float,
    abundance_floor: float,
    resolution: Callable[[float], float] | None = None,
) -> dict[str, dict]:
    """Which committed rows sit on a line another committed row predicts.

    Decision 11's rider. Two committed readings a mass apart that is exactly one
    of the first one's isotope spacings are not independent claims: the second
    peak is the line the first one's envelope already accounts for, and
    committing a compound on it says the spectrum holds two things where the
    evidence holds one.

    The envelope has to be predicted here rather than read off the ledger. A
    predicted line that landed on a peak ANOTHER reading had already claimed
    never became an isotopologue row - peaks are claimed once - so by the time
    the ledger exists the collision is exactly the thing that was dropped.

    Height is what makes the rule a rule rather than a mass coincidence. A
    spectrum is dense enough that some committed peak sits one 13C spacing above
    another most of the time; what distinguishes an isotope line from a compound is
    that the line is no taller than its prediction. Without that test the
    rule takes more rows the reference confirms than rows it does not: on the
    step 2.3 ledgers it flags 342 of set B's rows and 203 are confirmed.

    :param m0_rows: The run's committed monoisotopic rows.
    :param mz_tolerance_ppm: The matcher's own window, so a line this claims
        would have been claimed by the targeted matcher too.
    :param abundance_floor: How deep an envelope is predicted, relative to the
        ion's own line - the run's own floor.
    :param resolution: The file's resolving power as a function of m/z, or None
        where the run could read none; with it a line is one peak of the file
        (:func:`predicted_envelope`).
    :return: Peak assignment id -> the neighbour and line explaining it.
    """
    ordered = sorted(m0_rows, key=lambda row: float(row.get("sample_peak_mz") or 0.0))
    mzs = [float(row.get("sample_peak_mz") or 0.0) for row in ordered]
    found: dict[str, dict] = {}
    for owner in ordered:
        # Only a reading the run stands behind predicts lines that can take
        # another row's tier. The line's height comes from the owner's formula -
        # its carbon count, its halogens - and a formula below assignability is
        # one whose envelope the run itself does not believe. Measured on the
        # gate before this condition, those owners took 52 of the rule's 218
        # rows and were wrong on 4 of them, the rule's worst precision by owner
        # tier (assigned owners: 1 of 76). Read under the mass gate's ceiling,
        # the one cap that can take an owner under candidate, so the rule reads
        # the owner the same before and after that gate's cap.
        if tier_under_ceiling(owner) not in (TIER_ASSIGNED, TIER_CANDIDATE):
            continue
        owner_intensity = float(owner.get("sample_peak_intensity") or 0.0)
        if owner_intensity <= 0:
            continue
        envelope = predicted_envelope(
            owner.get("ion_formula"), abundance_floor, resolution
        )
        if envelope is None:
            continue
        predicted_mzs, shares, labels = envelope
        for index in range(1, len(predicted_mzs)):
            line_mz = float(predicted_mzs[index])
            share = float(shares[index])
            window = line_mz * mz_tolerance_ppm * 1e-6
            low = bisect.bisect_left(mzs, line_mz - window)
            high = bisect.bisect_right(mzs, line_mz + window)
            for candidate in ordered[low:high]:
                # A reading is never its own isotope line. Nothing in THIS module
                # makes that true: it holds because every substitution the
                # predictor returns adds mass, so a line cannot land back on the
                # peak it was predicted from - a fact of `predict_isotopes` two
                # modules away, and the reason to state it here rather than rely
                # on it. Keyed on the peak so that two rows committed on ONE
                # peak, which an imported ledger may hold, are also not read as
                # each other's line.
                if candidate.get("sample_peak_id") == owner.get("sample_peak_id"):
                    continue
                key = str(candidate.get("peak_assignment_id"))
                if key in found:
                    continue
                intensity = float(candidate.get("sample_peak_intensity") or 0.0)
                if not height_within(
                    intensity,
                    owner_intensity * share,
                    at_most=ENVELOPE_HEIGHT_TOLERANCE,
                ):
                    continue
                found[key] = {
                    "neighbour": str(owner.get("peak_assignment_id")),
                    "neighbour_formula": owner.get("assigned_formula"),
                    "line": labels[index],
                    "line_mz": round(line_mz, 6),
                    "predicted_share": round(share, 6),
                }
    return found


@envelope_memo.memoised
def predicted_envelope(
    ion_formula,
    abundance_floor: float,
    resolution: Callable[[float], float] | None = None,
) -> tuple[np.ndarray, np.ndarray, list[str]] | None:
    """An ion's predicted lines, its own first, with heights relative to it.

    A line is a peak the file can resolve, as the envelope match predicts one
    (``line_model.predict_resolved_isotopes``): what both rules that read
    this compare with a line is one measured peak. On a TOF the neighbour's
    peak one mass unit up holds its 13C, 15N, 2H and 17O lines, and read
    against the 13C line alone it sits over the line's share and off its mass:
    by 6% for C10H16NO3+, and for C2H9N4O2+, two carbons and four nitrogens,
    by over 70% and 20 ppm at a resolving power of 5000.

    :param ion_formula: The ion, its charge last (``C6H13O6+``,
        ``C6H14O6++``).
    :param abundance_floor: How deep to predict, relative to the ion's own line.
    :param resolution: The file's resolving power as a function of m/z, or None,
        which predicts one line per isotopologue.
    :return: The lines' m/z, relative heights and labels, or None for an ion
        with nothing beyond its own line, or none the predictor can read.
    """
    ion = str(ion_formula or "").strip()
    charge = ion_charge(ion)
    if charge is None or len(ion.rstrip("+-")) < 1:
        return None
    try:
        # Predicted at the ion's own charge, its sign once per charge: the
        # lines of a doubly charged ion sit half a unit apart.
        mzs, intensities, labels = predict_resolved_isotopes(
            ion.rstrip("+-"), charge, abundance_floor, resolution
        )
    except Exception:  # noqa: BLE001 - an unpredictable ion predicts nothing
        return None
    if mzs.size < 2:
        return None
    mzs, intensities, labels = anchor_on_monoisotopic(mzs, intensities, labels)
    base = float(intensities[0])
    if base <= 0:
        return None
    return mzs, intensities / base, labels


def envelope_reason(row: dict, on_a_neighbours_line: dict[str, dict]) -> dict | None:
    """The peak is a line a committed neighbour's envelope already accounts for.

    Carries the neighbour and the line beside the sentence, which is what
    :func:`find_envelope_claims` reads the row's claim off.
    """
    hit = on_a_neighbours_line.get(str(row.get("peak_assignment_id")))
    if not hit:
        return None
    return {
        **_reason(
            REASON_ENVELOPE_NEIGHBOUR,
            f"this peak is the {hit['line']} line of {hit['neighbour_formula']}, "
            f"predicted at {hit['predicted_share']:.1%} of that reading's own line "
            "and tall enough here to account for the peak outright",
            caps=True,
        ),
        "neighbour": hit["neighbour"],
        "line": hit["line"],
        "line_mz": hit["line_mz"],
        "predicted_share": hit["predicted_share"],
    }


def implausibility_reasons(row: dict, nox_skeleton: bool = False) -> list[dict]:
    """The named shapes of a formula that fits a mass and not a chemistry.

    A row a reference list names is exempt: every signature is a cap on the
    compound's composition, and a list's name is a peer-reviewed identity
    rather than a mass fit (``formula_shape.exempt``). A row only the target
    library names is asked, as the search's are: a target can hold anything
    (MAS-885). The library leaves this check to its caller, because a
    signature is a function of the formula alone and who named it belongs to
    the row. Where the signatures reached Stage A rows on the gate: carbon-free
    on trisulfur and on the bromine of the dibromide reagent ion, which took 7
    assigned rows the reference confirms none of, and the oxygen lattice on
    peroxyacetyl nitrate, a species these sources are built to see.

    With ``nox_skeleton`` (step 3.6) a signature counts only where the carbon
    skeleton of the formula's organonitrate groups carries it too; one only
    the skeleton spares is :func:`nox_skeleton_reason`'s to name.
    """
    list_named = named_by_a_list(row)
    return [
        _reason(
            signature,
            f"{row.get('assigned_formula')} carries the {signature.replace('_', ' ')} "
            "signature of a formula arrived at by mass rather than by chemistry",
            caps=True,
        )
        for signature in implausible_signatures(
            row.get("assigned_formula"), nox_skeleton=nox_skeleton
        )
        if not exempt(signature, list_named=list_named)
    ]


def in_source_fragment_reason(row: dict) -> dict | None:
    """The heavier ion a row's peak may be the in-source fragment of.

    Read off the cross-channel pass's record (``in_source_fragment_of``), whose
    first entry is the brightest such ion. A grouping, not evidence: the reason
    never caps, and it is not what a row keeps its tier on.

    :param row: A committed monoisotopic row.
    :return: The reason, or None where the row is in no such pair.
    """
    found = (_provenance(row).get("cross_channel") or {}).get(IN_SOURCE_FRAGMENT_OF)
    if not isinstance(found, list) or not found or not isinstance(found[0], dict):
        return None
    first = found[0]
    parent = first.get("parent") or "another neutral"
    detail = (
        f"the run also commits {parent} through "
        f"{first.get('via') or 'the same channel'}, whose ion less "
        f"{first.get('loss') or 'a small neutral'} is this row's ion, so this "
        "peak may be that ion's in-source fragment rather than a compound of "
        "its own"
    )
    ratio = first.get("height_ratio")
    if isinstance(ratio, (int, float)) and math.isfinite(ratio):
        detail += f"; its peak is {ratio:.2g} times as tall as that one"
    others = len(found) - 1
    if others:
        detail += f"; {others} more such ion{'s' if others > 1 else ''}"
    return _reason(
        REASON_IN_SOURCE_FRAGMENT,
        detail + ". Recorded as a grouping, not weighed as evidence",
        caps=False,
    )


def standing_reasons(row: dict, lines: Sequence[dict] = ()) -> list[dict]:
    """Why a row that nothing capped holds the tier it holds.

    Never empty for a committed row, which is what makes "every committed row
    carries a reason" true rather than nearly true. The second observations come
    first - a second channel, a second line, a list - so a row at assigned
    names what saw it twice before what separated it from its rivals.

    :param row: A committed monoisotopic row.
    :param lines: Its committed isotopologue rows (:func:`isotope_lines`).
    """
    reasons: list[dict] = []
    channels = corroborating_channels(row)
    if channels >= CHANNELS_FOR_CORROBORATION:
        reasons.append(
            _reason(
                REASON_CORROBORATED,
                f"the same neutral is committed through {channels} of the run's "
                "ionization channels",
                caps=False,
            )
        )
    for reason in (
        second_line_reason(lines),
        series_anchor_reason(row),
        on_a_list_reason(row),
    ):
        if reason:
            reasons.append(reason)
    settled = (_provenance(row).get("cross_channel") or {}).get(SAME_ION_SETTLED)
    if isinstance(settled, dict):
        reasons.append(
            _reason(REASON_SAME_ION_SETTLED, settled_detail(row, settled), caps=False)
        )
    density = _provenance(row).get(CANDIDATE_DENSITY)
    if isinstance(density, int) and density < DENSITY_LIMIT:
        reasons.append(
            _reason(
                REASON_NO_CLOSE_RIVAL,
                # The density counts the formulas the run weighed against each
                # other, and another reading of this row's ion is not one of
                # them: it is the same measurement, which the evidence cannot
                # separate from the row by construction.
                "the evidence separates this ion from every other the run "
                "competed for the peak; which reading of the ion it is, the "
                "evidence cannot say"
                if isinstance(settled, dict)
                else "the evidence separates this formula from every other "
                "candidate the run competed for the peak",
                caps=False,
            )
        )
    if not reasons:
        reasons.append(
            _reason(
                REASON_NOT_MEASURED,
                "nothing this pass reads was recorded for this row - it holds "
                "the tier its evidence earned and nothing more is claimed",
                caps=False,
            )
        )
    return reasons


def peak_separations(
    m0_rows: Sequence[dict],
    lines: SpectrumLines | None,
    *,
    mz_tolerance_ppm: float,
    abundance_floor: float,
    resolution: Callable[[float], float] | None = None,
) -> dict[str, dict]:
    """How the instrument separated each committed monoisotopic row's peak.

    Records each read on its row (:data:`PEAK_SEPARATION`). A row's own
    predicted lines (:func:`predicted_envelope`) are no neighbours of its
    peak. They lie a mass unit or two from it, so they are predicted only for
    a peak that has a neighbour it is not separated from.

    :param m0_rows: The run's committed monoisotopic rows.
    :param lines: The sample's peaks, with their widths, or None.
    :param mz_tolerance_ppm: The run's match window.
    :param abundance_floor: The run's envelope floor.
    :param resolution: The file's resolving power, the envelope's lines are
        predicted at.
    :return: Row id -> its record, for the rows whose peak could be read;
        empty where the spectrum gives no widths.
    """
    if lines is None:
        return {}
    reach = separation_reach(lines)
    found: dict[str, dict] = {}
    for row in m0_rows:
        record = peak_separation(row.get("sample_peak_id"), lines, reach_fwhm=reach)
        if record is not None and not record["separated"]:
            envelope = predicted_envelope(
                row.get("ion_formula"), abundance_floor, resolution
            )
            if envelope is not None:
                record = peak_separation(
                    row.get("sample_peak_id"),
                    lines,
                    reach_fwhm=reach,
                    envelope_mzs=envelope[0][1:].tolist(),
                    line_window_ppm=mz_tolerance_ppm,
                )
        if record is not None:
            _provenance(row)[PEAK_SEPARATION] = record
            found[str(row.get("peak_assignment_id"))] = record
    return found


def separated_partners(
    m0_rows: Sequence[dict],
    separations: dict[str, dict],
    notation_by_id: dict[str, str],
    given_channels: frozenset[str] = frozenset(),
) -> dict[str, tuple[list[str], list[str]]]:
    """The other channels committing each row's neutral, by their separation.

    A partner is a committed monoisotopic row of the same neutral through
    another of the run's channels, as the cross-channel pass counts one
    (``cross_channel.channels_by_neutral``), and one the row counts
    (``uncounted_partners``); its peak is read by the same test as the
    row's (:func:`peak_separations`).

    :param m0_rows: The run's committed monoisotopic rows.
    :param separations: What :func:`peak_separations` read.
    :param notation_by_id: The run's mechanisms, by the id the rows carry.
    :param given_channels: The channels a batch decision reads through that
        the sample's spectrum did not open (``ResolvedProfile.given_channels``):
        no partner of a row through the sample's own channels, as the
        cross-channel pass counts none (MAS-1039).
    :return: Row id -> the channels committing its neutral on a separated
        peak, and those committing it only on peaks the instrument did not
        separate, each sorted; a row with no partner whose peak was read
        is left out.
    """
    readings: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for row in m0_rows:
        channel = notation_by_id.get(str(row.get("ionization_mechanism_id")))
        if channel:
            readings[formula_identity(row.get("assigned_formula"))].append(
                (channel, str(row.get("peak_assignment_id")))
            )
    found: dict[str, tuple[list[str], list[str]]] = {}
    for row in m0_rows:
        own = notation_by_id.get(str(row.get("ionization_mechanism_id")))
        left_out = uncounted_ids(row)
        by_channel: dict[str, bool] = {}
        for channel, partner_id in readings.get(
            formula_identity(row.get("assigned_formula")), ()
        ):
            record = separations.get(partner_id)
            if channel == own or record is None or partner_id in left_out:
                continue
            if channel in given_channels and own not in given_channels:
                continue
            by_channel[channel] = by_channel.get(channel, False) or record["separated"]
        if by_channel:
            found[str(row.get("peak_assignment_id"))] = (
                sorted(c for c, separate in by_channel.items() if separate),
                sorted(c for c, separate in by_channel.items() if not separate),
            )
    return found


def _cap(row: dict) -> bool:
    """Take a row's top tier, if it still has one. Never promotes."""
    if row.get("tier") != TIER_ASSIGNED:
        return False
    row["tier"] = TIER_CANDIDATE
    return True


def apply_tiering(
    assignments: Iterable[dict[str, Any]],
    *,
    mz_tolerance_ppm: float,
    abundance_floor: float,
    notation_by_id: dict[str, str] | None = None,
    tier_bands: dict[str, float] | None = None,
    resolution: Callable[[float], float] | None = None,
    lines: SpectrumLines | None = None,
    envelope_tolerance: EnvelopeTolerance | None = None,
    artifact_peak_ids: Iterable[str] = (),
    instrument_type: str | None = None,
    context: ChemistryContext | None = None,
    nox_skeleton: bool = False,
    given_channels: frozenset[str] = frozenset(),
    line_owner: Callable[[dict, str], dict | None] | None = None,
) -> dict:
    """Give every committed row its reasons, and cap the rows that earned it.

    Runs last, over the committed rows of both stages together, because three of
    the questions it asks - what else saw this neutral, whose envelope already
    predicts this peak, what the earlier passes decided - are properties of the
    finished ledger rather than of either stage. The fourth, which lines of its
    envelope the spectrum holds, is a property of the sample's peaks, which the
    pass reads where it is handed them.

    :param assignments: Every assignment of the run, mutated in place. Rows that
        commit no formula are left untouched.
    :param mz_tolerance_ppm: The run's own match window, for the envelope rule.
    :param abundance_floor: The run's own envelope floor, for the same rule.
    :param notation_by_id: The run's mechanisms, by the id the rows carry, for
        the rule that reads a row's channel. Without them no row names a channel.
    :param tier_bands: The run's evidence bands, ``assigned`` and ``candidate``,
        which a row under the top one names first (:func:`band_reason`). Without
        them no row names its band.
    :param resolution: The file's resolving power as a function of m/z, for the
        envelope rule's lines; None where the run could read none.
    :param lines: The sample's peaks, for the absent-line rule. Without them no
        row is asked which of its lines the spectrum holds.
    :param envelope_tolerance: The tolerance the run scored at, whose
        detectability threshold the absent-line rule asks lines from
        (``line_reading.detect_threshold``); None for the fit's default.
    :param artifact_peak_ids: The peaks the artifact pre-pass claimed, which
        the absent-line rule reads as no line and no absence.
    :param instrument_type: The run's instrument class; on a ``"tof"`` a
        bromine or chlorine reading must show its own M+2 line.
    :param context: The run's chemistry context, whose priors the
        context-prior rule asks (:func:`context_prior_reason`); None asks none.
    :param nox_skeleton: Whether the run reads the carbon skeleton of an
        organonitrate (:func:`nox_skeleton_reason`), which the implausibility
        signatures then read too.
    :param given_channels: As :func:`separated_partners` takes them.
    :param line_owner: The other committed neutral whose line a peak is, for
        a row (``shared_lines.line_owners``): a row's line found only on such
        peaks cannot be read. None passes no peak over.
    :return: What the run should record about this pass: its rule version, what
        each rule capped, and the thresholds it capped on - a tier is only
        comparable across runs together with the rules that produced it.
    """
    notation_by_id = notation_by_id or {}
    rows = list(assignments)
    committed = [row for row in rows if row.get("assigned_formula")]
    m0 = [row for row in committed if row.get("role") == ROLE_M0]
    gate = LineGate.at(
        mz_tolerance_ppm=mz_tolerance_ppm,
        abundance_floor=abundance_floor,
        envelope_tolerance=envelope_tolerance,
        instrument_type=instrument_type,
    )
    artifacts = frozenset(str(peak_id) for peak_id in artifact_peak_ids)
    asked = with_absent = untestable = 0
    separations = peak_separations(
        m0,
        lines,
        mz_tolerance_ppm=mz_tolerance_ppm,
        abundance_floor=abundance_floor,
        resolution=resolution,
    )
    partners = separated_partners(m0, separations, notation_by_id, given_channels)
    lifted = 0

    on_a_neighbours_line = envelope_neighbours(
        m0,
        mz_tolerance_ppm=mz_tolerance_ppm,
        abundance_floor=abundance_floor,
        resolution=resolution,
    )
    lines_of = isotope_lines(committed)

    capped_by_rule: dict[str, int] = {}
    # Owners whose tier THIS pass took, and owners an earlier pass had already
    # capped - kept apart so the run can say which of the two its isotopologue rows
    # followed.
    capped_here: set[str] = set()
    capped_earlier: set[str] = set()
    capped = 0
    under_band = 0
    in_source_fragment = 0

    for row in m0:
        own_lines = lines_of.get(str(row.get("peak_assignment_id")), [])
        expected, absent = _ask(row, lines, gate, resolution, artifacts, line_owner)
        if expected is not None:
            asked += 1
            untestable += sum(
                line["state"] == LINE_UNTESTABLE for line in expected["lines"]
            )
        reasons = earlier_reasons(row)
        with_absent += absent is not None and absent["caps"]
        row_id = str(row.get("peak_assignment_id"))
        separation = separations.get(row_id)
        separated_through, unseparated_through = partners.get(row_id, ((), ()))
        if separated_through or unseparated_through:
            cross_channel = _provenance(row).get("cross_channel")
            if isinstance(cross_channel, dict):
                cross_channel[SEPARATED_THROUGH] = list(separated_through)
        lifted += bool(
            separation and separation["separated"] is False and separated_through
        )
        for reason in (
            odd_electron_reason(row),
            oxygen_free_cluster_reason(row, notation_by_id),
            polyhalide_cluster_reason(row, notation_by_id),
            density_reason(row),
            lone_peak_reason(row, own_lines),
            no_line_read_reason(row, own_lines, expected, read=lines is not None),
            context_prior_reason(row, own_lines, context),
            nox_skeleton_reason(row, context, nox_skeleton),
            absent,
            unresolved_peak_reason(
                row,
                separation,
                separated_through=separated_through,
                unseparated_through=unseparated_through,
            ),
            envelope_reason(row, on_a_neighbours_line),
        ):
            if reason:
                reasons.append(reason)
        reasons.extend(implausibility_reasons(row, nox_skeleton))
        mine = [
            reason
            for reason in reasons
            if reason["caps"] and reason["rule"] not in _EARLIER_RULES
        ]
        held_down = any(reason["caps"] for reason in reasons)
        if not held_down:
            reasons.extend(standing_reasons(row, own_lines))
        # A grouping, named whatever else it says: no cap, nor what it stands on.
        fragment = in_source_fragment_reason(row)
        if fragment:
            reasons.append(fragment)
            in_source_fragment += 1
        # The band leads, and it is not a rule: it is the floor the rules lower
        # from, so it is no cap and does not hide what the row stands on - a
        # row the band holds low still says what it has.
        band = band_reason(row, tier_bands)
        if band:
            reasons.insert(0, band)
            under_band += 1
        if mine and _cap(row):
            capped += 1
            for reason in mine:
                # A row can carry more than one rule's name, so these sum ABOVE
                # `capped`: what each rule found, not what it alone took.
                capped_by_rule[reason["rule"]] = (
                    capped_by_rule.get(reason["rule"], 0) + 1
                )
        _provenance(row)["tier_reasons"] = reasons
        if mine:
            capped_here.add(row_id)
        elif held_down:
            capped_earlier.add(row_id)

    capped_isotopologues = 0
    capped_isotopologues_after_earlier_pass = 0
    claimed = carried = 0
    for row in committed:
        if row.get("role") != ROLE_ISO_CHILD:
            continue
        owner_id = str(row.get("owner_peak_assignment_id") or "")
        if not owner_id:
            # Committed with no owner recorded, so there is no owner's answer to
            # carry. It says that rather than nothing, and keeps the tier its
            # evidence earned.
            _provenance(row)["tier_reasons"] = [
                _reason(
                    REASON_NOT_MEASURED,
                    "an isotopologue with no owner recorded on the run, so no "
                    "monoisotopic row's judgement reaches it - it holds the tier "
                    "its evidence earned and nothing more is claimed",
                    caps=False,
                )
            ]
            continue
        # An isotopologue row is its owner's ion on another line of its envelope, so
        # every question this pass asks was answered about the owner. It carries
        # the answer and follows its owner down whichever pass took the owner's
        # tier, where the earlier passes differ: the mass gate and the reagent-N
        # rule cap their own isotopologue rows, the minor-channel cap M0 rows only
        # (a committed isotopologue is its owner's escape from it). On the
        # assignment gate this adds no demote.
        #
        # First what the gate found of the row's own line, and that a claim read
        # it as the owner's: both are about this peak rather than the owner.
        owner_capped = owner_id in capped_here or owner_id in capped_earlier
        reasons = earlier_reasons(row)
        claim = _provenance(row).get(ENVELOPE_CLAIM)
        if isinstance(claim, dict):
            reasons.append(claim_reason(row, claim))
            if claim.get("carried_with"):
                carried += 1
            else:
                claimed += 1
        reasons.append(inherited_reason(caps=owner_capped))
        _provenance(row)["tier_reasons"] = reasons
        if owner_capped and _cap(row):
            if owner_id in capped_here:
                capped_isotopologues += 1
            else:
                capped_isotopologues_after_earlier_pass += 1

    return {
        "version": TIERING_RULES_VERSION,
        "formula_shape_version": FORMULA_SHAPE_VERSION,  # whose caps it read
        # Whether the envelope rule read a neighbour's lines one per peak the
        # file resolves, or one per isotopologue because the run could read no
        # resolution for the file.
        "lines_merged_at_resolution": resolution is not None,
        "committed_m0": len(m0),
        "capped": capped,
        "capped_isotopologues": capped_isotopologues,
        # Isotopologue rows of an owner an EARLIER pass capped, which that pass left
        # standing. Separate from the above, whose owners this pass capped.
        "capped_isotopologues_after_earlier_pass": capped_isotopologues_after_earlier_pass,
        "capped_by_rule": capped_by_rule,
        # Rows read as an assigned neighbour's line, and the isotopologues they
        # had carried as compounds of their own that went with them.
        "claimed": claimed,
        "claimed_with_their_lines": carried,
        # Monoisotopic rows whose evidence is under the top band, which name
        # the band first.
        "under_band": under_band,
        # Monoisotopic rows named as a heavier ion's possible in-source
        # fragment, which caps none of them.
        REASON_IN_SOURCE_FRAGMENT: in_source_fragment,
        "density_limit": DENSITY_LIMIT,
        "envelope_height_tolerance": ENVELOPE_HEIGHT_TOLERANCE,
        # The context whose priors the context-prior rule asked, and which
        # priors those were: none where the run named no context, or one that
        # carries none.
        "context_priors": {
            "context": None if context is None else context.name,
            "priors": [] if context is None else list(context.priors),
        },
        # Whether the windows and the signatures read an organonitrate's
        # carbon skeleton, so rows only it admits were held (step 3.6).
        "nox_skeleton": nox_skeleton,
        # What the absent-line rule asked at, and what it found: the match
        # window and envelope floor, the threshold and where it came from,
        # the share asked without a signal-to-noise, whether a TOF's halogen
        # readings had to show their M+2 line (`LineGate`, which a hand
        # assignment on this run is asked at), and how many rows it read,
        # held an absent line, and how many lines it could not test.
        "absent_line": {
            "spectrum": lines is not None,
            **gate.record(),
            "asked": asked,
            "with_absent_line": with_absent,
            "untestable_lines": untestable,
        },
        # What the unresolved-peak rule read: whether the spectrum gave its
        # peaks' widths, how many rows' peaks it read, how many of those the
        # instrument did not separate, and how many of those a partner on a
        # separated peak lifted.
        "unresolved_peak": {
            "widths": lines is not None and lines.widths_known,
            "asked": len(separations),
            "unseparated": sum(
                record["separated"] is False for record in separations.values()
            ),
            "lifted_by_partner": lifted,
        },
    }


def _ask(
    row: dict,
    lines: SpectrumLines | None,
    gate: LineGate,
    resolution: Callable[[float], float] | None,
    artifacts: frozenset[str],
    line_owner: Callable[[dict, str], dict | None] | None,
) -> tuple[dict | None, dict | None]:
    """:func:`ask_absent_line` for one of the tiering pass's own rows, past
    the peaks that are another neutral's lines; nothing without the peaks."""
    if lines is None:
        return None, None
    return ask_absent_line(
        row,
        lines,
        gate,
        resolution=resolution,
        artifact_peak_ids=artifacts,
        owner_of=None if line_owner is None else partial(line_owner, row),
    )


def claim_reason(row: dict, claim: dict) -> dict:
    """What a line a claim read as its owner's says about it."""
    displaced = claim.get("displaced") or {}
    formula = displaced.get("assigned_formula") or "another formula"
    line = claim.get("line")
    if claim.get("carried_with"):
        detail = (
            f"committed as an isotopologue of {formula}, a reading this run gave "
            f"up for a line of {row.get('assigned_formula')}; the {line} line of "
            f"{row.get('assigned_formula')} is predicted on this peak too"
        )
    else:
        predicted, observed = claim.get("predicted_share"), claim.get("observed_share")
        heights = (
            f", predicted at {predicted:.2%} of that reading's own line and found at "
            f"{observed:.2%}"
            if isinstance(predicted, (int, float))
            and isinstance(observed, (int, float))
            else ""
        )
        held = claimed_tier(displaced.get("tier"), displaced.get("held_tier"))
        detail = (
            f"this peak is the {line} line of {row.get('assigned_formula')}, which "
            f"the run holds at assigned{heights}; it was committed as {formula} "
            "first, which is what puts the line in doubt, so it is read as that "
            + (
                "isotopologue at candidate"
                if held == TIER_CANDIDATE
                else "isotopologue, below assignability as that reading was"
            )
        )
    return _reason(REASON_ENVELOPE_CLAIM, detail, caps=True)


def find_envelope_claims(
    assignments: Iterable[dict[str, Any]],
    *,
    mz_tolerance_ppm: float,
    abundance_floor: float,
    precision_ppm: float,
    lines: SpectrumLines | None = None,
    resolution: Callable[[float], float] | None = None,
) -> tuple[list[EnvelopeClaim], dict[str, int]]:
    """The rows on a neighbour's line that are read as that line.

    Reads what :func:`apply_tiering` left: the envelope reason on each row it
    found on a neighbour's line, and every row's final tier. So it is asked
    after that pass, over the same rows.

    A row is read as the neighbour's line when the neighbour holds ``assigned``
    - or would but for its one peak (:func:`held_for_its_one_peak`), since the
    line the claim reads is the second observation it lacked, which the next
    round's passes find on it - and none of these holds it back: a second
    channel of the run committed its neutral, which is evidence from outside
    the peak; the neighbour already holds a line within the window of the
    predicted one; or the peak's mass error does not follow the neighbour's
    even allowing for what its line can deliver (``mass_gate.tracking_of``),
    which is the tracking test's own word for a peak that is not this ion's
    line. A row held back keeps its reading, and its envelope reason says which
    of these held it. A target library's row is not held for being one
    (MAS-1250).

    Where two rows sit on one predicted line, the nearer one is read as it. The
    row's own isotopologues go with it where the neighbour's envelope predicts
    their lines too, by the same tests, and leave the ledger where it does not.

    :param assignments: Every row of the run, after :func:`apply_tiering`.
    :param mz_tolerance_ppm: The run's own match window.
    :param abundance_floor: The run's own envelope floor.
    :param precision_ppm: The instrument class's precision.
    :param lines: The sample's peaks, read for how well each places its line.
    :param resolution: The file's resolving power as a function of m/z, the
        one :func:`apply_tiering` read the lines at. The row's own line is the
        one that pass found; its isotopologues are read against the same
        envelope, so a line is one peak of the file for both.
    :return: The claims, and how many rows each reason held back.
    """
    committed = [row for row in assignments if row.get("assigned_formula")]
    by_id = {str(row.get("peak_assignment_id")): row for row in committed}
    lines_of: dict[str, list[dict]] = defaultdict(list)
    for row in committed:
        owner_id = row.get("owner_peak_assignment_id")
        if row.get("role") == ROLE_ISO_CHILD and owner_id:
            lines_of[str(owner_id)].append(row)

    flagged: list[tuple[float, dict, dict, dict]] = []
    for row in committed:
        if row.get("role") != ROLE_M0:
            continue
        entry = next(
            (
                reason
                for reason in _provenance(row).get("tier_reasons") or []
                if reason.get("rule") == REASON_ENVELOPE_NEIGHBOUR
            ),
            None,
        )
        owner = by_id.get(str((entry or {}).get("neighbour")))
        if entry is None or owner is None or entry.get("line_mz") is None:
            continue
        line_mz = float(entry["line_mz"])
        distance = abs(_mz(row) - line_mz) / line_mz
        flagged.append((distance, row, owner, entry))

    envelopes: dict[str, tuple | None] = {}
    taken: set[tuple[str, str]] = set()
    claims: list[EnvelopeClaim] = []
    held: Counter = Counter()
    for _, row, owner, entry in sorted(flagged, key=lambda item: item[0]):
        owner_id = str(owner.get("peak_assignment_id"))
        why = None
        line = None
        if owner.get("tier") != TIER_ASSIGNED and not held_for_its_one_peak(owner):
            why = HELD_NEIGHBOUR_NOT_ASSIGNED
        elif is_corroborated(row):
            why = HELD_CORROBORATED
        else:
            line = _as_line(
                row,
                owner,
                str(entry.get("line")),
                float(entry["line_mz"]),
                float(entry.get("predicted_share") or 0.0),
                precision_ppm=precision_ppm,
                lines=lines,
            )
            if (owner_id, line.label) in taken or _holds_line_near(
                lines_of.get(owner_id, ()), line.line_mz, mz_tolerance_ppm
            ):
                why = HELD_LINE_TAKEN
            elif line.tracking == TRACKING_UNTRACKED:
                why = HELD_UNTRACKED
        if why is not None:
            held[why] += 1
            entry["detail"] = (
                f"{entry.get('detail', '')}; it is not read as that line, because "
                f"{_HELD_SENTENCES[why]}"
            )
            continue
        taken.add((owner_id, line.label))
        if owner_id not in envelopes:
            envelopes[owner_id] = predicted_envelope(
                owner.get("ion_formula"), abundance_floor, resolution
            )
        carried: list[ClaimedLine] = []
        released: list[str] = []
        for child in lines_of.get(str(row.get("peak_assignment_id")), ()):
            child_line = _predicted_line_for(
                child,
                owner,
                envelopes[owner_id],
                mz_tolerance_ppm=mz_tolerance_ppm,
                precision_ppm=precision_ppm,
                lines=lines,
            )
            if (
                child_line is None
                or child_line.tracking == TRACKING_UNTRACKED
                or (owner_id, child_line.label) in taken
                or _holds_line_near(
                    lines_of.get(owner_id, ()), child_line.line_mz, mz_tolerance_ppm
                )
            ):
                released.append(str(child.get("peak_assignment_id")))
                continue
            taken.add((owner_id, child_line.label))
            carried.append(child_line)
        claims.append(
            EnvelopeClaim(
                owner_id=owner_id,
                line=line,
                carried=tuple(carried),
                released=tuple(released),
            )
        )
    return claims, dict(held)


def _mz(row: dict) -> float:
    return float(row.get("sample_peak_mz") or 0.0)


def _as_line(
    row: dict,
    owner: dict,
    label: str,
    line_mz: float,
    share: float,
    *,
    precision_ppm: float,
    lines: SpectrumLines | None,
) -> ClaimedLine:
    """A peak read as one predicted line of the owner, with its tracking."""
    return ClaimedLine(
        row_id=str(row.get("peak_assignment_id")),
        label=label,
        line_mz=line_mz,
        share=share,
        tracking=tracking_of(
            (_mz(row) - line_mz) / line_mz * 1e6,
            owner.get("mz_error_ppm"),
            precision_ppm=precision_ppm,
            child=UNREAD_LINE if lines is None else lines.of(row.get("sample_peak_id")),
            parent=(
                UNREAD_LINE if lines is None else lines.of(owner.get("sample_peak_id"))
            ),
        ),
        # Asked after every cap of the round, so this is the tier the run held
        # the row at: a claim reads the line no higher.
        held_tier=row.get("tier"),
    )


def _predicted_line_for(
    child: dict,
    owner: dict,
    envelope: tuple | None,
    *,
    mz_tolerance_ppm: float,
    precision_ppm: float,
    lines: SpectrumLines | None,
) -> ClaimedLine | None:
    """The owner's predicted line a peak sits on, by the envelope rule's tests."""
    if envelope is None:
        return None
    predicted_mzs, shares, labels = envelope
    mz = _mz(child)
    intensity = float(child.get("sample_peak_intensity") or 0.0)
    owner_intensity = float(owner.get("sample_peak_intensity") or 0.0)
    best = None
    for index in range(1, len(predicted_mzs)):
        line_mz = float(predicted_mzs[index])
        if abs(mz - line_mz) > line_mz * mz_tolerance_ppm * 1e-6:
            continue
        if not height_within(
            intensity,
            owner_intensity * float(shares[index]),
            at_most=ENVELOPE_HEIGHT_TOLERANCE,
        ):
            continue
        if best is None or abs(mz - line_mz) < abs(mz - best[1]):
            best = (index, line_mz)
    if best is None:
        return None
    index, line_mz = best
    return _as_line(
        child,
        owner,
        str(labels[index]),
        line_mz,
        float(shares[index]),
        precision_ppm=precision_ppm,
        lines=lines,
    )


def _holds_line_near(
    owned: Iterable[dict], line_mz: float, tolerance_ppm: float
) -> bool:
    """Whether an owner already committed a line within the window of this one."""
    window = line_mz * tolerance_ppm * 1e-6
    return any(abs(_mz(line) - line_mz) <= window for line in owned)
