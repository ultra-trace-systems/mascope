<script setup>
import { computed } from 'vue'

import CardSection from './CardSection.vue'
import { useCard } from './useCard.js'

// What the batch decided against its samples' own runs: each batch stage
// that changed members' readings, with how many samples it changed, counted
// off each member's stage as the members read serves it (MAS-1315). A click
// on one narrows the members table to those samples, and again shows them
// all. A batch pin leaves no mark on a member, so its changes are said not to
// be counted rather than shown as 0 (docs/dev/assignment_ledger_and_card.md,
// section 4.4). Folded.
const { decided, membersStage, narrowMembers } = useCard()

const samples = (n) => `${n} sample${n === 1 ? '' : 's'}`
const changed = computed(() =>
  decided.value.decisions.reduce((sum, decision) => sum + decision.count, 0)
)
const summary = computed(() => {
  if (!decided.value.known) return 'not kept by an earlier run'
  const { decisions, uncounted } = decided.value
  if (!decisions.length) return uncounted.length ? 'a pin, not counted' : 'no sample changed'
  return `${decisions.length} decision${decisions.length === 1 ? '' : 's'}, ${samples(changed.value)}`
})
const toggle = (stage) => narrowMembers(membersStage.value === stage ? null : stage)
</script>

<template>
  <CardSection
    title="What the batch decided"
    :summary="summary"
    :summaryTooltip="summary"
    testid="section-batch-decided"
  >
    <p v-if="!decided.known" class="note" data-testid="decided-unknown">
      An earlier run's ledger does not keep what the batch changed in each sample. Open the current
      run to see it.
    </p>
    <template v-else>
      <ul v-if="decided.decisions.length" class="decisions">
        <li v-for="decision in decided.decisions" :key="decision.stage">
          <button
            type="button"
            class="decision"
            :class="{ active: membersStage === decision.stage }"
            :aria-pressed="membersStage === decision.stage ? 'true' : 'false'"
            :data-testid="`decided-${decision.stage}`"
            v-tooltip.top="
              membersStage === decision.stage
                ? 'Show every member again'
                : 'Show only these samples in Members'
            "
            @click="toggle(decision.stage)"
          >
            <span class="label">{{ decision.label }}</span>
            <span class="count" data-testid="decided-count"
              >changed {{ samples(decision.count) }}</span
            >
          </button>
        </li>
      </ul>
      <p v-else-if="!decided.uncounted.length" class="note" data-testid="decided-none">
        No batch stage changed what a sample's run assigned to this peak.
      </p>
    </template>
    <p v-for="line in decided.uncounted" :key="line" class="note" data-testid="decided-uncounted">
      {{ line }}
    </p>
  </CardSection>
</template>

<style scoped>
.decisions {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  margin: 0;
  padding: 0;
  list-style: none;
}
.decision {
  display: flex;
  justify-content: space-between;
  gap: 0.6rem;
  width: 100%;
  padding: 0.15rem 0.35rem;
  border: 1px solid transparent;
  border-radius: 4px;
  background: none;
  color: inherit;
  font: inherit;
  font-size: var(--card-text-sm);
  text-align: left;
  cursor: pointer;
}
.decision:hover .label,
.decision:focus-visible .label {
  text-decoration: underline;
}
.decision.active {
  border-color: var(--p-primary-color);
}
.count {
  flex: none;
  color: var(--p-text-muted-color);
}
.note {
  margin: 0;
  color: var(--p-text-muted-color);
  font-size: var(--card-text-sm);
}
</style>
