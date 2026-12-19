<script setup>
// What the main area says when no batch is open, in place of the sample
// table and the charts: the next step down the chain. With no workspace open
// it lists the workspaces to open, as the drawer's Workspaces tab did; an
// empty workspace or dataset offers to create the first dataset or batch, as
// the dataset and batch tables' empty states did; otherwise it points at the
// sidebar's outline. Nothing while the chain is still loading, so a reload
// does not flash a state it is about to leave.
import { computed } from 'vue'

import Button from 'primevue/button'

import { BaseEmptyState } from '@/lib/base'
import { useBatchContextMenu, useDatasetContextMenu } from '@/lib/panes/PaneBrowserSample/stores'
import { useApp } from '@/stores'
import { workspaceIcon } from '@/stores/data/modules/workspace'

const app = useApp()
const datasetMenu = useDatasetContextMenu()
const batchMenu = useBatchContextMenu()

const loading = computed(
  () => app.data.workspace.pending || app.data.dataset.pending || app.data.batch.pending
)

const state = computed(() => {
  if (!app.data.workspace.focused) return app.data.workspace.list.length ? 'workspace' : null
  if (!app.data.dataset.list.length) return 'datasets'
  if (app.data.dataset.focused && !app.data.batch.list.length) return 'batches'
  return 'batch'
})

const choose = (workspace) => {
  app.data.workspace.focused = workspace
}
</script>

<template>
  <div class="main-empty">
    <template v-if="!loading">
      <BaseEmptyState
        v-if="state === 'workspace'"
        icon="pi ph ph-briefcase"
        title="Choose a workspace"
        hint="A workspace holds the datasets you work on, and who can see them."
      >
        <template #actions>
          <ul class="workspace-choices" aria-label="Workspaces">
            <li v-for="workspace in app.data.workspace.list" :key="workspace.workspace_id">
              <button type="button" class="workspace-choice" @click="choose(workspace)">
                <span :class="['pi', 'ph', workspaceIcon(workspace)]" aria-hidden="true" />
                <span>{{ workspace.workspace_name }}</span>
              </button>
            </li>
          </ul>
        </template>
      </BaseEmptyState>
      <BaseEmptyState
        v-else-if="state === 'datasets'"
        icon="pi ph ph-folders"
        title="No datasets yet"
        hint="A dataset groups the batches of one study or campaign."
        note="Or right-click the sidebar's outline to paste a copied batch or samples, or a cut dataset."
      >
        <template #actions>
          <Button
            label="Create the first dataset"
            icon="pi pi-plus"
            size="small"
            @click="datasetMenu.dialog.op = 'create'"
          />
        </template>
      </BaseEmptyState>
      <BaseEmptyState
        v-else-if="state === 'batches'"
        icon="pi ph ph-hash"
        title="No batches yet"
        hint="A batch holds the samples you analyse and compare together."
        note="Or right-click the dataset's + in the sidebar to paste a copied or cut batch, or samples."
      >
        <template #actions>
          <Button
            label="Create the first batch"
            icon="pi pi-plus"
            size="small"
            @click="batchMenu.dialog.op = 'create'"
          />
        </template>
      </BaseEmptyState>
      <BaseEmptyState
        v-else-if="state === 'batch'"
        icon="pi ph ph-hash"
        title="No batch open"
        hint="Pick a batch in the sidebar's outline to see its samples and charts."
      />
    </template>
  </div>
</template>

<style scoped>
.main-empty {
  height: 100%;
  overflow: auto;
}

.workspace-choices {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 16rem;
  max-height: 50vh;
  overflow-y: auto;
}

.workspace-choice {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  width: 100%;
  min-height: 32px;
  padding: 0 var(--space-2);
  border: 1px solid var(--p-content-border-color);
  border-radius: 4px;
  background: var(--p-content-background);
  color: var(--p-text-color);
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.workspace-choice:hover {
  background: var(--p-content-hover-background);
}
.workspace-choice:focus-visible {
  outline: 2px solid var(--p-primary-color);
  outline-offset: -2px;
}
</style>
