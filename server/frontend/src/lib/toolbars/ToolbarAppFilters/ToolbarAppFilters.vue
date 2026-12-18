<script setup>
import { computed, ref } from 'vue'

import Toolbar from 'primevue/toolbar'

import { useApp } from '@/stores'
import { BaseBrandLogo } from '@/lib/base'

import AppFilterChips from './AppFilterChips.vue'
import LocationShareButton from './LocationShareButton.vue'

import { SidebarMenu } from './SidebarMenu'

const app = useApp()

const filtering = ref(false)
// The chips filter the open batch's views, so they show with the batch view
// only: Raw files and Recent are lists of their own, which nothing here
// filters. They stay mounted, and come back as they were with the batch.
const chipsShown = computed(() => filtering.value && !app.ui.destination.active)
</script>

<template>
  <Toolbar
    class="filters"
    :pt="
      app.ui.help.bottom(
        `
        <h1>Topbar</h1>
        <p>
          On the left, the breadcrumb of where you are: workspace, dataset and
          batch. While Raw files or Recent is open, its name comes first, and
          the batch behind it is dimmed: click it to go back.
          Notifications, help, settings and your account are at the foot of the
          navigation sidebar.
        </p>
        <p>
          On the right, there are filter chips reflecting the open batch's data
          selection. They show with the batch, not on Raw files or Recent.
        </p>
      `,
        { doc: app.ui.help.docUrl('getting-started/first-steps/#the-dashboard-at-a-glance') }
      )
    "
  >
    <template #start>
      <div class="row">
        <SidebarMenu />
        <LocationShareButton />
      </div>
    </template>
    <template #center>
      <BaseBrandLogo v-show="!app.data.batch.focused" />
    </template>
    <template #end>
      <div class="row">
        <AppFilterChips v-model:filtering="filtering" v-show="chipsShown" />
      </div>
    </template>
  </Toolbar>
</template>

<style scoped>
.filters {
  font-size: var(--text-base);
}

.filters :deep(.p-toolbar) {
  padding: 0.3rem;
}
</style>
