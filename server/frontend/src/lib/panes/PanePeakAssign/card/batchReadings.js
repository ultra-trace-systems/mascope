/**
 * What the card's batch scope says of a batch peak, read off its ledger row
 * and its members (docs/dev/assignment_ledger_and_card.md, section 4.4).
 *
 * A batch peak's members come from two reads. The series read names every
 * member's sample, peak, intensity and tier, for an earlier run off its
 * snapshot too. The member readings read (MAS-1315) adds what each member's
 * run row reads, for the live ledger alone.
 */

import { stampParentId, stampTooltip } from '@/lib/batchIsotopologues'
import { strippedTooltip } from '@/lib/batchMergedIsotopologues'
import { blendOf, blendSummary } from '@/lib/batchBlend'
import { STAGE_LABELS } from '@/lib/batchStages'
import { persistenceSummary } from '@/lib/batchPersistence'
import { TONE_HOLDS_BACK, ledgerMarks, markOf, markTone } from '@/lib/evidence/marks'
import { readingGroup } from '@/lib/ledger/groups.js'
import { ROLE_BUCKETS, TIERS, bucketName, bucketOf, tierName } from '@/lib/tiers'

import { whyTitle } from './cardReadings.js'

const samples = (n) => `${n} sample${n === 1 ? '' : 's'}`

/**
 * How many samples hold a batch peak and how many of them agree: "in 5
 * samples, 2 of the 3 whose run reads a formula agree".
 *
 * Agreement is counted over the samples whose run read a formula on the peak
 * (the server's `n_assigned`), of which `n_winner` read the consensus, so a
 * sample whose run read nothing there is never counted as disagreeing. Where
 * no sample's run read a formula - a pin none of them carries - or the server
 * counts none, the line gives the sample count alone.
 *
 * @param {{formula: ?string, present: ?number, assigned: ?number, winners: ?number}} batch
 * @param {?number} [total] the batch's samples, where the line names them:
 *   "in 5 of 40 samples". Left out where it is smaller than `present`, a list
 *   that has not loaded whole
 * @returns {string} '' where the sample count is unknown
 */
export function agreementLine({ formula, present, assigned, winners }, total = null) {
  if (present == null) return ''
  const inSamples =
    total != null && total >= present
      ? `in ${present} of ${samples(total)}`
      : `in ${samples(present)}`
  if (!formula || present < 2 || !assigned || winners == null) return inSamples
  // Said of all the samples where every one read a formula, else of those
  // that did.
  const whose = assigned === present ? '' : ` whose run reads a formula`
  if (winners === assigned) {
    const agree = assigned === 1 ? `the one${whose} agrees` : `all ${assigned}${whose} agree`
    return `${inSamples}, ${agree}`
  }
  return `${inSamples}, ${winners} of the ${assigned}${whose} ${winners === 1 ? 'agrees' : 'agree'}`
}

// The stages that claim a member for the source.
const CLAIMING_STAGES = ['water_ladders', 'known_species']

/**
 * A batch peak's members, brightest first, one without an intensity last.
 *
 * `tier` is the member's own, which the batch's vote reads. `formula` is what
 * the member votes for, named as the batch names its consensus: by its ion
 * where the batch names an ion and no compound, else by its formula, or its
 * ion where its run claimed it as a source's. It is null where the reads do
 * not say. They do say it of:
 *
 * - a member with a run row: what the row reads, unless the last batch stage
 *   to rewrite the member left the row alone: as its run wrote it, or as an
 *   earlier stage rewrote both. Such a row's formula is no vote, and is
 *   `runFormula` where it is still its run's own;
 * - a member with no run row: the consensus, where the server states its
 *   level of it.
 *
 * Such a row's role is not the member's either. Of those members, the one a
 * stage claimed for the source, its tier `unassigned`, takes the batch peak's
 * role.
 *
 * @param {?object} series the series read's record (`peak_series`)
 * @param {?Array<object>} readings the member readings read's `data`; null for
 *   an earlier run
 * @param {object} row the batch ledger row
 * @returns {Array<object>}
 */
export function batchMembers(series, readings, row) {
  const byId = new Map((readings ?? []).map((reading) => [reading.sample_item_id, reading]))
  const consensus = row.consensus_formula || row.consensus_ion_formula || null
  const byIon = !row.consensus_formula && Boolean(row.consensus_ion_formula)
  const { sample_item_ids: ids = [], ...arrays } = series?.peak_series ?? {}
  return ids
    .map((id, i) => {
      const reading = byId.get(id) ?? null
      const hasRun = reading?.peak_assignment_id != null
      const runReads =
        (byIon ? reading?.ion_formula : reading?.assigned_formula || reading?.ion_formula) || null
      const rewritten =
        reading?.member_stage != null && reading.member_stage !== reading.batch_stage
      const tier = arrays.tiers?.[i] ?? null
      const claimed = tier === 'unassigned' && CLAIMING_STAGES.includes(reading?.member_stage)
      const role = rewritten ? claimed && row.consensus_role : reading?.role
      return {
        sample_item_id: id,
        sample_peak_id: arrays.sample_peak_ids?.[i] ?? null,
        intensity: arrays.intensities?.[i] ?? null,
        tier,
        role: role || null,
        formula: hasRun
          ? rewritten
            ? null
            : runReads
          : reading?.unstated === null
            ? consensus
            : null,
        runFormula: rewritten && reading.batch_stage == null ? runReads : null,
        // A formula, and not a source's ion: what the batch's vote counts.
        assigned: Boolean(reading?.assigned_formula),
        // Why it states no level of the consensus.
        unstated: reading?.unstated ?? null,
        // Its level as the levels read states it, of whatever it reads.
        level: reading?.level ?? null,
        // Whether its level was read at all: an earlier run's members are not.
        levelKnown: readings != null,
        // The batch stage that changed what it reads: the mark the member
        // carries, else the one its run row carries. Null where neither
        // does, an earlier run's member included.
        stage: reading?.member_stage ?? reading?.batch_stage ?? null
      }
    })
    .sort((a, b) => (b.intensity ?? -Infinity) - (a.intensity ?? -Infinity))
}

/**
 * What the members that do not read the consensus read, most read first.
 *
 * Left out: a member whose vote is not known (a batch stage rewrote it, or it
 * has no run), and every formula where the server counts each vote
 * for the consensus. So the list never contradicts the agreement beside it.
 *
 * @param {object} row the batch ledger row
 * @param {Array<object>} members from `batchMembers`
 * @returns {Array<{formula: string, count: number}>}
 */
export function otherReadings(row, members) {
  const consensus = row.consensus_formula || row.consensus_ion_formula || null
  const unanimous = row.n_assigned > 0 && row.n_winner === row.n_assigned
  const counts = new Map()
  for (const member of members) {
    if (!member.formula || member.formula === consensus) continue
    if (unanimous && member.assigned) continue
    counts.set(member.formula, (counts.get(member.formula) ?? 0) + 1)
  }
  return [...counts]
    .map(([formula, count]) => ({ formula, count }))
    .sort((a, b) => b.count - a.count || a.formula.localeCompare(b.formula))
}

/**
 * The split of a consensus that is not settled (`is_ambiguous`): the two
 * formulas it lies between, and in words, with the axis that parts them where
 * the batch found one. The second is the one most members read beside the
 * consensus; a source's ion is no rival in the vote. `formulas` is null where
 * only one is known.
 *
 * @param {object} row the batch ledger row
 * @param {Array<object>} members from `batchMembers`
 * @returns {?{formulas: ?Array<string>, text: string}} null where it is settled
 */
export function unsettledSplit(row, members) {
  const blend = blendOf(row)
  if (blend) return { formulas: blend.formulas, text: blendSummary(blend) }
  if (!row.is_ambiguous) return null
  const consensus = row.consensus_formula
  const [rival] = otherReadings(
    row,
    members.filter((member) => member.assigned)
  )
  if (!consensus || !rival) {
    return { formulas: null, text: "The batch's consensus is not settled" }
  }
  const second = rival.formula
  return { formulas: [consensus, second], text: `Not settled between ${consensus} and ${second}` }
}

const FORMULA_TONES = Object.freeze(['first', 'second'])
/** The tone of a tick that reads neither formula of a split. */
export const TONE_NEITHER = 'neither'

/**
 * The samples strip: one slot per sample of the batch in acquisition order,
 * with the member it holds, or null for a gap.
 *
 * A member's `tone` is its tier, or the role that accounts for it, and under a
 * split whose readings are known, the formula it reads: `first`, `second`, or
 * neither. Its `height` is its intensity as a share of the brightest; a member
 * with none keeps a sliver, since it is there.
 *
 * @param {Array<object>} sampleList the batch's samples
 * @param {Array<object>} members from `batchMembers`
 * @param {?Array<string>} [formulas] the two formulas of a split
 * @returns {{slots: Array<object>, legend: Array<{tone: string, label: string}>}}
 */
export function samplesStrip(sampleList, members, formulas = null) {
  const split = formulas && members.some((m) => formulas.includes(m.formula)) ? formulas : null
  const toneOf = (member) =>
    split
      ? (FORMULA_TONES[split.indexOf(member.formula)] ?? TONE_NEITHER)
      : bucketOf(member.tier, member.role)
  const byId = new Map(members.map((member) => [member.sample_item_id, member]))
  const top = Math.max(0, ...members.map((member) => member.intensity ?? 0))
  const time = (sample) => {
    const at = new Date(sample.datetime ?? NaN).getTime()
    return Number.isNaN(at) ? Infinity : at
  }
  const slots = (sampleList ?? [])
    .map((sample) => ({ sample, at: time(sample) }))
    .sort((a, b) => (a.at === b.at ? 0 : a.at - b.at))
    .map(({ sample }) => {
      const member = byId.get(sample.sample_item_id) ?? null
      return {
        id: sample.sample_item_id,
        name: sample.sample_item_name ?? sample.sample_item_id,
        datetime: sample.datetime ?? null,
        member,
        tone: member ? toneOf(member) : null,
        height: member ? Math.max(0.06, top > 0 ? (member.intensity ?? 0) / top : 0) : 0
      }
    })
  const shown = new Set(slots.map((slot) => slot.tone))
  const entries = split
    ? [
        ...split.map((formula, i) => ({ tone: FORMULA_TONES[i], label: formula, formula: true })),
        { tone: TONE_NEITHER, label: 'neither, or not known' }
      ]
    : [...TIERS, ...ROLE_BUCKETS].map((tone) => ({
        tone,
        label: ROLE_BUCKETS.includes(tone) ? tone : tierName(tone)
      }))
  return { slots, legend: entries.filter(({ tone }) => shown.has(tone)) }
}

/** What a tick's member is, in words: "candidate", "reagent". */
export const memberName = (member) => bucketName(member.tier, member.role)

/**
 * The Why box's title for a batch peak: its tier's, or the role that
 * accounts for it.
 *
 * @param {object} row the batch ledger row
 * @returns {string}
 */
export const batchWhyTitle = (row) =>
  row.consensus_role ? `Why ${row.consensus_role}` : whyTitle(row.consensus_tier)

/**
 * The batch's readings that hold a batch peak back, each with its line. The
 * persistence admission is left out: its rule is one of the batch peak's
 * reasons, which the box lists.
 *
 * @param {object} row the batch ledger row
 * @returns {Array<{id: string, record: object, summary: string, tooltip: string}>}
 */
export function holdingMarks(row) {
  return ledgerMarks(row)
    .filter(({ id, record }) => id !== 'persistence' && markTone(id, record) === TONE_HOLDS_BACK)
    .map(({ id, record }) => ({
      id,
      record,
      summary: markOf(id).summary(record),
      tooltip: markOf(id).tooltip(record)
    }))
}

// What gives a batch peak its role: the claims outnumber the readings, whether
// the samples' runs made them or the batch did. Then what the batch decided,
// where it did.
function sourceNotes(row) {
  const reagent = markOf('reagent')
  const decided = reagent.read(row)
  return [
    'Most of the samples that claim this peak or read a formula on it claim it as ' +
      "the source's or the detector's.",
    decided ? `What the batch decided: ${reagent.summary(decided)}.` : ''
  ].filter(Boolean)
}

// The tiers of the members that read the consensus: "2 assigned, 1 candidate".
// '' where they are not all of the votes the server counts for it, since a
// part of them would read as the whole.
function tierTally(members, formula, votes) {
  const counts = new Map()
  for (const member of members) {
    if (member.formula !== formula) continue
    const name = tierName(member.tier)
    counts.set(name, (counts.get(name) ?? 0) + 1)
  }
  if ([...counts.values()].reduce((sum, n) => sum + n, 0) !== votes) return ''
  return TIERS.map(tierName)
    .filter((name) => counts.has(name))
    .map((name) => `${counts.get(name)} ${name}`)
    .join(', ')
}

// What kept a batch peak out: what its samples' runs left unread.
function unassignedNotes(row, members) {
  const count = (why) => members.filter((member) => member.unstated === why).length
  const runs = (n, verb) => (n === 1 ? `1 sample's run ${verb}s` : `${n} samples' runs ${verb}`)
  const [silent, runless, uncounted] = ['no_formula', 'no_run', 'other_formula'].map(count)
  return [
    'No sample votes for a formula on this peak.',
    silent ? `${runs(silent, 'commit')} no formula on it.` : '',
    runless
      ? `${samples(runless)} ${runless === 1 ? 'has no run of its own' : 'have no run of their own'}.`
      : '',
    uncounted ? `${runs(uncounted, 'read')} a formula the batch does not count.` : '',
    row.persistence && !row.persistence.formula
      ? `${persistenceSummary(row.persistence)}. It found no composition for it.`
      : '',
    stampParentId(row) ? stampTooltip(row.stamped_isotopologue_of) : ''
  ].filter(Boolean)
}

/**
 * Where a batch peak's tier comes from, before any rule of the batch: the
 * compound whose isotope line it was read as, which gave its samples their
 * formula and tier, the vote over its members, the pin that names its formula,
 * the source's claim, or, for a peak nothing was assigned to, what kept it out.
 *
 * @param {object} row the batch ledger row
 * @param {Array<object>} members from `batchMembers`
 * @returns {Array<string>} one sentence per line
 */
export function batchWhyNotes(row, members) {
  if (row.merged_isotopologue_of) return [strippedTooltip(row.merged_isotopologue_of)]
  if (row.consensus_role) return sourceNotes(row)
  const formula = row.consensus_formula
  if (!formula) return unassignedNotes(row, members)
  if (row.curated && !row.n_winner) {
    return [`${formula} is pinned by hand, and no sample reads it: held at candidate.`]
  }
  const tally = tierTally(members, formula, row.n_winner)
  return [
    `The tier is a vote of the samples that read ${formula}, ` +
      `by fit and intensity${tally ? `: ${tally}` : ''}.`
  ]
}

// --- The folded sections ----------------------------------------------------------

/**
 * Across the batch, in full: each of the batch peak's readings, in the
 * registry's order, with its name, its whole reading in words (the text the
 * ledger's badge gives on hover) and, where the reading spans other rows, the
 * group `batch_groups` serves for it, which the ledger's lens opens.
 *
 * @param {object} row the batch ledger row
 * @param {?Array<object>} groups the batch-peaks read's `batch_groups`
 * @returns {Array<{id: string, record: *, label: string, text: string,
 *   group: ?object}>}
 */
export function acrossReadings(row, groups) {
  return ledgerMarks(row).map(({ id, record }) => {
    const mark = markOf(id)
    return {
      id,
      record,
      label: mark.label,
      text: mark.tooltip(record),
      group: readingGroup(groups, row, id)
    }
  })
}

// The batch stages that rewrite what a member reads, in the pass's order:
// the ones a member's mark, or its run row's, can name.
const REWRITING_STAGES = ['water_ladders', 'known_species', 'search', 'isotope_lines', 'series']

/** A batch stage's name, as the run history names it. */
export const stageLabel = (stage) => STAGE_LABELS[stage] ?? stage

/**
 * What the batch decided against its samples' own runs: each batch stage that
 * changed members' readings, with the samples it changed, counted off each
 * member's stage (`batchMembers`), so a count is the members the table flags.
 *
 * A batch pin leaves no mark on the members it rewrites, so what it changed is
 * not counted: `uncounted` says so rather than a 0. An earlier run's ledger
 * keeps no member's stage at all (`known` false).
 *
 * @param {object} row the batch ledger row
 * @param {Array<object>} members from `batchMembers`
 * @param {{known?: boolean}} [opts] whether the members' stages were read
 * @returns {{known: boolean, decisions: Array<{stage: string, label: string,
 *   count: number, ids: Array<string>}>, uncounted: Array<string>}}
 */
export function batchDecisions(row, members, { known = true } = {}) {
  const uncounted = row?.curated
    ? [
        `${row.consensus_formula ?? 'A formula'} is pinned by hand for the batch. A pin ` +
          'leaves no mark on the samples it changes, so they are not counted here.'
      ]
    : []
  const byStage = new Map()
  for (const member of members) {
    if (!member.stage) continue
    const ids = byStage.get(member.stage)
    if (ids) ids.push(member.sample_item_id)
    else byStage.set(member.stage, [member.sample_item_id])
  }
  const order = [
    ...REWRITING_STAGES,
    ...[...byStage.keys()].filter((s) => !REWRITING_STAGES.includes(s))
  ]
  const decisions = order
    .filter((stage) => byStage.has(stage))
    .map((stage) => ({
      stage,
      label: stageLabel(stage),
      count: byStage.get(stage).length,
      ids: byStage.get(stage)
    }))
  return { known, decisions, uncounted }
}

/**
 * The members table's rows: each sample that holds the batch peak, ordered as
 * the strip is, in acquisition order, with its sample's name and acquisition
 * time, and whether it reads another formula than the consensus.
 *
 * @param {object} row the batch ledger row
 * @param {{slots: Array<object>}} strip from `samplesStrip`
 * @returns {Array<object>} the member's fields, with `member` itself, `name`,
 *   `datetime` and `other`
 */
export function memberRows(row, strip) {
  const consensus = row?.consensus_formula || row?.consensus_ion_formula || null
  return strip.slots
    .filter((slot) => slot.member)
    .map((slot) => ({
      ...slot.member,
      member: slot.member,
      name: slot.name,
      datetime: slot.datetime,
      other: Boolean(slot.member.formula && consensus && slot.member.formula !== consensus)
    }))
}
