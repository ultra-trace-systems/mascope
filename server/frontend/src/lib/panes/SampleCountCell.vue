<script setup>
import { computed } from 'vue'

import Button from 'primevue/button'

import { emptyReason, useSampleLinks } from '@/lib/sampleLinks'

// The Samples cell of a Raw files row (docs/dev/raw_file_sample_links.md,
// section 4.3): how many samples were made from the file that the person can
// open, and the count is the link to them. A click follows it without
// selecting the row, since the selection is what Process selected, Choose
// chemistry and the rest act on. A 0 is no link: it says why there is
// nothing to open.

const props = defineProps({
  // The row: a sample file with its `sample_item_count`.
  file: { type: Object, required: true }
})

const links = useSampleLinks()

const count = computed(() => props.file.sample_item_count)
const reason = computed(() => emptyReason(props.file))
const busy = computed(() => links.isBusy(props.file))

const label = computed(() =>
  count.value === 1
    ? `Open the sample of ${props.file.filename}`
    : `Open the ${count.value} samples of ${props.file.filename}`
)
const tooltip = computed(() =>
  count.value === 1 ? 'Open its sample' : `Open its ${count.value} samples`
)

const follow = (event) => {
  event.stopPropagation()
  links.openSamples(props.file)
}
</script>

<template>
  <Button
    v-if="count > 0"
    class="sample-count"
    :label="String(count)"
    :aria-label="label"
    v-tooltip.top="{ value: tooltip, showDelay: 300 }"
    :loading="busy"
    link
    size="small"
    @click="follow"
  />
  <!-- The reason is in the tooltip for the pointer, and beside the 0, out of
       sight, for a screen reader. -->
  <span v-else class="sample-count-zero" v-tooltip.top="{ value: reason, showDelay: 300 }"
    >0<span class="visually-hidden">: {{ reason }}</span></span
  >
</template>

<style scoped>
.sample-count {
  padding: 0 var(--space-1);
  font-size: inherit;
}

.sample-count-zero {
  padding: 0 var(--space-1);
  opacity: 0.5;
}

.visually-hidden {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
}
</style>
