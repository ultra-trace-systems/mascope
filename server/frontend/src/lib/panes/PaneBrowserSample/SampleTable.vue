<script setup>
import { ref, computed, watch, onBeforeUnmount } from 'vue'

import DataTable from 'primevue/datatable'
import Column from 'primevue/column'
import IconField from 'primevue/iconfield'
import InputIcon from 'primevue/inputicon'
import InputText from 'primevue/inputtext'

import { FilterMatchMode } from '@primevue/core/api'

import { BaseTabbedPanel, BaseMatchTag } from '@/lib/base'
import BaseOverflowButton from '@/lib/base/BaseOverflowButton.vue'
import { DialogSampleOp, DialogCalibration } from '@/lib/dialogs'
import { assignmentStatus } from '@/lib/assignmentStatus'
import { calibrationStatus } from '@/lib/calibrationStatus'
import { peakAssignmentEnabled } from '@/lib/features'
import { num } from '@/lib/formatters'
import { sampleUnit, withUnit } from '@/lib/intensityUnits'
import { passMenuKey, rowMenuEvent } from '@/lib/menuEvent'
import { menuBlockedBy } from '@/lib/processActions'
import { useApp } from '@/stores'
import { escapeHtml } from '@/lib/utils'

import { metadataKeyOf, metadataLabel } from '@/lib/acquisitionMetadata'

import MetadataCell from './MetadataCell.vue'
import SampleTableCustomizer from './SampleTableCustomizer.vue'
import SampleContextMenu from './SampleContextMenu.vue'
import { reorderColumns } from './columnOrder.js'
import { ms2Marker, samplesPanelLabel } from './ms2.js'
import {
  useBatchContextMenu,
  useBatchStatus,
  useCustomizerPopover,
  useSampleContextMenu,
  useSampleScroller
} from './stores'

const app = useApp()

// What a shared column's header says of it.
const SHARED_TOOLTIP =
  'Acquisition metadata: written on the raw file, the same in every batch holding it'

// A shared column is headed by its field's label as the registry has it now:
// the stored layout keeps the label it was picked under.
const registryFields = computed(
  () => new Map((app.data.metadataField?.list ?? []).map((field) => [field.key, field]))
)
const metadataHeader = (field, label) => {
  const registered = registryFields.value.get(metadataKeyOf(field))
  return registered ? metadataLabel(registered) : label
}

// The sample's peak-assignment badge: a run of its own, served from the batch
// ledger, or nothing yet. One status read per batch, one record per row.
const assignmentBadge = (sample) =>
  assignmentStatus(app.data.batchPeakSampleStatus?.forSample(sample.sample_item_id))
const sampleTable = ref(null)
const scroller = useSampleScroller()

const customizer = useCustomizerPopover()
const contextMenu = useSampleContextMenu()
const batchContextMenu = useBatchContextMenu()

// The match and calibration badges stay in front of the configurable columns,
// so PrimeVue's drag and drop indices, which count every displayed column, run
// this many ahead of the customizer's list.
const LEADING_COLUMNS = 2

// A header drag lands in the customizer's list, which is the one column order
// there is. The table keeps a private order of its own from the drop and would
// apply it on top of ours - and keep applying it, appending any column the
// customizer adds later at the end - so it is cleared once the list has moved.
function onColumnReorder({ dragIndex, dropIndex }) {
  customizer.config.columns = reorderColumns(
    customizer.config.columns,
    dragIndex,
    dropIndex,
    LEADING_COLUMNS
  )
  if (sampleTable.value) sampleTable.value.d_columnOrder = null
}

const batch = computed(() => app.data.batch.focused)
// A row's height, px: what the virtual scroller slices by and the rows take.
const rowHeight = computed(() => app.ui.density.rowHeight(35.74))
// The open batch's samples inside the scope: a window brushed on the scope
// strip hides the samples outside it (stores/ui/scope.js).
const samples = computed(
  () =>
    app.data.sample.inScope?.filter(
      (sample) => sample.sample_batch_id == app.data.batch.focusedId
    ) ?? []
)

// A window with no sample starting inside it, on a batch that has samples.
const emptyWindow = computed(
  () =>
    Boolean(app.ui.scope.active) && samples.value.length === 0 && app.data.sample.list.length > 0
)

const filters = ref({
  global: { value: null, matchMode: FilterMatchMode.CONTAINS }
})

// Track filtered count for display
const filteredCount = ref(0)

// Update filtered count when filter event fires
const onFilter = (event) => {
  filteredCount.value = event.filteredValue?.length ?? 0
}

// Initialize/reset filtered count when samples change
watch(
  samples,
  (newSamples) => {
    filteredCount.value = newSamples.length
  },
  { immediate: true }
)

const batchStatus = computed(() => {
  if (!batch.value) return null

  const batchStatusStore = useBatchStatus()
  return {
    status: batch.value.status,
    config: batchStatusStore.config,
    // A "recalibrate" batch needs its m/z calibration re-fit (e.g. after its
    // ionization mode's calibration collection changed), so open the calibration
    // dialog for it; otherwise refresh matches.
    onRematch: () => {
      if (batch.value.status === 'recalibrate') {
        contextMenu.row = batch.value
        contextMenu.dialog.calibration = true
      } else {
        app.data.batch.rematch({ sample_batch_id: batch.value.sample_batch_id })
      }
    }
  }
})

// Watch for table ref to become available and bind to scroller
watch(
  sampleTable,
  (newTableRef) => {
    if (newTableRef) {
      scroller.bind(
        newTableRef,
        () => samples.value,
        () => customizer.config
      )
    }
  },
  { immediate: true }
)

onBeforeUnmount(() => {
  scroller.bind(
    null,
    () => [],
    () => ({ sortField: null, sortOrder: 1 })
  )
})

// Every sample the table lists, which its search narrows. The virtual scroller
// on its own selects only the rows it has drawn.
const selectAll = () => {
  // Read processedData imperatively (not reactively) to get filtered rows
  const filteredRows = sampleTable.value?.processedData ?? samples.value
  app.data.sample.selected = [...filteredRows]
}
const onKeyDown = (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key === 'a') {
    event.preventDefault()
    selectAll()
  }
}

// A row's menu, the same from a right-click, the menu key or Shift+F10 on the
// row, and the "..." at its end.
const blocked = computed(() => menuBlockedBy(batch.value))
const openRowMenu = (data, originalEvent) => contextMenu.onClick({ data, originalEvent })

// What applies to the whole table, behind the "..." in its header.
const panel = ref(null)
const paneActions = computed(() => ({
  subject: 'the sample table',
  entries: [
    {
      label: 'Select all samples',
      icon: 'pi ph ph-selection-all',
      disabled: filteredCount.value === 0,
      command: selectAll
    },
    {
      label: 'Choose columns',
      icon: 'pi ph ph-columns',
      command: ({ originalEvent }) => {
        // The popover closes on a click outside it, and this one is.
        originalEvent?.stopPropagation()
        customizer.show({ currentTarget: panel.value?.actionsButton })
      }
    },
    { separator: true },
    {
      label: 'Download batch',
      icon: 'pi pi-file-export',
      disabled: blocked.value !== null,
      disabledReason: blocked.value,
      // None while it is off: PrimeVue opens a disabled entry's submenu too,
      // and the keys run what is in it.
      items: blocked.value ? undefined : batchContextMenu.downloadEntries(batch.value)
    }
  ]
}))

// Open the calibration dialog for one sample (badge click), reusing the
// context-menu "Recalibrate" plumbing.
const openCalibration = (sample) => {
  contextMenu.row = sample
  contextMenu.dialog.calibration = true
}

// A badge with nothing to open leaves the click to the row, which selects it.
const onCalibrationClick = (event, sample) => {
  const { mz_calibration, mz_calibration_collection_stale } = sample
  if (!calibrationStatus(mz_calibration, mz_calibration_collection_stale).clickable) return
  event.stopPropagation()
  openCalibration(sample)
}
</script>

<template>
  <BaseTabbedPanel
    ref="panel"
    :actions="paneActions"
    :label="samplesPanelLabel(samples, filters.global?.value ? filteredCount : null)"
    icon="pi pi-tags"
    :error="app.data.sample.error"
    :onRetry="() => app.data.sample.load('retry')"
    :contextMenu="contextMenu"
    :loading="app.data.sample.pending"
    :status="batchStatus"
    :pt="
      app.ui.help.right(
        `
        <h1>Sample Browser: Samples</h1>

        <p>Shows all samples in the currently opened batch (${escapeHtml(app.data.batch.focused.sample_batch_name)}).</p>

        <p>Click on a sample to select it. Hold Shift or Ctrl to select multiple samples.</p>

        <p>Right-click a sample, or use the … button at the end of its row, to edit, copy, process
        or delete the selected samples, or to copy their names. The … button above the table
        selects all samples, chooses the columns and downloads the batch.</p>
      `,
        {
          doc: app.ui.help.docUrl(
            'guides/import-files/#build-your-batch-from-the-acquisition-samples'
          )
        }
      )
    "
  >
    <template #menu>
      <div class="row">
        <IconField>
          <InputIcon>
            <i class="pi pi-search" />
          </InputIcon>
          <InputText v-model="filters['global'].value" type="text" placeholder="Search samples" />
        </IconField>
        <SampleTableCustomizer />
      </div>
    </template>
    <DataTable
      ref="sampleTable"
      v-if="samples.length > 0 && batch"
      :value="samples"
      dataKey="sample_item_id"
      selectionMode="multiple"
      :metaKeySelection="true"
      v-model:selection="app.data.sample.selected"
      v-model:contextMenuSelection="contextMenu.selection"
      contextMenu
      @rowContextmenu="
        async (event) => {
          event.originalEvent.stopPropagation() // don't trigger batch context menu
          event.originalEvent.preventDefault() // don't open default context menu
          await openRowMenu(event.data, rowMenuEvent(event.originalEvent))
        }
      "
      @keydown="onKeyDown"
      @keydown.capture="passMenuKey"
      reorderableColumns
      resizableColumns
      :sortField="customizer.config.sortField"
      :sortOrder="customizer.config.sortOrder"
      v-model:filters="filters"
      @filter="onFilter"
      @sort="
        ({ sortField, sortOrder }) => {
          customizer.config.sortField = sortField
          customizer.config.sortOrder = sortOrder
        }
      "
      @column-reorder="onColumnReorder"
      size="small"
      scrollable
      scrollHeight="flex"
      :virtualScrollerOptions="{ itemSize: rowHeight }"
      :style="{ '--sample-row-h': `${rowHeight}px` }"
      :pt="{ bodyRow: ({ context }) => ({ id: samples[context.index]?.sample_item_id }) }"
    >
      <!-- Every column carries a key of its own. PrimeVue matches the dragged
           and the dropped column by `columnKey`, falling back to `field`, and
           the custom-attribute columns below share one field while these badge
           columns have none - without keys a drop maps several columns onto
           one, and the table renders duplicates. The two badges are fixed in
           front of the configurable columns; a drop in front of them lands in
           the first configurable slot (see onColumnReorder). -->
      <Column
        sortable
        sortField="match.match_score"
        columnKey="match"
        :reorderableColumn="false"
        class="match-column"
      >
        <template #header>
          <span class="pi ph ph-seal-percent" />
        </template>
        <template #body="{ data }">
          <BaseMatchTag
            :match-score="data.match?.match_score"
            :match-category="data.match?.match_category"
            :alarming="data.match?.alarming"
            :tooltip="
              data.match?.sample_peak_intensity_sum
                ? withUnit(
                    `Total peak intensity: ${num.peakIntensity.format(data.match.sample_peak_intensity_sum)}`,
                    sampleUnit(data, 'intensity')
                  )
                : 'No peak intensity data'
            "
          />
        </template>
      </Column>

      <Column columnKey="calibration" :reorderableColumn="false" class="calibration-column">
        <template #header>
          <span class="pi ph ph-scales" v-tooltip.top="'m/z calibration status'" />
        </template>
        <template #body="{ data }">
          <span
            v-if="calibrationStatus(data.mz_calibration, data.mz_calibration_collection_stale)"
            class="pi ph ph-scales"
            :class="[
              `calibration-${calibrationStatus(data.mz_calibration, data.mz_calibration_collection_stale).state}`,
              {
                'calibration-badge': calibrationStatus(
                  data.mz_calibration,
                  data.mz_calibration_collection_stale
                ).clickable
              }
            ]"
            v-tooltip="{
              value: calibrationStatus(data.mz_calibration, data.mz_calibration_collection_stale)
                .tooltip,
              showDelay: 500
            }"
            @click="(event) => onCalibrationClick(event, data)"
          />
        </template>
      </Column>

      <!-- Values are plain text, with no button among them: a click anywhere on
           them is the row's, and selects the sample. Copying a name is in the
           row's menu. -->
      <template v-for="{ field, label, kind, type } in customizer.config.columns" :key="field">
        <Column
          v-if="kind == 'standard'"
          :field="field"
          :columnKey="field"
          :header="label"
          sortable
        >
          <template #body="{ data }">
            <span class="field field-row">
              <span>{{ data[field] }}</span>
              <!-- A sample whose file holds MS2 groups is marked beside its
                   name, so it stands out with the MS2 column hidden. -->
              <span
                v-if="field === 'sample_item_name' && ms2Marker(data)"
                class="ms2-marker"
                v-tooltip="{ value: ms2Marker(data).tooltip, showDelay: 500 }"
                >MS2</span
              >
            </span>
          </template>
        </Column>
        <Column
          v-if="kind == 'custom'"
          field="sample_item_attributes"
          :columnKey="`custom:${field}`"
          :header="label"
          sortable
        >
          <template #body="{ data }">
            <span class="field field-row">
              <span>{{ data.sample_item_attributes[field] }}</span>
            </span>
          </template>
        </Column>
        <!-- A shared field of the acquisition metadata: written on the raw
             file, not on this sample, so every batch holding a sample of the
             file reads the same value, typed by the registry. Editable in
             the cell by an editor of the file's instrument workspace. -->
        <Column
          v-if="kind == 'metadata'"
          :field="field"
          :columnKey="field"
          sortable
          headerClass="metadata-column"
        >
          <template #header>
            <span class="metadata-header">
              <span
                class="pi ph ph-link-simple"
                v-tooltip.top="{ value: SHARED_TOOLTIP, showDelay: 500 }"
              />
              {{ metadataHeader(field, label) }}
            </span>
          </template>
          <template #body="{ data }">
            <MetadataCell :sample="data" :fieldKey="metadataKeyOf(field)" :type="type" />
          </template>
        </Column>
        <!-- Which samples have been assigned: solid for a run of the sample's
             own, dimmed for one served from the batch ledger, faint for nothing
             yet. A configurable column like the others - after the sample name
             by default (columnOrder.js), movable and hideable under Choose columns -
             and only where peak assignment is on. -->
        <Column
          v-if="kind == 'status' && peakAssignmentEnabled"
          :columnKey="field"
          class="assignment-column"
        >
          <template #header>
            <span
              class="pi ph ph-tag"
              v-tooltip.top="'Peak assignment status'"
              v-help.top="{
                title: 'Assignment Status',
                helpKey: 'assignment-status',
                doc: app.ui.help.docUrl('how-it-works/peak-assignment/#assignment-runs')
              }"
            />
          </template>
          <template #body="{ data }">
            <span
              :class="[
                'pi',
                assignmentBadge(data).icon,
                `assignment-${assignmentBadge(data).state}`
              ]"
              v-tooltip="{ value: assignmentBadge(data).tooltip, showDelay: 500 }"
            />
          </template>
        </Column>
      </template>

      <!-- The row's menu for whoever does not right-click, out of the way of
           the columns: it stays at the right edge, and is neither moved nor
           resized with them. -->
      <Column
        columnKey="actions"
        :reorderableColumn="false"
        frozen
        alignFrozen="right"
        class="actions-column"
      >
        <template #header><span class="visually-hidden">Actions</span></template>
        <template #body="{ data }">
          <BaseOverflowButton
            class="row-menu"
            :subject="`sample ${data.sample_item_name}`"
            :blocked="blocked"
            :tabbable="false"
            @menu="(event) => openRowMenu(data, event)"
          />
        </template>
      </Column>
    </DataTable>
    <i
      v-else
      style="padding-left: 3em; margin-top: 1rem; line-height: 2rem"
      :data-testid="emptyWindow ? 'no-samples-in-window' : undefined"
    >
      {{ emptyWindow ? 'No samples start inside the window' : 'Empty - no sample items' }}
    </i>
    <!-- modals etc. -->
    <DialogSampleOp v-model:action="contextMenu.dialog.op" :item="contextMenu.row" />
    <DialogCalibration
      v-model:visible="contextMenu.dialog.calibration"
      :context="contextMenu.row"
    />
    <SampleContextMenu />
  </BaseTabbedPanel>
</template>

<style scoped>
/* One fixed height per row, as the virtual scroller slices them: rows shorter
   than it reckons leave the end of the list blank. */
:deep(.p-datatable-tbody > tr[data-p-selectable-row]) {
  height: var(--sample-row-h);
}
</style>
