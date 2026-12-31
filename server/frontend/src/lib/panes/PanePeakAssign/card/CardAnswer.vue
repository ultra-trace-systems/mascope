<script setup>
import { computed } from 'vue'

import Button from 'primevue/button'

import { BaseEvidenceBadge, BaseLevelTag, BaseTierTag, BaseVerdictBadge } from '@/lib/base'
import { handRowMark, isClaimedLine } from '@/lib/evidence/marks'
import { num } from '@/lib/formatters'
import { formatIsotopeLabel } from '@/lib/chem'
import { holdingCap } from '@/lib/batchPersistence'
import { CLAIMED_LINE, sourceLabel, sourceLine } from '@/lib/assignmentSources'
import {
  candidatesTooltip,
  listingName,
  listingSource,
  listingTags,
  listingTooltip,
  targetMore,
  targetName,
  targetTooltip
} from '@/lib/referenceListings'
import { TIERING_PROVISIONAL } from '@/lib/tiers'
import { agreementLine, enginesLine } from './batchReadings.js'
import { useCard } from './useCard.js'

// The answer: what the peak is, before anything says why. The listed name and
// its list, the formula, the ion line and one row of chips - the tier, the
// level and the verdict (docs/dev/assignment_ledger_and_card.md, section 4.1).
// In the card's batch scope (useBatchCard) the same parts are the batch
// peak's, and `batchAnswer` is the firmness line under them (section 4.4).
const {
  app,
  focusedAssignment,
  chipRole,
  headlineIsIon,
  peakSummary,
  ionization,
  ionizationTooltip,
  evidenceRow,
  isFamilyHead,
  listedAs,
  targetAs,
  engineTierTooltip,
  engineLevel,
  engineLevelTooltip,
  identificationLevel,
  verification,
  verifiable,
  anchorConflict,
  batchOpened,
  batchAgreement,
  nextSample,
  openBatchPeak,
  tierChipCap,
  batchAnswer = null,
  openMember = null
} = useCard()

// Opened from the batch ledger, the line names the batch's reading first: its
// consensus, the consensus tier as the ledger's chip with its cap mark, and
// how many samples hold the peak with how many of them agree (agreementLine).
const batchConsensus = computed(() => {
  const batch = batchOpened.value?.batch
  if (!batch) return null
  return { formula: batch.formula || batch.ion || null, ion: !batch.formula && Boolean(batch.ion) }
})
const batchCount = computed(() => agreementLine(batchOpened.value?.batch ?? {}))
// How many of those samples another engine read, where any did (enginesLine).
const batchEngines = computed(() => {
  const batch = batchOpened.value?.batch
  return batch ? enginesLine(batch.engines, batch.present) : ''
})
const BATCH_ENGINES_TOOLTIP =
  "The samples where another engine's published run or imported batch result read this peak; " +
  "they vote in the batch beside Mascope's own readings"
const BATCH_COUNT_TOOLTIP =
  "How many of the batch's samples have this batch peak, and how many of those with a " +
  'formula for it have the consensus formula. A sample with no formula for the peak is ' +
  'not counted as disagreeing.'
// The hand's mark, beside the chips: a sample's row assigned by hand, or a
// batch peak pinned by hand.
const handMark = computed(() =>
  batchAnswer?.value ? batchAnswer.value.hand : handRowMark(focusedAssignment.value)
)
const others = computed(() => {
  const { others = [], rest = 0 } = batchAnswer?.value ?? {}
  const read = (n) => `${n} ${n === 1 ? 'has' : 'have'}`
  return [
    ...others.map(({ formula, count }) => ({ lead: read(count), formula })),
    ...(rest ? [{ lead: `${read(rest)} other formulas`, formula: null }] : [])
  ]
})
const batchTierCap = computed(() => {
  const batch = batchOpened.value?.batch
  return batch ? holdingCap(batch.tierReasons, batch.tier) : null
})

// Then the sample the card shows: the brightest of those that hold it, or the
// one *Other samples* stepped to. Opened from a row's level, the samples are
// those it is stated of.
const batchShowing = computed(() => {
  const opened = batchOpened.value
  if (!opened) return ''
  const which = opened.level ? ` at ${opened.level}` : ''
  const place =
    opened.index === 0
      ? opened.level
        ? `the brightest of ${opened.count}${which}`
        : 'the brightest'
      : `${opened.index + 1} of ${opened.count}${which}, by intensity`
  return `Showing ${opened.name}, ${place}.`
})

// Then whether that sample agrees: the formula under the line is its own run's.
// Where it reads another, that formula is named in the mono face.
const OWN_READS = "This sample's run assigned "
const agreement = computed(() => {
  const { state, formula } = batchAgreement.value ?? {}
  const own = formula ? { formula, end: '.' } : { formula: null, end: '' }
  if (state === 'agrees') return { lead: 'This sample agrees.', formula: null, end: '' }
  if (state === 'none') {
    return { lead: "This sample's run assigned no formula to this peak.", formula: null, end: '' }
  }
  if (state === 'unsettled') {
    const settled = "The batch's consensus is not settled."
    return formula ? { lead: `${settled} ${OWN_READS}`, ...own } : { lead: settled, ...own }
  }
  return { lead: OWN_READS, ...own }
})

// The ion line: how the ion was made and what it is, where its peak sits, and
// which line of the ion the peak is - "[M+HCOO]- → C3H3O4- · m/z 103.0035 · M0" -
// then where the row came from. The mechanism leads it as a chemist writes the
// pair; the ion that heads the card is not repeated.
const ionParts = computed(() => {
  const row = focusedAssignment.value
  if (!row) return []
  const isotope = evidenceRow.value?.isotope_label
  const line = isotope ? formatIsotopeLabel(isotope) : isFamilyHead(row) ? 'M0' : null
  return [
    row.ion_formula && !headlineIsIon.value
      ? { key: 'ion', text: row.ion_formula, tooltip: 'Ion formula' }
      : null,
    row.sample_peak_mz != null
      ? {
          key: 'mz',
          text: `m/z ${num.mz.format(row.sample_peak_mz)}`,
          tooltip: batchAnswer
            ? "The batch peak's m/z, which groups the peaks of its samples"
            : 'Measured m/z'
        }
      : null,
    line
      ? {
          key: 'isotope',
          text: line,
          tooltip: 'Which isotope peak of the ion this is. M0 is the monoisotopic peak.'
        }
      : null,
    row.source
      ? {
          key: 'source',
          text: sourceLabel(row.source),
          tooltip: isClaimedLine(row) ? CLAIMED_LINE : sourceLine(row.source),
          src: true
        }
      : null
  ].filter(Boolean)
})

const provisional = TIERING_PROVISIONAL
</script>

<template>
  <div class="answer" data-testid="answer">
    <!-- A list's name for the formula is the first thing a reader checks the
         assignment against, so it is named outright, over the formula. -->
    <div v-if="listedAs || targetAs" class="identity" data-testid="identity">
      <!-- What the target stands for, labelled as the target's: where a list
           names the same structure it is one candidate with both labels. -->
      <div
        v-if="targetAs"
        class="ev listed"
        data-testid="target-as"
        v-tooltip.top="
          targetAs.identity ? candidatesTooltip(targetAs, listedAs) : targetTooltip(targetAs)
        "
      >
        <span class="v"
          ><span class="pi ph ph-target" /> {{ targetName(targetAs)
          }}<template v-if="targetMore(targetAs, listedAs)">
            +{{ targetMore(targetAs, listedAs) }}</template
          ></span
        >
        <span class="k"
          >target<template v-if="targetAs.identity">
            &middot; reference list<span v-if="!listedAs.matched" class="potential">
              &middot; potential</span
            ></template
          ></span
        >
        <span v-if="targetAs.identity?.source" class="list-source">{{
          targetAs.identity.source
        }}</span>
        <span v-if="targetAs.unlisted" class="list-tags">
          <span class="list-tag" data-testid="target-unlisted">unlisted</span>
        </span>
        <span v-if="targetAs.identity && listingTags(listedAs).length" class="list-tags">
          <span
            v-for="tag in listingTags(listedAs)"
            :key="tag"
            class="list-tag"
            :data-testid="`list-tag-${tag}`"
            >{{ tag }}</span
          >
        </span>
      </div>
      <div
        v-if="listedAs && !targetAs?.identity"
        class="ev listed"
        data-testid="listed-as"
        v-tooltip.top="listingTooltip(listedAs)"
      >
        <span class="v">{{ listingName(listedAs) }}</span>
        <span class="k"
          >reference list<span v-if="!listedAs.matched" class="potential">
            &middot; potential</span
          ></span
        >
        <span v-if="listingSource(listedAs)" class="list-source">{{
          listingSource(listedAs)
        }}</span>
        <!-- How the list reads its compounds, background for the siloxanes:
             said beside the name, explained in the tooltip, never weighed. -->
        <span v-if="listingTags(listedAs).length" class="list-tags">
          <span
            v-for="tag in listingTags(listedAs)"
            :key="tag"
            class="list-tag"
            :data-testid="`list-tag-${tag}`"
            >{{ tag }}</span
          >
        </span>
      </div>
    </div>
    <!-- The card's heading, which takes the focus when a batch peak's card
         opens (PaneBatchPeak). -->
    <div class="insp-title" role="heading" aria-level="2" tabindex="-1" data-card-heading>
      <span
        class="insp-formula"
        v-tooltip.top="
          focusedAssignment.assigned_formula
            ? 'Neutral formula'
            : headlineIsIon
              ? 'Ion formula: this peak is assigned an ion only, not a compound of the sample'
              : focusedAssignment.role === 'artifact'
                ? 'A peak the detector made, not an ion'
                : null
        "
        >{{
          focusedAssignment.assigned_formula ||
          focusedAssignment.ion_formula ||
          (focusedAssignment.role === 'artifact' ? 'Artifact' : 'Unassigned')
        }}</span
      >
    </div>
    <!-- With no formula the headline is the word "Unassigned", or the ion a
         peak the source made is, so the peak itself has to name the card. -->
    <div v-if="!focusedAssignment.assigned_formula" class="insp-sub" data-testid="peak-summary">
      {{ peakSummary }}
    </div>
    <div v-if="ionization || ionParts.length" class="insp-sub ion-line" data-testid="ion-line">
      <span
        v-if="ionization"
        class="ion-mechanism"
        data-testid="ionization"
        v-tooltip.top="ionizationTooltip"
        >{{ ionization }}</span><template v-for="(part, index) in ionParts" :key="part.key"
        ><span v-if="index === 0 && ionization && part.key === 'ion'" class="sep"> → </span
        ><span v-else-if="index || ionization" class="sep"> &middot; </span
        ><span :class="{ src: part.src }" :data-part="part.key" v-tooltip.top="part.tooltip">{{
          part.text
        }}</span></template
      >
    </div>
    <!-- One row of chips: this server's tier, the producing engine's beside
         it where the run was imported, the identification level and the
         engine's level beside it, the hand of a row assigned by hand, and the
         verdict. It wraps in a narrow column. -->
    <div class="insp-tiers chips" data-testid="chips">
      <BaseTierTag
        :tier="focusedAssignment.tier"
        :evidence="focusedAssignment.evidence"
        :role="chipRole"
        :source="focusedAssignment.source"
        :claimed="isClaimedLine(focusedAssignment)"
        :cap="tierChipCap"
        :showHand="false"
        v-help.right="{
          title: 'Confidence Tiers',
          helpKey: 'assignment-tiers',
          doc: app.ui.help.docUrl('how-it-works/peak-assignment/#confidence-tiers')
        }"
      />
      <!-- The producing engine's own verdict, spelled out: the disagreement is
           the reason to open an imported row at all. It is given no evidence -
           the evidence is this server's product and did not produce it. -->
      <BaseTierTag
        v-if="focusedAssignment.engine_tier"
        :tier="focusedAssignment.engine_tier"
        :tooltip="engineTierTooltip"
      />
      <BaseLevelTag
        v-if="identificationLevel"
        :level="identificationLevel.level"
        :role="chipRole"
        :tooltip="identificationLevel.tooltip"
        :fromBatch="identificationLevel.fromBatch"
      />
      <!-- The producing engine's own level, beside the run's as its tier is
           beside the tier. An imported row has no level of this server's, so
           this is the only level chip it shows. -->
      <BaseLevelTag
        v-if="engineLevel"
        class="engine-level"
        :level="engineLevel"
        :tooltip="engineLevelTooltip"
      />
      <!-- Right of the tier and the level, as in the ledger. -->
      <BaseEvidenceBadge
        v-if="handMark"
        mark="manual"
        plain
        :record="handMark"
        data-testid="hand-row-mark"
      />
      <BaseVerdictBadge
        v-if="verification && verifiable"
        :record="verification"
        :conflict="anchorConflict"
        compact
      />
    </div>
    <!-- The batch scope: how firm the batch's reading is. How many samples
         hold the peak and agree, what the others read, the two formulas where
         it is not settled, and the way down where one sample holds it. -->
    <div v-if="batchAnswer" class="batch-opened" data-testid="batch-firmness">
      <span class="pi ph ph-stack" aria-hidden="true" />
      <span data-testid="batch-agreement-count" v-tooltip.top="BATCH_COUNT_TOOLTIP">{{
        batchAnswer.agreement
      }}</span>
      <span
        v-for="entry in others"
        :key="entry.lead + entry.formula"
        class="batch-other"
        data-testid="batch-other-reading"
      >
        &middot; {{ entry.lead }}
        <span v-if="entry.formula" class="mono">{{ entry.formula }}</span></span
      >
      <div v-if="batchAnswer.split" class="batch-split" data-testid="batch-split">
        {{ batchAnswer.split }}.
      </div>
      <Button
        v-if="batchAnswer.only"
        label="Open the sample"
        size="small"
        text
        icon="pi ph ph-arrow-right"
        icon-pos="right"
        class="batch-step"
        data-testid="batch-open-sample"
        @click="openMember(batchAnswer.only)"
      />
    </div>
    <!-- Opened from the batch ledger: the batch's reading, the sample this
         is and whether it agrees, and the way to the next one that holds the
         batch peak. A state, said in the note's muted text. -->
    <div v-if="batchOpened" class="batch-opened" data-testid="batch-opened">
      <span class="pi ph ph-stack" aria-hidden="true" />
      <span class="batch-reading" data-testid="batch-reading"
        >Batch:
        <span
          v-if="batchConsensus.formula"
          class="mono"
          data-testid="batch-consensus"
          v-tooltip.top="
            batchConsensus.ion
              ? 'The ion the batch assigned to this peak, not a compound of the sample'
              : 'The formula the batch settled on for this peak, by a vote over its samples'
          "
          >{{ batchConsensus.formula }}</span><template v-else>no consensus formula</template>
        <BaseTierTag
          v-if="batchOpened.batch.tier"
          class="batch-tier"
          :tier="batchOpened.batch.tier"
          :role="batchOpened.batch.role"
          :cap="batchTierCap"
        /><template v-if="batchCount">
          &middot;
          <span data-testid="batch-count" v-tooltip.top="BATCH_COUNT_TOOLTIP">{{
            batchCount
          }}</span></template
        ><template v-if="batchEngines">
          &middot;
          <span data-testid="batch-engines" v-tooltip.top="BATCH_ENGINES_TOOLTIP">{{
            batchEngines
          }}</span></template
        >.</span
      >
      {{ ' ' }}<span class="batch-showing" data-testid="batch-showing">{{ batchShowing }}</span>
      <template v-if="batchAgreement">
        {{ ' '
        }}<span class="batch-agreement" data-testid="batch-agreement"
          >{{ agreement.lead
          }}<span v-if="agreement.formula" class="mono" data-testid="batch-own-formula">{{
            agreement.formula
          }}</span
          >{{ agreement.end }}</span
        >
      </template>
      <Button
        v-if="batchOpened.next"
        label="Other samples"
        size="small"
        text
        icon="pi ph ph-arrow-right"
        icon-pos="right"
        class="batch-step"
        data-testid="batch-other-samples"
        v-tooltip.top="`Open the next sample with this batch peak: ${batchOpened.next}`"
        @click="nextSample"
      />
      <Button
        label="Open the batch peak"
        size="small"
        text
        icon="pi ph ph-arrow-up"
        icon-pos="right"
        class="batch-step"
        data-testid="batch-open-peak"
        v-tooltip.top="'Open the card of the batch peak this sample was opened from (Whole batch)'"
        @click="openBatchPeak"
      />
    </div>
    <!-- The tiering is still being built: said as a caption under the chips,
         not as a chip of its own. -->
    <div
      v-if="provisional"
      class="caption provisional"
      data-testid="tiering-provisional"
      v-tooltip.top="provisional.tooltip"
    >
      tier rules {{ provisional.label }}
    </div>
  </div>
</template>

<style scoped>
.answer {
  display: flex;
  flex-direction: column;
  gap: 0.3rem;
}
.identity {
  display: flex;
  flex-direction: column;
  gap: 0.15rem;
}
.listed {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 0 0.4rem;
  cursor: default;
}
/* The listed name, then its list: what a list calls the formula, and whose
   word it is. */
.listed .v {
  flex-basis: 100%;
  font-weight: 500;
  overflow-wrap: anywhere;
}
.listed .k,
.listed .list-source {
  color: var(--p-text-muted-color);
  font-size: var(--card-text-sm);
  overflow-wrap: anywhere;
}
.list-tags {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 0.25rem;
}
.list-tag {
  padding: 0 0.3rem;
  border: 1px solid var(--p-content-border-color);
  border-radius: 0.25rem;
  color: var(--p-text-muted-color);
  font-size: var(--card-text-sm);
}
.insp-title {
  min-width: 0;
}
/* The formula, large: the one thing the card is about. */
.insp-formula {
  font-family: var(--font-mono);
  font-size: var(--card-text-lg);
  font-weight: 700;
  overflow-wrap: anywhere;
}
.insp-sub {
  color: var(--p-text-muted-color);
  font-family: var(--font-mono);
  font-size: var(--card-text-sm);
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
.ion-mechanism {
  color: var(--p-text-color);
  cursor: default;
}
.ion-line .src {
  font-family: var(--font-sans, inherit);
}
.chips {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.35rem;
}
/* One run of text: the icon, the sentence and its action wrap as words do. */
.batch-opened {
  font-size: var(--card-text-sm);
  overflow-wrap: anywhere;
}
.batch-opened > .pi {
  margin-right: 0.35rem;
}
.batch-opened .mono {
  font-family: var(--font-mono);
  font-weight: 500;
}
.batch-tier {
  margin-left: 0.25rem;
  vertical-align: baseline;
}
.batch-showing,
.batch-other,
.batch-agreement {
  color: var(--p-text-muted-color);
}
.batch-step {
  display: inline-flex;
  padding: 0 0.25rem;
  font-size: inherit;
  vertical-align: baseline;
}
.caption {
  color: var(--p-text-muted-color);
  font-size: var(--card-text-sm);
  cursor: help;
}
</style>
