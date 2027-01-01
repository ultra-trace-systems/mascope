<script setup>
// A sample filter as chips, one per value and one per clause that holds a
// single form (labels.js, filterChips): the finder's own, each of which takes
// its value out of the filter, and a batch's recipe in the refresh dialog,
// where they only say what the batch is made of.
import { computed } from 'vue'

import Chip from 'primevue/chip'

import { filterChips, filterNames } from './labels'

import { useApp } from '@/stores'

const props = defineProps({
  filter: { type: Object, required: true },
  /** Whether a chip can be taken out. */
  removable: { type: Boolean, default: false },
  /** The facets the chips' names are read from, beside the app's own lists. */
  facets: { type: Object, default: null }
})
const emit = defineEmits(['change'])

const app = useApp()

const chips = computed(() =>
  filterChips(
    props.filter,
    filterNames({
      instruments: app.data.instrument.list,
      modes: app.data.ionization.mode.list,
      facets: props.facets
    })
  )
)
</script>

<template>
  <ul class="filter-chips" aria-label="Filter">
    <li v-for="chip in chips" :key="chip.id">
      <Chip class="filter-chip" :data-clause="chip.clause">
        <span class="clause">{{ chip.label }}:</span>
        <span class="value" :title="chip.text">{{ chip.text }}</span>
        <button
          v-if="removable"
          type="button"
          class="remove"
          :aria-label="`Remove ${chip.label}: ${chip.text}`"
          @click="emit('change', chip.without)"
        >
          <span class="pi ph ph-x" aria-hidden="true" />
        </button>
      </Chip>
    </li>
    <slot />
  </ul>
</template>

<style scoped>
.filter-chips {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-1);
  margin: 0;
  padding: 0;
  list-style: none;
  min-width: 0;
}

/* An active filter chip: the accent on the highlight ground
   (docs/dev/frontend_design_system.md, section 8). */
.filter-chip {
  display: inline-flex;
  align-items: center;
  gap: var(--space-1);
  padding: 0 var(--space-2);
  background: var(--p-highlight-background);
  color: var(--p-primary-color);
  font-size: var(--text-sm);
  line-height: 1.8;
  max-width: 100%;
}
.value {
  overflow: hidden;
  max-width: 24rem;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.clause {
  white-space: nowrap;
}

.remove {
  display: inline-flex;
  padding: 0;
  border: none;
  background: none;
  color: inherit;
  font-size: inherit;
  cursor: pointer;
}
.remove:focus-visible {
  outline: 2px solid var(--p-primary-color);
  outline-offset: 1px;
  border-radius: 2px;
}
</style>
