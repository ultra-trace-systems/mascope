<script setup>
import Splitter from 'primevue/splitter'
import SplitterPanel from 'primevue/splitterpanel'

import { PaneBrowserPeak, PanePeakSearch } from '@/lib/panes'
import { ChartSampleSpectrum } from '@/lib/charts'

// The Sample tab of the targeted layout, which the dashboard draws with peak
// assignment off: the long-standing spectrum over the peak ledger and the
// composition search, side by side. With assignment on there is no Sample
// tab: the inspector, the spectrum and the time series are the detail column
// of the chemistry-first main area (PaneDetail.vue, MAS-713).
//
// The tab fills the dashboard (routes/Dashboard.vue) and every pane in it
// fills its row: the chart follows its own (BaseChartPlotly watches its
// container), and the ledger's and the search's tables scroll in what their
// headers leave of it (scrollHeight="flex"). No height here is a number,
// whichever divider moves.
</script>

<template>
  <div class="pane-wrapper">
    <Splitter
      layout="vertical"
      stateStorage="local"
      stateKey="sample-tab-split"
      class="sample-splitter"
    >
      <SplitterPanel :minSize="10">
        <ChartSampleSpectrum />
      </SplitterPanel>
      <SplitterPanel :minSize="10">
        <div class="row">
          <PaneBrowserPeak />
          <PanePeakSearch embedded />
        </div>
      </SplitterPanel>
    </Splitter>
  </div>
</template>

<style scoped>
.sample-splitter {
  height: 100%;
  width: 100%;
}

/* Ledger and composition search side by side, wrapping on narrow viewports. */
.row {
  display: flex;
  flex-flow: row wrap;
  height: 100%;
  width: 100%;
  max-width: 100%;
  justify-content: flex-start;
  gap: 0.5rem;
  overflow-x: hidden;
  overflow-y: auto;
}

.row > :deep(*) {
  flex: 1 1 300px;
  min-width: 0;
  max-width: 100%;
}
</style>
