<script setup>
// The navigation sidebar's foot: Notifications, Help, Settings and the fold,
// then the account signed in. Notifications and Settings open the drawer on
// their tab. Help is a small menu with help mode (Alt+H) and the user
// documentation, which sat as two unlabelled icons over the chart tabs. The
// account row says who is signed in, and opens Settings, About and Log out,
// as Linear, Slack and GitHub put them.
//
// In the rail each is an icon with its name in a tooltip, the account its
// initial.
import { computed, ref } from 'vue'

import Menu from 'primevue/menu'

import { useApp } from '@/stores'
import NotificationOverlay from '@/lib/toolbars/ToolbarAppFilters/SidebarMenu/NotificationOverlay.vue'
import { useSidebarMenu } from '@/lib/toolbars/ToolbarAppFilters/SidebarMenu/state.js'

defineProps({
  // The rail's foot: icons alone.
  compact: {
    type: Boolean,
    default: false
  }
})

const app = useApp()
const drawer = useSidebarMenu()
const vHelp = app.ui.help.directive()

const sidebar = computed(() => app.ui.sidebar)

const openDrawer = (tab) => {
  drawer.tab = tab
  drawer.open = true
  sidebar.value.closeFlyout()
}

const toggleLabel = computed(() =>
  sidebar.value.rail ? 'Expand the sidebar' : 'Collapse the sidebar'
)

const helpMenu = ref()
const helpItems = computed(() => [
  {
    label: 'Help mode',
    icon: 'pi pi-question-circle',
    shortcut: 'Alt+H',
    checked: app.ui.help.active,
    command: () => app.ui.help.toggle()
  },
  {
    // The bundled user guide, served at /docs/, in a tab of its own.
    label: 'Documentation',
    icon: 'pi ph ph-book-open',
    url: '/docs/',
    target: '_blank'
  }
])

const user = computed(() => app.auth.user ?? {})
const name = computed(() => user.value.username ?? '')
const initial = computed(() => name.value.trim().charAt(0).toUpperCase() || '?')
const role = computed(() => {
  const role = user.value.role_name ?? ''
  return role.charAt(0).toUpperCase() + role.slice(1)
})

const accountMenu = ref()
const accountItems = [
  { label: 'Settings', icon: 'pi ph ph-gear-six', command: () => openDrawer('settings') },
  { label: 'About', icon: 'pi ph ph-info', command: () => openDrawer('about') },
  { separator: true },
  { label: 'Log out', icon: 'pi ph ph-sign-out', command: () => app.auth.logout() }
]

const helpCard = {
  message: `
    <h1>Help</h1>
    <p>
      <b>Help mode</b> shows cards, such as this one, that explain what each part of the
      page does. Turn it on or off here, or with <code>alt+h</code>.
    </p>
    <p><b>Documentation</b> opens the Mascope user guide in a new tab.</p>
  `
}
</script>

<template>
  <ul :class="compact ? ['rail-list', 'rail-foot'] : ['foot']" aria-label="Account and app">
    <li>
      <button
        type="button"
        :class="compact ? 'rail-button' : 'destination'"
        aria-label="Notifications"
        v-tooltip.right="compact ? 'Notifications' : null"
        @click="openDrawer('notifications')"
      >
        <NotificationOverlay>
          <span class="pi ph ph-bell" aria-hidden="true" />
        </NotificationOverlay>
        <span v-if="!compact">Notifications</span>
      </button>
    </li>
    <li>
      <button
        type="button"
        :class="[compact ? 'rail-button' : 'destination', { on: app.ui.help.active }]"
        aria-label="Help"
        aria-haspopup="menu"
        v-tooltip.right="compact ? 'Help' : null"
        v-help.right="helpCard"
        @click="(event) => helpMenu.toggle(event)"
      >
        <span class="pi ph ph-question" aria-hidden="true" />
        <span v-if="!compact">Help</span>
      </button>
    </li>
    <li>
      <button
        type="button"
        :class="compact ? 'rail-button' : 'destination'"
        aria-label="Settings"
        v-tooltip.right="compact ? 'Settings' : null"
        @click="openDrawer('settings')"
      >
        <span class="pi ph ph-gear-six" aria-hidden="true" />
        <span v-if="!compact">Settings</span>
      </button>
    </li>
    <li>
      <button
        type="button"
        :class="compact ? 'rail-button' : 'destination'"
        :aria-label="toggleLabel"
        v-tooltip.right="toggleLabel"
        @click="sidebar.toggle()"
      >
        <span class="pi ph ph-sidebar-simple" aria-hidden="true" />
        <span v-if="!compact">Collapse</span>
      </button>
    </li>
    <li>
      <button
        type="button"
        :class="compact ? 'rail-button' : ['destination', 'account']"
        :aria-label="`Account: ${name}`"
        aria-haspopup="menu"
        v-tooltip.right="compact ? `Account: ${name}` : null"
        @click="(event) => accountMenu.toggle(event)"
      >
        <span class="avatar" aria-hidden="true">{{ initial }}</span>
        <span v-if="!compact" class="account-text">
          <span class="account-name">{{ name }}</span>
          <span v-if="role" class="account-role">{{ role }}</span>
        </span>
      </button>
    </li>
  </ul>
  <Menu ref="helpMenu" :model="helpItems" popup>
    <template #item="{ item, props: itemProps }">
      <a
        class="p-menu-item-link"
        v-bind="itemProps.action"
        :href="item.url"
        :target="item.target"
        :rel="item.target ? 'noopener' : undefined"
      >
        <span :class="['p-menu-item-icon', item.icon]" aria-hidden="true" />
        <span class="p-menu-item-label">{{ item.label }}</span>
        <span v-if="item.checked" class="pi pi-check menu-check" aria-label="on" />
        <kbd v-if="item.shortcut" class="menu-shortcut">{{ item.shortcut }}</kbd>
      </a>
    </template>
  </Menu>
  <Menu ref="accountMenu" :model="accountItems" popup />
</template>

<style scoped>
/* The list itself, as the sidebar resets its own; its padding, gap and place
   at the bottom are the sidebar's (AppSidebar.vue, .foot and .rail-list). */
ul {
  margin: 0;
  padding: 0;
  list-style: none;
}

/* Who is signed in: the initial in a disc, the name, and the role under it. */
.destination.account {
  min-height: 40px;
  border-top: 1px solid var(--p-content-border-color);
  border-radius: 0 0 4px 4px;
}
.avatar {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  border-radius: 50%;
  background: var(--p-surface-300);
  color: var(--p-text-color);
  font-size: var(--text-sm);
  font-weight: 700;
}
:root.darkmode .avatar {
  background: var(--p-surface-600);
}
.account-text {
  display: flex;
  flex-direction: column;
  min-width: 0;
  line-height: 1.2;
}
.account-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.account-role {
  font-size: var(--text-sm);
  color: var(--p-text-muted-color);
}

.menu-check {
  margin-left: auto;
  font-size: var(--text-sm);
}
.menu-shortcut {
  margin-left: auto;
  font-family: inherit;
  font-size: var(--text-sm);
  color: var(--p-text-muted-color);
}
.menu-check + .menu-shortcut {
  margin-left: var(--space-2);
}
</style>
