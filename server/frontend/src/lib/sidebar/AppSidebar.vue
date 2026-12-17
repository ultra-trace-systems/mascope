<script setup>
// The navigation sidebar (docs/dev/ux_review_2026_10.md, decision D1; the
// recipe in docs/dev/frontend_design_system.md, section 9): the workspace
// switcher at its top, then the destinations, then the outline of the open
// workspace down to the batch, and at its foot Notifications, Settings and
// About, which open the drawer on their tab.
//
// Below about 1400px of width it folds to a 52px icon rail, and the outline
// opens as a flyout over the main area: on a hover of the rail's outline
// button, which a move away closes again, or on a click, which keeps it until
// a batch is picked, Escape, or a click elsewhere. The person can pin it open
// or fold it at any width (stores/ui/sidebar.js).
import { computed, ref, useId, watch } from 'vue'
import { onClickOutside } from '@vueuse/core'

import Button from 'primevue/button'

import { useApp } from '@/stores'
import NotificationOverlay from '@/lib/toolbars/ToolbarAppFilters/SidebarMenu/NotificationOverlay.vue'
import { useSidebarMenu } from '@/lib/toolbars/ToolbarAppFilters/SidebarMenu/state.js'

import SidebarOutline from './SidebarOutline.vue'
import SidebarSwitcher from './SidebarSwitcher.vue'

const app = useApp()
const drawer = useSidebarMenu()
const vHelp = app.ui.help.directive()

const sidebar = computed(() => app.ui.sidebar)

// The destinations: global lists that take the main area, beside the
// outline's batches. Find samples arrives with the finder (MAS-338) and says
// so until then; Explore and Dashboards are entries of this list when the
// time-scopes project brings them.
const destinations = computed(() => [
  {
    key: 'find',
    label: 'Find samples',
    icon: 'ph-magnifying-glass',
    reason: 'Not available yet: finding samples by filter is still being built'
  },
  { key: 'raw-files', label: 'Raw files', icon: 'ph-files' },
  { key: 'recent', label: 'Recent', icon: 'ph-clock-counter-clockwise' }
])
const reasonIds = { find: useId() }

const go = (destination) => {
  if (destination.reason) return
  app.ui.destination.go(destination.key)
  sidebar.value.closeFlyout()
}

// The foot's entries open the drawer on their tab.
const foot = [
  { tab: 'notifications', label: 'Notifications', icon: 'ph-bell' },
  { tab: 'settings', label: 'Settings', icon: 'ph-gear-six' },
  { tab: 'about', label: 'About', icon: 'ph-info' }
]
const openDrawer = (tab) => {
  drawer.tab = tab
  drawer.open = true
  sidebar.value.closeFlyout()
}

// The rail's flyout. Opened by a hover it is transient, and a move away
// closes it after a moment; opened by a click it stays.
const root = ref()
const sticky = ref(false)
let closeTimer = null
const cancelClose = () => {
  clearTimeout(closeTimer)
  closeTimer = null
}
// An overlay opened from the flyout (the switcher's list, a context menu, a
// dialog) is outside it: moving onto one is no move away.
const overlayOpen = () =>
  Boolean(document.querySelector('.p-popover, .p-contextmenu, .p-dialog-mask, .p-overlay-mask'))

const hoverOpen = () => {
  cancelClose()
  if (sidebar.value.flyout) return
  sticky.value = false
  sidebar.value.openFlyout()
}
const hoverLeave = () => {
  cancelClose()
  closeTimer = setTimeout(() => {
    if (!sticky.value && !overlayOpen()) sidebar.value.closeFlyout()
  }, 350)
}
const clickToggle = () => {
  cancelClose()
  if (sidebar.value.flyout && sticky.value) {
    sidebar.value.closeFlyout()
    return
  }
  sticky.value = true
  sidebar.value.openFlyout()
}
const close = () => {
  cancelClose()
  sidebar.value.closeFlyout()
}

onClickOutside(root, () => sidebar.value.flyout && close(), {
  ignore: ['.p-popover', '.p-contextmenu', '.p-dialog', '.p-dialog-mask', '.p-tooltip']
})
// A batch picked (useOutline's pick) or a destination opened (go) closes the
// flyout; the batch landing later, or a page load converging, does not.
watch(
  () => sidebar.value.flyout,
  (open) => {
    if (!open) sticky.value = false
  }
)

const toggleLabel = computed(() =>
  sidebar.value.rail ? 'Expand the sidebar' : 'Collapse the sidebar'
)
</script>

<template>
  <aside
    ref="root"
    class="sidebar"
    :class="{ rail: sidebar.rail }"
    aria-label="Navigation"
    @keydown.esc="close"
    v-help.right="{
      message: `
        <h1>Navigation sidebar</h1>
        <p>At the top, the workspace you are in: click it to switch workspace.</p>
        <p>
          <b>Raw files</b> lists the data files uploaded to the server, where you import files
          and process them into samples and batches. <b>Recent</b> lists the batches you opened
          lately. Both open in the main area.
        </p>
        <p>
          Then the outline of the workspace: its datasets, and under each its batches. Click a
          batch to open it; right-click a dataset or a batch for its actions.
        </p>
        <p>At the foot, Notifications, Settings and About.</p>
      `,
      doc: app.ui.help.docUrl('getting-started/first-steps/#the-dashboard-at-a-glance')
    }"
  >
    <!-- The rail: icons alone, each with its name in a tooltip. -->
    <template v-if="sidebar.rail">
      <div class="sidebar-top">
        <SidebarSwitcher compact />
      </div>
      <ul class="rail-list" aria-label="Destinations">
        <li v-for="destination in destinations" :key="destination.key">
          <button
            type="button"
            class="rail-button"
            :class="{ active: app.ui.destination.active === destination.key }"
            :aria-label="destination.label"
            :aria-current="app.ui.destination.active === destination.key ? 'page' : undefined"
            :aria-disabled="destination.reason ? 'true' : undefined"
            :aria-describedby="destination.reason ? reasonIds[destination.key] : undefined"
            v-tooltip.right="destination.reason ?? destination.label"
            @click="go(destination)"
          >
            <span :class="['pi', 'ph', destination.icon]" aria-hidden="true" />
          </button>
        </li>
        <li>
          <button
            type="button"
            class="rail-button"
            :class="{ active: sidebar.flyout }"
            aria-label="Outline"
            :aria-expanded="sidebar.flyout"
            v-tooltip.right="'Outline'"
            @mouseenter="hoverOpen"
            @mouseleave="hoverLeave"
            @click="clickToggle"
          >
            <span class="pi ph ph-tree-structure" aria-hidden="true" />
          </button>
        </li>
      </ul>
      <ul class="rail-list rail-foot">
        <li v-for="entry in foot" :key="entry.tab">
          <button
            type="button"
            class="rail-button"
            :aria-label="entry.label"
            v-tooltip.right="entry.label"
            @click="openDrawer(entry.tab)"
          >
            <NotificationOverlay v-if="entry.tab === 'notifications'">
              <span :class="['pi', 'ph', entry.icon]" aria-hidden="true" />
            </NotificationOverlay>
            <span v-else :class="['pi', 'ph', entry.icon]" aria-hidden="true" />
          </button>
        </li>
        <li>
          <button
            type="button"
            class="rail-button"
            :aria-label="toggleLabel"
            v-tooltip.right="toggleLabel"
            @click="sidebar.toggle()"
          >
            <span class="pi ph ph-sidebar-simple" aria-hidden="true" />
          </button>
        </li>
      </ul>
      <div v-if="sidebar.flyout" class="flyout" @mouseenter="cancelClose" @mouseleave="hoverLeave">
        <div class="flyout-head">
          <SidebarSwitcher />
          <Button
            icon="pi ph ph-push-pin"
            aria-label="Pin the sidebar open"
            v-tooltip.right="'Pin the sidebar open'"
            severity="secondary"
            text
            size="small"
            @click="sidebar.setMode('open')"
          />
        </div>
        <SidebarOutline v-if="app.data.workspace.focused" class="sidebar-scroll" />
      </div>
    </template>

    <!-- Open: the switcher, the destinations, the outline and the foot. -->
    <template v-else>
      <div class="sidebar-top">
        <SidebarSwitcher />
      </div>
      <ul class="destinations" aria-label="Destinations">
        <li v-for="destination in destinations" :key="destination.key">
          <button
            type="button"
            class="destination"
            :class="{ active: app.ui.destination.active === destination.key }"
            :aria-current="app.ui.destination.active === destination.key ? 'page' : undefined"
            :aria-disabled="destination.reason ? 'true' : undefined"
            :aria-describedby="destination.reason ? reasonIds[destination.key] : undefined"
            v-tooltip.right="destination.reason ?? null"
            @click="go(destination)"
          >
            <span :class="['pi', 'ph', destination.icon]" aria-hidden="true" />
            <span>{{ destination.label }}</span>
          </button>
        </li>
      </ul>
      <SidebarOutline v-if="app.data.workspace.focused" class="sidebar-scroll" />
      <p v-else class="sidebar-note">Choose a workspace above to see its datasets.</p>
      <ul class="foot" aria-label="Account and app">
        <li v-for="entry in foot" :key="entry.tab">
          <button type="button" class="destination" @click="openDrawer(entry.tab)">
            <NotificationOverlay v-if="entry.tab === 'notifications'">
              <span :class="['pi', 'ph', entry.icon]" aria-hidden="true" />
            </NotificationOverlay>
            <span v-else :class="['pi', 'ph', entry.icon]" aria-hidden="true" />
            <span>{{ entry.label }}</span>
          </button>
        </li>
        <li>
          <button
            type="button"
            class="destination"
            :aria-label="toggleLabel"
            v-tooltip.right="toggleLabel"
            @click="sidebar.toggle()"
          >
            <span class="pi ph ph-sidebar-simple" aria-hidden="true" />
            <span>Collapse</span>
          </button>
        </li>
      </ul>
    </template>

    <!-- What a disabled destination is described by, for a reader the
         tooltip never reaches. -->
    <span
      v-for="destination in destinations.filter((d) => d.reason)"
      :key="destination.key"
      :id="reasonIds[destination.key]"
      hidden
      >{{ destination.reason }}</span
    >
  </aside>
</template>

<style scoped>
/* 236px on the second surface, a hairline on its right; 52px as a rail. */
.sidebar {
  position: relative;
  display: flex;
  flex-direction: column;
  width: 236px;
  height: 100%;
  min-height: 0;
  background: var(--p-surface-100);
  border-right: 1px solid var(--p-content-border-color);
  border-radius: 6px 0 0 6px;
}
:root.darkmode .sidebar {
  background: var(--p-surface-800);
}

.sidebar.rail {
  width: 52px;
  align-items: center;
}

.sidebar ul {
  margin: 0;
  padding: 0;
  list-style: none;
}

.sidebar-top {
  padding: var(--space-1);
  width: 100%;
}

.destinations,
.foot {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: var(--space-1);
}

/* The foot sits at the bottom, whatever the outline above it leaves. */
.sidebar .foot {
  margin-top: auto;
  border-top: 1px solid var(--p-content-border-color);
}

/* A destination: icon and label at the base size; the active one on the
   highlight ground, in the accent, at weight 700. */
.destination {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  width: 100%;
  min-height: 30px;
  padding: 0 var(--space-2);
  border: none;
  border-radius: 4px;
  background: none;
  color: inherit;
  font: inherit;
  font-size: var(--text-base);
  text-align: left;
  cursor: pointer;
}
.destination:hover,
.rail-button:hover {
  background: var(--p-content-hover-background);
}
.destination.active,
.rail-button.active {
  background: var(--p-highlight-background);
  color: var(--p-primary-color);
  font-weight: 700;
}
.destination[aria-disabled='true'],
.rail-button[aria-disabled='true'] {
  opacity: 0.5;
  cursor: not-allowed;
}
.destination:focus-visible,
.rail-button:focus-visible {
  outline: 2px solid var(--p-primary-color);
  outline-offset: -2px;
}
.destination .ph,
.rail-button .ph {
  font-size: 1.15rem;
}

.sidebar-scroll {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding: 0 var(--space-1);
}

.sidebar-note {
  margin: 0;
  padding: var(--space-2) var(--space-3);
  font-size: var(--text-sm);
  color: var(--p-text-muted-color);
}

.rail-list {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--space-1);
  padding: var(--space-1) 0;
}
.sidebar .rail-foot {
  margin-top: auto;
}

.rail-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 36px;
  height: 36px;
  border: none;
  border-radius: 6px;
  background: none;
  color: inherit;
  cursor: pointer;
}

/* The flyout: the sidebar's width, over the main area beside the rail. */
.flyout {
  position: absolute;
  top: 0;
  bottom: 0;
  left: 100%;
  z-index: 950;
  display: flex;
  flex-direction: column;
  width: 236px;
  background: var(--p-surface-100);
  border: 1px solid var(--p-content-border-color);
  border-radius: 0 6px 6px 0;
  box-shadow: 4px 0 12px rgb(0 0 0 / 0.15);
}
:root.darkmode .flyout {
  background: var(--p-surface-800);
}

.flyout-head {
  display: flex;
  align-items: center;
  gap: var(--space-1);
  padding: var(--space-1);
}
.flyout-head > :first-child {
  flex: 1 1 auto;
  min-width: 0;
}
</style>
