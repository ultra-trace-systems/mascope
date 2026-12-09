<script setup>
import { ref, computed, onScopeDispose } from 'vue'

import { useElementSize } from '@vueuse/core'

import Splitter from 'primevue/splitter'
import SplitterPanel from 'primevue/splitterpanel'

import { PaneBrowserPeak, PanePeakAssign, PanePeakSearch } from '@/lib/panes'
import { ChartSampleSpectrum, ChartAssignmentTimeseries } from '@/lib/charts'
import { peakAssignmentEnabled } from '@/lib/features'
import { usePeakSearch } from '@/lib/panes/PanePeakAssign/stores/peakSearch.js'

// Two layouts share this tab. With peak-centric assignment off, the Sample tab
// is the long-standing spectrum-over-(ledger | composition search) arrangement.
// With it on, it becomes the assignment workspace: the inspector in a column of
// its own, the whole height of the tab, beside the spectrum over the assignment
// time series (or the search).
//
// The layouts keep separate saved splits: the legacy one stays on the original
// key so an existing user's saved layout survives, and the assignment layout
// (different panes, different sensible ratio) gets its own. Its rows - the
// spectrum over what is below it - are saved on that key, and the inspector's
// column on one of its own.
const splitKey = peakAssignmentEnabled ? 'sample-tab-assign-split' : 'sample-tab-split'
const columnsKey = 'sample-tab-assign-columns'

// The charts fill their rows and follow them by themselves (BaseChartPlotly
// watches its container), whichever divider moves. The panes below the
// spectrum size their tables in pixels, so they get the bottom row's height
// as it is measured: the tab fills the dashboard (routes/Dashboard.vue), and
// no height here is worked out from the window.
const bottomRow = ref(null)
const { height: bottomHeight } = useElementSize(bottomRow)

// The legacy layout's ledger and search sit under their pane headers, which
// take this much of the row.
const LEGACY_PANE_CHROME = 53
const legacyBottomHeight = computed(() => Math.max(0, bottomHeight.value - LEGACY_PANE_CHROME))

// The bottom pane shows the assignment time series by default; "Re-search" in
// the inspector, or Curate on a row of the sample ledger, flips it to the
// composition search for the focused peak. Closed when this view goes.
const peakSearch = usePeakSearch()
const showSearch = computed({
  get: () => peakSearch.open,
  set: (open) => (peakSearch.open = open)
})
onScopeDispose(() => (peakSearch.open = false))
</script>

<template>
  <div class="pane-wrapper">
    <Splitter
      v-if="peakAssignmentEnabled"
      stateStorage="local"
      :stateKey="columnsKey"
      class="sample-splitter"
    >
      <SplitterPanel :size="36" class="inspector-panel" :minSize="15">
        <PanePeakAssign v-model:showSearch="showSearch" />
      </SplitterPanel>
      <SplitterPanel :size="64" :minSize="25">
        <Splitter layout="vertical" stateStorage="local" :stateKey="splitKey" class="rows-splitter">
          <SplitterPanel :size="55" :minSize="10">
            <ChartSampleSpectrum />
          </SplitterPanel>
          <SplitterPanel ref="bottomRow" :size="45" :minSize="10">
            <PanePeakSearch v-if="showSearch" :height="bottomHeight" @close="showSearch = false" />
            <ChartAssignmentTimeseries v-else />
          </SplitterPanel>
        </Splitter>
      </SplitterPanel>
    </Splitter>
    <Splitter
      v-else
      layout="vertical"
      stateStorage="local"
      :stateKey="splitKey"
      class="sample-splitter"
    >
      <SplitterPanel :minSize="10">
        <ChartSampleSpectrum />
      </SplitterPanel>
      <SplitterPanel ref="bottomRow" :minSize="10">
        <div class="row">
          <PaneBrowserPeak :height="legacyBottomHeight" />
          <PanePeakSearch :height="legacyBottomHeight" embedded />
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

.rows-splitter {
  height: 100%;
  width: 100%;
  border: none;
}

/* The inspector column scrolls on its own when the assignment card is taller
   than the tab, and never pushes the charts beside it. */
.inspector-panel {
  overflow-y: auto;
  overflow-x: hidden;
}

/* Legacy layout: ledger and composition search side by side, wrapping on narrow
   viewports. */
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
