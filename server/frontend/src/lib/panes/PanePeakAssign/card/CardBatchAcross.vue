<script setup>
import { computed } from 'vue'

import { BaseEvidenceBadge } from '@/lib/base'
import { groupName } from '@/lib/ledger/groups.js'
import CardSection from './CardSection.vue'
import { useCard } from './useCard.js'

// The batch scope's Across the batch, in full: each of the batch peak's
// readings with its line and its whole reading, where the ledger's cell
// shows three badges and a "+n" (docs/dev/assignment_ledger_and_card.md,
// section 4.4). A reading that spans other rows names its group, as
// `batch_groups` serves it, and a click opens the batch ledger's lens on it.
// Folded, its badges on the folded line.
const { across, openLens } = useCard()

const summary = computed(
  () => `${across.value.length} reading${across.value.length === 1 ? '' : 's'}`
)
const groupLabel = (group) =>
  `${groupName(group)}: see its ${group.members.length} rows together in the ledger`
</script>

<template>
  <CardSection
    v-if="across.length"
    title="Across the batch"
    :summary="summary"
    :summaryTooltip="summary"
    testid="section-batch-across"
  >
    <template #summary>
      <span class="badges" data-testid="batch-badges">
        <BaseEvidenceBadge
          v-for="reading in across"
          :key="reading.id"
          :mark="reading.id"
          :record="reading.record"
          quiet
        />
      </span>
      {{ summary }}
    </template>
    <ul class="readings">
      <li
        v-for="reading in across"
        :key="reading.id"
        class="reading"
        :data-testid="`batch-reading-${reading.id}`"
      >
        <BaseEvidenceBadge :mark="reading.id" :record="reading.record" quiet />
        <div class="body">
          <span class="label">{{ reading.label }}</span>
          <span class="text" data-testid="batch-reading-text">{{ reading.text }}</span>
          <button
            v-if="reading.group"
            type="button"
            class="group"
            data-testid="batch-reading-group"
            @click="openLens(reading.group)"
          >
            <span class="pi ph ph-rows" aria-hidden="true" />
            {{ groupLabel(reading.group) }}
          </button>
        </div>
      </li>
    </ul>
  </CardSection>
</template>

<style scoped>
.badges {
  display: inline-flex;
  gap: 0.2rem;
  margin-right: 0.3rem;
  vertical-align: middle;
}
.readings {
  display: flex;
  flex-direction: column;
  gap: 0.55rem;
  margin: 0;
  padding: 0;
  list-style: none;
}
.reading {
  display: flex;
  align-items: flex-start;
  gap: 0.45rem;
}
.body {
  display: flex;
  flex-direction: column;
  gap: 0.15rem;
  min-width: 0;
}
.label {
  font-size: var(--card-text-sm);
  font-weight: 500;
}
/* The reading in full, its own line breaks kept. */
.text {
  font-size: var(--card-text-sm);
  line-height: 1.35;
  white-space: pre-line;
  overflow-wrap: anywhere;
}
.group {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  align-self: flex-start;
  padding: 0;
  border: none;
  background: none;
  color: var(--p-primary-color);
  font: inherit;
  font-size: var(--card-text-sm);
  text-align: left;
  cursor: pointer;
}
.group:hover,
.group:focus-visible {
  text-decoration: underline;
}
</style>
