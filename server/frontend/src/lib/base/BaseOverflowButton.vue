<script setup>
import { computed, useId } from 'vue'

import Button from 'primevue/button'

import { menuEventUnder } from '@/lib/menuEvent'

/**
 * The "..." that opens a context menu for whoever does not right-click: on a
 * node of the outline, beside the breadcrumb's batch, at the end of a table's
 * row and in a pane's header. It emits `menu` with an event placed under the
 * button, for the menu the right click opens: one menu, two ways in.
 *
 * In a table row or a tree node the press also moves the focus to that row or
 * node, where the arrow keys are: the menu gives it back there as it closes,
 * as it does when the keys opened it. Elsewhere the button keeps it.
 */
const props = defineProps({
  /** What the menu acts on: "batch Spring" is named "Actions for batch Spring". */
  subject: { type: String, required: true },
  /** Why the menu does not open now, or null: the button is off and says so. */
  blocked: { type: String, default: null },
  /**
   * Whether Tab stops on it. Not in a tree or a table, where the keys move
   * row by row and Shift+F10 opens the menu on the row.
   */
  tabbable: { type: Boolean, default: true }
})
const emit = defineEmits(['menu'])

const label = computed(() => `Actions for ${props.subject}`)
const reasonId = useId()

function press({ currentTarget: button }) {
  button.closest('tr, [role="treeitem"]')?.focus({ preventScroll: true })
  emit('menu', menuEventUnder(button))
}
</script>

<template>
  <!-- The tooltip is on the wrapper: a disabled button takes no hover. -->
  <span class="menu-button-wrap" v-tooltip.bottom="blocked ?? label" @click.stop @dblclick.stop>
    <Button
      class="menu-button"
      icon="pi ph ph-dots-three"
      text
      size="small"
      severity="secondary"
      aria-haspopup="menu"
      :aria-label="label"
      :aria-describedby="blocked ? reasonId : undefined"
      :disabled="Boolean(blocked)"
      :tabindex="tabbable ? undefined : -1"
      @click="press"
    />
    <span v-if="blocked" :id="reasonId" hidden>{{ blocked }}</span>
  </span>
</template>

<style scoped>
.menu-button-wrap {
  display: inline-flex;
  flex: 0 0 auto;
}
.menu-button.p-button {
  width: var(--menu-button-size, 1.75rem);
  height: var(--menu-button-size, 1.75rem);
  padding: 0;
}
/* Three dots at a button's own icon size and colour read as dust. */
.menu-button.p-button :deep(.p-button-icon) {
  color: var(--p-text-color);
  font-size: var(--text-lg);
}
.menu-button.p-button:disabled {
  pointer-events: none;
}
</style>
