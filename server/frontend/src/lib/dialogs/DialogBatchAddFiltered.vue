<script setup>
// Add what the finder's filter finds to the open batch. The server appends to
// a batch from its recipe alone (docs/dev/sample_filters_and_metadata.md,
// section 4.3), so the batch takes the filter as its recipe and is refreshed
// from it. The dialog says so, above all where the batch has another filter,
// which this one replaces. What was deleted from the batch stays out of it,
// whatever the filter: taking it back is the refresh dialog's.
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
// Whether the add that failed left the batch with this filter.
const filterKept = ref(false)

// The batch as the server has it as the dialog opens; the list's copy until
// that lands, and where it does not.
const current = ref(null)
let latest = 0
watch(visible, async (open) => {
  const id = ++latest
  error.value = null
  current.value = null
  if (!open) return
  const batch = await app.data.batch.readNow(props.batch).catch(() => null)
  if (id === latest) current.value = batch
})

const recipe = computed(() => (current.value ?? props.batch)?.source_filter ?? null)
const replaces = computed(
  () => recipe.value != null && !filtersEqual(recipe.value.filter, app.data.finder.filter)
)
const leavesOut = computed(() => Boolean(recipe.value?.excluded?.length))

async function submit() {
  saving.value = true
  error.value = null
  try {
    await app.data.finder.addToBatch({ ...props.batch, source_filter: recipe.value })
    emit('added', props.batch)
    visible.value = false
  } catch (failure) {
    error.value = getApiErrorMessage(failure, 'Could not add the samples to the batch.')
    filterKept.value = Boolean(failure.filterKept)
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
        This filter finds <b>{{ sampleCount(app.data.finder.total) }}</b>. Those not yet in
        <b>{{ batch?.sample_batch_name }}</b> are added to it.
      </p>
      <p>The batch keeps the filter, so you can add new samples to it later.</p>
      <Message v-if="leavesOut" severity="info" data-testid="add-filtered-left-out">
        Samples that were deleted from this batch stay out. To bring them back, right-click the
        batch afterwards and choose <b>Refresh from its filter</b>.
      </Message>
      <Message v-if="replaces" severity="warn" data-testid="add-filtered-replaces">
        The batch has another filter, which this one replaces. Its samples stay.
        <FilterChips :filter="recipe.filter" class="replaced" />
      </Message>
      <Message v-if="error" severity="error" data-testid="add-filtered-error">
        {{ error }}
        <template v-if="filterKept">
          The batch has this filter now: its next refresh adds these samples.
        </template>
      </Message>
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
