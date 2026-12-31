<script setup>
import { computed, onScopeDispose, ref } from 'vue'

import Button from 'primevue/button'
import Splitter from 'primevue/splitter'
import SplitterPanel from 'primevue/splitterpanel'

import { BaseEmptyState } from '@/lib/base'
import { ChartAssignmentTimeseries, ChartBatchAssignments, ChartSampleSpectrum } from '@/lib/charts'
import { SCOPE_BATCH, scopeOf } from '@/lib/ledger/scope.js'
import { useBatchPeakCard } from '@/lib/panes/PaneBrowserMatch/stores/batchPeakCard.js'
import PaneBatchPeak from '@/lib/panes/PanePeakAssign/PaneBatchPeak.vue'
import PanePeakAssign from '@/lib/panes/PanePeakAssign/PanePeakAssign.vue'
import PanePeakSearch from '@/lib/panes/PanePeakAssign/PanePeakSearch.vue'
import { usePeakSearch } from '@/lib/panes/PanePeakAssign/stores/peakSearch.js'
import { useApp } from '@/stores'

// The detail column of the chemistry-first main area (MAS-713,
// docs/dev/ux_review_2026_10.md, M8): what the ledger's focused row is, with
// no tabs. Three rows, top to bottom, in a splitter whose sizes are saved:
//
// - the inspector card: the sample's card for the focused peak on This
//   sample, the batch peak's card on Whole batch once a row's m/z opens one
//   (docs/dev/assignment_ledger_and_card.md, section 4.4, option C);
// - the spectrum of the focused sample, zoomed to the focused peak with its
//   envelope, or what brings one in while no sample is focused (Whole batch,
//   a batch just opened);
// - the time series: the focused peak's isotopologue family over the
//   acquisition, or on Whole batch with batch peaks plotted, the batch chart,
//   one trace per plotted species over the samples, the focused sample marked.
//   The composition search takes its place on This sample while the card or
//   the ledger's Curate asks for it.
//
// Every row fills its share: the charts follow their containers by themselves
// (BaseChartPlotly), and the card scrolls in its own row.
const app = useApp()
const scope = computed(() => scopeOf(app.ui.tab.active))
const batchScope = computed(() => scope.value === SCOPE_BATCH)

// The batch peak's card, opened from the batch ledger's m/z.
const peakCard = useBatchPeakCard()
const cardOpen = computed(() => batchScope.value && peakCard.openId != null)

// The batch chart in place of the family's time series: on Whole batch, once
// the ledger plots a batch peak.
const batchChart = computed(
  () => batchScope.value && (app.data.batchPeak?.selected?.length ?? 0) > 0
)

// "Re-search" in the inspector, or Curate on a row of the sample ledger, flips
// the bottom row to the composition search for the focused peak. On This
// sample only, and closed when this column goes.
const peakSearch = usePeakSearch()
const showSearch = computed({
  get: () => peakSearch.open,
  set: (open) => (peakSearch.open = open)
})
onScopeDispose(() => (peakSearch.open = false))

// Closing the card takes the button that has the focus away. Where the ledger
// has no row to take it, it goes to this column's heading.
const heading = ref(null)
function closeCard() {
  if (peakCard.close()) return
  heading.value?.focus()
}
</script>

<template>
  <section class="detail" aria-labelledby="detail-heading" data-testid="detail-column">
    <header
      class="detail-header"
      v-help.bottom="{
        message: `
          <h1>Detail</h1>
          <p>
          What the ledger's focused row is. On top, the inspector card: on
          <b>This sample</b>, the focused peak's assignment, to verify or to
          search again; on <b>Whole batch</b>, the card of the batch peak whose
          m/z you clicked. Under it, the focused sample's spectrum, zoomed to
          the peak, and the peak's time series over the acquisition.
          </p>
          <p>
          On <b>Whole batch</b>, once rows of the ledger are plotted, the
          bottom chart is the batch chart: one trace per plotted species, one
          point per sample, the focused sample marked by a line. Click a point
          to focus its sample. Drag to zoom; the chart's tools are at its top
          right, its settings at its top left.
          </p>`,
        doc: app.ui.help.docUrl('how-it-works/peak-assignment/')
      }"
    >
      <h2 id="detail-heading" ref="heading" tabindex="-1" class="detail-title">
        <span :class="['pi', batchScope ? 'ph ph-atom' : 'ph ph-chart-bar']" aria-hidden="true" />
        {{ batchScope ? 'Batch peak' : 'Peak' }}
      </h2>
      <Button
        v-if="cardOpen"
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
    </header>
    <Splitter layout="vertical" stateStorage="local" stateKey="detail-rows-split" class="rows">
      <SplitterPanel :size="42" :minSize="12" class="card-panel" data-testid="detail-card">
        <template v-if="batchScope">
          <PaneBatchPeak v-if="cardOpen" />
          <BaseEmptyState
            v-else
            icon="pi ph ph-cursor-click"
            title="No batch peak open"
            hint="Click a batch peak's m/z in the ledger to open its card here."
          />
        </template>
        <PanePeakAssign v-else v-model:showSearch="showSearch" />
      </SplitterPanel>
      <SplitterPanel :size="30" :minSize="10" data-testid="detail-spectrum">
        <ChartSampleSpectrum v-if="app.data.sample.focused" />
        <BaseEmptyState
          v-else
          icon="pi ph ph-chart-bar"
          title="No sample focused"
          hint="Pick a sample in the strip, or a point of the batch chart, to see its spectrum."
        />
      </SplitterPanel>
      <SplitterPanel :size="28" :minSize="10" data-testid="detail-series">
        <ChartBatchAssignments v-if="batchChart" />
        <PanePeakSearch v-else-if="!batchScope && showSearch" @close="showSearch = false" />
        <ChartAssignmentTimeseries v-else />
      </SplitterPanel>
    </Splitter>
  </section>
</template>

<style scoped>
/* The column's whole height: a header line, then the three rows, which take
   what the header leaves. */
.detail {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  min-width: 0;
}
.detail-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
  padding: var(--space-1) var(--space-2);
  flex: 0 0 auto;
}
.detail-title {
  display: inline-flex;
  align-items: center;
  gap: var(--space-1);
  margin: 0;
  font-size: var(--text-base);
  font-weight: 700;
}
.detail-title:focus-visible {
  outline: 2px solid var(--p-primary-color);
  outline-offset: 2px;
}
.rows {
  flex: 1 1 0;
  min-height: 0;
  width: 100%;
  border: none;
}
/* The card scrolls on its own when it is taller than its row, and never
   pushes the charts under it. */
.card-panel {
  overflow-y: auto;
  overflow-x: hidden;
}
</style>
