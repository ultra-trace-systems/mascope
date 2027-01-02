<script setup>
import ProgressSpinner from 'primevue/progressspinner'
import Message from 'primevue/message'
import DataTable from 'primevue/datatable'
import Column from 'primevue/column'
import Button from 'primevue/button'
import Dialog from 'primevue/dialog'
import Listbox from 'primevue/listbox'
import { useConfirm } from 'primevue/useconfirm'
import { num } from '@/lib/formatters'

import { computed, watch, reactive, ref, watchEffect } from 'vue'

import { api } from '@/api'
import { useApp } from '@/stores'
import { useMzFit } from '@/lib/mzFit'
import { PaneSettingsCalibration } from '@/lib/panes'
import { canCalibrateInstruments } from '@/lib/permissions'
import { segmentListItems, splitQualityIssues } from '@/lib/calibrationSegments'
import { calibrationPointRows } from '@/lib/calibrationPoints'
import { calibrationSettingsText } from '@/lib/calibrationSettings'
import { transferText } from '@/lib/calibrationTransfer'

const mzFit = useMzFit()
const confirm = useConfirm()

const app = useApp()
const layer = 'dialog_calibration' // Help-mode layer for dialog

const visible = defineModel('visible')

const props = defineProps({
  context: {
    type: Object
  }
})

watch(visible, (value) => {
  if (!value) {
    app.ui.help.set(null)
  } else {
    app.ui.help.set(layer)
  }
})

const original = computed(() => props.context ?? app.data.sample.focused)
const batch = computed(() => (original.value?.sample_item_id ? null : original.value))
const samples = ref(null)
const previewSample = ref()
watchEffect(async () => {
  samples.value =
    batch.value && visible.value
      ? await api.http.get(`/samples`, {
          params: {
            sample_batch_id: batch.value.sample_batch_id,
            batch_matches_info: false,
            sort: 'datetime_utc'
          },
          use: 'read',
          type: 'load_samples'
        })
      : null
  previewSample.value = samples.value?.length > 0 ? { ...samples.value[0] } : null
})

// Gating the action here rather than only at the context menu covers every way
// in - the sample and batch menus, and the batch status icon, which opens this
// dialog directly. For a batch the instruments come from the samples this
// dialog already loads, so the answer is exact rather than best-effort.
const canCalibrate = computed(() => {
  const instruments = batch.value
    ? (samples.value ?? []).map((sample) => sample?.instrument)
    : [original.value?.instrument]
  return canCalibrateInstruments(
    app.data.workspace.list,
    app.auth.user,
    instruments.filter(Boolean)
  )
})

const state = reactive({
  previous: null
})

const title = computed(() =>
  batch.value
    ? `Calibrate batch "${original.value?.sample_batch_name}"`
    : `Calibrate sample "${original.value?.sample_item_name}"`
)

// Why the previewed fit misses the quality bar (empty when it clears it). The
// backend judges again on apply; this is what the operator is shown first.
const qualityIssues = computed(() => mzFit.current?.quality_issues ?? [])

// The scan ranges of a stitched sample, each with how it came by its
// calibration, as lists to show: of the calibration the sample runs on, which
// its record lists and its badge names, and of the fit previewed here. The two
// read the same where this fit repeats the one applied. They differ where that
// one was made at other settings - the pipeline widens the m/z error tolerance
// when a fit ends in a warning - and then both are shown, each under its own
// heading, so the reasons the badge points to are here too. A range below the
// quality bar says why on its own line, and stands out, as does one that took
// another's calibration unchanged (`segmentListItems`). Empty for a sample
// that is not stitched.
const segmentLists = computed(() => {
  const sample = batch.value ? previewSample.value : original.value
  const applied = segmentListItems(sample?.mz_calibration)
  const fitted = segmentListItems(mzFit.current)
  const same =
    applied.length === fitted.length && applied.every((range, at) => range.text === fitted[at].text)
  if (applied.length === 0 || same) {
    return fitted.length > 0 ? [{ heading: null, ranges: fitted }] : []
  }
  return [
    { heading: 'Applied:', ranges: applied },
    ...(fitted.length > 0 ? [{ heading: 'This fit:', ranges: fitted }] : [])
  ]
})
// Where the calibration the sample runs on came from, when it was transferred
// from neighbouring files rather than fitted on the file: the dialog's fit
// then has no calibrants to work with, and this says what the badge says.
const appliedTransfer = computed(() => {
  const sample = batch.value ? previewSample.value : original.value
  return transferText(sample?.mz_calibration)
})
// Whether the deployment keeps a below-bar fit out of matching ("enforce"),
// which is the only case saving one needs an explicit acceptance.
const gateEnforced = computed(() => mzFit.current?.quality_gate === 'enforce')
const needsAcceptance = computed(
  () => !batch.value && gateEnforced.value && qualityIssues.value.length > 0
)
const qualityIssuesSummary = computed(() => {
  const consequence = !gateEnforced.value
    ? 'matching and peak assignment use it, and the sample shows a warning badge'
    : batch.value
      ? 'this sample would be calibrated but excluded from matching'
      : 'saving accepts it, and matching will use it'
  // A scan range's issues are on its line in the list below, not repeated here
  const { own, ranges } = splitQualityIssues(mzFit.current)
  const reasons = own.map((issue) => ` ${issue.message}`).join('')
  const marked =
    ranges === 0
      ? ''
      : ` ${ranges === 1 ? 'One scan range misses it' : `${ranges} scan ranges miss it`}, marked below.`
  return `Below the calibration quality bar – ${consequence}.${reasons}${marked}`
})

// The settings take room the calibrants' table needs, and are seldom changed:
// folded, they are named in one line. They stay as they were left while the
// dialog stays mounted.
const settingsOpen = ref(false)
// The fields follow the sample the fit is made for: a TOF shows fewer, and
// two read-only lines (`calibrationFields`)
const settingsSummary = computed(() =>
  calibrationSettingsText(mzFit.mzCalibrationParams, {
    sample: fitSample.value,
    defaults: mzFit.instrumentDefaults
  })
)

const confirmMessage = computed(() => {
  if (batch.value) {
    const belowBar = gateEnforced.value
      ? 'Samples whose fit misses the quality bar are calibrated but excluded from matching until accepted one by one.'
      : 'Samples whose fit misses the quality bar are calibrated, matched, and marked with a warning badge.'
    return `Applying calibration will remove matches for all associated samples in this and other batches.
    ${belowBar}
    This action cannot be undone. Are you sure you want to proceed?`
  }

  if (needsAcceptance.value) {
    return `This fit does not meet the calibration quality bar: ${qualityIssues.value
      .map((issue) => issue.message)
      .join(' ')}
    Saving accepts it anyway: matches and peak assignment will use it, and the sample keeps a warning badge.
    Applying calibration also removes existing matches for every sample on this file.
    This action cannot be undone. Are you sure you want to proceed?`
  }

  const batchCount = mzFit.affectedBatches?.length || 0
  const sampleCount = mzFit.affectedSamples?.length || 0

  if (batchCount > 0 || sampleCount > 0) {
    return `Applying calibration to this file will remove matches for ${sampleCount} associated 
    sample${sampleCount !== 1 ? 's' : ''} across ${batchCount} batch${batchCount !== 1 ? 'es' : ''}. 
    This action cannot be undone. Are you sure you want to proceed?`
  }

  return 'Applying calibration will affect other samples and remove existing matches. This action cannot be undone. Are you sure you want to proceed?'
})

// The sample the fit is made for: the one the dialog is open on, or the one
// picked in a batch
const fitSample = computed(() => (batch.value ? previewSample.value : original.value))
// The single sample the dialog is open on, by id: a reloaded row of the same
// sample is the same sample. Null for a batch.
const sampleId = computed(() => (batch.value ? null : (original.value?.sample_item_id ?? null)))

// Opening, and another sample while open, go the same way. The dialog is not
// modal, so the sample table under it stays usable: another row's badge or
// context menu, or a click on a row the dialog falls back to, changes the
// sample with the dialog open. One that turns to a batch lets the sample's fit
// go at once; the batch's fit starts once its samples load and one is picked
// (`previewSample` below).
watch([visible, sampleId], ([open]) => {
  if (open) start()
})

// Each start of a fit: the one asked for last is the only one to go on to its
// fit, so a sample changed again while defaults are fetched starts one fit
let starts = 0
// While a start seeds the defaults: their arrival is no user's edit, and the
// watcher on the settings, which runs before the snapshot below is taken,
// leaves it to this start's own fit
let seeding = false
async function start() {
  const run = ++starts
  // The dialog stays mounted, and its fit is the last sample's until the
  // refit below starts: set beside this sample's record it would read as
  // this sample's fit while the defaults are fetched, and stay if that fails
  await mzFit.unload()
  // Seed instrument-appropriate parameter defaults for the sample before
  // snapshotting, so the change does not read as a user edit (which would
  // trigger a second fit through the unsynced watcher).
  const sample = fitSample.value
  if (sample?.sample_item_id) {
    seeding = true
    try {
      await mzFit.loadInstrumentDefaults(sample)
    } finally {
      if (run === starts) seeding = false
    }
  }
  if (run !== starts) return
  // reset state
  state.previous = { ...mzFit.mzCalibrationParams }
  refit()
}

const unsynced = computed(() =>
  Object.keys(state.previous).some((key) => state.previous[key] !== mzFit.mzCalibrationParams[key])
)

// Another sample picked in a batch. A batch that turned into a sample is that
// sample's, started above.
watch(previewSample, () => {
  if (batch.value) start()
})

watch(
  () => mzFit.mzCalibrationParams,
  () => {
    if (!seeding && unsynced.value && visible.value) {
      refit()
    }
  },
  { deep: true }
)

// An Apply refused because the fit shown was made for another sample: said in
// the dialog until the next fit lands
const refused = ref(false)
watch(
  () => mzFit.status,
  (status) => {
    if (status && status !== 'pending') refused.value = false
  }
)

async function refit() {
  const sample = fitSample.value
  if (sample && visible.value) {
    await mzFit.compute(sample)
  }
  state.previous = { ...mzFit.mzCalibrationParams }
}

async function save() {
  confirm.require({
    icon: 'pi pi-exclamation-triangle',
    header: 'Confirm calibration',
    message: confirmMessage.value,
    accept: async () => {
      if (batch.value) {
        await api.http.post(
          `/calibration/mz_calibrate/batch/${original.value.sample_batch_id}`,
          mzFit.mzCalibrationParams,
          {
            use: 'process',
            type: 'recalibrate_batch'
          }
        )
      } else {
        // A fit made for another sample is not sent: the dialog stays open on
        // this sample, says why, and fits it if no fit of it is under way (a
        // fit under way has let the one before go)
        const applied = await mzFit.apply(original.value, {
          acceptQualityIssues: needsAcceptance.value
        })
        if (!applied) {
          refused.value = true
          if (mzFit.current) start()
          return
        }
      }
      visible.value = false
    },
    acceptProps: {
      label: needsAcceptance.value ? 'Accept and Apply' : 'Apply Calibration',
      severity: needsAcceptance.value ? 'warn' : undefined
    },
    rejectProps: {
      label: 'Cancel',
      severity: 'secondary'
    }
  })
}

// A TOF fit lists every calibrant line it chose from, the ones it left out
// included, and its table shows them all (`calibrationPointRows`): each with
// its ion and its peak's S/N, whether the fit kept it, and what sits beside
// its peak; then the collection's lines it did not get. Any other fit's
// table shows the lines it kept, the rows it sent, the last its summary.
const calibration = computed(() => {
  const points = calibrationPointRows(mzFit.current, mzFit.stats)
  const stats = mzFit.stats ?? []
  return {
    key: 0,
    rows:
      points ??
      stats.map((row, index) => ({
        ...row,
        type: index === stats.length - 1 ? 'summary' : 'stat'
      })),
    columns: calibrationColumns(points !== null)
  }
})

const calibrationColumns = (listsPoints) => [
  ...(listsPoints ? [{ field: 'ion', label: 'Ion' }] : []),
  // A stitched sample's calibrants say which scan range each was found in
  ...((mzFit.stats ?? []).some((row) => row.segment_label)
    ? [{ field: 'segment_label', label: 'Scan range [m/z]' }]
    : []),
  { field: 'mz', label: 'Isotope m/z' },
  { field: 'sample_peak_mz', label: 'Observed m/z' },
  {
    field: 'match_mz_error',
    label: 'Pre-calibration error [ppm]',
    subheading: null
  },
  { field: 'calibration_mz', label: 'Calibrated m/z' },
  {
    field: 'calibration_mz_error',
    label: 'Post-calibration error [ppm]',
    subheading: null
  },
  { field: 'mz_error_diff', label: 'Error Δ [ppm]', subheading: null },
  ...(listsPoints ? [{ field: 'snr', label: 'SNR' }] : []),
  {
    field: 'calibrant_to_tic',
    label: 'Fraction of TIC',
    subheading: null
  },
  // Readings, not flags: what sits beside the line's peak
  ...(listsPoints
    ? [
        { field: 'neighbour_fwhm', label: 'Nearest peak [FWHM]' },
        { field: 'neighbour_ratio', label: 'Nearest peak / line' },
        { field: 'c13_fwhm', label: '¹³C below [FWHM]' },
        { field: 'c13_shift', label: '¹³C below: shift [ppm]' },
        { field: 'in_fit', label: 'In fit' }
      ]
    : [])
]

const columnFormatters = computed(() => ({
  // Without the unit the header carries, and on one line (`.range-cell`):
  // wrapped, a label made each row three lines tall
  segment_label: { format: (label) => label.replace(/^m\/z /, '') },
  ion: { format: (ion) => ion },
  mz: num.mz,
  sample_peak_mz: num.mz,
  calibration_mz: num.mz,
  match_mz_error: num.mzError,
  calibration_mz_error: num.mzError,
  mz_error_diff: num.mzError,
  snr: num.signalToNoise,
  calibrant_to_tic: num.ticFraction,
  neighbour_fwhm: { format: (distance) => distance.toFixed(2) },
  neighbour_ratio: { format: (ratio) => ratio.toPrecision(2) },
  c13_fwhm: { format: (distance) => distance.toFixed(2) },
  c13_shift: { format: (shift) => shift },
  in_fit: { format: (inFit) => inFit }
}))

const formatter = new Intl.NumberFormat('en-US', {
  minimumIntegerDigits: 1,
  minimumFractionDigits: 1,
  maximumFractionDigits: 4
})
</script>

<template>
  <Dialog
    :header="title"
    v-model:visible="visible"
    :style="{ width: samples ? '1200px' : '800px' }"
  >
    <div class="dialog-content">
      <section class="settings-section">
        <div class="settings-heading">
          <h3>
            <button
              type="button"
              class="settings-toggle"
              data-testid="calibration-settings-toggle"
              :aria-expanded="settingsOpen"
              @click="settingsOpen = !settingsOpen"
            >
              <span :class="['pi', settingsOpen ? 'pi-chevron-down' : 'pi-chevron-right']" />
              Calibration Settings
            </button>
          </h3>
          <span
            v-if="!settingsOpen"
            class="settings-summary"
            data-testid="calibration-settings-summary"
            :title="settingsSummary"
          >
            {{ settingsSummary }}
          </span>
        </div>
        <PaneSettingsCalibration
          v-show="settingsOpen"
          v-model:mzCalibrationParams="mzFit.mzCalibrationParams"
          :sample="fitSample"
          :defaults="mzFit.instrumentDefaults"
        />
      </section>
      <section class="results-section">
        <div class="message-container">
          <Message
            v-if="mzFit.status === 'warning'"
            severity="warn"
            style="inline-size: 600px; overflow-wrap: anywhere; margin-bottom: 0rem"
            :closable="true"
          >
            {{ mzFit.error }}
          </Message>
        </div>
        <Message
          v-if="refused"
          severity="warn"
          style="margin-bottom: 0.3rem"
          data-testid="calibration-refused"
        >
          Not applied: the fit shown was not made for this sample. A new fit of this sample has been
          started.
        </Message>
        <Message
          v-if="appliedTransfer"
          severity="info"
          style="margin-bottom: 0.3rem"
          data-testid="calibration-transferred"
        >
          Applied: {{ appliedTransfer }} Its ionization mode has no calibrants of its own; a fit
          saved here replaces the transfer.
        </Message>
        <Message
          v-if="qualityIssues.length > 0"
          severity="warn"
          style="margin-bottom: 0.3rem"
          data-testid="calibration-quality-issues"
        >
          {{ qualityIssuesSummary }}
        </Message>
        <h3>Calibration Results</h3>
        <div class="content-wrapper" :class="{ 'batch-layout': !!samples }">
          <div v-if="samples" class="list-wrapper">
            <Listbox
              v-model:modelValue="previewSample"
              :options="samples ?? []"
              optionLabel="sample_item_name"
              dataKey="sample_item_id"
              style="height: 100%; width: 100%; border: none"
              :listStyle="{ height: '100%' }"
            />
          </div>
          <div class="table-wrapper">
            <div
              v-if="segmentLists.length > 0"
              class="segment-lists"
              data-testid="calibration-segments"
            >
              <template v-for="list in segmentLists" :key="list.heading">
                <p v-if="list.heading" class="segment-heading">{{ list.heading }}</p>
                <ul class="segment-list">
                  <li
                    v-for="range in list.ranges"
                    :key="range.key"
                    :class="{ flagged: range.flagged }"
                  >
                    {{ range.text }}
                  </li>
                </ul>
              </template>
            </div>
            <DataTable
              v-if="calibration.rows.length > 0"
              :key="calibration.key"
              :value="calibration.rows"
              sortField="mz"
              class="calibration-table"
              scrollable
              scrollHeight="flex"
            >
              <Column
                v-for="col of calibration.columns"
                :key="col.field"
                :field="col.field"
                :header="col.label"
              >
                <template #body="{ data }">
                  <span
                    :class="[
                      data.type == 'summary' ? 'summary-cell' : '',
                      data.retained === false ? 'left-out-cell' : '',
                      col.field === 'segment_label' ? 'range-cell' : '',
                      col.field === 'ion' ? 'ion-cell' : ''
                    ]"
                    v-if="data[col.field] !== null && data[col.field] !== undefined"
                    >{{
                      columnFormatters[col.field]
                        ? columnFormatters[col.field].format(data[col.field])
                        : formatter.format(data[col.field])
                    }}</span
                  >
                  <span v-else>-</span>
                </template>
              </Column>
            </DataTable>
            <div
              v-else
              class="center"
              style="
                height: 100%;
                width: 100%;
                overflow: hidden;
                display: flex;
                align-items: center;
                justify-content: center;
              "
            >
              <!-- A fit that warns before it has calibrants has no rows either:
                   it is done, and the warning above says why -->
              <ProgressSpinner v-if="mzFit.status !== 'error' && mzFit.status !== 'warning'" />
              <Message
                v-else-if="mzFit.status === 'error'"
                severity="error"
                style="inline-size: 400px; overflow-wrap: anywhere"
              >
                {{ mzFit.error ?? 'Calibration failed due to an unknown error.' }}
              </Message>
            </div>
          </div>
        </div>
      </section>
    </div>
    <menu class="dialog-actions">
      <Message v-if="!canCalibrate" severity="warn" style="margin-inline-end: auto">
        Applying a calibration rewrites the raw file, so it needs the admin role in the instrument's
        workspace. You can review the fit here but not save it.
      </Message>
      <Button label="Cancel" @click="() => (visible = false)" severity="secondary" />
      <Button
        label="Save"
        :disabled="!canCalibrate || !mzFit.current || !mzFit.stats || mzFit.status === 'error'"
        @click="save"
      />
    </menu>
  </Dialog>
</template>

<style scoped>
.dialog-content {
  display: flex;
  flex-direction: column;
  gap: 0rem;
  height: 70vh;
  overflow: hidden;
}

.settings-section {
  border-radius: 8px;
  padding: 0rem 1rem;
  flex-shrink: 0;
}

.results-section {
  border-radius: 8px;
  padding: 1rem;
  flex: 1;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.settings-section h3,
.results-section h3 {
  margin-top: 0;
  margin-bottom: 0.3rem;
  font-weight: 600;
}

.content-wrapper {
  flex: 1;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.content-wrapper.batch-layout {
  flex-direction: row;
  gap: 1rem;
}

.list-wrapper {
  width: 280px;
  flex-shrink: 0;
  border: 1px solid var(--p-content-border-color);
  border-radius: 6px;
  overflow: hidden;
}

.table-wrapper {
  flex: 1;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.calibration-table {
  flex: 1;
}

.calibration-table :deep(.summary-cell) {
  font-weight: bold;
}

.calibration-table :deep(.range-cell),
.calibration-table :deep(.ion-cell) {
  white-space: nowrap;
}

/* A line the fit left out: listed, and read as not part of the fit */
.calibration-table :deep(.left-out-cell) {
  color: var(--p-text-muted-color);
}

.settings-heading {
  display: flex;
  align-items: baseline;
  gap: 1rem;
  min-width: 0;
}

.settings-heading h3 {
  flex-shrink: 0;
}

.settings-toggle {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  white-space: nowrap;
  padding: 0;
  border: none;
  background: none;
  color: inherit;
  font: inherit;
  cursor: pointer;
}

.settings-toggle .pi {
  font-size: var(--text-sm);
}

.settings-summary {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 0.85rem;
  color: var(--p-text-muted-color);
}

.dialog-actions {
  display: flex;
  justify-content: flex-end;
  gap: 1rem;
  margin-top: 1rem;
  padding-top: 1rem;
  border-top: 1px solid var(--p-content-border-color);
  flex-shrink: 0;
}

.segment-lists {
  flex-shrink: 0;
  margin-bottom: 0.5rem;
  font-size: 0.85rem;
  color: var(--p-text-muted-color);
}

.segment-heading {
  margin: 0;
  font-weight: 600;
}

.segment-list + .segment-heading {
  margin-top: 0.3rem;
}

.segment-list {
  margin: 0;
  padding-inline-start: 1.2rem;
}

.segment-list .flagged {
  color: var(--state-warning);
}

.message-container {
  display: flex;
  justify-content: center;
  align-items: center;
  margin-bottom: 0.3rem;
}
</style>
