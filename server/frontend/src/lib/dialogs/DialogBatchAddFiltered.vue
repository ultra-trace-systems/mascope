<script setup>
// Add what the finder's filter finds to the open batch. The server appends to
// a batch from its recipe alone (docs/dev/sample_filters_and_metadata.md,
// section 4.3), so the batch takes the filter as its recipe and is refreshed
// from it. The dialog says so, above all where the batch has another filter,
// which this one replaces.
import { computed, ref, watch } from 'vue'

import Message from 'primevue/message'

import { getApiErrorMessage } from '@/api/utils'
import { FilterChips, filtersEqual, sampleCount } from '@/lib/finder'
import { useApp } from '@/stores'

import BaseFormDialog from './BaseFormDialog.vue'

const app = useApp()

const props = defineProps({
  /** The batch to add to, as the batch list serves it. */
  batch: { type: Object, default: null }
})
const visible = defineModel('visible', { type: Boolean, default: false })
const emit = defineEmits(['added'])

const saving = ref(false)
const error = ref(null)
watch(visible, () => {
  error.value = null
})

const recipe = computed(() => props.batch?.source_filter?.filter ?? null)
const replaces = computed(
  () => recipe.value != null && !filtersEqual(recipe.value, app.data.finder.filter)
)

async function submit() {
  saving.value = true
  error.value = null
  try {
    await app.data.finder.addToBatch(props.batch)
    emit('added', props.batch)
    visible.value = false
  } catch (failure) {
    error.value = getApiErrorMessage(failure, 'Could not add the samples to the batch.')
  }
  saving.value = false
}
</script>

<template>
  <BaseFormDialog
    v-model:visible="visible"
    header="Add to the open batch"
    verb="Add samples"
    size="sm"
    :disabled="saving"
    disabledReason="Adding the samples"
    modal
    @submit="submit"
  >
    <div class="add-filtered">
      <p>
        Adds the <b>{{ sampleCount(app.data.finder.total) }}</b> this filter finds to
        <b>{{ batch?.sample_batch_name }}</b>. Samples already copied to the batch are not added
        twice.
      </p>
      <p>The batch keeps the filter, so you can add new samples to it later.</p>
      <Message v-if="replaces" severity="warn" data-testid="add-filtered-replaces">
        The batch has another filter, which this one replaces. Its samples stay.
        <FilterChips :filter="recipe" class="replaced" />
      </Message>
      <Message v-if="error" severity="error" data-testid="add-filtered-error">{{ error }}</Message>
    </div>
  </BaseFormDialog>
</template>

<style scoped>
.add-filtered {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}
.add-filtered p {
  margin: 0;
}
.replaced {
  margin-top: var(--space-2);
}
</style>
