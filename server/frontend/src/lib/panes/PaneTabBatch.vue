<script setup>
import { ChartBatchOverview } from '@/lib/charts'

// The Batch tab of the targeted layout, which the dashboard draws with peak
// assignment off: the batch overview of the selected target ions
// (ChartBatchOverview). With assignment on there is no Batch tab: the batch
// chart of the plotted batch peaks and the batch peak's card are in the
// detail column of the chemistry-first main area (PaneDetail.vue, MAS-713).
</script>

<template>
  <div class="batch-tab">
    <ChartBatchOverview />
  </div>
</template>

<style scoped>
/* The tab's whole height, which the chart fills. */
.batch-tab {
  width: 100%;
  height: 100%;
}
</style>
