<script setup>
import { ref, computed, useId } from 'vue'

import ContextMenu from 'primevue/contextmenu'

// A context menu whose disabled entries can say why: an entry, at any level,
// with `disabled` and a `disabledReason` shows the reason in a tooltip for the
// pointer, and as its description for a reader the tooltip never reaches.
const props = defineProps({
  model: { type: Array, default: () => [] }
})
defineEmits(['hide'])

const menu = ref()
defineExpose({
  show: (event) => menu.value?.show(event),
  hide: () => menu.value?.hide()
})

const idPrefix = useId()
const reasonId = (entry) => `${idPrefix}-${entry.label.toLowerCase().replace(/\W+/g, '-')}`
const reasonOf = (entry) => (entry.disabled && entry.disabledReason) || null
const flatten = (entries) => entries.flatMap((entry) => [entry, ...flatten(entry.items ?? [])])
const explained = computed(() => flatten(props.model).filter(reasonOf))

const pt = {
  item: ({ context }) =>
    reasonOf(context.item) ? { 'aria-describedby': reasonId(context.item) } : {}
}
</script>

<template>
  <ContextMenu ref="menu" :model="model" :pt="pt" @hide="$emit('hide')">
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
