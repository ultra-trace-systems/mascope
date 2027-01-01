<script setup>
/**
 * The environment registry, opened from Settings: the pane in a dialog.
 * Reads the registry each time it opens, so an environment another editor
 * added since shows.
 */
import { ref, watch } from 'vue'

import Dialog from 'primevue/dialog'
import Button from 'primevue/button'

import PaneEnvironments from '@/lib/panes/PaneEnvironments.vue'
import { useEnvironment } from '@/stores/data/modules/environment'

const visible = defineModel('visible')
const registry = useEnvironment()
const pane = ref(null)

watch(
  visible,
  (shown) => {
    if (shown) registry.load('dialog')
    else pane.value?.resetForm()
  },
  { immediate: true }
)
</script>

<template>
  <Dialog
    v-model:visible="visible"
    header="Environments"
    modal
    style="width: min(72rem, 95vw); height: 85vh"
    contentStyle="flex-grow: 1; display: flex; flex-flow: column; gap: var(--space-2); min-height: 0"
  >
    <PaneEnvironments ref="pane" />
    <menu class="close">
      <Button label="Close" @click="visible = false" />
    </menu>
  </Dialog>
</template>

<style scoped>
.close {
  display: flex;
  justify-content: flex-end;
  padding: 0;
  margin: 0;
}
</style>
