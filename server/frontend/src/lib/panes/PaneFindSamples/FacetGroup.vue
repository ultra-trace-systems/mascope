<script setup>
// One clause of the finder's filter as a list of its values, each with the
// samples it has under the other clauses (docs/dev/sample_filters_and_metadata.md,
// section 4.1). A value is a toggle: on, it is in the filter. A long list
// folds to its fullest values and the ones chosen.
import { computed, ref } from 'vue'

import { valueLabel } from '@/lib/finder/labels'

const props = defineProps({
  clause: { type: String, required: true },
  title: { type: String, required: true },
  /** The values, as `mergeFacet` gives them: `{value, count, on}`. */
  rows: { type: Array, required: true },
  /** What the values' keys stand for (`filterNames`). */
  names: { type: Object, default: null }
})
const emit = defineEmits(['toggle'])

const SHOWN = 8

const all = ref(false)
const folds = computed(() => props.rows.length > SHOWN)
const shown = computed(() =>
  all.value ? props.rows : props.rows.filter((row, index) => index < SHOWN || row.on)
)

const label = (row) => valueLabel(props.clause, row.value, props.names)
const countLabel = (row) => row.count.toLocaleString('en-US')
</script>

<template>
  <section class="facet" :aria-label="title" :data-testid="`facet-${clause}`">
    <h3 class="title">{{ title }}</h3>
    <ul>
      <li v-for="row in shown" :key="JSON.stringify(row.value)">
        <button
          type="button"
          class="value"
          :class="{ on: row.on, none: !row.count }"
          :aria-pressed="row.on"
          @click="emit('toggle', row.value)"
        >
          <span class="name" :title="label(row)">{{ label(row) }}</span>
          <span class="count" :aria-label="`${countLabel(row)} samples`">{{
            countLabel(row)
          }}</span>
        </button>
      </li>
    </ul>
    <button v-if="folds" type="button" class="fold" :aria-expanded="all" @click="all = !all">
      {{ all ? 'Show fewer' : `Show all ${rows.length}` }}
    </button>
  </section>
</template>

<style scoped>
/* The section label's recipe (docs/dev/frontend_design_system.md, section 9). */
.title {
  margin: 0 0 var(--space-1);
  font-size: var(--text-sm);
  font-weight: 500;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--p-text-muted-color);
}
ul {
  margin: 0;
  padding: 0;
  list-style: none;
}
.value,
.fold {
  width: 100%;
  border: none;
  background: none;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.value {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-1) var(--space-2);
  border-radius: 6px;
}
.value:hover {
  background: var(--p-content-hover-background);
}
.value.on {
  background: var(--p-highlight-background);
  color: var(--p-primary-color);
  font-weight: 700;
}
.value.none {
  opacity: 0.6;
}
.value:focus-visible,
.fold:focus-visible {
  outline: 2px solid var(--p-primary-color);
  outline-offset: -2px;
}
.name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.count {
  flex: none;
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  font-variant-numeric: tabular-nums;
  color: var(--p-text-muted-color);
}
.value.on .count {
  color: inherit;
}
.fold {
  padding: var(--space-1) var(--space-2);
  font-size: var(--text-sm);
  color: var(--p-primary-color);
}
</style>
