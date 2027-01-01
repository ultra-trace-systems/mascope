<script setup>
/**
 * The environment registry: what a sample was drawn from, each environment
 * joining the key a sample is tagged with to a chemistry context and to the
 * regimes whose reference lists it reads. One registry for the whole
 * deployment. Every signed-in user reads it; the global editor role or higher
 * adds, changes, retires, restores and deletes one (decision 14 of
 * docs/dev/sample_filters_and_metadata.md; docs/authorization.md).
 *
 * The server keeps an environment's meaning: its key never changes, and one
 * Mascope ships may be edited and retired but not deleted. The pane offers
 * only what the server takes, and shows the server's reason when it refuses
 * anyway.
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'

import Button from 'primevue/button'
import Checkbox from 'primevue/checkbox'
import Column from 'primevue/column'
import DataTable from 'primevue/datatable'
import InputText from 'primevue/inputtext'
import Message from 'primevue/message'
import Select from 'primevue/select'
import Tag from 'primevue/tag'
import ToggleSwitch from 'primevue/toggleswitch'

import { getApiErrorMessage } from '@/api/utils'
// From their files, not the base index: the index loads components that read
// the runtime config on import, which this pane (and its spec) need not pull in.
import BaseEmptyState from '@/lib/base/BaseEmptyState.vue'
import BaseLoadError from '@/lib/base/BaseLoadError.vue'
import { environmentBody, environmentForm, formProblem, keyFromLabel } from '@/lib/environments'
import { usePeakAssignParams } from '@/lib/peakAssignParams'
import { contextName } from '@/lib/peakAssignProfiles'
import { ROLES } from '@/lib/roles'
import { useAuth } from '@/stores/auth'
import { useEnvironment } from '@/stores/data/modules/environment'

const auth = useAuth()
const registry = useEnvironment()
// The shipped chemistry contexts, as the batch and dataset dialogs offer them.
const params = usePeakAssignParams()

const canEdit = computed(() => (auth.user?.role_id ?? 0) >= ROLES.editor)
const showRetired = ref(false)

const rows = computed(() =>
  showRetired.value ? registry.list : registry.list.filter((environment) => !environment.retired)
)
const retiredCount = computed(
  () => registry.list.filter((environment) => environment.retired).length
)

// The regimes an environment may name, `{key, description}` each.
const regimes = ref([])
const regimesError = ref(null)
const regimeOrder = computed(() => regimes.value.map((regime) => regime.key))
const regimeDescription = (key) =>
  regimes.value.find((regime) => regime.key === key)?.description ?? null

const loadRegimes = async () => {
  regimesError.value = null
  try {
    regimes.value = await registry.regimes()
  } catch (e) {
    regimesError.value = getApiErrorMessage(e, 'Could not load the regimes.')
  }
}

onMounted(() => {
  params.ensureLoaded()
  loadRegimes()
})

// The form: null when closed, else the environment being changed (or null
// for a new one) under `original`.
const editing = ref(null)
const form = reactive(environmentForm())
const keyTouched = ref(false)
const error = ref(null)
const busy = ref(false)
// The environment whose Delete was clicked once: a second click deletes it.
const confirmDelete = ref(null)

// Null names no context, as ChemistryContextSelect calls it. It is not the
// shipped identity context `none`, which the list offers as "No context".
const NOT_NAMED = { value: null, label: 'Not named' }

const contextOptions = computed(() => {
  const offered = params.presets.contexts.map((preset) => ({
    value: preset.name,
    label: contextName({ context: preset.name, context_label: preset.label })
  }))
  // A name the server no longer offers is still shown as what is stored.
  const stored = form.chemistryContext
  if (stored && !offered.some((option) => option.value === stored)) {
    offered.push({ value: stored, label: stored })
  }
  return [NOT_NAMED, ...offered]
})

const contextLabel = (name) => {
  if (!name) return ''
  const preset = params.presets.contexts.find((context) => context.name === name)
  return preset ? contextName({ context: preset.name, context_label: preset.label }) : name
}

const creating = computed(() => editing.value && !editing.value.original)
const original = computed(() => editing.value?.original ?? null)
const problem = computed(() => (editing.value ? formProblem(form, creating.value) : null))

const open = (environment = null) => {
  Object.assign(form, environmentForm(environment))
  keyTouched.value = false
  error.value = null
  editing.value = { original: environment }
}

const close = () => {
  editing.value = null
  error.value = null
}

// Suggest the key from the label until the key is typed by hand.
watch(
  () => form.label,
  (label) => {
    if (creating.value && !keyTouched.value) form.key = keyFromLabel(label)
  }
)

const run = async (action) => {
  busy.value = true
  error.value = null
  try {
    await action()
    return true
  } catch (e) {
    error.value = getApiErrorMessage(e, 'The registry did not take the change.')
    return false
  } finally {
    busy.value = false
  }
}

const save = async () => {
  if (problem.value) return
  const body = environmentBody(form, original.value, regimeOrder.value)
  const saved = await run(async () => {
    if (creating.value) await registry.create(body)
    else if (Object.keys(body).length) await registry.update(original.value.environment_id, body)
  })
  if (saved) {
    close()
    registry.load('saved')
  }
}

const setRetired = async (environment, retired) => {
  if (await run(() => registry.update(environment.environment_id, { retired }))) {
    registry.load(retired ? 'retired' : 'restored')
  }
}

const remove = async (environment) => {
  if (confirmDelete.value !== environment.environment_id) {
    confirmDelete.value = environment.environment_id
    return
  }
  confirmDelete.value = null
  if (await run(() => registry.delete(environment.environment_id))) {
    if (original.value?.environment_id === environment.environment_id) close()
    registry.load('deleted')
  }
}

defineExpose({ resetForm: close })
</script>

<template>
  <section class="pane-environments">
    <p class="intro">
      What a sample was drawn from. An environment names the chemistry context its samples are read
      under, and the regimes whose reference lists they are read against.
    </p>
    <menu class="toolbar">
      <div class="toggle">
        <ToggleSwitch v-model="showRetired" inputId="environments-show-retired" />
        <label for="environments-show-retired">
          Show retired<span v-if="retiredCount"> ({{ retiredCount }})</span>
        </label>
      </div>
      <Button
        v-if="canEdit"
        label="Add environment"
        icon="pi pi-plus"
        size="small"
        :disabled="busy"
        @click="open()"
      />
    </menu>

    <Message v-if="error && !editing" severity="error" class="error" closable>
      {{ error }}
    </Message>

    <BaseLoadError
      v-if="registry.error"
      :error="registry.error"
      fallback="Could not load the environments."
      :onRetry="() => registry.load('retry')"
    />
    <BaseEmptyState
      v-else-if="!rows.length && !registry.pending"
      icon="pi ph ph-tree-evergreen"
      title="No environments"
      :hint="canEdit ? 'Add one to say what a sample was drawn from.' : ''"
    />
    <DataTable
      v-else
      :value="rows"
      dataKey="environment_id"
      :loading="registry.pending"
      scrollable
      scrollHeight="flex"
      size="small"
      class="table"
    >
      <Column header="Environment">
        <template #body="{ data }">
          <div class="label">{{ data.label }}</div>
          <div class="key">{{ data.key }}</div>
        </template>
      </Column>
      <Column header="Chemistry context">
        <template #body="{ data }">{{ contextLabel(data.chemistry_context) }}</template>
      </Column>
      <Column header="Regimes">
        <template #body="{ data }">
          <ul class="regimes">
            <li
              v-for="regime in data.regimes"
              :key="regime"
              class="regime"
              v-tooltip.top="regimeDescription(regime)"
            >
              {{ regime }}
            </li>
          </ul>
        </template>
      </Column>
      <Column header="">
        <template #body="{ data }">
          <div class="tags">
            <Tag v-if="data.system" value="Mascope" severity="info" />
            <Tag v-if="data.retired" value="Retired" severity="warn" />
          </div>
        </template>
      </Column>
      <Column v-if="canEdit" header="" class="actions">
        <template #body="{ data }">
          <div class="row-actions">
            <Button
              icon="pi pi-pencil"
              text
              size="small"
              :aria-label="`Edit ${data.label}`"
              v-tooltip.left="'Edit'"
              :disabled="busy"
              @click="open(data)"
            />
            <Button
              :icon="data.retired ? 'pi pi-replay' : 'pi ph ph-archive'"
              text
              size="small"
              :aria-label="data.retired ? `Restore ${data.label}` : `Retire ${data.label}`"
              v-tooltip.left="data.retired ? 'Restore' : 'Retire'"
              :disabled="busy"
              @click="setRetired(data, !data.retired)"
            />
            <Button
              v-if="!data.system"
              :icon="confirmDelete === data.environment_id ? 'pi pi-check' : 'pi pi-trash'"
              text
              size="small"
              severity="danger"
              :aria-label="
                confirmDelete === data.environment_id
                  ? `Confirm delete ${data.label}`
                  : `Delete ${data.label}`
              "
              v-tooltip.left="
                confirmDelete === data.environment_id ? 'Click again to delete' : 'Delete'
              "
              :disabled="busy"
              @click="remove(data)"
            />
          </div>
        </template>
      </Column>
    </DataTable>

    <form v-if="editing" class="environment-form" @submit.prevent="save">
      <h3>{{ creating ? 'New environment' : `Edit ${original.label}` }}</h3>
      <div class="grid">
        <label for="environment-label">Label</label>
        <InputText id="environment-label" v-model="form.label" maxlength="128" />

        <label for="environment-key">Key</label>
        <div>
          <InputText
            id="environment-key"
            v-model="form.key"
            maxlength="64"
            :disabled="!creating"
            @input="keyTouched = true"
          />
          <small class="hint">
            {{
              creating
                ? 'The value a sample is tagged with. It cannot be changed later.'
                : 'A key never changes.'
            }}
          </small>
        </div>

        <label for="environment-context">Chemistry context</label>
        <div>
          <Select
            inputId="environment-context"
            v-model="form.chemistryContext"
            :options="contextOptions"
            optionLabel="label"
            optionValue="value"
            placeholder="Not named"
          />
          <small class="hint">The context its samples are read under, if one is named.</small>
        </div>

        <span id="environment-regimes">Regimes</span>
        <div role="group" aria-labelledby="environment-regimes">
          <Message v-if="regimesError" severity="error" class="error">{{ regimesError }}</Message>
          <div v-for="regime in regimes" :key="regime.key" class="regime-choice">
            <Checkbox
              v-model="form.regimes"
              :inputId="`environment-regime-${regime.key}`"
              :value="regime.key"
            />
            <label :for="`environment-regime-${regime.key}`">
              <span class="regime">{{ regime.key }}</span>
              <span class="regime-description">{{ regime.description }}</span>
            </label>
          </div>
          <small class="hint">The reference lists of these regimes are read for its samples.</small>
        </div>
      </div>
      <Message v-if="error" severity="error" class="error">{{ error }}</Message>
      <Message v-else-if="problem" severity="secondary" class="error">{{ problem }}</Message>
      <menu class="form-actions">
        <Button label="Cancel" severity="secondary" text :disabled="busy" @click="close" />
        <Button
          type="submit"
          :label="creating ? 'Add' : 'Save'"
          icon="pi pi-check"
          :disabled="busy || !!problem"
        />
      </menu>
    </form>
  </section>
</template>

<style scoped>
.pane-environments {
  display: flex;
  flex-flow: column;
  gap: var(--space-2);
  min-height: 0;
  flex: 1;
}

.intro {
  margin: 0;
  opacity: 0.7;
}

.toolbar,
.form-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding: 0;
  margin: 0;
}

.form-actions {
  justify-content: flex-end;
}

.toggle {
  display: flex;
  align-items: center;
  gap: var(--space-2);
}

.table {
  flex: 1;
  min-height: 12rem;
}

.label {
  font-weight: 600;
}

.key,
.regime {
  font-family: 'IBM Plex Mono', monospace;
  font-size: var(--text-sm);
}

.key {
  opacity: 0.6;
}

.regimes {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-1) var(--space-2);
  margin: 0;
  padding: 0;
  list-style: none;
}

.tags,
.row-actions {
  display: flex;
  gap: var(--space-1);
  justify-content: flex-end;
  white-space: nowrap;
}

.environment-form {
  border-top: 1px solid var(--p-content-border-color);
  padding-top: var(--space-2);

  h3 {
    margin: 0 0 var(--space-2);
  }
}

.grid {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: var(--space-2) var(--space-3);
  align-items: baseline;

  .p-inputtext,
  .p-select {
    width: 100%;
  }
}

.regime-choice {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  margin-bottom: var(--space-1);

  label {
    display: flex;
    gap: var(--space-2);
    align-items: baseline;
  }
}

.regime-description {
  opacity: 0.75;
}

.hint {
  display: block;
  opacity: 0.6;
  margin-top: var(--space-1);
}

.error {
  margin: var(--space-2) 0;
}
</style>
