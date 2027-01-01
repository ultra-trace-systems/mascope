import { computed, ref, watch } from 'vue'
import { defineStore } from 'pinia'

import { api } from '@/api'
import { isRefusedRequest } from '@/api/utils'
import {
  emptyFilter,
  filtersEqual,
  isEmptyFilter,
  normalizeFilter,
  toggleValue,
  withClause
} from '@/lib/finder/filter'
import { makeLogger } from '@/lib/logging'
import { useAuth } from '@/stores/auth'

import { useBatch } from './batch'

// --- pagination: default page size; rows-per-page options live in the pane.
const DEFAULT_ROWS = 100

/**
 * The finder (docs/dev/sample_filters_and_metadata.md, section 4.2): the
 * filter of the *Find samples* destination, the page of acquisition samples it
 * finds, and the counts of each clause's values under it.
 *
 * The filter is the one piece of state: every control changes it and both
 * requests follow it. The page shape is the Raw files store's (acquisition.js):
 * DataTable binds `first` and `rows`, and the server sorts and pages. Nothing
 * is asked for until the pane says it is on screen (`setWatching`), and both
 * answers are read again each time it comes back.
 */
export const useFinder = defineStore('app.data.finder', () => {
  const logger = makeLogger({ prefix: 'data finder', icon: '🔎' })

  // --- the filter, always in its normal form (lib/finder/filter.js)
  const filter = ref(emptyFilter())
  const filtered = computed(() => !isEmptyFilter(filter.value))

  // --- the page
  const list = ref([])
  const selected = ref([])
  const first = ref(0)
  const rows = ref(DEFAULT_ROWS)
  const total = ref(0)
  const sortField = ref('datetime_utc')
  const sortOrder = ref(-1)

  // Where the page stands, as in the Raw files store: whether any answer has
  // landed, whether the latest request is still out, and what it failed with.
  const loaded = ref(false)
  const pending = ref(false)
  const loadError = ref(null)

  // --- the facets: the counts of each clause's values under the other clauses
  const facets = ref(null)
  const facetsError = ref(null)

  // Only the latest request's answer is kept, of each kind.
  let latestLoad = 0
  let latestFacets = 0

  /**
   * Ask for the page the filter, the sort and the paginator describe.
   *
   * @param {object} [options]
   * @param {boolean} [options.background] Not asked for by the person: the
   *   page on screen stays as it is until the answer replaces it.
   */
  async function load({ background = false } = {}) {
    const id = ++latestLoad
    if (!background) pending.value = true
    try {
      const { data: answer } = await api.http.post(
        '/samples/search',
        {
          filter: filter.value,
          sort: sortField.value,
          order: sortOrder.value === 1 ? 'asc' : 'desc',
          page: Math.floor(first.value / rows.value),
          limit: rows.value
        },
        { type: 'find_samples', errors: 'inline' }
      )
      if (id !== latestLoad) return
      list.value = answer.data
      total.value = answer.total
      loaded.value = true
      loadError.value = null
    } catch (error) {
      if (id !== latestLoad) return
      logger.error(`failed to find samples: ${error}`)
      loadError.value = error
    }
    pending.value = false
  }

  /** Ask for the counts of each clause's values under the filter. */
  async function loadFacets() {
    const id = ++latestFacets
    try {
      const { data: answer } = await api.http.post(
        '/samples/facets',
        { filter: filter.value },
        { type: 'find_samples', errors: 'inline' }
      )
      if (id !== latestFacets) return
      facets.value = answer.facets
      facetsError.value = null
    } catch (error) {
      if (id !== latestFacets) return
      logger.error(`failed to count the facets: ${error}`)
      facetsError.value = error
    }
  }

  /** Both answers again: a retry, or the pane back on screen. */
  const refresh = (options) => Promise.all([load(options), loadFacets()])

  // --- whether anyone is looking
  const watching = ref(false)
  const setWatching = (on) => {
    if (watching.value === on) return
    watching.value = on
    if (on) refresh()
  }

  /**
   * Take a filter: one a control made, a link's, or a batch's recipe. The list
   * goes back to its first page, with nothing selected.
   */
  function setFilter(next) {
    const normal = normalizeFilter(next)
    if (filtersEqual(normal, filter.value)) return
    filter.value = normal
    first.value = 0
    selected.value = []
    if (watching.value) refresh()
  }
  /** Switch a facet's value on or off. */
  const toggle = (clause, value) => setFilter(toggleValue(filter.value, clause, value))
  /** Set the time clause, `{from, to}`, or drop it for null. */
  const setRange = (range) => setFilter(withClause(filter.value, 'datetime_utc', range))
  /** Drop every clause. */
  const clear = () => setFilter(emptyFilter())

  // --- paginator and sort, wired to DataTable's events. PrimeVue emits @page
  // on mount with a lazy table, which asks for nothing new.
  function setPage(event) {
    if (event.first === first.value && event.rows === rows.value) return
    first.value = event.first
    rows.value = event.rows
    selected.value = []
    load()
  }
  function setSort(event) {
    sortField.value = event.sortField ?? 'datetime_utc'
    sortOrder.value = event.sortOrder ?? -1
    first.value = 0
    selected.value = []
    load()
  }

  // --- the two actions: the filter goes to the server, never the ids it finds.

  /**
   * Create a batch from the filter.
   *
   * @param {object} batch - the batch's `dataset_id`, `sample_batch_name`,
   *   `sample_batch_description` and `target_collection_ids`, and
   *   `confirm_above` once the person confirmed a count
   * @returns {Promise<{batch: object, count: number}>}
   */
  const createBatch = (batch) => useBatch().createFromFilter({ filter: filter.value, ...batch })

  /**
   * Add what the filter finds to a batch: the batch takes the filter as its
   * recipe, and is refreshed from it, which appends what it does not hold yet.
   * A batch that has this filter already is only refreshed.
   *
   * A refused refresh adds nothing, so the batch gets the filter it had back.
   * Any other failure, a lost answer above all, leaves it this one: the server
   * may have taken the refresh, and the samples then arrive. Where the batch is
   * left with this filter, for that or because its own could not go back (it
   * had none, or the server is out of reach), the failure says so: `filterKept`
   * is true, and the batch's next refresh adds what this filter finds.
   *
   * @param {object} batch - its `sample_batch_id`, and the `source_filter` it
   *   has now
   */
  async function addToBatch({ sample_batch_id, source_filter }) {
    const batches = useBatch()
    const own = source_filter?.filter ?? null
    const replaces = !own || !filtersEqual(own, filter.value)
    if (replaces) await batches.saveRecipe({ sample_batch_id, filter: filter.value })
    try {
      await batches.refresh({ sample_batch_id })
    } catch (failure) {
      if (replaces) {
        const ownAgain =
          isRefusedRequest(failure) && (await giveBack({ sample_batch_id, filter: own }))
        failure.filterKept = !ownAgain
      }
      throw failure
    }
  }
  /** Give a batch the filter it had back. Answers whether it has it. */
  async function giveBack({ sample_batch_id, filter }) {
    if (!filter) return false
    try {
      await useBatch().saveRecipe({ sample_batch_id, filter })
      return true
    } catch (error) {
      logger.error(`failed to give the batch its filter back: ${error}`)
      return false
    }
  }

  // The next person to sign in in this tab starts with nothing of the last
  // one's: neither what they looked for nor what they found.
  const auth = useAuth()
  watch(
    () => Boolean(auth.user),
    (signedIn) => {
      if (signedIn) return
      latestLoad += 1
      latestFacets += 1
      filter.value = emptyFilter()
      list.value = []
      selected.value = []
      facets.value = null
      first.value = 0
      total.value = 0
      loaded.value = false
      pending.value = false
      loadError.value = null
      facetsError.value = null
    }
  )

  return {
    // state
    filter,
    filtered,
    list,
    selected,
    first,
    rows,
    total,
    sortField,
    sortOrder,
    loaded,
    pending,
    loadError,
    facets,
    facetsError,
    watching,
    // actions
    setFilter,
    toggle,
    setRange,
    clear,
    load,
    refresh,
    setWatching,
    setPage,
    setSort,
    createBatch,
    addToBatch
  }
})
