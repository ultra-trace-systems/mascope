<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import Splitter from 'primevue/splitter'
import SplitterPanel from 'primevue/splitterpanel'
import Panel from 'primevue/panel'
import Tabs from 'primevue/tabs'
import TabList from 'primevue/tablist'
import Tab from 'primevue/tab'
import TabPanels from 'primevue/tabpanels'
import TabPanel from 'primevue/tabpanel'

import { ToolbarAppFilters } from '@/lib/toolbars'
import { peakAssignmentEnabled } from '@/lib/features'
import {
  PaneProgress,
  PaneBrowserSample,
  PaneBrowserMatch,
  PaneDetail,
  PaneTabMatch,
  PaneTabAcquisitions,
  PaneFindSamples,
  PaneRecent,
  PaneTabSample,
  PaneTabBatch,
  SampleStrip
} from '@/lib/panes'
import { AppSidebar, MainAreaEmpty } from '@/lib/sidebar'
import { ScopeStrip } from '@/lib/scope'
import { HelpPopover } from '@/lib/help'

import { useApp } from '@/stores'

const app = useApp()

// What the main area shows: a destination of the sidebar (Raw files, Find
// samples, Recent), or the open batch. Raw files stays mounted while hidden,
// as it did as a tab: its list and its upload keep their state, and it is told
// when it is on screen. The finder's state is its store's, so it is mounted
// only while it is open.
//
// The open batch is one of two layouts. With peak assignment on it is the
// chemistry-first main area (MAS-713, docs/dev/ux_review_2026_10.md, M8),
// three columns with no tabs: the sample strip, the ledger, the detail. With
// it off it is the targeted layout as it always was, frozen by decision D2:
// the sample table over the target browser, beside the chart tabs.
const destination = computed(() => app.ui.destination.active)
const batchView = computed(() => !destination.value && Boolean(app.data.batch.focused))

// The splitter between the two columns, whichever layout it is in. The split
// store sizes it from its width, which changes with the window, the sidebar
// and the sample strip, and is none while no batch is open. PrimeVue reads the
// panels' sizes only as it mounts, so a new default is put in place here.
const columnSplit = peakAssignmentEnabled ? 'main' : 'columns'
const columnSplitter = ref(null)
let widthObserver = null
onMounted(() => {
  widthObserver = new ResizeObserver(([entry]) =>
    app.ui.split.fit(columnSplit, entry.contentRect.width)
  )
  widthObserver.observe(columnSplitter.value.$el)
})
onBeforeUnmount(() => widthObserver?.disconnect())
watch(
  () => app.ui.split[columnSplit],
  () => columnSplitter.value?.resetState(),
  { flush: 'post' }
)

// A disabled tab keeps its pointer events (see the style below) so that its
// tooltip can say what enables it. PrimeVue's Tab would still take the click
// and the Enter it was never meant to get, so both are stopped on the way in,
// at the tab list, before they reach it - and the mousedown, which is what
// would focus the tab. Only the keys that activate a tab are stopped: a tab
// can hold focus as it becomes disabled, and swallowing Tab there would keep
// the focus in the tab list.
const ACTIVATION_KEYS = ['Enter', 'NumpadEnter', 'Space']
const guardDisabledTab = (event) => {
  if (event.type === 'keydown' && !ACTIVATION_KEYS.includes(event.code)) return
  if (event.target?.closest?.('[data-p-disabled="true"]')) {
    event.stopPropagation()
    event.preventDefault()
  }
}

// `reason` is what a disabled tab says: what would enable it. In a tooltip
// for the pointer, and as the tab's accessible description for everyone else.
const reasonId = (tab) => `tab-reason-${(tab.value ?? tab.label).toLowerCase()}`
const tabs = computed(() => [
  {
    label: 'Batch',
    icon: 'pi pi-hashtag',
    disabled: !app.data.batch.focused || app.data.sample.list.length === 0,
    reason: 'Open a batch with samples',
    doc: app.ui.help.docUrl('guides/target-collections/#read-the-results'),
    help: `
      <h1>Batch View</h1>

      <p>
        Visualize the currently selected batch. Select a target 
        collection to view the matches found in each sample in the batch.
      </p>

      <p>
        Each ion is drawn as a square: <b>filled</b> where it is a probable match
        in at least one sample, <b>open</b> where its best match is possible or below.
      </p>

      <p>
        Drag with mouse to zoom in, or pick the Select-tool to select samples by
        dragging instead. Chart tools are available at top-right. Double click to reset zoom.
      </p>  

      <p>Click on a data point to visualize the corresponding Match.</p>

      <p>
        Chart settings (top-left) allow you to select the x-axis dimension, y-axis scaling etc.
      </p>
    `
  },
  {
    label: 'Sample',
    icon: 'pi pi-chart-bar',
    disabled: !app.data.sample.focused,
    reason: 'Select a sample',
    doc: app.ui.help.docUrl('how-it-works/peak-detection/'),
    help: `
      <h1>Sample View</h1>

      <p>Visualize the selected sample's spectrum and peaks.</p>

      <p>Assign elemental composition to detected peaks and add them to a target collection.</p>
    `
  },
  // The Match tab: the targeted workflow's per-ion view, the only home of the
  // match-parameter drawer and the Rate Match action (see
  // docs/dev/peak_assignment_frontend.md, F6 / issue #1736). The tab stays
  // enabled only once an ion is visualized.
  {
    label: 'Match',
    // Internal tab value stays 'match' to match the TabPanel value and
    // the existing app.ui.tab.active === 'match' callers.
    value: 'match',
    icon: 'pi pi-verified',
    disabled: !app.data.match.visualized.ion,
    reason: 'Open a match from the ion table',
    // Card body comes from the shared docs snippet
    // (docs/user/_help/matching.md) rather than inline prose -- the docs
    // are the single source of truth.
    title: 'Match view',
    helpKey: 'matching',
    doc: app.ui.help.docUrl('how-it-works/matching/')
  }
])
</script>

<template>
  <article style="position: relative">
    <AppSidebar id="sidebar" />
    <menu id="filters">
      <ToolbarAppFilters />
    </menu>
    <section id="main">
      <PaneTabAcquisitions
        v-show="destination === 'raw-files'"
        :active="destination === 'raw-files'"
      />
      <PaneFindSamples v-if="destination === 'find-samples'" />
      <PaneRecent v-if="destination === 'recent'" />
      <MainAreaEmpty v-if="!destination && !app.data.batch.focused" />
      <!-- The scope of the batch view: the whole batch, or a window brushed
           on its coverage strip (lib/scope). -->
      <ScopeStrip v-if="batchView" class="scope" />
      <!-- The chemistry-first main area: the sample strip on the left edge,
           then the ledger beside the detail, in a splitter of their own. -->
      <div v-if="peakAssignmentEnabled" v-show="batchView" class="chemistry-main">
        <SampleStrip />
        <Splitter
          ref="columnSplitter"
          class="ledger-detail"
          @resizeend="({ sizes }) => app.ui.split.keep('main', sizes)"
        >
          <SplitterPanel :size="app.ui.split.main[0]" :minSize="20" data-testid="ledger-column">
            <PaneBrowserMatch />
          </SplitterPanel>
          <SplitterPanel :size="app.ui.split.main[1]" :minSize="25">
            <PaneDetail />
          </SplitterPanel>
        </Splitter>
      </div>
      <Splitter
        v-else
        v-show="batchView"
        ref="columnSplitter"
        style="height: 100%"
        @resizeend="({ sizes }) => app.ui.split.keep('columns', sizes)"
      >
        <SplitterPanel :size="app.ui.split.columns[0]" :minSize="10">
          <Splitter layout="vertical" @resizeend="({ sizes }) => app.ui.split.keep('rows', sizes)">
            <SplitterPanel :size="app.ui.split.rows[0]" :minSize="10">
              <PaneBrowserSample />
            </SplitterPanel>
            <SplitterPanel :size="app.ui.split.rows[1]" :minSize="10">
              <PaneBrowserMatch />
            </SplitterPanel>
          </Splitter>
        </SplitterPanel>
        <SplitterPanel :size="app.ui.split.columns[1]" :minSize="10">
          <Panel id="charts">
            <!-- A tab picked here is the user's own pick, which the tab
                 store's watchers leave alone for a moment. -->
            <Tabs :value="app.ui.tab.active" @update:value="app.ui.tab.pick">
              <TabList
                @click.capture="guardDisabledTab"
                @mousedown.capture="guardDisabledTab"
                @keydown.capture="guardDisabledTab"
              >
                <!-- Rendered as a div rather than PrimeVue's default button: a
                   disabled button gets no hover in every browser, so it could
                   never show the reason it is disabled. The role and keyboard
                   handling are PrimeVue's own either way; the disabled state
                   is not, since Tab only puts it on a button, so it is said
                   here, and the reason is given after the list as the tab's
                   description, for a reader the tooltip never reaches. -->
                <Tab
                  v-for="tab in tabs"
                  :value="tab.value ?? tab.label.toLowerCase()"
                  :key="tab.label"
                  :class="{
                    'tab-moved': app.ui.tab.moved === (tab.value ?? tab.label.toLowerCase())
                  }"
                  :disabled="tab.disabled"
                  as="div"
                  :aria-disabled="tab.disabled || undefined"
                  :aria-describedby="tab.disabled ? reasonId(tab) : undefined"
                  v-tooltip.bottom="tab.disabled ? tab.reason : null"
                  :pt="
                    app.ui.help.bottom(
                      tab.help ?? { helpKey: tab.helpKey, title: tab.title },
                      tab.doc ? { doc: tab.doc } : undefined
                    )
                  "
                >
                  <div class="row">
                    <span :class="tab.icon" /><span>{{ tab.label }}</span>
                  </div>
                </Tab>
              </TabList>
              <!-- What a disabled tab is described by. Outside the tabs: text
                 inside one joins the tab's accessible name, so the reason
                 would be read as part of the name and again as the
                 description. A hidden element still serves aria-describedby. -->
              <span
                v-for="tab in tabs.filter((tab) => tab.disabled)"
                :key="tab.label"
                :id="reasonId(tab)"
                hidden
                >{{ tab.reason }}</span
              >
              <TabPanels>
                <TabPanel value="batch">
                  <PaneTabBatch />
                </TabPanel>
                <TabPanel value="sample" :pt="{ content: { style: { padding: 0 } } }">
                  <PaneTabSample />
                </TabPanel>
                <TabPanel value="match" :pt="{ content: { style: { padding: 0 } } }">
                  <PaneTabMatch />
                </TabPanel>
              </TabPanels>
            </Tabs>
          </Panel>
        </SplitterPanel>
      </Splitter>
    </section>
    <PaneProgress />
    <HelpPopover />
  </article>
</template>

<style scoped>
article {
  width: 100%;
  max-width: 100%;
  height: 100vh;
  max-height: 100vh;
  display: grid;
  /* The toolbar's height is the one number: the dashboard takes what is left
     of the window, and everything under it fills its share of that. The
     navigation sidebar takes the left column, the height of both, at its own
     width (236px open unless the person drags it, 52px as a rail). */
  grid-template-rows: 60px minmax(0, 1fr) 5px;
  grid-template-columns: auto minmax(0, 1fr);
  grid-template-areas:
    'sidebar filters'
    'sidebar dashboard'
    'progress progress';
  gap: 0.5rem;
  padding: 0.5rem;
  overflow: hidden;
}

#sidebar {
  grid-area: sidebar;
}
#filters {
  grid-area: filters;
}
/* The main area: one of the destinations, or the open batch. Each fills it. */
#main {
  grid-area: dashboard;
  position: relative;
  display: flex;
  flex-direction: column;
  min-height: 0;
  min-width: 0;
}
#main > * {
  flex: 1 1 0;
  min-height: 0;
}
/* The scope strip takes its own height over the batch, which fills the rest. */
#main > .scope {
  flex: none;
  margin-bottom: var(--space-2);
}
#charts {
  border: none;
  height: 100%;
}
/* The chemistry-first main area: the strip at its natural width (or the
   table's share, open), the ledger and the detail splitting the rest. */
.chemistry-main {
  display: flex;
  flex-direction: row;
  gap: var(--space-2);
  min-height: 0;
  min-width: 0;
}
.ledger-detail {
  flex: 1 1 0;
  min-width: 0;
  height: 100%;
}

/* From the charts panel down to the open tab, each box is a flex column that
   takes what is left below its header and grows no taller, so a tab's pane
   can be height: 100% and a chart in it is sized by its container. */
#charts,
#charts :deep(.p-panel-content-container),
#charts :deep(.p-panel-content-wrapper),
#charts :deep(.p-panel-content),
#charts :deep(.p-tabs),
#charts :deep(.p-tabpanels) {
  display: flex;
  flex-direction: column;
  min-height: 0;
}
#charts :deep(.p-panel-content-container),
#charts :deep(.p-panel-content-wrapper),
#charts :deep(.p-panel-content),
#charts :deep(.p-tabs),
#charts :deep(.p-tabpanels),
#charts :deep(.p-tabpanel) {
  flex: 1 1 0;
  min-height: 0;
}

#charts :deep(.p-panel-header) {
  display: none;
}

/* A disabled tab answers a hover with what enables it. PrimeVue's base style
   turns pointer events off on anything .p-disabled, which would keep that
   tooltip from ever opening; the click it lets through is stopped in the
   tab list (guardDisabledTab). */
#charts :deep(.p-tab.p-disabled) {
  pointer-events: auto;
  cursor: not-allowed;
}

menu {
  padding: 0;
  margin: 0;
}
menu > :deep(*) {
  height: 60px;
}

/* Prevent content from expanding the splitter beyond article width */
article :deep(.p-splitter),
article :deep(.p-splitterpanel),
article :deep(.p-panel-content-container),
article :deep(.p-panel-content-wrapper),
article :deep(.p-panel-content),
article :deep(.p-tabs),
article :deep(.p-tabpanels),
article :deep(.p-tabpanel) {
  min-width: 0;
}
</style>
