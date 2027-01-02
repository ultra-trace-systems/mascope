<script setup>
import { computed, nextTick, ref, useId, watch, watchEffect } from 'vue'

import Button from 'primevue/button'
import Drawer from 'primevue/drawer'
import Tabs from 'primevue/tabs'
import TabList from 'primevue/tablist'
import Tab from 'primevue/tab'
import TabPanels from 'primevue/tabpanels'
import TabPanel from 'primevue/tabpanel'
import ContextMenu from 'primevue/contextmenu'
import Menu from 'primevue/menu'

import BaseOverflowButton from '@/lib/base/BaseOverflowButton.vue'
import { DialogWorkspaceOp, DialogWorkspaceMembership } from '@/lib/dialogs'
import {
  BatchContextMenu,
  DatasetContextMenu,
  DialogPasteIntoNew,
  useBatchContextMenu,
  useDatasetContextMenu,
  useSampleContextMenu
} from '@/lib/panes'

import { menuBlockedBy } from '@/lib/processActions'
import { destinationOf } from '@/lib/sidebar/destinations'

import { useCollectionContextMenu } from '@/lib/panes/PaneBrowserMatch/stores/collectionContextMenu.js'
import { useIonContextMenu } from '@/lib/panes/PaneBrowserMatch/stores/ionContextMenu.js'

import { useCrumbFold } from './crumbFold.js'
import { useLocationChain } from './locationChain.js'
import { useSidebarMenu } from './state.js'
import UserSettingsPane from './UserSettingsPane.vue'
import NotificationPane from './NotificationPane.vue'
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

// The breadcrumb's root says where the person is: a destination of the
// sidebar (Raw files, Find samples, Recent) takes the main area. The
// workspace's chain follows it, dimmed: the batch behind the list, and the way
// back to it in one click at any sidebar width. A crumb of it leaves the
// destination for its level, and the batch's goes back to the batch as it was left. The stepping
// arrows belong to the batch view, and wait for it.
const destination = computed(() => destinationOf(app.ui.destination.active))
const leave = () => app.ui.destination.home()

// The chain itself, workspace to the deepest thing open: the one spelling of
// the location (lib/location/crumbs.js). The panes below draw no breadcrumb
// of their own.
const { crumbs, unfocusBelow, step } = useLocationChain()

// A click on a crumb makes its level the deepest one open. Behind a
// destination the batch's crumb goes back to the batch as it was left, and
// the levels above it leave the destination for their own.
function onCrumbClick(crumb) {
  if (destination.value) {
    leave()
    if (crumb.level === 'batch') return
  }
  unfocusBelow(crumb)
}

// A right-click opens the level's own context menu, as its row's does.
function onCrumbMenu(crumb, event) {
  event.preventDefault()
  const data = Array.isArray(crumb.record) ? crumb.record[0] : crumb.record
  switch (crumb.level) {
    case 'workspace':
      workspaceContextMenu.value.toggle(event)
      break
    case 'dataset':
      datasetContextMenu.onClick({ data, originalEvent: event })
      break
    case 'batch':
      batchContextMenu.onClick(event)
      break
    case 'samples':
      useSampleContextMenu().onClick({ data, originalEvent: event })
      break
    case 'collection':
      useCollectionContextMenu().onClick({ data, originalEvent: event })
      break
    case 'ions':
      useIonContextMenu().onClick({ data, originalEvent: event })
      break
  }
}

const crumbIcon = (crumb) =>
  crumb.level === 'workspace' ? `pi ph ${workspaceIcon(crumb.record)}` : crumb.icon

// What each arrow says: the batch or sample it steps to, or why it is off
// (docs/dev/frontend_design_system.md, section 7). The tooltip sits on a
// wrapper around the button, since a disabled button gets no hover. A batch
// arrow is off at an end of the dataset's batches, in the order the sidebar's
// outline lists them; a sample arrow at an end of the batch's samples, as the
// sample table sorts and filters them. An open batch or sample that list does
// not hold (the table's search hides the sample) steps into the list with its
// next arrow, and its previous arrow says it is outside the list.
//
// The text is never empty. PrimeVue's tooltip draws on a zero-delay timer,
// and an update to an empty value unbinds its events and returns without
// touching that pending show, which then draws the old text, "Next batch: X"
// with X the batch just opened, and nothing bound to take it away. An update
// to a string replaces the text the pending show draws, and removes a drawn
// one.
const ARROW_TEXT = {
  batch: {
    noun: 'batch',
    name: (batch) => batch.sample_batch_name,
    first: "This is the first batch in the sidebar's order",
    last: "This is the last batch in the sidebar's order",
    outside: "The open batch is not in the sidebar's list"
  },
  samples: {
    noun: 'sample',
    name: (sample) => sample.sample_item_name,
    first: 'This is the first sample in the sample list',
    last: 'This is the last sample in the sample list',
    outside: 'The open sample is not among the samples the sample list shows'
  }
}
const arrowsOf = (crumb) => {
  const text = ARROW_TEXT[crumb.level]
  if (!text || destination.value || !('previous' in crumb)) return null
  return {
    previous: {
      side: 'previous',
      icon: 'pi pi-arrow-left',
      label: `Previous ${text.noun}`,
      target: crumb.previous,
      tip: crumb.previous
        ? `Previous ${text.noun}: ${text.name(crumb.previous)}`
        : crumb.outside
          ? text.outside
          : text.first
    },
    next: {
      side: 'next',
      icon: 'pi pi-arrow-right',
      label: `Next ${text.noun}`,
      target: crumb.next,
      tip: crumb.next
        ? `Next ${text.noun}: ${text.name(crumb.next)}`
        : crumb.outside
          ? text.outside
          : text.last
    }
  }
}
const chain = computed(() => crumbs.value.map((crumb) => ({ crumb, arrows: arrowsOf(crumb) })))
const reasonIds = {
  batch: { previous: useId(), next: useId() },
  samples: { previous: useId(), next: useId() }
}

// What folds when the names no longer fit (crumbFold.js): the workspace to its
// icon, then the levels after it into one "..." crumb, whose menu has an entry
// for each that does what its crumb does, the right click included.
const breadcrumb = ref()
const beside = ref()
const { fold, minWidth } = useCrumbFold(breadcrumb, beside, crumbs, () => !destination.value)
const isFolded = (crumb) => fold.value.folded.includes(crumb.level)
const foldedCrumbs = computed(() => crumbs.value.filter(isFolded))
const foldedNames = computed(() => foldedCrumbs.value.map((crumb) => crumb.label).join(' › '))
const foldedMenu = ref()
// The button's tooltip is off while this is on: it would cover the first entry.
const foldedMenuOpen = ref(false)
const foldedItems = computed(() =>
  foldedCrumbs.value.map((crumb) => ({
    label: crumb.label,
    icon: crumbIcon(crumb),
    crumb,
    command: () => onFoldedClick(crumb)
  }))
)

// The level picked is the deepest one now, so its crumb is back in the chain:
// it takes the focus from the menu, whose button may be gone.
async function onFoldedClick(crumb) {
  onCrumbClick(crumb)
  await nextTick()
  breadcrumb.value?.querySelector(`.crumb[data-level='${crumb.level}']`)?.focus()
}

// The menu key's event comes from the list, which marks the entry it is on.
function onFoldedMenu(event) {
  const list = event.currentTarget
  const entry =
    event.target.closest('[role="menuitem"]') ?? list.querySelector('[data-p-focused="true"]')
  const crumb = foldedCrumbs.value[[...list.querySelectorAll('[role="menuitem"]')].indexOf(entry)]
  if (!crumb) return
  foldedMenu.value.hide()
  onCrumbMenu(crumb, event)
}

// With nothing folded any more the menu has no entries and no button.
watch(
  () => foldedCrumbs.value.length,
  (length) => length || foldedMenu.value?.hide()
)

// PrimeVue's Drawer closes on any document click outside its DOM tree.
// Dialogs and overlays with appendTo="body" are teleported out of the Drawer,
// so clicking inside them triggers the Drawer's outside-click handler. Esc
// pressed to dismiss such a dialog reaches the Drawer's own keydown listener
// first, too. We block the close when any PrimeVue overlay layer is present in
// the DOM. The drawer's own mask is left out, or it would swallow every close.
const onDrawerVisibleUpdate = (val) => {
  if (
    !val &&
    document.querySelector(
      '.p-dialog-mask, .p-overlay-mask:not(.p-drawer-mask), [data-pc-section="overlay"]'
    )
  )
    return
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
  <menu ref="breadcrumb" class="breadcrum">
    <template v-if="destination">
      <span class="destination-crumb" aria-current="page">
        <span :class="['pi', 'ph', destination.icon]" aria-hidden="true" />
        {{ destination.label }}
      </span>
      <span v-if="app.data.workspace.focused" class="behind-separator" aria-hidden="true">·</span>
    </template>
    <span class="chain" :class="{ behind: destination }">
      <template v-for="({ crumb, arrows }, index) in chain" :key="crumb.level">
        <!-- The levels folded away stay here, hidden, for their width. -->
        <span class="level" :class="{ folded: isFolded(crumb) }">
          <span v-if="index > 0" class="pi ph ph-caret-right separator" aria-hidden="true" />
          <span
            v-if="arrows"
            class="arrow-wrap"
            v-tooltip.bottom="arrows.previous.tip"
            :data-level="crumb.level"
          >
            <Button
              text
              :icon="arrows.previous.icon"
              :aria-label="arrows.previous.label"
              :aria-describedby="
                arrows.previous.target ? undefined : reasonIds[crumb.level].previous
              "
              @click="step(crumb.level, arrows.previous.target)"
              :disabled="!arrows.previous.target"
            />
            <span
              v-if="!arrows.previous.target"
              :id="reasonIds[crumb.level].previous"
              class="visually-hidden"
              >{{ arrows.previous.tip }}</span
            >
          </span>
          <Button
            :icon="crumbIcon(crumb)"
            :label="crumb.label"
            v-tooltip.bottom="crumb.tooltip"
            :class="[
              'crumb',
              {
                current: crumb.current && !destination,
                'icon-alone': index === 0 && fold.icon
              }
            ]"
            :style="{ '--crumb-min': minWidth(crumb.level) }"
            :data-level="crumb.level"
            :aria-current="crumb.current && !destination ? 'location' : undefined"
            severity="secondary"
            text
            @click="onCrumbClick(crumb)"
            @contextmenu="(event) => onCrumbMenu(crumb, event)"
          />
          <span
            v-if="arrows"
            class="arrow-wrap"
            v-tooltip.bottom="arrows.next.tip"
            :data-level="crumb.level"
          >
            <Button
              text
              :icon="arrows.next.icon"
              :aria-label="arrows.next.label"
              :aria-describedby="arrows.next.target ? undefined : reasonIds[crumb.level].next"
              @click="step(crumb.level, arrows.next.target)"
              :disabled="!arrows.next.target"
            />
            <span
              v-if="!arrows.next.target"
              :id="reasonIds[crumb.level].next"
              class="visually-hidden"
              >{{ arrows.next.tip }}</span
            >
          </span>
          <!-- The open batch's menu, for whoever does not right-click its crumb.
               The one place its actions stay at hand with the sidebar collapsed
               to its rail, so it stays behind a destination too. -->
          <BaseOverflowButton
            v-if="crumb.level === 'batch'"
            class="crumb-menu"
            data-testid="batch-crumb-menu"
            :subject="`batch ${crumb.label}`"
            :blocked="menuBlockedBy(crumb.record)"
            @menu="(event) => onCrumbMenu(crumb, event)"
          />
        </span>
        <template v-if="index === 0 && foldedCrumbs.length">
          <span class="pi ph ph-caret-right separator" aria-hidden="true" />
          <Button
            class="folded-crumbs"
            data-testid="folded-crumbs"
            icon="pi ph ph-dots-three"
            text
            severity="secondary"
            aria-haspopup="menu"
            :aria-expanded="foldedMenuOpen"
            :aria-label="`Open ${foldedNames}`"
            v-tooltip.bottom="{ value: foldedNames, disabled: foldedMenuOpen }"
            @click="(event) => foldedMenu.toggle(event)"
          />
        </template>
      </template>
    </span>
    <!-- What stands right after the chain: in here, the breadcrumb takes all
         the room there is, and its own width is what the chain can have. -->
    <span ref="beside" class="beside"><slot /></span>
  </menu>
  <Tabs v-model:value="sidebarMenu.tab">
    <Drawer
      class="sidebar-drawer"
      :visible="sidebarMenu.open"
      @update:visible="onDrawerVisibleUpdate"
      header="Mascope"
      position="left"
      :style="`width: calc(${app.ui.split.columns[0]}vw + 1rem);`"
    >
      <template #header>
        <TabList>
          <Tab value="notifications" v-tooltip.bottom="'Notifications'">
            <span class="pi ph ph-bell" />
          </Tab>
          <Tab value="settings" v-tooltip.bottom="'Settings'">
            <span class="pi ph ph-gear-six" />
          </Tab>
          <Tab value="about" v-tooltip.bottom="'About'">
            <span class="pi ph ph-info" />
          </Tab>
        </TabList>
      </template>
      <TabPanels>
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
  <Menu
    ref="foldedMenu"
    :model="foldedItems"
    popup
    :pt="{ list: { onContextmenu: onFoldedMenu } }"
    @show="foldedMenuOpen = true"
    @hide="foldedMenuOpen = false"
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

.destination-crumb {
  display: inline-flex;
  align-items: center;
  gap: 0.5rem;
  padding: 0.1rem 0.5rem;
  font-weight: 700;
}

/* The chain is laid out as the breadcrumb is; behind a destination it is
   dimmed, and full again under the pointer or the keyboard's focus. */
.chain,
.level {
  display: contents;
}
.chain.behind {
  display: inline-flex;
  min-width: 0;
  align-items: center;
  gap: 0.3rem;
  opacity: 0.55;
}
.chain.behind:hover,
.chain.behind:focus-within {
  opacity: 1;
}
.destination-crumb,
.behind-separator,
.beside {
  flex-shrink: 0;
}
.behind-separator {
  opacity: 0.5;
}

.breadcrum {
  position: relative;
  display: flex;
  flex: 1 1 0;
  flex-flow: row nowrap;
  gap: 0.3rem;
  align-items: center;
  min-width: 0;
  padding: 0;
  white-space: nowrap;

  .p-button {
    flex-shrink: 0;
    padding: 0.1rem 0.5rem;
    border-radius: 1rem;
  }
}

/* A folded level: out of the layout, the pointer's reach and the keyboard's,
   and still as wide as it would be (crumbFold.js). */
.level.folded {
  position: absolute;
  display: inline-flex;
  visibility: hidden;
}

/* The chain stays on one line: a long name gives way first, cut with an
   ellipsis down to its floor, the whole of it in the crumb's tooltip and its
   accessible name. */
.crumb {
  min-width: var(--crumb-min, 0);
  flex-shrink: 1 !important;
}
.crumb :deep(.p-button-label) {
  max-width: 20rem;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* What gives way first: the workspace, then the dataset and the batch, then
   the sample and the collection. The deepest level, where the person is, keeps
   its name whole up to the cap. */
.crumb[data-level='workspace'] {
  flex-shrink: 8 !important;
}
.crumb[data-level='dataset'],
.crumb[data-level='batch'] {
  flex-shrink: 4 !important;
}
.crumb.current {
  flex-shrink: 0 !important;
}

/* The workspace as its icon: its name stays for its width and for whoever
   hears it. */
.crumb.icon-alone {
  flex-shrink: 0 !important;
  min-width: 0;
}
.crumb.icon-alone :deep(.p-button-label) {
  position: absolute;
  opacity: 0;
}
.folded-crumbs.p-button {
  width: auto;
}

/* The arrows are icons beside a name: no wider than they need. */
.arrow-wrap .p-button {
  width: 1.8rem;
  padding-inline: 0;
}

/* The deepest level open is where the person is: at weight 700. */
.crumb.current :deep(.p-button-label) {
  font-weight: 700;
}

.separator {
  flex-shrink: 0;
  opacity: 0.5;
}
</style>

<!-- The drawer is teleported to the body, out of reach of the scoped styles
     above. Its body is a flex column down to the open tab, which takes at
     least what the drawer's header and footer leave: a pane fills that and
     sizes its list by it (NotificationPane.vue), never by the window's height.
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
