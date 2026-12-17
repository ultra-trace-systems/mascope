<script setup>
// The workspace switcher, the sidebar's top row: the open workspace's icon and
// name, and a popover that lists every workspace to switch to, with the
// actions the drawer's Workspaces tab had - create one, and on a right-click
// manage its members, edit or delete it.
import { computed, nextTick, ref } from 'vue'

import Button from 'primevue/button'
import ContextMenu from 'primevue/contextmenu'
import Listbox from 'primevue/listbox'
import Popover from 'primevue/popover'

import { DialogWorkspaceMembership, DialogWorkspaceOp } from '@/lib/dialogs'
import { useApp } from '@/stores'
import { workspaceIcon } from '@/stores/data/modules/workspace'

defineProps({
  // The rail's switcher: the icon alone.
  compact: {
    type: Boolean,
    default: false
  }
})

const app = useApp()

const popover = ref()
const listbox = ref()
const menu = ref()
const dialog = ref(null)
const membersDialog = ref(false)
// The workspace a right-click opened the menu for.
const target = ref(null)

const focused = computed(() => app.data.workspace.focused)
const name = computed(() => focused.value?.workspace_name ?? 'Choose a workspace')

const toggle = (event) => popover.value?.toggle(event)
/** Open the list, as the empty main area's action does. */
const open = async (event) => {
  popover.value?.show(event)
  await nextTick()
  listbox.value?.$el?.querySelector('input')?.focus()
}

const choose = (workspace) => {
  if (!workspace) return
  app.data.workspace.focused = workspace
  app.ui.destination.home()
  popover.value?.hide()
}

const menuEntries = [
  {
    label: 'Manage members',
    icon: 'pi pi-users',
    command: () => (membersDialog.value = true)
  },
  {
    label: 'Edit workspace',
    icon: 'pi pi-pen-to-square',
    command: () => (dialog.value = 'edit')
  },
  {
    label: 'Delete workspace',
    icon: 'pi pi-trash',
    command: () => (dialog.value = 'delete')
  }
]
const openMenu = (event, workspace) => {
  target.value = workspace
  menu.value?.show(event)
}

defineExpose({ open })
</script>

<template>
  <div class="switcher" :class="{ compact }">
    <button
      type="button"
      class="switcher-button"
      :aria-label="compact ? `Workspace: ${name}` : undefined"
      aria-haspopup="dialog"
      v-tooltip.right="compact ? name : null"
      @click="toggle"
    >
      <span :class="['pi', 'ph', workspaceIcon(focused), 'switcher-icon']" aria-hidden="true" />
      <template v-if="!compact">
        <span class="switcher-name">{{ name }}</span>
        <span class="pi ph ph-caret-up-down switcher-caret" aria-hidden="true" />
      </template>
    </button>
    <Popover ref="popover" class="workspace-popover">
      <div class="workspace-list" aria-label="Workspaces">
        <Listbox
          ref="listbox"
          :modelValue="focused"
          @update:modelValue="choose"
          filter
          filterPlaceholder="Search workspaces"
          :options="app.data.workspace.list"
          optionLabel="workspace_name"
          dataKey="workspace_id"
          scrollHeight="50vh"
          @contextmenu.prevent
        >
          <template #option="{ option }">
            <div
              class="workspace-option"
              :class="{ 'not-member': option.is_member === false }"
              @contextmenu.prevent.stop="(event) => openMenu(event, option)"
            >
              <span :class="['pi', 'ph', workspaceIcon(option)]" aria-hidden="true" />
              <div class="workspace-text">
                <span>{{ option.workspace_name }}</span>
                <span v-if="option.workspace_description" class="workspace-description">{{
                  option.workspace_description
                }}</span>
              </div>
            </div>
          </template>
        </Listbox>
        <div class="workspace-footer">
          <Button
            label="Create workspace"
            icon="pi ph ph-plus"
            severity="secondary"
            text
            size="small"
            @click="dialog = 'create'"
          />
          <span class="workspace-hint">Right-click a workspace for its members and settings</span>
        </div>
      </div>
    </Popover>
    <ContextMenu ref="menu" :model="menuEntries" />
    <DialogWorkspaceOp v-model:action="dialog" :workspace="target" />
    <DialogWorkspaceMembership v-model:visible="membersDialog" :workspace="target" />
  </div>
</template>

<style scoped>
.switcher-button {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  width: 100%;
  min-height: 36px;
  padding: 0 var(--space-2);
  border: none;
  border-radius: 6px;
  background: none;
  color: inherit;
  font: inherit;
  cursor: pointer;
  text-align: left;
}
.switcher-button:hover {
  background: var(--p-content-hover-background);
}
.switcher-button:focus-visible {
  outline: 2px solid var(--p-primary-color);
  outline-offset: -2px;
}

.compact .switcher-button {
  justify-content: center;
  padding: 0;
}

.switcher-icon {
  font-size: 1.25rem;
}

.switcher-name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 700;
}

.switcher-caret {
  color: var(--p-text-muted-color);
}

.workspace-list {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  width: 320px;
  max-width: 90vw;
}

.workspace-option {
  display: flex;
  align-items: flex-start;
  gap: var(--space-2);
  width: 100%;
}
.workspace-option .ph {
  font-size: 1.15rem;
  color: var(--p-text-muted-color);
}
.workspace-option.not-member {
  opacity: 0.45;
}

.workspace-text {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.workspace-description,
.workspace-hint {
  font-size: var(--text-sm);
  color: var(--p-text-muted-color);
}

.workspace-footer {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: var(--space-1);
}
</style>
