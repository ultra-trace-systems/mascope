import { ref, computed, watch } from 'vue'
import { defineStore } from 'pinia'

import { FilterMatchMode, FilterService } from '@primevue/core/api'
import { compareBy } from '@/lib/ledger/useLedgerSort.js'
import { useApp } from '@/stores'

/**
 * The fields the batch search reads. The table takes them as its
 * globalFilterFields and the store's list searches the same ones, so the two
 * always hold the same rows.
 */
export const BATCH_SEARCH_FIELDS = ['sample_batch_name']

// Whether a batch passes the search, by the filter PrimeVue's table applies.
const passesSearch = (row, { value, matchMode }) =>
  BATCH_SEARCH_FIELDS.some((field) => FilterService.filters[matchMode](row[field], value))

export const useBatchTableConfig = defineStore('browser.sample.batchTable', () => {
  const app = useApp()

  const config = ref({
    sortField: 'sample_batch_name',
    sortOrder: -1,
    filters: {
      global: { value: null, matchMode: FilterMatchMode.CONTAINS }
    }
  })

  const defaultConfig = {
    sortField: 'sample_batch_name',
    sortOrder: -1,
    filters: {
      global: { value: null, matchMode: FilterMatchMode.CONTAINS }
    }
  }

  const isDefault = computed(() => JSON.stringify(config.value) === JSON.stringify(defaultConfig))

  // local storage persistence

  const storageKey = computed(() => `sample-browser-dataset[${app.data.dataset.focusedId}]`)

  // write to local storage - or clear the key when the config is back to its
  // default. Skipping the write for a default config used to leave whatever was
  // stored earlier behind, so sorting back to the default order kept restoring
  // the previous, non-default one on the next load.
  function writeConfig() {
    if (!app.data.dataset.focusedId) return

    if (isDefault.value) {
      localStorage.removeItem(storageKey.value)
    } else {
      localStorage.setItem(storageKey.value, JSON.stringify(config.value))
    }
  }

  // read from local storage, falling back on default
  function readConfig() {
    const storedState = localStorage.getItem(storageKey.value)
    const defaultState = JSON.stringify(defaultConfig)
    config.value = JSON.parse(storedState ?? defaultState)
  }

  // reset to default config and clear local storage
  function resetConfig() {
    config.value = structuredClone(defaultConfig)
    localStorage.removeItem(storageKey.value)
  }

  // write to local storage when any options update
  watch(() => config.value, writeConfig, { deep: true })

  // read from local storage when dataset changes
  watch(
    () => app.data.dataset.focusedId,
    () => {
      if (app.data.dataset.focusedId) {
        readConfig()
      }
    },
    { immediate: true }
  )

  // The rows the batch table shows, in its order, whether or not the table is
  // mounted: the pane takes it away while a batch is focused, and the
  // previous/next batch arrows step through this list just then. Derived from
  // the batch store's own list, so it follows every change of that list, but
  // not the focused record a reload then swaps in place (reloadRecord, in a
  // shallow list): focus a row by its id, never by the object here.
  const sortedFilteredBatchList = computed(() => {
    const { sortField, sortOrder, filters } = config.value
    const rows = app.data.batch.list.filter((row) => passesSearch(row, filters.global))
    // compareBy is the comparison PrimeVue's own sort makes.
    return sortField ? rows.sort(compareBy(sortField, sortOrder)) : rows
  })

  return {
    config,
    sortedFilteredBatchList,
    resetConfig
  }
})
