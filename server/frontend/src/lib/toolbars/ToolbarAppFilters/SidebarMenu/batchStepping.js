import { computed } from 'vue'

import { outlineOrder } from '@/lib/sidebar/outline'
import { useApp } from '@/stores'
import { isAcquisitionWorkspace } from '@/stores/data/modules/workspace'

/**
 * The previous/next batch arrows beside the batch crumb: the focused batch's
 * neighbours among its dataset's batches, in the order the sidebar's outline
 * lists them: by month and time in an acquisition workspace, by name
 * otherwise.
 *
 * A focused batch the list does not hold (it is still the previous dataset's
 * while the next one loads) has no previous one, and its next is the first.
 *
 * @returns {Object} previous and next, each the neighbour or null where there
 *   is none, and step(batch), which focuses a neighbour
 */
export function useBatchStepping() {
  const app = useApp()

  const ordered = computed(() =>
    outlineOrder(app.data.batch.list, isAcquisitionWorkspace(app.data.workspace.focused))
  )
  const index = computed(() =>
    ordered.value.findIndex((batch) => batch.sample_batch_id === app.data.batch.focusedId)
  )
  const previous = computed(() => ordered.value[index.value - 1] ?? null)
  const next = computed(() => ordered.value[index.value + 1] ?? null)

  // By id, so what is focused is the store's current record of the batch.
  const step = ({ sample_batch_id }) => app.data.batch.focus({ sample_batch_id })

  return { previous, next, step }
}
