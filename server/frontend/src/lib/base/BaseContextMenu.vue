<script setup>
import { computed, ref, useId } from 'vue'

import ContextMenu from 'primevue/contextmenu'

/**
 * A context menu, PrimeVue's with what its entries may say beside their name:
 *
 * - `description`, one line under the label: what the action does, where the
 *   name alone leaves a question (lib/processActions.js);
 * - `disabledReason`, for an entry that is off: a tooltip for the pointer.
 *
 * Both are the entry's description for a reader that sees neither. When the
 * menu closes with the focus still in it (an entry chosen, Escape), the focus
 * goes back to what had it, so the keys go on from the row or node the menu
 * was opened on.
 *
 * Stands in for `primevue/contextmenu`: `show`, `hide` and `toggle` take the
 * event, and `hide` is emitted once it has closed.
 */
defineOptions({ inheritAttrs: false })
const props = defineProps({
  /** The entries, PrimeVue's menu model with the two fields above. */
  model: { type: Array, required: true }
})
defineEmits(['hide'])

const menu = ref(null)

const idPrefix = useId()
const textId = (entry) => `${idPrefix}-${entry.label.toLowerCase().replace(/\W+/g, '-')}`
const reasonOf = (entry) => (entry.disabled && entry.disabledReason) || null
const textOf = (entry) => [entry.description, reasonOf(entry)].filter(Boolean).join('. ')
const flat = (entries) => entries.flatMap((entry) => [entry, ...flat(entry.items ?? [])])
const explained = computed(() => flat(props.model).filter((entry) => entry.label && textOf(entry)))

const pt = {
  item: ({ context }) =>
    textOf(context.item) ? { 'aria-describedby': textId(context.item) } : undefined,
  itemLabel: ({ context }) =>
    context.item.description ? { 'data-description': context.item.description } : undefined
}

// The element the focus goes back to, and whether the menu has it now.
let opener = null
const holdsFocus = () =>
  Boolean(menu.value?.container?.contains?.(document.activeElement) && document.activeElement)
function show(event) {
  if (!holdsFocus()) opener = document.activeElement
  menu.value?.show(event)
}
// Before the menu goes, not after: an entry's dialog takes the focus from
// there, and gives it back there.
function giveFocusBack() {
  if (holdsFocus()) opener?.focus?.({ preventScroll: true })
  opener = null
}
const hide = () => menu.value?.hide()
const toggle = (event) => (menu.value?.visible ? hide() : show(event))

defineExpose({ show, hide, toggle })
</script>

<template>
  <ContextMenu
    v-bind="$attrs"
    ref="menu"
    class="base-context-menu"
    :model="model"
    :pt="pt"
    @before-hide="giveFocusBack"
    @hide="$emit('hide')"
  >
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
  <!-- Outside the menu, so the text does not join an entry's name. A hidden
       element still serves aria-describedby. -->
  <span v-for="entry in explained" :key="entry.label" :id="textId(entry)" hidden>{{
    textOf(entry)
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

<!-- The menu is teleported to the body, and its labels are PrimeVue's own. -->
<style>
.base-context-menu [data-description]::after {
  content: attr(data-description);
  display: block;
  margin-top: var(--space-1);
  font-size: var(--text-sm);
  color: var(--p-text-muted-color);
  white-space: nowrap;
}
</style>
