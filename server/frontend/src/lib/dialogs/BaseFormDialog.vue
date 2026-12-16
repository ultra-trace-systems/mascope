<script setup>
// The one grammar of a form dialog (docs/dev/frontend_design_system.md,
// section 6): a header naming verb and object, the form in the default slot,
// and a footer that stays put while the form scrolls, holding a secondary
// text "Cancel" and the one primary verb, neither with an icon. The width
// comes from `size`, the height from the content: no minimum, so a form of
// two fields is a dialog of two fields.
//
// Every other Dialog attribute (modal, contentStyle, appendTo) falls through
// to PrimeVue's Dialog, the root element.
import { computed } from 'vue'

import Dialog from 'primevue/dialog'
import Button from 'primevue/button'

const visible = defineModel('visible', { type: Boolean, default: false })

const props = defineProps({
  header: {
    type: String,
    default: null
  },
  // The primary button's label: the verb that names the result (Create,
  // Save, Apply, Delete). Null leaves the footer with Cancel alone, for a
  // dialog that has only something to say.
  verb: {
    type: String,
    default: null
  },
  // sm 480px, md 720px, lg as wide as the content, up to 95vw.
  size: {
    type: String,
    default: 'md',
    validator: (value) => ['sm', 'md', 'lg'].includes(value)
  },
  disabled: {
    type: Boolean,
    default: false
  },
  // Why the primary is disabled, shown in a tooltip over it.
  disabledReason: {
    type: String,
    default: null
  },
  // A destructive verb (Delete) takes the danger severity.
  danger: {
    type: Boolean,
    default: false
  }
})

const emit = defineEmits(['submit'])

const WIDTHS = { sm: '480px', md: '720px' }
const style = computed(() => ({
  width: WIDTHS[props.size] ?? 'auto',
  maxWidth: '95vw'
}))

// A disabled button takes no pointer events, so the tooltip sits on a span
// around it that does.
const reason = computed(() => (props.disabled && props.disabledReason) || null)
</script>

<template>
  <Dialog v-model:visible="visible" :header="header" :style="style" class="base-form-dialog">
    <slot />
    <template #footer>
      <menu>
        <Button label="Cancel" severity="secondary" text @click="visible = false" />
        <span
          v-if="verb"
          v-tooltip.top="reason"
          :tabindex="reason ? 0 : undefined"
          class="primary-wrap"
          data-testid="form-dialog-primary"
        >
          <Button
            :label="verb"
            :severity="danger ? 'danger' : undefined"
            :disabled="disabled"
            @click="emit('submit')"
          />
        </span>
      </menu>
    </template>
  </Dialog>
</template>

<style scoped>
.primary-wrap {
  display: inline-flex;
  pointer-events: auto;
}
</style>
