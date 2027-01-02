<script setup>
// One cell of a shared acquisition metadata column: the sample's effective
// value of one registry field, typed, and an editor for someone who may write
// the sample's file. The value lives on the raw file, so an edit here reaches
// every sample of the file in every batch.
import { ref, computed, nextTick, onBeforeUnmount } from 'vue'

import InputText from 'primevue/inputtext'
import Select from 'primevue/select'
import MultiSelect from 'primevue/multiselect'

import {
  editorValue,
  formatMetadataValue,
  metadataWrite,
  METADATA_FIELD
} from '@/lib/acquisitionMetadata'
import { useApp } from '@/stores'

import { useAcquisitionMetadata } from './stores'

const props = defineProps({
  sample: { type: Object, required: true },
  // The registry field's key.
  fieldKey: { type: String, required: true },
  // The column's type: the registry field's, or text for a key it lacks.
  type: { type: String, default: 'text' }
})

const app = useApp()
const metadata = useAcquisitionMetadata()

const field = computed(() =>
  (app.data.metadataField?.list ?? []).find((field) => field.key === props.fieldKey)
)
const value = computed(() => props.sample?.[METADATA_FIELD]?.[props.fieldKey])
const text = computed(() => formatMetadataValue(field.value?.type ?? props.type, value.value))

// A retired field takes no new value; a key the registry lacks is no field.
const editable = computed(
  () => !!field.value && !field.value.retired && metadata.canWrite(props.sample)
)

const editing = ref(false)
const draft = ref(null)
// What the editor opened with: saving it unchanged writes nothing.
let opened = null
const problem = ref(null)
const saving = ref(false)
const input = ref(null)

const picksOne = computed(() => field.value?.type === 'enum')
const picksTags = computed(
  () => field.value?.type === 'tags' && (field.value.allowed_values?.length ?? 0) > 0
)
const picks = computed(() => picksOne.value || picksTags.value)
const placeholder = computed(() => {
  if (field.value?.type === 'datetime') return 'YYYY-MM-DD HH:MM (UTC)'
  if (field.value?.type === 'tags') return 'Tags, comma separated'
  return ''
})

async function open() {
  if (!editable.value || editing.value) return
  draft.value = editorValue(field.value, value.value)
  opened = Array.isArray(draft.value) ? [...draft.value] : draft.value
  problem.value = null
  editing.value = true
  if (picks.value) document.addEventListener('keydown', onPickerKeydown, true)
  await nextTick()
  if (!picks.value) {
    input.value.$el.focus()
    return
  }
  // A picker's editor is its list: it opens with it and closes with it. A
  // scroll closes the list, so taking the focus must not scroll the table.
  input.value.$el.querySelector('[role="combobox"]').focus({ preventScroll: true })
  input.value.show()
}

function cancel() {
  stopPickerKeydown()
  editing.value = false
  problem.value = null
}

// The write the editor would make, to tell an edit from none. The editor
// shows less than the value holds (a datetime without its sub-second part),
// so writing an unchanged editor would change the value in every batch.
const request = (input) => JSON.stringify(metadataWrite(field.value, input))

async function save() {
  if (saving.value) return
  if (request(draft.value) === request(opened)) {
    cancel()
    return
  }
  saving.value = true
  try {
    problem.value = await metadata.write(props.sample, field.value, draft.value)
    if (!problem.value) cancel()
  } catch {
    // The request's own failure is shown by the client. A typed value stays
    // in its editor; a picker's list has closed, and its editor with it.
    if (picks.value) cancel()
  } finally {
    saving.value = false
  }
}

// Escape leaves a picker. PrimeVue's pickers stop the key before it reaches
// this cell, and close their list on it as on any other close, so the document
// hears it first, in the capture phase.
function onPickerKeydown(event) {
  if (event.key !== 'Escape') return
  event.stopPropagation()
  cancel()
}
function stopPickerKeydown() {
  document.removeEventListener('keydown', onPickerKeydown, true)
}
onBeforeUnmount(stopPickerKeydown)

// A choice writes at once and then closes the list: that write closes the
// editor. A list closed with nothing chosen cancels.
function onChoiceHide() {
  if (!saving.value) cancel()
}

defineExpose({ open, save, cancel, editing, draft, problem })
</script>

<template>
  <span
    class="metadata-cell"
    :class="{ editable }"
    @dblclick.stop="open"
    @keydown.stop
    @click="editing && $event.stopPropagation()"
  >
    <template v-if="editing">
      <Select
        v-if="picksOne"
        ref="input"
        v-model="draft"
        :options="field.allowed_values"
        showClear
        size="small"
        @change="save"
        @before-hide="onChoiceHide"
      />
      <MultiSelect
        v-else-if="picksTags"
        ref="input"
        v-model="draft"
        :options="field.allowed_values"
        size="small"
        display="comma"
        @before-hide="save"
      />
      <InputText
        v-else
        ref="input"
        v-model="draft"
        size="small"
        :placeholder="placeholder"
        :inputmode="field.type === 'number' ? 'decimal' : undefined"
        :invalid="!!problem"
        v-tooltip="problem"
        @keydown.enter.prevent="save"
        @keydown.escape="cancel"
        @blur="!problem && cancel()"
      />
    </template>
    <template v-else>
      <span class="metadata-value">{{ text }}</span>
      <button
        v-if="editable"
        type="button"
        class="metadata-edit pi pi-pencil"
        :aria-label="`Edit ${field.label}`"
        v-tooltip="{
          value: 'Edit: the value is on the raw file, the same in every batch',
          showDelay: 500
        }"
        @click.stop="open"
      />
    </template>
  </span>
</template>

<style scoped>
.metadata-cell {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  width: 100%;
}
/* At the cell's right edge, clear of the value: a click in the middle of the
   cell is the row's, and selects the sample. */
.metadata-edit {
  margin-left: auto;
  visibility: hidden;
  border: none;
  background: none;
  padding: 0;
  cursor: pointer;
  color: var(--p-text-muted-color);
}
.metadata-cell.editable:hover .metadata-edit,
.metadata-edit:focus-visible {
  visibility: visible;
}
</style>
