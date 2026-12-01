<script setup>
import { computed, nextTick, ref, watch } from 'vue'

import Button from 'primevue/button'
import Splitter from 'primevue/splitter'
import SplitterPanel from 'primevue/splitterpanel'

import { peakAssignmentEnabled } from '@/lib/features'
import { ChartBatchOverview, ChartBatchAssignments } from '@/lib/charts'
import { useBatchPeakCard } from '@/lib/panes/PaneBrowserMatch/stores/batchPeakCard.js'
import PaneBatchPeak from '@/lib/panes/PanePeakAssign/PaneBatchPeak.vue'
import { useApp } from '@/stores'

const app = useApp()

// The batch overview coexists in two modes: the legacy target-ion view and the
// peak-centric assignment view (batch peaks). See docs/dev/peak_assignment_batch_primary.md.
// This tab carries no switch of its own: the mode is the shared
// `app.ui.matchMode` the browser shell's switch bar sets (PaneBrowserMatch), so
// the chart always plots the paradigm the browser is showing - the assignments
// chart plots exactly what the batch-peaks ledger has selected, and that ledger
// is only on screen in Assignments mode. The store pins targets with the flag
// off; the guard below keeps that true even if something assigns the mode
// anyway, which is the pre-feature layout.

// In Assignments mode, the opened batch peak's card has a column beside the
// chart, as the Sample tab's inspector has, with its default width and a saved
// split of its own. The column is interim: the detail column of the
// chemistry-first main area (MAS-713) takes the card as it is.
//
// The splitter sizes its panels once, as it mounts, so both are always there
// and the closed column is hidden by its class. That keeps the chart mounted
// too, with its zoom, as the card opens and closes.
const peakCard = useBatchPeakCard()
const cardOpen = computed(() => peakCard.openId != null)

// The column changes the chart's width alone, which Plotly does not follow. It
// can also close while another tab is forward, as another batch is focused.
// Plotly refuses to resize a hidden chart, and the chart resizes itself as
// its tab comes forward.
const chart = ref(null)
const resizeChart = () => chart.value?.resize?.()
watch(cardOpen, async () => {
  await nextTick()
  if (app.ui.tab.active === 'batch') resizeChart()
})

// Closing takes the button that has the focus away. Where the ledger has no
// row to take it, it goes to the tab this pane is in, the selected one. The
// panel's aria-labelledby does not lead there: the help gives each tab an id of
// its own.
const root = ref(null)
function closeCard() {
  if (peakCard.close()) return
  const tabs = root.value.closest('.p-tabs')
  tabs?.querySelector('[role="tab"][aria-selected="true"]')?.focus()
}
</script>

<template>
  <div ref="root" class="batch-tab">
    <ChartBatchOverview v-if="app.ui.matchMode.mode === 'targets' || !peakAssignmentEnabled" />
    <Splitter
      v-else
      stateStorage="local"
      stateKey="batch-tab-assign-columns"
      :class="['batch-splitter', { 'card-closed': !cardOpen }]"
      @resizeend="resizeChart"
    >
      <SplitterPanel :size="36" class="card-panel" :minSize="15">
        <template v-if="cardOpen">
          <div class="card-close">
            <Button
              icon="pi pi-times"
              size="small"
              text
              rounded
              severity="secondary"
              aria-label="Close the batch peak's card"
              data-testid="batch-card-close"
              v-tooltip.bottom="'Close the card'"
              @click="closeCard"
            />
          </div>
          <PaneBatchPeak />
        </template>
      </SplitterPanel>
      <SplitterPanel :size="64" :minSize="25" class="chart-panel">
        <ChartBatchAssignments ref="chart" />
      </SplitterPanel>
    </Splitter>
  </div>
</template>

<style scoped>
/* The chart's own height, so a card taller than it scrolls in its column. */
.batch-splitter {
  width: 100%;
  height: calc(100vh - 200px);
  border: none;
}
.card-panel {
  padding-right: 0.75rem;
  overflow-x: hidden;
  overflow-y: auto;
}
.chart-panel {
  min-width: 0;
}
.card-close {
  display: flex;
  justify-content: flex-end;
}
.card-closed > .card-panel,
.card-closed > :deep(.p-splitter-gutter) {
  display: none;
}
.card-closed > .chart-panel {
  flex-basis: 100% !important;
}
</style>
