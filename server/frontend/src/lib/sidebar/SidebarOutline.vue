<script setup>
// The outline of the open workspace, down to the batch: its datasets, and
// under each one open its batches (by month in an acquisition workspace).
// Samples are never nodes: they are hundreds, told apart by attributes, and
// belong to the sample table and the finder (docs/dev/ux_review_2026_10.md,
// decision D1).
//
// A click on a batch focuses it; one on a dataset opens it, and focuses it
// unless a batch of another dataset is open (useOutline). A right-click, or the
// "..." at the end of the name, opens the level's own context menu, as the
// dataset and batch tables did; the section's "+" creates a dataset, and a
// dataset's own "+" a batch in it.
//
// The keyboard walks it as a WAI-ARIA tree (outline.js, `treeKey`): one tab
// stop, the arrow keys, Home and End over the nodes on screen, Enter or Space
// for what a click on the name does, `+` on a dataset for its own "+", and the
// menu key or Shift+F10 for the node's menu. The keys know the nodes as a
// list, `tree` below, not the levels: a level added between the dataset and
// the batch (the months) takes them as it is.
import { computed, ref } from 'vue'

import Button from 'primevue/button'

import { BaseCountBadge, BaseStatusIcon } from '@/lib/base'
import {
  useBatchContextMenu,
  useBatchStatus,
  useDatasetContextMenu
} from '@/lib/panes/PaneBrowserSample/stores'
import { menuBlockedBy } from '@/lib/processActions'
import { useApp } from '@/stores'
import { isAcquisitionWorkspace } from '@/stores/data/modules/workspace'

import SidebarTreeNode from './SidebarTreeNode.vue'
import {
  dayLabel,
  groupByMonth,
  nodeState,
  sortBatches,
  sortDatasets,
  tabStop,
  treeKey,
  visibleNodes
} from './outline'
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

const countLabel = (n) => `${n} batch${n === 1 ? '' : 'es'}`

// A count says what a node holds where its batches are not listed under it:
// on a month closed, and on the focused dataset, open or closed, beside its
// "+". Of the other datasets the outline keeps no current count: the list
// carries none, and what it read of one stops following it once it closes.
const datasetCount = (dataset) =>
  dataset.dataset_id === app.data.dataset.focusedId ? batchesOf(dataset) : null

// A batch built from a filter says how many new samples match it, in the
// filled badge, until they are added. Only a batch with something new has one,
// and there it stays in sight: the row's end does not give way to the name.
// Such a batch is never in an acquisition workspace, so never under a month.
const newSamplesLabel = (n) =>
  n === 1 ? "1 new sample matches the batch's filter" : `${n} new samples match the batch's filter`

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
// The status is out of the tab order, and no key of the tree acts on it: it
// gives way to a long name and is then out of sight, and a key would act on a
// button nobody sees. The keyboard reaches both actions in the batch's menu
// (the menu key or Shift+F10 on the batch), under Process, which names them.
const onStatusAction = (batch) => {
  if (batch.status === 'recalibrate') {
    batchMenu.row = batch
    batchMenu.dialog.calibration = true
  } else {
    app.data.batch.rematch({ sample_batch_id: batch.sample_batch_id })
  }
}

const loading = computed(() => app.data.dataset.pending && !app.data.dataset.list.length)

// The outline's nodes, as the template draws them and the keys walk them:
// each with its `key`, whether it is open, its children where it can have
// any, where it stands in the focused chain, and what Enter, a toggle and `+`
// do on it. A dataset's children are listed only while it is open and its
// batches are read: its months in an acquisition workspace, else its batches.
const batchNode = (batch, label = batch.sample_batch_name) => ({
  key: `batch:${batch.sample_batch_id}`,
  batch,
  label,
  newSamples: outline.newSamplesOf(batch),
  state: nodeState('batch', batch.sample_batch_id, focus.value),
  select: () => outline.pick(batch)
})
const monthNode = (dataset, month) => ({
  key: `month:${dataset.dataset_id}:${month.key ?? 'undated'}`,
  month,
  expanded: outline.isMonthOpen(dataset.dataset_id, month.key),
  children: month.batches.map((batch) =>
    batchNode(batch, dayLabel(batch.sample_batch_name, month.key))
  ),
  select: () => outline.toggleMonth(dataset.dataset_id, month.key),
  toggle: () => outline.toggleMonth(dataset.dataset_id, month.key)
})
const tree = computed(() =>
  datasets.value.map((dataset) => {
    const expanded = outline.isExpanded(dataset.dataset_id)
    const batches = expanded ? batchesOf(dataset) : null
    const children = !batches?.length
      ? []
      : byMonth.value
        ? groupByMonth(batches).map((month) => monthNode(dataset, month))
        : batches.map((batch) => batchNode(batch))
    return {
      key: `dataset:${dataset.dataset_id}`,
      dataset,
      expanded,
      batches,
      children,
      state: nodeState('dataset', dataset.dataset_id, focus.value),
      select: () => outline.browse(dataset),
      toggle: () => outline.toggle(dataset.dataset_id),
      create: () => createBatch(dataset)
    }
  })
)
const visible = computed(() => visibleNodes(tree.value))

// The one tab stop: the node the focus was on last, while it is on screen,
// else the node where the app is, else the first (outline.js, `tabStop`).
const list = ref()
const last = ref(null)
const tabKey = computed(() => tabStop(visible.value, last.value))
const itemOf = (target) => {
  const item = target?.closest?.('[role="treeitem"]')
  return item && list.value?.contains(item) ? item : null
}
// The browser scrolls a focused element into view only when none of it shows,
// and an open node's box holds all its children: its own row can be out of
// sight while a child is on screen. So the row is brought into view itself.
const onFocusin = (event) => {
  const item = itemOf(event.target)
  if (!item) return
  last.value = item.dataset.key
  item.querySelector(':scope > .node-row')?.scrollIntoView?.({ block: 'nearest' })
}
const focusNode = (key) =>
  [...(list.value?.querySelectorAll('[role="treeitem"]') ?? [])]
    .find((item) => item.dataset.key === key)
    ?.focus()

// A key on a node itself, not on a control in its row, with no modifier but
// Shift (which `+` takes on many keyboards). The tree's own keys move nothing
// else, the list's scroll included, even where they find nowhere to go.
const TREE_KEYS = ['ArrowDown', 'ArrowUp', 'ArrowRight', 'ArrowLeft', 'Home', 'End', 'Enter', ' ']
const onKeydown = (event) => {
  if (event.altKey || event.ctrlKey || event.metaKey) return
  if (event.target?.getAttribute?.('role') !== 'treeitem') return
  const key = event.target.dataset.key
  if (event.key === '+') {
    const node = visible.value.find((entry) => entry.node.key === key)?.node
    if (!node?.create) return
    event.preventDefault()
    node.create()
    return
  }
  if (!TREE_KEYS.includes(event.key)) return
  event.preventDefault()
  const action = treeKey(visible.value, key, event.key)
  if (action?.focus) focusNode(action.focus)
  else if (action?.toggle) action.toggle.toggle()
  else if (action?.select) action.select.select()
}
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
    <ul
      ref="list"
      role="tree"
      aria-label="Datasets"
      class="outline-tree"
      @focusin="onFocusin"
      @keydown="onKeydown"
    >
      <SidebarTreeNode
        v-for="node in tree"
        :key="node.key"
        :nodeKey="node.key"
        :tabbable="node.key === tabKey"
        icon="ph-folder"
        :label="node.dataset.dataset_name"
        :tip="node.dataset.dataset_description || null"
        :state="node.state"
        :menuSubject="`dataset ${node.dataset.dataset_name}`"
        expandable
        :expanded="node.expanded"
        @select="node.select"
        @toggle="node.toggle"
        @menu="(event) => datasetMenu.onClick({ data: node.dataset, originalEvent: event })"
      >
        <template #actions>
          <Button
            icon="pi ph ph-plus"
            :aria-label="`Create batch in ${node.dataset.dataset_name}`"
            v-tooltip.right="'Create batch (right-click to paste)'"
            severity="secondary"
            text
            size="small"
            class="node-button"
            tabindex="-1"
            @click="node.create"
            @contextmenu.prevent.stop="(event) => batchSpaceMenu(node.dataset, event)"
          />
        </template>
        <template #end>
          <BaseCountBadge
            v-if="datasetCount(node.dataset)"
            :value="datasetCount(node.dataset).length"
            :label="countLabel(datasetCount(node.dataset).length)"
          />
        </template>
        <li v-if="outline.errorOf(node.dataset.dataset_id)" role="none" class="outline-note nested">
          Could not load the batches.
        </li>
        <li v-else-if="!node.batches" role="none" class="outline-note nested">Loading batches…</li>
        <li
          v-else-if="!node.batches.length"
          role="none"
          class="outline-note nested"
          @contextmenu.prevent.stop="(event) => batchSpaceMenu(node.dataset, event)"
        >
          No batches yet.
        </li>
        <template v-else-if="byMonth">
          <SidebarTreeNode
            v-for="month in node.children"
            :key="month.key"
            :nodeKey="month.key"
            :tabbable="month.key === tabKey"
            :depth="1"
            icon="ph-calendar-blank"
            :label="month.month.label"
            expandable
            :expanded="month.expanded"
            @select="month.select"
            @toggle="month.toggle"
          >
            <template v-if="!month.expanded" #end>
              <BaseCountBadge
                :value="month.children.length"
                :label="countLabel(month.children.length)"
              />
            </template>
            <SidebarTreeNode
              v-for="item in month.children"
              :key="item.key"
              :nodeKey="item.key"
              :tabbable="item.key === tabKey"
              :depth="2"
              icon="ph-hash"
              :label="item.label"
              :fullLabel="item.batch.sample_batch_name"
              :tip="item.batch.sample_batch_description || null"
              endYields
              :state="item.state"
              :menuSubject="`batch ${item.batch.sample_batch_name}`"
              :menuBlocked="menuBlockedBy(item.batch)"
              @select="item.select"
              @menu="(event) => batchMenu.onClick({ data: item.batch, originalEvent: event })"
            >
              <template #end>
                <BaseStatusIcon
                  :status="item.batch.status"
                  :config="batchStatus.config"
                  :onAction="() => onStatusAction(item.batch)"
                  :tabbable="false"
                />
              </template>
            </SidebarTreeNode>
          </SidebarTreeNode>
        </template>
        <template v-else>
          <SidebarTreeNode
            v-for="item in node.children"
            :key="item.key"
            :nodeKey="item.key"
            :tabbable="item.key === tabKey"
            :depth="1"
            icon="ph-hash"
            :label="item.label"
            :tip="item.batch.sample_batch_description || null"
            :endYields="!item.newSamples"
            :state="item.state"
            :menuSubject="`batch ${item.batch.sample_batch_name}`"
            :menuBlocked="menuBlockedBy(item.batch)"
            @select="item.select"
            @menu="(event) => batchMenu.onClick({ data: item.batch, originalEvent: event })"
          >
            <template #end>
              <BaseCountBadge
                v-if="item.newSamples"
                v-tooltip.right="newSamplesLabel(item.newSamples)"
                fresh
                class="new-samples"
                :value="item.newSamples"
                :label="newSamplesLabel(item.newSamples)"
              />
              <BaseStatusIcon
                :status="item.batch.status"
                :config="batchStatus.config"
                :onAction="() => onStatusAction(item.batch)"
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

.new-samples {
  margin-right: var(--space-1);
}

/* A status icon is a small button of its own; keep it to the row. */
.outline :deep(.status-icon .p-button),
.outline :deep(.status-icon .status-spinner) {
  width: 22px;
  height: 22px;
  margin-left: 0;
}
</style>
