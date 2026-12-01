<script setup>
import { ref, computed, onMounted, useId } from 'vue'

import ContextMenu from 'primevue/contextmenu'

import { useSampleContextMenu } from './stores'

const contextMenu = useSampleContextMenu()

const contextMenuRef = ref()
onMounted(() => {
  contextMenu.ref = contextMenuRef.value
})

// A disabled entry that says why: a tooltip for the pointer, and a description
// for a reader the tooltip never reaches.
const idPrefix = useId()
const reasonId = (entry) => `${idPrefix}-${entry.label.toLowerCase().replace(/\W+/g, '-')}`
const reasonOf = (entry) => (entry.disabled && entry.disabledReason) || null
const explained = computed(() => contextMenu.entries.filter(reasonOf))

const pt = {
  item: ({ context }) =>
    reasonOf(context.item) ? { 'aria-describedby': reasonId(context.item) } : {}
}
</script>

<template>
  <ContextMenu ref="contextMenuRef" :model="contextMenu.entries" :pt="pt" @hide="contextMenu.clear">
    <!-- The icon's slot, since the one for a whole entry would drop the label
         id a submenu is named by. The target covers its entry's link, which
         PrimeVue positions. -->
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
  <!-- Outside the menu, so the reason does not join an entry's name. A hidden
       element still serves aria-describedby. -->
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
