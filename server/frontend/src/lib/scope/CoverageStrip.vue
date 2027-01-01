<script setup>
import { computed, ref } from 'vue'

import { barsExtent, coverage, makeWindow, windowSpan, wallTime } from './window'

/**
 * The coverage strip: where samples lie in acquisition time. Dragging across
 * it brushes a window, which it emits; the window in force is drawn over it,
 * with what lies inside it in the accent colour.
 *
 * One component for two sources (decision 13 of docs/dev/time_scopes.md):
 *
 * - `samples`, the open batch's: one mark per sample at its middle over the
 *   span it covers, so the gaps between them show;
 * - `bars`, the finder's counts per month: one bar per span that holds any, as
 *   high as its share of the fullest. A click on one brushes its span, the
 *   finest the counts tell apart.
 */
const props = defineProps({
  /** The samples to draw: records with `datetime_utc` (or `datetime`), `t0`, `t1`. */
  samples: { type: Array, default: () => [] },
  /**
   * The counts to draw in their place: `{id, start, end, count}`, the ends in
   * ms and `id` what the span is called. Null draws the samples.
   */
  bars: { type: Array, default: null },
  /** The window in force, `{t0, t1}`, or null for none. */
  window: { type: Object, default: null },
  /** The acquisition clock's offset from UTC in ms, for the labels. */
  offset: { type: Number, default: 0 }
})

const emit = defineEmits(['brush'])

// A drag shorter than this is a click, and sets no window.
const MIN_DRAG_PX = 3

const extent = computed(() => (props.bars ? barsExtent(props.bars) : coverage(props.samples)))
const span = computed(() => windowSpan(props.window))

/** Where an instant falls along the strip, 0 to 100. */
const at = (ms) => {
  const e = extent.value
  if (!e) return 0
  return Math.min(100, Math.max(0, ((ms - e.start) / (e.end - e.start)) * 100))
}

const inside = (mark) => {
  const s = span.value
  return Boolean(s) && mark.start >= s.t0 && mark.start <= s.t1
}

const marks = computed(() =>
  (extent.value?.marks ?? []).map((mark) => ({
    id: mark.id,
    x: at(mark.at),
    from: at(mark.start),
    width: Math.max(at(mark.end) - at(mark.start), 0),
    inside: inside(mark)
  }))
)

// A month of one sample beside one of ten thousand still shows.
const MIN_BAR_HEIGHT = 1.5
const bars = computed(() => {
  const given = props.bars ?? []
  const fullest = Math.max(...given.map((bar) => bar.count), 1)
  const s = span.value
  return given.map((bar) => {
    const height = Math.max((bar.count / fullest) * 9, MIN_BAR_HEIGHT)
    return {
      id: bar.id,
      count: bar.count,
      x: at(bar.start),
      width: at(bar.end) - at(bar.start),
      y: 10 - height,
      height,
      // A span the window takes any part of.
      inside: Boolean(s) && bar.start < s.t1 && bar.end > s.t0
    }
  })
})

// The window drawn: the drag under way, else the window in force.
const svg = ref(null)
const drag = ref(null)
const shownSpan = computed(() => {
  if (drag.value && drag.value.moved) {
    return {
      t0: Math.min(drag.value.from, drag.value.to),
      t1: Math.max(drag.value.from, drag.value.to)
    }
  }
  return span.value
})
const brushBox = computed(() => {
  const s = shownSpan.value
  if (!s || !extent.value) return null
  const x0 = at(s.t0)
  const x1 = at(s.t1)
  return { x: x0, width: Math.max(x1 - x0, 0.2) }
})

/** The instant under a pointer, or null where the strip has no width. */
const timeAt = (clientX) => {
  const e = extent.value
  const rect = svg.value?.getBoundingClientRect()
  if (!e || !rect || !(rect.width > 0)) return null
  const fraction = Math.min(1, Math.max(0, (clientX - rect.left) / rect.width))
  return e.start + fraction * (e.end - e.start)
}

function onPointerDown(event) {
  if (event.button !== 0) return
  const t = timeAt(event.clientX)
  if (t == null) return
  drag.value = { from: t, to: t, x: event.clientX, moved: false }
  event.currentTarget.setPointerCapture?.(event.pointerId)
}

function onPointerMove(event) {
  if (!drag.value) return
  const t = timeAt(event.clientX)
  if (t == null) return
  drag.value = {
    ...drag.value,
    to: t,
    moved: drag.value.moved || Math.abs(event.clientX - drag.value.x) >= MIN_DRAG_PX
  }
}

function onPointerUp(event) {
  const done = drag.value
  drag.value = null
  if (!done) return
  const t = timeAt(event.clientX) ?? done.to
  if (!done.moved && Math.abs(event.clientX - done.x) < MIN_DRAG_PX) {
    const bar = props.bars?.find((b) => done.from >= b.start && done.from < b.end)
    if (bar) emit('brush', makeWindow(bar.start, bar.end))
    return
  }
  const brushed = makeWindow(done.from, t)
  if (brushed) emit('brush', brushed)
}

const onPointerCancel = () => {
  drag.value = null
}

// The bars' ends are the first and the last span by name.
const startLabel = computed(() => {
  if (!extent.value) return ''
  return props.bars ? extent.value.first : wallTime(extent.value.start, props.offset)
})
const endLabel = computed(() => {
  if (!extent.value) return ''
  return props.bars ? extent.value.last : wallTime(extent.value.end, props.offset)
})
const samplesOf = (count) => `${count} sample${count === 1 ? '' : 's'}`
const description = computed(() => {
  if (props.bars) {
    if (!extent.value) return 'No samples to choose a time range from'
    const counted = props.bars.reduce((sum, bar) => sum + bar.count, 0)
    return (
      `${samplesOf(counted)} from ${startLabel.value} to ${endLabel.value}. ` +
      'Drag across the strip to set a time range, or click a bar.'
    )
  }
  const count = marks.value.length
  const base = `${samplesOf(count)} from ${startLabel.value} to ${endLabel.value}`
  return `${base}. Drag across the strip to set a window.`
})
</script>

<template>
  <div class="coverage" data-testid="coverage-strip">
    <svg
      ref="svg"
      class="track"
      viewBox="0 0 100 10"
      preserveAspectRatio="none"
      role="img"
      :aria-label="description"
      @pointerdown="onPointerDown"
      @pointermove="onPointerMove"
      @pointerup="onPointerUp"
      @pointercancel="onPointerCancel"
    >
      <rect
        v-for="mark in marks"
        :key="`span-${mark.id}`"
        class="span"
        :x="mark.from"
        y="3"
        :width="mark.width"
        height="4"
      />
      <rect
        v-for="bar in bars"
        :key="bar.id"
        class="bar"
        :class="{ inside: bar.inside }"
        data-testid="coverage-bar"
        :x="bar.x"
        :y="bar.y"
        :width="bar.width"
        :height="bar.height"
      >
        <title>{{ bar.id }}: {{ samplesOf(bar.count) }}</title>
      </rect>
      <rect
        v-if="brushBox"
        class="brush"
        data-testid="coverage-brush"
        :x="brushBox.x"
        y="0"
        :width="brushBox.width"
        height="10"
      />
      <line
        v-for="mark in marks"
        :key="mark.id"
        class="mark"
        :class="{ inside: mark.inside }"
        data-testid="coverage-mark"
        :x1="mark.x"
        :x2="mark.x"
        y1="1"
        y2="9"
        vector-effect="non-scaling-stroke"
      />
    </svg>
    <div class="ends">
      <span>{{ startLabel }}</span>
      <span>{{ endLabel }}</span>
    </div>
  </div>
</template>

<style scoped>
.coverage {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
  min-width: 0;
  flex: 1 1 auto;
}
.track {
  width: 100%;
  height: 1.6rem;
  cursor: crosshair;
  touch-action: none;
  border: 1px solid var(--p-content-border-color);
  border-radius: 4px;
  background: var(--p-content-background);
}
.span {
  fill: var(--p-content-hover-background);
}
.mark {
  stroke: var(--p-text-muted-color);
  stroke-width: 1px;
}
.mark.inside {
  stroke: var(--p-primary-color);
  stroke-width: 2px;
}
.bar {
  fill: var(--p-text-muted-color);
  fill-opacity: 0.6;
  stroke: var(--p-content-background);
  stroke-width: 1px;
  vector-effect: non-scaling-stroke;
}
.bar.inside {
  fill: var(--p-primary-color);
}
.brush {
  pointer-events: none;
  fill: var(--p-primary-color);
  fill-opacity: 0.15;
  stroke: var(--p-primary-color);
  stroke-width: 1px;
  vector-effect: non-scaling-stroke;
}
.ends {
  display: flex;
  justify-content: space-between;
  font-size: var(--text-sm);
  color: var(--p-text-muted-color);
}
</style>
