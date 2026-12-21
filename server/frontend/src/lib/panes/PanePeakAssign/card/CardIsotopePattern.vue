<script setup>
import { computed } from 'vue'

import { num } from '@/lib/formatters'
import { formatIsotopeLabel } from '@/lib/chem'
import {
  LINE_UNTESTABLE,
  lineOwnerText,
  noneAskedSummary,
  everyIsotopeAsked,
  notAskedSummary,
  notAskedTooltip,
  notFoundTooltip,
  notFoundWord
} from '@/lib/predictedEnvelope'
import CardLedgerNote from './CardLedgerNote.vue'
import CardSection from './CardSection.vue'
import { useCard } from './useCard.js'

// The isotope pattern behind the assignment: a stick plot of the predicted
// lines against the measured ones, and the four-column list under it. A line
// the run asked the spectrum for and did not find, or could not test, is drawn
// hollow at its predicted height, and one it found on a peak that is no row of
// the family names the reading that holds the peak. A line not tested because
// its peak is another reading's isotope line names that reading's line. A line
// the run did not find whose peak a person assigned is listed once, as that
// peak's row, marked as assigned by hand, and has no hollow stick (MAS-1476).
// An isotope the run did not ask for is listed under them with its numbers,
// and drawn dashed, where the run's record lists it (MAS-1368).
// Folded by default (section 4.1 of docs/dev/assignment_ledger_and_card.md).
const {
  app,
  focusedAssignment,
  familyRows,
  listedMissingLines,
  handLineOf,
  elsewhereLines,
  elsewhereTooltip,
  notAskedText,
  listedUnaskedLines,
  unlistedUnaskedText,
  patternShare,
  m0Provenance,
  isoLabel,
  theoreticalRel,
  lineRel,
  formatRel,
  isPoorMatch,
  isoRowTooltip,
  focusIsotopePeak,
  previewMissingLine,
  isPreviewedLine,
  isotopeMeasure,
  ledgerServed,
  LEDGER_ISOTOPE_NOTE
} = useCard()

// A not-found line's hover text: why it reads so, and what a click does.
const missingTooltip = (line) =>
  `${notFoundTooltip(line, m0Provenance.value)}\n${
    isPreviewedLine(line)
      ? 'Click to take it off the spectrum'
      : 'Click to show where it was expected in the spectrum'
  }`

// What the row of a peak a person assigned on a line the run did not find
// says under its columns: the isotope the run asked for, which a label of a
// mass offset (M+2) does not name, and the run's own finding, which stays.
// A not-asked isotope's hover text: why the run did not ask for it, and what
// a click does.
const unaskedTooltip = (line) =>
  `${notAskedTooltip(line, m0Provenance.value)}\n${
    isPreviewedLine(line)
      ? 'Click to take it off the spectrum'
      : 'Click to show where it would be in the spectrum'
  }`

const handNote = (line) =>
  `${formatIsotopeLabel(line.line) || line.line} assigned by hand; ${
    line.state === LINE_UNTESTABLE ? 'the run could not test it' : 'the run found none'
  }`

// Where the run asked no line, the summary says so in a few words, which the
// folded line has room for, and why on hover: every line beyond M0 is under
// its gate. A line the scoring found all the same is counted. A row with no
// record of the isotopes asked for, or none loaded yet, gives the peaks found,
// of no total. An isotope peak whose M0 has no row says that. A peak the
// reading does not hold is named apart: the tile does not count it as found.
// Where the record lists the isotopes not asked, the summary names the tallest
// of them, and its hover text gives the share of the pattern found.
const noneAsked = computed(() => noneAskedSummary(m0Provenance.value))
const unasked = computed(() => notAskedSummary(listedUnaskedLines.value, formatIsotopeLabel))
const summaryTooltip = computed(
  () => [noneAsked.value, patternShare.value].filter(Boolean).join('\n') || null
)
const summary = computed(() => {
  const tile = isotopeMeasure.value
  // An isotope peak whose M0 has no row has nothing to count against.
  if (tile.headless) return 'isotope peak, no M0 row'
  if (noneAsked.value && unasked.value) {
    return tile.found ? `${tile.value}, ${unasked.value}` : `M0 only: ${unasked.value}`
  }
  if (noneAsked.value) return tile.found ? `${tile.value}, none asked` : 'M0 only: none asked'
  const base = baseSummary(tile)
  return unasked.value ? `${base}; ${unasked.value}` : base
})
function baseSummary(tile) {
  if (tile.predicted == null && tile.found) {
    return `${tile.found} isotope peak${tile.found === 1 ? '' : 's'} found`
  }
  if (!tile.predicted) return 'M0 only'
  const others = elsewhereLines.value.length
  if (others) {
    return `${tile.value} found, ${others} on ${others === 1 ? 'another peak' : 'other peaks'}`
  }
  // Where the record lists no isotope as not asked and leaves none out of its
  // list, every one was asked.
  const everyAsked = !notAskedText.value || everyIsotopeAsked(m0Provenance.value)
  return `${tile.value} ${everyAsked ? 'isotopes' : 'asked isotopes'} found`
}

// The plot's sticks: every line at its m/z, its predicted share as the
// outline and its measured share - its intensity over the family's tallest -
// filled beside it. Heights are fractions of the plot.
const sticks = computed(() => {
  const found = familyRows.value.filter((row) => row.sample_peak_mz != null)
  const tallest = Math.max(0, ...found.map((row) => row.sample_peak_intensity ?? 0))
  const lines = [
    ...found.map((row) => ({
      key: row.peak_assignment_id,
      mz: row.sample_peak_mz,
      predicted: theoreticalRel(row),
      measured:
        tallest > 0 && row.sample_peak_intensity != null
          ? row.sample_peak_intensity / tallest
          : null,
      absent: false,
      label: isoLabel(row)
    })),
    ...elsewhereLines.value.map((line) => ({
      key: `elsewhere-${line.line}-${line.predicted_mz}`,
      mz: line.sample_peak_mz ?? line.predicted_mz,
      predicted: lineRel(line),
      measured:
        tallest > 0 && line.sample_peak_intensity != null
          ? line.sample_peak_intensity / tallest
          : null,
      absent: false,
      elsewhere: true,
      label: formatIsotopeLabel(line.line) || line.line
    })),
    ...listedMissingLines.value.map((line) => ({
      key: `missing-${line.line}-${line.predicted_mz}`,
      mz: line.predicted_mz,
      predicted: lineRel(line),
      measured: null,
      absent: true,
      label: formatIsotopeLabel(line.line) || line.line
    })),
    ...listedUnaskedLines.value.map((line) => ({
      key: `unasked-${line.line}-${line.predicted_mz}`,
      mz: line.predicted_mz,
      predicted: lineRel(line),
      measured: null,
      absent: true,
      unasked: true,
      label: formatIsotopeLabel(line.line) || line.line
    }))
  ].filter((line) => Number.isFinite(line.mz))
  if (!lines.length) return []
  const low = Math.min(...lines.map((line) => line.mz))
  const high = Math.max(...lines.map((line) => line.mz))
  const span = high - low || 1
  // A margin of a tenth either side keeps the outermost sticks off the edges.
  return lines.map((line) => ({
    ...line,
    x: 10 + ((line.mz - low) / span) * 80,
    predictedHeight: Math.max(0, Math.min(1, line.predicted ?? 0)),
    measuredHeight: Math.max(0, Math.min(1, line.measured ?? 0))
  }))
})
const PLOT_HEIGHT = 40
const STICK = 2.4
</script>

<template>
  <CardSection
    v-if="familyRows.length"
    title="Isotope pattern"
    :summary="summary"
    :summary-tooltip="summaryTooltip"
    testid="section-isotopes"
  >
    <div
      class="isotopologues"
      v-help.right="{
        message: `
            <h1>Isotope pattern</h1>
            <p>
            The monoisotopic peak (M0) and its isotopologues, each named by its
            heavy isotopes (<b>[13C]</b>, <b>[81Br]2</b>). The plot draws each
            isotope's predicted share as an outline and its measured share
            filled beside it, in grey where this reading does not hold the
            peak. A grey fill taller than the plot is cut off at the top. An
            isotope the run did not find, or could not test, is drawn hollow,
            and one it did not ask for is drawn dashed.
            </p>
            <p>
            The list gives each isotope's measured m/z, its m/z error and its
            predicted relative abundance (<b>abu.</b>, a fraction of the most
            abundant isotope). Click an isotope to focus its peak; one with no
            peak moves the spectrum to where it was expected. An isotope the run
            expected and found no peak for reads <b>not found</b> and holds the
            assignment at <i>candidate</i> at most; one only an artifact's peak
            sits on, one beside a taller peak within one peak width, or one
            beyond the ends of the spectrum, reads <b>not tested</b>.
            Where a person assigned the peak of such an isotope, it is listed
            once, as that peak, marked <b>assigned by hand</b>: the run's own
            finding stands.
            An isotope whose peak this reading does not hold names the reading
            that does, or says <b>unassigned peak</b>; it is not counted as
            found.
            An isotope predicted under what the run asks an isotope to show at
            this peak is <b>not asked</b>: its absence says nothing. The run
            asks by its SNR threshold, or by the share of M0 where the file
            records no signal-to-noise for the peak. On a TOF a bromine or
            chlorine reading's own M+2 isotope is always asked for, and on any
            instrument a bromine reading's own 81Br isotope wherever the peak
            list could hold it. An isotope too small for any peak the list keeps
            near it is not asked either. The run's newer records list each
            isotope not asked under the others, with its numbers on hover, those
            of 0.1% of M0 or more by name and the rest as a count; an
            older run's do not, and the note under the list gives the abundance
            under which no other isotope was asked for. It is relative to M0,
            not to the most abundant isotope as <b>abu.</b> is.
            </p>
            <p>
            Where the run recorded the whole predicted pattern, a line under
            the list says what share of it the peaks found carry, M0 included.
            For a bromide with only M0 found that is about half.
            </p>`,
        doc: app.ui.help.docUrl('how-it-works/peak-assignment/#the-fit-score-a-pure-measurement')
      }"
    >
      <svg
        v-if="sticks.length"
        class="stick-plot"
        data-testid="stick-plot"
        :viewBox="`0 0 100 ${PLOT_HEIGHT}`"
        preserveAspectRatio="none"
        role="img"
        aria-label="Predicted isotopes against the measured ones"
      >
        <line class="baseline" x1="0" :y1="PLOT_HEIGHT" x2="100" :y2="PLOT_HEIGHT" />
        <g v-for="stick in sticks" :key="stick.key" :data-line="stick.label">
          <rect
            :class="['stick-predicted', { hollow: stick.absent, unasked: stick.unasked }]"
            :data-testid="
              stick.unasked ? 'stick-unasked' : stick.absent ? 'stick-absent' : 'stick-predicted'
            "
            :x="stick.x - STICK"
            :y="PLOT_HEIGHT * (1 - stick.predictedHeight)"
            :width="STICK"
            :height="PLOT_HEIGHT * stick.predictedHeight"
          />
          <rect
            v-if="!stick.absent"
            :class="['stick-measured', { elsewhere: stick.elsewhere }]"
            data-testid="stick-measured"
            :x="stick.x"
            :y="PLOT_HEIGHT * (1 - stick.measuredHeight)"
            :width="STICK"
            :height="PLOT_HEIGHT * stick.measuredHeight"
          />
        </g>
      </svg>
      <div class="iso-head">
        <span v-tooltip.top="'Isotope, named by its heavy isotopes'">iso</span
        ><span v-tooltip.top="'Measured m/z of the peak'">m/z</span
        ><span v-tooltip.top="'m/z error, in ppm'">ppm</span
        ><span
          v-tooltip.top="'Predicted relative abundance, a fraction of the most abundant isotope'"
          >abu.</span
        >
      </div>
      <div class="iso-rows">
        <div
          v-for="iso in familyRows"
          :key="iso.peak_assignment_id"
          class="iso-row"
          :class="{
            current: iso.sample_peak_id === focusedAssignment.sample_peak_id,
            poor: isPoorMatch(iso)
          }"
          role="button"
          tabindex="0"
          v-tooltip.left="isoRowTooltip(iso)"
          @click="focusIsotopePeak(iso)"
          @keydown.enter.prevent="focusIsotopePeak(iso)"
          @keydown.space.prevent="focusIsotopePeak(iso)"
        >
          <span class="iso-label"
            ><span v-if="isPoorMatch(iso)" class="pi ph ph-warning poor-icon" />{{
              isoLabel(iso)
            }}</span
          >
          <span class="iso-mz">{{ num.mz.format(iso.sample_peak_mz) }}</span>
          <span class="iso-err">{{
            iso.mz_error_ppm != null ? `${num.mzError.format(iso.mz_error_ppm)}` : '—'
          }}</span>
          <span class="iso-rel">{{ formatRel(theoreticalRel(iso)) }}</span>
          <span v-if="handLineOf(iso)" class="iso-holder" data-testid="iso-hand">{{
            handNote(handLineOf(iso))
          }}</span>
        </div>
        <!-- A line found on a peak that is no row of the family, over what
             holds the peak. -->
        <div
          v-for="line in elsewhereLines"
          :key="`elsewhere-${line.line}-${line.predicted_mz}`"
          class="iso-row elsewhere"
          data-testid="iso-elsewhere"
          role="button"
          tabindex="0"
          v-tooltip.left="elsewhereTooltip(line)"
          @click="focusIsotopePeak(line)"
          @keydown.enter.prevent="focusIsotopePeak(line)"
          @keydown.space.prevent="focusIsotopePeak(line)"
        >
          <span class="iso-label">{{ formatIsotopeLabel(line.line) || line.line }}</span>
          <span class="iso-mz">{{
            line.sample_peak_mz != null ? num.mz.format(line.sample_peak_mz) : '—'
          }}</span>
          <span class="iso-err">{{
            line.mz_error_ppm != null ? num.mzError.format(line.mz_error_ppm) : '—'
          }}</span>
          <span class="iso-rel">{{ formatRel(lineRel(line)) }}</span>
          <span class="iso-holder" data-testid="iso-holder">{{
            line.holder ?? 'unassigned peak'
          }}</span>
        </div>
        <div
          v-for="line in listedMissingLines"
          :key="`missing-${line.line}-${line.predicted_mz}`"
          class="iso-row missing"
          :class="{ current: isPreviewedLine(line) }"
          data-testid="iso-missing"
          role="button"
          tabindex="0"
          :aria-pressed="isPreviewedLine(line) ? 'true' : 'false'"
          v-tooltip.left="missingTooltip(line)"
          @click="previewMissingLine(line)"
          @keydown.enter.prevent="previewMissingLine(line)"
          @keydown.space.prevent="previewMissingLine(line)"
        >
          <span class="iso-label">{{ formatIsotopeLabel(line.line) || line.line }}</span>
          <span class="iso-mz">{{ num.mz.format(line.predicted_mz) }}</span>
          <span class="iso-err iso-missing">{{ notFoundWord(line) }}</span>
          <span class="iso-rel">{{ formatRel(lineRel(line)) }}</span>
          <span v-if="lineOwnerText(line)" class="iso-holder" data-testid="iso-owner">{{
            lineOwnerText(line)
          }}</span>
        </div>
        <!-- An isotope the run did not ask for, where its record lists it. -->
        <div
          v-for="line in listedUnaskedLines"
          :key="`unasked-${line.line}-${line.predicted_mz}`"
          class="iso-row missing unasked"
          :class="{ current: isPreviewedLine(line) }"
          data-testid="iso-unasked"
          role="button"
          tabindex="0"
          :aria-pressed="isPreviewedLine(line) ? 'true' : 'false'"
          v-tooltip.left="unaskedTooltip(line)"
          @click="previewMissingLine(line)"
          @keydown.enter.prevent="previewMissingLine(line)"
          @keydown.space.prevent="previewMissingLine(line)"
        >
          <span class="iso-label">{{ formatIsotopeLabel(line.line) || line.line }}</span>
          <span class="iso-mz">{{ num.mz.format(line.predicted_mz) }}</span>
          <span class="iso-err iso-missing">not asked</span>
          <span class="iso-rel">{{ formatRel(lineRel(line)) }}</span>
        </div>
      </div>
      <!-- The lines under the run's gate: why they were not asked. A record
           from before MAS-1368 does not list them, so the note names them by
           the share of M0 the run asked lines from. -->
      <p v-if="notAskedText" class="iso-not-asked" data-testid="iso-not-asked">
        {{ notAskedText }}
      </p>
      <!-- The isotopes not asked too small to list. -->
      <p v-if="unlistedUnaskedText" class="iso-not-asked" data-testid="iso-unasked-more">
        {{ unlistedUnaskedText }}
      </p>
      <!-- The share of the whole predicted pattern the found peaks carry. -->
      <p v-if="patternShare" class="iso-not-asked" data-testid="iso-pattern-share">
        {{ patternShare }}
      </p>
      <!-- A row the batch ledger serves: its numbers are measured for the view,
           and no run asked which lines it expected, so none reads not found. -->
      <CardLedgerNote
        v-if="ledgerServed"
        class="iso-ledger-note"
        :text="LEDGER_ISOTOPE_NOTE"
        data-testid="iso-ledger-note"
      />
    </div>
  </CardSection>
</template>

<style scoped>
.iso-not-asked {
  margin: 0.3rem 0.3rem 0;
  color: var(--p-text-muted-color);
  font-size: var(--card-text-sm);
}
.iso-ledger-note {
  margin-top: 0.3rem;
}
.isotopologues {
  display: flex;
  flex-direction: column;
  gap: 0.15rem;
}
.stick-plot {
  width: 100%;
  height: 3.5rem;
  margin-bottom: 0.3rem;
}
.baseline {
  stroke: var(--p-content-border-color);
  stroke-width: 1;
  vector-effect: non-scaling-stroke;
}
.stick-predicted {
  fill: none;
  stroke: var(--p-text-color);
  stroke-width: 1;
  vector-effect: non-scaling-stroke;
}
.stick-measured {
  fill: var(--p-primary-color);
}
.stick-measured.elsewhere {
  fill: var(--p-text-muted-color);
}
/* A line asked for and not found, or not tested: hollow and fainter, as the
   prediction alone. */
.stick-predicted.hollow {
  stroke: var(--p-text-muted-color);
}
/* A line the run did not ask for: dashed, as nothing was looked for. */
.stick-predicted.unasked {
  stroke-dasharray: 2 1.5;
}
/* Four columns that share the card's width: nothing scrolls sideways, at the
   column's narrowest. */
.iso-head,
.iso-row {
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) minmax(0, 1.6fr) minmax(0, 1fr) minmax(0, 1fr);
  gap: 0.4rem;
  align-items: baseline;
  padding: 0.1rem 0.3rem;
  font-family: var(--font-mono);
  font-size: var(--card-text-sm);
}
.iso-head {
  color: var(--p-text-muted-color);
  font-family: var(--font-sans, inherit);
}
.iso-rows {
  display: flex;
  flex-direction: column;
  gap: 0.1rem;
  max-height: 12rem;
  overflow-y: auto;
}
.iso-row {
  border-radius: 4px;
  cursor: pointer;
  font-variant-numeric: tabular-nums;
}
.iso-row > span {
  min-width: 0;
  overflow-wrap: anywhere;
}
.iso-row:hover {
  background: var(--p-content-hover-background);
}
.iso-row:focus-visible {
  outline: 1px solid var(--p-focus-ring-color, var(--p-text-muted-color));
  outline-offset: -1px;
}
.iso-row.current {
  background: var(--p-highlight-background);
}
.iso-row.elsewhere {
  color: var(--p-text-muted-color);
}
/* What holds the peak, under the four columns. */
.iso-row .iso-holder {
  grid-column: 1 / -1;
  padding-left: 0.8rem;
  font-family: var(--font-sans, inherit);
}
.iso-row.missing {
  color: var(--p-text-muted-color);
  font-style: italic;
}
.iso-row .iso-missing {
  font-family: var(--font-sans, inherit);
  white-space: nowrap;
}
.iso-row .iso-label {
  display: inline-flex;
  align-items: center;
  font-weight: 700;
}
.iso-row .iso-mz,
.iso-row .iso-err,
.iso-row .iso-rel,
.iso-head span:not(:first-child) {
  text-align: right;
}
.iso-row .iso-err,
.iso-row .iso-rel {
  color: var(--p-text-muted-color);
}
.iso-row.poor {
  color: var(--p-text-muted-color);
}
.poor-icon {
  margin-right: 0.2rem;
  color: var(--state-warning);
}
</style>
