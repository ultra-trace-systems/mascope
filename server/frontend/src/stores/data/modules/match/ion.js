import { defineStore } from 'pinia'

import { api } from '@/api'
import { useData } from '@/lib/store'

import { useBatch } from '../batch'
import { useSample } from '../sample'
import { useMatchCollection } from './collection'

export const useMatchIon = defineStore('app.data.match.ion', () => {
  const name = 'match_ion'
  const key = 'target_ion_id'

  const data = useData(
    name,
    (params) =>
      api.http.post(
        '/match/records/ion',
        {
          ...params
        },
        {
          use: 'read',
          type: 'load_match_ion_records'
        }
      ),
    {
      key,
      events: ['match_reload'], // Cross-store event (match updates trigger reload)
      deps: () => {
        const sampleId = useSample().focusedId
        const batchId = useBatch().focusedId
        const collectionId = useMatchCollection().focusedId

        // Add sample/batch parameter based on selection
        return sampleId
          ? { sample_item_ids: [sampleId], target_collection_id: collectionId }
          : { sample_batch_id: batchId, target_collection_id: collectionId }
      },
      selection: { mode: 'multiple', persist: true }
    }
  )

  /**
   * The target ions a collection holds, as a sample reads them: the ions of
   * its compounds through the sample's mechanisms, where the collection is the
   * sample's batch's. The read the ion table lists them with. *Open match* on a
   * ledger row asks it of each of the batch's collections (MAS-713): the read
   * takes either a collection or ions, never both, so a collection's ions are
   * read whole.
   *
   * @param {{sampleId: string, collectionId: string}} ask
   * @returns {Promise<Set<string>>} the ions' ids
   */
  const ionIdsIn = async ({ sampleId, collectionId }) => {
    const records = await api.http.post(
      '/match/records/ion',
      { sample_item_ids: [sampleId], target_collection_id: collectionId },
      { use: 'read', type: 'read_collection_ion_ids' }
    )
    return new Set((Array.isArray(records) ? records : []).map((ion) => ion.target_ion_id))
  }

  return {
    ...data,
    ionIdsIn
  }
})
