<script setup>
// The sidebar's *Find samples* destination: the finder
// (docs/dev/sample_filters_and_metadata.md, section 4.2). On the left each
// clause of the filter as a list of its values with their counts; on the right
// the filter as chips, the matching samples over time to brush a range on,
// their count, the samples themselves, and the two actions that make or fill a
// batch from the filter. The filter is the finder store's, and the location
// carries it, so a reload and a shared link come back to it.
//
// The breadcrumb names the page, so the pane starts under no heading.
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'

import Button from 'primevue/button'
import Column from 'primevue/column'
import DataTable from 'primevue/datatable'
import DatePicker from 'primevue/datepicker'
import Message from 'primevue/message'
import ProgressSpinner from 'primevue/progressspinner'

import { BaseCopyableField, BaseEmptyState, BaseLoadError } from '@/lib/base'
import { DialogBatchAddFiltered, DialogBatchFromFilter } from '@/lib/dialogs'
import {
  CLAUSE_LABELS,
  FACET_COLUMN,
  FilterChips,
  dayRange,
  filterNames,
  mergeFacet,
  monthBars,
  rangeEnds,
  sampleCount
} from '@/lib/finder'
import { useLocation } from '@/lib/location'
import { canEditWorkspace } from '@/lib/permissions'
import CoverageStrip from '@/lib/scope/CoverageStrip.vue'
import { barsExtent, makeWindow, wallTime } from '@/lib/scope/window'
import { destinationOf } from '@/lib/sidebar/destinations'
import { useApp } from '@/stores'

import { useClipboard } from '../PaneBrowserSample/stores/clipboard.js'
import SampleCountCell from '../SampleCountCell.vue'
import ActionButton from './ActionButton.vue'
import FacetGroup from './FacetGroup.vue'

const app = useApp()
const clipboard = useClipboard()
const vHelp = app.ui.help.directive()
const { label } = destinationOf('find-samples')

const finder = computed(() => app.data.finder)

onMounted(() => app.data.finder.setWatching(true))
onBeforeUnmount(() => app.data.finder.setWatching(false))

// A batch filled from a filter: the files it copied from have a sample more.
app.ui.notification.on('append_from_recipe', ({ status }) => {
  if (status === 'success') app.data.finder.load({ background: true })
})

// --- the facet column
const names = computed(() =>
  filterNames({
    instruments: app.data.instrument.list,
    modes: app.data.ionization.mode.list,
    facets: finder.value.facets
  })
)
const facetGroups = computed(() =>
  FACET_COLUMN.map((clause) => ({
    clause,
    title: CLAUSE_LABELS[clause],
    rows: mergeFacet(finder.value.filter, clause, finder.value.facets?.[clause])
  })).filter((group) => group.rows.length)
)

// --- the time: the strip's bars and the range in force on them, and the two
// dates beside the facets, which reach a range the pointer does not.
const bars = computed(() => monthBars(finder.value.facets?.datetime_utc))
const ends = computed(() => rangeEnds(finder.value.filter))
const range = computed(() => {
  const extent = barsExtent(bars.value)
  const { from, to } = ends.value
  if (!extent || (from == null && to == null)) return null
  return makeWindow(from ?? Math.min(extent.start, to), to ?? Math.max(extent.end, from))
})
const onBrush = ({ t0, t1 }) => app.data.finder.setRange(dayRange(Date.parse(t0), Date.parse(t1)))

// The picker works in this browser's days and the filter in UTC ones: a day
// goes over by its date. `to` is the day after the last one it holds.
const DAY = 24 * 60 * 60 * 1000
const pickerDay = (ms) => {
  if (ms == null) return null
  const d = new Date(ms)
  return new Date(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate())
}
const utcDay = (date) => Date.UTC(date.getFullYear(), date.getMonth(), date.getDate())
const isDay = (value) => value instanceof Date && !Number.isNaN(value.getTime())
const firstDay = computed(() => pickerDay(ends.value.from))
const lastDay = computed(() => pickerDay(ends.value.to == null ? null : ends.value.to - 1))
// PrimeVue's picker reads a date out of a half-typed one (`2025-08-2`) and
// writes it back over the typing, so that no day from 10 on could be typed. It
// hears of a date once it is whole, and of a box that was emptied; one left
// half typed goes back to the date in force.
const WHOLE_DAY = /^(\d{4}-\d{2}-\d{2})?$/
function holdHalfTyped(event) {
  if (!WHOLE_DAY.test(event.target.value)) event.stopPropagation()
}
// An end moved past the other takes it along, to one day: `dayRange` does it
// for the last day.
function setFirstDay(value) {
  if (value != null && !isDay(value)) return
  app.data.finder.setRange(dayRange(value && utcDay(value), ends.value.to))
}
function setLastDay(value) {
  if (value != null && !isDay(value)) return
  const to = value && utcDay(value) + DAY
  const { from } = ends.value
  app.data.finder.setRange(dayRange(from != null && to != null && from >= to ? to - DAY : from, to))
}

// --- the table
const rowsPerPageOptions = [50, 100, 200, 500]
const startOf = (sample) => wallTime(Date.parse(sample.datetime_utc))
const mz = (value) => Number(value.toFixed(1))
const mzRange = (sample) =>
  sample.mz_min == null || sample.mz_max == null
    ? null
    : `${mz(sample.mz_min)} to ${mz(sample.mz_max)}`
const methodName = (sample) => sample.method_file?.split(/[\\/]/).at(-1) ?? null

// The ticked samples go the way a selection copied in a batch goes: onto the
// clipboard, to paste into any batch from its menu.
async function copySelected() {
  const samples = finder.value.selected
  await clipboard.copy([...samples])
  app.ui.notification.push({
    type: 'copy_found_samples',
    status: 'info',
    message: `${sampleCount(samples.length)} copied. Right-click a batch to paste them into it.`
  })
}

// --- the two actions, and why one is off
const dialog = reactive({ create: false, add: false })

const nothingFound = computed(() => {
  if (finder.value.loadError) return 'The samples could not be counted'
  if (finder.value.pending) return 'Counting the samples'
  return finder.value.total ? null : 'The filter finds no samples'
})
const createReason = computed(() => {
  if (nothingFound.value) return nothingFound.value
  const own = (app.data.workspace.list ?? []).filter((workspace) => !workspace.is_system)
  return own.some((workspace) => canEditWorkspace(workspace, app.auth.user))
    ? null
    : 'You need a workspace you can edit to make a batch in'
})
const addReason = computed(() => {
  const batch = app.data.batch.focused
  if (!batch) return 'Open a batch first, then come back here'
  if (batch.sample_batch_type === 'ACQUISITION') {
    return 'The open batch is an acquisition batch, which only new raw files fill'
  }
  if (!canEditWorkspace(app.data.workspace.focused, app.auth.user)) {
    return 'You need the editor role in the workspace of the open batch'
  }
  if (batch.locked) return 'The open batch is locked'
  return nothingFound.value
})

// What an action came to, with the way to the batch. Gone with the next filter.
const outcome = ref(null)
watch(
  () => finder.value.filter,
  () => {
    outcome.value = null
  }
)
const onCreated = ({ batch, count, workspace_id }) => {
  outcome.value = {
    text: `Building "${batch.sample_batch_name}" with ${sampleCount(count)}.`,
    open: () =>
      useLocation().open({
        workspace: workspace_id,
        dataset: batch.dataset_id,
        batch: batch.sample_batch_id,
        tab: 'batch'
      })
  }
}
const onAdded = (batch) => {
  outcome.value = {
    text: `Adding the samples to "${batch.sample_batch_name}".`,
    open: () => app.ui.destination.home()
  }
}
</script>

<template>
  <section
    class="finder"
    :aria-label="label"
    v-help.bottom="{
      message: `
        <h1>Find samples</h1>
        <p>
          Every acquisition sample of the instruments you can see, whatever batch it is in.
          Click values on the left to narrow them: the number beside each is how many samples it
          has with the rest of your filter. Drag across the strip for a time range, or click a
          month.
        </p>
        <p>
          <b>Create batch from this filter</b> copies the samples into a new batch, and <b>Add to
          the open batch</b> into the one you came from. The batch keeps the filter: right-click
          it and pick <b>Refresh from its filter</b> to add what the filter finds later.
        </p>`,
      doc: app.ui.help.docUrl('getting-started/first-steps/#find-samples')
    }"
  >
    <aside class="facets" aria-label="Filter values">
      <section class="dates" :aria-label="CLAUSE_LABELS.datetime_utc">
        <h3 class="title">{{ CLAUSE_LABELS.datetime_utc }} (UTC)</h3>
        <div class="pickers" @input.capture="holdHalfTyped">
          <DatePicker
            :modelValue="firstDay"
            inputId="finder-from"
            ariaLabel="First day"
            dateFormat="yy-mm-dd"
            placeholder="First day"
            size="small"
            showButtonBar
            @update:modelValue="setFirstDay"
          />
          <DatePicker
            :modelValue="lastDay"
            inputId="finder-to"
            ariaLabel="Last day"
            dateFormat="yy-mm-dd"
            placeholder="Last day"
            size="small"
            showButtonBar
            @update:modelValue="setLastDay"
          />
        </div>
      </section>
      <FacetGroup
        v-for="group in facetGroups"
        :key="group.clause"
        v-bind="group"
        :names="names"
        @toggle="(value) => finder.toggle(group.clause, value)"
      />
      <BaseLoadError
        v-if="finder.facetsError"
        :error="finder.facetsError"
        fallback="Could not count the values."
        :onRetry="() => finder.refresh()"
      />
    </aside>

    <div class="found">
      <div class="bar">
        <FilterChips
          :filter="finder.filter"
          :facets="finder.facets"
          removable
          @change="finder.setFilter"
        >
          <li v-if="!finder.filtered" class="no-filter">No filter: every sample you can see</li>
          <li v-else>
            <Button
              label="Clear the filter"
              icon="pi ph ph-funnel-x"
              size="small"
              severity="secondary"
              text
              @click="finder.clear()"
            />
          </li>
        </FilterChips>
      </div>

      <CoverageStrip class="strip" :bars="bars" :window="range" @brush="onBrush" />

      <div class="actions">
        <span class="count" role="status" data-testid="finder-count">
          {{ finder.loaded ? sampleCount(finder.total) : 'Counting' }}
        </span>
        <ActionButton
          v-if="finder.selected.length"
          :label="`Copy ${finder.selected.length} selected`"
          icon="pi pi-copy"
          severity="secondary"
          text
          @click="copySelected"
        />
        <span class="spacer" />
        <ActionButton
          label="Add to the open batch"
          icon="pi ph ph-plus"
          severity="secondary"
          outlined
          :reason="addReason"
          @click="dialog.add = true"
        />
        <ActionButton
          label="Create batch from this filter"
          icon="pi ph ph-funnel"
          :reason="createReason"
          @click="dialog.create = true"
        />
      </div>

      <Message
        v-if="outcome"
        severity="success"
        closable
        data-testid="finder-outcome"
        @close="outcome = null"
      >
        {{ outcome.text }}
        <Button
          label="Open the batch"
          link
          size="small"
          class="open-batch"
          @click="outcome.open()"
        />
      </Message>

      <div class="table">
        <BaseLoadError
          v-if="finder.loadError && !finder.pending"
          :error="finder.loadError"
          fallback="Could not find samples."
          :onRetry="() => finder.refresh()"
        />
        <div v-else-if="!finder.loaded" class="waiting">
          <ProgressSpinner class="spinner" strokeWidth="6" aria-label="Finding samples" />
        </div>
        <BaseEmptyState
          v-else-if="!finder.total && finder.filtered"
          icon="pi ph ph-magnifying-glass"
          title="No samples match"
          hint="Take a chip out of the filter, or choose other values on the left."
        >
          <template #actions>
            <Button
              label="Clear the filter"
              size="small"
              severity="secondary"
              outlined
              @click="finder.clear()"
            />
          </template>
        </BaseEmptyState>
        <BaseEmptyState
          v-else-if="!finder.total"
          icon="pi ph ph-magnifying-glass"
          title="No acquisition samples yet"
          hint="Samples show here once raw files of an instrument you can see have been processed."
        />
        <!-- The filename comes last, where a narrow window scrolls it out. -->
        <DataTable
          v-else
          v-model:selection="app.data.finder.selected"
          :value="finder.list"
          :class="{ pending: finder.pending }"
          dataKey="sample_item_id"
          size="small"
          lazy
          scrollable
          scrollHeight="flex"
          :virtualScrollerOptions="{ itemSize: app.ui.density.rowHeight(35.74) }"
          tableStyle="table-layout: fixed; width: 100%; min-width: 94rem"
          :sortField="finder.sortField"
          :sortOrder="finder.sortOrder"
          @sort="finder.setSort"
          paginator
          :first="finder.first"
          :rows="finder.rows"
          :totalRecords="finder.total"
          :rowsPerPageOptions="rowsPerPageOptions"
          paginatorTemplate="FirstPageLink PrevPageLink CurrentPageReport NextPageLink LastPageLink RowsPerPageDropdown"
          currentPageReportTemplate="{first} to {last} of {totalRecords}"
          @page="finder.setPage"
        >
          <Column selectionMode="multiple" headerStyle="width: 3rem" />
          <Column
            header="Sample"
            field="sample_item_name"
            sortable
            style="width: 14rem"
            bodyClass="ellipsis-cell"
          >
            <template #body="{ data }">
              <BaseCopyableField :field="data.sample_item_name" />
            </template>
          </Column>
          <Column
            header="Datetime (UTC)"
            field="datetime_utc"
            sortable
            style="width: 11.5rem"
            bodyClass="ellipsis-cell"
          >
            <template #body="{ data }">{{ startOf(data) }}</template>
          </Column>
          <Column
            header="Instrument"
            field="instrument"
            sortable
            style="width: 9rem"
            bodyClass="ellipsis-cell"
          >
            <template #body="{ data }">
              <span :title="data.instrument">{{ data.instrument }}</span>
            </template>
          </Column>
          <Column
            header="Ionization mode"
            field="ionization_mode_name"
            style="width: 9.5rem"
            bodyClass="ellipsis-cell"
          >
            <template #body="{ data }">
              <span :title="data.ionization_mode_name">{{ data.ionization_mode_name }}</span>
            </template>
          </Column>
          <Column header="Polarity" field="polarity" sortable style="width: 6rem" />
          <Column header="m/z range" field="mz_min" sortable style="width: 8rem">
            <template #body="{ data }">
              <span class="mono">{{ mzRange(data) }}</span>
            </template>
          </Column>
          <Column header="Samples" field="sample_item_count" style="width: 5.5rem">
            <template #body="{ data }">
              <SampleCountCell :file="data" />
            </template>
          </Column>
          <Column
            header="Method"
            field="method_file"
            style="width: 9.5rem"
            bodyClass="ellipsis-cell"
          >
            <template #body="{ data }">
              <span :title="data.method_file">{{ methodName(data) }}</span>
            </template>
          </Column>
          <Column header="Filename" field="filename" sortable bodyClass="ellipsis-cell">
            <template #body="{ data }">
              <BaseCopyableField :field="data.filename" />
            </template>
          </Column>
        </DataTable>
      </div>
    </div>

    <DialogBatchFromFilter v-model:visible="dialog.create" @created="onCreated" />
    <DialogBatchAddFiltered
      v-model:visible="dialog.add"
      :batch="app.data.batch.focused"
      @added="onAdded"
    />
  </section>
</template>

<style scoped>
.finder {
  display: grid;
  grid-template-columns: 15rem minmax(0, 1fr);
  grid-template-rows: minmax(0, 1fr);
  gap: var(--space-3);
}

/* The facet column scrolls in itself, beside the samples. */
.facets {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  min-height: 0;
  padding-right: var(--space-2);
  overflow-y: auto;
  border-right: 1px solid var(--p-content-border-color);
}
.title {
  margin: 0 0 var(--space-1);
  font-size: var(--text-sm);
  font-weight: 500;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--p-text-muted-color);
}
.pickers {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--space-1);
}
.pickers :deep(.p-datepicker),
.pickers :deep(.p-datepicker-input) {
  width: 100%;
  min-width: 0;
}

.found {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  min-width: 0;
  min-height: 0;
}
.bar {
  min-height: 2rem;
  display: flex;
  align-items: center;
}
.no-filter {
  color: var(--p-text-muted-color);
}
.strip {
  flex: none;
}
.actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2);
}
.count {
  font-size: var(--text-lg);
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
.spacer {
  flex: 1 1 auto;
}
.open-batch {
  padding: 0 var(--space-1);
}

/* The table takes what is left, its paginator at the foot. */
.table {
  flex: 1 1 0;
  min-height: 0;
}
.waiting {
  display: grid;
  place-items: center;
  height: 100%;
}
.spinner {
  width: 2rem;
  height: 2rem;
}
.pending {
  opacity: 0.6;
}
.mono {
  font-family: var(--font-mono);
  font-size: var(--text-sm);
}
:deep(.ellipsis-cell) {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
