import { reactive } from 'vue'

import { api } from '@/api'
import { getApiErrorMessage } from '@/api/utils'
import { useApp } from '@/stores'

/**
 * Where a batch row's level comes from: the level-sources read
 * (`GET /batch-peaks/batch/{id}/levels/{batch_peak_id}`) behind
 * `LedgerLevelSources`, in the batch ledger's popover and on the batch card.
 *
 * One read per batch peak, when its block is shown, never on the ledger's list
 * read (MAS-1160). An earlier run's snapshot keeps no member levels, so there
 * it asks nothing. The answer is kept for the row it was asked for, and only
 * the newest read's is: a reply that arrives after another was asked is
 * dropped.
 *
 * @returns {{state: object, load: Function, propsFor: Function}}
 */
export function useLevelSources() {
  const app = useApp()
  const state = reactive({ id: null, body: null, loading: false, error: null })
  let asked = 0

  /**
   * Read one row's level sources.
   *
   * @param {object|null} row - a batch ledger row; null clears what is held
   * @param {{keep?: boolean}} [options] - `keep` holds the same row's answer
   *   while it is read again
   */
  async function load(row, { keep = false } = {}) {
    const token = ++asked
    const id = row?.batch_peak_id ?? null
    const batchId = app.data.batch.focusedId
    const body = keep && id != null && state.id === id ? state.body : null
    Object.assign(state, { id, body, loading: false, error: null })
    if (!id || !batchId || app.data.batchPeakRun?.viewingId) return
    state.loading = true
    try {
      const response = await api.http.get(`/batch-peaks/batch/${batchId}/levels/${id}`, {
        type: 'load_batch_peak_level_sources',
        errors: 'inline'
      })
      if (token === asked) state.body = response?.data ?? null
    } catch (err) {
      if (token === asked) {
        state.error = getApiErrorMessage(err, "Could not read the members' levels.")
      }
    } finally {
      if (token === asked) state.loading = false
    }
  }

  /** What `LedgerLevelSources` is handed of the read, for a row. */
  const propsFor = (row) => {
    const own = state.id != null && state.id === row?.batch_peak_id
    return {
      sources: own ? state.body : null,
      loading: state.loading,
      error: own ? state.error : null,
      snapshot: Boolean(app.data.batchPeakRun?.viewingId)
    }
  }

  return { state, load, propsFor }
}
