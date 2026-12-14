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

import math
from collections.abc import Callable
from functools import partial
from typing import Any, Iterable, Sequence

from mascope_backend.api.new.peak_assignments.absent_line import (
    M2_HALOGENS,
    _halogens_of,
    absent_line_reason,
    ask_absent_line,
    expected_lines,
)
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
)
from mascope_backend.api.new.peak_assignments.envelope_claims import (
    ENVELOPE_CLAIM,
)
from mascope_backend.api.new.peak_assignments.envelope_rules import (
    _mz,
    claim_reason,
    envelope_neighbours,
    envelope_reason,
    find_envelope_claims,
    predicted_envelope,
)

# The absent-line rule's line reading lives in its own module; its names are
# re-exported here, where the rule's readers have always imported them.
from mascope_backend.api.new.peak_assignments.line_reading import (
    DETECT_DEFAULT,
    DETECT_FROM_CURVE,
    LINE_ABSENT,
    LINE_UNTESTABLE,
    LineGate,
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
    SpectrumLines,
)
from mascope_backend.api.new.peak_assignments.partner_gate import PARTNER_MARGIN
from mascope_backend.api.new.peak_assignments.peak_separation import (
    critical_separation,
    peak_separation,
    peak_separations,
    separated,
    separated_partners,
    separation_reach,
    unresolved_peak_reason,
)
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
from mascope_backend.api.new.peak_assignments.shape_caps import (
    context_prior_reason,
    implausibility_reasons,
    names_element,
    nox_skeleton_reason,
    odd_electron_reason,
    oxygen_free_cluster_reason,
    polyhalide_cluster_reason,
    skeleton_reading,
)
from mascope_backend.api.new.peak_assignments.tier_reasons import (
    _EARLIER_RULES,
    DENSITY_LIMIT,
    ENVELOPE_HEIGHT_TOLERANCE,
    FWHM_IN_SIGMA,
    HELD_CORROBORATED,
    HELD_LINE_TAKEN,
    HELD_NEIGHBOUR_NOT_ASSIGNED,
    HELD_UNTRACKED,
    NEIGHBOUR_HEIGHT_FLOOR,
    PEAK_SEPARATION,
    PREDICTED_ENVELOPE,
    REASON_ABSENT_LINE,
    REASON_CANDIDATE_DENSITY,
    REASON_CONTEXT_PRIOR,
    REASON_CORROBORATED,
    REASON_ENVELOPE_CLAIM,
    REASON_ENVELOPE_NEIGHBOUR,
    REASON_EVIDENCE_BAND,
    REASON_IN_SOURCE_FRAGMENT,
    REASON_INHERITED,
    REASON_LONE_PEAK,
    REASON_MINOR_CHANNEL,
    REASON_NO_CLOSE_RIVAL,
    REASON_NO_LINE_READ,
    REASON_NOT_MEASURED,
    REASON_NOX_SKELETON,
    REASON_ODD_ELECTRON,
    REASON_OFF_CALIBRATION,
    REASON_ON_A_LIST,
    REASON_OXYGEN_FREE_CLUSTER,
    REASON_PERSISTENCE_ONLY,
    REASON_POLYHALIDE_CLUSTER,
    REASON_SAME_ION_SETTLED,
    REASON_SECOND_LINE,
    REASON_SERIES_ANCHOR,
    REASON_UNREAD_LINE,
    REASON_UNRESOLVED_PEAK,
    SEPARATED_THROUGH,
    _cap,
    _count_word,
    _digits,
    _reason,
    follows_its_owner,
    held_for_its_one_peak,
    inherited_reason,
    isotope_lines,
)
from mascope_backend.api.new.peak_assignments.tiers import (
    TIER_BELOW_ASSIGNABILITY,
    TIER_CANDIDATE,
)
from mascope_backend.api.new.peak_assignments.uncounted_partners import (
    no_second_channel,
    shared_lines_reason,
)
from mascope_tools.composition.arbitration import CANDIDATE_DENSITY
from mascope_tools.composition.envelope_tolerance import EnvelopeTolerance
from mascope_tools.composition.formula_shape import FORMULA_SHAPE_VERSION
from mascope_tools.composition.profiles import (
    ChemistryContext,
)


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


__all__ = [
    "DENSITY_LIMIT",
    "DETECT_DEFAULT",
    "DETECT_FROM_CURVE",
    "ENVELOPE_HEIGHT_TOLERANCE",
    "FWHM_IN_SIGMA",
    "HELD_CORROBORATED",
    "HELD_LINE_TAKEN",
    "HELD_NEIGHBOUR_NOT_ASSIGNED",
    "HELD_UNTRACKED",
    "M2_HALOGENS",
    "NEIGHBOUR_HEIGHT_FLOOR",
    "PEAK_SEPARATION",
    "PREDICTED_ENVELOPE",
    "REASON_ABSENT_LINE",
    "REASON_AMBIGUOUS_ADDUCT",
    "REASON_CANDIDATE_DENSITY",
    "REASON_CONTEXT_PRIOR",
    "REASON_CORROBORATED",
    "REASON_ENVELOPE_CLAIM",
    "REASON_ENVELOPE_NEIGHBOUR",
    "REASON_EVIDENCE_BAND",
    "REASON_INHERITED",
    "REASON_IN_SOURCE_FRAGMENT",
    "REASON_LONE_PEAK",
    "REASON_MINOR_CHANNEL",
    "REASON_NOT_MEASURED",
    "REASON_NOX_SKELETON",
    "REASON_NO_CLOSE_RIVAL",
    "REASON_NO_LINE_READ",
    "REASON_ODD_ELECTRON",
    "REASON_OFF_CALIBRATION",
    "REASON_ON_A_LIST",
    "REASON_OXYGEN_FREE_CLUSTER",
    "REASON_PERSISTENCE_ONLY",
    "REASON_POLYHALIDE_CLUSTER",
    "REASON_SAME_ION_SETTLED",
    "REASON_SECOND_LINE",
    "REASON_SERIES_ANCHOR",
    "REASON_UNREAD_LINE",
    "REASON_UNRESOLVED_PEAK",
    "SEPARATED_THROUGH",
    "SERIES_LIFT_MIN_SNR",
    "TIERING_RULES_VERSION",
    "_halogens_of",
    "absent_line_reason",
    "ambiguity_detail",
    "apply_tiering",
    "ask_absent_line",
    "band_reason",
    "claim_reason",
    "context_prior_reason",
    "critical_separation",
    "density_reason",
    "earlier_reasons",
    "envelope_neighbours",
    "envelope_reason",
    "expected_lines",
    "find_envelope_claims",
    "follows_its_owner",
    "held_for_its_one_peak",
    "implausibility_reasons",
    "in_source_fragment_reason",
    "inherited_reason",
    "isotope_lines",
    "lone_peak_reason",
    "minor_channel_detail",
    "names_element",
    "no_line_read_reason",
    "nox_skeleton_reason",
    "odd_electron_reason",
    "on_a_list_reason",
    "oxygen_free_cluster_reason",
    "peak_separation",
    "peak_separations",
    "polyhalide_cluster_reason",
    "predicted_envelope",
    "second_line_reason",
    "separated",
    "separated_partners",
    "separation_reach",
    "series_anchor_reason",
    "series_under_floor",
    "settled_detail",
    "skeleton_reading",
    "standing_reasons",
    "unresolved_peak_reason",
]
