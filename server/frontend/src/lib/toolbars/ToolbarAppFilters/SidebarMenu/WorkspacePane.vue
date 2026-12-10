<script setup>
import { ref, watch, watchEffect, computed, nextTick } from 'vue'

import Button from 'primevue/button'
import Listbox from 'primevue/listbox'
import ContextMenu from 'primevue/contextmenu'

import { useApp } from '@/stores'
import { DialogWorkspaceOp, DialogWorkspaceMembership } from '@/lib/dialogs'
import { workspaceIcon } from '@/stores/data/modules/workspace'

import { useSidebarMenu } from './state.js'

const app = useApp()
const sidebarMenu = useSidebarMenu()
const open = computed(() => sidebarMenu.open && sidebarMenu.tab === 'workspaces')

const dialog = ref()
const membersDialog = ref(false)
const workspaceContextMenu = ref()
const selectedWorkspace = ref(null)

watch(
  () => app.data.workspace.focused,
  async (value) => {
    if (value && sidebarMenu.open) {
      // Don't close the sidebar while a dialog (e.g. membership) is open.
      // workspace reloads re-trigger this watcher without the user switching.
      if (document.querySelector('.p-dialog-mask')) return
      await nextTick()
      sidebarMenu.open = false
    }
  }
)

const layer = 'sidebar_workspaces_tab'
watchEffect(() => {
  if (open.value) {
    app.ui.help.set(layer)
  }
})

const vHelpLayer = app.ui.help.directive(layer)
</script>

<template>
  <div
    v-help-layer.right="{
      message: `
      <b>Workspaces</b>
      <p>
        Select and manage workspaces. Workspaces group datasets together
        and serve as the access control boundary. Click on a workspace to select it.
      </p>
      <p>
        The access control boundary ensures that only members of a workspace can access it.
        The role of each member determines their level of access (read/write/manage).
      </p>
      <p>Right click on a workspace to manage its members, edit its details, or delete it.</p>
      <p>Click on the Create button to create a new workspace. Then add members to it if desired.</p>
      `,
      doc: app.ui.help.docUrl('concepts/#workspaces-and-sharing')
    }"
    class="workspace-pane"
  >
    <div class="row" style="align-items: center">
      <h2>Workspaces</h2>
      <Button
        icon="pi pi-plus"
        @click="
          (event) => {
            dialog = 'create'
          }
        "
        label="Create"
        style="float: right"
      />
    </div>
    <section>
      <Listbox
        :modelValue="app.data.workspace.focused"
        @update:modelValue="
          (value) => {
            if (value) {
              app.data.workspace.focused = value
            } else if (!value && sidebarMenu.open) {
              sidebarMenu.open = false
            }
          }
        "
        @contextmenu.prevent
        filter
        :filterPlaceholder="'Search workspaces'"
        :options="app.data.workspace.list"
        optionLabel="workspace_name"
      >
        <template #option="{ option }">
          <div
            class="row"
            style="gap: 1rem; width: 100%; justify-content: flex-start"
            :style="option.is_member === false ? { opacity: 0.45 } : {}"
            @contextmenu="
              (event) => {
                event.preventDefault()
                selectedWorkspace = option
                workspaceContextMenu.toggle(event)
              }
            "
          >
            <span
              :class="['pi', 'ph', workspaceIcon(option)]"
              style="font-size: 1.5rem; opacity: 0.3"
            />
            <div class="col" style="gap: 1rem; align-items: flex-start">
              {{ option.workspace_name }}
              <span style="opacity: 0.5">{{ option.workspace_description }}</span>
            </div>
          </div>
        </template>
      </Listbox>
    </section>
  </div>
  <ContextMenu
    ref="workspaceContextMenu"
    appendTo="self"
    :model="[
      {
        label: 'Manage members',
        icon: 'pi pi-users',
        command: () => {
          membersDialog = true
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
  <DialogWorkspaceOp v-model:action="dialog" :workspace="selectedWorkspace" />
  <DialogWorkspaceMembership v-model:visible="membersDialog" :workspace="selectedWorkspace" />
</template>

<style scoped>
/* The list fills what the drawer leaves below the pane's header and scrolls
   in it: the pane is a flex column that takes the drawer's height
   (SidebarMenu.vue), and every box down to the list's scroller takes what is
   left of it, with min-height 0 so a long list does not push it taller. */
.workspace-pane {
  flex: 1 0 auto;
  display: flex;
  flex-direction: column;
}

.workspace-pane > section,
.workspace-pane :deep(.p-listbox),
.workspace-pane :deep(.p-listbox-list-container) {
  flex: 1 1 0;
  min-height: 0;
}

.workspace-pane > section,
.workspace-pane :deep(.p-listbox) {
  display: flex;
  flex-direction: column;
}
</style>
