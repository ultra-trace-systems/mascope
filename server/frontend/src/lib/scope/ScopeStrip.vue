<script setup>
import { computed } from 'vue'

import { useApp } from '@/stores'
import { RANGE_PRESETS, exploreAvailable } from '@/stores/ui/scope'

import CoverageStrip from './CoverageStrip.vue'
import { batchOffset, durationLabel, wallTime, windowSpan, zoneLabel } from './window'

/**
 * The scope strip under the top bar of the batch view
 * (docs/dev/time_scopes.md, section 4.5): the batch's instruments and modes,
 * the range control, and the coverage strip to brush a window on. On a batch
 * the live ranges are Batch and Window; the range presets belong to Explore,
 * and are drawn disabled until it ships. Picking one then hands the batch's
 * instruments and modes over to Explore (section 4.6).
 */
const app = useApp()
const scope = computed(() => app.ui.scope)

const samples = computed(() =>
  (app.data.sample.list ?? []).filter(
    (sample) => sample.sample_batch_id == app.data.batch.focusedId
  )
)
const inScope = computed(() => {
  const ids = new Set(app.data.sample.inScope.map((sample) => sample.sample_item_id))
  return samples.value.filter((sample) => ids.has(sample.sample_item_id))
})

const offset = computed(() => batchOffset(samples.value))
const zone = computed(() => zoneLabel(offset.value))

const distinct = (values) => [...new Set(values.filter((value) => value != null && value !== ''))]
const instruments = computed(() => distinct(samples.value.map((sample) => sample.instrument)))
const modeNames = computed(
  () =>
    new Map(
      (app.data.ionization.mode.list ?? []).map((mode) => [
        mode.ionization_mode_id,
        mode.ionization_mode_name
      ])
    )
)
const modeIds = computed(() => distinct(samples.value.map((sample) => sample.ionization_mode_id)))
const modes = computed(() => modeIds.value.map((id) => modeNames.value.get(id) ?? id))

const current = computed(() => scope.value.active)
const span = computed(() => windowSpan(current.value))

const windowLabel = computed(() => {
  const s = span.value
  if (!s) return null
  return `${wallTime(s.t0, offset.value)} to ${wallTime(s.t1, offset.value)} (${durationLabel(s.t1 - s.t0)})`
})
const countLabel = computed(() => {
  const total = samples.value.length
  const unit = total === 1 ? 'sample' : 'samples'
  return current.value ? `${inScope.value.length} of ${total} ${unit}` : `${total} ${unit}`
})

const exploreReady = exploreAvailable()
const PRESET_TOOLTIP =
  'A range across batches opens in Explore, which this version of Mascope does not have yet'

function pickPreset(value) {
  if (!exploreReady) return
  scope.value.toExplore(value, { instruments: instruments.value, modes: modeIds.value })
}

const onBrush = (brushed) => scope.value.setWindow(brushed)
const clear = () => scope.value.clear()
</script>

<template>
  <section
    class="scope-strip"
    data-testid="scope-strip"
    aria-label="Scope"
    v-help.bottom="{
      message: `
        <h1>Scope</h1>
        <p>
        What the batch view shows: the whole <b>Batch</b>, or a <b>Window</b> inside it.
        Drag across the coverage strip to set a window; the sample list, the batch
        ledger and the batch charts follow it. <b>Clear</b> returns to the whole batch.
        </p>
        <p>Times are the instrument's clock, ${zone}.</p>`,
      doc: app.ui.help.docUrl('getting-started/first-steps/#a-window-inside-the-batch')
    }"
  >
    <div class="chips">
      <span
        v-for="name in instruments"
        :key="`i-${name}`"
        class="chip"
        data-testid="scope-instrument"
        v-tooltip.bottom="'Instrument'"
      >
        <span class="pi pi-desktop" />{{ name }}
      </span>
      <span
        v-for="name in modes"
        :key="`m-${name}`"
        class="chip"
        data-testid="scope-mode"
        v-tooltip.bottom="'Ionization mode'"
      >
        <span class="pi pi-bolt" />{{ name }}
      </span>
    </div>

    <div class="ranges" role="group" aria-label="Range">
      <button
        type="button"
        class="range"
        :class="{ on: !current }"
        :aria-pressed="!current"
        data-testid="scope-batch"
        @click="clear"
      >
        Batch
      </button>
      <button
        type="button"
        class="range"
        :class="{ on: Boolean(current), off: !current }"
        :aria-pressed="Boolean(current)"
        :aria-disabled="!current || undefined"
        data-testid="scope-window"
        v-tooltip.bottom="current ? windowLabel : 'Drag across the coverage strip to set a window'"
      >
        Window
      </button>
      <span class="divider" />
      <button
        v-for="preset in RANGE_PRESETS"
        :key="preset.value"
        type="button"
        class="range"
        :class="{ off: !exploreReady }"
        :aria-disabled="!exploreReady || undefined"
        :data-testid="`scope-preset-${preset.value}`"
        v-tooltip.bottom="exploreReady ? null : PRESET_TOOLTIP"
        @click="pickPreset(preset.value)"
      >
        {{ preset.label }}
      </button>
    </div>

    <CoverageStrip :samples="samples" :window="current" :offset="offset" @brush="onBrush" />

    <div class="state">
      <span class="count" data-testid="scope-count">{{ countLabel }}</span>
      <span class="zone" v-tooltip.bottom="'The instrument\'s clock'">{{ zone }}</span>
      <span
        v-if="current && app.data.batchPeakWindow?.error"
        class="pi pi-exclamation-triangle warn"
        data-testid="scope-ledger-error"
        role="img"
        aria-label="The batch ledger counts the whole batch"
        v-tooltip.bottom="
          'The batch ledger could not be narrowed to the window, and counts the whole batch'
        "
      />
      <button
        v-if="current"
        type="button"
        class="clear"
        data-testid="scope-clear"
        aria-label="Clear the window"
        v-tooltip.bottom="'Back to the whole batch'"
        @click="clear"
      >
        <span class="pi pi-times" /> Clear
      </button>
    </div>
  </section>
</template>

<style scoped>
.scope-strip {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-1) var(--space-2);
  border: 1px solid var(--p-content-border-color);
  border-radius: 6px;
  min-width: 0;
  font-size: var(--text-sm);
}
.chips,
.ranges,
.state {
  display: flex;
  align-items: center;
  gap: var(--space-1);
  flex: none;
}
.chip {
  display: inline-flex;
  align-items: center;
  gap: var(--space-1);
  padding: 0 var(--space-2);
  border-radius: 999px;
  border: 1px solid var(--p-content-border-color);
  color: var(--p-text-color);
  white-space: nowrap;
}
.chip .pi {
  font-size: var(--text-sm);
  color: var(--p-text-muted-color);
}
.range,
.clear {
  font: inherit;
  padding: 0 var(--space-1);
  border: 1px solid var(--p-content-border-color);
  border-radius: 4px;
  background: transparent;
  color: var(--p-text-color);
  cursor: pointer;
  white-space: nowrap;
}
.range:hover,
.clear:hover {
  background: var(--p-content-hover-background);
}
.range.on {
  border-color: var(--p-primary-color);
  color: var(--p-primary-color);
}
/* A range not live here keeps its pointer events, so its tooltip can say why. */
.range.off {
  opacity: 0.5;
  cursor: not-allowed;
}
.divider {
  width: 1px;
  align-self: stretch;
  background: var(--p-content-border-color);
  margin: 0 var(--space-1);
}
.count {
  white-space: nowrap;
}
.zone {
  color: var(--p-text-muted-color);
  white-space: nowrap;
}
.warn {
  color: var(--p-orange-500);
}
</style>
