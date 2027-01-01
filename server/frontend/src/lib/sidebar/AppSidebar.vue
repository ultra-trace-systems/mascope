<script setup>
// The navigation sidebar (docs/dev/ux_review_2026_10.md, decision D1; the
// recipe in docs/dev/frontend_design_system.md, section 9): the workspace
// switcher at its top, then the destinations, then the outline of the open
// workspace down to the batch, and at its foot Notifications, Help, Settings
// and the account (SidebarFoot).
//
// Below about 1400px of width it folds to a 52px icon rail, and the outline
// opens as a flyout over the main area: on the pointer resting on the rail's
// outline button, which a move away closes again, or on a click, which keeps
// it until a batch is picked, Escape, or a click elsewhere. The person can pin
// it open or fold it at any width (stores/ui/sidebar.js).
//
// A destination is a place to go and come back from: a second click on the
// open one, or Escape, goes back to the open batch, as the breadcrumb's
// dimmed chain behind the destination's name does (SidebarMenu.vue).
//
// The open sidebar's right edge is a handle the person drags to widen or
// narrow it, between 200 and 400px; a double-click on it returns the default
// width, and from the keyboard it is a separator whose arrow keys step the
// width. One custom property, --sidebar-width, carries the width to the open
// sidebar and to the rail's flyout (stores/ui/sidebar.js keeps it).
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { onClickOutside, useEventListener } from '@vueuse/core'

import { useApp } from '@/stores'
import { WIDTH_MAX_PX, WIDTH_MIN_PX } from '@/stores/ui/sidebar'

import { DESTINATIONS } from './destinations'
import SidebarFoot from './SidebarFoot.vue'
import SidebarOutline from './SidebarOutline.vue'
import SidebarSwitcher from './SidebarSwitcher.vue'

const app = useApp()
const vHelp = app.ui.help.directive()

const sidebar = computed(() => app.ui.sidebar)

const destinations = DESTINATIONS

// A click on a destination opens it; a click on the open one goes back.
const go = (destination) => {
  if (app.ui.destination.active === destination.key) app.ui.destination.home()
  else app.ui.destination.go(destination.key)
  sidebar.value.closeFlyout()
}

// The rail's flyout. Opened by a hover it is transient: it opens once the
// pointer rests on the outline button, so a pass over the rail on the way to
// the main area opens nothing, and a move away closes it after a moment.
// Opened by a click it stays.
const OPEN_DELAY_MS = 200
const CLOSE_DELAY_MS = 350
const root = ref()
const sticky = ref(false)
let openTimer = null
let closeTimer = null
const cancelOpen = () => {
  clearTimeout(openTimer)
  openTimer = null
}
const cancelClose = () => {
  clearTimeout(closeTimer)
  closeTimer = null
}
// An overlay opened from the flyout (the switcher's list, a context menu, a
// dialog) is outside it: moving onto one is no move away.
const overlayOpen = () =>
  Boolean(document.querySelector('.p-popover, .p-contextmenu, .p-dialog-mask, .p-overlay-mask'))

const hoverOpen = () => {
  cancelOpen()
  cancelClose()
  if (sidebar.value.flyout) return
  openTimer = setTimeout(() => {
    openTimer = null
    sidebar.value.openFlyout()
  }, OPEN_DELAY_MS)
}
const hoverLeave = () => {
  cancelOpen()
  cancelClose()
  closeTimer = setTimeout(() => {
    if (!sticky.value && !overlayOpen()) sidebar.value.closeFlyout()
  }, CLOSE_DELAY_MS)
}
const clickToggle = () => {
  cancelOpen()
  cancelClose()
  if (sidebar.value.flyout && sticky.value) {
    sidebar.value.closeFlyout()
    return
  }
  sticky.value = true
  sidebar.value.openFlyout()
}
const close = () => {
  cancelOpen()
  cancelClose()
  sidebar.value.closeFlyout()
}

onClickOutside(root, () => sidebar.value.flyout && close(), {
  ignore: ['.p-popover', '.p-contextmenu', '.p-dialog', '.p-dialog-mask', '.p-tooltip']
})

// Escape, wherever the focus is: the flyout folds first, or its opening due
// on a hover is called off; else, with a destination open, back to the open
// batch. What is open over the page takes its Escape first: a dialog, the
// drawer, a menu, a popover or the upload dialog, still in the page while it
// closes, or the element the key was pressed in. A text field keeps its Escape
// too. The key is then taken, so the ledger's lens behind a destination stays
// as it was (AssignmentLedger).
const OVERLAYS = [
  '.p-dialog-mask',
  '.p-overlay-mask',
  '.p-popover',
  '.p-confirmpopup',
  '.p-contextmenu',
  '.p-menu-overlay',
  '.p-tieredmenu-overlay',
  '.uppy-Dashboard--modal[aria-hidden="false"]'
].join(', ')
const TEXT_INPUTS = ['text', 'search', 'number', 'email', 'password', 'url', 'tel']
const typing = (target) =>
  target?.tagName === 'TEXTAREA' ||
  (target?.tagName === 'INPUT' && TEXT_INPUTS.includes(target.type))
const onEscape = (event) => {
  if (event.key !== 'Escape' || event.defaultPrevented) return
  if (event.target?.closest?.(OVERLAYS) || document.querySelector(OVERLAYS)) return
  if (typing(event.target)) return
  const folding = sidebar.value.flyout
  close()
  if (folding) event.preventDefault()
  else if (app.ui.destination.active) {
    app.ui.destination.home()
    event.preventDefault()
  }
}
useEventListener(document, 'keydown', onEscape)
// PrimeVue's Select stops every Escape, its list open or not, so one pressed
// on a closed dropdown is read on its way down, before the Select has it. An
// open list keeps its Escape and closes on it.
const CLOSED_SELECT = '.p-select [role="combobox"][aria-expanded="false"]'
const onClosedSelectEscape = (event) => {
  if (event.target?.matches?.(CLOSED_SELECT)) onEscape(event)
}
useEventListener(document, 'keydown', onClosedSelectEscape, { capture: true })

// The resize handle. A drag follows the pointer from where it went down; the
// store clamps each step into the range.
const WIDTH_STEP_PX = 8
const dragging = ref(false)
let dragFrom = null
const onDragMove = (event) => {
  if (!dragFrom) return
  sidebar.value.setWidth(dragFrom.width + event.clientX - dragFrom.x)
}
const stopDrag = () => {
  dragFrom = null
  dragging.value = false
  window.removeEventListener('pointermove', onDragMove)
  window.removeEventListener('pointerup', stopDrag)
  window.removeEventListener('pointercancel', stopDrag)
}
const startDrag = (event) => {
  if (event.button !== 0) return
  // No text selected on the way, and the handle keeps the focus.
  event.preventDefault()
  event.currentTarget.focus?.()
  dragFrom = { x: event.clientX, width: sidebar.value.width }
  dragging.value = true
  window.addEventListener('pointermove', onDragMove)
  window.addEventListener('pointerup', stopDrag)
  window.addEventListener('pointercancel', stopDrag)
}
onBeforeUnmount(stopDrag)
const RESIZE_KEYS = {
  ArrowLeft: (px) => px - WIDTH_STEP_PX,
  ArrowRight: (px) => px + WIDTH_STEP_PX,
  Home: () => WIDTH_MIN_PX,
  End: () => WIDTH_MAX_PX
}
const onResizeKey = (event) => {
  // A chord is the browser's or the app's (Alt+Left is Back), not a step.
  if (event.altKey || event.ctrlKey || event.metaKey) return
  const step = RESIZE_KEYS[event.key]
  if (!step) return
  event.preventDefault()
  sidebar.value.setWidth(step(sidebar.value.width))
}

// A batch picked (useOutline's pick) or a destination opened (go) closes the
// flyout; the batch landing later, or a page load converging, does not.
watch(
  () => sidebar.value.flyout,
  (open) => {
    if (!open) sticky.value = false
  }
)
</script>

<template>
  <aside
    ref="root"
    class="sidebar"
    :class="{ rail: sidebar.rail, resizing: dragging }"
    :style="{ '--sidebar-width': `${sidebar.width}px` }"
    aria-label="Navigation"
    v-help.right="{
      message: `
        <h1>Navigation sidebar</h1>
        <p>At the top, the workspace you are in: click it to switch workspace.</p>
        <p>
          <b>Raw files</b> lists the data files uploaded to the server, where you import files
          and process them into samples and batches. Its <b>Samples</b> column counts the samples
          made from each file; click the number to open them. <b>Find samples</b> finds acquisition
          samples of any instrument and time, and makes a batch of them. <b>Recent</b> lists the
          batches you opened lately. Each opens in the main area. Click the open one again, or
          press Esc, to go back to your batch.
        </p>
        <p>
          Then the outline of the workspace: its datasets, and under each its batches. Click a
          batch to open it; the … after a name, or a right-click, opens its actions.
        </p>
        <p>
          At the foot, Notifications, Help (help mode and the user guide), Settings, and your
          account: who is signed in, with Settings, About and Log out.
        </p>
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
            v-tooltip.right="destination.label"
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
      <SidebarFoot compact />
      <div v-if="sidebar.flyout" class="flyout" @mouseenter="cancelClose" @mouseleave="hoverLeave">
        <div class="flyout-head">
          <SidebarSwitcher />
        </div>
        <SidebarOutline v-if="app.data.workspace.focused" class="sidebar-scroll" />
        <!-- At the flyout's foot, so the switcher above has the whole width
             for a workspace's name. -->
        <div class="flyout-foot">
          <button type="button" class="destination" @click="sidebar.setMode('open')">
            <span class="pi ph ph-push-pin" aria-hidden="true" />
            <span>Pin the sidebar open</span>
          </button>
        </div>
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
            @click="go(destination)"
          >
            <span :class="['pi', 'ph', destination.icon]" aria-hidden="true" />
            <span>{{ destination.label }}</span>
          </button>
        </li>
      </ul>
      <SidebarOutline v-if="app.data.workspace.focused" class="sidebar-scroll" />
      <p v-else class="sidebar-note">Choose a workspace above to see its datasets.</p>
      <SidebarFoot />
      <div
        class="resize-handle"
        role="separator"
        aria-orientation="vertical"
        aria-label="Sidebar width"
        aria-controls="sidebar"
        tabindex="0"
        :aria-valuenow="sidebar.width"
        :aria-valuemin="WIDTH_MIN_PX"
        :aria-valuemax="WIDTH_MAX_PX"
        :aria-valuetext="`${sidebar.width} pixels`"
        v-tooltip.right="'Drag to resize, double-click to reset'"
        @pointerdown="startDrag"
        @dblclick="sidebar.resetWidth()"
        @keydown="onResizeKey"
      />
    </template>
  </aside>
</template>

<style scoped>
/* The person's width (236px by default) on the second surface, a hairline on
   its right; 52px as a rail. */
.sidebar {
  position: relative;
  display: flex;
  flex-direction: column;
  width: var(--sidebar-width, 236px);
  height: 100%;
  min-height: 0;
  --sidebar-ground: var(--p-surface-100);
  background: var(--sidebar-ground);
  border-right: 1px solid var(--p-content-border-color);
  border-radius: 6px 0 0 6px;
}
:root.darkmode .sidebar {
  --sidebar-ground: var(--p-surface-800);
}

.sidebar.rail {
  width: 52px;
  align-items: center;
}

/* This file's own lists. Not :deep: that would also reach the outline's, and
   outweigh its padding. The foot resets its list itself; its list and
   buttons are drawn as the sidebar's own below (:deep). */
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
.sidebar :deep(.foot) {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: var(--space-1);
}

/* The foot sits at the bottom, whatever the outline above it leaves. */
.sidebar :deep(.foot) {
  margin-top: auto;
  border-top: 1px solid var(--p-content-border-color);
}

/* A destination: icon and label at the base size; the active one on the
   highlight ground, in the accent, at weight 700. A switch that is on (help
   mode) takes the ground alone. */
.sidebar :deep(.destination) {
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
.sidebar :deep(.destination:hover),
.sidebar :deep(.rail-button:hover) {
  background: var(--p-content-hover-background);
}
.sidebar :deep(.destination.active),
.sidebar :deep(.rail-button.active) {
  background: var(--p-highlight-background);
  color: var(--p-primary-color);
  font-weight: 700;
}
.sidebar :deep(.destination.on),
.sidebar :deep(.rail-button.on) {
  background: var(--p-highlight-background);
}
.sidebar :deep(.destination:focus-visible),
.sidebar :deep(.rail-button:focus-visible) {
  outline: 2px solid var(--p-primary-color);
  outline-offset: -2px;
}
.sidebar :deep(.destination .ph),
.sidebar :deep(.rail-button .ph) {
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

.sidebar :deep(.rail-list) {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--space-1);
  padding: var(--space-1) 0;
}
.sidebar :deep(.rail-foot) {
  margin-top: auto;
}

.sidebar :deep(.rail-button) {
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
  width: var(--sidebar-width, 236px);
  --sidebar-ground: var(--p-surface-100);
  background: var(--sidebar-ground);
  border: 1px solid var(--p-content-border-color);
  border-radius: 0 6px 6px 0;
  box-shadow: 4px 0 12px rgb(0 0 0 / 0.15);
}
:root.darkmode .flyout {
  --sidebar-ground: var(--p-surface-800);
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
.flyout-foot {
  padding: var(--space-1);
  border-top: 1px solid var(--p-content-border-color);
}

/* The resize handle: a strip over the right hairline, in the gap beside it,
   drawn in the accent on hover, on focus and while dragged. */
.resize-handle {
  position: absolute;
  top: 0;
  right: -5px;
  bottom: 0;
  z-index: 2;
  width: 9px;
  cursor: col-resize;
  touch-action: none;
}
.resize-handle::after {
  content: '';
  position: absolute;
  top: 0;
  bottom: 0;
  left: 3px;
  width: 3px;
  border-radius: 2px;
  background: transparent;
  transition: background-color 0.15s;
}
.resize-handle:hover::after,
.resize-handle:focus-visible::after,
.sidebar.resizing .resize-handle::after {
  background: var(--p-primary-color);
}
.resize-handle:focus-visible {
  outline: none;
}
/* While dragged, the cursor stays the handle's and nothing is selected. */
.sidebar.resizing,
.sidebar.resizing * {
  cursor: col-resize;
  user-select: none;
}
</style>
