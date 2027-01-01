<script setup>
/**
 *  Dialog for managing ionization modes and mechanisms
 *
 *  Allows adding and removing modes and mechanisms in separate tabs.
 */
import { watch, ref } from 'vue'

import Dialog from 'primevue/dialog'
import Button from 'primevue/button'
import Tabs from 'primevue/tabs'
import TabList from 'primevue/tablist'
import Tab from 'primevue/tab'
import TabPanels from 'primevue/tabpanels'
import TabPanel from 'primevue/tabpanel'

import PaneIonizationMechanism from '@/lib/panes/PaneIonizationMechanism.vue'
import PaneIonizationMode from '@/lib/panes/PaneIonizationMode.vue'

import { useApp } from '@/stores'

const app = useApp()

const visible = defineModel('visible')
const tab = ref('modes') // Default to modes tab
const layer = 'dialog_ionization' // Help-mode layer for dialog
const modesPaneRef = ref(null)
const mechanismsPaneRef = ref(null)

// reset when modal closed/opened
watch(visible, () => {
  if (modesPaneRef.value) {
    modesPaneRef.value.resetFields()
  }
  if (mechanismsPaneRef.value) {
    mechanismsPaneRef.value.resetFields()
  }
  // Reset to default tab when dialog opens
  if (visible.value) {
    tab.value = 'modes'
    app.ui.help.set(layer)
  } else {
    app.ui.help.set(null)
  }
})
</script>

<template>
  <Dialog
    v-model:visible="visible"
    header="Edit Ionization Settings"
    modal
    style="max-width: 80vw; height: 85vh"
    contentStyle="flex-grow: 1; display: flex; flex-flow: column; gap: 0.5rem; justify-content: space-between"
  >
    <Tabs v-model:value="tab" class="fill">
      <TabList>
        <Tab
          value="modes"
          :pt="
            app.ui.help.bottom_start(
              `
                <h1>Ionization Modes</h1>

                <p>
                  Define ionization modes, so that files are processed to match
                  the experimental setup.
                </p>
                <p>
                  An ionization mode consists of the applicable ionization mechanisms, mass calibration
                  compounds and default targets used for monitoring instrument performance.
                </p>
                <p>
                  For a file to be processed automatically when it is uploaded, its filename must
                  contain the token of an ionization mode configured here.
                </p>
          `,
              { layer, doc: app.ui.help.docUrl('guides/import-files/#set-up-ionization-modes') }
            )
          "
        >
          Ionization Modes
        </Tab>
        <Tab
          value="mechanisms"
          :pt="
            app.ui.help.bottom_start(
              `
                <h1>Ionization Mechanisms</h1>
                <p>
                  Define ionization mechanisms used in ionization modes.
                  The mechanism defines how neutral compounds are ionized to
                  form ions detected by the mass spectrometer.
                </p>
                <p>
                  A mechanism is written in the standard adduct notation: what is
                  added to or removed from the molecule <code>M</code>, inside the
                  brackets, and the charge of the ion after them.
                </p>
                <ul>
                  <li><code>[M+H]+</code> &mdash; protonation (positive)</li>
                  <li><code>[M-H]-</code> &mdash; deprotonation (negative)</li>
                  <li><code>[M+Br]-</code> &mdash; bromide adduct (negative)</li>
                  <li>
                    <code>[M-H]+</code> &mdash; hydride abstraction (positive)
                  </li>
                  <li>
                    <code>[M+CH4N2O+H]+</code> &mdash; a urea cluster, one term
                    per species added, saved in alphabetical order (positive)
                  </li>
                  <li>
                    <code>[M]+.</code> or <code>[M]-.</code> &mdash; electron
                    transfer, the dot marking the radical ion
                  </li>
                </ul>
          `,
              { layer, doc: app.ui.help.docUrl('concepts/#ionization-modes-and-mechanisms') }
            )
          "
          >Ionization Mechanisms</Tab
        >
      </TabList>
      <TabPanels class="fill panels">
        <TabPanel value="modes" class="fill">
          <PaneIonizationMode ref="modesPaneRef" />
        </TabPanel>

        <TabPanel value="mechanisms" class="fill">
          <PaneIonizationMechanism ref="mechanismsPaneRef" />
        </TabPanel>
      </TabPanels>
    </Tabs>

    <menu>
      <Button label="Close" @click="visible = false" />
    </menu>
  </Dialog>
</template>

<style scoped>
/* The dialog is a fixed height; the tabs take what the Close menu leaves, and
   each pane fills its panel, its table scrolling within it. The panel scrolls
   only should the content around a table not leave it room. */
.fill,
.panels > :deep(.fill) {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-flow: column;
}

/* A tab panel is not given this component's scope, hence the :deep above */
.panels {
  overflow-y: auto;
}
</style>
