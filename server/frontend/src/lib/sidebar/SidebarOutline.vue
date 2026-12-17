<script setup>
// The outline of the open workspace, down to the batch: its datasets, and
// under each one open its batches (by month in an acquisition workspace).
// Samples are never nodes: they are hundreds, told apart by attributes, and
// belong to the sample table and the finder (docs/dev/ux_review_2026_10.md,
// decision D1).
//
// A click on a batch focuses it; one on a dataset opens it, and focuses it
// unless a batch of another dataset is open (useOutline). A right-click opens
// the level's own context menu, as the dataset and batch tables did; the
// section's "+" creates a dataset, and a dataset's own "+" a batch in it.
import { computed } from 'vue'

import Button from 'primevue/button'

import { BaseCountBadge, BaseStatusIcon } from '@/lib/base'
import {
  useBatchContextMenu,
  useBatchStatus,
  useDatasetContextMenu
} from '@/lib/panes/PaneBrowserSample/stores'
import { useApp } from '@/stores'
import { isAcquisitionWorkspace } from '@/stores/data/modules/workspace'

import SidebarTreeNode from './SidebarTreeNode.vue'
import { dayLabel, groupByMonth, nodeState, sortBatches, sortDatasets } from './outline'
import { useOutline } from './useOutline'

const app = useApp()
const outline = useOutline()
const datasetMenu = useDatasetContextMenu()
const batchMenu = useBatchContextMenu()
const batchStatus = useBatchStatus()

const datasets = computed(() => sortDatasets(app.data.dataset.list))
const byMonth = computed(() => isAcquisitionWorkspace(app.data.workspace.focused))
const focus = computed(() => ({
  datasetId: app.data.dataset.focusedId,
  batchId: app.data.batch.focusedId
}))

const batchesOf = (dataset) => {
  const batches = outline.batchesOf(dataset.dataset_id)
  return batches ? sortBatches(batches) : null
}
const monthsOf = (dataset) => groupByMonth(outline.batchesOf(dataset.dataset_id) ?? [])

const countLabel = (n) => `${n} batch${n === 1 ? '' : 'es'}`

// A count says what a node holds where its batches are not listed under it:
// on a month closed, and on the focused dataset, open or closed, beside its
// "+". Of the other datasets the outline keeps no current count: the list
// carries none, and what it read of one stops following it once it closes.
const datasetCount = (dataset) =>
  dataset.dataset_id === app.data.dataset.focusedId ? batchesOf(dataset) : null

// The section's "+", and the empty space under the datasets: the dataset
// level's menu with no row, which offers the pastes that make a dataset.
const createDataset = () => {
  datasetMenu.dialog.op = 'create'
}
const datasetSpaceMenu = (event) => datasetMenu.onClick({ data: null, originalEvent: event })

// A dataset's "+": a batch is created in the focused dataset, so the dataset
// is focused first. Its right-click is the batch level's menu with no row:
// the pastes that make a batch in it.
const createBatch = (dataset) => {
  app.data.dataset.focus({ dataset_id: dataset.dataset_id })
  batchMenu.dialog.op = 'create'
}
const batchSpaceMenu = (dataset, event) => {
  app.data.dataset.focus({ dataset_id: dataset.dataset_id })
  batchMenu.onClick({ data: null, originalEvent: event })
}

// A batch whose calibration collection changed opens the calibration dialog;
// any other actionable status refreshes its matches. As the batch table did.
// The status is out of the tab order: it gives way to a long name and is then
// out of sight, and Tab would stop on a button nobody sees. The keyboard
// reaches both actions in the batch's menu, under Process.
const onStatusAction = (batch) => {
  if (batch.status === 'recalibrate') {
    batchMenu.row = batch
    batchMenu.dialog.calibration = true
  } else {
    app.data.batch.rematch({ sample_batch_id: batch.sample_batch_id })
  }
}

const loading = computed(() => app.data.dataset.pending && !app.data.dataset.list.length)
</script>

<template>
  <nav class="outline" aria-label="Outline" @contextmenu.prevent="datasetSpaceMenu">
    <div class="section-label">
      <span>Datasets</span>
      <Button
        icon="pi ph ph-plus"
        aria-label="Create dataset"
        v-tooltip.right="'Create dataset'"
        severity="secondary"
        text
        size="small"
        :disabled="!app.data.workspace.focused"
        @click="createDataset"
      />
    </div>
    <p v-if="app.data.dataset.error" class="outline-note">Could not load the datasets.</p>
    <p v-else-if="loading" class="outline-note">Loading datasets…</p>
    <p v-else-if="!datasets.length" class="outline-note">No datasets yet.</p>
    <ul class="outline-tree">
      <SidebarTreeNode
        v-for="dataset in datasets"
        :key="dataset.dataset_id"
        icon="ph-folder"
        :label="dataset.dataset_name"
        :tip="dataset.dataset_description || null"
        :state="nodeState('dataset', dataset.dataset_id, focus)"
        expandable
        :expanded="outline.isExpanded(dataset.dataset_id)"
        @select="outline.browse(dataset)"
        @toggle="outline.toggle(dataset.dataset_id)"
        @menu="(event) => datasetMenu.onClick({ data: dataset, originalEvent: event })"
      >
        <template #actions>
          <Button
            icon="pi ph ph-plus"
            :aria-label="`Create batch in ${dataset.dataset_name}`"
            v-tooltip.right="'Create batch (right-click to paste)'"
            severity="secondary"
            text
            size="small"
            class="node-button"
            @click="createBatch(dataset)"
            @contextmenu.prevent.stop="(event) => batchSpaceMenu(dataset, event)"
          />
        </template>
        <template #end>
          <BaseCountBadge
            v-if="datasetCount(dataset)"
            :value="datasetCount(dataset).length"
            :label="countLabel(datasetCount(dataset).length)"
          />
        </template>
        <li v-if="outline.errorOf(dataset.dataset_id)" class="outline-note nested">
          Could not load the batches.
        </li>
        <li v-else-if="!batchesOf(dataset)" class="outline-note nested">Loading batches…</li>
        <li
          v-else-if="!batchesOf(dataset).length"
          class="outline-note nested"
          @contextmenu.prevent.stop="(event) => batchSpaceMenu(dataset, event)"
        >
          No batches yet.
        </li>
        <template v-else-if="byMonth">
          <SidebarTreeNode
            v-for="month in monthsOf(dataset)"
            :key="month.key ?? 'undated'"
            :depth="1"
            icon="ph-calendar-blank"
            :label="month.label"
            expandable
            :expanded="outline.isMonthOpen(dataset.dataset_id, month.key)"
            @select="outline.toggleMonth(dataset.dataset_id, month.key)"
            @toggle="outline.toggleMonth(dataset.dataset_id, month.key)"
          >
            <template v-if="!outline.isMonthOpen(dataset.dataset_id, month.key)" #end>
              <BaseCountBadge
                :value="month.batches.length"
                :label="countLabel(month.batches.length)"
              />
            </template>
            <SidebarTreeNode
              v-for="batch in month.batches"
              :key="batch.sample_batch_id"
              :depth="2"
              icon="ph-hash"
              :label="dayLabel(batch.sample_batch_name, month.key)"
              :fullLabel="batch.sample_batch_name"
              :tip="batch.sample_batch_description || null"
              endYields
              :state="nodeState('batch', batch.sample_batch_id, focus)"
              @select="outline.pick(batch)"
              @menu="(event) => batchMenu.onClick({ data: batch, originalEvent: event })"
            >
              <template #end>
                <BaseStatusIcon
                  :status="batch.status"
                  :config="batchStatus.config"
                  :onAction="() => onStatusAction(batch)"
                  :tabbable="false"
                />
              </template>
            </SidebarTreeNode>
          </SidebarTreeNode>
        </template>
        <template v-else>
          <SidebarTreeNode
            v-for="batch in batchesOf(dataset)"
            :key="batch.sample_batch_id"
            :depth="1"
            icon="ph-hash"
            :label="batch.sample_batch_name"
            :tip="batch.sample_batch_description || null"
            endYields
            :state="nodeState('batch', batch.sample_batch_id, focus)"
            @select="outline.pick(batch)"
            @menu="(event) => batchMenu.onClick({ data: batch, originalEvent: event })"
          >
            <template #end>
              <BaseStatusIcon
                :status="batch.status"
                :config="batchStatus.config"
                :onAction="() => onStatusAction(batch)"
                :tabbable="false"
              />
            </template>
          </SidebarTreeNode>
        </template>
      </SidebarTreeNode>
    </ul>
  </nav>
</template>

<style scoped>
.outline {
  display: flex;
  flex-direction: column;
  min-height: 0;
  flex: 1 1 auto;
}

/* The guide's caption row: uppercase, small, weight 500, spaced, muted; the
   section's "+" at its end. */
.section-label {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: var(--space-2) var(--space-1) var(--space-1) var(--space-2);
  font-size: var(--text-sm);
  font-weight: 500;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--p-text-muted-color);
}

.outline-tree {
  margin: 0;
  padding: 0 0 var(--space-3);
}

.outline-note {
  margin: 0;
  padding: var(--space-1) var(--space-2);
  font-size: var(--text-sm);
  color: var(--p-text-muted-color);
  list-style: none;
}
.outline-note.nested {
  padding-left: calc(16px + 20px + var(--space-1));
}

.node-button.p-button {
  padding: 0;
  width: 22px;
  height: 22px;
}

/* A status icon is a small button of its own; keep it to the row. */
.outline :deep(.status-icon .p-button),
.outline :deep(.status-icon .status-spinner) {
  width: 22px;
  height: 22px;
  margin-left: 0;
}
</style>
