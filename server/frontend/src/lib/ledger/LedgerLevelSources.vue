<script setup>
import { computed, ref, watch } from 'vue'
import Button from 'primevue/button'

import { BaseLevelTag } from '@/lib/base'
import { num } from '@/lib/formatters'
import {
  bestStatedLevel,
  commonLine,
  levelMeta,
  levelRank,
  levelSplit,
  membersAtLevel,
  unstatedLines
} from '@/lib/levels'

/**
 * Where a batch row's level comes from: the members it is stated of, by their
 * sample's run or, with no run, by the batch (`level_source`), the evidence and
 * the lift, and how to open them. Shown from the batch
 * ledger's Level cell; kept apart from the ledger, so a card for a batch row
 * (MAS-1298) can show the same.
 *
 * The ledger shows the batch's own level (step 5.8c): the one most of a batch
 * peak's members hold under the batch's isotope checks, else, where the batch
 * states none, the level stated of most of its members for the consensus
 * formula. Either way "the sample the level comes from" is a set, and the set
 * can hide better ones. This lists the members' own split, the lines of the
 * level most of them state, the best level any member states where it is
 * better, and the members that state none. The batch's own level, where it
 * states one, comes first, and a live batch-level claim, where the row shows
 * one, before it.
 *
 * It reads nothing itself: the members are the level-sources read
 * (`GET /batch-peaks/batch/{id}/levels/{batch_peak_id}`), asked by the
 * ledger on the click, and opening a member is the ledger's.
 */
const props = defineProps({
  /** The live batch-level claim's level the row shows instead, or null:
   *  `level`, `evidence` and `lift`. */
  claim: { type: Object, default: null },
  /** The batch's own level, or null where it states none: `level`,
   *  `evidence` and `lift` (`batchLevelOf` of the row). */
  batchLevel: { type: Object, default: null },
  /** The level stated of most members (`member_level`). */
  memberLevel: { type: String, default: null },
  /** The ledger's split (`member_levels`), until the read answers. */
  memberLevels: { type: Object, default: null },
  /** The level-sources read's body, or null while it is asked. */
  sources: { type: Object, default: null },
  loading: { type: Boolean, default: false },
  /** Why the read failed, or null. */
  error: { type: String, default: null },
  /** An earlier run's ledger, whose snapshot keeps no member levels. */
  snapshot: { type: Boolean, default: false }
})

const emit = defineEmits(['open-member'])

const members = computed(() => props.sources?.data ?? [])
const shownMembers = computed(() => props.sources?.member_level ?? props.memberLevel)
const split = computed(() =>
  levelSplit(props.sources?.member_levels ?? props.memberLevels, shownMembers.value)
)
const total = computed(() => split.value.reduce((sum, entry) => sum + entry.count, 0))
const samples = (n) => `${n} ${n === 1 ? 'sample' : 'samples'}`

// The level the row shows: the claim's, else the batch's, else the members'.
const shown = computed(() => props.claim?.level ?? props.batchLevel?.level ?? shownMembers.value)
// Whether the row shows a level other than the members' own: then the split
// marks the members' level as theirs, not as the one shown.
const membersShown = computed(() => !props.claim && !props.batchLevel)
const atShown = computed(() => membersAtLevel(members.value, shownMembers.value))
const lines = computed(() =>
  ['level_evidence', 'level_lift'].map((key) => ({
    key,
    label: key === 'level_evidence' ? 'Why' : 'Would lift it',
    line: commonLine(atShown.value, key)
  }))
)

// The best level any member states, where it is better than the one shown:
// the nearest answer to what it would take to raise the row.
const better = computed(() => {
  const best = bestStatedLevel(props.sources?.member_levels ?? props.memberLevels)
  if (!best || !shown.value || levelRank(best) >= levelRank(shown.value)) return null
  return { level: best, count: split.value.find((entry) => entry.level === best)?.count ?? 0 }
})

const unstated = computed(() => unstatedLines(props.sources?.unstated))

// The level whose members are listed, to pick one other than the brightest.
const listing = ref(null)
watch(
  () => props.sources,
  () => (listing.value = null)
)
const listed = computed(() => (listing.value ? membersAtLevel(members.value, listing.value) : []))

function openLevel(level) {
  const at = membersAtLevel(members.value, level)
  if (at.length) emit('open-member', at[0], at, level)
}
function openOne(member) {
  emit('open-member', member, membersAtLevel(members.value, member.level), member.level)
}

const when = (iso) => {
  const date = iso ? new Date(iso) : null
  return date && !Number.isNaN(date.getTime()) ? date.toLocaleString() : '-'
}
const intensity = (value) => (value == null ? '-' : num.peakIntensity.format(value))
</script>

<template>
  <div class="level-sources" data-testid="level-sources-popover">
    <!-- A live claim is what the row shows: it comes first. -->
    <section v-if="claim" class="claim" data-testid="level-claim">
      <div class="heading">
        <BaseLevelTag :level="claim.level" :evidence="claim.evidence" :lift="claim.lift" />
        <span class="title">A batch-level verdict states this level</span>
      </div>
      <p v-if="claim.evidence" class="line"><b>Why:</b> {{ claim.evidence }}</p>
      <p v-if="claim.lift" class="line"><b>Would lift it:</b> {{ claim.lift }}</p>
      <p class="note">
        {{
          batchLevel
            ? "Under it, the batch's own level and the levels of its samples."
            : 'Under it, the levels of its samples.'
        }}
      </p>
    </section>

    <!-- The batch's own level, read off its members under its isotope checks. -->
    <section v-if="batchLevel" class="claim" data-testid="level-batch">
      <div class="heading">
        <BaseLevelTag
          :level="batchLevel.level"
          :evidence="batchLevel.evidence"
          :lift="batchLevel.lift"
        />
        <span class="title">The batch states this level</span>
      </div>
      <p v-if="batchLevel.evidence" class="line"><b>Why:</b> {{ batchLevel.evidence }}</p>
      <p v-if="batchLevel.lift" class="line"><b>Would lift it:</b> {{ batchLevel.lift }}</p>
      <p class="note">
        The level most of its samples' runs give, after the batch's isotope checks. Under it, the
        level of each sample before those checks.
      </p>
    </section>

    <p v-if="snapshot" class="note" data-testid="level-snapshot">
      An earlier run's ledger does not keep the samples' levels. Open the current run to see them.
    </p>

    <template v-else>
      <div class="heading">
        <BaseLevelTag v-if="shownMembers" :level="shownMembers" />
        <span class="title">
          {{
            levelMeta(shownMembers)
              ? `The level of most samples: ${levelMeta(shownMembers).name}`
              : 'None of the samples has a level'
          }}
        </span>
      </div>

      <p v-if="error" class="warning" data-testid="level-sources-error">{{ error }}</p>
      <p v-else-if="loading && !sources" class="note">Loading the samples' levels...</p>

      <!-- The shown members' level: its lines as their runs wrote them. -->
      <template v-if="sources && atShown.length">
        <template v-for="{ key, label, line } in lines" :key="key">
          <p v-if="line" class="line" :data-testid="`level-${key}`">
            <b>{{ label }}:</b> {{ line.text }}
            <span v-if="line.count < line.of" class="note">
              ({{ line.count }} of {{ line.of }} samples at {{ shownMembers }} say this)
            </span>
          </p>
        </template>
      </template>

      <!-- The split, in the scale's order, the members' level marked. -->
      <table v-if="split.length" class="split" data-testid="level-split">
        <tbody>
          <tr
            v-for="entry in split"
            :key="entry.level"
            :class="{ shown: entry.shown }"
            data-testid="level-split-row"
            :data-level="entry.level"
          >
            <td><BaseLevelTag :level="entry.level" /></td>
            <td class="count">{{ samples(entry.count) }}</td>
            <td class="mark">
              <span v-if="entry.shown" data-testid="level-shown-mark">{{
                membersShown ? 'shown' : "samples' level"
              }}</span>
            </td>
            <td class="actions">
              <Button
                label="Open a sample"
                text
                size="small"
                :disabled="!sources"
                data-testid="level-open"
                :aria-label="`Open the brightest sample at ${entry.level}`"
                @click="openLevel(entry.level)"
              />
              <Button
                :label="listing === entry.level ? 'Hide' : `All ${entry.count}`"
                text
                size="small"
                :disabled="!sources"
                data-testid="level-list"
                :aria-label="`List the samples at ${entry.level}`"
                @click="listing = listing === entry.level ? null : entry.level"
              />
            </td>
          </tr>
        </tbody>
      </table>

      <!-- Whose levels these are: the split counts both, and only a run's is
           the sample's own. -->
      <p v-if="sources?.batch_stated" class="note" data-testid="level-batch-stated">
        {{ sources.batch_stated }} of {{ total }} are levels the batch gave to samples with no run
        of their own. They are not counted in the majority or in the batch's own level.
      </p>

      <!-- Every member at one level, to pick another than the brightest. -->
      <table v-if="listed.length" class="members" data-testid="level-members">
        <thead>
          <tr>
            <th>Sample</th>
            <th>Acquired</th>
            <th class="num">Intensity</th>
            <th>Level</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="member in listed" :key="member.sample_item_id" data-testid="level-member">
            <td>
              <button type="button" class="link" @click="openOne(member)">
                {{ member.sample_item_name }}
              </button>
            </td>
            <td>{{ when(member.datetime_utc) }}</td>
            <td class="num">{{ intensity(member.intensity) }}</td>
            <td>{{ member.level }}{{ member.level_source === 'batch' ? ", the batch's" : '' }}</td>
          </tr>
        </tbody>
      </table>

      <!-- A better level some members state: what would raise the row. -->
      <div v-if="better" class="better" data-testid="level-better">
        <span>
          {{ samples(better.count) }} {{ better.count === 1 ? 'reaches' : 'reach' }}
          <b>{{ better.level }}</b>: open one to see what would raise this row's level.
        </span>
        <Button
          label="Open a sample"
          text
          size="small"
          :disabled="!sources"
          data-testid="level-better-open"
          @click="openLevel(better.level)"
        />
      </div>

      <!-- The members that state none, by why. No control here: a pass of the
           batch stages gives no member a run of its own (MAS-1342), and the
           read names no member without a level to open. -->
      <div v-if="unstated.length" class="unstated" data-testid="level-unstated">
        <p v-for="line in unstated" :key="line" class="line">{{ line }}.</p>
      </div>

      <p v-if="sources && total && !batchLevel" class="note" data-testid="level-no-batch">
        The batch states no level of its own: this is the level most of its samples have for the
        consensus formula, or the weaker level on a tie.
      </p>
    </template>
  </div>
</template>

<style scoped>
.level-sources {
  display: flex;
  flex-direction: column;
  gap: 0.45rem;
  width: 30rem;
  max-width: 90vw;
  font-size: var(--text-sm);
}
.heading {
  display: flex;
  align-items: center;
  gap: 0.5rem;
}
.title {
  font-weight: 600;
}
.claim {
  display: flex;
  flex-direction: column;
  gap: 0.3rem;
  padding-bottom: 0.45rem;
  border-bottom: 1px solid var(--p-content-border-color);
}
.line,
.note,
.warning {
  margin: 0;
}
.note {
  opacity: 0.75;
}
.warning {
  padding: 0.25rem 0.4rem;
  border: 1px solid var(--state-warning);
  border-radius: 4px;
}
.split,
.members {
  border-collapse: collapse;
  width: 100%;
}
.split td,
.members td,
.members th {
  padding: 0.1rem 0.35rem;
  text-align: left;
}
.members th {
  font-weight: 600;
  font-size: var(--text-sm);
}
.split tr.shown {
  background: var(--p-content-hover-background);
}
.count,
.num {
  font-variant-numeric: tabular-nums;
}
.num {
  text-align: right;
}
.mark {
  font-size: var(--text-sm);
  color: var(--p-text-muted-color);
}
.actions {
  text-align: right;
  white-space: nowrap;
}
.members {
  max-height: 14rem;
  overflow-y: auto;
  display: block;
}
.link {
  padding: 0;
  border: 0;
  background: none;
  color: var(--p-primary-color);
  font: inherit;
  cursor: pointer;
  text-align: left;
}
.link:hover {
  text-decoration: underline;
}
.better,
.unstated {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 0.25rem;
}
.better {
  padding: 0.3rem 0.45rem;
  border: 1px solid var(--p-primary-color);
  border-radius: 4px;
}
</style>
