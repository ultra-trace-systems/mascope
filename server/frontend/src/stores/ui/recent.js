import { ref, watch } from 'vue'
import { defineStore } from 'pinia'

import { useAuth } from '../auth'
import { useData } from '../data'

/**
 * The batches this account opened lately in this browser, newest first: the
 * sidebar's Recent destination. Each entry keeps the names it had when it was
 * opened, so the list reads without loading anything, and the ids of its
 * chain, so opening it is a location like a shared link's.
 *
 * Kept per account: a browser shared by two people shows each their own.
 */

export const RECENT_LIMIT = 12
export const recentKey = (userId) => `mascope-recent[${userId}]`

const read = (key) => {
  try {
    const stored = JSON.parse(localStorage.getItem(key))
    return Array.isArray(stored) ? stored.filter((entry) => entry?.sample_batch_id) : []
  } catch {
    return []
  }
}

export const useRecent = defineStore('app.ui.recent', () => {
  const auth = useAuth()
  const data = useData()

  const entries = ref([])
  const userId = () => (auth.user && typeof auth.user === 'object' ? auth.user.id : null)
  const key = () => (userId() != null ? recentKey(userId()) : null)

  // The list of the account signed in now.
  watch(
    () => key(),
    (next) => {
      entries.value = next ? read(next) : []
    },
    { immediate: true }
  )

  /** Put the open batch first, once. */
  function remember() {
    const batch = data.batch.focused
    const dataset = data.dataset.focused
    const workspace = data.workspace.focused
    // The batch store holds the previous dataset's batch until the next one
    // lands: a chain that does not hang together yet is not recorded.
    if (!batch || !dataset || !workspace || !key()) return
    if (batch.dataset_id !== dataset.dataset_id) return
    const entry = {
      workspace_id: workspace.workspace_id,
      workspace_name: workspace.workspace_name,
      dataset_id: dataset.dataset_id,
      dataset_name: dataset.dataset_name,
      sample_batch_id: batch.sample_batch_id,
      sample_batch_name: batch.sample_batch_name,
      opened_utc: new Date().toISOString()
    }
    const rest = entries.value.filter((item) => item.sample_batch_id !== entry.sample_batch_id)
    entries.value = [entry, ...rest].slice(0, RECENT_LIMIT)
    localStorage.setItem(key(), JSON.stringify(entries.value))
  }

  watch(() => data.batch.focusedId, remember)

  return { entries, remember }
})
