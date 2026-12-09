<script setup>
import { ref, computed, watch } from 'vue'

import { useWindowSize } from '@vueuse/core'

import DataTable from 'primevue/datatable'
import Column from 'primevue/column'
import Button from 'primevue/button'
import IconField from 'primevue/iconfield'
import InputIcon from 'primevue/inputicon'
import InputText from 'primevue/inputtext'

import { BaseTabbedPanel, BaseCopyableField, BaseEmptyState } from '@/lib/base'
import { useApp } from '@/stores'

import { useDatasetContextMenu, useDatasetTableConfig } from './stores'

const app = useApp()
const contextMenu = useDatasetContextMenu()
const datasetTable = useDatasetTableConfig()

// Track filtered count for display
const filteredCount = ref(0)

// Handle filter event
const onFilter = (event) => {
  filteredCount.value = (event.filteredValue ?? []).length
}

// Initialize when dataset list changes
watch(
  () => app.data.dataset.list,
  (newList) => {
    filteredCount.value = (newList ?? []).length
  },
  { immediate: true }
)

const { height } = useWindowSize()
const padding = 100
const tableHeight = computed(() => ((height.value - padding) * app.ui.split.top) / 100 - 50)

// The create button is icon-only beside a list, where the icon is enough,
// and spells itself out above an empty one, where it is the only way forward.
const hasDatasets = computed(() => (app.data.dataset.list?.length ?? 0) > 0)
</script>

<template>
  <BaseTabbedPanel
    v-if="app.data.dataset.list"
    :label="
      datasetTable.config.filters?.global?.value
        ? `Datasets (${filteredCount}/${app.data.dataset.list?.length})`
        : `Datasets (${app.data.dataset.list?.length})`
    "
    icon="pi ph ph-folders"
    :loading="app.data.dataset.pending"
    :error="app.data.dataset.error"
    :onRetry="() => app.data.dataset.load('retry')"
    :contextMenu="contextMenu"
    :pt="
      app.ui.help.right(
        `
        <h1>Sample Browser: Datasets</h1>

        <p>Shows all datasets in the currently selected workspace
        (${app.data.workspace.focused?.workspace_name}).
        </p>

        <p>Click on a dataset to open it and see the batches within.</p>

        <p>Right click on a dataset to cut, edit or delete it, or to refresh
        the matches of every batch it holds. Right click on empty space to
        paste a cut dataset into this workspace, or to paste a copied or cut batch,
        or copied or cut samples, into a new dataset.</p>
      `,
        { doc: app.ui.help.docUrl('concepts/#the-data-hierarchy') }
      )
    "
  >
    <template #menu>
      <div class="row">
        <IconField>
          <InputIcon>
            <i class="pi pi-search" />
          </InputIcon>
          <InputText
            v-model="datasetTable.config.filters['global'].value"
            type="text"
            placeholder="Search datasets"
          />
        </IconField>
        <Button
          v-tooltip.top="hasDatasets ? 'Create dataset' : null"
          label="Create dataset"
          aria-label="Create dataset"
          :class="{ hiddenlabel: hasDatasets }"
          icon="pi pi-plus"
          text
          size="small"
          @click="
            () => {
              contextMenu.dialog.op = 'create'
            }
          "
        />
      </div>
    </template>
    <DataTable
      :value="app.data.dataset.list"
      dataKey="dataset_id"
      selectionMode="single"
      :metaKeySelection="false"
      v-model:selection="app.data.dataset.focused"
      v-model:contextMenuSelection="contextMenu.selection"
      contextMenu
      @rowContextmenu="
        async (event) => {
          event.originalEvent.stopPropagation()
          event.originalEvent.preventDefault()
          await contextMenu.onClick(event)
        }
      "
      resizableColumns
      :sortField="datasetTable.config.sortField"
      :sortOrder="datasetTable.config.sortOrder"
      v-model:filters="datasetTable.config.filters"
      @filter="onFilter"
      @sort="
        ({ sortField, sortOrder }) => {
          datasetTable.config.sortField = sortField
          datasetTable.config.sortOrder = sortOrder
        }
      "
      size="small"
      scrollable
      :scrollHeight="`${tableHeight}px`"
      :virtualScrollerOptions="{ itemSize: app.ui.density.rowHeight(35.74) }"
    >
      <!-- The table also renders this when the search hides every row, and
           while the list loads; in neither case is a workspace with datasets
           told it has none. -->
      <template #empty>
        <BaseEmptyState
          v-if="hasDatasets"
          icon="pi pi-search"
          title="No datasets match the search"
        />
        <BaseEmptyState
          v-else-if="!app.data.dataset.pending"
          icon="pi ph ph-folders"
          title="No datasets yet"
          hint="A dataset groups the batches of one study or campaign."
          note="Or right-click here to paste a copied batch or samples, or a cut dataset."
        >
          <template #actions>
            <Button
              label="Create the first dataset"
              icon="pi pi-plus"
              size="small"
              @click="contextMenu.dialog.op = 'create'"
            />
          </template>
        </BaseEmptyState>
      </template>
      <Column header="Dataset" field="dataset_name" sortable>
        <template #body="{ data }">
          <div class="row" style="justify-content: flex-start">
            <span :class="'pi ph ph-folder'" style="opacity: 0.4" />
            <BaseCopyableField
              :field="data.dataset_name"
              v-tooltip="{ value: data.dataset_description, showDelay: 1000 }"
            />
          </div>
        </template>
      </Column>
    </DataTable>
  </BaseTabbedPanel>
</template>
