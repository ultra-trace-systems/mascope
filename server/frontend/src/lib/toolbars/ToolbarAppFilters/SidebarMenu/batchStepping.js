import { computed } from 'vue'

import { useBatchTableConfig } from '@/lib/panes/PaneBrowserSample/stores/batchTableConfig.js'
import { useApp } from '@/stores'

/**
 * The previous/next batch arrows beside the batch crumb: the focused batch's
 * neighbours among the rows the batch table shows, in its order.
 *
 * A focused batch those rows leave out (the search hides it) has no previous
 * one, and its next is the first row.
 *
 * @returns {Object} previous and next, each the neighbour or null where there
 *   is none, and step(batch), which focuses a neighbour
 */
export function useBatchStepping() {
  const app = useApp()
  const table = useBatchTableConfig()

  const index = computed(() =>
    table.sortedFilteredBatchList.findIndex(
      (batch) => batch.sample_batch_id === app.data.batch.focusedId
    )
  )
  const previous = computed(() => table.sortedFilteredBatchList[index.value - 1] ?? null)
  const next = computed(() => table.sortedFilteredBatchList[index.value + 1] ?? null)

  // By id, so what is focused is the store's current record of the batch.
  const step = ({ sample_batch_id }) => app.data.batch.focus({ sample_batch_id })

  return { previous, next, step }
}
