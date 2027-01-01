<script setup>
import { computed } from 'vue'

import { num } from '@/lib/formatters'
import { memberName, stageLabel } from './batchReadings.js'
import CardSection from './CardSection.vue'
import { useCard } from './useCard.js'

// The batch peak's members, one row per sample that holds it, ordered as the
// strip is, by acquisition time (docs/dev/assignment_ledger_and_card.md,
// section 4.4): its sample, when it was acquired, its intensity, the formula
// it reads, its tier and level, whether it carries the batch's pin, and
// whether a batch decision changed it. A member on another formula than the
// consensus says so in its formula cell, and one the batch reads otherwise
// than its run names its run's formula under its own.
// A row opens that sample's card, as a strip tick does. *What the batch
// decided* narrows it to one decision's samples. Folded.
const { memberTable, memberCount, membersStage, narrowMembers, openMember } = useCard()

const summary = computed(() =>
  membersStage.value
    ? `${memberTable.value.length} of ${memberCount.value}, ${stageLabel(membersStage.value)}`
    : `${memberCount.value} sample${memberCount.value === 1 ? '' : 's'}`
)

const pad = (n) => String(n).padStart(2, '0')
function when(value) {
  const at = new Date(value ?? NaN)
  if (Number.isNaN(at.getTime())) return '-'
  return (
    `${at.getFullYear()}-${pad(at.getMonth() + 1)}-${pad(at.getDate())} ` +
    `${pad(at.getHours())}:${pad(at.getMinutes())}`
  )
}
const intensity = (member) =>
  member.intensity == null ? '-' : num.peakIntensity.format(member.intensity)
// An earlier run's members are not read, so their level is not known there.
const levelText = (member) => (member.levelKnown ? (member.level ?? 'no level') : '-')
// What its run reads, where the batch reads the sample otherwise.
const runText = (member) =>
  member.runFormula ? ` Its own run assigned ${member.runFormula}, which the batch changed.` : ''
const formulaTooltip = (member) => {
  if (member.other) return `Has ${member.formula}, not the batch's consensus.${runText(member)}`
  if (member.formula && member.runFormula)
    return `The batch assigned ${member.formula}.${runText(member)}`
  if (member.runFormula) return `Its own run assigned ${member.runFormula}, which the batch changed`
  if (!member.formula) return 'Its formula is not known here'
  return ''
}
</script>

<template>
  <CardSection
    title="Members"
    :summary="summary"
    :summaryTooltip="summary"
    testid="section-members"
  >
    <div v-if="membersStage" class="narrowed" data-testid="members-narrowed">
      <span>Only the samples {{ stageLabel(membersStage) }} changed.</span>
      <button
        type="button"
        class="show-all"
        data-testid="members-show-all"
        @click="narrowMembers(null)"
      >
        Show all
      </button>
    </div>
    <div class="table-wrap">
      <table class="members" data-testid="members-table">
        <thead>
          <tr>
            <th scope="col">Sample, acquired</th>
            <th scope="col">Formula, tier, level</th>
            <th scope="col" class="num">Intensity</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="member in memberTable"
            :key="member.sample_item_id"
            data-testid="member-row"
            :class="{ other: member.other }"
            @click="openMember(member.member)"
          >
            <th scope="row">
              <button
                type="button"
                class="sample-link"
                data-testid="member-open"
                :aria-label="`Open ${member.name}`"
                @click.stop="openMember(member.member)"
              >
                {{ member.name }}
              </button>
              <span class="sub" data-testid="member-time">{{ when(member.datetime) }}</span>
            </th>
            <td class="formula" data-testid="member-formula" v-tooltip.top="formulaTooltip(member)">
              <span v-if="member.other" class="other-mark" data-testid="member-other">other: </span>
              <span
                v-else-if="member.runFormula && !member.formula"
                class="run-mark"
                data-testid="member-run"
                >run:
              </span>
              <span class="mono" data-testid="member-formula-text">{{
                member.formula ?? member.runFormula ?? '-'
              }}</span>
              <span
                v-if="member.formula && member.runFormula"
                class="sub"
                data-testid="member-run-reads"
                ><span class="run-mark">its run: </span
                ><span class="mono">{{ member.runFormula }}</span></span
              >
              {{ ' ' }}
              <span class="sub" data-testid="member-tier-level"
                >{{ memberName(member) }} &middot; {{ levelText(member)
                }}<template v-if="member.pinned">
                  &middot; <span data-testid="member-pinned">pinned</span></template
                >
                <span
                  v-if="member.stage"
                  class="pi ph ph-pencil-simple-line changed"
                  data-testid="member-changed"
                  role="img"
                  :aria-label="`Changed by the batch: ${stageLabel(member.stage)}`"
                  v-tooltip.top="`Changed by the batch: ${stageLabel(member.stage)}`"
              /></span>
            </td>
            <td class="num" data-testid="member-intensity">{{ intensity(member) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </CardSection>
</template>

<style scoped>
.narrowed {
  display: flex;
  align-items: baseline;
  gap: 0.5rem;
  font-size: var(--card-text-sm);
}
.show-all {
  flex: none;
  padding: 0;
  border: none;
  background: none;
  color: var(--p-primary-color);
  font: inherit;
  cursor: pointer;
}
.show-all:hover,
.show-all:focus-visible {
  text-decoration: underline;
}
/* A narrow column scrolls the table sideways rather than clipping it. */
.table-wrap {
  overflow-x: auto;
}
.members {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--card-text-sm);
}
.members th,
.members td {
  padding: 0.2rem 0.4rem 0.2rem 0;
  text-align: left;
  vertical-align: top;
}
/* A cell's second line: the acquisition time, the tier and the level. */
.sub {
  display: block;
  color: var(--p-text-muted-color);
}
.members thead th {
  color: var(--p-text-muted-color);
  font-weight: 500;
}
.members tbody tr {
  border-top: 1px solid var(--p-content-border-color);
  cursor: pointer;
}
.members tbody tr:hover {
  background: var(--p-content-hover-background);
}
.members th[scope='row'] {
  font-weight: normal;
}
.members .num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.sample-link {
  display: block;
  padding: 0;
  border: none;
  background: none;
  color: inherit;
  font: inherit;
  text-align: left;
  overflow-wrap: anywhere;
  cursor: pointer;
}
.sample-link:hover,
.sample-link:focus-visible {
  text-decoration: underline;
}
.mono {
  font-family: var(--font-mono);
  overflow-wrap: anywhere;
}
.num {
  white-space: nowrap;
}
/* Another formula than the consensus, said in words: a state, never a
   warning, so no state colour. */
.other-mark,
.run-mark {
  color: var(--p-text-muted-color);
}
.changed {
  margin-left: 0.2rem;
}
</style>
