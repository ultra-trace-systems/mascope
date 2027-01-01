<script setup>
import { computed, ref, useId } from 'vue'

import ContextMenu from 'primevue/contextmenu'

import { useOpenMatch } from '@/lib/panes/PaneBrowserMatch/stores/openMatch.js'

import { OPEN_MATCH_ICON, OPEN_MATCH_LABEL } from './openMatch.js'

/**
 * A ledger row's context menu, in either scope. It holds one entry today,
 * *Open match* on a target row (MAS-713, decided in MAS-1772): the way into
 * the legacy Match view until the drawer and *Rate Match* have a home in the
 * assignment layout (MAS-1114). A row it has nothing for opens no menu, and
 * the browser's own is left alone.
 *
 * The scope's pane binds the table's `row-contextmenu` to `open`. The look up
 * the entry needs (the collections that hold the row's ion) runs before the
 * menu shows, so the entry the menu opens with is the one it offers: on, off
 * with the reason, or none at all for an ion in no collection of the batch.
 */
const props = defineProps({
  /** The ledger's scope, `sample` or `batch` (./scope.js). */
  scope: { type: String, required: true },
  /** Whether a target compound names a row: the scope's Targets chip's test. */
  hasTarget: { type: Function, required: true }
})

const openMatch = useOpenMatch()
const menu = ref(null)
// The row the menu is open on, or being opened on.
const row = ref(null)

const entries = computed(() => {
  if (!row.value) return []
  const entry = openMatch.entryFor(row.value, props.scope, props.hasTarget(row.value))
  if (!entry) return []
  return [
    {
      label: OPEN_MATCH_LABEL,
      icon: entry.pending ? 'pi pi-spin pi-spinner' : OPEN_MATCH_ICON,
      disabled: entry.disabled,
      disabledReason: entry.disabled ? entry.why : null,
      // PrimeVue's Enter key runs a disabled entry the pointer is on, and
      // `open` refuses an entry that is off.
      command: () => openMatch.open(entry)
    }
  ]
})

// Each right-click's number: the last one's menu is the one that shows.
let opening = 0

/**
 * Open the menu on the right-clicked row, where it has an entry for it.
 *
 * @param {{originalEvent: MouseEvent, data: Object}} event the table's
 *   `row-contextmenu` event
 */
async function open(event) {
  const data = event?.data
  if (!data || !props.hasTarget(data)) return
  // Now, before the look up: the browser's own menu opens on the event.
  event.originalEvent?.preventDefault()
  const ticket = ++opening
  row.value = data
  await openMatch.request(data, props.scope, true)
  // Another right-click took the menu meanwhile.
  if (ticket !== opening) return
  if (!entries.value.length) {
    row.value = null
    return
  }
  menu.value?.show(event.originalEvent)
}

// A disabled entry that says why: a tooltip for the pointer, and a description
// for a reader the tooltip never reaches (as SampleContextMenu.vue does).
const idPrefix = useId()
const reasonId = (entry) => `${idPrefix}-${entry.label.toLowerCase().replace(/\W+/g, '-')}`
const reasonOf = (entry) => (entry.disabled && entry.disabledReason) || null
const explained = computed(() => entries.value.filter(reasonOf))
const pt = {
  item: ({ context }) =>
    reasonOf(context.item) ? { 'aria-describedby': reasonId(context.item) } : {}
}

defineExpose({ open, row })
</script>

<template>
  <ContextMenu
    ref="menu"
    :model="entries"
    :pt="pt"
    data-testid="ledger-row-menu"
    @hide="row = null"
  >
    <template #itemicon="{ item, class: iconClass }">
      <span v-if="item.icon" :class="[iconClass, item.icon]" />
      <span
        v-if="reasonOf(item)"
        v-tooltip="reasonOf(item)"
        class="reason-target"
        data-testid="disabled-reason"
        @click.stop
      />
    </template>
  </ContextMenu>
  <span v-for="entry in explained" :key="entry.label" :id="reasonId(entry)" hidden>{{
    reasonOf(entry)
  }}</span>
</template>

<style scoped>
/* PrimeVue turns pointer events off on everything in a disabled entry, which
   would keep the tooltip from opening. The click this lets through is stopped
   on the element. */
.reason-target {
  position: absolute;
  inset: 0;
  pointer-events: auto;
  cursor: not-allowed;
}
</style>
