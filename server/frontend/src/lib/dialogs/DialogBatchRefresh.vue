<script setup>
// Refresh a batch from the filter it keeps (docs/dev/sample_filters_and_metadata.md,
// section 4.3): first what the refresh would do, then the refresh. The preview
// has three parts: the new samples the filter finds, which are added; the ones
// deleted from the batch, which stay out unless they are ticked; and the copies
// whose chemistry was corrected on the acquisition side since, which a refresh
// never changes.
import { computed, ref, watch } from 'vue'

import Button from 'primevue/button'
import Checkbox from 'primevue/checkbox'
import Message from 'primevue/message'
import ProgressSpinner from 'primevue/progressspinner'

import { getApiErrorMessage } from '@/api/utils'
import { BaseLoadError } from '@/lib/base'
import { FilterChips, sampleCount } from '@/lib/finder'
import { wallTime } from '@/lib/scope/window'
import { useOutline } from '@/lib/sidebar/useOutline'
import { useApp } from '@/stores'

import BaseFormDialog from './BaseFormDialog.vue'

const app = useApp()

const props = defineProps({
  /** The batch, as the batch list serves it. */
  batch: { type: Object, default: null }
})
const visible = defineModel('visible', { type: Boolean, default: false })

const preview = ref(null)
const loadError = ref(null)
const reInclude = ref([])
const saving = ref(false)
const error = ref(null)

let latest = 0
async function load() {
  const id = ++latest
  preview.value = null
  loadError.value = null
  reInclude.value = []
  error.value = null
  try {
    const answer = await app.data.batch.previewRefresh(props.batch)
    if (id === latest) preview.value = answer
  } catch (failure) {
    if (id === latest) loadError.value = failure
  }
}
watch(visible, (open) => {
  if (open) load()
})

const added = computed(() => preview.value?.new ?? null)
const excluded = computed(() => preview.value?.excluded ?? null)
const changed = computed(() => preview.value?.changed ?? [])

const day = (utc) => wallTime(Date.parse(utc)).slice(0, 10)
const spanOf = (part) => {
  if (!part?.datetime_utc_from) return null
  const [from, to] = [day(part.datetime_utc_from), day(part.datetime_utc_to)]
  return from === to ? from : `${from} to ${to}`
}
const startOf = (sample) => `${wallTime(Date.parse(sample.datetime_utc))} UTC`
// The preview lists the first of each kind, and counts them all.
const unlisted = (part) => part.count - part.samples.length

const allTicked = computed({
  get: () =>
    excluded.value.samples.length > 0 && reInclude.value.length === excluded.value.samples.length,
  set: (on) => {
    reInclude.value = on ? excluded.value.samples.map((sample) => sample.origin_key) : []
  }
})

const adding = computed(() => (added.value?.count ?? 0) + reInclude.value.length)
const verb = computed(() => (adding.value ? `Add ${sampleCount(adding.value)}` : 'Add samples'))
const invalidReason = computed(() => {
  if (saving.value) return 'Starting the refresh'
  if (!preview.value)
    return loadError.value ? 'The preview did not load' : 'Looking for new samples'
  return adding.value ? null : 'There is nothing new to add'
})

async function submit() {
  saving.value = true
  error.value = null
  try {
    await app.data.batch.refresh({
      sample_batch_id: props.batch.sample_batch_id,
      re_include: reInclude.value
    })
    visible.value = false
  } catch (failure) {
    error.value = getApiErrorMessage(failure, 'Could not refresh the batch.')
  }
  saving.value = false
}

// The filter is changed in the finder, where its samples are seen, and given
// back to the batch with *Add to the open batch*. So the batch is opened first:
// the right-click this dialog came from opens no batch.
function openInFinder() {
  app.data.finder.setFilter(preview.value.recipe.filter)
  visible.value = false
  useOutline().pick(props.batch)
  app.ui.destination.go('find-samples')
}
</script>

<template>
  <BaseFormDialog
    v-model:visible="visible"
    :header="`Refresh &quot;${batch?.sample_batch_name}&quot; from its filter`"
    :verb="verb"
    :disabled="invalidReason != null"
    :disabledReason="invalidReason"
    modal
    @submit="submit"
  >
    <BaseLoadError
      v-if="loadError"
      :error="loadError"
      fallback="Could not look for new samples."
      :onRetry="load"
    />
    <div v-else-if="!preview" class="waiting">
      <ProgressSpinner class="spinner" strokeWidth="6" aria-label="Looking for new samples" />
    </div>
    <div v-else class="refresh">
      <div class="recipe">
        <FilterChips :filter="preview.recipe.filter" />
        <Button
          label="Open in Find samples"
          icon="pi ph ph-magnifying-glass"
          size="small"
          severity="secondary"
          text
          @click="openInFinder"
        />
      </div>

      <section data-testid="refresh-new">
        <h4>
          {{ added.count ? `${sampleCount(added.count)} to add` : 'No new samples' }}
          <small v-if="spanOf(added)">{{ spanOf(added) }}</small>
        </h4>
        <ul v-if="added.count" class="samples">
          <li v-for="sample in added.samples" :key="sample.origin_key">
            <span class="name">{{ sample.sample_item_name }}</span>
            <span class="when">{{ startOf(sample) }}</span>
          </li>
          <li v-if="unlisted(added)" class="more">and {{ unlisted(added) }} more</li>
        </ul>
        <p v-else class="note">
          {{
            excluded.count
              ? 'The batch has the other samples its filter finds.'
              : 'The batch has every sample its filter finds.'
          }}
        </p>
      </section>

      <section v-if="excluded.count" data-testid="refresh-excluded">
        <h4>{{ sampleCount(excluded.count) }} left out</h4>
        <p class="note">
          They were deleted from this batch, so a refresh does not bring them back. Tick the ones to
          add again.
        </p>
        <ul class="samples">
          <li class="all">
            <Checkbox v-model="allTicked" binary inputId="refresh-all" />
            <label for="refresh-all">All of them</label>
          </li>
          <li v-for="sample in excluded.samples" :key="sample.origin_key">
            <Checkbox
              v-model="reInclude"
              :value="sample.origin_key"
              :inputId="`refresh-${sample.origin_key}`"
            />
            <label :for="`refresh-${sample.origin_key}`" class="name">{{
              sample.sample_item_name
            }}</label>
            <span class="when">{{ startOf(sample) }}</span>
          </li>
          <li v-if="unlisted(excluded)" class="more">and {{ unlisted(excluded) }} more</li>
        </ul>
      </section>

      <section v-if="changed.length" data-testid="refresh-changed">
        <h4>{{ sampleCount(changed.length) }} copied under another chemistry</h4>
        <p class="note">
          Their chemistry was corrected after they were copied. A refresh leaves them as they are.
          To replace one, delete it from the batch, then copy it in again from <b>Find samples</b>.
          Look for it there under its new chemistry.
        </p>
        <ul class="samples">
          <li v-for="sample in changed" :key="sample.sample_item_id">
            <span class="name">{{ sample.sample_item_name }}</span>
            <span class="when"
              >{{ sample.ionization_mode_name ?? 'No chemistry' }} →
              {{ sample.acquisition_ionization_mode_name ?? 'No chemistry' }}</span
            >
          </li>
        </ul>
      </section>

      <Message v-if="error" severity="error" data-testid="refresh-error">{{ error }}</Message>
    </div>
  </BaseFormDialog>
</template>

<style scoped>
.waiting {
  display: grid;
  place-items: center;
  padding: var(--space-4);
}
.spinner {
  width: 2rem;
  height: 2rem;
}
.refresh {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}
.recipe {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
}
.recipe > :last-child {
  flex: none;
}
h4 {
  margin: 0 0 var(--space-1);
  font-size: var(--text-base);
}
h4 small {
  font-weight: 400;
  color: var(--p-text-muted-color);
}
.note {
  margin: 0 0 var(--space-1);
  font-size: var(--text-sm);
  color: var(--p-text-muted-color);
}
/* Each list scrolls in itself, so a long one does not push the next away. */
.samples {
  margin: 0;
  padding: 0;
  list-style: none;
  max-height: 12rem;
  overflow-y: auto;
  border: 1px solid var(--p-content-border-color);
  border-radius: 6px;
}
.samples li {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-1) var(--space-2);
}
.samples label {
  color: inherit;
}
.samples li + li {
  border-top: 1px solid var(--p-content-border-color);
}
.name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.when {
  flex: none;
  font-size: var(--text-sm);
  color: var(--p-text-muted-color);
}
.more {
  color: var(--p-text-muted-color);
  font-size: var(--text-sm);
}
</style>
