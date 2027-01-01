<script setup>
import { ref, reactive, computed, watch, onMounted, onUnmounted } from 'vue'
import { storeToRefs } from 'pinia'

import Button from 'primevue/button'
import Select from 'primevue/select'
import Tag from 'primevue/tag'
import DatePicker from 'primevue/datepicker'
import DataTable from 'primevue/datatable'
import Column from 'primevue/column'
import IconField from 'primevue/iconfield'
import InputIcon from 'primevue/inputicon'
import InputText from 'primevue/inputtext'
import FloatLabel from 'primevue/floatlabel'
import ProgressSpinner from 'primevue/progressspinner'
import { useConfirm } from 'primevue/useconfirm'

import { UppyContextProvider } from '@uppy/vue'
import '@uppy/core/css/style.min.css'
import Dashboard from '@uppy/dashboard'
import '@uppy/dashboard/css/style.min.css'
import DropTarget from '@uppy/drop-target'
import '@uppy/drop-target/css/style.min.css'

import {
  DialogSampleOp,
  DialogBatchImport,
  DialogCalibrationTrend,
  DialogChooseChemistry,
  DialogFileUpload,
  DialogIonizationOp
} from '@/lib/dialogs'
import BaseContextMenu from '@/lib/base/BaseContextMenu.vue'
import { InstrumentSelector } from '@/lib/toolbars'

import { api } from '@/api'
import { ALL_TIME, TIME_MODES, describeTimeMode, widerTimeMode } from '@/lib/acquisitionTime'
import { browserTimezone } from '@/lib/browserTimezone'
import { docUrl } from '@/stores/ui/help'
import {
  PROCESSING_STATUS_FILTERS,
  canChooseChemistry,
  processingStatus
} from '@/lib/processingStatus'
import { peakAssignmentEnabled } from '@/lib/features'
import { rawFileBlockedReason } from '@/lib/permissions'
import { useApp } from '@/stores'

const app = useApp()
const uppy = app.uppy.get()
const confirm = useConfirm()

// What the upload dialog says of the acquisition times: which zone they are
// read in. The browser is wherever the person uploading sits, not always at
// the instrument, so the zone it will report is shown rather than assumed.
const timezoneNote = () => {
  const zone = browserTimezone()
  return zone
    ? `Acquisition times are read in ${zone}, this browser's timezone.`
    : "This browser names no geographic timezone, so acquisition times are read in the server's."
}

onMounted(() => {
  uppy
    .use(DropTarget, { target: '#uppy-drop-target' })
    .on('file-added', () => {
      const dashboard = uppy.getPlugin('Dashboard')
      if (dashboard) {
        dashboard.openModal()
      }
    })
    .use(Dashboard, {
      trigger: '#uppy-upload-trigger',
      inline: false,
      theme: app.ui.darkmode.active ? 'dark' : 'light',
      closeModalOnClickOutside: true,
      closeAfterFinish: true,
      proudlyDisplayPoweredByUppy: false,
      note: `Supported file types: .h5 (TOF), .raw (Orbi). ${timezoneNote()}`
    })
})

onUnmounted(() => {
  uppy.removePlugin(uppy.getPlugin('Dashboard'))
  uppy.removePlugin(uppy.getPlugin('DropTarget'))
})

const props = defineProps({
  active: {
    type: Boolean
  }
})

// Tell the store when its list is on screen: it holds an event room per
// instrument shown, which is worth nothing to a tab parked elsewhere, and
// reloads when it comes back.
watch(
  () => props.active,
  (on) => app.data.acquisition.setWatching(on),
  { immediate: true }
)
onUnmounted(() => app.data.acquisition.setWatching(false))

const dialog = reactive({
  sample: null,
  batchImport: false,
  mechanism: null,
  chemistry: false,
  trend: false
})

// The calibration trend is a TOF instrument's: its records list the lines
// each fit was made on. Offered for the instrument focused, if it is one.
const trendInstrument = computed(() => {
  const name = app.data.instrument.focused?.instrument
  return name && app.data.instrument.typeOf(name) === 'tof' ? name : null
})
// The polarity it opens on: the one the list is filtered to, else that of the
// instrument's latest file listed, else negative.
const trendPolarity = computed(() => {
  if (['+', '-'].includes(app.data.acquisition.polarity)) return app.data.acquisition.polarity
  const latest = (app.data.acquisition.list ?? []).find(
    (row) => row.instrument === trendInstrument.value && ['+', '-'].includes(row.polarity)
  )
  return latest?.polarity ?? '-'
})

// The selected files as the list has them now: a status update replaces a
// row in the list, not the copy the selection holds.
const liveSelection = () =>
  app.data.acquisition.selected.map(
    (chosen) =>
      app.data.acquisition.list.find((row) => row.sample_file_id === chosen.sample_file_id) ??
      chosen
  )

// What the dialog asks about: the rows as the list has them now, not the
// copies taken when they were selected. A status can change while the dialog
// is open, and it stands open across the ionization settings.
const chemistryFiles = computed(() => liveSelection())

// --- Choose chemistry -> ionization settings -> Choose chemistry.
// Files whose chemistry has to be chosen by hand are often the ones no
// configured mode describes, so the dialog offers the ionization settings.
// The two are modal, so Choose chemistry gives way and is brought back with
// the same files still selected, and the mode just added among its options.
const resumeChemistry = ref(false)
// Whether the open now on screen is the return from the settings. The dialog
// is told rather than left to remember: a visit does not always end in coming
// back, and a flag it raised for itself would then still be up at the next
// open, for whatever files were selected by then.
const chemistryResumed = ref(false)
const configureChemistry = () => {
  resumeChemistry.value = true
  dialog.chemistry = false
  dialog.mechanism = true
}
watch(
  () => dialog.mechanism,
  (open) => {
    if (open || !resumeChemistry.value) return
    resumeChemistry.value = false
    // The files can be deleted, taken over, or given a chemistry by someone
    // else while the settings are open - the same question the context menu
    // asks before offering the dialog at all.
    if (!canChooseChemistry(liveSelection())) return
    chemistryResumed.value = true
    dialog.chemistry = true
  }
)
// The flag lives only as long as the dialog it was raised for, however that
// dialog ends: processed, cancelled, or sent to the settings again.
watch(
  () => dialog.chemistry,
  (open) => {
    if (!open) chemistryResumed.value = false
  }
)

const contextMenuRef = ref(null)

// What Re-process asks before it deletes the files' samples and makes them
// again. With peak assignment on it also names what goes with those samples:
// what was decided on them by hand, and a batch peak only they had, with its
// pin and verdict (#3777). The dialog collapses whitespace, so the text reads
// as one paragraph either way.
const REPROCESS_MESSAGE = `Are you sure you want to re-process the selected files?
          This deletes the files' samples and creates them again, using the ionization
          modes as they are defined now. A file that someone has made a sample from in
          a batch of their own is not re-processed.
          `
const REPROCESS_ASSIGNMENT_LOSS =
  "Assignments made by hand and verdicts on these files' samples are deleted with them. " +
  'A batch peak that only these files had is removed, with any pin or verdict on it.'

const reprocessMessage = () =>
  peakAssignmentEnabled ? `${REPROCESS_MESSAGE}${REPROCESS_ASSIGNMENT_LOSS}` : REPROCESS_MESSAGE

// The list also holds files the user reaches only through a sample, which are
// theirs to read and not to change. The server refuses the whole selection
// over one such file, so the reason covers every file selected.
const changeBlockedReason = computed(() =>
  rawFileBlockedReason(
    app.data.workspace.list,
    app.auth.user,
    app.data.acquisition.selected.map(({ instrument }) => instrument)
  )
)

const contextMenuItems = computed(() => [
  {
    label: 'Choose chemistry',
    icon: 'pi ph ph-flask',
    visible: () => canChooseChemistry(liveSelection()),
    command: () => {
      dialog.chemistry = true
    }
  },
  {
    label: 'Download',
    icon: 'pi pi-download',
    command: () => {
      api.http.post(
        `/file/download`,
        {
          sample_file_ids: app.data.acquisition.selected.map(({ sample_file_id }) => sample_file_id)
        },
        {
          use: 'process',
          type: 'download_sample_files'
        }
      )
    }
  },
  {
    label: 'Delete',
    icon: 'pi pi-trash',
    disabled: changeBlockedReason.value !== null,
    disabledReason: changeBlockedReason.value,
    command: () => {
      // PrimeVue's Enter key runs a disabled entry the pointer is on.
      if (changeBlockedReason.value) return
      const sample_file_ids = app.data.acquisition.selected.map(
        ({ sample_file_id }) => sample_file_id
      )
      if (sample_file_ids.length > 0) {
        confirm.require({
          message: `Are you sure you want to delete the selected sample files?
            This action cannot be undone.`,
          header: 'Delete Sample Files',
          icon: 'pi pi-exclamation-triangle',
          rejectProps: {
            label: 'Cancel',
            severity: 'secondary',
            outlined: true
          },
          acceptProps: {
            label: 'Delete',
            severity: 'danger'
          },
          accept: () => {
            api.http.post(
              `/sample/files/delete`,
              { sample_file_ids },
              {
                use: 'delete',
                type: 'delete_sample_files'
              }
            )
          }
        })
      }
    }
  },
  {
    label: 'Re-process',
    icon: 'pi pi-refresh',
    disabled: changeBlockedReason.value !== null,
    disabledReason: changeBlockedReason.value,
    command: () => {
      // PrimeVue's Enter key runs a disabled entry the pointer is on.
      if (changeBlockedReason.value) return
      const sample_file_ids = app.data.acquisition.selected.map(
        ({ sample_file_id }) => sample_file_id
      )
      confirm.require({
        message: reprocessMessage(),
        header: 'Re-process Sample Files',
        icon: 'pi pi-question-circle',
        rejectProps: {
          label: 'Cancel',
          severity: 'secondary',
          outlined: true
        },
        acceptProps: {
          label: 'Re-process',
          severity: 'info'
        },
        accept: () => {
          api.http.post(
            `/sample/files/reprocess`,
            { sample_file_ids },
            {
              use: 'process',
              type: 'reprocess_sample_files'
            }
          )
        }
      })
    }
  }
])
const contextMenuRow = ref(null)

// Kept in the store, so opening files from elsewhere can clear them.
const { search, polarity: polarityDropdown } = storeToRefs(app.data.acquisition)

// The filename search is the server's, so the page holds only matches. The
// polarity filter narrows the page on screen alone.
const acquisitions = computed(
  () =>
    app.data.acquisition.list?.filter(
      ({ polarity }) =>
        polarityDropdown.value === '' ||
        polarityDropdown.value === '+-' ||
        polarity === polarityDropdown.value ||
        polarity === '+-'
    ) ?? []
)

// The polarity filter narrows only the visible page - while it is on, a hint
// says how much of the page it shows, so that an empty page is not mistaken
// for "no matches anywhere".
const filterActive = computed(() => !['', '+-'].includes(polarityDropdown.value))
const filteredCount = computed(() => acquisitions.value.length)
const pageCount = computed(() => app.data.acquisition.list?.length ?? 0)

// --- an empty list says what emptied it and offers the way out. The polarity
// filter narrows only the page on screen, so when it is what emptied it the
// table stays up, paginator included, with the message in its body: the match
// may be on another page. The time range, the status filter and the filename
// search narrow the query itself, so an empty answer is explained under the
// table, with the range named and the next one up, or all time, a click away.
// Before the first answer, or after a failed one, there is nothing to explain
// yet.
const timeMode = computed(() => app.data.acquisition.time.mode)
const widerMode = computed(() => widerTimeMode(timeMode.value))
// All time is offered on its own unless it is the next range up anyway, or
// the range in force.
const allTimeOffered = computed(() => timeMode.value !== ALL_TIME && widerMode.value !== ALL_TIME)
const statusFiltered = computed(() => Boolean(app.data.acquisition.processingStatus))
// The search the answer is for, not the text still being typed.
const searched = computed(() => app.data.acquisition.searchQuery)
const emptyMessage = computed(() => {
  const range = describeTimeMode(timeMode.value)
  if (searched.value) {
    const what = statusFiltered.value
      ? `No raw files with the chosen status match "${searched.value}"`
      : `No raw files match "${searched.value}"`
    return range ? `${what} ${range}` : what
  }
  if (statusFiltered.value) {
    return range
      ? `No raw files with the chosen status ${range}`
      : 'No raw files with the chosen status'
  }
  if (range) return `No raw files ${range}`
  return app.data.instrument.focused ? 'No raw files from this instrument' : 'No raw files yet'
})
// With all time in force and no status filter, nothing narrows the query: the
// server has no files, or none from the chosen instrument. Then the way out is
// getting files in, so the import guide is a click away.
const IMPORT_GUIDE_URL = docUrl('guides/import-files/#get-the-raw-files-in')
const importGuideOffered = computed(
  () => timeMode.value === ALL_TIME && !statusFiltered.value && !searched.value
)
// Only what narrowed the list, unlike the toolbar's clear, which also puts the
// time range back: a range the user just widened to is kept.
const clearNarrowingFilters = () => {
  app.data.acquisition.clearSearch()
  polarityDropdown.value = ''
  app.data.acquisition.processingStatus = null
}

// Force DataTable remount on page/page-size change so PrimeVue's internal
// selection anchor resets. Without this the anchor from a previous page
// can carry over and produce range-select artifacts.
const tableKey = computed(() => `${app.data.acquisition.first}-${app.data.acquisition.rows}`)

const clearFilters = () => app.data.acquisition.resetFilters()

// Check if files with both "+" and "-" polarities are selected
const hasBothPolarities = computed(() => {
  const polarities = app.data.acquisition.selected.filter(Boolean).map((s) => s.polarity)
  return polarities.includes('+') && polarities.includes('-')
})

// We consider "+-" as a mixed polarity type
const onlyMixedPolaritySelected = computed(() => {
  const selected = app.data.acquisition.selected.filter(Boolean)
  const allMixed = selected.every(({ polarity }) => polarity === '+-')
  const moreThanOneSelected = selected.length > 1
  const polarityNotSpecified = ['', '+-'].includes(polarityDropdown.value)
  return allMixed && moreThanOneSelected && polarityNotSpecified
})

// Watch for polarity changes and clear selected acquisitions
watch(polarityDropdown, () => {
  app.data.acquisition.selected = [] // Clear selected acquisitions
})

const derivedPolarity = computed(() => {
  if (['+', '-'].includes(polarityDropdown.value)) {
    return polarityDropdown.value
  }
  const selected = app.data.acquisition.selected.filter(Boolean)
  const positive = selected.every(({ polarity }) => ['+', '+-'].includes(polarity))
  const negative = selected.every(({ polarity }) => ['-', '+-'].includes(polarity))
  if (positive) return '+'
  if (negative) return '-'
  return null
})

// --- "Process selected" button tooltip and disabled state.
const processBlockedReason = computed(() => {
  if (!app.data.batch.focused) return 'Select a batch to process the files.'
  if (app.data.acquisition.selected?.length === 0) {
    return 'Select acquisitions to process.'
  }
  if (hasBothPolarities.value) {
    return 'Cannot process files with both "+" and "-" polarities selected.'
  }
  if (onlyMixedPolaritySelected.value) {
    return 'Only mixed polarity files selected. Choose a polarity from the dropdown.'
  }
  return null
})
const processDisabled = computed(() => processBlockedReason.value !== null)

// --- paginator configuration
// Plain string template - the object-based responsive form has long-standing
// PrimeVue bugs that crash the Paginator on update (issues #5604, #6595).
const rowsPerPageOptions = [10, 50, 100, 200, 500]
const paginatorTemplate =
  'FirstPageLink PrevPageLink PageLinks NextPageLink LastPageLink RowsPerPageDropdown CurrentPageReport'
const currentPageReportTemplate =
  '{first}-{last} of {totalRecords} · page {currentPage}/{totalPages}'
</script>

<template>
  <div class="pane-wrapper">
    <menu class="acquisition-menu">
      <div class="row">
        <Button
          v-tooltip.top="'Edit ionizations'"
          label="Edit ionizations"
          class="hiddenlabel"
          icon="pi pi-sliders-h"
          text
          size="small"
          @click="
            () => {
              dialog.mechanism = true
            }
          "
        />
        <InstrumentSelector />
        <span
          v-tooltip.top="
            trendInstrument
              ? 'Calibration trend'
              : 'Select a TOF instrument to see its calibration trend'
          "
        >
          <Button
            label="Calibration trend"
            class="hiddenlabel"
            icon="pi pi-chart-line"
            text
            size="small"
            :disabled="!trendInstrument"
            @click="dialog.trend = true"
          />
        </span>
      </div>
      <Select
        inputId="time"
        :modelValue="app.data.acquisition.time.mode"
        @update:modelValue="app.data.acquisition.setTimeMode"
        :options="TIME_MODES"
        style="flex-direction: row-reverse"
        placeholder="Recent"
      />
      <FloatLabel class="datepicker-label">
        <label>Min. Datetime</label>
        <DatePicker
          v-model="app.data.acquisition.time.range.min"
          inputId="min-datetime"
          dateFormat="yy/mm/dd"
          showTime
          showIcon
          :class="'full ' + (app.data.acquisition.time.mode == 'range' ? '' : 'inactive')"
        />
      </FloatLabel>
      <FloatLabel class="datepicker-label">
        <label>Max. Datetime</label>
        <DatePicker
          v-model="app.data.acquisition.time.range.max"
          inputId="max-datetime"
          dateFormat="yy/mm/dd"
          showTime
          showIcon
          :class="'full ' + (app.data.acquisition.time.mode == 'range' ? '' : 'inactive')"
        />
      </FloatLabel>
      <Select
        inputId="polarity"
        v-model="polarityDropdown"
        :options="['+-', '+', '-']"
        style="max-width: 100px"
        placeholder="Polarity"
      />
      <Select
        inputId="processing-status"
        v-model="app.data.acquisition.processingStatus"
        :options="PROCESSING_STATUS_FILTERS"
        optionLabel="label"
        optionValue="value"
        style="max-width: 160px"
        placeholder="Status"
        aria-label="Processing status"
      />
      <div class="search-cell">
        <FloatLabel style="width: 100%">
          <IconField class="full">
            <InputIcon>
              <i class="pi pi-search" />
            </InputIcon>
            <InputText v-model="search" placeholder="Search filenames" style="width: 100%" />
          </IconField>
        </FloatLabel>
        <small :class="['filter-hint', { hidden: !filterActive }]">
          {{ filteredCount }} of {{ pageCount }} shown (filtered)
        </small>
      </div>
      <Button
        icon="pi pi-filter-slash"
        @click="clearFilters"
        text
        severity="secondary"
        v-tooltip.left="'Clear filters and selection'"
      />
    </menu>
    <div class="pane-content">
      <UppyContextProvider :uppy="uppy">
        <div id="uppy-drop-target" class="uppy-container">
          <div class="table-container">
            <DataTable
              :key="tableKey"
              v-show="pageCount > 0"
              :selection="app.data.acquisition.selected"
              @update:selection="
                (sel) => (app.data.acquisition.selected = (sel ?? []).filter(Boolean))
              "
              v-model:contextMenuSelection="contextMenuRow"
              :value="acquisitions"
              scrollable
              scrollHeight="flex"
              :sortField="app.data.acquisition.sortField"
              :sortOrder="app.data.acquisition.sortOrder"
              @sort="app.data.acquisition.setSort"
              size="small"
              selectionMode="multiple"
              dataKey="filename"
              :metaKeySelection="true"
              :virtualScrollerOptions="{ itemSize: app.ui.density.rowHeight(28) }"
              tableStyle="table-layout: fixed; width: 100%"
              lazy
              paginator
              :first="app.data.acquisition.first"
              :rows="app.data.acquisition.rows"
              :totalRecords="app.data.acquisition.total"
              :rowsPerPageOptions="rowsPerPageOptions"
              :paginatorTemplate="paginatorTemplate"
              :currentPageReportTemplate="currentPageReportTemplate"
              @page="app.data.acquisition.setPage"
              @rowContextmenu="
                (event) => {
                  contextMenuRow = event.data
                  event.originalEvent.preventDefault()
                  if (
                    !app.data.acquisition.selected.some(
                      ({ sample_file_id }) => sample_file_id === contextMenuRow.sample_file_id
                    )
                  ) {
                    app.data.acquisition.selected = [contextMenuRow]
                  }
                  contextMenuRef?.show(event.originalEvent)
                }
              "
            >
              <Column
                header="Instrument"
                field="instrument"
                sortable
                style="width: 160px"
                bodyClass="ellipsis-cell"
              >
                <template #body="{ data }">
                  <span :title="data.instrument">{{ data.instrument }}</span>
                </template>
              </Column>
              <Column
                header="Filename"
                field="filename"
                sortable
                style="width: 60%"
                bodyClass="ellipsis-cell"
              >
                <template #body="{ data }">
                  <span :title="data.filename">{{ data.filename }}</span>
                </template>
              </Column>
              <Column
                header="Status"
                field="processing_status"
                sortable
                style="width: 170px"
                bodyClass="ellipsis-cell"
              >
                <template #body="{ data }">
                  <Tag
                    v-if="processingStatus(data)"
                    v-tooltip.top="{ value: processingStatus(data).tooltip, showDelay: 300 }"
                    :value="processingStatus(data).label"
                    :severity="processingStatus(data).severity"
                    :icon="`pi ${processingStatus(data).icon}`"
                    :class="['processing-status', processingStatus(data).state]"
                  />
                </template>
              </Column>
              <Column header="Polarity" field="polarity" sortable style="width: 90px" />
              <Column header="Datetime" field="datetime" sortable style="width: 180px" />
              <template #paginatorstart>
                <strong v-if="app.data.acquisition.multiselected" style="font-style: italic">
                  {{ app.data.acquisition.selected.length }} files selected
                </strong>
              </template>
              <!-- The polarity filter emptied the page on screen; the
                   paginator above stays, since the match may be on another
                   page. -->
              <template #empty>
                <div class="center" style="padding: 1rem">
                  <div class="col" style="gap: 0.75rem">
                    <i class="info-line">
                      <span class="pi pi-filter" /><span
                        >No raw files on this page have the chosen polarity</span
                      >
                    </i>
                    <Button
                      v-if="filterActive"
                      label="Clear filters"
                      icon="pi pi-filter-slash"
                      size="small"
                      text
                      severity="secondary"
                      @click="clearNarrowingFilters"
                    />
                  </div>
                </div>
              </template>
            </DataTable>
            <div v-if="!pageCount" class="center empty-list" style="min-height: 150px">
              <!-- A retry in flight shows the spinner, not the failure it is
                   retrying. -->
              <div
                v-if="app.data.acquisition.loadError && !app.data.acquisition.pending"
                class="col"
                style="gap: 0.75rem"
              >
                <i class="info-line">
                  <span class="pi pi-exclamation-triangle" /><span
                    >Could not load the raw files</span
                  >
                </i>
                <Button
                  label="Retry"
                  icon="pi pi-refresh"
                  size="small"
                  outlined
                  severity="secondary"
                  @click="app.data.acquisition.load()"
                />
              </div>
              <ProgressSpinner
                v-else-if="app.data.acquisition.pending || !app.data.acquisition.loaded"
                style="width: 2rem; height: 2rem"
                strokeWidth="6"
                aria-label="Loading raw files"
              />
              <div v-else class="col" style="gap: 0.75rem">
                <i class="info-line">
                  <span class="pi pi-inbox" /><span>{{ emptyMessage }}</span>
                </i>
                <menu class="empty-actions">
                  <Button
                    v-if="widerMode"
                    :label="`Show ${widerMode.toLowerCase()}`"
                    icon="pi pi-calendar-plus"
                    size="small"
                    outlined
                    severity="secondary"
                    @click="app.data.acquisition.setTimeMode(widerMode)"
                  />
                  <Button
                    v-if="allTimeOffered"
                    label="Show all time"
                    icon="pi pi-calendar"
                    size="small"
                    text
                    severity="secondary"
                    @click="app.data.acquisition.setTimeMode(ALL_TIME)"
                  />
                  <Button
                    v-if="statusFiltered || searched"
                    label="Clear filters"
                    icon="pi pi-filter-slash"
                    size="small"
                    text
                    severity="secondary"
                    @click="clearNarrowingFilters"
                  />
                  <Button
                    v-if="importGuideOffered"
                    as="a"
                    :href="IMPORT_GUIDE_URL"
                    target="_blank"
                    rel="noopener noreferrer"
                    label="How to import raw files"
                    icon="pi pi-external-link"
                    size="small"
                    text
                    severity="secondary"
                  />
                </menu>
              </div>
            </div>
          </div>
          <div class="bottom-section">
            <i v-if="app.uppy.blockedReason" class="info-line">
              <span class="pi pi-lock" /><span>{{ app.uppy.blockedReason }}</span>
            </i>
            <i v-else class="info-line">
              <span class="pi pi-file-arrow-up" /><span>Drag sample files here to upload them</span>
            </i>
            <menu class="bottom-menu">
              <Button
                id="uppy-upload-trigger"
                label="Upload"
                icon="pi pi-file-arrow-up"
                :disabled="!!app.uppy.blockedReason"
              />
              <Button
                v-tooltip.top="processBlockedReason"
                label="Process selected"
                icon="pi pi-file-plus"
                :disabled="processDisabled"
                @click="
                  () => {
                    if (app.data.acquisition.focused) {
                      dialog.sample = 'create'
                    } else if (app.data.acquisition.multiselected) {
                      dialog.batchImport = true
                    }
                  }
                "
              />
            </menu>
          </div>
        </div>
      </UppyContextProvider>

      <DialogSampleOp
        v-model:action="dialog.sample"
        :item="app.data.acquisition.focused"
        @submit="app.data.acquisition.unfocus()"
      />
      <DialogBatchImport
        v-model:visible="dialog.batchImport"
        :files="app.data.acquisition.selected"
        :polarity="derivedPolarity"
        @submit="app.data.acquisition.unfocus()"
      />
      <DialogFileUpload :files="app.uppy.invalidFiles" @upload="app.uppy.addFromDialog($event)" />
      <DialogIonizationOp v-model:visible="dialog.mechanism" />
      <DialogCalibrationTrend
        v-model:visible="dialog.trend"
        :instrument="trendInstrument"
        :polarity="trendPolarity"
      />
      <DialogChooseChemistry
        v-model:visible="dialog.chemistry"
        :files="chemistryFiles"
        :resume="chemistryResumed"
        @configure="configureChemistry"
        @submit="app.data.acquisition.unfocus()"
      />
      <BaseContextMenu :model="contextMenuItems" ref="contextMenuRef" />
    </div>
  </div>
</template>

<style scoped>
.pane-content {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.search-cell {
  position: relative;
  flex-grow: 1;
  max-width: 250px;
  margin-bottom: 1.2em;
}

.filter-hint {
  position: absolute;
  top: 100%;
  right: 0;
  margin-top: 0.15rem;
  font-size: 11px;
  font-style: italic;
  opacity: 0.6;
  line-height: 1.2;
  white-space: nowrap;
}
.filter-hint.hidden {
  visibility: hidden;
}

.uppy-container {
  display: flex;
  flex-direction: column;
  height: 100%;
}

.table-container {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

.table-container :deep(.p-datatable) {
  height: 100%;
  display: flex;
  flex-direction: column;
  user-select: none;
}

.table-container :deep(.p-datatable-table-container) {
  flex: 1;
  min-height: 0;
}

.table-container :deep(.ellipsis-cell) {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 0;
}

/* --- Paginator: drop border + background, pin controls to true center
   regardless of paginatorstart/paginatorend slot widths. */
.table-container :deep(.p-paginator) {
  position: relative;
  border: none;
  background: transparent;
  padding: 0.5rem 0;
  justify-content: center;
}

/* The paginator-start / -end wrappers sit absolute on the sides so they
   don't shift the centered controls when their content width changes. */
.table-container :deep(.p-paginator-content-start) {
  position: absolute;
  left: 0.5rem;
}
.table-container :deep(.p-paginator-content-end) {
  position: absolute;
  right: 0.5rem;
}

.bottom-section {
  flex-shrink: 0;
  padding-top: 0.5rem;
}

.acquisition-menu {
  gap: 0.5rem;
  align-items: baseline;
  height: fit-content;
  width: 100%;
  max-width: 100%;
  margin-bottom: 1rem;
  flex-wrap: wrap;
}

.datepicker-label {
  flex: 0 0 auto;
  width: 160px;
}

.datepicker-label :deep(.p-datepicker-input) {
  width: 100%;
}

.bottom-menu {
  gap: 1rem;
  align-items: baseline;
  height: fit-content;
  width: 100%;
  margin-bottom: 1rem;
  justify-content: flex-end;
}

menu {
  display: flex;
  flex-flow: row wrap;
  gap: 0.5rem;
  justify-content: left;
  align-items: center;
  padding: 0;
  margin: 0;
}

menu > :deep(*) {
  margin-bottom: 0;
}

menu :deep(*) {
  font-size: 12px;
}

menu :deep(.full) {
  width: 100%;
}

.inactive {
  opacity: 0.5;
}

.processing-status {
  font-size: 11px;
  white-space: nowrap;
}

.info-line {
  width: 100%;
  display: flex;
  flex-flow: row;
  justify-content: center;
  align-items: center;
  opacity: 0.5;
  gap: 0.5rem;
  margin: 0.5rem;
}

.empty-actions {
  justify-content: center;
}
</style>
