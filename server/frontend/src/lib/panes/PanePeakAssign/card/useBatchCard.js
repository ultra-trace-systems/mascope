import { computed, reactive, ref, shallowReactive, watch } from 'vue'

import { api } from '@/api'
import { getApiErrorMessage } from '@/api/utils'
import { holdingCap, batchTierReasons } from '@/lib/batchPersistence'
import { stampParentId } from '@/lib/batchIsotopologues'
import { strippedParentId } from '@/lib/batchMergedIsotopologues'
import { markOf } from '@/lib/evidence/marks'
import { num } from '@/lib/formatters'
import { batchLevelOf, batchShownLevel, batchShownLevelTooltip } from '@/lib/levels'
import { batchLineName } from '@/lib/ledger/rows.js'
import { useLedgerLensStore } from '@/lib/ledger/useLedgerLens.js'
import { useLevelSources } from '@/lib/ledger/useLevelSources.js'
import { useBatchPeakCard } from '@/lib/panes/PaneBrowserMatch/stores/batchPeakCard.js'
import { useBatchPeakJump } from '@/lib/panes/PaneBrowserMatch/stores/batchPeakJump.js'
import { ledgerListing, targetOf } from '@/lib/referenceListings'
import { canEditWorkspace } from '@/lib/permissions'
import { useApp } from '@/stores'
import { runLabel } from '@/stores/data/modules/batchPeak/run.js'

import {
  acrossReadings,
  agreementLine,
  batchDecisions,
  batchMembers,
  batchWhyNotes,
  batchWhyTitle,
  holdingMarks,
  memberRows,
  otherReadings,
  samplesStrip,
  unsettledSplit
} from './batchReadings.js'
import { orderedReasons } from './cardReadings.js'

// The other readings the firmness line names one by one.
const OTHERS_NAMED = 2

const constant = (value) => computed(() => value)

/**
 * The inspector card's model in its batch scope: what the card's sections read
 * about the batch peak the batch ledger opened (`useBatchPeakCard`), in place
 * of `useAssignmentCard`'s focused peak
 * (docs/dev/assignment_ledger_and_card.md, section 4.4, option C).
 *
 * Provided the same way (`provideCard`), so the answer, the run notice and the
 * Why box are the sample card's own. They read the row under the names they
 * know; what only a batch peak has is under `batchAnswer`, `batchWhy`,
 * `levelBlock` and `strip`, which the sample's model leaves out. Called once,
 * by `PaneBatchPeak.vue`, wherever the layout puts it.
 */
export function useBatchCard() {
  const app = useApp()
  const card = useBatchPeakCard()
  const jump = useBatchPeakJump()

  const ledger = computed(() => app.data.batchPeak)
  const runs = computed(() => app.data.batchPeakRun)
  const snapshotId = computed(() => runs.value?.viewingId ?? null)
  const rowOf = (id) =>
    id == null ? null : (ledger.value.list.find((bp) => bp.batch_peak_id === id) ?? null)
  // Live off the ledger, so a reload shows the batch peak as it now is. Only
  // off the ledger of the run on view: another run's rows stay in the store
  // while this one's load, and after that load fails.
  const row = computed(() =>
    ledger.value.rowsRun === snapshotId.value ? rowOf(card.openId) : null
  )

  // --- The card's states ------------------------------------------------------
  // `row`, the ledger holds the batch peak; `loading` or `error`, the ledger is
  // on its way or failed; `gone`, the ledger on view does not hold it.
  const state = computed(() => {
    if (row.value) return 'row'
    if (ledger.value.pending) return 'loading'
    return ledger.value.error ? 'error' : 'gone'
  })
  const viewedRun = computed(() => {
    const run = snapshotId.value == null ? null : runs.value.viewing
    if (!run) return ''
    const ordinal = runs.value.ordinal?.(run)
    return ordinal != null ? `run #${ordinal}, ${runLabel(run)}` : runLabel(run)
  })
  const notice = computed(() =>
    snapshotId.value == null
      ? null
      : {
          kind: 'earlier',
          text: `The batch peak as an earlier batch run left it: ${viewedRun.value}`,
          reason:
            "An earlier run's ledger keeps each sample's intensity and tier, and not the " +
            'formula its own run assigned. Open the current run to see that.'
        }
  )
  const goneLine = computed(() =>
    snapshotId.value == null
      ? 'This batch peak is no longer in the batch ledger: the ledger has changed since the ' +
        'card was opened. Open another row by its m/z.'
      : `This batch peak is not in the ledger of ${viewedRun.value}. Open another row by ` +
        'its m/z.'
  )

  // --- Its members ------------------------------------------------------------
  // Read when the card opens, and again when the ledger's row changes under it
  // (a fold, a pass of the batch) or another run's ledger is on view. The
  // newest read alone counts; what is held stays on screen while the same
  // batch peak of the same run is read again.
  const reads = shallowReactive({ key: null, series: null, readings: null, error: null })
  const readKey = computed(() => `${card.openId}|${snapshotId.value}`)
  let asked = 0
  async function loadMembers() {
    const token = ++asked
    const batchId = app.data.batch.focusedId
    const id = card.openId
    if (!row.value || !batchId) return
    const key = readKey.value
    const runId = snapshotId.value
    // With nothing to keep on screen, a retry shows the skeleton again.
    if (!reads.series) reads.key = null
    try {
      const [records, readings] = await Promise.all([
        api.http.post(
          '/batch-peaks/records/series',
          {
            sample_batch_id: batchId,
            batch_peak_ids: [id],
            ...(runId ? { batch_peak_run_id: runId } : {})
          },
          { use: 'read', type: 'load_batch_peak_series', errors: 'inline' }
        ),
        runId
          ? null
          : api.http.get(`/batch-peaks/batch/${batchId}/members/${id}`, {
              use: 'read',
              type: 'load_batch_peak_members',
              errors: 'inline'
            })
      ])
      if (token !== asked) return
      Object.assign(reads, { key, series: records?.[0] ?? null, readings, error: null })
    } catch (err) {
      if (token !== asked) return
      Object.assign(reads, {
        key,
        series: null,
        readings: null,
        error: getApiErrorMessage(err, "Could not read this batch peak's samples.")
      })
    }
  }
  const levelSources = useLevelSources()
  watch(
    [row, readKey],
    () => {
      loadMembers()
      levelSources.load(row.value?.consensus_formula ? row.value : null, { keep: true })
    },
    { immediate: true }
  )
  const loading = computed(() => reads.key !== readKey.value)
  const membersError = computed(() => (loading.value ? null : reads.error))
  const members = computed(() =>
    !row.value || loading.value ? [] : batchMembers(reads.series, reads.readings, row.value)
  )

  // --- The answer ---------------------------------------------------------------
  // The batch peak under the names the answer reads of a sample's row. Its
  // producing run, its evidence and its verdict are a sample row's alone; the
  // batch verdict is the bar's, at the card's foot.
  const focusedAssignment = computed(
    () =>
      row.value && {
        assigned_formula: row.value.consensus_formula ?? null,
        ion_formula: row.value.consensus_ion_formula ?? null,
        sample_peak_mz: row.value.mz,
        tier: row.value.consensus_tier,
        role: row.value.consensus_role ?? null
      }
  )
  const chipRole = computed(() => row.value?.consensus_role ?? null)
  const headlineIsIon = computed(
    () => !row.value?.consensus_formula && Boolean(row.value?.consensus_ion_formula)
  )
  const peakSummary = computed(() =>
    [
      row.value?.mz != null ? `m/z ${num.mz.format(row.value.mz)}` : null,
      row.value?.max_intensity != null
        ? `max intensity ${num.peakIntensity.format(row.value.max_intensity)}`
        : null
    ]
      .filter(Boolean)
      .join(' · ')
  )
  const ionization = computed(() => {
    const id = row.value?.ionization_mechanism_id
    return id == null
      ? null
      : ((app.data.ionization?.mechanism?.list ?? []).find(
          (mechanism) => mechanism.ionization_mechanism_id === id
        )?.ionization_mechanism ?? null)
  })
  const ionizationTooltip = computed(() =>
    ionization.value ? 'The ionization mechanism the batch assigned to this ion' : ''
  )
  // An isotope line by its substitution, where a record of its own family
  // names it.
  const evidenceRow = computed(() => {
    const ownerId = row.value?.line_owner_id
    if (!ownerId) return null
    const own = (id, record) => (id === ownerId ? record : null)
    const name = batchLineName(row.value, rowOf(ownerId), {
      stamp: own(stampParentId(row.value), row.value.stamped_isotopologue_of),
      strip: own(strippedParentId(row.value), row.value.merged_isotopologue_of)
    })
    return { isotope_label: name?.label ?? null }
  })
  const isFamilyHead = () =>
    Boolean(row.value?.consensus_formula) && row.value.line_owner_id == null
  const listedAs = computed(() => ledgerListing(row.value?.reference_listing))
  const targetAs = computed(() => targetOf(row.value?.reference_listing, listedAs.value))

  const shownLevel = computed(() => {
    const verdicts = app.data.batchPeakVerification
    const record = row.value && verdicts.forAnchor(row.value)
    return (
      row.value &&
      batchShownLevel(row.value, record && !verdicts.isStale(record, row.value) ? record : null)
    )
  })
  const identificationLevel = computed(
    () =>
      shownLevel.value && {
        level: shownLevel.value.level,
        tooltip: batchShownLevelTooltip(row.value, shownLevel.value),
        fromBatch: false
      }
  )
  const tierChipCap = computed(() =>
    row.value ? holdingCap(row.value.tier_reasons, row.value.consensus_tier) : null
  )

  // Under the chips: how many samples hold it and agree, what the others read,
  // the two formulas of a consensus that is not settled, and the one sample of
  // a batch peak in one alone.
  const others = computed(() => (row.value ? otherReadings(row.value, members.value) : []))
  const split = computed(() => (row.value ? unsettledSplit(row.value, members.value) : null))
  const batchAnswer = computed(() => {
    if (!row.value) return null
    const named = others.value.slice(0, OTHERS_NAMED)
    const rest = others.value.slice(OTHERS_NAMED).reduce((sum, { count }) => sum + count, 0)
    return {
      agreement: agreementLine(
        {
          formula: row.value.consensus_formula,
          present: row.value.n_present,
          assigned: row.value.n_assigned,
          winners: row.value.n_winner
        },
        app.data.sample.list?.length || null
      ),
      others: named,
      rest,
      split: split.value?.text ?? null,
      hand: markOf('manual').read(row.value),
      only: row.value.n_present === 1 ? (members.value[0] ?? null) : null
    }
  })

  // --- The level block ----------------------------------------------------------
  // What the ledger's level popover shows, with its ways down. A batch peak
  // with no formula has no level to come from anywhere.
  const levelBlock = computed(() =>
    row.value?.consensus_formula
      ? {
          claim: shownLevel.value?.source === 'claim' ? shownLevel.value : null,
          batchLevel: batchLevelOf(row.value),
          memberLevel: row.value.member_level ?? null,
          memberLevels: row.value.member_levels ?? null,
          ...levelSources.propsFor(row.value)
        }
      : null
  )

  // --- The samples strip ----------------------------------------------------------
  const strip = computed(() =>
    samplesStrip(app.data.sample.list, members.value, split.value?.formulas ?? null)
  )

  // Down to one sample's card, which steps through the members it was given:
  // every one of them, or those at the level it was opened by.
  const openMember = (member, at = members.value, level = null) =>
    row.value && jump.openMember(row.value, member, at, level)

  // --- Why its tier ---------------------------------------------------------------
  const whyHeading = computed(() => (row.value ? batchWhyTitle(row.value) : ''))
  const whyReasons = computed(() => orderedReasons(batchTierReasons(row.value?.tier_reasons)))
  const batchWhy = computed(
    () =>
      row.value && {
        notes: batchWhyNotes(row.value, members.value, { snapshot: snapshotId.value != null }),
        readings: holdingMarks(row.value)
      }
  )

  // --- The folded sections ------------------------------------------------------
  // Their open state (CardSection), kept while the card reads the same batch
  // peak again and folded shut when it opens another.
  const sectionFolds = reactive({})
  // The members table narrowed to one decision's samples, by its stage.
  const membersStage = ref(null)
  watch(
    () => card.openId,
    () => {
      for (const key of Object.keys(sectionFolds)) delete sectionFolds[key]
      membersStage.value = null
    }
  )
  // A reload that leaves no member on that stage drops the narrowing, as does
  // an earlier run's ledger, whose members carry none: it would show an empty
  // table no decision explains.
  watch(
    () => membersStage.value && !members.value.some((m) => m.stage === membersStage.value),
    (gone) => gone && (membersStage.value = null)
  )

  // Across the batch, in full. A reading that spans rows opens them in the
  // batch ledger's lens, as its badge there does.
  const across = computed(() =>
    row.value ? acrossReadings(row.value, ledger.value.groups ?? null) : []
  )
  const openLens = (group) =>
    group && useLedgerLensStore().open('batch', group, { batchId: app.data.batch.focusedId })

  // What the batch decided: an earlier run's ledger keeps no member's stage.
  const decided = computed(() =>
    batchDecisions(row.value, members.value, { known: snapshotId.value == null })
  )
  // A decision's count narrows the members table to its samples, and unfolds it.
  function narrowMembers(stage) {
    membersStage.value = stage
    if (stage) sectionFolds['section-members'] = true
  }

  // The members, ordered as the strip is.
  const memberTable = computed(() => {
    const all = row.value ? memberRows(row.value, strip.value) : []
    const stage = membersStage.value
    return stage ? all.filter((member) => member.stage === stage) : all
  })
  const memberCount = computed(() => strip.value.slots.filter((slot) => slot.member).length)

  // --- The verdict bar ------------------------------------------------------------
  // The batch-level verdict, as the ledger's Verdict column reads it, from the
  // same store, so one written in either place shows in the other.
  const batchVerdict = computed(() => {
    const verdicts = app.data.batchPeakVerification
    const record = row.value ? (verdicts.forAnchor(row.value) ?? null) : null
    return { record, stale: Boolean(record && verdicts.isStale(record, row.value)) }
  })
  const canEdit = computed(() => canEditWorkspace(app.data.workspace?.focused, app.auth?.user))
  // Why the bar records nothing here, or '' where it may.
  const verdictBlocked = computed(() => {
    if (!row.value?.consensus_formula) {
      return 'Nothing to judge yet: this batch peak has no consensus formula.'
    }
    if (!canEdit.value) return 'Recording a verdict needs the editor role in this workspace.'
    if (snapshotId.value != null) {
      return "An earlier run's ledger is read-only: open the current run to record a verdict."
    }
    return ''
  })

  return {
    app,
    row,
    state,
    notice,
    goneLine,
    loading,
    members,
    membersError,
    loadMembers,
    // The answer
    focusedAssignment,
    chipRole,
    headlineIsIon,
    peakSummary,
    ionization,
    ionizationTooltip,
    evidenceRow,
    isFamilyHead,
    listedAs,
    targetAs,
    identificationLevel,
    tierChipCap,
    batchAnswer,
    // A sample row's alone
    engineTierTooltip: constant(null),
    engineLevel: constant(null),
    engineLevelTooltip: constant(null),
    verification: constant(null),
    verifiable: constant(false),
    anchorConflict: constant(null),
    batchOpened: constant(null),
    batchAgreement: constant(null),
    // The level block and the strip
    levelBlock,
    strip,
    openMember,
    // Why: the batch's own reasons and readings; the evidence, the channels
    // and the same ion's readings are a sample row's alone.
    whyHeading,
    whyReasons,
    batchWhy,
    whyOwnerReasons: constant([]),
    reasonsOwner: constant(null),
    whyHold: constant(null),
    evidenceBar: constant(null),
    productParts: constant([]),
    productLine: constant(''),
    evidenceText: constant(''),
    neighbourPeak: () => null,
    groupOf: () => null,
    memberPeak: () => null,
    isOwnMember: () => false,
    corroboration: constant(null),
    otherReadings: constant([]),
    // The Why box's template ref, which the model holds.
    channelsMenu: ref(null),
    sameIonReadings: constant([]),
    ledgerServed: constant(false),
    // The folded sections and the verdict bar
    sectionFolds,
    across,
    openLens,
    decided,
    membersStage,
    narrowMembers,
    memberTable,
    memberCount,
    batchVerdict,
    verdictBlocked
  }
}
