<script setup>
import { computed, ref } from 'vue'
import Button from 'primevue/button'
import Popover from 'primevue/popover'

import { BaseVerdictBadge } from '@/lib/base'
import LedgerVerdictPopover from '@/lib/ledger/LedgerVerdictPopover.vue'
import { usePopoverFit } from '@/lib/popoverFit'
import { VERDICT_META } from '@/lib/verification'
import { useCard } from './useCard.js'

// The batch scope's verdict bar, pinned at the card's foot as the sample
// card's is (docs/dev/assignment_ledger_and_card.md, section 4.4): the
// batch-level verdict on the batch peak's species, and the way to record or
// change it. The form is the batch ledger's own (LedgerVerdictPopover), so the
// bar writes what the Verdict column's popover writes, through the same store,
// and a verdict set in either place shows in the other at once.
//
// Where nothing may be recorded here - a viewer, an earlier run, a batch peak
// with no consensus - the button shows disabled with the reason under it.
const { app, row, batchVerdict, verdictBlocked } = useCard()

const record = computed(() => batchVerdict.value.record)
const stale = computed(() => batchVerdict.value.stale)
const staleText = computed(() => {
  if (!stale.value) return ''
  const label = VERDICT_META[record.value.verdict]?.label ?? record.value.verdict
  return `${label} as ${record.value.assigned_formula}: the consensus is now ${
    row.value.consensus_formula ?? 'unassigned'
  }. Re-judge or retract.`
})

const form = ref(null)
const { on: formFit } = usePopoverFit(form)
const toggle = (event) => form.value?.toggle(event)
</script>

<template>
  <div
    class="verdict-bar"
    data-testid="batch-verdict-bar"
    v-help.right="{
      title: 'Batch-level verdict',
      message: `One verdict per species at this batch peak. It applies to every sample of the
        batch that has no verdict of its own; a sample's own verdict takes precedence. The
        <b>Verdict</b> column of the batch ledger shows and records the same verdict.`,
      doc: app.ui.help.docUrl('how-it-works/peak-assignment/#verifying-assignments')
    }"
  >
    <div class="current" :class="{ stale }">
      <template v-if="record">
        <BaseVerdictBadge :record="record" data-testid="batch-verdict-recorded" />
        <span class="caption">at batch level</span>
      </template>
      <span v-else class="caption" data-testid="batch-verdict-none">No batch-level verdict</span>
      <Button
        :label="record ? 'Change' : 'Judge the batch peak'"
        :icon="record ? 'pi ph ph-pencil-simple' : 'pi ph ph-gavel'"
        size="small"
        :text="Boolean(record)"
        severity="secondary"
        class="judge"
        aria-haspopup="dialog"
        data-testid="batch-verdict-open"
        :disabled="Boolean(verdictBlocked)"
        v-tooltip.top="record ? 'Change or retract the batch-level verdict' : ''"
        @click="toggle"
      />
    </div>
    <div v-if="stale" class="stale-text" data-testid="batch-verdict-stale">{{ staleText }}</div>
    <div v-if="verdictBlocked" class="blocked" data-testid="batch-verdict-blocked">
      <span class="pi ph ph-lock-simple" aria-hidden="true" /> {{ verdictBlocked }}
    </div>
    <Popover ref="form" aria-label="Batch-level verdict" v-on="formFit">
      <LedgerVerdictPopover
        v-if="row"
        scope="batch"
        :row="row"
        :record="record"
        :stale="stale"
        @done="form?.hide()"
      />
    </Popover>
  </div>
</template>

<style scoped>
/* Pinned at the foot of the scrolling card, on the card's own ground, so the
   sections scroll under it, as the sample card's bar is (CardVerdictBar). */
.verdict-bar {
  position: sticky;
  bottom: 0;
  z-index: 1;
  display: flex;
  flex-direction: column;
  gap: 0.3rem;
  margin: 0 -1rem -0.9rem;
  padding: 0.5rem 1rem 0.6rem;
  border-top: 1px solid var(--p-content-border-color);
  border-radius: 0 0 8px 8px;
  background: var(--p-content-background);
}
.current {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}
.caption {
  color: var(--p-text-muted-color);
  font-size: var(--card-text-sm);
}
.judge {
  margin-left: auto;
}
/* A verdict about a formula the consensus has since left, as the ledger's
   popover outlines it. */
.current.stale {
  padding: 0.25rem 0.4rem;
  border: 1px solid var(--state-warning);
  border-radius: 4px;
}
.stale-text {
  color: var(--state-warning);
  font-size: var(--card-text-sm);
}
.blocked {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  color: var(--p-text-muted-color);
  font-size: var(--card-text-sm);
}
</style>
