<script setup>
// Create a batch from the finder's filter (docs/dev/sample_filters_and_metadata.md,
// section 4.3). The server finds the samples again and copies them in the
// background; the batch keeps the filter as its recipe, which a refresh runs.
//
// The count is said before anything is made. Above the server's threshold the
// first request makes nothing and answers with its own count: the dialog then
// asks for that count, and the second request confirms up to it, so a record
// that grew in between is asked about again.
import { computed, nextTick, reactive, ref, watch } from 'vue'

import FloatLabel from 'primevue/floatlabel'
import InputText from 'primevue/inputtext'
import Message from 'primevue/message'
import Select from 'primevue/select'
import TextArea from 'primevue/textarea'

import { getApiErrorMessage } from '@/api/utils'
import { DEFAULT_SAMPLE_BATCH_TYPE } from '@/lib/constants'
import { sampleCount } from '@/lib/finder/labels'
import { canEditWorkspace } from '@/lib/permissions'
import { useApp } from '@/stores'

import BaseFormDialog from './BaseFormDialog.vue'
import PaneSelectTargets from './DialogBatchOp/PaneSelectTargets.vue'

const app = useApp()

const visible = defineModel('visible', { type: Boolean, default: false })
const emit = defineEmits(['created'])

const form = reactive({ workspace: null, dataset: null, name: '', desc: '', targets: [] })
const datasets = ref([])
const loadingDatasets = ref(false)
const confirming = ref(null)
const saving = ref(false)
const error = ref(null)

// Where the person may make a batch: a workspace they edit, never an
// instrument's, which ingest fills. The same of its datasets, less the locked
// ones, which take no new batch from anyone.
const workspaces = computed(() =>
  (app.data.workspace.list ?? []).filter(
    (workspace) => !workspace.is_system && canEditWorkspace(workspace, app.auth.user)
  )
)
const fillable = (dataset) => dataset.dataset_type !== 'ACQUISITION' && !dataset.locked

// Each open starts on the open workspace and dataset where they will do.
watch(visible, (open) => {
  if (!open) return
  const here = app.data.workspace.focusedId
  Object.assign(form, {
    workspace: workspaces.value.some((w) => w.workspace_id === here)
      ? here
      : workspaces.value.length === 1
        ? workspaces.value[0].workspace_id
        : null,
    dataset: null,
    name: '',
    desc: '',
    targets: []
  })
  confirming.value = null
  error.value = null
  loadDatasets()
})

let latest = 0
async function loadDatasets() {
  const id = ++latest
  datasets.value = []
  form.dataset = null
  // A collection of the workspace left is out of scope in the next one.
  form.targets = form.targets.filter((collection) =>
    [null, form.workspace].includes(collection.workspace_id)
  )
  loadingDatasets.value = Boolean(form.workspace)
  if (!form.workspace) return
  try {
    const answer = (await app.data.dataset.ofWorkspace(form.workspace)) ?? []
    if (id !== latest) return
    datasets.value = answer.filter(fillable)
    const open = app.data.dataset.focusedId
    if (datasets.value.some((d) => d.dataset_id === open)) form.dataset = open
    else if (datasets.value.length === 1) form.dataset = datasets.value[0].dataset_id
  } catch (failure) {
    if (id !== latest) return
    error.value = getApiErrorMessage(failure, 'Could not load the datasets of the workspace.')
  }
  loadingDatasets.value = false
}

const count = computed(() => confirming.value ?? app.data.finder.total)
const noDatasets = computed(
  () => Boolean(form.workspace) && !loadingDatasets.value && !error.value && !datasets.value.length
)
const invalidReason = computed(() => {
  if (saving.value) return 'Creating the batch'
  if (!form.workspace) return 'Choose a workspace first'
  if (!form.dataset) return 'Choose a dataset first'
  if (!form.name.trim()) return 'Name the batch first'
  return null
})
const verb = computed(() =>
  confirming.value == null ? 'Create' : `Create with ${sampleCount(confirming.value)}`
)

async function submit() {
  saving.value = true
  error.value = null
  try {
    const created = await app.data.finder.createBatch({
      dataset_id: form.dataset,
      sample_batch_name: form.name.trim(),
      sample_batch_description: form.desc,
      target_collection_ids: form.targets.map((c) => c.target_collection_id),
      // Left out of the first request: the threshold is the server's.
      ...(confirming.value == null ? {} : { confirm_above: confirming.value })
    })
    emit('created', { ...created, workspace_id: form.workspace })
    visible.value = false
  } catch (failure) {
    const detail = failure?.response?.data?.detail
    if (detail?.code === 'confirmation_required') confirming.value = detail.count
    else error.value = getApiErrorMessage(failure, 'Could not create the batch.')
  }
  saving.value = false
}

// Both messages stand at the form's head, beside the count they are about. The
// form is long enough to scroll, so one that appears is brought into view.
const messages = ref(null)
watch([confirming, error], async ([asked, failed]) => {
  if (asked == null && !failed) return
  await nextTick()
  messages.value?.scrollIntoView?.({ block: 'nearest' })
})
</script>

<template>
  <BaseFormDialog
    v-model:visible="visible"
    header="Create batch from this filter"
    :verb="verb"
    :disabled="invalidReason != null"
    :disabledReason="invalidReason"
    modal
    @submit="submit"
  >
    <div class="from-filter">
      <p class="lead">
        Copies the <b data-testid="from-filter-count">{{ sampleCount(count) }}</b> this filter finds
        into a new batch. The batch keeps the filter, so you can add new samples to it later.
      </p>
      <div v-if="confirming != null || error" ref="messages" class="messages">
        <Message v-if="confirming != null" severity="warn" data-testid="from-filter-confirm">
          The filter finds {{ sampleCount(confirming) }}. Copying and matching that many takes a
          while. Create the batch with all of them, or cancel and narrow the filter.
        </Message>
        <Message v-if="error" severity="error" data-testid="from-filter-error">{{ error }}</Message>
      </div>
      <div class="where">
        <FloatLabel>
          <Select
            v-model="form.workspace"
            labelId="from-filter-workspace"
            ariaLabelledby="from-filter-workspace-label"
            :options="workspaces"
            optionLabel="workspace_name"
            optionValue="workspace_id"
            class="full"
            @change="loadDatasets"
          />
          <label id="from-filter-workspace-label" for="from-filter-workspace">Workspace</label>
        </FloatLabel>
        <FloatLabel>
          <Select
            v-model="form.dataset"
            labelId="from-filter-dataset"
            ariaLabelledby="from-filter-dataset-label"
            :options="datasets"
            optionLabel="dataset_name"
            optionValue="dataset_id"
            :loading="loadingDatasets"
            class="full"
          />
          <label id="from-filter-dataset-label" for="from-filter-dataset">Dataset</label>
        </FloatLabel>
      </div>
      <p v-if="noDatasets" class="note" data-testid="from-filter-no-datasets">
        This workspace has no dataset you can put a batch in. Create one in the sidebar first.
      </p>
      <FloatLabel>
        <InputText id="from-filter-name" v-model="form.name" class="full" />
        <label for="from-filter-name">Name</label>
      </FloatLabel>
      <FloatLabel>
        <TextArea id="from-filter-desc" v-model="form.desc" autoResize class="full" />
        <label for="from-filter-desc">Description</label>
      </FloatLabel>
      <section aria-label="Target collections">
        <h4 class="section">Target collections</h4>
        <PaneSelectTargets
          v-model:selected="form.targets"
          mode="targets"
          :batch="{ type: DEFAULT_SAMPLE_BATCH_TYPE }"
          :workspaceId="form.workspace"
        />
      </section>
    </div>
  </BaseFormDialog>
</template>

<style scoped>
.from-filter {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}
.from-filter p {
  margin: 0;
}
.where {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--space-3);
}
.full {
  width: 100%;
}
.from-filter :deep(.p-floatlabel) {
  margin: var(--space-2) 0 0;
}
.messages {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}
.note {
  color: var(--p-text-muted-color);
  font-size: var(--text-sm);
}
.section {
  margin: 0 0 var(--space-2);
  font-size: var(--text-base);
}
</style>
