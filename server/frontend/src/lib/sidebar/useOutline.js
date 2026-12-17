import { onScopeDispose, reactive, ref, watch } from 'vue'
import { defineStore } from 'pinia'

import { api } from '@/api'
import { useApp } from '@/stores'
import { isAcquisitionWorkspace } from '@/stores/data/modules/workspace'

import { batchTime, monthKey } from './outline'

/**
 * The outline's own state: which datasets and months are open, and the
 * batches of a dataset the batch store does not hold.
 *
 * The outline is another view over the selection stores, which do not change
 * for it: the batch store holds the focused dataset's batches, and only
 * those. A dataset opened while a batch of another one is open is not
 * focused, so the open batch and everything under it stays on screen until a
 * batch is picked (`pick`): its batches are read for the outline alone.
 *
 * What it read is kept current as the batch store keeps its list: by the
 * batch events of the dataset's socket room. The dataset store holds the
 * focused dataset's room only, so the outline holds the room of each other
 * dataset it shows open and the workspace still lists, and reads the dataset
 * again as it joins: what happened before then reached nobody.
 */
export const useOutline = defineStore('sidebar.outline', () => {
  const app = useApp()

  // Open datasets, by id, and open month groups, by `<dataset id>:<YYYY-MM>`.
  const expanded = reactive(new Set())
  const months = reactive(new Set())
  // The dataset last opened from the outline while a batch of another one
  // stayed open, until a batch is picked.
  const browsing = ref(null)
  // Batches of datasets the batch store does not hold, by dataset id:
  // { batches, pending, error }.
  const cache = reactive({})

  const focusedDatasetId = () => app.data.dataset.focusedId

  // Whether the batch store's list is the batches of this dataset, whether
  // that dataset is focused or the focus has just left it: the list is not
  // another dataset's. A reload keeps the list it reloads on screen; an empty
  // list still loading says nothing of the dataset yet.
  const storeListIs = (datasetId) => {
    const { list, pending } = app.data.batch
    return list.length ? list.every((batch) => batch.dataset_id === datasetId) : !pending
  }
  const storeHolds = (datasetId) => datasetId === focusedDatasetId() && storeListIs(datasetId)

  /** A dataset's batches, or null while they load. */
  const batchesOf = (datasetId) =>
    storeHolds(datasetId) ? app.data.batch.list : (cache[datasetId]?.batches ?? null)

  /** Whether reading a dataset's batches for the outline failed. */
  const errorOf = (datasetId) => (storeHolds(datasetId) ? null : (cache[datasetId]?.error ?? null))

  // Read a dataset's batches for the outline, unless the batch store holds
  // them. A newer read of the same dataset wins over an older one.
  const reads = {}
  async function read(datasetId) {
    if (storeHolds(datasetId)) return
    const seq = (reads[datasetId] = (reads[datasetId] ?? 0) + 1)
    const kept = cache[datasetId]?.batches ?? null
    cache[datasetId] = { batches: kept, pending: true, error: null }
    try {
      const batches = await api.http.get('/sample/batches', {
        params: { dataset_id: datasetId },
        use: 'read',
        type: 'load_batches'
      })
      if (seq !== reads[datasetId]) return
      cache[datasetId] = { batches: batches ?? [], pending: false, error: null }
    } catch (error) {
      if (seq !== reads[datasetId]) return
      cache[datasetId] = { batches: kept, pending: false, error }
    }
  }

  const isExpanded = (datasetId) => expanded.has(datasetId)

  // Opened, a dataset other than the focused one is read as the outline
  // joins its room (below).
  function toggle(datasetId) {
    if (expanded.has(datasetId)) expanded.delete(datasetId)
    else expanded.add(datasetId)
  }

  const monthId = (datasetId, key) => `${datasetId}:${key}`
  const isMonthOpen = (datasetId, key) => months.has(monthId(datasetId, key))
  function toggleMonth(datasetId, key) {
    const id = monthId(datasetId, key)
    if (months.has(id)) months.delete(id)
    else months.add(id)
  }

  /**
   * A click on a dataset: open it, and focus it unless a batch of another
   * dataset is open, which stays open until a batch is picked.
   */
  function browse(dataset) {
    const { dataset_id } = dataset
    expanded.add(dataset_id)
    app.ui.destination.home()
    const openBatch = app.data.batch.focused
    if (openBatch && openBatch.dataset_id !== dataset_id) {
      browsing.value = dataset_id
      return
    }
    browsing.value = null
    app.data.dataset.focus({ dataset_id })
  }

  /**
   * A click on a batch: focus it. One of another dataset is focused once that
   * dataset's batches have loaded, the way a shared link focuses it, so the
   * batch open now stays on screen until the picked one is there.
   */
  function pick(batch) {
    const { sample_batch_id, dataset_id } = batch
    browsing.value = null
    app.ui.destination.home()
    app.ui.sidebar.closeFlyout()
    if (dataset_id === focusedDatasetId()) {
      app.data.batch.focus({ sample_batch_id })
      return
    }
    app.data.batch.lazyFocus({ sample_batch_id })
    app.data.dataset.focus({ dataset_id })
  }

  // The focused dataset is open, and so is the month of the focused batch.
  // The batches of a dataset the focus leaves stay listed: the store's list
  // is kept for the outline as the focus moves on, unless it is still
  // loading, and read again as the outline joins the dataset's room.
  watch(
    focusedDatasetId,
    (next, prev) => {
      if (prev && storeListIs(prev)) {
        cache[prev] = { batches: [...app.data.batch.list], pending: false, error: null }
      }
      if (next) expanded.add(next)
    },
    { immediate: true }
  )
  watch(
    () => app.data.batch.focused,
    (batch) => {
      if (!batch) return
      expanded.add(batch.dataset_id)
      if (isAcquisitionWorkspace(app.data.workspace.focused)) {
        months.add(monthId(batch.dataset_id, monthKey(batchTime(batch))))
      }
    },
    { immediate: true }
  )
  // Another workspace: its outline starts closed, but for what it focuses.
  watch(
    () => app.data.workspace.focusedId,
    (next, prev) => {
      if (prev == null || next === prev) return
      expanded.clear()
      months.clear()
      browsing.value = null
      for (const key of Object.keys(cache)) delete cache[key]
    }
  )

  // The socket rooms of the open datasets but the focused one, whose room is
  // the dataset store's: the outline never leaves that one, and joins a room
  // the store has just left only after the store's own watcher has run
  // (`flush: 'post'`), so it is not left again under it. A dataset whose room
  // is joined is read, and so is current from then on. Only a dataset the
  // workspace still lists: one deleted or moved away has left the list by the
  // time the focus leaves it, and the server refuses to read it.
  let held = new Set()
  const roomsWanted = () => {
    const listed = new Set(app.data.dataset.list.map((dataset) => dataset.dataset_id))
    return [...expanded].filter(
      (datasetId) => datasetId !== focusedDatasetId() && listed.has(datasetId)
    )
  }
  watch(
    () => roomsWanted().join(','),
    () => {
      const wanted = new Set(roomsWanted())
      for (const room of held) {
        if (!wanted.has(room) && room !== focusedDatasetId()) api.socket.removeSubscription(room)
      }
      for (const room of wanted) {
        if (held.has(room)) continue
        api.socket.addSubscription(room)
        read(room)
      }
      held = wanted
    },
    { immediate: true, flush: 'post' }
  )

  // The batch events, applied to what the outline read as the batch store
  // applies them to its list: a whole record, or the fields an update names.
  // A move is a delete from one dataset's room and a create in the other's.
  const same = (a, b) => String(a) === String(b)
  const patch = (change) => {
    for (const [datasetId, entry] of Object.entries(cache)) {
      if (!entry.batches) continue
      const batches = change(entry.batches, datasetId)
      if (batches !== entry.batches) cache[datasetId] = { ...entry, batches }
    }
  }
  const has = (batches, id) => batches.some((batch) => same(batch.sample_batch_id, id))
  const events = {
    batch_created: ({ record_id, record }) =>
      patch((batches, datasetId) =>
        same(record?.dataset_id, datasetId) && !has(batches, record_id)
          ? [...batches, record]
          : batches
      ),
    batch_updated: ({ record_id, record, changed_fields }) =>
      patch((batches) =>
        has(batches, record_id)
          ? batches.map((batch) =>
              same(batch.sample_batch_id, record_id)
                ? changed_fields?.length
                  ? { ...batch, ...record }
                  : record
                : batch
            )
          : batches
      ),
    batch_deleted: ({ record_id }) =>
      patch((batches) =>
        has(batches, record_id)
          ? batches.filter((batch) => !same(batch.sample_batch_id, record_id))
          : batches
      )
  }
  for (const [event, handler] of Object.entries(events)) api.socket.on(event, handler)
  onScopeDispose(() => {
    for (const [event, handler] of Object.entries(events)) api.socket.off(event, handler)
  })

  return {
    browsing,
    batchesOf,
    errorOf,
    isExpanded,
    toggle,
    isMonthOpen,
    toggleMonth,
    browse,
    pick,
    read
  }
})
