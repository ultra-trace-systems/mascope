/**
 * From a raw file to the samples made from it (docs/dev/raw_file_sample_links.md).
 *
 * Raw files, and the finder, count on each row the samples made from the file
 * that the person can open (`sample_item_count`), and the count is the link.
 * Following it fetches the file's items with their chain,
 * `GET /sample/files/{id}/items`, and turns the answer into a location: one
 * batch is opened at once, several are offered in a picker (DialogOpenSamples). The location is driven through
 * `useLocation().open`, the path a shared link takes, so a jump converges as a
 * link does and says so when it cannot.
 *
 * The decisions are pure functions, tested without a store; `useSampleLinks`
 * holds what the column and the picker share: which files have a request out,
 * and what the picker shows.
 */

import { reactive, ref } from 'vue'
import { defineStore } from 'pinia'

import { api } from '@/api'
import { useLocation } from '@/lib/location'
import { useApp } from '@/stores'

/**
 * A file's items grouped by batch, each group carrying its chain. The groups
 * keep the server's order (the person's own workspaces first, then by name),
 * and a system workspace's batches go after every other one's even if the
 * answer did not put them there.
 *
 * @param {object[]} rows The flat rows of `GET /sample/files/{id}/items`.
 * @returns {object[]} One group per batch: its chain's ids, names, type and
 *   workspace status, and `items`, its rows in the answer's order.
 */
export function groupByBatch(rows) {
  const groups = new Map()
  for (const row of rows ?? []) {
    let group = groups.get(row.sample_batch_id)
    if (!group) {
      group = {
        sample_batch_id: row.sample_batch_id,
        sample_batch_name: row.sample_batch_name,
        sample_batch_type: row.sample_batch_type,
        dataset_id: row.dataset_id,
        dataset_name: row.dataset_name,
        workspace_id: row.workspace_id,
        workspace_name: row.workspace_name,
        workspace_is_system: Boolean(row.workspace_is_system),
        workspace_status: row.workspace_status,
        items: []
      }
      groups.set(row.sample_batch_id, group)
    }
    group.items.push(row)
  }
  // A stable sort: within each kind, the answer's order stands.
  return [...groups.values()].sort(
    (a, b) => Number(a.workspace_is_system) - Number(b.workspace_is_system)
  )
}

/**
 * The location that opens items of one batch: its chain, the items selected,
 * and the tab. One item opens on the Sample tab, the spectrum the person came
 * for; several on the Batch tab, which is what a set of samples is shown on.
 * No destination: the batch takes the main area, in place of Raw files.
 *
 * @param {object} group A group of `groupByBatch`.
 * @param {object[]} [items] The items to open, the group's own by default.
 * @returns {object} A location for `useLocation().open`.
 */
export function locationFor(group, items = group.items) {
  return {
    workspace: group.workspace_id,
    dataset: group.dataset_id,
    batch: group.sample_batch_id,
    samples: items.map((item) => item.sample_item_id),
    tab: items.length === 1 ? 'sample' : 'batch',
    destination: null
  }
}

/**
 * What a count of 0 says of a file: why there is nothing to open. Never "no
 * samples": the count leaves out samples in workspaces the person is not a
 * member of.
 *
 * @param {object} file A row of Raw files.
 * @returns {string}
 */
export function emptyReason(file) {
  switch (file?.processing_status) {
    case 'converted':
    case 'queued':
      return 'Still being processed'
    case 'needs_chemistry':
      return 'Choose its chemistry first'
    default:
      return 'No samples that you can open'
  }
}

// Minutes to one decimal, without a trailing `.0`.
const minutes = (seconds) => String(Math.round(seconds / 6) / 10)

/**
 * An item's time window in the file, in minutes: `0-30 min`, `from 12 min`,
 * `to 5 min`, or null when it has neither end (the whole file).
 *
 * @param {object} item A row of `GET /sample/files/{id}/items`; `t0` and
 *   `t1` are seconds from the start of the file.
 * @returns {string|null}
 */
export function timeWindowLabel(item) {
  const from = typeof item?.t0 === 'number' ? minutes(item.t0) : null
  const to = typeof item?.t1 === 'number' ? minutes(item.t1) : null
  if (from !== null && to !== null) return `${from}-${to} min`
  if (from !== null) return `from ${from} min`
  if (to !== null) return `to ${to} min`
  return null
}

/**
 * The notification type of what following the link reports: the info that
 * there was nothing to open, and the warning that a sample could not be.
 */
export const OPEN_SAMPLES_TYPE = 'open_samples'

export const useSampleLinks = defineStore('app.sampleLinks', () => {
  // The files whose items are being fetched: their count shows a spinner, and
  // a second click does not race the first.
  const busy = reactive(new Set())

  // What the picker shows: the file and its groups, or null when it is shut.
  const picker = ref(null)

  /** Whether a file's items are being fetched. */
  const isBusy = (file) => busy.has(file?.sample_file_id)

  /**
   * Open a location the picker or a single batch named, closing the picker.
   *
   * @param {object} location A location of `locationFor`.
   */
  const open = (location) => {
    picker.value = null
    useLocation().open(location)
  }

  const closePicker = () => {
    picker.value = null
  }

  // A count promised samples the answer did not have (made before a
  // re-process, or the samples deleted since): every row of the file says 0
  // until its list is next loaded. Raw files has one, and the finder one for
  // each sample of the file it found.
  const zeroCount = (file) => {
    const { acquisition, finder } = useApp().data
    for (const row of [...acquisition.list, ...finder.list]) {
      if (row.sample_file_id === file.sample_file_id) row.sample_item_count = 0
    }
  }

  /**
   * Follow a file's count: fetch its items, then open them, offer the picker,
   * or say why there is nothing to open.
   *
   * @param {object} file A row of Raw files.
   */
  async function openSamples(file) {
    const id = file.sample_file_id
    if (busy.has(id)) return
    busy.add(id)
    let rows
    try {
      rows = await api.http.get(`/sample/files/${id}/items`, {
        use: 'read',
        type: OPEN_SAMPLES_TYPE
      })
    } catch {
      // The API layer has already said what went wrong.
      return
    } finally {
      busy.delete(id)
    }
    // An answer the read handler could not read: logged there, nothing to say.
    if (!Array.isArray(rows)) return

    if (rows.length === 0) {
      useApp().ui.notification.push({
        type: OPEN_SAMPLES_TYPE,
        status: 'info',
        message: `${emptyReason(file)}: ${file.filename}`
      })
      zeroCount(file)
      return
    }

    const groups = groupByBatch(rows)
    if (groups.length === 1) {
      open(locationFor(groups[0]))
    } else {
      picker.value = { file, groups }
    }
  }

  return { busy, picker, isBusy, open, closePicker, openSamples }
})
