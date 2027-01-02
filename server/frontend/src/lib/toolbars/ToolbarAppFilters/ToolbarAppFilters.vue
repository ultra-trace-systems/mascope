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
// only: Raw files, Find samples and Recent are lists of their own, which
// nothing here filters. They stay mounted, and come back as they were with the
// batch.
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
          On the left, the breadcrumb of where you are: workspace, dataset,
          batch and sample, then the target collection and the open ion, or the
          ledger row you picked. Click a crumb to go back up to it, right click
          it for its menu; the … after the batch opens the batch's. Where the
          names do not fit, the workspace shrinks to its icon and the levels
          after it fold into a … that lists them. The arrows
          beside the batch and the sample step to the previous or next one.
          While Raw files, Find samples or Recent is open, its name comes first,
          and the batch behind it is dimmed: click it to go back. Notifications,
          help, settings and your account are at the foot of the navigation
          sidebar.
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
      <SidebarMenu>
        <LocationShareButton />
      </SidebarMenu>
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

/* One line, whatever the window's width: the chips keep their size, and the
   breadcrumb takes what they leave, its names cut with an ellipsis and its
   levels folded (SidebarMenu/crumbFold.js). Wrapped, the chips fell over the panes. */
.filters {
  flex-wrap: nowrap;
}
.filters :deep(.p-toolbar-start) {
  flex: 1 1 0;
  min-width: 0;
}
.filters :deep(.p-toolbar-center),
.filters :deep(.p-toolbar-end) {
  flex: 0 0 auto;
}
</style>
