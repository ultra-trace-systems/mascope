<script setup>
import { computed, ref } from 'vue'

import { num } from '@/lib/formatters'
import { memberName } from './batchReadings.js'
import { useCard } from './useCard.js'

// The batch scope's samples strip: one slot per sample of the batch in
// acquisition order, a tick where the sample holds the peak and a gap where it
// does not (docs/dev/assignment_ledger_and_card.md, section 4.4). A tick's
// height is the intensity and its colour the member's tier, or the formula it
// reads where the consensus is not settled. A tick opens its sample.
//
// One Tab stop: the arrow keys, Home and End step through the ticks, over the
// gaps, and Enter opens one. With a modifier held a key is the browser's
// (Alt+Left is its Back). The line under the ticks says what the tick under
// the pointer or the focus is, so no tick needs a tooltip of its own.
const { strip, openMember } = useCard()

const ticks = computed(() => strip.value.slots.filter((slot) => slot.member))

// The tick the arrow keys stand on, by its sample, so it keeps its place when
// the members are read again; the first one until one is reached.
const currentId = ref(null)
const current = computed(
  () => ticks.value.find((slot) => slot.id === currentId.value) ?? ticks.value[0] ?? null
)
// The tick under the pointer, else the one with the focus.
const hoveredId = ref(null)
const focusedId = ref(null)
const tickOf = (id) => ticks.value.find((slot) => slot.id === id)
const described = computed(() => tickOf(hoveredId.value) ?? tickOf(focusedId.value) ?? null)

const root = ref(null)
const STEPS = { ArrowRight: 1, ArrowLeft: -1, Home: -Infinity, End: Infinity }
function onKey(event) {
  const step = STEPS[event.key]
  if (step === undefined || !ticks.value.length) return
  if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
  event.preventDefault()
  const last = ticks.value.length - 1
  const at = Math.min(last, Math.max(0, ticks.value.indexOf(current.value) + step))
  root.value.querySelectorAll('button')[at].focus()
}
function onFocus(slot) {
  currentId.value = slot.id
  focusedId.value = slot.id
}

const describe = ({ name, member }) =>
  [
    name,
    member.intensity == null
      ? 'no intensity'
      : `intensity ${num.peakIntensity.format(member.intensity)}`,
    memberName(member),
    member.formula,
    member.runFormula && `its own run assigned ${member.runFormula}, which the batch changed`
  ]
    .filter(Boolean)
    .join(' \u00b7 ')
const summary = computed(
  () => `In ${ticks.value.length} of ${strip.value.slots.length} samples, by acquisition time`
)
</script>

<template>
  <section class="strip" data-testid="samples-strip">
    <div
      ref="root"
      class="slots"
      role="toolbar"
      aria-label="Samples that hold this batch peak, in acquisition order"
      @keydown="onKey"
      @focusout="focusedId = null"
    >
      <template v-for="slot in strip.slots" :key="slot.id">
        <button
          v-if="slot.member"
          type="button"
          class="slot tick"
          data-testid="strip-tick"
          :data-tone="slot.tone"
          :tabindex="slot === current ? 0 : -1"
          :aria-label="`Open ${describe(slot)}`"
          @click="openMember(slot.member)"
          @focus="onFocus(slot)"
          @pointerenter="hoveredId = slot.id"
          @pointerleave="hoveredId = null"
        >
          <span
            :class="['bar', `tone-${slot.tone}`]"
            :style="{ height: `${(slot.height * 100).toFixed(1)}%` }"
          />
        </button>
        <span v-else class="slot" data-testid="strip-gap" aria-hidden="true" />
      </template>
    </div>
    <!-- One place for both, so pointing along the ticks moves nothing below:
         what the tick is, else the count and what the colours say. -->
    <div class="readout">
      <div data-testid="strip-caption">{{ described ? describe(described) : summary }}</div>
      <ul v-if="!described && strip.legend.length" class="legend" data-testid="strip-legend">
        <li v-for="entry in strip.legend" :key="entry.tone">
          <span :class="['swatch', `tone-${entry.tone}`]" aria-hidden="true" />
          <span :class="{ mono: entry.formula }">{{ entry.label }}</span>
        </li>
      </ul>
    </div>
  </section>
</template>

<style scoped>
.strip {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
}
/* The slots share the width, a few of them no wider than a bar should be. A
   batch of about 90 samples fits the default column at 3px each, a bar and
   the gap beside it; a larger one scrolls. */
.slots {
  display: flex;
  align-items: stretch;
  height: 3.2rem;
  padding: 3px 3px 0;
  overflow-x: auto;
  scrollbar-width: thin;
  border-bottom: 1px solid var(--p-content-border-color);
}
.slot {
  display: flex;
  flex: 1 0 3px;
  align-items: flex-end;
  max-width: 1.5rem;
  padding: 0 1px 0 0;
}
.tick {
  border: none;
  border-radius: 2px;
  background: none;
  cursor: pointer;
}
.tick:hover,
.tick:focus-visible {
  background: var(--p-content-hover-background);
}
.tick:focus-visible {
  outline: 2px solid var(--p-primary-color);
  outline-offset: 0;
}
.bar {
  width: 100%;
  border-radius: 1px 1px 0 0;
}
.bar,
.swatch {
  background: var(--p-text-muted-color);
}
.tone-assigned {
  background: var(--state-success);
}
.tone-candidate {
  background: var(--state-warning);
}
.tone-reagent,
.tone-artifact {
  background: var(--role-reagent);
}
/* Nothing read there: pale, since an outline fills a bar this narrow. */
.tone-unassigned,
.tone-neither {
  background: color-mix(in srgb, var(--p-text-muted-color) 40%, transparent);
}
/* The two formulas of a split are series, not states: the first two colours
   of a chart of few series (frontend_design_system.md, section 3). */
.tone-first {
  background: var(--p-primary-color);
}
.tone-second {
  background: var(--state-info);
}
.readout {
  min-height: 2.6em;
  color: var(--p-text-muted-color);
  font-size: var(--card-text-sm);
  line-height: 1.3;
  overflow-wrap: anywhere;
}
.legend {
  display: flex;
  flex-wrap: wrap;
  gap: 0.1rem 0.75rem;
  margin: 0;
  padding: 0;
  list-style: none;
}
.legend li {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
}
.swatch {
  width: 8px;
  height: 8px;
}
.mono {
  font-family: var(--font-mono);
}
</style>
