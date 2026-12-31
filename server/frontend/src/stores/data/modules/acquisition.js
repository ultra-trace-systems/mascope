import { ref, reactive, computed, watch, watchEffect } from 'vue'
import { defineStore } from 'pinia'

import { api } from '@/api'
import { ALL_TIME, DEFAULT_TIME_MODE, daysOf, isTimeMode } from '@/lib/acquisitionTime'
import { makeLogger } from '@/lib/logging'
import { runtime } from '@/lib/runtime'
import { debounce } from '@/lib/utils'

import { useInstrument } from './instrument'

// --- pagination: default page size; rows-per-page options live in the pane.
const DEFAULT_ROWS = 100

export const useAcquisition = defineStore('app.data.acquisition', () => {
  const instrument = useInstrument()

  const logger = makeLogger({
    prefix: 'data acquisition',
    icon: '🗃️'
  })

  // --- list state
  const list = ref([])
  const selected = ref([])
  const focused = computed(() => (selected.value.length === 1 ? selected.value[0] : null))
  const multiselected = computed(() => selected.value.length > 1)
  const unfocus = () => {
    selected.value = []
  }

  const ready = reactive({
    filename: null
  })

  // --- pagination state
  // DataTable lazy mode binds `first` (offset in rows) and `rows` (page size).
  // The API expects `page = first / rows` and `limit = rows`.
  const first = ref(0)
  const rows = ref(DEFAULT_ROWS)
  const total = ref(0)

  // --- sort state: bound to DataTable; @sort event triggers reload.
  // API field names match SampleFile columns; `datetime` UI column maps to
  // `datetime_utc` server-side
  const SORT_FIELD_MAP = { datetime: 'datetime_utc' }
  const sortField = ref('datetime')
  const sortOrder = ref(-1)

  // --- time filter: a preset ('Last 7 days', 'All time', ...) or 'range'
  // with the ends the date pickers hold.
  const time = reactive(initTime(logger))
  const days = computed(() => daysOf(time.mode))
  // Coerce mode to 'range' when an explicit range is set, and back to the
  // default preset when both ends are cleared.
  watchEffect(() => {
    if (time.range.min || time.range.max) {
      time.mode = 'range'
    } else if (time.mode == 'range') {
      time.mode = DEFAULT_TIME_MODE
    }
  })

  /**
   * Show a preset range, dropping an explicit date range's ends with it. The
   * pickers go on showing the ends they hold, greyed out, and would bring the
   * range back the moment one of them is edited. Both ways of picking a
   * preset, the selector and the empty list, go through here, so they leave
   * the same state behind.
   *
   * @param {string} mode The preset, one of `TIME_MODES`.
   */
  function setTimeMode(mode) {
    time.range.min = null
    time.range.max = null
    time.mode = mode
  }

  // --- filename search: the text in the box (`search`) and the text the
  // list was asked for (`searchQuery`). The server searches, so a file on any
  // page is found; the request waits until typing pauses, and clearing the box
  // asks at once. Kept here rather than in the pane, so that opening files
  // from elsewhere can clear it.
  const SEARCH_WAIT_MS = 300
  const search = ref('')
  const searchQuery = ref('')
  let searchTimer = null
  watch(search, (text) => {
    clearTimeout(searchTimer)
    searchTimer = null
    const query = text.trim()
    if (!query) {
      searchQuery.value = ''
      return
    }
    searchTimer = setTimeout(() => {
      searchTimer = null
      searchQuery.value = query
    }, SEARCH_WAIT_MS)
  })
  /** Empty the box and the request at once, with no wait left pending. */
  const clearSearch = () => {
    clearTimeout(searchTimer)
    searchTimer = null
    search.value = ''
    searchQuery.value = ''
  }
  // Whether a file belongs in the searched list, as the server matches: a
  // new file outside the search changes nothing on screen.
  const keepsSearch = (record) =>
    !searchQuery.value ||
    (record.filename ?? '').toLowerCase().includes(searchQuery.value.toLowerCase())

  // --- page filter: narrows the loaded page on the client (polarity).
  const polarity = ref('')

  // --- processing status filter: the statuses to keep, or null for any.
  // Server-side, so it spans every page. With a recent preset, "recent" is
  // then when a file's status was recorded rather than when it was acquired:
  // a file uploaded or re-processed long after acquisition is still found.
  const processingStatus = ref(null)
  const keepsStatus = (record) =>
    !processingStatus.value || processingStatus.value.includes(record.processing_status)

  // Single watcher for the server-side filters: reset paginator + selection,
  // then reload, once however many of them changed in the same tick (Clear
  // filters changes them all). Ordering matters - the reload must see first=0
  // to fetch page 0, so a search that shrinks the list never asks for a page
  // past its end.
  watch([time, processingStatus, searchQuery], async () => {
    unfocus()
    first.value = 0
    await load()
  })

  // --- instrument: reset to page 0 + reload on change; manage socket rooms.
  watch(
    computed(() => instrument.focused?.instrument),
    async () => {
      first.value = 0
      await load()
    }
  )
  watch(
    () => instrument.focused,
    () => unfocus()
  )

  // --- whether anyone is looking. Raw files is one tab of one route, and the
  // store outlives it, so a tab parked on another tab used to follow its
  // instrument's room for nothing. With every instrument listed that cost is
  // multiplied by the instruments, so the rooms are held only while the pane
  // says it is showing them, and the list is reloaded when it comes back.
  const watching = ref(false)
  const setWatching = (on) => {
    if (watching.value === on) return
    watching.value = on
    if (on) load()
  }

  // --- socket rooms. An acquisition event is emitted into its instrument's
  // own room, so listing every instrument means holding every one of those
  // rooms - one focused instrument is not a special case of that, it is one
  // room instead of all of them. Reconciled rather than toggled, because the
  // instrument list loads after the store and grows as files arrive. An
  // instrument the user has no access to is listed too, marked disabled, and
  // the server refuses its room: asking for it anyway only earns a refusal,
  // logged as a warning, every time the list is shown.
  let subscribed = new Set()
  const rooms = computed(() => {
    if (!watching.value) return []
    const shown = instrument.focused ? [instrument.focused] : (instrument.list ?? [])
    return shown.filter((known) => !known.disabled).map((known) => known.instrument)
  })
  watch(
    () => rooms.value.join(','),
    () => {
      const wanted = new Set(rooms.value)
      for (const room of subscribed) {
        if (!wanted.has(room)) api.socket.removeSubscription(room)
      }
      for (const room of wanted) {
        if (!subscribed.has(room)) api.socket.addSubscription(room)
      }
      subscribed = wanted
    },
    { immediate: true }
  )

  /** Whether the list is showing an instrument's files at all. */
  const listsInstrument = (name) => !instrument.focused || instrument.focused.instrument === name

  // --- loading: only the latest request's answer is kept, and a row update
  // that arrives while a load is in flight is applied again on top of its
  // answer, which may predate it.
  let latestLoad = 0
  let updatesDuringLoad = null

  // Where the list stands, for the pane to tell an empty answer from no answer
  // yet: whether any answer has landed, whether the latest request is still
  // out, and what the latest request failed with, if it did. A failed request
  // leaves the list as it was.
  const loaded = ref(false)
  const pending = ref(false)
  const loadError = ref(null)

  /**
   * Fetch the page the filters describe.
   *
   * `pending` is raised for a load the user asked for - opening the tab, a
   * filter, a page, a retry - and not for a `background` one, the refresh a
   * server event triggers: the list stays on screen as it is until the answer
   * replaces it, and an empty list would otherwise flicker into a spinner on
   * every file that arrives outside the range.
   *
   * @param {object} [options]
   * @param {boolean} [options.background] Whether a server event asked, not the user.
   */
  async function load({ background = false } = {}) {
    const loadId = ++latestLoad
    updatesDuringLoad ??= new Map()
    if (!background) pending.value = true
    let answer = null
    if (time.mode === ALL_TIME) {
      // The range route with neither end: every file the filters keep.
      answer = await loadRange({ min: null, max: null })
    } else if (time.mode.startsWith('Last')) {
      answer = await loadRecent(days.value)
    } else if (time.mode == 'range') {
      answer = await loadRange(time.range)
    }
    if (loadId !== latestLoad) return
    pending.value = false
    const updates = updatesDuringLoad
    updatesDuringLoad = null
    if (!answer) return
    if (answer.error) {
      loadError.value = answer.error
      return
    }
    loadError.value = null
    loaded.value = true
    list.value = answer.items
    total.value = answer.results
    for (const [recordId, record] of updates) applyUpdate(recordId, record)
  }

  // Raw axios call (no `use: read` handler) so we can read both `data` and
  // `results` from the unified response envelope for the paginator total.
  async function loadRecent(daysCount = 7) {
    try {
      const response = await api.http.get('/sample/files/recent', {
        params: {
          instrument: instrument.focused?.instrument,
          sort: SORT_FIELD_MAP[sortField.value] ?? sortField.value,
          order: sortOrder.value === 1 ? 'asc' : 'desc',
          days: daysCount,
          recent_by: processingStatus.value ? 'processing' : undefined,
          processing_status: processingStatus.value ?? undefined,
          filename_contains: searchQuery.value || undefined,
          page: Math.floor(first.value / rows.value),
          limit: rows.value
        },
        // Repeat the key for each status (`a=1&a=2`), the form the API reads
        // a list from.
        paramsSerializer: { indexes: null },
        type: 'load_recent_sample_files'
      })
      const { data: items = [], results = 0 } = response.data ?? {}
      return { items, results }
    } catch (err) {
      logger.error(`failed to load recent sample files: ${err}`)
      return { error: err }
    }
  }

  async function loadRange(range) {
    try {
      const response = await api.http.get('/sample/files', {
        params: {
          datetime_min: range.min?.toISOString(),
          datetime_max: range.max?.toISOString(),
          instrument: instrument.focused?.instrument,
          sort: SORT_FIELD_MAP[sortField.value] ?? sortField.value,
          order: sortOrder.value === 1 ? 'asc' : 'desc',
          processing_status: processingStatus.value ?? undefined,
          filename_contains: searchQuery.value || undefined,
          page: Math.floor(first.value / rows.value),
          limit: rows.value
        },
        paramsSerializer: { indexes: null },
        type: 'load_sample_file_range'
      })
      const { data: items = [], results = 0 } = response.data ?? {}
      return { items, results }
    } catch (err) {
      logger.error(`failed to load sample file range: ${err}`)
      return { error: err }
    }
  }

  // --- paginator handler wired to DataTable's @page event, clears selection.
  // Skip reload when neither offset nor page size changed (guards against
  // PrimeVue's spurious @page emission on mount with lazy + :first bound).

  function setPage(event) {
    if (event.first === first.value && event.rows === rows.value) return
    first.value = event.first
    rows.value = event.rows
    unfocus()
    load()
  }

  // --- sort handler wired to DataTable's @sort event, clears selection and resets paginator.
  function setSort(event) {
    sortField.value = event.sortField ?? 'datetime'
    sortOrder.value = event.sortOrder ?? -1
    first.value = 0
    unfocus()
    load()
  }

  // --- socket events: refetch current page on create/delete to keep page
  // contents and total count consistent; update in place on update.
  // Debounced, with a ceiling: every reload refetches the page, and several
  // instruments ingesting at once produce a steady stream of events between
  // them. Without `maxWait` a stream whose gaps stay under the wait would
  // hold the reload off for as long as it lasted, leaving the list stale
  // exactly while it is busiest.
  const RELOAD_WAIT_MS = 300
  const RELOAD_AT_THE_LATEST_MS = 2000
  const reload = debounce(() => load({ background: true }), RELOAD_WAIT_MS, {
    maxWait: RELOAD_AT_THE_LATEST_MS
  })

  // A file of an instrument Mascope has never seen announces itself before
  // its instrument does: the server emits `acquisition_created` into the new
  // instrument's room, and only afterwards creates the instrument and
  // announces that. The file's own event therefore goes to a room nobody has
  // joined, and joining it once the instrument appears is already too late to
  // hear it - so the instrument appearing is itself the signal to reload.
  // Only while showing all of them: with one focused, a new instrument
  // changes nothing on screen.
  watch(
    () => (instrument.list ?? []).length,
    (now, before) => {
      if (watching.value && !instrument.focused && now > before) reload()
    }
  )

  api.socket.on('acquisition_created', (payload) => {
    const { record } = payload
    if (listsInstrument(record.instrument) && keepsSearch(record)) {
      reload()
    }
  })

  // A status change can move a file into or out of a status filter, which
  // only a reload can place on the right page.
  const reloadForStatus = reload

  // A row's `sample_item_count` is the list route's, scoped to the person
  // reading it; an update is the bare file as broadcast to the instrument's
  // room, with no count. So the row keeps the count it had, and a change of
  // status - binding makes a file's samples, re-processing deletes them -
  // reloads the page for the new one (docs/dev/raw_file_sample_links.md,
  // section 4.5).
  function applyUpdate(recordId, record) {
    const index = list.value.findIndex((f) => f.sample_file_id === recordId)
    if (index >= 0) {
      if (keepsStatus(record)) {
        const previous = list.value[index]
        list.value[index] =
          record.sample_item_count === undefined && previous.sample_item_count !== undefined
            ? { ...record, sample_item_count: previous.sample_item_count }
            : record
        logger.log(`updated ${record.filename}`)
        if (record.processing_status !== previous.processing_status) reload()
      } else {
        reloadForStatus()
      }
    } else if (
      processingStatus.value &&
      keepsStatus(record) &&
      keepsSearch(record) &&
      listsInstrument(record.instrument)
    ) {
      reloadForStatus()
    }
  }

  api.socket.on('acquisition_updated', (payload) => {
    const { record_id, record } = payload
    updatesDuringLoad?.set(record_id, record)
    applyUpdate(record_id, record)
  })

  api.socket.on('acquisition_deleted', (payload) => {
    const { record_id } = payload
    if (selected.value.some((s) => s.sample_file_id === record_id)) {
      unfocus()
    }
    load({ background: true })
  })

  const resetFilters = () => {
    selected.value = []
    first.value = 0
    time.mode = initTime(logger).mode
    time.range = initTime(logger).range
    processingStatus.value = null
    clearSearch()
    polarity.value = ''
  }

  /**
   * Show the files of an instrument that ended in one status, acquired since
   * a time: what a kept notification names. The search and the polarity
   * filter are cleared, so neither hides what was asked for.
   *
   * @param {object} files
   * @param {string} files.instrument The instrument.
   * @param {string|null} files.status The status, or null for any.
   * @param {Date|null} files.since The earliest acquisition time, if any.
   */
  function showFiles({ instrument: name, status, since }) {
    instrument.focus({ instrument: name })
    clearSearch()
    polarity.value = ''
    processingStatus.value = status ? [status] : null
    if (since) {
      time.range.min = since
      time.range.max = null
    }
  }

  return {
    // state
    list,
    selected,
    focused,
    multiselected,
    unfocus,
    ready,
    time,
    processingStatus,
    search,
    searchQuery,
    clearSearch,
    polarity,
    first,
    rows,
    total,
    loaded,
    pending,
    loadError,
    // actions
    load,
    watching,
    setWatching,
    setPage,
    sortField,
    sortOrder,
    setSort,
    setTimeMode,
    resetFilters,
    showFiles
  }
})

const toDate = (iso) => (iso ? new Date(iso) : null)

/**
 * The range the list opens on: the deployment's `acquisition_filter`, else the
 * default. A string names a preset or a `Last N days` of its own; one that
 * names neither would send no request at all, or the recent route's own
 * one-day default under a label that says otherwise, so it is reported and
 * the default stands in.
 *
 * @param {object} logger Where a setting that cannot be read is reported.
 */
function initTime(logger) {
  const configured = runtime.config.acquisition_filter
  if (configured) {
    if (typeof configured == 'string') {
      if (isTimeMode(configured)) return { mode: configured, range: { min: null, max: null } }
      logger.warn(
        `acquisition_filter '${configured}' names no time range; opening on '${DEFAULT_TIME_MODE}'`
      )
    } else if (typeof configured == 'object') {
      return {
        mode: 'range',
        range: { min: toDate(configured.min), max: toDate(configured.max) }
      }
    }
  }
  return { mode: DEFAULT_TIME_MODE, range: { min: null, max: null } }
}
