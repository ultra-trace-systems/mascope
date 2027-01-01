import { ref, computed, watch } from 'vue'
import { defineStore } from 'pinia'

import { api } from '@/api'
import { metadataWrite } from '@/lib/acquisitionMetadata'
import { useApp } from '@/stores'

// The shared acquisition metadata of the open batch's files: which of them
// the user may write, and the writes. The values themselves come with the
// sample list (`acquisition_metadata`, read through from each sample's file).
//
// Editors of a file's instrument workspace write its metadata; a batch editor
// without that right reads only (docs/dev/sample_filters_and_metadata.md,
// decision 3). The server answers which files each user may write, for every
// file of the batch at once.
export const useAcquisitionMetadata = defineStore('browser.sample.acquisitionMetadata', () => {
  const app = useApp()

  const writable = ref(new Set())

  // The batch and the files the answer is for: a file copied into the open
  // batch asks again.
  const files = computed(() =>
    [
      ...new Set(
        (app.data.sample.list ?? [])
          .filter((sample) => sample.sample_batch_id === app.data.batch.focusedId)
          .map((sample) => sample.sample_file_id)
      )
    ]
      .sort()
      .join(',')
  )

  let asked = 0
  async function load() {
    const batchId = app.data.batch.focusedId
    const mine = ++asked
    if (!batchId || !files.value) {
      writable.value = new Set()
      return
    }
    let records
    try {
      records = await api.http.post(
        '/metadata/acquisition/read',
        { sample_batch_id: batchId },
        { use: 'read', type: 'load_acquisition_metadata' }
      )
    } catch {
      records = []
    }
    // A later batch's answer owns the set.
    if (mine !== asked) return
    writable.value = new Set(
      (records ?? []).filter((record) => record.writable).map((record) => record.sample_file_id)
    )
  }

  watch(() => [app.data.batch.focusedId, files.value], load, { immediate: true })

  /** Whether the user may write the shared metadata of a sample's file. */
  const canWrite = (sample) => writable.value.has(sample?.sample_file_id)

  /**
   * Write one field on a sample's file: every sample of the file, in every
   * batch, reads it. An emptied editor unsets the field, so that it inherits
   * again. The server reloads the sample lists of every batch holding the
   * file, this one included.
   *
   * @param {object} sample The row edited.
   * @param {object} field The registry field.
   * @param {*} input What the editor holds.
   * @returns {Promise<string|null>} Why the input was not sent, or null.
   */
  async function write(sample, field, input) {
    const body = metadataWrite(field, input)
    if (body.error) return body.error
    await api.http.patch(`/metadata/acquisition/${sample.sample_file_id}`, body, {
      use: 'update',
      type: 'update_acquisition_metadata'
    })
    return null
  }

  return { writable, load, canWrite, write }
})
