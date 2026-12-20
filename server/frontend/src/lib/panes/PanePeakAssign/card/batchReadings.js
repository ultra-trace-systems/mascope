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
import { batchUnexplainedNotes } from '@/lib/unexplained'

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
  const whose = assigned === present ? '' : ` with a formula`
  if (winners === assigned) {
    const agree = assigned === 1 ? `the one${whose} agrees` : `all ${assigned}${whose} agree`
    return `${inSamples}, ${agree}`
  }
  return `${inSamples}, ${winners} of the ${assigned}${whose} ${winners === 1 ? 'agrees' : 'agree'}`
}

// The engines whose readings are this deployment's own, mirrored from the
// backend's reserved names (config.RESERVED_ENGINE_NAMES, as
// BaseRunProvenance.vue reads them): the in-app engine, the retired copy
// service and the fold with no run. Compared case-insensitively, as the
// server reserves them.
const FIRST_PARTY_ENGINES = ['mascope', 'mascope-copy', 'batch']

/**
 * How many of a batch peak's samples another engine read: "3 of 10 samples
 * read by peaky". A member folded from a run another engine published names
 * that engine, and so does one a batch import re-pointed (the server's
 * `member_engines`, engine -> members). The in-app engine's members are left
 * out; two other engines read as "3 of 10 samples read by A, 2 by B", the
 * larger first.
 *
 * @param {?Object<string, number>} engines the row's `member_engines`
 * @param {?number} present the samples that hold the peak (`n_present`); the
 *   members that name an engine where it is unknown
 * @returns {string} '' where no member was read by another engine
 */
export function enginesLine(engines, present = null) {
  if (!engines || typeof engines !== 'object') return ''
  const counts = Object.entries(engines).filter(([, n]) => Number.isInteger(n) && n > 0)
  const others = counts
    .filter(([engine]) => !FIRST_PARTY_ENGINES.includes(engine.trim().toLowerCase()))
    .sort(([a, m], [b, n]) => n - m || a.localeCompare(b))
  if (!others.length) return ''
  const total = present ?? counts.reduce((sum, [, n]) => sum + n, 0)
  const [[engine, n], ...rest] = others
  const more = rest.map(([name, count]) => `, ${count} by ${name}`).join('')
  return `${n} of ${samples(total)} read by ${engine}${more}`
}

// The stages that claim a member for the source.
const CLAIMING_STAGES = ['water_ladders', 'known_species']

// What a member reads as its run row and the batch's stages left it, where
// the server serves no reading of the member's own (a server before
// MAS-1507): inferred from the stage marks. `formula` is null where the marks
// do not say, and `role` where the row's is not the member's.
function inferredReading(reading, row, runReads) {
  const hasRun = reading?.peak_assignment_id != null
  const consensus = row.consensus_formula || row.consensus_ion_formula || null
  const rewritten = reading?.member_stage != null && reading.member_stage !== reading.batch_stage
  return {
    formula: hasRun ? (rewritten ? null : runReads) : reading?.unstated === null ? consensus : null,
    runFormula: rewritten && reading.batch_stage == null ? runReads : null,
    role: rewritten ? null : (reading?.role ?? null),
    claimed: rewritten && CLAIMING_STAGES.includes(reading?.member_stage),
    assigned: Boolean(reading?.assigned_formula),
    pinned: false
  }
}

// What a member reads, as the members read serves it (MAS-1507): its own
// registry entry and role, which the batch's vote reads, beside its run
// row's. `runFormula` is the row's, where its run wrote it and it reads
// another.
function ownReading(reading, byIon, runReads) {
  const formula =
    (byIon ? reading.member_ion_formula : reading.member_formula || reading.member_ion_formula) ||
    null
  const runOwn = reading.peak_assignment_id != null && reading.batch_stage == null
  return {
    formula,
    runFormula: runOwn && runReads && runReads !== formula ? runReads : null,
    role: reading.member_role ?? null,
    claimed: false,
    assigned: Boolean(reading.member_formula),
    pinned: reading.pinned === true
  }
}

/**
 * A batch peak's members, brightest first, one without an intensity last.
 *
 * `tier` is the member's own, which the batch's vote reads. `formula` is what
 * the member votes for, named as the batch names its consensus: by its ion
 * where the batch names an ion and no compound, else by its formula, or its
 * ion where a source's claim reads no formula.
 *
 * The server serves each member's own reading (MAS-1507): its formula, ion
 * and role, and whether it carries the batch peak's pin (`pinned`). Where a
 * batch stage rewrote the member and left its run row as its run wrote it,
 * the row's formula is `runFormula`. The series read serves each member's
 * role beside its tier, an earlier run's too: a member whose role it does not
 * know, off a snapshot that kept none, has `roleKnown` false.
 *
 * Against a server that serves none of these, the reading is inferred from
 * the run row and the batch's marks, and `formula` is null where they do not
 * say: a member whose last rewriting stage left its row alone, or one with no
 * run row whose level of the consensus is not stated. Such a row's role is
 * not the member's either; of those members, the one a stage claimed for the
 * source, its tier `unassigned`, takes the batch peak's role.
 *
 * @param {?object} series the series read's record (`peak_series`)
 * @param {?Array<object>} readings the member readings read's `data`; null for
 *   an earlier run
 * @param {object} row the batch ledger row
 * @returns {Array<object>}
 */
export function batchMembers(series, readings, row) {
  const byId = new Map((readings ?? []).map((reading) => [reading.sample_item_id, reading]))
  const byIon = !row.consensus_formula && Boolean(row.consensus_ion_formula)
  const { sample_item_ids: ids = [], ...arrays } = series?.peak_series ?? {}
  const rolesServed = Array.isArray(arrays.roles)
  return ids
    .map((id, i) => {
      const reading = byId.get(id) ?? null
      const runReads =
        (byIon ? reading?.ion_formula : reading?.assigned_formula || reading?.ion_formula) || null
      const tier = arrays.tiers?.[i] ?? null
      const read =
        reading && 'member_formula' in reading
          ? ownReading(reading, byIon, runReads)
          : inferredReading(reading, row, runReads)
      const inferredRole =
        (read.claimed && tier === 'unassigned' && row.consensus_role) || read.role
      const role = rolesServed ? (arrays.roles[i] ?? null) : inferredRole
      return {
        sample_item_id: id,
        sample_peak_id: arrays.sample_peak_ids?.[i] ?? null,
        intensity: arrays.intensities?.[i] ?? null,
        tier,
        role: role || null,
        // Whether its role is known: one the series serves none for, off an
        // earlier run's snapshot that kept no roles, is not.
        roleKnown: !rolesServed || role != null,
        formula: read.formula,
        runFormula: read.runFormula,
        // A formula, and not a source's ion: what the batch's vote counts.
        assigned: read.assigned,
        // It reads the identity the batch peak is pinned to.
        pinned: read.pinned,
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

// The vote's runner-up: the first formula it ranked after the consensus,
// by evidence (`alternatives`), or null where it ranked none. Undefined where
// the server serves no ranking: an earlier run's snapshot taken before
// MAS-1580, or a server before MAS-1507.
function runnerUp(row) {
  if (!Array.isArray(row.alternatives)) return undefined
  return row.alternatives[0]?.formula ?? null
}

/**
 * The split of a consensus that is not settled (`is_ambiguous`): the two
 * formulas it lies between, and in words, with the axis that parts them where
 * the batch found one. The second is the vote's runner-up, the formula it
 * ranks next by evidence (fit and intensity), not the one most members read:
 * a few bright samples outweigh more dim ones. Where the server serves no
 * ranking, it is the one most members read beside the consensus; a source's
 * ion is no rival in the vote. `formulas` is null where only one is known.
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
  const ranked = runnerUp(row)
  const second =
    ranked !== undefined
      ? ranked
      : otherReadings(
          row,
          members.filter((member) => member.assigned)
        )[0]?.formula
  if (!consensus || !second) {
    return { formulas: null, text: "The batch's consensus is not settled" }
  }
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

/**
 * What a tick's member is, in words: "candidate", "reagent". A source's
 * member is stored unassigned, so an unassigned member whose role is not
 * known, off an earlier run that kept none, is said to be not known rather
 * than unassigned.
 */
export const memberName = (member) =>
  member.roleKnown === false && bucketOf(member.tier, null) === 'unassigned'
    ? 'role not known'
    : bucketName(member.tier, member.role)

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
    'Most samples with an assignment for this peak have it as a source ion or a ' +
      'detector artifact, not as a compound.',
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

// A batch peak with no record of why it reads nothing, and no line link that
// would explain it: folded, or searched, before the batch kept the reason.
const NOT_RECORDED_BATCH =
  'The batch did not record why it found no formula here: its samples were folded, or ' +
  'it was searched, before the batch kept the reason. Re-assign the batch for one.'
// The same off an earlier run's snapshot, which keeps no record of why on any
// row, whenever that run was made: no cause, and no remedy, since nothing
// done now changes the snapshot.
export const NOT_RECORDED_SNAPSHOT =
  "An earlier run's snapshot keeps no record of why the batch found no formula here."

// What kept a batch peak out: why the batch found no formula on it, the batch
// search's own result or its samples' (lib/unexplained.js, MAS-1656), then
// what its samples' runs left unread.
function unassignedNotes(row, members, snapshot) {
  const count = (why) => members.filter((member) => member.unstated === why).length
  const runs = (n, verb) => (n === 1 ? `1 sample's run ${verb}s` : `${n} samples' runs ${verb}`)
  const [silent, runless, uncounted] = ['no_formula', 'no_run', 'other_formula'].map(count)
  const why = batchUnexplainedNotes(row)
  return [
    'No sample has a formula for this peak that the batch can count.',
    ...(why.length || row.line_owner_id || stampParentId(row)
      ? why
      : [snapshot ? NOT_RECORDED_SNAPSHOT : NOT_RECORDED_BATCH]),
    silent ? `${runs(silent, 'assign')} no formula to it.` : '',
    runless
      ? `${samples(runless)} ${runless === 1 ? 'has no run of its own' : 'have no run of their own'}.`
      : '',
    uncounted ? `${runs(uncounted, 'assign')} a formula the batch does not count.` : '',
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
 * @param {{snapshot?: boolean}} [opts] whether the row is off an earlier run's
 *   snapshot, which keeps no record of why a peak reads nothing
 * @returns {Array<string>} one sentence per line
 */
export function batchWhyNotes(row, members, { snapshot = false } = {}) {
  if (row.merged_isotopologue_of) return [strippedTooltip(row.merged_isotopologue_of)]
  if (row.consensus_role) return sourceNotes(row)
  const formula = row.consensus_formula
  if (!formula) return unassignedNotes(row, members, snapshot)
  if (row.curated && !row.n_winner) {
    return [
      `${formula} is pinned by hand and no sample is assigned it, so the tier stays at candidate.`
    ]
  }
  const tally = tierTally(members, formula, row.n_winner)
  return [
    `The tier comes from a vote of the samples assigned ${formula}, ` +
      `weighted by fit and intensity${tally ? `: ${tally}` : ''}.`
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
        `${row.consensus_formula ?? 'A formula'} is pinned by hand for the batch. The samples ` +
          'a pin changes carry no mark of it, so they are not counted here.'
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
