<script setup>
import { computed } from 'vue'

import { useApp } from '@/stores'

import PaneBrowserSample from './PaneBrowserSample.vue'

// The sample strip of the chemistry-first main area (MAS-713,
// docs/dev/frontend_design_system.md, section 9): the open batch's sample
// table folded to a 30px vertical tab on the main area's left edge, which
// names how many samples the batch holds and which one is focused, and
// expands in place to the whole table on a click - its multi-select, its
// customizer, its context menu and Ctrl+A as they were. The tab stays on the
// edge with the table open, its chevron turned, and folds it again.
//
// Whether it is open is kept in this browser (stores/ui/sampleStrip.js), so
// the main area comes back as it was left. The table is drawn only while it
// is open: folded, the ledger and the detail take the whole main area.
const app = useApp()
const strip = computed(() => app.ui.sampleStrip)

// The samples the table shows: the open batch's inside the scope, a window
// brushed on the scope strip hiding the rest (SampleTable.vue).
const samples = computed(
  () =>
    app.data.sample.inScope?.filter(
      (sample) => sample.sample_batch_id == app.data.batch.focusedId
    ) ?? []
)
const countLabel = computed(() => {
  const n = samples.value.length
  return `${n.toLocaleString('en-US')} sample${n === 1 ? '' : 's'}`
})

// What the tab says beside the count: the focused sample, or how many are
// selected, or that none is.
const focusLabel = computed(() => {
  const focused = app.data.sample.focused
  if (focused) return focused.sample_item_name || 'Unnamed sample'
  const selected = app.data.sample.selected?.length ?? 0
  if (selected > 1) return `${selected} selected`
  return 'No sample selected'
})

const tabLabel = computed(
  () =>
    `${strip.value.expanded ? 'Fold' : 'Open'} the sample table: ${countLabel.value}, ` +
    focusLabel.value
)
</script>

<template>
  <div class="sample-strip" :class="{ expanded: strip.expanded }" data-testid="sample-strip">
    <button
      type="button"
      class="strip-tab"
      :aria-expanded="strip.expanded"
      aria-controls="sample-strip-table"
      :aria-label="tabLabel"
      data-testid="sample-strip-tab"
      v-tooltip.right="strip.expanded ? 'Fold the sample table' : 'Open the sample table'"
      @click="strip.toggle()"
    >
      <span
        :class="['pi', strip.expanded ? 'pi-angle-double-left' : 'pi-angle-double-right']"
        aria-hidden="true"
      />
      <span class="strip-text" aria-hidden="true">
        <b class="strip-count" data-testid="sample-strip-count">{{ countLabel }}</b>
        <span class="strip-focus" data-testid="sample-strip-focus">{{ focusLabel }}</span>
      </span>
    </button>
    <div v-if="strip.expanded" id="sample-strip-table" class="strip-table">
      <PaneBrowserSample />
    </div>
  </div>
</template>

<style scoped>
.sample-strip {
  display: flex;
  flex-direction: row;
  height: 100%;
  min-height: 0;
  flex: 0 0 auto;
  gap: var(--space-2);
}
/* Open, the table takes a share of the main area's width, never all of it:
   the ledger stays beside it. */
.sample-strip.expanded {
  flex: 0 0 clamp(20rem, 38%, 44rem);
}
.strip-tab {
  /* button reset */
  font-family: inherit;
  color: inherit;
  border: none;
  cursor: pointer;

  width: 30px;
  flex: 0 0 30px;
  height: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-2) 0;
  border-radius: var(--p-border-radius-md, 6px);
  background: var(--p-surface-100);
  overflow: hidden;
}
:root.darkmode .strip-tab {
  background: var(--p-surface-800);
}
.strip-tab:hover {
  background: var(--p-content-hover-background);
}
.strip-tab:focus-visible {
  outline: 2px solid var(--p-primary-color);
  outline-offset: 1px;
}
/* The words run up the tab, read with the head tilted left, as a book's
   spine on the shelf. */
.strip-text {
  writing-mode: vertical-rl;
  transform: rotate(180deg);
  display: flex;
  align-items: center;
  gap: var(--space-2);
  white-space: nowrap;
  font-size: var(--text-sm);
  min-height: 0;
  overflow: hidden;
}
.strip-count {
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
.strip-focus {
  overflow: hidden;
  text-overflow: ellipsis;
}
.strip-table {
  flex: 1 1 0;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.strip-table > :deep(*) {
  flex: 1 1 0;
  min-height: 0;
}
</style>
