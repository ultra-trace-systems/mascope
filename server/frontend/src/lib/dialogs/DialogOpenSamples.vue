<script setup>
import Dialog from 'primevue/dialog'
import Button from 'primevue/button'
import Tag from 'primevue/tag'

import { locationFor, timeWindowLabel } from '@/lib/sampleLinks'

// The picker of a raw file's samples when they are in more than one batch
// (docs/dev/raw_file_sample_links.md, section 4.4). Each batch is a group
// headed by its chain, the person's own workspaces first, with its items
// under it. Opening is a button, never a row click, so it is reached from the
// keyboard and read out as what it does. The dialog only says where to go:
// it emits the location, and its owner goes there.

const visible = defineModel('visible')

defineProps({
  // The file's items grouped by batch (groupByBatch in lib/sampleLinks.js).
  groups: { type: Array, default: () => [] },
  // The file's name, for the title.
  filename: { type: String, default: '' }
})

const emit = defineEmits(['open'])

const chain = (group) => [group.workspace_name, group.dataset_name, group.sample_batch_name]

const typeLabel = (group) =>
  group.sample_batch_type === 'ACQUISITION' ? 'Acquisition' : 'Analysis'

const itemName = (item) => item.sample_item_name || item.sample_item_id

const polarityLabel = (item) => (item.polarity ? `Polarity ${item.polarity}` : null)

const openGroup = (group) => emit('open', locationFor(group))
const openItem = (group, item) => emit('open', locationFor(group, [item]))
</script>

<template>
  <Dialog
    v-model:visible="visible"
    :header="filename ? `Samples of ${filename}` : 'Samples of the file'"
    modal
    dismissableMask
    class="dialog-open-samples"
    style="width: min(44rem, 95vw)"
  >
    <p class="intro">Its samples are in {{ groups.length }} batches. Open one:</p>
    <ul class="groups">
      <li
        v-for="group in groups"
        :key="group.sample_batch_id"
        class="group"
        :data-batch="group.sample_batch_id"
      >
        <div class="group-head">
          <span class="chain">
            <template v-for="(part, index) in chain(group)" :key="index">
              <span v-if="index > 0" class="separator">{{ ' > ' }}</span>
              <span :class="{ batch: index === 2 }">{{ part }}</span>
            </template>
          </span>
          <Tag :value="typeLabel(group)" severity="secondary" class="tag" />
          <Tag
            v-if="group.workspace_status === 'archived'"
            value="Archived"
            severity="warn"
            class="tag"
          />
          <Button
            class="open-group"
            label="Open in this batch"
            :aria-label="`Open in this batch: ${chain(group).join(' > ')}`"
            icon="pi pi-arrow-right"
            iconPos="right"
            size="small"
            @click="openGroup(group)"
          />
        </div>
        <ul class="items">
          <li v-for="item in group.items" :key="item.sample_item_id" class="item">
            <span class="item-name" :title="itemName(item)">{{ itemName(item) }}</span>
            <span v-if="polarityLabel(item)" class="item-meta">{{ polarityLabel(item) }}</span>
            <span v-if="timeWindowLabel(item)" class="item-meta">{{ timeWindowLabel(item) }}</span>
            <Button
              class="open-item"
              label="Open"
              :aria-label="`Open the sample ${itemName(item)}`"
              size="small"
              text
              @click="openItem(group, item)"
            />
          </li>
        </ul>
      </li>
    </ul>
  </Dialog>
</template>

<style scoped>
.intro {
  margin-top: 0;
}

.groups,
.items {
  list-style: none;
  margin: 0;
  padding: 0;
}

.group + .group {
  margin-top: var(--space-3);
  padding-top: var(--space-3);
  border-top: 1px solid var(--p-content-border-color);
}

/* One line: a long chain wraps inside its own space, and the tags and the
   button keep theirs at the end. */
.group-head {
  display: flex;
  align-items: center;
  gap: var(--space-2);
}

.group-head > :not(.chain) {
  flex: 0 0 auto;
}

.chain {
  flex: 1 1 auto;
  min-width: 0;
  overflow-wrap: anywhere;
}

.separator {
  white-space: pre;
  opacity: 0.6;
}

.chain .batch {
  font-weight: 600;
}

.tag {
  font-size: var(--text-sm);
}

.items {
  margin-top: var(--space-1);
  padding-left: var(--space-3);
}

.item {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  min-height: 2rem;
}

.item-name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.item-meta {
  flex: 0 0 auto;
  opacity: 0.7;
  font-size: var(--text-sm);
}
</style>
