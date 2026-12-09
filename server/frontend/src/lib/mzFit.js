import { ref, reactive } from 'vue'

import { api } from '@/api'
import { getApiErrorMessage } from '@/api/utils'

import { useApp } from '@/stores'

import { applyInstrumentDefaults } from '@/lib/calibrationDefaults'

export const useMzFit = () => {
  const app = useApp()

  // Seed values until the instrument defaults are fetched for a sample.
  const DEFAULT_MZ_CALIBRATION_PARAMS = {
    match_score_min: 0,
    isotope_abundance_min: 0.15,
    peak_intensity_min: 0, //1000,
    refine_window: 100,
    snr_threshold: 10.0
  }

  // What the instrument defaults say of the TOF node and no fit reads: the
  // dialog shows it read-only
  const NOT_PARAMETERS = ['search_window_ppm']

  // state
  const active = ref(null)
  const status = ref(null)
  const current = ref(null)
  const error = ref(null)
  const stats = ref(null)
  const affectedBatches = ref([])
  const affectedSamples = ref([])
  const mzCalibrationParams = reactive({ ...DEFAULT_MZ_CALIBRATION_PARAMS })
  // The instrument defaults fetched last, as the backend gave them, for the
  // fields the dialog shows read-only; null until they arrive
  const instrumentDefaults = ref(null)
  // Defaults the current parameter values were seeded from; used to tell
  // user-modified fields apart when instrument defaults arrive.
  let paramsBaseline = { ...DEFAULT_MZ_CALIBRATION_PARAMS }

  let defaultsSampleId = null

  // The preview launched last: the sample it fits, and its process id once the
  // launch has answered. The dialog stays mounted and starts a new preview when
  // it opens on another sample or another sample of a batch is picked, without
  // cancelling the one before, so outcomes of earlier previews keep arriving.
  // Only this one's are shown. `null` after `unload()`: nothing is waited for.
  let preview = null
  // Process ids of previews launched before the latest one, so that an outcome
  // of an earlier preview of the same sample is not taken for the latest's
  // while the latest has not been told its own id yet. Capped: one stays only
  // until its outcome is dropped, and one whose outcome never comes would
  // otherwise stay for the life of the tab.
  const superseded = new Set()
  const MAX_SUPERSEDED = 100
  function supersede(processId) {
    if (!processId) return
    superseded.add(processId)
    if (superseded.size > MAX_SUPERSEDED) superseded.delete(superseded.values().next().value)
  }
  // The sample the fit in `current` was made for: `apply()` sends it for that
  // sample only.
  let fitSampleId = null

  async function loadInstrumentDefaults(sample) {
    // Instrument-appropriate defaults (Orbitrap vs TOF differ an order of
    // magnitude in refine window and SNR threshold). User-modified fields
    // are preserved; untouched fields follow the sample's instrument.
    if (!sample?.sample_item_id || sample.sample_item_id === defaultsSampleId) return
    const fetched = (
      await api.http.get(`/calibration/default_params`, {
        params: {
          sample_item_id: sample.sample_item_id
        },
        use: 'read',
        type: 'read_calibration_default_params'
      })
    )?.params
    if (!fetched) return
    // The dialog shows the defaults' read-only values from here; a value the
    // node reports and no fit reads is not sent back as a parameter
    instrumentDefaults.value = fetched
    const settable = Object.fromEntries(
      Object.entries(fetched).filter(([key]) => !NOT_PARAMETERS.includes(key))
    )
    Object.assign(
      mzCalibrationParams,
      applyInstrumentDefaults(mzCalibrationParams, paramsBaseline, settable)
    )
    paramsBaseline = { ...settable }
    defaultsSampleId = sample.sample_item_id
  }

  async function load(sample) {
    const stored = await api.http.get(`/calibration/mz_calibration`, {
      params: {
        sample_item_id: sample.sample_item_id
      },
      use: 'read',
      type: 'read_mz_calibration'
    })
    if (stored) {
      current.value = stored
      fitSampleId = sample.sample_item_id
    }
    await loadInstrumentDefaults(sample)
    active.value = sample
  }

  async function unload() {
    // An outcome that lands from here on is for a dialog that has closed or
    // moved on to another sample
    supersede(preview?.processId)
    preview = null
    active.value = null
    status.value = null
    current.value = null
    error.value = null
    stats.value = null
    affectedBatches.value = []
    affectedSamples.value = []
  }

  // A preview: the fit is rendered where it was asked for, so its outcome is
  // claimed and not toasted as well (an error still is). No `use` handler: the
  // process id rides on the `Process-ID` response header, and the `process`
  // handler throws the response itself away.
  //
  // A launch that fails has no process, and its error is reported by the http
  // layer under the request's own type, which the watcher below never sees: it
  // is shown here instead, if this launch is still the latest.
  async function compute(sample) {
    const { sample_item_id } = sample ?? active.value
    await unload()
    const launch = { sampleId: sample_item_id, processId: null }
    preview = launch
    let response
    try {
      response = await api.http.post(`/calibration/mz_fit`, mzCalibrationParams, {
        params: { sample_item_id },
        type: 'mz_fit'
      })
    } catch (failure) {
      if (preview === launch) {
        status.value = 'error'
        error.value = getApiErrorMessage(failure, null)
      }
      return
    }
    const processId = response?.headers?.['process-id']
    app.ui.notification.claim(processId)
    launch.processId = processId ?? null
    if (preview !== launch) supersede(processId)
  }

  // `acceptQualityIssues`: store the fit as verified even though it misses the
  // quality bar. Only after the operator has been shown the issues.
  //
  // A fit made for another sample is not sent: the server would store it, as a
  // poor fit under the default quality gate, and match this sample on the other
  // sample's mass axis. Returns whether the fit was sent.
  async function apply(sample, { acceptQualityIssues = false } = {}) {
    const { filename, sample_item_id } = sample ?? active.value
    if (!current.value || fitSampleId !== sample_item_id) {
      console.warn(
        `[mzFit] not applying a fit made for sample ${fitSampleId} to sample ${sample_item_id}`
      )
      return false
    }
    await api.http.post(
      `/calibration/mz_apply`,
      { fit: current.value, accept_quality_issues: acceptQualityIssues },
      {
        params: { filename },
        use: 'process',
        type: 'apply_mz_fit'
      }
    )
    return true
  }

  // The sample an outcome is for. A pending and a success packet carry it in
  // their data; a warning and an error raised by the fit carry it in the
  // exception's technical message (`_notification_data`, calibration_controller
  // `calibration_mz_fit`). An error the fit did not raise itself (a sample not
  // found, an unexpected failure) carries none.
  const sampleOf = (payload) =>
    payload?.data?.sample_item_id ?? payload?.error?.detail?._notification_data?.sample_item_id

  // Whether an outcome is the latest preview's. Its process id has to be that
  // preview's, and the sample it names, when it names one, that preview's
  // sample. One that lands before the 202 has told us the id is taken on its
  // sample alone, unless it is from a preview known to be an earlier one. One
  // with no process id is not a fit's outcome (see `compute`).
  const isLatestPreview = (payload) => {
    const processId = payload?.process_id
    if (!preview || !processId || superseded.has(processId)) return false
    const sampleId = sampleOf(payload)
    if (preview.processId) {
      return processId === preview.processId && (sampleId == null || sampleId === preview.sampleId)
    }
    return sampleId === preview.sampleId
  }

  app.ui.notification.on('calibration_mz_fit', (payload) => {
    if (!isLatestPreview(payload)) return
    status.value = payload?.status
    fitSampleId = preview.sampleId
    if (payload?.status === 'success') {
      current.value = payload?.data?.fit
      stats.value = payload?.data?.stats
      affectedBatches.value = payload?.data?.affected_sample_batch_ids ?? []
      affectedSamples.value = payload?.data?.affected_sample_item_ids ?? []
    }
    if (payload?.status === 'error') {
      error.value = payload?.message
      // Critical errors prevent further steps
      stats.value = null
      current.value = null
      affectedBatches.value = []
      affectedSamples.value = []
    }
    if (payload?.status === 'warning') {
      error.value = payload?.message
      // Allow further steps if stats are available
      current.value = payload?.error?.detail?.data?.fit
      stats.value = payload?.error?.detail?.data?.stats
      affectedBatches.value = payload?.error?.detail?.data?.affected_sample_batch_ids ?? []
      affectedSamples.value = payload?.error?.detail?.data?.affected_sample_item_ids ?? []
    }
  })

  return reactive({
    // state
    status,
    current,
    error,
    stats,
    affectedBatches,
    affectedSamples,
    mzCalibrationParams,
    instrumentDefaults,
    // actions
    load,
    loadInstrumentDefaults,
    unload,
    compute,
    apply
  })
}
