<script setup>
import LedgerLevelSources from '@/lib/ledger/LedgerLevelSources.vue'

import { useCard } from './useCard.js'

// The batch scope's level block: what the ledger's level popover shows, with
// its ways down to the samples (docs/dev/assignment_ledger_and_card.md,
// section 4.4). Nothing for a batch peak with no formula.
const { levelBlock, openMember } = useCard()
</script>

<template>
  <section
    v-if="levelBlock"
    class="level-block"
    aria-label="Where the level comes from"
    data-testid="batch-level-block"
  >
    <LedgerLevelSources v-bind="levelBlock" @open-member="openMember" />
  </section>
</template>

<style scoped>
/* The popover's content at the card's width. */
.level-block :deep(.level-sources) {
  width: 100%;
  max-width: 100%;
  overflow-x: auto;
}
.level-block :deep(.split td) {
  padding-inline: 0.15rem;
}
/* Its two buttons stand beside each other, or wrap whole. */
.level-block :deep(.split .actions) {
  white-space: normal;
}
.level-block :deep(.split .actions .p-button) {
  padding: 0.15rem 0.25rem;
  white-space: nowrap;
}
</style>
