<script setup>
// One cell of a shared acquisition metadata column: the sample's effective
// value of one registry field, typed, and an editor for someone who may write
// the sample's file. The value lives on the raw file, so an edit here reaches
// every sample of the file in every batch.
import { ref, computed, nextTick } from 'vue'

import InputText from 'primevue/inputtext'
import Select from 'primevue/select'
import MultiSelect from 'primevue/multiselect'

import { editorValue, formatMetadataValue, METADATA_FIELD } from '@/lib/acquisitionMetadata'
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
const problem = ref(null)
const saving = ref(false)
const input = ref(null)

const picksOne = computed(() => field.value?.type === 'enum')
const picksTags = computed(
  () => field.value?.type === 'tags' && (field.value.allowed_values?.length ?? 0) > 0
)
const placeholder = computed(() => {
  if (field.value?.type === 'datetime') return 'YYYY-MM-DD HH:MM (UTC)'
  if (field.value?.type === 'tags') return 'Tags, comma separated'
  return ''
})

async function open() {
  if (!editable.value || editing.value) return
  draft.value = editorValue(field.value, value.value)
  problem.value = null
  editing.value = true
  await nextTick()
  const el = input.value?.$el ?? input.value
  el?.focus?.()
  el?.querySelector?.('input')?.focus()
}

function cancel() {
  editing.value = false
  problem.value = null
}

async function save() {
  if (saving.value) return
  saving.value = true
  try {
    problem.value = await metadata.write(props.sample, field.value, draft.value)
    if (!problem.value) editing.value = false
  } catch {
    // The request's own failure is shown by the client; the editor stays open.
  } finally {
    saving.value = false
  }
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
        :invalid="!!problem"
        v-tooltip="problem"
        @change="save"
        @keydown.escape="cancel"
      />
      <MultiSelect
        v-else-if="picksTags"
        ref="input"
        v-model="draft"
        :options="field.allowed_values"
        size="small"
        display="comma"
        :invalid="!!problem"
        v-tooltip="problem"
        @hide="save"
        @keydown.escape="cancel"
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
.metadata-edit {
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
