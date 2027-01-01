import { defineStore } from 'pinia'

import { api } from '@/api'
import { API_SLOW_RESPONSE_TIMEOUT } from '@/api/timeouts'

import { useData } from '@/lib/store'

import { useDataset } from './dataset'

export const useBatch = defineStore('app.data.batch', () => {
  const name = 'batch'
  const key = 'sample_batch_id'

  const data = useData(
    name,
    ({ dataset_id }) =>
      api.http.get(`/sample/batches`, {
        params: { dataset_id },
        use: 'read',
        type: 'load_batches'
      }),
    {
      key,
      deps: () => ({
        dataset_id: useDataset().focusedId
      }),
      selection: {
        subscribe: true,
        persist: true
      },
      read: (sample_batch_id) =>
        api.http.get(`/sample/batches/${sample_batch_id}`, {
          use: 'read',
          type: 'read_batch'
        })
    }
  )

  return {
    ...data,
    // api
    create: (batch) =>
      api.http.post(`/sample/batches`, batch, {
        use: 'create',
        type: 'create_batch'
      }),
    update: (batch) =>
      api.http.patch(`/sample/batches/${batch.sample_batch_id}`, batch, {
        use: 'update',
        type: 'update_batch'
      }),
    // A batch's assignment settings alone (`assignment_settings`, an object
    // that replaces them whole; null is the defaults), so the request carries
    // nothing else of the batch: the dialog sends what it changed.
    saveAssignmentSettings: ({ sample_batch_id, assignment_settings }) =>
      api.http.patch(
        `/sample/batches/${sample_batch_id}`,
        { assignment_settings },
        {
          use: 'update',
          type: 'update_batch_assignment_settings',
          errors: 'inline'
        }
      ),
    delete: ({ sample_batch_id }) =>
      api.http.delete(`/sample/batches/${sample_batch_id}`, {
        use: 'process',
        type: 'delete_batch'
      }),
    copy: ({ sample_batch_id, dataset_id, sample_batch_name, sample_batch_description }) =>
      api.http.post(
        `/sample/batches/${sample_batch_id}/copy`,
        {
          dataset_id,
          sample_batch_name,
          sample_batch_description
        },
        {
          use: 'process',
          type: 'copy_batch'
        }
      ),
    // Moves the batch whole into another dataset: same ID, samples, matches
    // and collections. One request, answered with the moved batch rather than
    // run as a background task.
    move: ({ sample_batch_id, dataset_id }) =>
      api.http.post(
        `/sample/batches/${sample_batch_id}/move`,
        { dataset_id },
        {
          use: 'update',
          type: 'move_batch'
        }
      ),
    // A batch made from a sample filter, which it keeps as its recipe
    // (`source_filter`; docs/dev/sample_filters_and_metadata.md, section 4.3).
    // The calls leave their failures to the dialog that made them: a refusal is
    // an answer there (a count to confirm, an append under way).
    //
    // The server counts what the filter selects before it makes the batch, and
    // a request given up on meanwhile would make one all the same.
    createFromFilter: async (body) => {
      const { data } = await api.http.post('/sample/batches/from-filter', body, {
        type: 'create_batch_from_filter',
        errors: 'inline',
        timeout: API_SLOW_RESPONSE_TIMEOUT
      })
      return { batch: data.data, count: data.count }
    },
    // One batch as the server has it now. Its recipe can be ahead of the list's
    // copy: a sample deleted from the batch joins `source_filter.excluded`, and
    // no event of the batch's tells.
    readNow: ({ sample_batch_id }) =>
      api.http.get(`/sample/batches/${sample_batch_id}`, {
        use: 'read',
        type: 'read_batch',
        errors: 'inline'
      }),
    saveRecipe: ({ sample_batch_id, filter }) =>
      api.http.put(
        `/sample/batches/${sample_batch_id}/recipe`,
        { filter },
        { type: 'update_batch_recipe', errors: 'inline' }
      ),
    previewRefresh: ({ sample_batch_id }) =>
      api.http.get(`/sample/batches/${sample_batch_id}/refresh`, {
        use: 'read',
        type: 'preview_batch_refresh',
        errors: 'inline'
      }),
    refresh: ({ sample_batch_id, re_include = [] }) =>
      api.http.post(
        `/sample/batches/${sample_batch_id}/refresh`,
        { re_include },
        {
          use: 'process',
          type: 'refresh_batch',
          errors: 'inline'
        }
      ),
    importSamples: async ({ batch, sample_items }) => {
      return await api.http.post(
        `/sample/batches/${batch.sample_batch_id}/import`,
        {
          sample_items
        },
        {
          use: 'process',
          type: 'import_samples'
        }
      )
    },
    rematch: async ({ sample_batch_id, full_remove = false, force = false }) =>
      api.http.post(
        `/match/rematch/batch/${sample_batch_id}`,
        {},
        {
          params: { full_remove, force },
          use: 'process',
          type: 'rematch_batch'
        }
      ),
    rematchBatches: async ({ sample_batch_ids, full_remove = false, force = false }) =>
      api.http.post(
        `/match/rematch/batches`,
        { sample_batch_ids },
        {
          params: { full_remove, force },
          use: 'process',
          type: 'rematch_batches'
        }
      ),
    exportPeaks: async ({ sample_batch_id }) =>
      api.http.post(
        `/sample/batches/${sample_batch_id}/export_peaks`,
        {},
        {
          use: 'process',
          type: 'export_batch_peaks'
        }
      ),
    /**
     * Export sample batch and its samples' match data to Excel spreadsheet.
     *
     * Initiates a background task to generate a multi-sheet Excel file containing
     * batch metadata, samples, match compounds, and match ions. The generated file
     * is automatically downloaded when ready.
     *
     * @async
     * @param {Object} params - Export parameters
     * @param {string} params.sample_batch_id - Sample batch unique identifier
     */
    exportSpreadsheet: async ({ sample_batch_id }) => {
      return await api.http.post(
        `/sample/batches/${sample_batch_id}/export/spreadsheet`,
        {},
        {
          use: 'process',
          type: 'export_batch_spreadsheet'
        }
      )
    }
  }
})
