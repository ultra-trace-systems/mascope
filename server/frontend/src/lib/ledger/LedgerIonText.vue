<script setup>
import { computed } from 'vue'

/**
 * The text of a ledger's Ion cell, in either scope: the ion, whole, with the
 * full ion as its hover. On a narrow ledger ./narrow.css caps it, and an ion
 * past the cap loses its middle: the head is cut with an ellipsis and the tail
 * stays, since an adduct and a charge stand at an ion's end.
 */
const props = defineProps({
  /** The ion, as the scope writes it: a mechanism or an ion formula. */
  text: { type: String, default: null }
})

// The characters kept at the end: `+H]+` and `+Br]-` with room to spare.
const TAIL = 6

const head = computed(() => (props.text ?? '').slice(0, -TAIL))
const tail = computed(() => (props.text ?? '').slice(-TAIL))
</script>

<template>
  <span class="ion-text" v-tooltip.top="text || null"
    ><span v-if="head" class="ion-head">{{ head }}</span
    ><span class="ion-tail">{{ tail }}</span></span
  >
</template>

<style scoped>
/* The app sets its font on every element, so the parts take the ion's own. */
.ion-head,
.ion-tail {
  font: inherit;
}
</style>
