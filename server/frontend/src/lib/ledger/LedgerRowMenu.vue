<script setup>
import { computed, ref } from 'vue'

import BaseContextMenu from '@/lib/base/BaseContextMenu.vue'
import { rowMenuEvent } from '@/lib/menuEvent'
import { useOpenMatch } from '@/lib/panes/PaneBrowserMatch/stores/openMatch.js'

import { OPEN_MATCH_ICON, OPEN_MATCH_LABEL, OPEN_MATCH_WHY } from './openMatch.js'

/**
 * A ledger row's context menu, in either scope. It holds one entry today,
 * *Open match* on a target row (MAS-713, decided in MAS-1772): the way into
 * the legacy Match view until the drawer and *Rate Match* have a home in the
 * assignment layout (MAS-1114). A row it has nothing for opens no menu, and
 * the browser's own is left alone.
 *
 * The scope's pane binds the table's `row-contextmenu` to `open`, and the "..."
 * at the end of a target row to `openFromButton`. The look up
 * the entry needs (the collections that hold the row's ion) runs before the
 * menu shows, so the entry the menu opens with is the one it offers: on, off
 * with the reason, or none at all for an ion in no collection of the batch. The
 * button was on screen and was pressed, so it always opens something: for such
 * an ion the entry, off, with the reason.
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
const fromButton = ref(false)

const entries = computed(() => {
  if (!row.value) return []
  const entry =
    openMatch.entryFor(row.value, props.scope, props.hasTarget(row.value)) ??
    (fromButton.value ? { disabled: true, why: OPEN_MATCH_WHY.noCollection } : null)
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
 * @param {boolean} [button] whether the row's "..." asks
 */
async function open(event, button = false) {
  const data = event?.data
  if (!data || !props.hasTarget(data)) return
  // Now, before the look up: the browser's own menu opens on the event.
  event.originalEvent?.preventDefault()
  const at = rowMenuEvent(event.originalEvent)
  const ticket = ++opening
  row.value = data
  fromButton.value = button
  await openMatch.request(data, props.scope, true)
  // Another right-click took the menu meanwhile.
  if (ticket !== opening) return
  if (!entries.value.length) {
    row.value = null
    return
  }
  menu.value?.show(at)
}

/** Open it from the row's "...", with the event the button hands over. */
const openFromButton = (data, originalEvent) => open({ data, originalEvent }, true)

defineExpose({ open, openFromButton, row })
</script>

<template>
  <BaseContextMenu ref="menu" :model="entries" data-testid="ledger-row-menu" @hide="row = null" />
</template>
