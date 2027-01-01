<script setup>
import { computed, useId, watch } from 'vue'

import Button from 'primevue/button'

import { OPEN_MATCH_ICON, OPEN_MATCH_LABEL } from '@/lib/ledger/openMatch.js'
import { SCOPE_BATCH } from '@/lib/ledger/scope.js'
import { useOpenMatch } from '@/lib/panes/PaneBrowserMatch/stores/openMatch.js'

import { useCard } from './useCard.js'

// *Open match* on the card of a target row (MAS-713, decided in MAS-1772):
// the ledger's row entry, for the row the card is open on. On This sample the
// card is the focused peak's, and its row names its target ion; on Whole
// batch the card is the batch peak's, and the match opens on the sample
// focused in the strip (lib/ledger/openMatch.js says what is offered when).
const props = defineProps({
  /** The card's scope, `sample` or `batch` (lib/ledger/scope.js). */
  scope: { type: String, required: true }
})

const { app, focusedAssignment, row: batchRow = null, targetAs } = useCard()
const openMatch = useOpenMatch()

const batch = computed(() => props.scope === SCOPE_BATCH)
const row = computed(() => (batch.value ? batchRow?.value : focusedAssignment.value) ?? null)
// A target compound names the row: the batch peak's consensus where its
// members agree on one (the batch ledger's Targets chip), the sample row's own
// target compound (the sample ledger's).
const target = computed(() =>
  batch.value ? targetAs.value != null : row.value?.target_compound_id != null
)

// Look up what the entry needs once the card is on a target row, and again on
// another row or sample (the collections are per sample), which also asks
// again after a look up that failed. And whenever the entry waits for a look
// up nobody started (the store's `lookupDue`): on Whole batch the focused
// sample's rows, which name the ion, arrive after the focus, and in either
// scope the batch's collections read again and forget what they held. The
// card stays open through both, and its entry would wait for good.
watch(
  [
    row,
    () => app.data.sample.focusedId,
    () => (row.value ? openMatch.lookupDue(row.value, props.scope, target.value) : null)
  ],
  () => {
    if (row.value) openMatch.request(row.value, props.scope, target.value)
  },
  { immediate: true }
)

const entry = computed(() =>
  row.value ? openMatch.entryFor(row.value, props.scope, target.value) : null
)
const reasonId = useId()
</script>

<template>
  <div v-if="entry" class="open-match">
    <!-- A wrapper carries the tooltip: a disabled button takes no pointer. -->
    <span v-tooltip.top="entry.why" class="open-match-wrap" data-testid="card-open-match-wrap">
      <Button
        :label="OPEN_MATCH_LABEL"
        :icon="entry.pending ? 'pi pi-spin pi-spinner' : OPEN_MATCH_ICON"
        size="small"
        text
        :disabled="entry.disabled"
        :aria-describedby="reasonId"
        data-testid="card-open-match"
        @click="openMatch.open(entry)"
      />
    </span>
    <span :id="reasonId" hidden>{{ entry.why }}</span>
  </div>
</template>

<style scoped>
/* A line of its own under the answer, at the card's left edge: the button's
   own padding would set it in from the formula above. */
.open-match {
  display: flex;
  margin-top: calc(-1 * var(--space-2));
}
.open-match-wrap {
  display: inline-flex;
}
.open-match :deep(.p-button) {
  padding-inline: 0;
}
</style>
