import { ref, computed, reactive, watch } from 'vue'
import { defineStore } from 'pinia'

import { api } from '@/api'
import { monoisotopicIsotope } from '@/lib/chem'
import { debounce, sampleInstrumentType } from '@/lib/utils'

import { useUi } from '@/stores/ui'

import { useDataset } from '../dataset'
import { useSample } from '../sample'
import { useMatchCollection, useMatchIon } from '../match'

import { useMatchParams } from './params'

// MATCH VISUALIZATION

export const useMatchVisualized = defineStore('app.data.match.visualized', () => {
  const ui = useUi()
  const matchParams = useMatchParams()
  const sample = useSample()
  const matchCollection = useMatchCollection()
  const matchIon = useMatchIon()

  // state
  const ion = ref(null)
  const isotopes = ref(null)
  const isotopeSelected = ref(null)

  // Cache for tracking current visualization context
  const cache = reactive({
    sampleId: null,
    ionId: null,
    isotopeId: null,
    collectionId: null
  })

  // The number of the newest load. A load reads it again once its answer is
  // in, and drops an answer that is no longer the newest asked for: the answers
  // come back in any order, and an earlier sample's must not replace a later's.
  let newest = 0

  // The sample the last debounced `set` was for.
  let soonSampleId = null

  const instrument = computed(() => sample.focused?.instrument)
  const instrumentType = computed(() => sampleInstrumentType(sample.focused))

  /**
   * The isotope the match tab opens on: the ion's monoisotopic isotopologue,
   * which the ion formula names for a labelled ion. The endpoint sorts the
   * isotopes by m/z ascending, so the first of them is the lightest line - the
   * M0 of an unlabelled ion, but for a labelled one the reagent's unlabelled
   * remainder, a couple of percent of the line the ion is measured by.
   *
   * Derived here rather than in each view, so the isotope table's marked row and
   * the spectra chart's first figure cannot answer this differently.
   */
  const isotopeMain = computed(() =>
    monoisotopicIsotope(isotopes.value, ion.value?.target_ion_formula)
  )

  /**
   * Whether the match on screen is the focused sample's. Not while a match is
   * loading, nor when the focused sample has none for the ion. A rating is saved
   * for the focused sample, so it may only be given while this holds.
   */
  const ratable = computed(() => {
    const sampleId = ion.value?.match?.sample_item_id
    return (
      Boolean(sampleId) && sampleId === sample.focused?.sample_item_id && isotopes.value !== null
    )
  })

  // actions
  /**
   * Sets the match visualization state based on the provided sample, ion, and collection IDs.
   *
   * - If a new sample is selected, filter parameters are reset to defaults.
   * - If any of the identifiers change (sample, ion, or collection), the corresponding matches are loaded, and the visualization is activated.
   * - If parameters are provided, they override the current filter parameters.
   *
   * @param {Object} options - The parameters for setting the match visualized.
   * @param {string|null} [options.sampleId] - The ID of the sample to visualize.
   * @param {string|null} [options.ionId] - The ID of the ion to visualize.
   * @param {string|null} [options.collectionId] - The ID of the collection to visualize.
   */
  async function set({
    sampleId = cache.sampleId,
    ionId = cache.ionId,
    collectionId = cache.collectionId,
    isotopeId = null
  }) {
    console.debug('[🧬 data match.visualized] Set', {
      sampleId,
      ionId,
      collectionId,
      isotopeId
    })
    const sampleChanged = sampleId !== cache.sampleId
    const ionChanged = ionId !== cache.ionId

    // resolve ion filter params
    const ionMatchParams = matchIon.list.find((ion) => ion.target_ion_id === ionId)?.filter_params[
      sample.focused.instrument
    ]

    // Reset filter parameters if the sample or ion has changed and no new filter_parames to set are provided
    if ((sampleChanged || ionChanged) && !ionMatchParams) {
      matchParams.set()
    }

    // Update cache before "load" to prevent duplicate calls
    Object.assign(cache, { sampleId, ionId, isotopeId, collectionId })

    // Load matches and activate visualization
    await load({ sampleId, ionId, collectionId, isotopeId, init: true })
  }

  const setDebounced = debounce(set)

  function setSoon(options) {
    soonSampleId = options.sampleId
    setDebounced(options)
  }

  /**
   * Drop a `set` still waiting out its debounce. `clear` does not: it also runs
   * on a sample change with no match open, when the `set` waiting may be a
   * shared link's for that very sample.
   */
  function cancel() {
    setDebounced.cancel()
  }

  async function reload({ init } = { init: false }) {
    await load({ init })
  }

  async function clear() {
    console.debug('[🧬 data match.visualized] Clear')
    // A match still loading must not open once its answer is in.
    newest++
    if (!ion.value) {
      return
    }
    ui.chart.clear()
    ion.value = null
    isotopes.value = null
    isotopeSelected.value = null
    Object.assign(cache, { sampleId: null, ionId: null, isotopeId: null, collectionId: null })
  }

  async function load({ sampleId, ionId, collectionId, isotopeId, init } = { init: true }) {
    const request = ++newest
    // Hold on to the rows being replaced: the colours below are read off them,
    // and the reset on the next line would otherwise be all the lookup could see.
    const previous = isotopes.value
    isotopes.value = null
    // Resolve the ids not given from what was last asked for, before what is on
    // screen: a reload while the next sample's match is on its way is for that one.
    const sample_item_id =
      sampleId ??
      cache.sampleId ??
      ion.value?.match?.sample_item_id ??
      sample.focused?.sample_item_id
    const target_ion_id = ionId ?? cache.ionId ?? ion.value?.target_ion_id
    const target_collection_id =
      collectionId ?? cache.collectionId ?? matchCollection.focused.target_collection_id
    const target_isotope_id = isotopeId ?? isotopeSelected.value?.target_isotope_id
    if (!sample_item_id || !target_ion_id || !target_collection_id) {
      isotopeSelected.value = null
      return
    }

    // Fetch aggregated match data with nested match structure
    const response = await api.http.post(
      `/match/aggregate/sample/${sample_item_id}/ion`,
      {
        target_ion_id,
        target_collection_id,
        match_params: matchParams.ui
      },
      {
        use: 'read',
        type: 'load_matches'
      }
    )
    if (request !== newest) return
    if (!response?.match_ions?.[0]) {
      // No match for the ion in this sample. An open view stays open, on the ion
      // asked for and without a match, so that the next sample is followed.
      if (ion.value) ion.value = { ...describeIon(target_ion_id), match: null }
      isotopes.value = []
      isotopeSelected.value = null
      if (init) {
        matchParams.set({ params: matchParams.db })
      }
      return
    }
    // Store ion with nested match structure intact
    ion.value = response.match_ions[0]

    // Process isotopes - preserve color, format mz
    isotopes.value = response.match_isotopes.map((isotope) => ({
      ...isotope,
      // Preserve existing color if isotope was already loaded
      color:
        previous?.find((existing) => existing.target_isotope_id === isotope.target_isotope_id)
          ?.color ?? null,
      // Format mz to 4 decimal places
      mz: isotope.mz.toFixed(4)
    }))

    // Persist isotope selection if still valid
    if (target_isotope_id) {
      isotopeSelected.value =
        isotopes.value.find((iso) => iso.target_isotope_id === target_isotope_id) ?? null
    }

    // Initialize params from backend on first load
    if (init) {
      matchParams.set({ params: matchParams.db })
    }

    ui.chart.clear()

    // Load visualization data
    await api.http.post(
      `/visualization/ion_focus`,
      {},
      {
        params: {
          sample_item_id: sample_item_id,
          target_ion_id: target_ion_id,
          peak_min_intensity: matchParams.ui.peak_min_intensity,
          mz_tolerance: matchParams.ui.mz_tolerance,
          isotope_ratio_tolerance: matchParams.ui.isotope_ratio_tolerance
        },
        use: 'read',
        type: 'read_visualized_ion'
      }
    )
  }

  /** What is known of an ion the server answered no match for. */
  function describeIon(ionId) {
    if (ion.value.target_ion_id === ionId) return ion.value
    const listed = matchIon.list.find(({ target_ion_id }) => target_ion_id === ionId)
    return listed ?? { target_ion_id: ionId, filter_params: {} }
  }

  // Clear visualization when dataset changes
  const dataset = useDataset()
  watch(() => dataset.focused, clear)

  // Update visualization when sample focus changes (but keep same ion and collection)
  watch(
    () => sample.focused,
    async (focusedSample) => {
      console.debug('[🧬 data match.visualized] React to sample.focused')
      const sampleId = focusedSample?.sample_item_id
      // A `set` still waiting for the previous sample would fire after this step
      // and put that sample's match back. One waiting for this sample stays.
      if (soonSampleId !== sampleId) cancel()

      // Only update if we have an active visualization and a focused sample
      if (!ion.value || !focusedSample) {
        // The focused record is replaced when the sample list reloads. That is
        // no step, so the first match still loading for it goes on.
        if (focusedSample && cache.sampleId === sampleId) return
        clear()
        return
      }

      const ionId = cache.ionId
      const isotopeId = cache.isotopeId
      const collectionId = cache.collectionId

      // Update visualization with new sample but same ion/collection
      await set({ sampleId, ionId, isotopeId, collectionId })
    }
  )

  return {
    // state
    ion,
    isotopes,
    isotopeSelected,
    isotopeMain,
    ratable,
    instrument,
    instrumentType,
    // actions
    set: setSoon,
    cancel,
    reload,
    clear
  }
})
