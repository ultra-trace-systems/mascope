<script setup>
import { computed, inject } from 'vue'

import Chip from 'primevue/chip'

import { useApp } from '@/stores'

const app = useApp()

const active = computed(() => app.data.match.collection.focused)

const clear = () => {
  app.data.match.ion.unfocus()
  app.data.match.collection.unfocus()
}

const register = inject('register-filter')
register({
  clear,
  active
})

// The chip says what the top bar's breadcrumb does not: which of the
// collection's ions are selected for the Batch chart. The collection and the
// ion whose match is open are the breadcrumb's (MAS-155); the tooltip still
// spells the whole of it.
const label = computed(() => {
  const collectionLabel = app.data.match.collection.focused?.target_collection_name
  const compoundName = app.data.match.ion.focused?.target_compound_name
  const compoundLabel =
    compoundName && compoundName.length > 0
      ? compoundName
      : app.data.match.ion.focused?.target_compound_formula
  const ionLabel = app.data.match.ion.focused?.target_ion_formula
  const ionCount = app.data.match.ion.selected.length
  if (ionCount == 1 && compoundLabel && ionLabel) {
    return {
      short: `${compoundLabel} ❯ ${ionLabel}`,
      full: `Target Ion:
             ${collectionLabel} ❯ ${compoundLabel} ❯ ${ionLabel}`
    }
  }
  const ionsLabel = `${ionCount} ion${ionCount === 1 ? '' : 's'} selected`
  return {
    short: ionsLabel,
    full: `Target Collection:
             ${collectionLabel} ❯ ${ionsLabel}`
  }
})
</script>

<template>
  <Chip
    v-if="active"
    icon="pi pi-bullseye"
    :label="label.short"
    v-tooltip.bottom="label.full"
    removable
    @remove="clear()"
  />
</template>
