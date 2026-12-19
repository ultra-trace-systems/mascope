<script setup>
// The sidebar's Recent destination: the batches this account opened lately
// in this browser, newest first (stores/ui/recent.js). Opening one goes there
// as a shared link does, workspace, dataset and batch, and back to the batch.
// When each was opened reads as how long ago, the time itself in its
// tooltip, and moves on with the clock while the list is open. The breadcrumb
// names the page, so the list starts at its top, under no heading.
import { useIntervalFn, useNow } from '@vueuse/core'

import { BaseEmptyState } from '@/lib/base'
import { useLocation } from '@/lib/location'
import { destinationOf } from '@/lib/sidebar/destinations'
import { ago, dateTime } from '@/lib/sidebar/when'
import { useApp } from '@/stores'

const app = useApp()
const location = useLocation()
// Once a minute: what it says moves by the minute at the finest.
const now = useNow({ scheduler: (update) => useIntervalFn(update, 60 * 1000) })
const { label } = destinationOf('recent')

const open = (entry) =>
  location.apply({
    workspace: entry.workspace_id,
    dataset: entry.dataset_id,
    batch: entry.sample_batch_id
  })
</script>

<template>
  <section class="recent" :aria-label="label">
    <BaseEmptyState
      v-if="!app.ui.recent.entries.length"
      icon="pi ph ph-clock-counter-clockwise"
      title="No batches opened yet"
      hint="The batches you open show here, newest first, to open again in one click."
    />
    <ul v-else class="recent-list" aria-label="Recently opened batches">
      <li v-for="entry in app.ui.recent.entries" :key="entry.sample_batch_id">
        <button type="button" class="recent-entry" @click="open(entry)">
          <span class="pi ph ph-hash recent-icon" aria-hidden="true" />
          <span class="recent-name">{{ entry.sample_batch_name }}</span>
          <span class="recent-where">{{ entry.workspace_name }} › {{ entry.dataset_name }}</span>
          <span class="recent-when" v-tooltip.left="dateTime(entry.opened_utc)">{{
            ago(entry.opened_utc, now.getTime())
          }}</span>
        </button>
      </li>
    </ul>
  </section>
</template>

<style scoped>
/* The main area's whole height, the list scrolling in it. */
.recent {
  overflow-y: auto;
  padding: var(--space-2) var(--space-3);
}

.recent-list {
  margin: 0;
  padding: 0;
  list-style: none;
}

.recent-entry {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  grid-template-areas:
    'icon name when'
    'icon where when';
  align-items: center;
  column-gap: var(--space-2);
  width: 100%;
  padding: var(--space-2);
  border: none;
  border-bottom: 1px solid var(--p-content-border-color);
  background: none;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.recent-entry:hover {
  background: var(--p-content-hover-background);
}
.recent-entry:focus-visible {
  outline: 2px solid var(--p-primary-color);
  outline-offset: -2px;
}

.recent-icon {
  grid-area: icon;
  color: var(--p-text-muted-color);
}
.recent-name {
  grid-area: name;
  font-weight: 700;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.recent-where,
.recent-when {
  font-size: var(--text-sm);
  color: var(--p-text-muted-color);
}
.recent-where {
  grid-area: where;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.recent-when {
  grid-area: when;
}
</style>
