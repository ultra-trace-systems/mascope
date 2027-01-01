<script setup>
import { ref, reactive, computed, watch } from 'vue'

import Popover from 'primevue/popover'
import FloatLabel from 'primevue/floatlabel'
import InputText from 'primevue/inputtext'
import Button from 'primevue/button'
import Select from 'primevue/select'
import { useConfirm } from 'primevue/useconfirm'

import { api } from '@/api'
import { isValidChemicalFormula, findCompoundByKey, findExistingCompound } from '@/lib/chem'
import { useApp } from '@/stores'

const confirm = useConfirm()
const app = useApp()

/**
 * Add a compound to a target collection: a formula, a name, and where a
 * reference list named the formula, its InChIKey.
 *
 * Two ways in. With its own + button (`trigger`, the default) it adds to the
 * collection open in the match tables or the one given. From a ledger row
 * (`trigger` off, opened with `show`) it adds to one of the batch's
 * collections (`batchId`), picked in the popover: a list-backed collection is
 * not offered, its membership is the list's and read-only.
 */
const props = defineProps({
  collection: {
    required: false,
    type: Object
  },
  formula: {
    required: false,
    type: String
  },
  /** The compound's name, where a list names the formula. */
  name: {
    type: String,
    default: null
  },
  /** The compound's InChIKey, where a list names the formula. */
  inchikey: {
    type: String,
    default: null
  },
  formulaEditable: {
    type: Boolean,
    default: true
  },
  /** Draw the + button that opens the popover; off, the caller calls `show`. */
  trigger: {
    type: Boolean,
    default: true
  },
  /** The batch whose collections the popover offers as the destination. */
  batchId: {
    type: String,
    default: null
  }
})

const popover = ref()

const existingCompoundName = ref(null)

const input = reactive({
  target_compound_formula: props.formula ?? '',
  target_compound_name: props.name ?? existingCompoundName.value ?? null,
  inchikey: props.inchikey ?? null
})

// The destination, when the popover offers the batch's collections: the
// choices, the one picked and its detail read (its compounds, which an update
// names in full, and how many batches use it).
const destinations = ref([])
const destinationId = ref(null)
const destination = ref(null)
const destinationsLoading = ref(false)
const picking = computed(() => Boolean(props.batchId))

const targetCollection = computed(() =>
  picking.value ? destination.value : (app.data.target.collection.detailed ?? props.collection)
)
const targetCompounds = computed(
  () =>
    (picking.value
      ? destination.value?.target_compounds
      : app.data.target.collection.detailed?.target_compounds) ?? []
)

/**
 * The batch's collections a compound can be added to: every one but the
 * list-backed, whose membership only the list's version sets.
 *
 * @param {Array<object>} collections - the batch's collections
 * @returns {Array<object>}
 */
const addableCollections = (collections) =>
  (collections ?? []).filter((collection) => !collection?.reference_source_name)

const loadDestinations = async () => {
  destinationsLoading.value = true
  try {
    const response = await api.http.get(`/sample/batches/${props.batchId}/targets`, {
      use: 'read',
      type: 'read_batch_collections'
    })
    destinations.value = addableCollections(response?.target_collections)
  } catch {
    destinations.value = []
  } finally {
    destinationsLoading.value = false
  }
  const ids = destinations.value.map(({ target_collection_id }) => target_collection_id)
  // Keep the pick across openings while the batch still offers it; else the
  // collection open in the match tables, else the first.
  const focusedId = app.data.match.collection.focused?.target_collection_id
  await readDestination(
    ids.includes(destinationId.value)
      ? destinationId.value
      : ids.includes(focusedId)
        ? focusedId
        : (ids[0] ?? null)
  )
}

// Read the picked collection's detail afresh on every pick and every opening:
// an add made since changed its compounds.
const readDestination = async (id) => {
  destinationId.value = id
  destination.value = null
  if (!id) return
  try {
    const detail = await app.data.target.collection.read(id)
    if (destinationId.value === id) destination.value = detail
  } catch {
    if (destinationId.value === id) destination.value = null
  }
}

const resetInput = () => {
  Object.assign(input, {
    target_compound_formula: props.formula ?? '',
    target_compound_name: props.name ?? null,
    inchikey: props.inchikey ?? null
  })
}

/**
 * Open the popover at an event's target, filled from the props as they are
 * now: a row sets them just before.
 *
 * @param {Event} event
 * @param {Element} [target] - where to point, when not the event's target
 */
const show = (event, target) => {
  resetInput()
  // The same compound may be found again, which the watch would not see.
  fillName(existingCompound.value)
  if (picking.value) loadDestinations()
  popover.value.show(event, target ?? undefined)
}

defineExpose({ show })

// Check for existing compound based on input. The quick path asks for a
// formula and a name only; the CAS number and the structure are set in
// Edit compound. With an InChIKey a list gave, the compound of that key, or
// a keyless one of the same name and formula, as the backend matches it
// (isomers of one formula stay apart); without one, the CAS-or-formula match.
const existingCompound = computed(() => {
  const search = {
    target_compound_formula: input.target_compound_formula,
    target_compound_name: input.target_compound_name,
    inchikey: input.inchikey
  }
  return input.inchikey?.trim()
    ? findCompoundByKey(app.data.target.compound.list, search)
    : findExistingCompound(app.data.target.compound.list, search)
})

// Check if existing compound is already in collection
const alreadyInCollection = computed(
  () =>
    existingCompound.value &&
    targetCompounds.value.some(
      (comp) => comp.target_compound_id === existingCompound.value.target_compound_id
    )
)

// Auto-populate name field when existing compound is found
// Prefer a compound with a name over one without. A compound found by its
// InChIKey keeps its own name, or the name the list gave: another compound of
// the formula may be an isomer.
const fillName = (compound) => {
  if (!compound) return

  if (input.inchikey) {
    if (compound.target_compound_name?.trim()) {
      input.target_compound_name = compound.target_compound_name
    }
    return
  }
  const existing = app.data.target.compound.list.filter(
    ({ target_compound_formula }) => target_compound_formula === compound.target_compound_formula
  )
  const compoundWithName = existing.find((comp) => comp.target_compound_name?.trim()) ?? compound
  if (compoundWithName) {
    input.target_compound_name = compoundWithName.target_compound_name
  }
}
watch(() => existingCompound.value, fillName, { immediate: true })

// UI status and button configuration
const buttonConfig = computed(() => {
  if (picking.value && !targetCollection.value) {
    return {
      label: 'Add',
      severity: undefined,
      tooltip: destinationId.value
        ? 'Reading the collection'
        : 'Pick a collection of the batch to add the compound to'
    }
  }
  if (!input.target_compound_formula.trim()) {
    return {
      label: 'Add',
      severity: undefined,
      tooltip: 'Enter formula to add compound'
    }
  }
  if (invalidFormula.value) {
    return {
      label: `Add compound`,
      tooltip: 'Invalid chemical formula'
    }
  }
  if (alreadyInCollection.value) {
    return {
      label: 'Add',
      tooltip: 'Compound is already in collection'
    }
  }
  if (existingCompound.value) {
    return {
      label: 'Add',
      severity: 'info',
      tooltip: 'Add existing compound'
    }
  }
  return {
    label: 'Create',
    severity: 'primary',
    tooltip: 'Create new compound'
  }
})

const addCompound = async () => {
  const common = {
    target_collection_id: targetCollection.value.target_collection_id,
    target_collection_name: targetCollection.value.target_collection_name,
    target_collection_type: targetCollection.value.target_collection_type
  }
  if (existingCompound.value) {
    await app.data.target.collection.update({
      ...common,
      target_compound_ids: [
        ...new Set([
          ...targetCompounds.value.map(({ target_compound_id }) => target_compound_id),
          existingCompound.value.target_compound_id
        ])
      ]
    })
  } else {
    await app.data.target.collection.update({
      ...common,
      target_compound_ids: targetCompounds.value.map(
        ({ target_compound_id }) => target_compound_id
      ),
      target_compounds_create: [
        {
          target_compound_formula: input.target_compound_formula.trim(),
          target_compound_name: input.target_compound_name?.trim(),
          ...(input.inchikey?.trim() ? { inchikey: input.inchikey.trim() } : {})
        }
      ]
    })
  }
  // Refresh matches for focused sample
  if (app.data.sample.focusedId) {
    app.data.sample.rematch(app.data.sample.focused)
  }
  // Clear form
  Object.assign(input, {
    target_compound_formula: '',
    target_compound_name: null,
    inchikey: null
  })

  popover.value.hide()
}

const confirmation = async () => {
  const batchCount =
    (picking.value ? destination.value : app.data.target.collection.detailed)
      ?.sample_batches_count ?? 0
  const isCalibrants = targetCollection.value?.target_collection_type === 'CALIBRANTS'
  if (isCalibrants) {
    confirm.require({
      icon: 'pi pi-exclamation-triangle',
      header: 'Edit calibration collection',
      message:
        'Adding a compound to a calibration collection affects how associated samples are calibrated. ' +
        'Are you sure you want to proceed?',
      accept: addCompound,
      acceptProps: {
        icon: 'pi pi-plus',
        label: 'Add',
        severity: 'warn'
      },
      rejectProps: {
        icon: 'pi pi-times',
        label: 'Cancel',
        severity: 'secondary'
      }
    })
  } else if (batchCount > 1) {
    confirm.require({
      icon: 'pi pi-exclamation-triangle',
      header: `Add compound to ${batchCount} batches`,
      message: `Are you sure you want to add compound ${input.target_compound_formula.trim()} to a collection used in ${batchCount} batches?`,
      accept: addCompound,
      acceptProps: {
        icon: 'pi pi-plus',
        label: 'Add'
      },
      rejectProps: {
        icon: 'pi pi-times',
        label: 'Cancel',
        severity: 'secondary'
      }
    })
  } else {
    addCompound()
  }
}

const invalidFormula = computed(
  () =>
    input.target_compound_formula.length > 0 &&
    !isValidChemicalFormula(input.target_compound_formula)
)
const plusButtonDisabled = computed(() => !props.collection && !app.data.match.collection.focused)
const addButtonDisabled = computed(
  () =>
    !targetCollection.value ||
    !input.target_compound_formula.trim() ||
    invalidFormula.value ||
    alreadyInCollection.value
)
</script>

<template>
  <Button
    v-if="trigger"
    icon="pi pi-plus"
    text
    size="small"
    @click="
      (event) => {
        event.stopPropagation()
        popover.toggle(event)
      }
    "
    v-tooltip.left="
      plusButtonDisabled
        ? 'Open a target collection to add a compound'
        : `Add compound to ${targetCollection?.target_collection_name ?? 'selected collection'}`
    "
    :disabled="plusButtonDisabled"
  />
  <Popover ref="popover" aria-label="Add compound to a collection">
    <div class="col" style="gap: 0rem">
      <template v-if="picking">
        <h4 style="margin: var(--space-3) 0">Add to collection</h4>
        <FloatLabel style="margin: var(--space-3) 0">
          <Select
            inputId="add-compound-collection"
            :modelValue="destinationId"
            :options="destinations"
            optionLabel="target_collection_name"
            optionValue="target_collection_id"
            :loading="destinationsLoading"
            :emptyMessage="'The batch has no collection a compound can be added to'"
            style="width: 100%"
            data-testid="add-compound-collection"
            @update:modelValue="readDestination"
          />
          <label for="add-compound-collection"> Collection </label>
        </FloatLabel>
      </template>
      <h4 v-else style="margin: var(--space-3) 0">
        Add compound to '{{ targetCollection?.target_collection_name ?? 'selected collection' }}'
      </h4>
      <FloatLabel style="margin: var(--space-3) 0">
        <InputText
          id="add-compound-formula"
          v-model="input.target_compound_formula"
          :invalid="input.target_compound_formula.length > 0 && invalidFormula"
          required
          autofocus="true"
          :disabled="!props.formulaEditable"
        />
        <label for="add-compound-formula"> Formula </label>
      </FloatLabel>
      <FloatLabel style="margin: var(--space-3) 0">
        <InputText
          id="add-compound-name"
          v-model="input.target_compound_name"
          :disabled="Boolean(existingCompound)"
        />
        <label for="add-compound-name"> Name </label>
      </FloatLabel>
      <!-- The structure a list gave, kept with the compound it creates. -->
      <FloatLabel v-if="input.inchikey" style="margin: var(--space-3) 0">
        <InputText id="add-compound-inchikey" v-model="input.inchikey" disabled />
        <label for="add-compound-inchikey"> InChIKey </label>
      </FloatLabel>
      <Button
        :label="buttonConfig?.label ?? 'Add'"
        icon="pi pi-plus"
        style="width: 100%"
        @click="confirmation"
        :disabled="addButtonDisabled"
        :severity="buttonConfig?.severity ?? 'primary'"
        v-tooltip="buttonConfig?.tooltip ?? 'Add compound'"
      />
    </div>
  </Popover>
</template>
