<script setup>
// A button of the finder that says why it is off: in a tooltip on a wrapper,
// since a disabled button gets no hover, and as its accessible description
// (docs/dev/frontend_design_system.md, section 7).
import { useId } from 'vue'

import Button from 'primevue/button'

defineOptions({ inheritAttrs: false })
defineProps({
  label: { type: String, required: true },
  /** Why it is off, or null where it is on. */
  reason: { type: String, default: null }
})
const emit = defineEmits(['click'])
const reasonId = useId()
</script>

<template>
  <span class="action" v-tooltip.bottom="reason ?? ''">
    <Button
      v-bind="$attrs"
      :label="label"
      size="small"
      :disabled="reason != null"
      :aria-describedby="reason ? reasonId : undefined"
      @click="emit('click')"
    />
    <span v-if="reason" :id="reasonId" hidden>{{ reason }}</span>
  </span>
</template>

<style scoped>
.action {
  display: inline-flex;
}
</style>
