<script setup>
import { nextTick, ref, watch } from 'vue'

import Skeleton from 'primevue/skeleton'

import { BaseLoadError } from '@/lib/base'
import { useBatchPeakCard } from '@/lib/panes/PaneBrowserMatch/stores/batchPeakCard.js'

import CardAnswer from './card/CardAnswer.vue'
import CardBatchAcross from './card/CardBatchAcross.vue'
import CardBatchDecided from './card/CardBatchDecided.vue'
import CardBatchLevel from './card/CardBatchLevel.vue'
import CardBatchMembers from './card/CardBatchMembers.vue'
import CardBatchVerdictBar from './card/CardBatchVerdictBar.vue'
import CardFrame from './card/CardFrame.vue'
import CardOpenMatch from './card/CardOpenMatch.vue'
import CardRunNotice from './card/CardRunNotice.vue'
import CardSamplesStrip from './card/CardSamplesStrip.vue'
import CardSkeleton from './card/CardSkeleton.vue'
import CardWhy from './card/CardWhy.vue'
import { useBatchCard } from './card/useBatchCard.js'
import { provideCard } from './card/useCard.js'

// The inspector card's batch scope: the batch peak the batch ledger opened
// (docs/dev/assignment_ledger_and_card.md, section 4.4). Its answer, notice
// and Why box are the sample card's own sections on another model
// (card/useBatchCard.js); the level block, the samples strip, the folded
// sections (Across the batch in full, what the batch decided, the members)
// and the verdict bar pinned at the foot are its own. The Tab order is the
// page's: the sections after Why, the bar last.
// It says nothing of where it sits: the layout gives it a column, and the way
// to close it.
const batchPeakCard = useBatchPeakCard()
const card = useBatchCard()
provideCard(card)
defineExpose(card)
const { app, row, state, goneLine, loading, membersError, loadMembers } = card

// Opened, the card takes the focus on its heading, whatever state it is in.
const root = ref(null)
watch(
  () => batchPeakCard.focusHeading,
  async (asked) => {
    if (!asked) return
    batchPeakCard.focusHeading = false
    await nextTick()
    root.value?.querySelector('[data-card-heading]')?.focus()
  },
  { immediate: true }
)

// Escape gives the focus back to the row. It is then the card's alone: the
// ledger's lens, which Escape closes too, stays open. With no row to go back
// to, Escape is left to the lens.
function onEscape(event) {
  if (batchPeakCard.returnToRow()) event.preventDefault()
}
</script>

<template>
  <div
    ref="root"
    class="batch-peak-root"
    data-testid="batch-peak-card"
    @keydown.esc="onEscape"
    v-help.top="{
      message: `
        <h1>Batch Peak</h1>
        <p>
        One m/z followed across the samples of the batch: the consensus
        formula and how many samples agree with it, the samples its
        identification level comes from, and the reasons for its tier.
        </p>
        <p>
        In the strip, each tick is a sample that has the peak, in acquisition
        order, and a gap is a sample without it. Click a tick, or a row under
        <b>Members</b>, to open that sample's card;
        <b>Open the batch peak</b> there brings you back. <b>Escape</b>
        returns the keyboard to the peak's row in the ledger.
        </p>
        <p>
        The sections below list what the batch stages found for the peak,
        which samples they changed, and each sample's own result. Record a
        verdict for the whole batch at the bottom.
        </p>`,
      doc: app.ui.help.docUrl('how-it-works/peak-assignment/#a-batch-peaks-card')
    }"
  >
    <CardFrame v-if="row">
      <CardAnswer />
      <CardOpenMatch scope="batch" />
      <CardRunNotice />
      <CardBatchLevel />
      <CardSkeleton v-if="loading" batch />
      <template v-else>
        <BaseLoadError
          v-if="membersError"
          :error="membersError"
          :onRetry="loadMembers"
          data-testid="members-error"
        />
        <CardSamplesStrip v-else />
        <CardWhy />
        <div>
          <CardBatchAcross />
          <template v-if="!membersError">
            <CardBatchDecided />
            <CardBatchMembers />
          </template>
        </div>
      </template>
      <CardBatchVerdictBar />
    </CardFrame>
    <CardFrame v-else :data-testid="`batch-peak-${state}`">
      <div class="heading" role="heading" aria-level="2" tabindex="-1" data-card-heading>
        Batch peak
      </div>
      <template v-if="state === 'loading'">
        <Skeleton width="45%" height="1rem" />
        <CardSkeleton batch />
      </template>
      <BaseLoadError
        v-else-if="state === 'error'"
        :error="app.data.batchPeak.error"
        fallback="Could not load the batch peaks."
        :onRetry="() => app.data.batchPeak.load('retry')"
      />
      <div v-else class="gone">{{ goneLine }}</div>
    </CardFrame>
  </div>
</template>

<style scoped>
.batch-peak-root {
  width: 100%;
}
.heading {
  font-size: var(--card-text-lg);
  font-weight: 700;
}
.gone {
  font-size: var(--card-text-sm);
}
</style>
