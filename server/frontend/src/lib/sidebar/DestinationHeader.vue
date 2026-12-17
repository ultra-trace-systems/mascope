<script setup>
// The header row of a destination that fills the main area without a pane
// header of its own (Raw files): its icon and name, drawn as a pane's label
// is (BaseTabbedPanel), so each destination says what the page is the same
// way, the rail's highlighted icon aside.
import { computed } from 'vue'

import { destinationOf } from './destinations'

const props = defineProps({
  // A key of DESTINATIONS.
  destination: {
    type: String,
    required: true
  }
})

const entry = computed(() => destinationOf(props.destination))
</script>

<template>
  <h2 v-if="entry" class="destination-header">
    <span :class="['pi', 'ph', entry.icon]" aria-hidden="true" />
    {{ entry.label }}
  </h2>
</template>

<style scoped>
.destination-header {
  display: flex;
  flex-flow: row nowrap;
  align-items: center;
  gap: 0.5rem;
  margin: 0.6rem;
  height: var(--header-h);
  color: var(--p-primary-color);
  font-size: inherit;
  font-weight: bold;
}
</style>
