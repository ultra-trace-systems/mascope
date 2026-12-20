<script setup>
import { computed } from 'vue'

import Button from 'primevue/button'

import {
  NOT_RECORDED,
  REFUSED_HEADING,
  REFUSED_TOOLTIP,
  nextStep,
  refusedRows,
  searchedWith,
  unexplainedRecord,
  unexplainedSentence
} from '@/lib/unexplained'

import { useCard } from './useCard.js'

// Why the focused peak has no formula, where the Why box of a formula would
// stand (MAS-1656): one sentence on whether the run searched it, over which
// elements and window, and how many formulas it refused; the closest refused
// formulas, headed so that nobody reads them as suggestions; and the next
// step where a setting would reach the peak. A run made before the record says
// that it did not record why, and guesses nothing. A row the source or the
// detector made is not "without a formula": its own statement stands there
// (CardSource).
const { app, focusedAssignment, provenance, source, assignSample, assignRefusal } = useCard()

const shown = computed(() => {
  const row = focusedAssignment.value
  return Boolean(row) && !row.assigned_formula && !row.ion_formula && !source.value
})
const record = computed(() => unexplainedRecord(focusedAssignment.value, provenance.value))
// What the run searched with, its untargeted switch and its limit against
// the ceiling included, so neither the sentence nor the step guesses.
const searched = computed(() => searchedWith(app.data.peakAssignment.peak.run))
const sentence = computed(() =>
  record.value ? unexplainedSentence(record.value, searched.value) : NOT_RECORDED
)
const refused = computed(() => refusedRows(record.value))
const step = computed(() => nextStep(record.value, 'sample', searched.value))
</script>

<template>
  <section
    v-if="shown"
    class="unexplained"
    data-testid="unexplained"
    v-help.right="{
      title: 'Why no formula',
      helpKey: 'assignment-unexplained',
      doc: app.ui.help.docUrl('how-it-works/peak-assignment/#why-a-peak-has-no-formula')
    }"
  >
    <h3 class="title">Why no formula</h3>
    <p
      :class="['sentence', { muted: !record }]"
      :data-testid="record ? 'unexplained-sentence' : 'unexplained-not-recorded'"
      :data-reason="record?.reason"
    >
      {{ sentence }}
    </p>
    <div v-if="refused.length" class="refused" data-testid="refused">
      <span class="refused-heading" v-tooltip.top="REFUSED_TOOLTIP">{{ REFUSED_HEADING }}</span>
      <ul class="refused-list">
        <li
          v-for="entry in refused"
          :key="entry.formula"
          class="refused-row"
          data-testid="refused-row"
        >
          <span class="refused-formula">{{ entry.formula }}</span>
          <span class="refused-error">{{ entry.error }}</span>
          <span class="refused-test" v-tooltip.left="entry.testTooltip || null">{{
            entry.test
          }}</span>
        </li>
      </ul>
    </div>
    <div v-if="step" class="next-step" data-testid="next-step" :data-kind="step.kind">
      <span class="pi ph ph-arrow-right step-icon" aria-hidden="true" />
      <span class="step-text"
        ><template v-for="(part, index) in step.parts" :key="index"
          ><b v-if="part.bold">{{ part.text }}</b
          ><template v-else>{{ part.text }}</template></template
        ></span
      >
      <!-- The reason sits on a wrapper: a disabled button gets no hover. -->
      <span class="step-action" v-tooltip.top="assignRefusal || null">
        <Button
          label="Assign sample"
          icon="pi ph ph-magic-wand"
          size="small"
          severity="secondary"
          text
          data-testid="next-step-open"
          :disabled="Boolean(assignRefusal)"
          @click="assignSample"
        />
      </span>
    </div>
  </section>
</template>

<style scoped>
.unexplained {
  display: flex;
  flex-direction: column;
  gap: 0.4rem;
  padding: 0.6rem 0.7rem;
  border: 1px solid var(--p-content-border-color);
  border-radius: 6px;
}
.title {
  margin: 0;
  font-size: var(--card-text-base);
  font-weight: 700;
}
.sentence {
  margin: 0;
  font-size: var(--card-text-sm);
  line-height: 1.35;
}
.sentence.muted {
  color: var(--p-text-muted-color);
}
.refused {
  display: flex;
  flex-direction: column;
  gap: 0.2rem;
}
.refused-heading {
  align-self: flex-start;
  color: var(--p-text-muted-color);
  font-size: var(--card-text-sm);
  font-weight: 500;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  cursor: default;
}
.refused-list {
  display: flex;
  flex-direction: column;
  gap: 0.1rem;
  margin: 0;
  padding: 0;
  list-style: none;
}
.refused-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  gap: 0.6rem;
  align-items: baseline;
  color: var(--p-text-muted-color);
  font-size: var(--card-text-sm);
}
.refused-formula {
  overflow-wrap: anywhere;
  text-decoration: line-through;
  text-decoration-color: color-mix(in srgb, currentColor 45%, transparent);
}
.refused-error {
  font-variant-numeric: tabular-nums;
}
.refused-test {
  cursor: default;
}
.next-step {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.3rem 0.5rem;
  font-size: var(--card-text-sm);
}
.step-icon {
  color: var(--p-text-muted-color);
}
.step-text {
  flex: 1 1 12rem;
  min-width: 0;
}
.step-action {
  display: inline-flex;
}
</style>
