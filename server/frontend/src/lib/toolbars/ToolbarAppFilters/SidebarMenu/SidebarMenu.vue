<script setup>
import { computed, ref, useId, watch, watchEffect } from 'vue'

import Button from 'primevue/button'
import Drawer from 'primevue/drawer'
import Tabs from 'primevue/tabs'
import TabList from 'primevue/tablist'
import Tab from 'primevue/tab'
import TabPanels from 'primevue/tabpanels'
import TabPanel from 'primevue/tabpanel'
import ContextMenu from 'primevue/contextmenu'
import Message from 'primevue/message'

import { DialogWorkspaceOp, DialogWorkspaceMembership } from '@/lib/dialogs'
import {
  BatchContextMenu,
  DatasetContextMenu,
  DialogPasteIntoNew,
  useBatchContextMenu,
  useDatasetContextMenu
} from '@/lib/panes'

import { useBatchTableConfig } from '@/lib/panes/PaneBrowserSample/stores/batchTableConfig.js'

import { useBatchStepping } from './batchStepping.js'
import { useSidebarMenu } from './state.js'
import WorkspacePane from './WorkspacePane.vue'
import UserSettingsPane from './UserSettingsPane.vue'
import NotificationPane from './NotificationPane.vue'
import NotificationOverlay from './NotificationOverlay.vue'
import AboutPane from './AboutPane.vue'

import { useApp } from '@/stores'
import { workspaceIcon } from '@/stores/data/modules/workspace'

const app = useApp()
const sidebarMenu = useSidebarMenu()

const dialog = ref()
const workspaceContextMenu = ref()
const workspaceMembersDialog = ref(false)
const datasetContextMenu = useDatasetContextMenu()
const batchContextMenu = useBatchContextMenu()

// Navigation between batches
const batch = computed(() => app.data.batch.focused)
const { previous, next, step } = useBatchStepping()
const batchTable = useBatchTableConfig()

// What each arrow says: the batch it steps to, or why it is off
// (docs/dev/frontend_design_system.md, section 7). The tooltip sits on a
// wrapper around the button, since a disabled button gets no hover.
//
// An arrow is off at an end of the table's rows, and also when the table's
// search hides the open batch: useBatchStepping then gives no previous batch,
// and no next one either when the search matches no row. The reason says
// which, so it never calls a hidden batch the first or the last.
//
// The text is never empty. PrimeVue's tooltip draws on a zero-delay timer,
// and an update to an empty value unbinds its events and returns without
// touching that pending show, which then draws the old text, "Next batch: X"
// with X the batch just opened, and nothing bound to take it away. An update
// to a string replaces the text the pending show draws, and removes a drawn
// one.
const openBatchShown = computed(() =>
  batchTable.sortedFilteredBatchList.some((row) => row.sample_batch_id === app.data.batch.focusedId)
)
const hiddenReason = "The batch table's search hides this batch"
const arrows = computed(() => ({
  previous: {
    side: 'previous',
    icon: 'pi pi-arrow-left',
    label: 'Previous batch',
    target: previous.value,
    reason: openBatchShown.value ? "This is the first batch in the table's order" : hiddenReason
  },
  next: {
    side: 'next',
    icon: 'pi pi-arrow-right',
    label: 'Next batch',
    target: next.value,
    reason: openBatchShown.value ? "This is the last batch in the table's order" : hiddenReason
  }
}))
const arrowTip = (arrow) =>
  arrow.target ? `${arrow.label}: ${arrow.target.sample_batch_name}` : arrow.reason
const reasonIds = { previous: useId(), next: useId() }

watchEffect(() => {
  if (!sidebarMenu.open) {
    sidebarMenu.tab = 'workspaces'
  }
})

// Auto-open sidebar when no workspace is selected
watchEffect(() => {
  if (!app.data.workspace.focused && !sidebarMenu.open) {
    sidebarMenu.open = true
  }
})

// Prevent closing without a workspace selected
const canClose = computed(() => !!app.data.workspace.focused)

// A close the drawer refuses says why (docs/dev/frontend_design_system.md,
// section 7): the X and Esc still reach onDrawerVisibleUpdate, and a refusal
// there used to be silent. The hint shows from the first refused close until
// a workspace is picked, and the drawer turns to the Workspaces tab, where
// the pick is made.
const closeRefused = ref(false)
watch(canClose, (value) => {
  if (value) closeRefused.value = false
})

// PrimeVue's Drawer closes on any document click outside its DOM tree.
// Dialogs and overlays with appendTo="body" are teleported out of the Drawer,
// so clicking inside them triggers the Drawer's outside-click handler. Esc
// pressed to dismiss such a dialog reaches the Drawer's own keydown listener
// first, too. We block the close when any PrimeVue overlay layer is present in
// the DOM.
//
// The drawer's own mask is left out: with no workspace the drawer is modal, and
// its mask is a .p-overlay-mask as well, so counting it would swallow every
// close before the refusal below could say why.
const onDrawerVisibleUpdate = (val) => {
  if (
    !val &&
    document.querySelector(
      '.p-dialog-mask, .p-overlay-mask:not(.p-drawer-mask), [data-pc-section="overlay"]'
    )
  )
    return
  if (!val && !canClose.value) {
    closeRefused.value = true
    sidebarMenu.tab = 'workspaces'
    return
  }
  sidebarMenu.open = val
}

watchEffect(() => {
  if (sidebarMenu.open && sidebarMenu.tab === 'notifications') {
    app.ui.notification.clearRecentBadge()
  }
})
watchEffect(() => {
  if (!sidebarMenu.open) {
    app.ui.help.set(null)
  }
})
</script>

<template>
  <menu class="breadcrum">
    <NotificationOverlay>
      <Button
        v-tooltip.bottom="'Home menu'"
        icon="pi ph ph-house"
        severity="secondary"
        text
        @click="
          (event) => {
            sidebarMenu.open = true
          }
        "
      />
    </NotificationOverlay>
    <span class="pi ph ph-caret-right" style="opacity: 0.5" />
    <Button
      :icon="`pi ph ${workspaceIcon(app.data.workspace.focused)}`"
      :label="app.data.workspace.focused?.workspace_name"
      v-tooltip.bottom="
        `${app.data.workspace.focused?.workspace_description ?? 'No description'}
                         (right click for options)`
      "
      severity="secondary"
      text
      @click="
        () => {
          app.data.dataset.unfocus()
        }
      "
      @contextmenu="
        (event) => {
          event.preventDefault()
          workspaceContextMenu.toggle(event)
        }
      "
    />
    <template v-if="app.data.dataset.focused">
      <span class="pi ph ph-caret-right" style="opacity: 0.5" />
      <Button
        icon="pi ph ph-folder-open"
        :label="app.data.dataset.focused?.dataset_name"
        v-tooltip.bottom="
          `${app.data.dataset.focused?.dataset_description ?? 'No description'}
                         (right click for options)`
        "
        severity="secondary"
        text
        @click="
          () => {
            app.data.batch.unfocus()
          }
        "
        @contextmenu="
          (event) => {
            event.preventDefault()
            datasetContextMenu.onClick({
              data: app.data.dataset.focused,
              originalEvent: event
            })
          }
        "
      />
    </template>
    <template v-if="app.data.batch.focused">
      <span class="pi ph ph-caret-right" style="opacity: 0.5" />
      <template v-for="arrow in [arrows.previous]" :key="arrow.side">
        <span class="arrow-wrap" v-tooltip.bottom="arrowTip(arrow)">
          <Button
            text
            :icon="arrow.icon"
            :aria-label="arrow.label"
            :aria-describedby="arrow.target ? undefined : reasonIds[arrow.side]"
            @click="step(arrow.target)"
            :disabled="!arrow.target"
          />
          <span v-if="!arrow.target" :id="reasonIds[arrow.side]" class="visually-hidden">{{
            arrow.reason
          }}</span>
        </span>
      </template>
      <Button
        icon="pi pi-hashtag"
        :label="batch.sample_batch_name"
        v-tooltip.bottom="
          `${batch?.sample_batch_description ?? 'No description'}
                          (right click for options)`
        "
        severity="secondary"
        text
        @click="
          () => {
            app.data.sample.unfocus()
          }
        "
        @contextmenu="
          (event) => {
            event.preventDefault()
            batchContextMenu.onClick(event)
          }
        "
      />
      <template v-for="arrow in [arrows.next]" :key="arrow.side">
        <span class="arrow-wrap" v-tooltip.bottom="arrowTip(arrow)">
          <Button
            text
            :icon="arrow.icon"
            :aria-label="arrow.label"
            :aria-describedby="arrow.target ? undefined : reasonIds[arrow.side]"
            @click="step(arrow.target)"
            :disabled="!arrow.target"
          />
          <span v-if="!arrow.target" :id="reasonIds[arrow.side]" class="visually-hidden">{{
            arrow.reason
          }}</span>
        </span>
      </template>
    </template>
  </menu>
  <Tabs v-model:value="sidebarMenu.tab">
    <Drawer
      class="sidebar-drawer"
      :visible="sidebarMenu.open"
      @update:visible="onDrawerVisibleUpdate"
      header="Mascope"
      position="left"
      :style="`width: calc(${app.ui.split.left}vw + 1rem);`"
      :modal="!canClose"
      :dismissable="canClose"
    >
      <template #header>
        <TabList>
          <Tab value="workspaces" v-tooltip.bottom="'Workspaces'">
            <span class="pi ph ph-briefcase" />
          </Tab>
          <Tab value="notifications" v-tooltip.bottom="'Notifications'">
            <NotificationOverlay>
              <span class="pi ph ph-bell" />
            </NotificationOverlay>
          </Tab>
          <Tab value="settings" v-tooltip.bottom="'Settings'">
            <span class="pi ph ph-gear-six" />
          </Tab>
          <Tab value="about" v-tooltip.bottom="'About'">
            <span class="pi ph ph-info" />
          </Tab>
        </TabList>
      </template>
      <Message
        v-if="closeRefused"
        class="close-refused"
        icon="pi pi-info-circle"
        severity="info"
        size="small"
      >
        Select a workspace to close the menu
      </Message>
      <TabPanels>
        <TabPanel value="workspaces" class="fill-tab">
          <WorkspacePane />
        </TabPanel>
        <TabPanel value="notifications" class="fill-tab">
          <NotificationPane />
        </TabPanel>
        <TabPanel value="settings">
          <UserSettingsPane />
        </TabPanel>
        <TabPanel value="about">
          <AboutPane />
        </TabPanel>
      </TabPanels>
      <template #footer>
        <div class="row">
          <span class="user-info">Logged in as {{ app.auth.user.username }}</span>
          <Button
            icon="pi pi-sign-out"
            label="Logout"
            @click="app.auth.logout"
            style="margin-top: 1rem"
          />
        </div>
      </template>
    </Drawer>
  </Tabs>
  <ContextMenu
    ref="workspaceContextMenu"
    appendTo="self"
    :model="[
      {
        label: 'Manage members',
        icon: 'pi pi-users',
        command: () => {
          workspaceMembersDialog = true
        }
      },
      {
        label: 'Edit workspace',
        icon: 'pi pi-pen-to-square',
        command: () => {
          dialog = 'edit'
        }
      },
      {
        label: 'Delete workspace',
        icon: 'pi pi-trash',
        command: () => {
          dialog = 'delete'
        }
      }
    ]"
  />
  <DialogWorkspaceOp v-model:action="dialog" />
  <DialogWorkspaceMembership
    v-model:visible="workspaceMembersDialog"
    :workspace="app.data.workspace.focused"
  />
  <DatasetContextMenu />
  <BatchContextMenu />
  <DialogPasteIntoNew />
</template>

<style scoped>
section:not(:first-child) {
  margin-top: 1rem;
  border-top: 1px solid var(--p-drawer-border-color);
}

.p-tab span {
  width: 40px;
  font-size: 1.2rem;
}

:deep(.p-badge) {
  font-size: 8px !important;
  line-height: 8px !important;
  height: 10px !important;
  min-width: 10px !important;
}

.close-refused {
  margin-bottom: 0.5rem;
}

.row {
  align-items: baseline;

  .user-info {
    font-size: 1rem;
    width: fit-content;
    opacity: 0.7;
  }
}

/* The arrow's tooltip is on this wrapper: a disabled button takes no pointer
   events, so the hover reaches the wrapper and the reason shows. */
.arrow-wrap {
  display: inline-flex;
  pointer-events: auto;
}
.arrow-wrap .p-button:disabled {
  pointer-events: none;
}
.visually-hidden {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
}

.breadcrum {
  display: flex;
  flex-flow: row;
  gap: 0.3rem;
  align-items: center;
  padding: 0;

  .p-button {
    padding: 0.1rem 0.5rem;
    border-radius: 1rem;

    &:first-child {
      padding: 0.1rem;
    }
  }

  /* An arrow is the first child of its wrapper, not of the menu. */
  .arrow-wrap .p-button {
    padding: 0.1rem 0.5rem;
  }
}
</style>

<!-- The drawer is teleported to the body, out of reach of the scoped styles
     above. Its body is a flex column down to the open tab, which takes at
     least what the drawer's header and footer leave: a pane fills that and
     sizes its lists by it (WorkspacePane.vue), never by the window's height.
     Only the tabs marked fill-tab are flex columns themselves: Settings and
     About lay out as blocks, so their margins collapse as they always did. -->
<style>
.sidebar-drawer .p-drawer-content {
  display: flex;
  flex-direction: column;
}

.sidebar-drawer .p-tabpanels,
.sidebar-drawer .p-tabpanel.fill-tab {
  flex: 1 0 auto;
  display: flex;
  flex-direction: column;
}
</style>
