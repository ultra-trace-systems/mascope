import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive, ref } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

import { num } from '@/lib/formatters'
import { isIsotopeLine } from '@/lib/isotopeLines'
import { EVIDENCE_LEVELS } from '@/lib/verification'
import { TIERING_PROVISIONAL } from '@/lib/tiers'
import {
  CONFIDENCE_OFF_TOOLTIP,
  EMPTY_REASONS
} from '@/lib/panes/PanePeakAssign/card/cardReadings.js'
import { CAPPING_RULES, tierReasonLabel } from '@/lib/tierReasons'
import { BATCH_CLAIM, BATCH_PEAK_LEVEL, LEVEL_ROW_CASES } from './levelRowCases.js'

// The inspector card for a peak with no committed formula. Two states reach it:
// a ledger row of tier `unassigned` (a real assignment row, just formula-less),
// and a focused peak with no assignment row at all (no run yet). Both used to
// read "Unassigned" over an empty evidence grid, saying nothing about which
// peak they were - and the first one offered a verdict form on nothing.

const PEAK = { peak_id: 'p-1', mz: 200.12345, height: 12345, area: 999 }

// Module-level so assertions see the same spy the component called: makeApp()
// runs afresh on every useApp() and would otherwise hand out a new one.
const verify = vi.fn(() => Promise.resolve(null))
const curate = vi.fn(() => Promise.resolve(null))
const loadAltScores = vi.fn(() => Promise.resolve([]))
const loadEvidence = vi.fn(() => Promise.resolve(null))
const loadCandidateMeasure = vi.fn(() => Promise.resolve(null))
const loadDetail = vi.fn(() => Promise.resolve())
const peakFocus = vi.fn()

let focusedPeak
let focusedAssignment
let ledger
// The sample's peaks, as the peak store lists them, and the run's ledger rows
// as the assignment store lists them.
let peakList
let ledgerRows
let verdictRecord
// The isotopologue family of the focused row, when a test needs one, and the
// one detail record the inspector fetches (for the focused assignment only).
let familyRows
let detailRecord
// Detail fetched for a row other than the focused one: the M0 of a focused
// isotopologue, whose tier reasons the card shows beneath the isotopologue's.
let otherDetails
// The focused sample's run record; `{ engine: 'batch' }` is a derived ledger.
let runRecord
// The on-demand measurement of the finder's formula-only shortlist: null until
// it lands, and `scoringNow` stands in for the request still being in flight.
let altScoreRecords
let scoringNow
// The on-demand measurement of a derived row's family, keyed by the M0's id.
let evidenceRecord
let evidenceKey
let measuringNow
// The deployment's ionization mechanisms, which name an alternative's channel.
let mechanisms
// A derived row's alternatives measured on this sample, keyed as the store keys
// them (`<row id>#<candidate>`), and the keys still in flight.
let candidateMeasures
let candidateMeasuring

const helpStub = {
  set: vi.fn(),
  docUrl: (path = '') => `/docs/${path}`,
  right: () => ({}),
  left: () => ({}),
  top: () => ({}),
  bottom: () => ({})
}

// The browser's paradigm and the batch ledger the card's group actions reach:
// Show in the ledger switches to the assignments, Plot them selects batch peaks.
// The ledger's scope (lib/ledger/scope.js), the tab store's `active`.
const tab = { active: 'batch' }
const batchPeakLedger = {
  list: [],
  selected: [],
  instrumentType: null,
  inPartition: () => true,
  showInstrument: vi.fn()
}
const notificationPush = vi.fn()

function makeApp() {
  return {
    data: {
      sample: { focusedId: 'si-1' },
      batchPeak: batchPeakLedger,
      batch: { focusedId: 'sb-1' },
      // `focused` is a getter over a ref so the pane's computeds actually
      // re-evaluate when a test moves the focus after mounting; a plain value
      // would be snapshotted at setup and no watcher would ever fire.
      peak: {
        list: peakList,
        get focused() {
          return focusedPeak.value
        },
        focus: peakFocus
      },
      peakAssignment: {
        // The sample's runs, which Assign sample's hold reads: none in flight.
        run: { list: [] },
        peak: {
          list: ledgerRows,
          // The focused peak's row is `focusedAssignment`; another peak's is
          // the ledger's own.
          forPeak: (id) =>
            id == null || String(id) === String(focusedPeak.value?.peak_id)
              ? focusedAssignment
              : (ledgerRows.find((row) => String(row.sample_peak_id) === String(id)) ?? null),
          // Keyed by id rather than answering every caller: the inspector loads
          // detail for the focused assignment, and for the M0 of a focused
          // isotopologue, so anything else it reads off another family member
          // has to come from that member's slim row.
          detailOf: (id) =>
            id != null && id === focusedAssignment?.peak_assignment_id
              ? detailRecord
              : (otherDetails.get(id) ?? null),
          familyOf: () => familyRows ?? (focusedAssignment ? [focusedAssignment] : []),
          run: runRecord,
          // Stands in for the store's family resolution over whatever `ledger`
          // holds. The rule itself is pinned against the real implementation in
          // stores/data/modules/peakAssignment/assignment.spec.js; what matters
          // here is that the inspector asks for it and uses the answer.
          m0Of: (row) =>
            isIsotopeLine(row) ? (ledger.get(row.owner_peak_assignment_id) ?? row) : row,
          loadDetail,
          // The scores are keyed by assignment id like the detail is, and the
          // pane must not read another row's measurement onto this one.
          altScoresOf: (id) =>
            id != null && id === focusedAssignment?.peak_assignment_id ? altScoreRecords : null,
          altScoresPending: () => scoringNow,
          loadAltScores,
          evidenceOf: (id) => (id != null && id === evidenceKey ? evidenceRecord : null),
          evidencePending: () => measuringNow,
          loadEvidence,
          candidateMeasureKey: (row, candidate) =>
            row?.peak_assignment_id != null && candidate != null
              ? `${row.peak_assignment_id}#${candidate}`
              : null,
          candidateMeasureOf: (key) => (key != null ? (candidateMeasures.get(key) ?? null) : null),
          candidateMeasurePending: (key) => key != null && candidateMeasuring.has(key),
          loadCandidateMeasure,
          curate
        },
        verification: { forAssignment: () => verdictRecord, verify },
        anchorContext: { overlayFor: () => anchorVerdictRecord }
      },
      ionization: { mechanism: { list: mechanisms } }
    },
    ui: { help: helpStub, tab, notification: { push: notificationPush } }
  }
}

// The batch-level verdict reaching the focused peak; null unless a test sets one.
let anchorVerdictRecord = null

vi.mock('@/stores', () => ({ useApp: () => makeApp() }))

// The batch ledger's jump into a sample, which the card reads to name the
// sample it shows; null here, as for a card opened in the sample scope.
// cardStates.spec.js covers the batch scope.
vi.mock('@/lib/panes/PaneBrowserMatch/stores/batchPeakJump.js', () => ({
  useBatchPeakJump: () => ({ opened: null, stepTo: vi.fn() })
}))

// The Assign sample launcher, which the card's own Assign sample reads for
// its hold: idle, with no launch on its way. cardStates.spec.js covers the
// hold.
vi.mock('@/lib/panes/PaneBrowserMatch/stores/assignmentLauncher.js', async (importOriginal) => ({
  ...(await importOriginal()),
  useAssignmentLauncher: () => ({ configVisible: false, launchingId: null })
}))

// The spectrum chart's preview store, which a not-found isotope line writes:
// a reactive stand-in, read back through the mocked module.
vi.mock('@/lib/panes/PanePeakAssign/preview.js', async () => {
  const { reactive } = await import('vue')
  const store = reactive({ peak: null })
  return { usePreview: () => store }
})

// The batch curation a derived row's "use this" goes through.
const batchCurate = vi.fn()
const batchRelease = vi.fn()
vi.mock('@/lib/panes/PanePeakAssign/stores/batchPeakCuration.js', () => ({
  useBatchPeakCuration: () => ({ curating: false, curate: batchCurate, release: batchRelease })
}))

// Stubbed rather than auto-stubbed: the badge renders nothing of its own for a
// null record, which would make "no badge" pass even with the block still there.
// The structure picker is stubbed below: it shows what the form hands it and
// answers with the claim a test sets here (BaseClaimStructure.spec.js covers it).
const claimStub = vi.hoisted(() => ({ claimed_inchikey: null, claimed_name: null, ready: true }))
// What the evidence showed is stubbed the same way: by default an MS/MS or
// orthogonal confirmation says it showed fragments or a separation (a 2b), and a
// standard names no independent line (BaseClaimEvidence.spec.js covers it).
const evidenceStub = vi.hoisted(() => ({
  details: { msms: 'fragments', orthogonal: 'separation' },
  line: null,
  ready: true,
  problem: null
}))
vi.mock('@/lib/base', async () => ({
  BaseClaimEvidence: {
    props: ['modelValue', 'evidence', 'initial'],
    emits: ['update:modelValue'],
    mounted() {
      this.$emit('update:modelValue', {
        evidence_detail: evidenceStub.details[this.evidence] ?? null,
        independent_line: this.evidence === 'reference_standard' ? evidenceStub.line : null,
        ready: evidenceStub.ready,
        problem: evidenceStub.problem
      })
    },
    template: '<div class="claim-evidence" :data-evidence="evidence" />'
  },
  BaseClaimStructure: {
    props: ['modelValue', 'candidates', 'evidence', 'initial'],
    emits: ['update:modelValue'],
    mounted() {
      this.$emit('update:modelValue', { ...claimStub })
    },
    template:
      '<div class="claim-structure" :data-candidates="JSON.stringify(candidates)" :data-evidence="evidence" :data-initial="initial?.claimed_inchikey ?? \'\'" />'
  },
  // Says what holds the tier, as its cap mark and its hover do.
  BaseTierTag: {
    props: ['tier', 'cap', 'role', 'showHand', 'claimed'],
    template:
      '<span class="tier-tag" :data-claimed="String(claimed)" :data-show-hand="String(showHand)" :data-cap-label="cap?.label ?? null" :data-cap="cap?.tooltip ?? null" ' +
      ':data-role="role" />'
  },
  // Says which level it was handed, so the level row's tests can read it off;
  // the chip itself has a spec of its own (base/BaseLevelTag.spec.js).
  BaseLevelTag: {
    props: ['level', 'role', 'evidence', 'lift', 'tooltip', 'fromBatch'],
    template:
      '<span class="level-tag" :data-level="level" :data-role="role" :data-tooltip="tooltip" ' +
      ":data-from-batch=\"fromBatch ? 'yes' : 'no'\" />"
  },
  BaseVerdictBadge: { props: ['record', 'compact'], template: '<span class="verdict-badge" />' },
  // Real: the tier row's provisional mark is read off what it draws.
  BaseProvisionalMark: (await vi.importActual('@/lib/base/BaseProvisionalMark.vue')).default,
  // Real: the batch lines' badges are read off the reading and tone they draw.
  BaseEvidenceBadge: (await vi.importActual('@/lib/base/BaseEvidenceBadge.vue')).default
}))

// The verdict dialog renders its content only while shown, as Popover does, so
// a test reads what the card shows before a verdict is clicked and after. The
// two calls that move an open dialog to another button are recorded.
const alignOverlay = vi.fn()
const focusDialog = vi.fn()
const PopoverStub = {
  // `container` and `target` as PrimeVue's own carries them, which the card's
  // fit to the window reads (lib/popoverFit.js).
  data: () => ({ visible: false, target: null }),
  computed: {
    container() {
      return this.visible ? this.$el : null
    }
  },
  methods: {
    show(event) {
      this.target = event?.currentTarget ?? null
      this.visible = true
    },
    hide() {
      this.visible = false
    },
    toggle() {
      this.visible = !this.visible
    },
    alignOverlay,
    focus: focusDialog
  },
  template: '<div v-if="visible" class="popover" role="dialog"><slot /></div>'
}

const GLOBAL_STUBS = {
  Button: { props: ['label'], template: '<button><slot />{{ label }}</button>' },
  InputText: {
    props: ['modelValue'],
    emits: ['update:modelValue'],
    template:
      '<input class="input-text" :value="modelValue" ' +
      '@input="$emit(\'update:modelValue\', $event.target.value)" />'
  },
  Popover: PopoverStub,
  Checkbox: {
    props: ['modelValue', 'inputId'],
    emits: ['update:modelValue'],
    template:
      '<input type="checkbox" class="checkbox" :id="inputId" :checked="modelValue" ' +
      '@change="$emit(\'update:modelValue\', $event.target.checked)" />'
  },
  // Marks the input Popover would focus, which the component names through
  // the input's passthrough options.
  RadioButton: {
    props: ['modelValue', 'value', 'inputId', 'name', 'pt'],
    emits: ['update:modelValue'],
    template:
      '<input type="radio" :id="inputId" :name="name" :value="value" ' +
      ':checked="modelValue === value" :data-autofocus="pt?.input?.autofocus ? \'\' : null" ' +
      '@change="$emit(\'update:modelValue\', value)" />'
  }
}

const { default: PanePeakAssign } = await import('@/lib/panes/PanePeakAssign/PanePeakAssign.vue')

// `recordTooltips` swaps the inert tooltip directive for one that writes its
// text onto the element, for the tests that read what a value says on hover.
async function mountPane({ recordTooltips = false, recordHelp = false } = {}) {
  const record = (el, binding) => el.setAttribute('data-tooltip', binding.value ?? '')
  const tooltip = recordTooltips ? { mounted: record, updated: record } : {}
  // `recordHelp` writes the help card's key onto the element it is bound to.
  const recordCard = (el, binding) => el.setAttribute('data-help', binding.value?.helpKey ?? '')
  const help = recordHelp ? { mounted: recordCard, updated: recordCard } : {}
  const wrapper = mount(PanePeakAssign, {
    global: { stubs: GLOBAL_STUBS, directives: { tooltip, help } }
  })
  await wrapper.vm.$nextTick()
  return wrapper
}

/** A ledger row as the inspector sees it. */
function assignment({ formula = null, tier = 'unassigned', mz = 200.12345, intensity = 12345 }) {
  return {
    peak_assignment_id: 'pa-1',
    sample_peak_id: 'p-1',
    sample_peak_mz: mz,
    sample_peak_intensity: intensity,
    assigned_formula: formula,
    tier,
    role: formula ? 'M0' : 'unassigned',
    fit_score: formula ? 0.9 : null
  }
}

/**
 * An isotopologue of `parent`, as the engine writes one: it carries
 * the M0's formula, tier and mechanism verbatim and differs only in which peak
 * it sits on. Registers the parent in `ledger` so `m0Of` can resolve it.
 */
function isotopologue(parent) {
  ledger.set(parent.peak_assignment_id, parent)
  return {
    ...parent,
    peak_assignment_id: 'pa-1-c0',
    sample_peak_id: 'p-2',
    sample_peak_mz: parent.sample_peak_mz + 1.00336,
    sample_peak_intensity: 60,
    role: 'iso_child',
    owner_peak_assignment_id: parent.peak_assignment_id,
    isotope_label: 'M+1'
  }
}

const VERDICT = {
  verdict: 'confirmed',
  evidence_level: 'msms',
  verified_by: 1,
  verified_utc: '2026-08-29T10:00:00Z'
}

const mz = (value) => `m/z ${num.mz.format(value)}`
// A note of a change by hand is one line; its whole sentence is its tooltip.
const noteSentence = (wrapper) => wrapper.find('.manual-note').attributes('data-tooltip')
const intensity = (value) => `intensity ${num.peakIntensity.format(value)}`

beforeEach(() => {
  // The card's Open match entry reads its own store (CardOpenMatch.vue).
  setActivePinia(createPinia())
  focusedPeak = ref(PEAK)
  focusedAssignment = null
  ledger = new Map()
  peakList = [PEAK]
  ledgerRows = []
  verdictRecord = null
  familyRows = null
  runRecord = null
  detailRecord = null
  otherDetails = new Map()
  Object.assign(evidenceStub, {
    details: { msms: 'fragments', orthogonal: 'separation' },
    line: null,
    ready: true,
    problem: null
  })
  Object.assign(claimStub, {
    claimed_inchikey: null,
    claimed_name: null,
    ready: true,
    problem: null
  })
  altScoreRecords = null
  scoringNow = false
  evidenceRecord = null
  evidenceKey = null
  measuringNow = false
  mechanisms = []
  candidateMeasures = new Map()
  candidateMeasuring = new Set()
  loadCandidateMeasure.mockClear()
})
afterEach(() => vi.clearAllMocks())

// The batch's co-variation reading, served on the detail read where the row
// reads its peak as the batch did: shown on its own line, and never weighed.
// The badge a batch line opens with: the registry's reading and its tone,
// drawn quiet, since the line beside it says the reading in words.
const badgeOf = (line) => {
  const badge = line.find('.evidence-badge')
  return badge.exists()
    ? {
        mark: badge.attributes('data-mark'),
        tone: badge.attributes('data-tone'),
        hidden: badge.attributes('aria-hidden')
      }
    : null
}

describe('PanePeakAssign co-variation', () => {
  const ROW = {
    peak_assignment_id: 'pa-cov',
    sample_peak_id: 'p-cov',
    sample_peak_mz: 200.12345,
    sample_peak_intensity: 12345,
    assigned_formula: 'C3H4O4',
    tier: 'assigned',
    role: 'M0',
    fit_score: 0.9
  }
  const record = (verdict, r, extra = {}) => ({
    formula: 'C3H4O4',
    verdict,
    r,
    n_spectra: 412,
    reason: null,
    partner_channel: '[M+NO3]-',
    partners: [{ channel: '[M+NO3]-', verdict, r, n_spectra: 412, reason: null }],
    normalised: true,
    ...extra
  })
  const line = (wrapper) => wrapper.find('[data-testid="co-variation"]')

  it('says the channels co-vary across the batch, with r', async () => {
    focusedAssignment = ROW
    detailRecord = { provenance: {}, batch_co_variation: record('co_varying', 0.82) }
    const wrapper = await mountPane({ recordTooltips: true })

    expect(line(wrapper).text()).toBe('Co-varies with [M+NO3]- across the batch, r 0.82')
    expect(line(wrapper).classes()).toContain('co_varying')
    expect(badgeOf(line(wrapper))).toEqual({
      mark: 'coVariation',
      tone: 'supports',
      hidden: 'true'
    })
    expect(line(wrapper).attributes('data-tooltip')).toBe(
      'Co-varies with its [M+NO3]- channel across the batch: r 0.82 over 412 spectra. ' +
        "Compared as log intensities, divided by each spectrum's reagent signal, with the " +
        'variation all peaks of the batch share removed. ' +
        'For information only: it does not change any tier.'
    )
  })

  it('says a pair that cannot be read so, with no r', async () => {
    focusedAssignment = ROW
    detailRecord = {
      provenance: {},
      batch_co_variation: record('untestable', null, { reason: 'flat' })
    }
    const wrapper = await mountPane()

    expect(line(wrapper).text()).toBe('Co-variation with [M+NO3]- could not be tested')
    expect(line(wrapper).classes()).toContain('untestable')
    expect(badgeOf(line(wrapper))).toMatchObject({ mark: 'coVariation', tone: 'neutral' })
  })

  it('shows nothing where the batch read no co-variation for the row', async () => {
    focusedAssignment = ROW
    detailRecord = { provenance: {}, batch_co_variation: null }
    const wrapper = await mountPane()

    expect(line(wrapper).exists()).toBe(false)
  })
})

// The batch's isotope checks, served on the detail read where the row reads its
// peak as the checks did: one line of tags, and never weighed.
describe('PanePeakAssign batch checks', () => {
  const ROW = {
    peak_assignment_id: 'pa-checks',
    sample_peak_id: 'p-checks',
    sample_peak_mz: 138.94,
    sample_peak_intensity: 12345,
    assigned_formula: 'C2H4O2',
    tier: 'assigned',
    role: 'M0',
    fit_score: 0.9
  }
  const checks = {
    formula: 'C2H4O2',
    ion_formula: 'C2H4BrO2-',
    halogen_lock: {
      element: 'Br',
      label: '81Br',
      n_ion: 1,
      n_neutral: 0,
      judged: 6,
      holds: 6,
      verdict: 'locked'
    }
  }
  const line = (wrapper) => wrapper.find('[data-testid="batch-checks"]')

  it("names the facts the batch states of the row's reading", async () => {
    focusedAssignment = ROW
    detailRecord = { provenance: {}, batch_checks: checks }
    const wrapper = await mountPane({ recordTooltips: true })

    expect(line(wrapper).text()).toBe('Batch facts: Br lock')
    expect(badgeOf(line(wrapper))).toMatchObject({ mark: 'facts', tone: 'supports' })
    expect(line(wrapper).attributes('data-tooltip')).toMatch(
      /^Halogen lock: its 81Br line is at the exact spacing, and at the height expected for 1 bromine atom/
    )
    expect(line(wrapper).attributes('data-tooltip')).toMatch(
      /These checks change no tier, but .* a stronger identification level\.$/
    )
  })

  it('shows nothing where the batch states none for the row', async () => {
    focusedAssignment = ROW
    detailRecord = { provenance: {}, batch_checks: null }
    const wrapper = await mountPane()

    expect(line(wrapper).exists()).toBe(false)
  })
})

// The batch search's persistence admission, served on the detail read for
// every row on the peak; the batch's reasons only on a row of the reading the
// search elected.
describe('PanePeakAssign persistence admission', () => {
  const ROW = {
    peak_assignment_id: 'pa-persist',
    sample_peak_id: 'p-persist',
    sample_peak_mz: 150.0913,
    sample_peak_intensity: 40,
    assigned_formula: 'C9H11NO',
    tier: 'assigned',
    role: 'M0',
    fit_score: 0.9
  }
  const record = {
    share: 0.9167,
    n_present: 11,
    n_samples: 12,
    split: 0.4583,
    formula: 'C9H11NO',
    ion_formula: 'C9H12NO+',
    ionization_mechanism_id: 'mech-h'
  }
  const held = [{ rule: 'persistence_only', detail: 'searched because ...', caps: true }]
  const line = (wrapper) => wrapper.find('[data-testid="batch-persistence"]')

  it('names the share the admission rested on, and that the batch holds the reading', async () => {
    // A run's own row of the reading, at the run's tier: what the line says
    // is the batch peak's.
    focusedAssignment = ROW
    detailRecord = {
      provenance: {},
      batch_persistence: { ...record, tier_reasons: held, consensus_tier: 'candidate' }
    }
    const wrapper = await mountPane({ recordTooltips: true })

    expect(line(wrapper).text()).toBe(
      'Searched on persistence: in 11 of 12 spectra (92 %), held at candidate'
    )
    expect(line(wrapper).classes()).toContain('held')
    expect(badgeOf(line(wrapper))).toMatchObject({ mark: 'persistence', tone: 'holds-back' })
    expect(line(wrapper).attributes('data-tooltip')).toMatch(
      /above the batch's threshold of 46 %, not because of its height\./
    )
    expect(line(wrapper).attributes('data-tooltip')).toMatch(/the tier stays at candidate until/)
  })

  it('says the reading is already below candidate where the vote put the batch peak there', async () => {
    focusedAssignment = { ...ROW, tier: 'below_assignability' }
    detailRecord = {
      provenance: {},
      batch_persistence: { ...record, tier_reasons: held, consensus_tier: 'below_assignability' }
    }
    const wrapper = await mountPane({ recordTooltips: true })

    expect(line(wrapper).text()).toBe(
      'Searched on persistence: in 11 of 12 spectra (92 %), already below candidate'
    )
    expect(line(wrapper).classes()).toContain('lower')
    expect(line(wrapper).classes()).not.toContain('held')
    expect(badgeOf(line(wrapper))).toMatchObject({ mark: 'persistence', tone: 'holds-back' })
    expect(line(wrapper).attributes('data-tooltip')).toMatch(/would stay at candidate/)
  })

  it('names the share alone on a row that reads the peak another way', async () => {
    focusedAssignment = { ...ROW, assigned_formula: 'C10H13N' }
    detailRecord = {
      provenance: {},
      batch_persistence: { ...record, tier_reasons: null, consensus_tier: null }
    }
    const wrapper = await mountPane()

    expect(line(wrapper).text()).toBe('Searched on persistence: in 11 of 12 spectra (92 %)')
    expect(line(wrapper).classes()).not.toContain('held')
    expect(line(wrapper).classes()).not.toContain('lower')
    // Something besides its peak has seen the reading: the admission holds
    // nothing back.
    expect(badgeOf(line(wrapper))).toMatchObject({ mark: 'persistence', tone: 'neutral' })
  })

  it('shows nothing where the search took the peak on its height', async () => {
    focusedAssignment = ROW
    detailRecord = { provenance: {}, batch_persistence: null }
    const wrapper = await mountPane()

    expect(line(wrapper).exists()).toBe(false)
  })
})

// The batch's flat-series reading of the trace, served on a row of the
// reading it was read on, with what the rule did to the batch peak.
// The batch's flat-series flag on the trace, served on a row of the reading
// it was read on. It moves no tier.
describe('PanePeakAssign flat series', () => {
  const ROW = {
    peak_assignment_id: 'pa-flat',
    sample_peak_id: 'p-flat',
    sample_peak_mz: 112.0505,
    sample_peak_intensity: 400,
    assigned_formula: 'C2H3N3',
    tier: 'assigned',
    role: 'M0',
    fit_score: 0.9
  }
  const record = {
    formula: 'C2H3N3',
    verdict: 'flat',
    cv: 0.0812,
    n_present: 22,
    n_spectra: 24,
    share: 0.9167,
    normaliser: 'reagent',
    normalised: true,
    source_ion: null
  }
  const line = (wrapper) => wrapper.find('[data-testid="batch-flat-series"]')

  it('says the trace is flat, against what, and that the tier stands', async () => {
    focusedAssignment = ROW
    detailRecord = { provenance: {}, batch_flat_series: record }
    const wrapper = await mountPane({ recordTooltips: true })

    expect(line(wrapper).text()).toBe('Flat series: cv 0.08 in 92 % of the samples')
    expect(line(wrapper).classes()).not.toContain('source')
    expect(badgeOf(line(wrapper))).toMatchObject({ mark: 'flatSeries', tone: 'neutral' })
    expect(line(wrapper).attributes('data-tooltip')).toMatch(
      /compared across the 22 of the batch's 24 samples it is in \(92 %\), divided by the batch's reagent ion signal\./
    )
    expect(line(wrapper).attributes('data-tooltip')).toMatch(/so it does not change the tier\.$/)
  })

  it("names the ion where the source's list holds it", async () => {
    focusedAssignment = { ...ROW, assigned_formula: 'NO2' }
    detailRecord = {
      provenance: {},
      batch_flat_series: {
        ...record,
        formula: 'NO2',
        source_ion: { ion_formula: 'NO2-', label: '[NO2]-' }
      }
    }
    const wrapper = await mountPane()

    expect(line(wrapper).text()).toBe(
      'Flat series: cv 0.08 in 92 % of the samples, a [NO2]- ion of the source'
    )
    expect(line(wrapper).classes()).toContain('source')
  })

  it('says a varying trace varies', async () => {
    focusedAssignment = ROW
    detailRecord = {
      provenance: {},
      batch_flat_series: { ...record, verdict: 'varying', cv: 0.61 }
    }
    const wrapper = await mountPane()

    expect(line(wrapper).text()).toBe('Varies across the batch: cv 0.61')
  })

  it('shows nothing where the batch read no flatness for the row', async () => {
    focusedAssignment = ROW
    detailRecord = { provenance: {}, batch_flat_series: null }
    const wrapper = await mountPane()

    expect(line(wrapper).exists()).toBe(false)
  })
})

// The batch's isotopologue stamp on this sample's peak, and the parent's own
// record on its monoisotopic row: one line each, under the channel badge.
describe('PanePeakAssign isotopologue stamping', () => {
  const PARENT_PEAK = { peak_id: 'p-parent', mz: 138.94, height: 1e5, area: 1 }
  const ROW = {
    peak_assignment_id: 'pa-x',
    sample_peak_id: 'p-1',
    sample_peak_mz: 140.93795,
    sample_peak_intensity: 9.7e4,
    assigned_formula: 'C5H8O3',
    tier: 'assigned',
    role: 'M0',
    fit_score: 0.9
  }
  const STAMP = {
    batch_peak_id: 'bp-parent',
    formula: 'C2H4O2',
    label: '81Br',
    ratio: 0.9728,
    judged: 6,
    holds: 6,
    share: 1,
    n_predicted: 4,
    n_picker: 2,
    stamp_source: 'predicted',
    parent_sample_peak_id: 'p-parent'
  }
  const stampLine = (wrapper) => wrapper.find('[data-testid="batch-stamp"]')
  const recordLine = (wrapper) => wrapper.find('[data-testid="batch-isotopologues"]')

  it('names the parent and links its peak in this sample', async () => {
    peakList = [PEAK, PARENT_PEAK]
    focusedAssignment = ROW
    detailRecord = { provenance: {}, batch_stamped_isotopologue_of: STAMP }
    const wrapper = await mountPane({ recordTooltips: true })

    const line = stampLine(wrapper)
    expect(line.text()).toBe(
      'Stamped by the batch as the 81Br isotopologue of C2H4O2 (found by the batch alone)'
    )
    expect(line.element.tagName).toBe('BUTTON')
    // Another peak's isotope line says nothing of this row's formula.
    expect(badgeOf(line)).toMatchObject({ mark: 'isotopes', tone: 'neutral' })
    expect(line.attributes('data-tooltip')).toMatch(/Click to select its main peak\.$/)
    await line.trigger('click')
    expect(peakFocus).toHaveBeenCalledWith(PARENT_PEAK)
  })

  it("is no link where the sample's peak list lacks the parent's peak", async () => {
    focusedAssignment = ROW
    detailRecord = {
      provenance: {},
      batch_stamped_isotopologue_of: { ...STAMP, stamp_source: 'picker' }
    }
    const wrapper = await mountPane({ recordTooltips: true })

    const line = stampLine(wrapper)
    expect(line.element.tagName).toBe('DIV')
    expect(line.text()).toMatch(/\(also assigned by this sample's own run\)$/)
    expect(line.classes()).toContain('picker')
    expect(line.attributes('data-tooltip')).not.toMatch(/Click/)
  })

  it('shows the stamp on an unassigned row too', async () => {
    focusedAssignment = { ...ROW, assigned_formula: null, role: 'unassigned', tier: 'unassigned' }
    detailRecord = { provenance: {}, batch_stamped_isotopologue_of: STAMP }
    const wrapper = await mountPane()

    expect(stampLine(wrapper).exists()).toBe(true)
  })

  it("lists the parent's isotope lines on its own row", async () => {
    focusedAssignment = { ...ROW, assigned_formula: 'C2H4O2' }
    detailRecord = {
      provenance: {},
      batch_diagnostic_isotopologues: {
        formula: 'C2H4O2',
        n_predicted: 2,
        n_found: 1,
        n_stamped: 1,
        predicted: [
          { label: '81Br', stamped: true, judged: 6, holds: 6, share: 1, verdict: 'stamped' },
          { label: '18O', stamped: false, reason: 'not_found', verdict: 'untestable' }
        ]
      }
    }
    const wrapper = await mountPane({ recordTooltips: true })

    expect(recordLine(wrapper).text()).toBe('1 of 2 isotope lines stamped by the batch')
    expect(recordLine(wrapper).classes()).toContain('stamped')
    expect(badgeOf(recordLine(wrapper))).toMatchObject({ mark: 'isotopes', tone: 'supports' })
    expect(recordLine(wrapper).attributes('data-tooltip')).toMatch(
      /81Br: stamped, at its predicted height in 6 of 6 samples .*18O: no batch peak at its predicted mass\./
    )
    expect(stampLine(wrapper).exists()).toBe(false)
  })

  it('shows no count where the batch found none of the predicted lines', async () => {
    focusedAssignment = { ...ROW, assigned_formula: 'C2H4O2' }
    detailRecord = {
      provenance: {},
      batch_diagnostic_isotopologues: {
        formula: 'C2H4O2',
        n_predicted: 3,
        n_found: 0,
        n_stamped: 0,
        predicted: [{ label: '81Br', stamped: false, reason: 'not_found', verdict: 'untestable' }]
      }
    }
    const wrapper = await mountPane()

    expect(recordLine(wrapper).exists()).toBe(false)
  })

  it('shows neither where the batch stamped nothing about the row', async () => {
    focusedAssignment = ROW
    detailRecord = { provenance: {} }
    const wrapper = await mountPane()

    expect(stampLine(wrapper).exists()).toBe(false)
    expect(recordLine(wrapper).exists()).toBe(false)
  })
})

// Open match (MAS-713, decided in MAS-1772) sits under the answer of a target
// row's card: the sample card offers the focused row's entry.
describe('PanePeakAssign Open match', () => {
  const targeted = () => ({
    ...assignment({ formula: 'HNO3', tier: 'assigned' }),
    target_compound_id: 'tco-1',
    target_ion_id: 'ti-1'
  })

  it("offers the entry on a target row's card", async () => {
    focusedAssignment = targeted()
    const wrapper = await mountPane()
    expect(wrapper.find('[data-testid="card-open-match-wrap"]').exists()).toBe(true)
  })

  it('offers none on a row no target names', async () => {
    focusedAssignment = assignment({ formula: 'HNO3', tier: 'assigned' })
    const wrapper = await mountPane()
    expect(wrapper.find('[data-testid="card-open-match-wrap"]').exists()).toBe(false)
  })
})

describe('PanePeakAssign unassigned card', () => {
  it('names the peak on the fallback card, which has no assignment row at all', async () => {
    const wrapper = await mountPane()
    const text = wrapper.find('.insp-sub').text()

    expect(wrapper.find('[data-testid="no-row-card"]').text()).toContain('No assignment')
    expect(text).toContain(mz(PEAK.mz))
    expect(text).toContain(intensity(PEAK.height))
  })

  it('names the peak on an unassigned ledger row, which carries its own values', async () => {
    focusedAssignment = assignment({ formula: null, mz: 314.15926, intensity: 4200 })
    const wrapper = await mountPane()
    const text = wrapper.find('.insp-sub').text()

    expect(text).toContain(mz(314.15926))
    expect(text).toContain(intensity(4200))
  })

  // The formula names an assigned card, and its ion line says where the peak
  // sits; the peak's own summary line is the unassigned card's.
  it('leaves an assigned card alone - its formula already names it', async () => {
    focusedAssignment = assignment({ formula: 'C10H12', tier: 'assigned' })
    const wrapper = await mountPane()

    expect(wrapper.text()).toContain('C10H12')
    expect(wrapper.find('[data-testid="peak-summary"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="ion-line"]').text()).toContain(mz(200.12345))
    expect(wrapper.text()).not.toContain(intensity(12345))
  })

  it('shows what it has when the peak carries no intensity', async () => {
    focusedPeak.value = { peak_id: 'p-1', mz: 200.12345, height: null }
    const wrapper = await mountPane()

    expect(wrapper.find('.insp-sub').text()).toBe(mz(200.12345))
  })
})

// A verdict on a formula-less row is a judgment about nothing: kept among the
// hand labels, with no evidence for the confidence calibration to learn from.
describe('PanePeakAssign verification gating', () => {
  it('offers no verdict form on a formula-less row', async () => {
    focusedAssignment = assignment({ formula: null })
    const wrapper = await mountPane()

    expect(wrapper.find('.verify').exists()).toBe(false)
    expect(wrapper.vm.showVerifyForm).toBe(false)
    expect(wrapper.text()).not.toContain('Verification')
    expect(wrapper.text()).not.toContain('Confirm')
  })

  it('hides a verdict an earlier run left on a formula-less row', async () => {
    focusedAssignment = assignment({ formula: null })
    verdictRecord = VERDICT
    const wrapper = await mountPane()

    expect(wrapper.find('.verdict-badge').exists()).toBe(false)
  })

  it('treats an empty formula as no formula', async () => {
    focusedAssignment = assignment({ formula: '', tier: 'below_assignability' })
    const wrapper = await mountPane()

    expect(wrapper.find('.verify').exists()).toBe(false)
  })

  it('still verifies a real assignment', async () => {
    focusedAssignment = assignment({ formula: 'C10H12', tier: 'assigned' })
    const wrapper = await mountPane()

    expect(wrapper.find('.verify').exists()).toBe(true)
    expect(wrapper.vm.showVerifyForm).toBe(true)
    expect(wrapper.text()).toContain('Confirm')
  })

  it('shows the badge for a verified assignment', async () => {
    focusedAssignment = assignment({ formula: 'C10H12', tier: 'assigned' })
    verdictRecord = VERDICT
    const wrapper = await mountPane()

    expect(wrapper.find('.verdict-badge').exists()).toBe(true)
  })
})

// Every verdict may carry a note, and a confirmation also names the evidence
// behind it. So the card shows the three verdicts, and each asks for the rest
// in a small dialog of its own.
describe('PanePeakAssign verdict dialog', () => {
  const ROW = assignment({ formula: 'C10H12', tier: 'assigned' })
  const verdictButton = (wrapper, label) =>
    wrapper.findAll('.verify-buttons button').find((button) => button.text() === label)
  const dialog = (wrapper) => wrapper.find('[data-testid="verdict-dialog"]')
  const submit = (wrapper) => dialog(wrapper).find('[data-testid="verdict-submit"]')
  const level = (wrapper, value) => dialog(wrapper).find(`input[type="radio"][value="${value}"]`)
  const noteField = (wrapper) => dialog(wrapper).find('input.input-text')

  beforeEach(() => {
    focusedAssignment = ROW
  })

  it('shows the three verdicts, and asks for the evidence only once Confirm is clicked', async () => {
    const wrapper = await mountPane()

    expect(wrapper.findAll('.verify-buttons .verdict-button').map((b) => b.text())).toEqual([
      'Confirm',
      'Reject',
      'Unsure'
    ])
    expect(dialog(wrapper).exists()).toBe(false)
    expect(wrapper.find('input[type="radio"]').exists()).toBe(false)
    expect(wrapper.find('input.input-text').exists()).toBe(false)

    await verdictButton(wrapper, 'Confirm').trigger('click')

    expect(dialog(wrapper).text()).toContain('Confirm C10H12')
    expect(
      dialog(wrapper)
        .findAll('label')
        .map((label) => label.text())
    ).toEqual(EVIDENCE_LEVELS.map(({ label }) => label))
    expect(noteField(wrapper).exists()).toBe(true)
    expect(verify).not.toHaveBeenCalled()
  })

  it('asks for a note on a rejection, and records it with no level', async () => {
    const wrapper = await mountPane()
    // Picked in a Confirm dialog that was then left without confirming.
    wrapper.vm.evidenceLevel = 'msms'

    await verdictButton(wrapper, 'Reject').trigger('click')
    expect(verify).not.toHaveBeenCalled()
    expect(dialog(wrapper).text()).toContain('Reject C10H12')
    expect(dialog(wrapper).find('input[type="radio"]').exists()).toBe(false)
    expect(submit(wrapper).text()).toBe('Reject')
    expect(submit(wrapper).attributes('disabled')).toBeUndefined()

    await noteField(wrapper).setValue(' the adduct is wrong ')
    await submit(wrapper).trigger('click')
    await flushPromises()

    expect(verify.mock.calls).toEqual([
      [
        {
          peak_assignment_id: 'pa-1',
          verdict: 'rejected',
          evidence_level: null,
          note: 'the adduct is wrong'
        }
      ]
    ])
    expect(dialog(wrapper).exists()).toBe(false)
  })

  it('asks the same of an unsure, which may go without a note', async () => {
    const wrapper = await mountPane()

    await verdictButton(wrapper, 'Unsure').trigger('click')
    expect(dialog(wrapper).text()).toContain('Unsure about C10H12')
    await submit(wrapper).trigger('click')
    await flushPromises()

    expect(verify.mock.calls).toEqual([
      [{ peak_assignment_id: 'pa-1', verdict: 'unsure', evidence_level: null, note: null }]
    ])
  })

  it('focuses the note where no level is asked for', async () => {
    const wrapper = await mountPane()
    await verdictButton(wrapper, 'Reject').trigger('click')

    expect(noteField(wrapper).attributes('autofocus')).toBeDefined()
  })

  it('offers the structures the lists name, and records the claim with the confirmation', async () => {
    const GLUCOSE = 'WQZGKKKJIJFFOK-GASJEMHNSA-N'
    detailRecord = {
      provenance: {
        reference_identities: [
          { name: 'D-glucose', source: 'sugars', inchikey: GLUCOSE },
          { name: 'unkeyed', source: 'sugars', inchikey: null }
        ]
      },
      known_compounds: []
    }
    Object.assign(claimStub, { claimed_inchikey: GLUCOSE, claimed_name: 'D-glucose' })
    const wrapper = await mountPane()
    await verdictButton(wrapper, 'Confirm').trigger('click')
    expect(dialog(wrapper).find('.claim-structure').exists()).toBe(false)

    await level(wrapper, 'reference_standard').trigger('change')
    const picker = dialog(wrapper).find('.claim-structure')
    expect(JSON.parse(picker.attributes('data-candidates'))).toEqual([
      { inchikey: GLUCOSE, name: 'D-glucose', label: 'sugars' }
    ])
    await submit(wrapper).trigger('click')
    await flushPromises()

    expect(verify.mock.calls[0][0]).toEqual({
      peak_assignment_id: 'pa-1',
      verdict: 'confirmed',
      evidence_level: 'reference_standard',
      note: null,
      claimed_inchikey: GLUCOSE,
      claimed_name: 'D-glucose'
    })
  })

  it("offers the target's declared structure first", async () => {
    const GLUCOSE = 'WQZGKKKJIJFFOK-GASJEMHNSA-N'
    const FRUCTOSE = 'BJHIKXHVCXFQLS-UYFOZJQFSA-N'
    detailRecord = {
      provenance: {
        reference_identities: [{ name: 'fructose', source: 'sugars', inchikey: FRUCTOSE }]
      },
      known_compounds: [],
      reference_listing: {
        name: 'fructose',
        source: 'sugars',
        inchikey: FRUCTOSE,
        tags: [],
        total: 1,
        target: { label: 'target', name: 'glucose', inchikey: GLUCOSE, listed: true }
      }
    }
    const wrapper = await mountPane()
    await verdictButton(wrapper, 'Confirm').trigger('click')
    await level(wrapper, 'reference_standard').trigger('change')

    expect(
      JSON.parse(dialog(wrapper).find('.claim-structure').attributes('data-candidates'))
    ).toEqual([
      { inchikey: GLUCOSE, name: 'glucose', label: 'target' },
      { inchikey: FRUCTOSE, name: 'fructose', label: 'sugars' }
    ])
  })

  it('will not confirm while the structure the evidence needs is missing', async () => {
    claimStub.ready = false
    const wrapper = await mountPane()
    await verdictButton(wrapper, 'Confirm').trigger('click')
    await level(wrapper, 'msms').trigger('change')

    expect(submit(wrapper).attributes('disabled')).toBeDefined()
    await submit(wrapper).trigger('click')
    await flushPromises()
    expect(verify).not.toHaveBeenCalled()
  })

  it('will not confirm until a level is picked, then records it with the note', async () => {
    const wrapper = await mountPane()
    await verdictButton(wrapper, 'Confirm').trigger('click')

    expect(submit(wrapper).text()).toBe('Confirm')
    expect(submit(wrapper).attributes('disabled')).toBeDefined()

    await level(wrapper, 'pattern').trigger('change')
    await noteField(wrapper).setValue('  both adducts line up  ')
    expect(submit(wrapper).attributes('disabled')).toBeUndefined()

    await submit(wrapper).trigger('click')
    await flushPromises()

    expect(verify.mock.calls).toEqual([
      [
        {
          peak_assignment_id: 'pa-1',
          verdict: 'confirmed',
          evidence_level: 'pattern',
          note: 'both adducts line up'
        }
      ]
    ])
    expect(dialog(wrapper).exists()).toBe(false)
  })

  it('records from the note with Enter', async () => {
    const wrapper = await mountPane()
    await verdictButton(wrapper, 'Confirm').trigger('click')
    await level(wrapper, 'msms').trigger('change')

    await noteField(wrapper).trigger('keydown', { key: 'Enter' })
    await flushPromises()

    expect(verify.mock.calls[0][0]).toMatchObject({ verdict: 'confirmed', evidence_level: 'msms' })
    expect(dialog(wrapper).exists()).toBe(false)
  })

  // One dialog serves the three buttons: clicked while it is open for another
  // verdict, it asks what this one asks, beside the button just clicked.
  it('turns to the verdict clicked while it is open for another', async () => {
    const wrapper = await mountPane()
    await verdictButton(wrapper, 'Confirm').trigger('click')
    expect(alignOverlay).not.toHaveBeenCalled()

    await verdictButton(wrapper, 'Reject').trigger('click')
    await flushPromises()

    expect(dialog(wrapper).text()).toContain('Reject C10H12')
    expect(dialog(wrapper).find('input[type="radio"]').exists()).toBe(false)
    expect(alignOverlay).toHaveBeenCalledTimes(1)
    expect(focusDialog).toHaveBeenCalledTimes(1)
  })

  it('fits the dialog to the window again when it moves to another button', async () => {
    // The verdict bar sits at the card's foot: 600 px down a 700 px window.
    vi.stubGlobal('innerHeight', 700)
    const rect = vi
      .spyOn(HTMLElement.prototype, 'getBoundingClientRect')
      .mockReturnValue({ top: 600, bottom: 630, left: 0, right: 0, width: 0, height: 30 })
    try {
      const wrapper = await mountPane()
      await verdictButton(wrapper, 'Confirm').trigger('click')
      Object.defineProperty(wrapper.find('.popover').element, 'offsetHeight', { value: 300 })

      await verdictButton(wrapper, 'Reject').trigger('click')
      await flushPromises()

      // Above the button, its foot on it, as PrimeVue's flipped margin expects.
      const popover = wrapper.find('.popover').element
      expect(popover.style.top).toBe('300px')
      expect(popover.classList.contains('p-popover-flipped')).toBe(true)
      // And on every open, through the Popover's own show and hide.
      const { onShow, onHide } = wrapper
        .findAllComponents(PopoverStub)
        .find((stub) => stub.find('[data-testid="verdict-dialog"]').exists()).vm.$.vnode.props
      expect(typeof onShow).toBe('function')
      expect(typeof onHide).toBe('function')
    } finally {
      rect.mockRestore()
      vi.unstubAllGlobals()
    }
  })

  it('keeps the dialog and what was entered when the verdict fails', async () => {
    verify.mockRejectedValueOnce(new Error('network'))
    const wrapper = await mountPane()
    await verdictButton(wrapper, 'Confirm').trigger('click')
    await level(wrapper, 'msms').trigger('change')
    await noteField(wrapper).setValue('matches the standard')

    await submit(wrapper).trigger('click')
    await flushPromises()

    expect(dialog(wrapper).exists()).toBe(true)
    expect(level(wrapper, 'msms').element.checked).toBe(true)
    expect(noteField(wrapper).element.value).toBe('matches the standard')
  })

  it('closes on a refusal, where the card says editor access is required', async () => {
    verify.mockRejectedValueOnce({ response: { status: 403 } })
    const wrapper = await mountPane()
    await verdictButton(wrapper, 'Reject').trigger('click')

    await submit(wrapper).trigger('click')
    await flushPromises()

    expect(dialog(wrapper).exists()).toBe(false)
    expect(wrapper.find('.verify-denied').text()).toContain('Editor access is required to verify')
  })

  it('focuses the strongest level on a fresh confirmation', async () => {
    const wrapper = await mountPane()
    await verdictButton(wrapper, 'Confirm').trigger('click')

    const focused = dialog(wrapper).findAll('input[data-autofocus]')
    expect(focused.map((input) => input.attributes('value'))).toEqual([EVIDENCE_LEVELS[0].value])
    expect(noteField(wrapper).attributes('autofocus')).toBeUndefined()
  })

  it('opens on the verdict being changed, its level picked and focused', async () => {
    verdictRecord = { ...VERDICT, note: 'matches the standard' }
    const wrapper = await mountPane()

    await wrapper.find('.verify-current button').trigger('click')
    await verdictButton(wrapper, 'Confirm').trigger('click')

    expect(level(wrapper, 'msms').element.checked).toBe(true)
    expect(
      dialog(wrapper)
        .findAll('input[data-autofocus]')
        .map((i) => i.attributes('value'))
    ).toEqual(['msms'])
    expect(noteField(wrapper).element.value).toBe('matches the standard')
  })

  it('starts a changed confirmation from the structure it names', async () => {
    const GLUCOSE = 'WQZGKKKJIJFFOK-GASJEMHNSA-N'
    verdictRecord = { ...VERDICT, claimed_inchikey: GLUCOSE, claimed_name: 'D-glucose' }
    const wrapper = await mountPane()

    await wrapper.find('.verify-current button').trigger('click')
    await verdictButton(wrapper, 'Confirm').trigger('click')

    expect(dialog(wrapper).find('.claim-structure').attributes('data-initial')).toBe(GLUCOSE)
  })

  it('sends what the MS/MS showed, and the structure it names, with the confirmation', async () => {
    const GLUCOSE = 'WQZGKKKJIJFFOK-GASJEMHNSA-N'
    Object.assign(claimStub, { claimed_inchikey: GLUCOSE, claimed_name: 'D-glucose' })
    const wrapper = await mountPane()
    await verdictButton(wrapper, 'Confirm').trigger('click')
    await level(wrapper, 'msms').trigger('change')
    await flushPromises()
    expect(dialog(wrapper).find('.claim-evidence').attributes('data-evidence')).toBe('msms')
    await submit(wrapper).trigger('click')
    await flushPromises()
    expect(verify.mock.calls[0][0]).toEqual({
      peak_assignment_id: 'pa-1',
      verdict: 'confirmed',
      evidence_level: 'msms',
      note: null,
      claimed_inchikey: GLUCOSE,
      claimed_name: 'D-glucose',
      evidence_detail: 'fragments'
    })
  })

  it("sends a standard's independent line, for level 1", async () => {
    const GLUCOSE = 'WQZGKKKJIJFFOK-GASJEMHNSA-N'
    evidenceStub.line = 'separation'
    Object.assign(claimStub, { claimed_inchikey: GLUCOSE, claimed_name: 'D-glucose' })
    const wrapper = await mountPane()
    await verdictButton(wrapper, 'Confirm').trigger('click')
    await level(wrapper, 'reference_standard').trigger('change')
    await flushPromises()
    await submit(wrapper).trigger('click')
    await flushPromises()
    expect(verify.mock.calls[0][0]).toMatchObject({
      evidence_level: 'reference_standard',
      independent_line: 'separation',
      claimed_inchikey: GLUCOSE
    })
  })

  it('will not confirm until the evidence says what it showed', async () => {
    Object.assign(evidenceStub, { details: {}, ready: false, problem: 'Say what the MS/MS showed' })
    const wrapper = await mountPane()
    await verdictButton(wrapper, 'Confirm').trigger('click')
    await level(wrapper, 'msms').trigger('change')
    await flushPromises()
    expect(dialog(wrapper).find('.claim-structure').exists()).toBe(false)
    await submit(wrapper).trigger('click')
    await flushPromises()
    expect(verify).not.toHaveBeenCalled()
  })

  it('lets a rejection of a live confirmation say a standard disagreed, refuting it', async () => {
    verdictRecord = VERDICT
    const wrapper = await mountPane()
    await wrapper.find('.verify-current button').trigger('click')
    await verdictButton(wrapper, 'Reject').trigger('click')
    const refute = dialog(wrapper).find('[data-testid="verdict-refute"]')
    expect(refute.exists()).toBe(true)
    await refute.setValue(true)
    await submit(wrapper).trigger('click')
    await flushPromises()
    expect(verify.mock.calls[0][0]).toMatchObject({
      verdict: 'rejected',
      evidence_level: 'reference_standard'
    })
    expect(verify.mock.calls[0][0]).not.toHaveProperty('independent_line')
  })

  it('rejects with no basis unless a standard disagreed', async () => {
    verdictRecord = VERDICT
    const wrapper = await mountPane()
    await wrapper.find('.verify-current button').trigger('click')
    await verdictButton(wrapper, 'Reject').trigger('click')
    await submit(wrapper).trigger('click')
    await flushPromises()
    expect(verify.mock.calls[0][0]).toMatchObject({ verdict: 'rejected', evidence_level: null })
  })

  it('offers no refutation where no confirmation is live', async () => {
    const wrapper = await mountPane()
    await verdictButton(wrapper, 'Reject').trigger('click')
    expect(dialog(wrapper).find('[data-testid="verdict-refute"]').exists()).toBe(false)
  })

  it('offers a way back to the verdict as it was while changing it', async () => {
    verdictRecord = VERDICT
    const wrapper = await mountPane()
    await wrapper.find('.verify-current button').trigger('click')

    await verdictButton(wrapper, 'Cancel').trigger('click')

    expect(wrapper.find('.verify-buttons').exists()).toBe(false)
    expect(wrapper.find('.verdict-badge').exists()).toBe(true)
  })

  it('closes when the focus moves to another compound', async () => {
    const wrapper = await mountPane()
    await verdictButton(wrapper, 'Confirm').trigger('click')

    focusedAssignment = {
      ...ROW,
      peak_assignment_id: 'pa-2',
      sample_peak_id: 'p-9',
      assigned_formula: 'C6H6'
    }
    focusedPeak.value = { ...PEAK, peak_id: 'p-9' }
    await wrapper.vm.$nextTick()

    expect(dialog(wrapper).exists()).toBe(false)
  })
})

// Adduct corroboration is written onto the M0 winner alone: an isotopologue is the
// same ion measured at another isotope, not a second sighting of the compound,
// so the backend leaves its provenance without one by construction. The badge
// still belongs on a focused isotopologue - the evidence is about the formula the
// whole family shares - it just has to say the count is the family's. The
// corroborating adducts are named only in the M0's provenance, and the
// inspector fetches detail for the focused assignment alone, so an inherited
// badge has the count and nothing else.
describe('PanePeakAssign adduct corroboration', () => {
  const M0 = {
    peak_assignment_id: 'pa-m0',
    sample_peak_id: 'p-m0',
    sample_peak_mz: 200.12345,
    sample_peak_intensity: 12345,
    assigned_formula: 'C10H12',
    tier: 'assigned',
    role: 'M0',
    fit_score: 0.9
  }
  const ISOTOPOLOGUE = {
    peak_assignment_id: 'pa-c1',
    sample_peak_id: 'p-1',
    owner_peak_assignment_id: 'pa-m0',
    sample_peak_mz: 201.12678,
    sample_peak_intensity: 1200,
    assigned_formula: 'C10H12',
    tier: 'assigned',
    role: 'iso_child',
    isotope_label: 'M+1',
    // What the backend actually sends for an isotopologue.
    corroboration_adducts: null,
    fit_score: 0.9
  }

  /** Focus the isotopologue of a family whose M0 carries `n` corroborating adducts. */
  function focusIsotopologue(n) {
    focusedAssignment = ISOTOPOLOGUE
    familyRows = [{ ...M0, corroboration_adducts: n }, ISOTOPOLOGUE]
  }

  const badge = (wrapper) => wrapper.find('.corroboration')

  it('shows the family corroboration on a focused isotopologue, marked inherited', async () => {
    focusIsotopologue(3)
    const wrapper = await mountPane()

    expect(badge(wrapper).exists()).toBe(true)
    expect(badge(wrapper).classes()).toContain('inherited')
    // The qualifier is on the badge's face, not only in the tooltip: the count is
    // the same number the M0 shows, and unqualified it would read as this peak
    // having been seen through three adducts itself.
    expect(badge(wrapper).text()).toContain('Supported by 3 channels via M0')
  })

  // The card no longer shows the calibrated probability (step 3.4d), so the
  // badge names no number the card does not show.
  it("says the evidence is the M0's, and names no probability", async () => {
    focusIsotopologue(3)
    const wrapper = await mountPane()

    expect(wrapper.vm.corroborationTooltip).toBe(
      "This isotopologue's M0 was seen through 3 ionization channels: independent evidence " +
        'for the formula.'
    )
  })

  // An imported ledger is not bound by the in-app engine's winner-only rule, so an
  // isotopologue that carries its own count keeps it - and it is not "via M0".
  it('prefers the count on the isotopologue itself over the family one', async () => {
    focusedAssignment = { ...ISOTOPOLOGUE, corroboration_adducts: 2 }
    familyRows = [{ ...M0, corroboration_adducts: 5 }, focusedAssignment]
    const wrapper = await mountPane()

    expect(badge(wrapper).text()).toContain('Supported by 2 channels')
    expect(badge(wrapper).text()).not.toContain('via M0')
    expect(badge(wrapper).classes()).not.toContain('inherited')
  })

  // The ledger resolves a parent's count as `corroboration_adducts ?? provenance
  // .corroboration.n_adducts`; the inspector's M0 lookup has to do the same, or
  // the two panes disagree about a family whose rows carry provenance inline.
  it('reads the family count off M0 provenance when the flat field is absent', async () => {
    focusedAssignment = ISOTOPOLOGUE
    familyRows = [{ ...M0, provenance: { corroboration: { n_adducts: 4 } } }, ISOTOPOLOGUE]
    const wrapper = await mountPane()

    expect(badge(wrapper).text()).toContain('Supported by 4 channels via M0')
    expect(badge(wrapper).classes()).toContain('inherited')
  })

  it('says nothing when the family M0 was not corroborated', async () => {
    focusIsotopologue(null)
    const wrapper = await mountPane()

    expect(badge(wrapper).exists()).toBe(false)
  })

  // The badge is gated on more than one adduct: a lone sighting corroborates
  // nothing, and must not become "Supported by 1 adducts" on the isotopologues.
  it('does not spread a single-adduct M0 onto its isotopologues', async () => {
    focusIsotopologue(1)
    const wrapper = await mountPane()

    expect(badge(wrapper).exists()).toBe(false)
  })

  it('names the adducts on the M0 itself, and does not mark it inherited', async () => {
    focusedAssignment = { ...M0, corroboration_adducts: 2 }
    familyRows = [focusedAssignment, ISOTOPOLOGUE]
    detailRecord = {
      provenance: { corroboration: { n_adducts: 2, adducts: ['[M+H]+', '[M+Na]+'], boost: 0.4 } }
    }
    const wrapper = await mountPane()

    expect(badge(wrapper).text()).toContain('Supported by 2 channels')
    expect(badge(wrapper).classes()).not.toContain('inherited')
    expect(wrapper.vm.corroborationTooltip).toContain(
      'Seen through 2 ionization channels ([M+H]+, [M+Na]+)'
    )
  })

  // A run recorded before the standard adduct notation names its channels in
  // the legacy spelling, and they read as the standard one.
  it('names the adducts of a run recorded in the legacy notation in the standard one', async () => {
    focusedAssignment = { ...M0, corroboration_adducts: 2 }
    detailRecord = {
      provenance: { corroboration: { n_adducts: 2, adducts: ['+H+', '-H-'], boost: 0.4 } }
    }
    const wrapper = await mountPane()

    expect(wrapper.vm.corroborationTooltip).toContain(
      'Seen through 2 ionization channels ([M+H]+, [M-H]+)'
    )
  })

  // The count is flattened onto every ledger row, so the M0's own badge is there
  // as soon as the row is, rather than popping in when the detail fetch lands.
  it('shows the M0 badge from the slim row before its detail arrives', async () => {
    focusedAssignment = { ...M0, corroboration_adducts: 2 }
    const wrapper = await mountPane()

    expect(badge(wrapper).text()).toContain('Supported by 2 channels')
    expect(badge(wrapper).classes()).not.toContain('inherited')
    // No adduct names to give yet, so the tooltip promises none.
    expect(wrapper.vm.corroborationTooltip).toContain('Seen through 2 ionization channels:')
  })

  // The ledger-measured channel count is what reaches an untargeted row: the
  // curated per-compound count is null on all of them, which is most of a
  // ledger, so without this the badge is absent from nearly every peak.
  it('shows the badge for an untargeted row, from the channels it was seen in', async () => {
    focusedAssignment = { ...M0, corroboration_adducts: null, corroboration_channels: 3 }
    const wrapper = await mountPane()

    expect(badge(wrapper).text()).toContain('Supported by 3 channels')
    expect(badge(wrapper).classes()).not.toContain('inherited')
  })

  // The channels are named as the run recorded them, and no probability is.
  it('names the channels, and no probability', async () => {
    focusedAssignment = { ...M0, corroboration_channels: 2 }
    detailRecord = { provenance: { cross_channel: { channels: ['[M+H]+', '[M+NH4]+'] } } }
    const wrapper = await mountPane()

    expect(wrapper.vm.corroborationTooltip).toBe(
      'Seen through 2 ionization channels ([M+H]+, [M+NH4]+): independent evidence for the formula.'
    )
  })

  // Where a curated row carries both, the channel count is the superset - the
  // adducts Stage A matched plus whatever the untargeted stage committed of the
  // same neutral - so it is the one to show.
  it('prefers the channel count over the curated one', async () => {
    focusedAssignment = { ...M0, corroboration_adducts: 2, corroboration_channels: 3 }
    const wrapper = await mountPane()

    expect(badge(wrapper).text()).toContain('Supported by 3 channels')
  })

  // An isotopologue carries neither count, and inherits whichever its M0 has.
  it('inherits the family channel count onto a focused isotopologue', async () => {
    focusedAssignment = ISOTOPOLOGUE
    familyRows = [{ ...M0, corroboration_channels: 3 }, ISOTOPOLOGUE]
    const wrapper = await mountPane()

    expect(badge(wrapper).text()).toContain('Supported by 3 channels via M0')
    expect(badge(wrapper).classes()).toContain('inherited')
    expect(wrapper.vm.corroborationTooltip).not.toContain('P(correct)')
  })

  // The badge is gated on more than one, and a capped `ambiguous_nitrogen` row
  // is exactly the one-channel case: the rule that capped it fires only when
  // nothing else saw the neutral.
  it('says nothing for a row seen in one channel only', async () => {
    focusedAssignment = { ...M0, corroboration_channels: 1 }
    const wrapper = await mountPane()

    expect(badge(wrapper).exists()).toBe(false)
  })

  it('leaves a peak with no family and no corroboration alone', async () => {
    focusedAssignment = assignment({ formula: 'C10H12', tier: 'assigned' })
    const wrapper = await mountPane()

    expect(badge(wrapper).exists()).toBe(false)
  })
})

// The badge names channels, and the reader then had to find each one's peak in
// the ledger (step 3.4h). It opens the other readings of the neutral instead,
// read off the ledger's rows by neutral formula, each a link to its peak.
describe("PanePeakAssign the other channels' peaks", () => {
  const PROTONATED = {
    peak_assignment_id: 'pa-h',
    sample_peak_id: 'p-h',
    sample_peak_mz: 137.1325,
    sample_peak_intensity: 5000,
    assigned_formula: 'C10H16',
    ionization_mechanism_id: 'mech-h',
    tier: 'assigned',
    role: 'M0',
    fit_score: 0.9,
    corroboration_channels: 3
  }
  // The same neutral through ammonium, written in another element order: the
  // grouping is by neutral, not by the string.
  const AMMONIATED = {
    ...PROTONATED,
    peak_assignment_id: 'pa-nh4',
    sample_peak_id: 'p-nh4',
    sample_peak_mz: 154.159,
    assigned_formula: 'H16C10',
    ionization_mechanism_id: 'mech-nh4',
    tier: 'candidate',
    fit_score: 0.95
  }
  const SODIATED = {
    ...PROTONATED,
    peak_assignment_id: 'pa-na',
    sample_peak_id: 'p-na',
    sample_peak_mz: 159.1144,
    ionization_mechanism_id: 'mech-na',
    tier: 'assigned',
    fit_score: 0.6
  }
  // Rows that read no other channel's peak: an isotope line of the focused
  // family, another neutral, and a source ion that happens to share the formula.
  const OWN_LINE = {
    ...PROTONATED,
    peak_assignment_id: 'pa-h-c0',
    sample_peak_id: 'p-h-c0',
    role: 'iso_child',
    owner_peak_assignment_id: 'pa-h',
    isotope_label: 'M+1'
  }
  const OTHER_NEUTRAL = { ...SODIATED, peak_assignment_id: 'pa-x', assigned_formula: 'C10H18' }
  const SOURCE_ION = { ...SODIATED, peak_assignment_id: 'pa-r', role: 'reagent' }
  const peakFor = (row) => ({ peak_id: row.sample_peak_id, mz: row.sample_peak_mz })

  beforeEach(() => {
    mechanisms = [
      { ionization_mechanism_id: 'mech-h', ionization_mechanism: '[M+H]+' },
      { ionization_mechanism_id: 'mech-nh4', ionization_mechanism: '[M+NH4]+' },
      { ionization_mechanism_id: 'mech-na', ionization_mechanism: '[M+Na]+' }
    ]
    ledgerRows = [PROTONATED, OWN_LINE, SODIATED, OTHER_NEUTRAL, SOURCE_ION, AMMONIATED]
    peakList = [PROTONATED, AMMONIATED, SODIATED].map(peakFor)
    focusedAssignment = PROTONATED
    focusedPeak.value = peakFor(PROTONATED)
  })

  const links = (wrapper) => wrapper.findAll('[data-testid="other-reading"]')

  async function openBadge() {
    const wrapper = await mountPane({ recordTooltips: true })
    await wrapper.find('button.corroboration').trigger('click')
    return wrapper
  }

  it('opens the other channels, strongest first, each with its peak', async () => {
    const wrapper = await openBadge()
    const [first, second] = links(wrapper)

    expect(links(wrapper)).toHaveLength(2)
    // Tier first, then fit: the assigned sodium reading before the candidate
    // ammonium one, though the ammonium one fits better.
    expect(first.text()).toContain('[M+Na]+')
    expect(first.text()).toContain(`m/z ${num.mz.format(SODIATED.sample_peak_mz)}`)
    expect(second.text()).toContain('[M+NH4]+')
    expect(first.element.parentElement.dataset.tooltip).toBe(
      'Focus this peak: C10H16 through [M+Na]+'
    )
    expect(wrapper.find('button.corroboration').attributes('data-tooltip')).toContain(
      'Click to list the peaks of the other channels.'
    )
  })

  it('orders the readings of one tier by their fit', async () => {
    ledgerRows = [PROTONATED, { ...SODIATED, tier: 'candidate' }, AMMONIATED]
    const wrapper = await openBadge()

    expect(links(wrapper).map((link) => link.find('.reading-channel').text())).toEqual([
      '[M+NH4]+',
      '[M+Na]+'
    ])
  })

  it('focuses the peak a link names', async () => {
    const wrapper = await openBadge()
    await links(wrapper)[1].trigger('click')

    expect(peakFocus).toHaveBeenCalledWith(peakFor(AMMONIATED))
    // The popover closes on the way, as the card moves to the other peak.
    expect(wrapper.find('.popover').exists()).toBe(false)
  })

  it("reads the M0's neutral on a focused isotope line, and leaves the M0 out", async () => {
    ledger.set(PROTONATED.peak_assignment_id, PROTONATED)
    focusedAssignment = { ...OWN_LINE, corroboration_channels: null }
    familyRows = [PROTONATED, focusedAssignment]
    const wrapper = await openBadge()

    expect(links(wrapper).map((link) => link.find('.reading-channel').text())).toEqual([
      '[M+Na]+',
      '[M+NH4]+'
    ])
    // The inherited badge opens them too, and says so.
    const badge = wrapper.find('button.corroboration')
    expect(badge.text()).toContain('via M0')
    expect(badge.attributes('data-tooltip')).toContain(
      'Click to list the peaks of the other channels.'
    )
  })

  // An isotope line standing with no owner (mascope#3661) is a line of its
  // formula through the channel it names, not another channel's reading.
  it('leaves out an isotope line that names no owner', async () => {
    const STANDING = { ...OWN_LINE, peak_assignment_id: 'pa-hand', owner_peak_assignment_id: null }
    ledgerRows = [PROTONATED, STANDING, SODIATED]
    const wrapper = await openBadge()

    expect(links(wrapper).map((link) => link.find('.reading-channel').text())).toEqual(['[M+Na]+'])
  })

  // #2025: a run from before the sample's peaks were found again names peaks the
  // sample no longer has, and a link to one would do nothing at all.
  it('lists a reading whose peak is gone, but not as a link', async () => {
    peakList = [PROTONATED, AMMONIATED].map(peakFor)
    const wrapper = await openBadge()
    const gone = links(wrapper)[0]

    expect(gone.attributes('disabled')).toBeDefined()
    // On the item: the disabled button itself gets no hover or focus.
    expect(gone.attributes('data-tooltip')).toBeUndefined()
    expect(gone.element.parentElement.dataset.tooltip).toContain('no longer in the sample')
    await gone.trigger('click')
    expect(peakFocus).not.toHaveBeenCalled()
  })

  // The count can come from a record whose rows are not in this ledger (a
  // ledger the batch serves, a run stored before the rows were): then the badge
  // only says so, as it did.
  it('stays a plain badge where the ledger holds no other reading', async () => {
    ledgerRows = [PROTONATED, OTHER_NEUTRAL]
    const wrapper = await mountPane({ recordTooltips: true })

    expect(wrapper.find('button.corroboration').exists()).toBe(false)
    expect(wrapper.find('.corroboration').text()).toContain('Supported by 3 channels')
    expect(wrapper.find('.corroboration').attributes('data-tooltip')).not.toContain('Click')
  })
})

// Every row a run commits carries what the tiering pass decided about it. The
// card names each rule and shows the server's sentence as written; what it adds
// is the mark on a reason that holds the tier down, and, on an isotopologue -
// which carries only "inherits from its M0" itself - the M0's own reasons.
describe('PanePeakAssign tier reasons', () => {
  const RADICAL = {
    rule: 'odd_electron',
    detail: 'C10H11 is an odd-electron neutral - a radical rather than a molecule',
    caps: true
  }
  const RIVALS = {
    rule: 'candidate_density',
    detail: '3 formulas this peak could not separate',
    caps: true
  }
  const SECOND_CHANNEL = {
    rule: 'corroborated',
    detail: 'the same neutral is committed through 2 of the run channels',
    caps: false
  }
  const NO_RIVAL = {
    rule: 'no_close_rival',
    detail: 'the evidence separates this formula from every other candidate',
    caps: false
  }
  const follows = (caps) => ({
    rule: 'inherited_from_owner',
    detail: 'an isotopologue of a reading judged on its own monoisotopic row',
    caps
  })

  const M0 = {
    peak_assignment_id: 'pa-1',
    sample_item_id: 'si-1',
    sample_peak_id: 'p-1',
    sample_peak_mz: 200.12345,
    sample_peak_intensity: 12345,
    assigned_formula: 'C10H11',
    tier: 'candidate',
    role: 'M0',
    fit_score: 0.9
  }

  const reasons = (wrapper) => wrapper.findAll('.tier-reasons .reason')
  const rules = (wrapper) => reasons(wrapper).map((row) => row.find('.reason-rule').text())
  const loadedIds = () => loadDetail.mock.calls.map(([row]) => row?.peak_assignment_id)

  it('names each reason and shows the sentence the server wrote', async () => {
    focusedAssignment = M0
    detailRecord = { provenance: { tier_reasons: [RADICAL, RIVALS] } }
    const wrapper = await mountPane()

    expect(rules(wrapper)).toEqual(['radical neutral', 'rivals left standing'])
    expect(reasons(wrapper)[0].find('.reason-detail').text()).toBe(RADICAL.detail)
    expect(reasons(wrapper)[1].find('.reason-detail').text()).toBe(RIVALS.detail)
  })

  it('marks the reasons that hold the tier down, and only those', async () => {
    focusedAssignment = M0
    detailRecord = { provenance: { tier_reasons: [RADICAL, NO_RIVAL] } }
    const wrapper = await mountPane()

    expect(reasons(wrapper)[0].classes()).toContain('caps')
    expect(reasons(wrapper)[1].classes()).not.toContain('caps')
  })

  it('lists what an assigned row kept its tier on, none of it capping', async () => {
    focusedAssignment = { ...M0, assigned_formula: 'C10H12', tier: 'assigned' }
    detailRecord = { provenance: { tier_reasons: [SECOND_CHANNEL, NO_RIVAL] } }
    const wrapper = await mountPane({ recordTooltips: true })

    expect(rules(wrapper)).toEqual(['second channel', 'no close rival'])
    for (const row of reasons(wrapper)) {
      expect(row.classes()).not.toContain('caps')
      expect(row.attributes('data-tooltip')).toBe(
        'Does not lower the tier: this row keeps the tier its evidence earned'
      )
    }
  })

  // `caps` is what a rule would take, so what it did is read off the tier the
  // row actually holds.
  it('says a capping reason holds a candidate row there', async () => {
    focusedAssignment = M0
    detailRecord = { provenance: { tier_reasons: [RADICAL] } }
    const wrapper = await mountPane({ recordTooltips: true })

    expect(reasons(wrapper)[0].attributes('data-tooltip')).toBe(
      'Keeps this row at candidate - it cannot be assigned while this applies'
    )
  })

  it('says a capping reason took nothing from a row its evidence put lower', async () => {
    focusedAssignment = { ...M0, tier: 'below_assignability' }
    detailRecord = { provenance: { tier_reasons: [RADICAL] } }
    const wrapper = await mountPane({ recordTooltips: true })

    expect(reasons(wrapper)[0].attributes('data-tooltip')).toBe(
      'Would keep this row at candidate, but its evidence already puts it lower'
    )
  })

  // A run from before the pass, an imported run, a row a person assigned: no
  // rule judged them, and a heading over an empty list would say one had.
  it('shows nothing on a row no tiering pass judged', async () => {
    focusedAssignment = M0
    detailRecord = { provenance: { plausibility: 0.8 } }
    const wrapper = await mountPane()

    expect(wrapper.find('.tier-reasons').exists()).toBe(false)
  })

  it('shows nothing before the detail arrives', async () => {
    focusedAssignment = M0
    const wrapper = await mountPane()

    expect(wrapper.find('.tier-reasons').exists()).toBe(false)
  })

  // A derived row serves its anchor's consensus record as provenance, and its
  // tier is a vote across the batch that no rule judged. Whatever that record
  // carries is not a reason for THIS row's tier.
  it('shows nothing on a row served from the batch ledger', async () => {
    runRecord = { engine: 'batch' }
    focusedAssignment = { ...M0, batch_peak_id: 'bp-1' }
    detailRecord = { provenance: { tier_reasons: [RADICAL] } }
    const wrapper = await mountPane()

    expect(wrapper.find('.tier-reasons').exists()).toBe(false)
  })

  it('keeps a rule this build does not know, by its key', async () => {
    focusedAssignment = M0
    detailRecord = {
      provenance: {
        tier_reasons: [{ rule: 'flat_background', detail: 'a flat trace', caps: true }]
      }
    }
    const wrapper = await mountPane()

    expect(rules(wrapper)).toEqual(['flat background'])
    expect(reasons(wrapper)[0].classes()).toContain('caps')
  })

  it("shows an isotopologue's M0 reasons beneath its own, marked as the M0's", async () => {
    focusedAssignment = isotopologue(M0)
    familyRows = [M0, focusedAssignment]
    detailRecord = { provenance: { tier_reasons: [follows(true)] } }
    otherDetails.set(M0.peak_assignment_id, { provenance: { tier_reasons: [RADICAL, RIVALS] } })
    const wrapper = await mountPane({ recordTooltips: true })
    const rows = reasons(wrapper)

    expect(rows).toHaveLength(3)
    expect(rows[0].find('.reason-rule').text()).toBe('inherits from its M0')
    expect(rows[0].classes()).toContain('caps')
    expect(rows[0].classes()).not.toContain('inherited')
    for (const row of rows.slice(1)) {
      expect(row.classes()).toContain('inherited')
      expect(row.find('.reason-rule').text()).toContain('via M0')
      expect(row.attributes('data-tooltip')).toBe(
        'Keeps the M0 at candidate - it cannot be assigned while this applies. ' +
          'Recorded on the M0, which this isotopologue inherits from.'
      )
    }
    expect(rows[1].find('.reason-detail').text()).toBe(RADICAL.detail)
  })

  // Its rules stand once, in the list: the chip's hover, which has no list,
  // keeps them (MAS-1325).
  it("says an isotopologue's M0 holds it, and names the M0's rules in the list alone", async () => {
    focusedAssignment = isotopologue(M0)
    familyRows = [M0, focusedAssignment]
    detailRecord = { provenance: { tier_reasons: [follows(true)] } }
    otherDetails.set(M0.peak_assignment_id, { provenance: { tier_reasons: [RADICAL, NO_RIVAL] } })
    const wrapper = await mountPane()

    expect(wrapper.find('[data-testid="why-hold"]').text()).toBe('Held at candidate with its M0')
    expect(rules(wrapper)).toContain('radical neutral via M0')
    expect(wrapper.find('[data-testid="chips"] .tier-tag').attributes('data-cap')).toBe(
      'Held at candidate with its M0: radical neutral'
    )
    expect(wrapper.find('[data-testid="chips"] .tier-tag').attributes('data-cap-label')).toBe(
      'Held down by: radical neutral, via its M0'
    )
  })

  it("names the isotope an M0's absent-line reason found missing in the list", async () => {
    focusedAssignment = isotopologue(M0)
    familyRows = [M0, focusedAssignment]
    detailRecord = { provenance: { tier_reasons: [follows(true)] } }
    otherDetails.set(M0.peak_assignment_id, {
      provenance: {
        tier_reasons: [
          {
            rule: 'absent_line',
            line: '81Br',
            detail: 'its 81Br line, predicted at 97.3% of its own line, is not in the spectrum',
            caps: true
          }
        ]
      }
    })
    const wrapper = await mountPane()

    expect(reasons(wrapper)[1].find('.reason-rule').text()).toBe('expected isotope absent via M0')
    expect(reasons(wrapper)[1].find('[data-testid="reason-figure"]').text()).toBe('[81Br] at 97.3%')
  })

  // An M0 its band and a rule hold: the chip's hover names the band with the
  // M0's evidence, not the isotopologue's own,
  // read off its ledger row or its detail.
  it.each([
    ['its ledger row', { evidence: 0.749 }, {}],
    ['its detail', {}, { evidence: 0.749 }]
  ])(
    "names its M0's band on an isotopologue's tier chip, the M0's evidence read off %s",
    async (_, onRow, onDetail) => {
      const owner = { ...M0, ...onRow }
      focusedAssignment = isotopologue(owner)
      familyRows = [owner, focusedAssignment]
      detailRecord = { provenance: { evidence: 0.2, tier_reasons: [follows(true)] } }
      otherDetails.set(M0.peak_assignment_id, {
        provenance: {
          ...onDetail,
          tier_reasons: [
            {
              rule: 'evidence_band',
              detail: 'evidence 74.9% is under the assigned band of 75.0%',
              caps: false
            },
            RADICAL
          ]
        }
      })
      const wrapper = await mountPane()

      expect(wrapper.find('[data-testid="why-hold"]').text()).toBe('Held at candidate with its M0')
      expect(wrapper.find('[data-testid="chips"] .tier-tag').attributes('data-cap')).toBe(
        'Held at candidate with its M0: evidence 74.9% is under the assigned band of 75.0%; ' +
          'also radical neutral'
      )
    }
  )

  // The run marks the inherited reason as capping only where a rule capped
  // the M0, so an M0 its band alone holds leaves the chip unmarked.
  it('says an M0 its band alone holds keeps its isotopologue, with no cap mark', async () => {
    const band = { rule: 'evidence_band', detail: 'evidence 74.9%', caps: false }
    focusedAssignment = isotopologue(M0)
    familyRows = [M0, focusedAssignment]
    detailRecord = { provenance: { tier_reasons: [follows(false)] } }
    otherDetails.set(M0.peak_assignment_id, { provenance: { tier_reasons: [band, NO_RIVAL] } })
    const wrapper = await mountPane()

    expect(wrapper.find('[data-testid="why-hold"]').text()).toBe('Held at candidate with its M0')
    expect(rules(wrapper)).toContain('evidence band via M0')
    expect(
      wrapper.find('[data-testid="chips"] .tier-tag').attributes('data-cap-label')
    ).toBeUndefined()
  })

  it('leads with nothing on a row served from the batch ledger', async () => {
    runRecord = { engine: 'batch' }
    focusedAssignment = { ...M0, batch_peak_id: 'bp-1' }
    detailRecord = { provenance: { tier_reasons: [RADICAL] } }
    const wrapper = await mountPane()

    expect(wrapper.find('[data-testid="why-hold"]').exists()).toBe(false)
  })

  // The band caps nothing, yet it is why the M0 stands where it does, so it is
  // marked on the isotopologue's card as on the M0's own.
  it("marks the M0's evidence band as holding it down", async () => {
    const band = {
      rule: 'evidence_band',
      detail: 'evidence 30% (fit 30% x plausibility 100%) is under the candidate band of 45%',
      caps: false,
      band: 'below_assignability'
    }
    const m0 = { ...M0, tier: 'below_assignability' }
    focusedAssignment = isotopologue(m0)
    familyRows = [m0, focusedAssignment]
    detailRecord = { provenance: { tier_reasons: [follows(true)] } }
    otherDetails.set(m0.peak_assignment_id, { provenance: { tier_reasons: [band, NO_RIVAL] } })
    const wrapper = await mountPane()
    const inherited = reasons(wrapper).filter((row) => row.classes().includes('inherited'))

    expect(inherited.map((row) => row.find('.reason-rule').text())).toEqual([
      'evidence band via M0',
      'no close rival via M0'
    ])
    expect(inherited.map((row) => row.classes().includes('caps'))).toEqual([true, false])
  })

  it("fetches the M0's detail for an isotopologue that follows it", async () => {
    focusedAssignment = isotopologue(M0)
    familyRows = [M0, focusedAssignment]
    detailRecord = { provenance: { tier_reasons: [follows(false)] } }
    await mountPane()

    expect(loadedIds()).toContain(M0.peak_assignment_id)
  })

  it('shows its own line alone until the M0 detail lands', async () => {
    focusedAssignment = isotopologue(M0)
    familyRows = [M0, focusedAssignment]
    detailRecord = { provenance: { tier_reasons: [follows(true)] } }
    const wrapper = await mountPane()

    expect(rules(wrapper)).toEqual(['inherits from its M0'])
  })

  // The run recorded no owner for it, so there is no M0 whose answer it carries,
  // and nothing to fetch.
  it('fetches nothing more for an isotopologue with no owner recorded', async () => {
    focusedAssignment = {
      ...M0,
      peak_assignment_id: 'pa-orphan',
      role: 'iso_child',
      owner_peak_assignment_id: null,
      isotope_label: 'M+1'
    }
    detailRecord = {
      provenance: {
        tier_reasons: [
          { rule: 'not_measured', detail: 'an isotopologue with no owner recorded', caps: false }
        ]
      }
    }
    const wrapper = await mountPane()

    expect(rules(wrapper)).toEqual(['not measured'])
    expect(new Set(loadedIds())).toEqual(new Set(['pa-orphan']))
  })

  // The M0's detail is fetched all the same, for its record of the isotopes
  // asked for; its reasons stay its own.
  it("shows none of the M0's reasons on an isotopologue that recorded none", async () => {
    focusedAssignment = isotopologue(M0)
    familyRows = [M0, focusedAssignment]
    detailRecord = { provenance: {} }
    otherDetails.set(M0.peak_assignment_id, { provenance: { tier_reasons: [RADICAL] } })
    const wrapper = await mountPane()

    expect(wrapper.find('.tier-reasons').exists()).toBe(false)
  })

  // Step 3.4f: a peak the instrument did not separate from a neighbouring one
  // names that neighbour beside the reason, as a link that focuses it.
  describe('the neighbour an unresolved peak names', () => {
    const NEIGHBOUR = { peak_id: 'p-nb', mz: 200.1342 }
    const UNRESOLVED = {
      rule: 'unresolved_peak',
      detail: 'its peak sits 0.60 widths from a peak at m/z 200.1342',
      caps: true,
      neighbour_peak_id: 'p-nb',
      neighbour_mz: 200.1342
    }
    const neighbourLink = (wrapper) => wrapper.find('[data-testid="reason-neighbour"]')

    beforeEach(() => {
      peakList = [{ peak_id: M0.sample_peak_id, mz: M0.sample_peak_mz }, NEIGHBOUR]
    })

    it('names the neighbour beside the reason, and focuses it on a click', async () => {
      focusedAssignment = M0
      detailRecord = { provenance: { tier_reasons: [UNRESOLVED] } }
      const wrapper = await mountPane()
      const link = neighbourLink(wrapper)

      expect(rules(wrapper)).toEqual(['peak not separated'])
      expect(link.element.tagName).toBe('BUTTON')
      expect(link.text()).toBe(`neighbour at m/z ${num.mz.format(NEIGHBOUR.mz)}`)
      await link.trigger('click')
      expect(peakFocus).toHaveBeenCalledWith(NEIGHBOUR)
    })

    it("names it on an isotopologue's card too, under the M0's reasons", async () => {
      focusedAssignment = isotopologue(M0)
      familyRows = [M0, focusedAssignment]
      detailRecord = { provenance: { tier_reasons: [follows(true)] } }
      otherDetails.set(M0.peak_assignment_id, { provenance: { tier_reasons: [UNRESOLVED] } })
      const wrapper = await mountPane()
      const inherited = reasons(wrapper).filter((row) => row.classes().includes('inherited'))

      expect(inherited).toHaveLength(1)
      await inherited[0].find('[data-testid="reason-neighbour"]').trigger('click')
      expect(peakFocus).toHaveBeenCalledWith(NEIGHBOUR)
    })

    it('names a neighbour the sample no longer has, but not as a link', async () => {
      peakList = [{ peak_id: M0.sample_peak_id, mz: M0.sample_peak_mz }]
      focusedAssignment = M0
      detailRecord = { provenance: { tier_reasons: [UNRESOLVED] } }
      const wrapper = await mountPane()
      const named = neighbourLink(wrapper)

      expect(named.element.tagName).toBe('SPAN')
      expect(named.text()).toContain('no longer in the sample')
      await named.trigger('click')
      expect(peakFocus).not.toHaveBeenCalled()
    })

    it('names nothing beside a reason that names no neighbour', async () => {
      focusedAssignment = M0
      detailRecord = { provenance: { tier_reasons: [RADICAL] } }
      const wrapper = await mountPane()

      expect(neighbourLink(wrapper).exists()).toBe(false)
    })
  })
})

// What a reader may state of the row, beside its tier: the level, the line
// naming what earned it, what would lift it, and the rivals it was read
// against. The level and its lines ride on the slim ledger row; the rivals
// are in the detail's provenance alone.
describe('PanePeakAssign identification level', () => {
  const M0 = {
    peak_assignment_id: 'pa-1',
    sample_item_id: 'si-1',
    sample_peak_id: 'p-1',
    sample_peak_mz: 200.12345,
    sample_peak_intensity: 12345,
    assigned_formula: 'C10H12O2',
    tier: 'assigned',
    role: 'M0',
    fit_score: 0.9,
    level: '4a',
    level_evidence: 'two rivals out: one by mass, one by isotopes; the split is pinned',
    level_lift: 'a library spectrum match'
  }
  const BY_MASS = {
    formula: 'C9H8O3',
    ion_formula: 'C9H7O3-',
    record: 'alternatives',
    fit: 0.42,
    test: 'mass',
    detail: "its fit at the run's width is 0.42 against the reading's 0.91"
  }
  const BY_ISOTOPES = {
    formula: 'C8H6O4',
    ion_formula: 'C8H5O4-',
    record: 'alternatives',
    test: 'isotopes',
    detail: "the reading's [13C] line is committed and tracks it"
  }
  const OPEN = {
    formula: 'C11H16O',
    ion_formula: 'C11H15O-',
    record: 'grid_rivals',
    fit: 0.88,
    test: 'open',
    detail: "its fit at the run's width, 0.88, is within the tie margin",
    held_by: ['plausibility']
  }
  const levelRecord = (extra = {}) => ({
    level: '4a',
    evidence: M0.level_evidence,
    lift: M0.level_lift,
    level_mapping_version: 1,
    facts: [],
    rivals: [BY_MASS, BY_ISOTOPES],
    ...extra
  })

  const section = (wrapper) => wrapper.find('[data-testid="identification-level"]')
  const rivals = (wrapper) => wrapper.findAll('[data-testid="level-rival"]')

  it('shows the chip, what earned the level and what would lift it, before the detail lands', async () => {
    focusedAssignment = M0
    const wrapper = await mountPane()

    expect(section(wrapper).find('.level-tag').attributes('data-level')).toBe('4a')
    expect(section(wrapper).text()).toContain('neutral formula')
    const evidence = wrapper.find('[data-testid="level-evidence"]')
    expect(evidence.find('.level-key').text()).toBe('why')
    expect(evidence.find('.level-value').text()).toBe(M0.level_evidence)
    const lift = wrapper.find('[data-testid="level-lift"]')
    expect(lift.find('.level-key').text()).toBe('would lift it')
    expect(lift.find('.level-value').text()).toBe(M0.level_lift)
    // The rivals are the detail's; none are drawn from the slim row.
    expect(rivals(wrapper)).toHaveLength(0)
    expect(section(wrapper).find('.rivals-label').exists()).toBe(false)
  })

  it("shows the batch's level beside the row's own where the batch moves it", async () => {
    focusedAssignment = { ...M0, level: '5a', level_evidence: 'one rival open' }
    detailRecord = {
      provenance: { identification_level: levelRecord({ level: '5a' }) },
      batch_level: {
        level: '4a',
        evidence: "two rivals out: one by the batch's isotope checks",
        lift: 'MS/MS',
        stated: '5a',
        borrowed: true,
        batch_level: '4a'
      }
    }
    const wrapper = await mountPane()

    expect(section(wrapper).find('.level-head .level-tag').attributes('data-level')).toBe('5a')
    const batch = wrapper.find('[data-testid="level-batch"]')
    expect(batch.find('.level-tag').attributes('data-level')).toBe('4a')
    expect(batch.text()).toContain("the batch's")
    expect(batch.find('[data-testid="level-batch-evidence"]').text()).toContain(
      "two rivals out: one by the batch's isotope checks"
    )
    expect(batch.find('.level-tag').attributes('data-tooltip')).toContain("the row's run stated 5a")
  })

  it('shows no batch level where the batch moves nothing', async () => {
    focusedAssignment = M0
    detailRecord = { provenance: { identification_level: levelRecord() }, batch_level: null }
    const wrapper = await mountPane()

    expect(wrapper.find('[data-testid="level-batch"]').exists()).toBe(false)
  })

  it('names each rival and the test that put it out, with the sentence the server wrote', async () => {
    focusedAssignment = M0
    detailRecord = { provenance: { identification_level: levelRecord() } }
    const wrapper = await mountPane()

    expect(rivals(wrapper).map((row) => row.find('.rival-formula').text())).toEqual([
      'C9H8O3',
      'C8H6O4'
    ])
    expect(rivals(wrapper).map((row) => row.find('.rival-test').text())).toEqual([
      'out by mass',
      'out by isotopes'
    ])
    expect(rivals(wrapper)[0].find('.rival-detail').text()).toBe(BY_MASS.detail)
    for (const row of rivals(wrapper)) expect(row.classes()).not.toContain('open')
    expect(section(wrapper).find('.rivals-label').text()).toBe('rivals')
  })

  it('sets an open rival apart, and says what held it back without excluding it', async () => {
    focusedAssignment = { ...M0, level: '5a', level_evidence: 'one rival open' }
    detailRecord = {
      provenance: {
        identification_level: levelRecord({
          level: '5a',
          rivals: [OPEN, { ...BY_MASS, formula: 'C10H14O', test: 'second_channel' }]
        })
      }
    }
    const wrapper = await mountPane({ recordTooltips: true })

    const [open, out] = rivals(wrapper)
    expect(open.classes()).toContain('open')
    expect(open.find('.rival-test').text()).toBe('open')
    expect(open.find('.rival-held').text()).toBe('held back by its plausibility, not excluded')
    expect(open.attributes('data-tooltip')).toContain('no test of the run excluded this rival')
    expect(open.attributes('data-tooltip')).toContain('C11H15O-')
    expect(out.classes()).not.toContain('open')
    expect(out.find('.rival-test').text()).toBe('out by a second channel')
    expect(out.find('.rival-held').exists()).toBe(false)
  })

  it('counts the rivals the row knows of but does not list', async () => {
    focusedAssignment = M0
    detailRecord = { provenance: { identification_level: levelRecord({ rivals_unlisted: 3 }) } }
    const wrapper = await mountPane()

    expect(wrapper.find('[data-testid="rivals-unlisted"]').text()).toBe('3 more rivals not listed')
  })

  it('says nothing of unlisted rivals where there are none', async () => {
    focusedAssignment = M0
    detailRecord = { provenance: { identification_level: levelRecord() } }
    const wrapper = await mountPane()

    expect(wrapper.find('[data-testid="rivals-unlisted"]').exists()).toBe(false)
  })

  it("says an isotopologue's level is its M0's, and lists no rivals of its own", async () => {
    focusedAssignment = isotopologue(M0)
    detailRecord = {
      provenance: {
        identification_level: {
          level: '4a',
          evidence: M0.level_evidence,
          lift: M0.level_lift,
          inherited_from: 'pa-1',
          level_mapping_version: 1
        }
      }
    }
    const wrapper = await mountPane()

    expect(section(wrapper).find('.level-tag').attributes('data-level')).toBe('4a')
    expect(wrapper.find('[data-testid="level-inherited"]').text()).toBe(
      'An isotopologue: this is the level of its M0'
    )
    expect(rivals(wrapper)).toHaveLength(0)
    expect(wrapper.findAll('.level-tag').map((tag) => tag.attributes('data-role'))).toEqual([
      'iso_child',
      'iso_child'
    ])
  })

  // An isotope line that names no M0 (mascope#3661) stands on its own: its
  // tier and level are its own, and no chip or line says they are an M0's.
  it("reads an isotopologue that names no M0 as its own, not its M0's", async () => {
    focusedAssignment = { ...isotopologue(M0), owner_peak_assignment_id: null }
    detailRecord = { provenance: { identification_level: levelRecord() } }
    const wrapper = await mountPane()

    expect(wrapper.find('[data-testid="level-inherited"]').exists()).toBe(false)
    expect(wrapper.findAll('.level-tag').map((tag) => tag.attributes('data-role'))).toEqual([
      undefined,
      undefined
    ])
    expect(wrapper.findAll('.tier-tag').map((tag) => tag.attributes('data-role'))).toEqual([
      undefined
    ])
    expect(section(wrapper).find('.level-tag').attributes('data-tooltip')).not.toMatch(/its M0/)
  })

  // A run from before MAS-1336 stored a lift no reader could act on: the card
  // shows it in the engine's words now.
  it("rewords an older run's lift that named no step a reader can take", async () => {
    focusedAssignment = {
      ...M0,
      level: '5a',
      level_evidence: 'rivals not measured',
      level_lift: 'measure the shortlist'
    }
    const wrapper = await mountPane()

    expect(wrapper.find('[data-testid="level-lift"] .level-value').text()).toBe(
      'its rivals measured: this run did not measure them'
    )
  })

  it('leaves an M0 unmarked as inherited', async () => {
    focusedAssignment = M0
    const wrapper = await mountPane()

    expect(wrapper.find('[data-testid="level-inherited"]').exists()).toBe(false)
  })

  it('reads the level off the detail where the slim row does not carry it', async () => {
    const { level, level_evidence, level_lift, ...slim } = M0
    focusedAssignment = slim
    detailRecord = { provenance: { identification_level: levelRecord() } }
    const wrapper = await mountPane()

    expect(section(wrapper).find('.level-tag').attributes('data-level')).toBe(level)
    expect(wrapper.find('[data-testid="level-evidence"]').text()).toContain(level_evidence)
    expect(wrapper.find('[data-testid="level-lift"]').text()).toContain(level_lift)
  })

  // A reagent's ion, an imported row, a run from before the level: none was
  // read, and a heading over nothing would say one had been.
  it('shows nothing on a row with no level', async () => {
    focusedAssignment = { ...M0, level: null, level_evidence: null, level_lift: null }
    detailRecord = { provenance: { tier_reasons: [] } }
    const wrapper = await mountPane()

    expect(section(wrapper).exists()).toBe(false)
  })

  // The level a reader is shown is the live claim's where a verdict states
  // one, else the engine's (docs/dev/identification_claims.md, section 6.1).
  describe("a live claim's level", () => {
    const CLAIM = {
      peak_assignment_id: 'pa-1',
      verdict: 'confirmed',
      evidence_level: 'msms',
      level: 2,
      level_letter: 'b',
      claimed_inchikey: 'XLYOFNOQVPJJNP-UHFFFAOYSA-N',
      context: { claim: { evidence: 'two fragments fit one structure', lift: 'a standard' } }
    }
    const chips = (wrapper) => wrapper.findAll('.level-tag')
    const sourceText = (wrapper) => wrapper.find('[data-testid="level-source"]').text()
    afterEach(() => {
      anchorVerdictRecord = null
    })

    it("shows the claim's level, its lines and its source, in the chip and the section", async () => {
      focusedAssignment = M0
      verdictRecord = CLAIM
      // Unlisted engine rivals too: under a claim the card says nothing of them either.
      detailRecord = { provenance: { identification_level: levelRecord({ rivals_unlisted: 3 }) } }
      const wrapper = await mountPane()

      // The chip beside the tier and the section's own read the same.
      expect(chips(wrapper).map((chip) => chip.attributes('data-level'))).toEqual(['2b', '2b'])
      for (const chip of chips(wrapper)) {
        const tooltip = chip.attributes('data-tooltip').split('\n')
        expect(tooltip).toContain(
          'Source: claim - the live verdict states this level; the engine read 4a'
        )
        expect(tooltip).toContain('Why: two fragments fit one structure')
      }
      expect(section(wrapper).text()).toContain('diagnostic evidence')
      expect(sourceText(wrapper)).toContain('claim; the engine gave 4a')
      expect(wrapper.find('[data-testid="level-evidence"]').text()).toContain(
        'two fragments fit one structure'
      )
      expect(wrapper.find('[data-testid="level-lift"]').text()).toContain('a standard')
      // The engine's rivals are what its level was read against, not the claim's.
      expect(rivals(wrapper)).toHaveLength(0)
      expect(wrapper.find('[data-testid="rivals-unlisted"]').exists()).toBe(false)
    })

    it("shows no batch level beside a claim's, which states the level in place of both", async () => {
      focusedAssignment = M0
      verdictRecord = CLAIM
      detailRecord = {
        provenance: { identification_level: levelRecord() },
        batch_level: { level: '4a', stated: '5a', borrowed: true, evidence: 'the lock' }
      }
      const wrapper = await mountPane()

      expect(wrapper.find('[data-testid="level-batch"]').exists()).toBe(false)
    })

    it("shows the engine's level where no verdict states one, and says so", async () => {
      focusedAssignment = M0
      verdictRecord = { ...CLAIM, verdict: 'unsure', level: null, level_letter: null }
      detailRecord = { provenance: { identification_level: levelRecord() } }
      const wrapper = await mountPane()

      expect(section(wrapper).find('.level-tag').attributes('data-level')).toBe('4a')
      expect(section(wrapper).find('.level-tag').attributes('data-tooltip')).toContain(
        'Source: engine - no live verdict states a level'
      )
      expect(sourceText(wrapper)).toContain('engine')
      expect(rivals(wrapper)).toHaveLength(2)
    })

    it('reads a batch-level claim reaching the peak inside its window', async () => {
      focusedAssignment = M0
      anchorVerdictRecord = { ...CLAIM, level: 1, level_letter: null }
      const wrapper = await mountPane()

      expect(section(wrapper).find('.level-tag').attributes('data-level')).toBe('1')
    })

    it("reads the engine's level where a batch claim's window leaves the sample out", async () => {
      focusedAssignment = M0
      anchorVerdictRecord = {
        ...CLAIM,
        level: null,
        level_letter: null,
        claimed_inchikey: null,
        outside_window: true
      }
      const wrapper = await mountPane()

      expect(section(wrapper).find('.level-tag').attributes('data-level')).toBe('4a')
      expect(sourceText(wrapper)).toContain('engine')
    })

    it("prefers the peak's own verdict to the batch-level one", async () => {
      focusedAssignment = M0
      verdictRecord = CLAIM
      anchorVerdictRecord = { ...CLAIM, level: 1, level_letter: null }
      const wrapper = await mountPane()

      expect(section(wrapper).find('.level-tag').attributes('data-level')).toBe('2b')
    })

    it("shows a version-1 claim's bare number and says it predates the letters", async () => {
      focusedAssignment = M0
      verdictRecord = { ...CLAIM, level: 3, level_letter: null, context: {} }
      const wrapper = await mountPane()

      expect(section(wrapper).find('.level-tag').attributes('data-level')).toBe('3')
      expect(section(wrapper).text()).toContain('recorded before the letters')
      expect(section(wrapper).find('.level-tag').attributes('data-tooltip')).toContain(
        'recorded before the levels had letters'
      )
    })
  })

  it('shows nothing for a level the scale does not name', async () => {
    focusedAssignment = { ...M0, level: '6' }
    const wrapper = await mountPane()

    expect(section(wrapper).exists()).toBe(false)
  })

  // A derived row's provenance is its anchor's consensus record: no run read a
  // level for this sample's peak, so nothing in it is read as the row's own.
  it("reads nothing of a served row's provenance as its own level", async () => {
    runRecord = { engine: 'batch' }
    focusedAssignment = {
      ...M0,
      level: null,
      level_evidence: null,
      level_lift: null,
      batch_peak_id: 'bp-1'
    }
    detailRecord = { provenance: { identification_level: levelRecord() } }
    const wrapper = await mountPane()

    expect(section(wrapper).exists()).toBe(false)
    expect(wrapper.find('[data-testid="section-level"]').text()).toContain(
      'none: this sample has no run of its own, and the batch states none for this peak'
    )
  })

  // One rule for the level a row shows, read by the sample ledger too
  // (rowLevel): the same rows as paneBrowserAssignment.spec.js, the same level
  // and the same mark, in the chip beside the tier and in the section.
  describe('the one level rule', () => {
    afterEach(() => {
      anchorVerdictRecord = null
    })
    for (const testCase of LEVEL_ROW_CASES) {
      it(`shows ${testCase.name} as the ledger does`, async () => {
        runRecord = testCase.served ? { engine: 'batch' } : null
        focusedAssignment = { ...M0, ...testCase.row, batch_peak_id: 'bp-1' }
        verdictRecord = null
        anchorVerdictRecord = testCase.batchVerdict
        detailRecord = {
          // A served row's is its anchor's record, which is not its own.
          provenance: { identification_level: levelRecord() },
          batch_level: testCase.detailBatchLevel ?? testCase.row.batch_level ?? null
        }
        const wrapper = await mountPane()

        if (!testCase.shows) {
          expect(section(wrapper).exists()).toBe(false)
          expect(wrapper.findAll('.level-tag')).toHaveLength(0)
          return
        }
        const chip = section(wrapper).find('.level-tag')
        expect(chip.attributes('data-level')).toBe(testCase.shows.level)
        expect(chip.attributes('data-from-batch')).toBe(testCase.shows.fromBatch ? 'yes' : 'no')
        // The answer's chip reads the same.
        const answer = wrapper.findAll('.level-tag')[0]
        expect(answer.attributes('data-level')).toBe(testCase.shows.level)
        expect(answer.attributes('data-from-batch')).toBe(chip.attributes('data-from-batch'))
        expect(wrapper.vm.identificationLevel.source).toBe(testCase.shows.source)
      })
    }

    it("shows the batch peak's own lines, whose it is, and no rivals", async () => {
      runRecord = { engine: 'batch' }
      focusedAssignment = {
        ...M0,
        level: null,
        level_evidence: null,
        level_lift: null,
        batch_level: BATCH_PEAK_LEVEL
      }
      detailRecord = { provenance: { identification_level: levelRecord() } }
      const wrapper = await mountPane()

      expect(wrapper.find('[data-testid="level-source"]').text()).toContain(
        'the batch, for the batch peak as a whole'
      )
      expect(wrapper.find('[data-testid="level-evidence"]').text()).toContain(
        BATCH_PEAK_LEVEL.evidence
      )
      expect(wrapper.find('[data-testid="level-lift"]').text()).toContain(BATCH_PEAK_LEVEL.lift)
      expect(wrapper.find('[data-testid="level-served-note"]').text()).toBe(
        "The level is the batch's; this sample has no run of its own."
      )
      expect(section(wrapper).find('.level-tag').attributes('data-tooltip')).toContain(
        "Source: the batch - its batch peak's own level"
      )
      // The batch's rivals are another sample's, not this one's.
      expect(rivals(wrapper)).toHaveLength(0)
    })

    it("gives an isotope line of a served row its M0's batch peak level", async () => {
      runRecord = { engine: 'batch' }
      const served = {
        ...M0,
        level: null,
        level_evidence: null,
        level_lift: null,
        batch_level: BATCH_PEAK_LEVEL
      }
      focusedAssignment = { ...isotopologue(served), level: null, batch_level: null }
      const wrapper = await mountPane()

      expect(section(wrapper).find('.level-tag').attributes('data-level')).toBe('4a')
      expect(wrapper.vm.identificationLevel.source).toBe('batch')
    })

    it("names a batch-level verdict's claim as the batch's", async () => {
      focusedAssignment = M0
      verdictRecord = null
      anchorVerdictRecord = BATCH_CLAIM
      const wrapper = await mountPane()

      expect(wrapper.find('[data-testid="level-source"]').text()).toContain(
        "claim, the batch's verdict; the engine gave 4a"
      )
      expect(wrapper.find('[data-testid="level-served-note"]').exists()).toBe(false)
    })
  })

  it('opens the identification level help', async () => {
    focusedAssignment = M0
    const wrapper = await mountPane({ recordHelp: true })

    expect(section(wrapper).attributes('data-help')).toBe('assignment-level')
  })
})

// An M+1 is not a second finding to judge - it is the same compound seen through
// one heavy atom. Focusing one used to open an empty verify form beside a
// confirmed M0, and confirming there wrote a second label against the isotopologue
// peak. The card now reads and writes through the compound whichever family
// member is in view.
describe('PanePeakAssign verification on an isotopologue', () => {
  const M0 = assignment({ formula: 'C10H12', tier: 'assigned' })

  it('verifies the compound rather than refusing the isotopologue', async () => {
    focusedAssignment = isotopologue(M0)
    const wrapper = await mountPane()

    expect(wrapper.find('.verify').exists()).toBe(true)
    expect(wrapper.vm.verifyTarget).toBe(M0)
  })

  it('records the verdict against the compound, not the isotopologue peak', async () => {
    focusedAssignment = isotopologue(M0)
    const wrapper = await mountPane()

    await wrapper.vm.submitVerdict('rejected')

    expect(verify).toHaveBeenCalledTimes(1)
    expect(verify.mock.calls[0][0]).toMatchObject({
      peak_assignment_id: M0.peak_assignment_id,
      verdict: 'rejected'
    })
  })

  // The isotopologue carries the M0's formula verbatim, so the formula gate never
  // had anything to say here. An isotopologue with no owner in the ledger stands for
  // itself and is judged on its own formula rather than becoming unverifiable.
  // The engine produces these routinely - `owner_peak_assignment_id` stays null
  // when the ion's M0 peak was won by another ion in that run - so this is an
  // ordinary row, not a corrupt one.
  it('still verifies an isotopologue that has no owner in the ledger', async () => {
    const orphan = { ...isotopologue(M0), owner_peak_assignment_id: null }
    focusedAssignment = orphan
    const wrapper = await mountPane()

    expect(wrapper.vm.verifyTarget).toBe(orphan)
    await wrapper.vm.submitVerdict('unsure')
    expect(verify.mock.calls[0][0].peak_assignment_id).toBe(orphan.peak_assignment_id)
  })

  // The form judges the compound, so stepping between members of one family is
  // still the same judgment. Keyed on the focused peak, the reset watcher threw
  // a half-written verdict away on a click inside the family table this very
  // card renders.
  it('keeps a half-written verdict while focus moves within the family', async () => {
    const child = isotopologue(M0)
    focusedAssignment = child
    focusedPeak.value = { ...PEAK, peak_id: child.sample_peak_id }
    const wrapper = await mountPane()

    wrapper.vm.evidenceLevel = 'msms'
    wrapper.vm.note = 'matches the standard'
    await wrapper.vm.$nextTick()

    // Step to the compound's own peak - a different peak, but the same compound
    // and so the same judgment. This is one click in the family table the card
    // itself renders.
    focusedAssignment = M0
    focusedPeak.value = { ...PEAK, peak_id: M0.sample_peak_id }
    await wrapper.vm.$nextTick()

    expect(wrapper.vm.verifyTarget).toBe(M0)
    expect(wrapper.vm.evidenceLevel).toBe('msms')
    expect(wrapper.vm.note).toBe('matches the standard')
  })

  it('starts a fresh form on a different compound', async () => {
    focusedAssignment = M0
    const wrapper = await mountPane()

    wrapper.vm.evidenceLevel = 'msms'
    wrapper.vm.note = 'matches the standard'
    await wrapper.vm.$nextTick()

    focusedAssignment = {
      ...M0,
      peak_assignment_id: 'pa-2',
      sample_peak_id: 'p-9',
      assigned_formula: 'C6H6'
    }
    focusedPeak.value = { ...PEAK, peak_id: 'p-9' }
    await wrapper.vm.$nextTick()

    expect(wrapper.vm.evidenceLevel).toBeNull()
    expect(wrapper.vm.note).toBe('')
  })
})

// The engine no longer writes the committed assignment into its own
// `alternatives`, but every run stored before it learned not to still carries
// it, and only re-running the sample rewrites those rows. So the card screens
// the list as well, rather than offering the analyst the peak's own answer as
// an alternative to itself.
describe('PanePeakAssign close alternatives', () => {
  const COMMITTED = {
    ...assignment({ formula: 'C6H12O6', tier: 'assigned' }),
    ion_formula: 'C6H13O6+'
  }
  const alts = (wrapper) => wrapper.findAll('.alt').map((node) => node.find('.f').text())

  beforeEach(() => {
    focusedAssignment = COMMITTED
  })

  it('drops the entry that restates the committed assignment', async () => {
    detailRecord = {
      alternatives: [
        { assigned_formula: 'C6H12O6', ion_formula: 'C6H13O6+', fit_score: 0.8 },
        { assigned_formula: 'C7H16O5', ion_formula: 'C7H17O5+', fit_score: 0.7 }
      ]
    }
    const wrapper = await mountPane()

    expect(alts(wrapper)).toEqual(['C7H16O5'])
    // The count on the folded line is the shown list, not the stored one.
    expect(wrapper.find('[data-testid="section-alternatives"] .section-summary').text()).toMatch(
      /^1 rival · C7H16O5 fit 70%$/
    )
  })

  // The untargeted shortlist is formula-only, so a missing `ion_formula` is not
  // evidence of a different mechanism - it is the winner with less detail.
  it('drops a formula-only entry naming the committed formula', async () => {
    detailRecord = {
      alternatives: [
        { assigned_formula: 'C6H12O6', plausibility: 0.9 },
        { assigned_formula: 'C4H8N2O', plausibility: 0.6 }
      ]
    }
    const wrapper = await mountPane()

    expect(alts(wrapper)).toEqual(['C4H8N2O'])
  })

  // One formula seen through two adducts is a real second arrival, not the
  // winner repeated, and the analyst needs to see it.
  it('keeps the same formula reached through another adduct', async () => {
    detailRecord = {
      alternatives: [{ assigned_formula: 'C6H12O6', ion_formula: 'C6H12NaO6+', fit_score: 0.7 }]
    }
    const wrapper = await mountPane()

    expect(alts(wrapper)).toEqual(['C6H12O6'])
  })

  it('hides the section when the only alternative was the assignment itself', async () => {
    detailRecord = {
      alternatives: [{ assigned_formula: 'C6H12O6', ion_formula: 'C6H13O6+', fit_score: 0.8 }]
    }
    const wrapper = await mountPane()

    expect(wrapper.find('.alts').exists()).toBe(false)
  })

  it('leaves the list alone when the peak has no committed formula', async () => {
    focusedAssignment = assignment({ tier: 'unassigned' })
    detailRecord = { alternatives: [{ assigned_formula: 'C6H12O6', plausibility: 0.9 }] }
    const wrapper = await mountPane()

    expect(alts(wrapper)).toEqual(['C6H12O6'])
  })

  it('screens the slim row fallback too, before the detail fetch lands', async () => {
    focusedAssignment = {
      ...COMMITTED,
      alternatives: [
        { assigned_formula: 'C6H12O6', ion_formula: 'C6H13O6+', fit_score: 0.8 },
        { assigned_formula: 'C7H16O5', ion_formula: 'C7H17O5+', fit_score: 0.7 }
      ]
    }
    const wrapper = await mountPane()

    expect(alts(wrapper)).toEqual(['C7H16O5'])
  })
})

// The server marks a radical beside a closed-shell winner: the run's rival set
// leaves one out, so the card lists it apart and does not count it.
describe('PanePeakAssign radical beside a molecule', () => {
  const RADICAL = {
    assigned_formula: 'C6H13O5',
    ion_formula: 'C6H14O5+',
    ionization_mechanism_id: 'm-h',
    fit_score: 0.9,
    radical_beside_molecule: true
  }
  const MOLECULE = {
    assigned_formula: 'C7H16O5',
    ion_formula: 'C7H17O5+',
    ionization_mechanism_id: 'm-h',
    fit_score: 0.7
  }
  const summary = (wrapper) =>
    wrapper.find('[data-testid="section-alternatives"] .section-summary').text()

  beforeEach(() => {
    focusedAssignment = assignment({ formula: 'C6H12O6', tier: 'assigned' })
  })

  it('lists it after the rivals, says what it is, and leaves it out of the count', async () => {
    detailRecord = { alternatives: [RADICAL, MOLECULE] }
    const wrapper = await mountPane({ recordTooltips: true })
    const rows = wrapper.findAll('.alt')

    expect(rows.map((row) => row.find('.f').text())).toEqual([
      'C7H16O5',
      'C6H13O5radical, no rival'
    ])
    expect(rows[0].find('.alt-kind').exists()).toBe(false)
    expect(rows[1].attributes('data-tooltip').split('\n')[0]).toMatch(
      /^A radical is not counted as a rival to a molecule\./
    )
    expect(summary(wrapper)).toMatch(/^1 rival · C7H16O5 fit 70%$/)
  })

  it('says there are no rivals where radicals are all there is', async () => {
    detailRecord = { alternatives: [RADICAL] }
    const wrapper = await mountPane()

    expect(wrapper.findAll('.alt')).toHaveLength(1)
    expect(summary(wrapper)).toBe('No rivals')
  })

  // A radical replaced by a molecule is the first entry stored but is drawn
  // last, so the note must not send anyone to the top of the list for it.
  it('does not call a replaced radical the first alternative, and undoes to it', async () => {
    focusedAssignment = { ...focusedAssignment, source: 'manual' }
    detailRecord = {
      ...focusedAssignment,
      alternatives: [RADICAL, MOLECULE],
      provenance: { manual: { action: 'promote_alternative', previous_formula: 'C6H13O5' } }
    }
    const wrapper = await mountPane({ recordTooltips: true })

    expect(wrapper.findAll('.alt')[1].find('.f').text()).toContain('C6H13O5')
    expect(noteSentence(wrapper)).toContain(
      'in place of C6H13O5, which is now among the close alternatives. Undo puts it back'
    )
    expect(noteSentence(wrapper)).not.toContain('first')

    await wrapper.find('.manual-note button').trigger('click')

    expect(curate).toHaveBeenLastCalledWith('pa-1', {
      action: 'promote_alternative',
      alternative_index: 0,
      expected_formula: 'C6H13O5'
    })
  })

  it('uses the entry it is drawn on, by its stored index', async () => {
    detailRecord = { ...focusedAssignment, alternatives: [RADICAL, MOLECULE] }
    const wrapper = await mountPane()

    await wrapper.findAll('.alt')[1].find('.alt-use').trigger('click')

    expect(curate).toHaveBeenLastCalledWith('pa-1', {
      action: 'promote_alternative',
      alternative_index: 0,
      expected_formula: 'C6H13O5'
    })
  })
})

// A reading of the row's own ion is no rival either: the run's rival set leaves
// it out (the row's measurement split another way), so the card lists it after
// the rivals, before the radicals, and does not count it.
describe('PanePeakAssign same-ion reading', () => {
  const SAME_ION = {
    assigned_formula: 'C5H8O6',
    ion_formula: 'C6H13O6+',
    ionization_mechanism_id: 'm-other',
    fit_score: 0.95,
    same_ion: true
  }
  const MOLECULE = {
    assigned_formula: 'C7H16O5',
    ion_formula: 'C7H17O5+',
    ionization_mechanism_id: 'm-h',
    fit_score: 0.7
  }
  const RADICAL = {
    assigned_formula: 'C6H13O5',
    ion_formula: 'C6H14O5+',
    ionization_mechanism_id: 'm-h',
    fit_score: 0.9,
    radical_beside_molecule: true
  }
  const summary = (wrapper) =>
    wrapper.find('[data-testid="section-alternatives"] .section-summary').text()
  const formulas = (wrapper) => wrapper.findAll('.alt').map((row) => row.find('.f').text())

  beforeEach(() => {
    focusedAssignment = assignment({ formula: 'C6H12O6', tier: 'assigned' })
  })

  it('counts and names the other molecule, not the same-ion reading', async () => {
    detailRecord = { alternatives: [SAME_ION, MOLECULE] }
    const wrapper = await mountPane()

    expect(summary(wrapper)).toMatch(/^1 rival · C7H16O5 fit 70%$/)
    expect(formulas(wrapper)).toEqual(['C7H16O5', 'C5H8O6same ion'])
  })

  it('says there are no rivals where a same-ion reading is all there is, and keeps it listed', async () => {
    detailRecord = { ...focusedAssignment, alternatives: [SAME_ION] }
    const wrapper = await mountPane({ recordTooltips: true })
    const rows = wrapper.findAll('.alt')

    expect(summary(wrapper)).toBe('No rivals')
    expect(rows).toHaveLength(1)
    expect(rows[0].find('.alt-kind').text()).toBe('same ion')
    expect(rows[0].attributes('data-tooltip').split('\n')[0]).toMatch(
      /It is not counted among the rivals\.$/
    )
    expect(rows[0].find('.alt-use').exists()).toBe(true)
  })

  it('lists the rivals, then the same-ion readings, then the radicals', async () => {
    const BOTH = {
      ...SAME_ION,
      assigned_formula: 'C5H9O6',
      ion_formula: 'C6H14O6+',
      radical_beside_molecule: true
    }
    detailRecord = { alternatives: [BOTH, RADICAL, SAME_ION, MOLECULE] }
    const wrapper = await mountPane()

    expect(formulas(wrapper)).toEqual([
      'C7H16O5',
      'C5H8O6same ion',
      'C5H9O6same ionradical, no rival',
      'C6H13O5radical, no rival'
    ])
    expect(summary(wrapper)).toMatch(/^1 rival · C7H16O5 fit 70%$/)
  })

  it('uses the entry it is drawn on, by its stored index', async () => {
    detailRecord = { ...focusedAssignment, alternatives: [SAME_ION, MOLECULE] }
    const wrapper = await mountPane()

    await wrapper.findAll('.alt')[1].find('.alt-use').trigger('click')

    expect(curate).toHaveBeenLastCalledWith('pa-1', {
      action: 'promote_alternative',
      alternative_index: 0,
      expected_formula: 'C5H8O6'
    })
  })
})

// Manual curation: committing a close alternative from the card. The control is
// per-alternative because the index it sends only means anything against the
// list this card is showing.
describe('PanePeakAssign manual curation', () => {
  const ALTERNATIVES = [
    // A scored runner-up, carrying the adduct it was scored under.
    {
      assigned_formula: 'C7H16O5',
      ionization_mechanism_id: 'im-h',
      fit_score: 0.71,
      mz_error_ppm: 4.2,
      source: 'database'
    },
    // A runner-up that names no formula at all - there is nothing to commit.
    { ion_formula: 'C3H7+', plausibility: 0.6, source: 'untargeted' },
    // Written before alternatives carried the mechanism: the target ion it was
    // scored against still resolves to one, so this is committable too.
    { assigned_formula: 'C9H8', target_ion_id: 'ti-9', fit_score: 0.6, source: 'database' },
    // The untargeted finder's formula-only shortlist: a composition and a
    // plausibility and nothing else, so there is no adduct to assign it under.
    { assigned_formula: 'C4H8N2O3', plausibility: 0.44, source: 'untargeted' }
  ]

  // The controls that would actually commit something, and the ones that are
  // there only to say why they cannot.
  const useButtons = (wrapper) => wrapper.findAll('.alt .alt-use:not(.blocked)')
  const blockedButtons = (wrapper) => wrapper.findAll('.alt .alt-use.blocked')

  beforeEach(() => {
    focusedAssignment = { ...assignment({ formula: 'C6H12O6', tier: 'assigned' }) }
    detailRecord = { ...focusedAssignment, alternatives: ALTERNATIVES }
  })

  it('offers the action only on candidates that name a formula and an adduct', async () => {
    const wrapper = await mountPane()

    expect(wrapper.findAll('.alt')).toHaveLength(4)
    expect(useButtons(wrapper)).toHaveLength(2)
    // The shortlist entry gets a control that explains itself; the entry with
    // no formula at all gets none, because there is nothing to explain.
    expect(blockedButtons(wrapper)).toHaveLength(1)
  })

  // A verification's identity is peak + formula + mechanism, so the server
  // refuses an adductless formula with a 422. Offering the button and letting
  // the click fail would be the card promising something it cannot do.
  it('will not commit a formula with no adduct, and says where one comes from', async () => {
    const wrapper = await mountPane()
    const blocked = blockedButtons(wrapper)[0]

    expect(blocked.attributes('disabled')).toBeDefined()
    await blocked.trigger('click')
    expect(curate).not.toHaveBeenCalled()

    // The reason rides on the row's own tooltip as well as the control: the
    // control only fades in on hover and is disabled, so a tooltip bound to it
    // alone would seldom be reachable.
    const reason = wrapper.vm.altTooltip(ALTERNATIVES[3])
    expect(reason).toContain('Not assignable to this peak')
    expect(reason).toContain('Find other formulas for this peak searches wider')
    expect(wrapper.vm.altTooltip(ALTERNATIVES[0])).not.toContain('Not assignable')
  })

  // The alternative's hover names where it came from in words, as the line
  // under the formula does, not as the API's value.
  it("names an alternative's source in words on hover", async () => {
    const wrapper = await mountPane()

    expect(wrapper.vm.altTooltip(ALTERNATIVES[0], 0)).toContain('source: list match')
    expect(wrapper.vm.altTooltip(ALTERNATIVES[3], 3)).toContain('source: formula search')
    expect(wrapper.vm.altTooltip(ALTERNATIVES[0], 0)).not.toContain('database')
  })

  it('accepts either the recorded mechanism or the target ion as the adduct', async () => {
    const wrapper = await mountPane()

    expect(
      wrapper.vm.canPromote({ assigned_formula: 'C9H8', ionization_mechanism_id: 'im-h' })
    ).toBe(true)
    expect(wrapper.vm.canPromote({ assigned_formula: 'C9H8', target_ion_id: 'ti-9' })).toBe(true)
    expect(wrapper.vm.canPromote({ assigned_formula: 'C9H8', plausibility: 0.5 })).toBe(false)
    expect(wrapper.vm.canPromote({ ion_formula: 'C3H7+', ionization_mechanism_id: 'im-h' })).toBe(
      false
    )
  })

  it('commits the candidate at its own index, guarded by the formula shown', async () => {
    const wrapper = await mountPane()

    // The second committable candidate is the third alternative: the index sent
    // is the row's own position in the list the card is showing.
    await useButtons(wrapper)[1].trigger('click')

    expect(curate).toHaveBeenCalledTimes(1)
    expect(curate).toHaveBeenCalledWith('pa-1', {
      action: 'promote_alternative',
      alternative_index: 2,
      expected_formula: 'C9H8'
    })
  })

  // The guard is the point: without it, a click on the card another curator has
  // already changed underneath would commit whatever now sits at that position.
  it('sends the index of the row clicked, not of the promotable ones', async () => {
    const wrapper = await mountPane()

    await useButtons(wrapper)[0].trigger('click')

    expect(curate.mock.calls[0][1]).toMatchObject({
      alternative_index: 0,
      expected_formula: 'C7H16O5'
    })
  })

  it('hides the control when the write comes back 403, and says why', async () => {
    curate.mockRejectedValueOnce(Object.assign(new Error('no'), { response: { status: 403 } }))
    const wrapper = await mountPane()

    await useButtons(wrapper)[0].trigger('click')
    await wrapper.vm.$nextTick()

    expect(useButtons(wrapper)).toHaveLength(0)
    // Including the one that only explains itself: without the right to change
    // an assignment, why a particular candidate cannot be committed is moot.
    expect(blockedButtons(wrapper)).toHaveLength(0)
    expect(wrapper.text()).toContain('Editor access is required to change an assignment')
  })

  // Any other failure has already been toasted by the http layer; the control
  // stays, because the user may well be able to retry.
  it('keeps the control after a failure that is not a refusal', async () => {
    curate.mockRejectedValueOnce(new Error('503 Service Unavailable'))
    const wrapper = await mountPane()

    await useButtons(wrapper)[0].trigger('click')
    await wrapper.vm.$nextTick()

    expect(useButtons(wrapper)).toHaveLength(2)
  })

  it('says a curated row was decided by hand, and how to undo it', async () => {
    focusedAssignment = { ...focusedAssignment, source: 'manual' }
    detailRecord = {
      ...focusedAssignment,
      alternatives: ALTERNATIVES,
      provenance: { manual: { action: 'promote_alternative', previous_formula: 'C6H12O6' } }
    }
    const wrapper = await mountPane({ recordTooltips: true })

    const note = noteSentence(wrapper)
    expect(note).toContain('Assigned by hand')
    expect(note).toContain('C6H12O6')
    expect(note).toContain('Undo puts it back')
  })

  /**
   * The manual block of a row curated away from C6H12O6, archiving one demoted
   * isotopologue per entry in `demoted` - keyed, as the server keys the restore,
   * on the compound the isotopologue was taken under.
   */
  function override(demoted = []) {
    return {
      manual: {
        action: 'promote_alternative',
        previous_formula: 'C6H12O6',
        previous: { assigned_formula: 'C6H12O6', ionization_mechanism_id: 'im-h' },
        demoted: demoted.map((entry, i) => ({
          peak_assignment_id: `pa-c${i}`,
          owner_formula: 'C6H12O6',
          owner_ionization_mechanism_id: 'im-h',
          ...entry
        }))
      }
    }
  }

  // The undo is not only about this row: the override unassigned the replaced
  // compound's isotopologues too, and committing that compound again brings
  // them back. A person who is told only about the first alternative would not
  // expect two other peaks to change.
  it('says the undo brings the replaced compound isotopologues back', async () => {
    focusedAssignment = { ...focusedAssignment, source: 'manual' }
    detailRecord = {
      ...focusedAssignment,
      alternatives: ALTERNATIVES,
      provenance: override([{}, {}])
    }
    const wrapper = await mountPane({ recordTooltips: true })

    const note = noteSentence(wrapper)
    expect(note).toContain('together with the 2 isotopologues unassigned with it')
    // The restore skips an isotopologue someone has curated since, so the note must
    // not promise all of them come back.
    expect(note).toContain('except any assigned by hand since')
  })

  it('promises no restore for an override that unassigned nobody', async () => {
    focusedAssignment = { ...focusedAssignment, source: 'manual' }
    detailRecord = {
      ...focusedAssignment,
      alternatives: ALTERNATIVES,
      provenance: override()
    }
    const wrapper = await mountPane({ recordTooltips: true })

    expect(noteSentence(wrapper)).not.toContain('isotopologue')
  })

  it('counts one restored isotopologue in the singular', async () => {
    focusedAssignment = { ...focusedAssignment, source: 'manual' }
    detailRecord = { ...focusedAssignment, provenance: override([{}]) }
    const wrapper = await mountPane({ recordTooltips: true })

    expect(noteSentence(wrapper)).toContain('the 1 isotopologue ')
  })

  // Curating one row twice carries the first override's archive forward, so the
  // archive can hold isotopologues taken under a compound the undo would not
  // commit. Those come back with THEIR compound, not with this one - counting
  // them here would promise peaks the click does not touch.
  it('counts only the isotopologues the first alternative would bring back', async () => {
    focusedAssignment = { ...focusedAssignment, source: 'manual' }
    detailRecord = {
      ...focusedAssignment,
      provenance: override([
        {},
        { owner_formula: 'C5H10O5' },
        { owner_ionization_mechanism_id: 'im-na' }
      ])
    }
    const wrapper = await mountPane({ recordTooltips: true })

    expect(noteSentence(wrapper)).toContain('the 1 isotopologue ')
  })

  // The archive outlives the edit that took it: after M0, then M+1, then M+2,
  // the undo commits the M+1, and the server restores a family only under its
  // M0, whatever the formula and the adduct say.
  it('counts no isotopologue when the undo puts back an isotope of the compound', async () => {
    const provenance = override([{}])
    provenance.manual.previous.isotope_label = 'M+1'
    focusedAssignment = { ...focusedAssignment, source: 'manual' }
    detailRecord = { ...focusedAssignment, alternatives: ALTERNATIVES, provenance }
    const wrapper = await mountPane({ recordTooltips: true })

    const note = noteSentence(wrapper)
    expect(note).toContain('Undo puts it back')
    expect(note).not.toContain('isotopologue')
  })

  it('counts them when the undo puts back a winner labelled the M0', async () => {
    const provenance = override([{}])
    provenance.manual.previous.isotope_label = 'M0'
    focusedAssignment = { ...focusedAssignment, source: 'manual' }
    detailRecord = { ...focusedAssignment, alternatives: ALTERNATIVES, provenance }
    const wrapper = await mountPane({ recordTooltips: true })

    expect(noteSentence(wrapper)).toContain('together with the 1 isotopologue ')
  })

  // `source` rides on the slim ledger row while provenance waits on the detail
  // fetch, so the note must stand on its own until the formula arrives.
  it('says so before the detail carrying the replaced formula lands', async () => {
    focusedAssignment = { ...focusedAssignment, source: 'manual' }
    detailRecord = null
    const wrapper = await mountPane({ recordTooltips: true })

    expect(wrapper.find('.manual-note').exists()).toBe(true)
    expect(noteSentence(wrapper)).toContain('Assigned by hand')
  })

  it('leaves an engine-assigned row unmarked', async () => {
    const wrapper = await mountPane()

    expect(wrapper.find('.manual-note').exists()).toBe(false)
  })
})

// The backend marks a stripped isotopologue 'manual' too, so the ledger's source
// filter shows the whole footprint of an override rather than only the row that
// gained a formula. Such a row had nothing assigned to it: it was cleared
// because its M0 was reassigned under it. Read as an override it claimed a
// person had picked this peak's (absent) formula "in place of" the compound it
// had actually belonged to, which inverts the relationship.
describe('PanePeakAssign an isotopologue stripped by an override', () => {
  const DEMOTED = {
    ...assignment({ formula: null }),
    peak_assignment_id: 'pa-c1',
    source: 'manual',
    tier: 'unassigned',
    role: 'unassigned'
  }
  const PROVENANCE = {
    manual: {
      action: 'demote_isotopologue',
      reason: 'owner_overridden',
      previous_formula: 'C6H12O6',
      previous_owner_formula: 'C6H12O6'
    }
  }

  beforeEach(() => {
    focusedAssignment = DEMOTED
    detailRecord = { ...DEMOTED, provenance: PROVENANCE }
  })

  it('does not read as a formula somebody chose', async () => {
    const wrapper = await mountPane({ recordTooltips: true })
    const note = noteSentence(wrapper)

    // One line, naming the compound it was a line of.
    expect(wrapper.find('.manual-note .note-text').text()).toBe(
      'Unassigned by hand: an isotope of C6H12O6'
    )
    expect(note).not.toContain('Assigned by hand')
    expect(note).not.toContain('in place of')
  })

  it('says what happened to the row and names the compound it belonged to', async () => {
    const wrapper = await mountPane({ recordTooltips: true })
    const note = noteSentence(wrapper)

    expect(note).toContain('Unassigned by hand')
    expect(note).toContain('this peak was an isotope peak of C6H12O6')
    // The M0's peak may still read the formula, as one of its isotopes, so
    // neither half may speak of a replaced compound or of the formula alone.
    expect(note).toContain('the main peak of C6H12O6 was given another assignment by hand')
    expect(note).not.toContain('replaced')
    expect(note).toContain(
      'Assigning C6H12O6 to the main peak again, under the same adduct, restores this assignment'
    )
  })

  // A row with no head that is no isotope peak reads as it did: only an
  // isotope peak says its M0 has no row (mascope#3765).
  it('reads M0 only, not an isotope peak with no M0 row', async () => {
    const wrapper = await mountPane()

    expect(wrapper.find('[data-testid="section-isotopes"] .section-summary').text()).toBe('M0 only')
    expect(wrapper.text()).not.toContain('no M0 row')
    expect(wrapper.text()).not.toContain('its M0 has no row')
  })

  // An isotopologue carries its M0's formula verbatim, so the engine writes both
  // keys with the same value; an imported run may carry only one of them.
  it('falls back to the formula the row itself held', async () => {
    detailRecord = {
      ...DEMOTED,
      provenance: { manual: { action: 'demote_isotopologue', previous_formula: 'C6H12O6' } }
    }
    const wrapper = await mountPane({ recordTooltips: true })

    expect(noteSentence(wrapper)).toContain('isotope peak of C6H12O6')
  })

  // Rows demoted by earlier builds carry the action's retired name, and are no
  // less demoted for it: read as an override, the note would claim a person
  // picked this row's (absent) formula in place of its compound.
  it('reads the retired demote_satellite action as a demotion', async () => {
    detailRecord = {
      ...DEMOTED,
      provenance: { manual: { ...PROVENANCE.manual, action: 'demote_satellite' } }
    }
    const wrapper = await mountPane({ recordTooltips: true })
    const note = noteSentence(wrapper)

    expect(note).toContain('Unassigned by hand')
    expect(note).not.toContain('in place of')
  })

  // `source` is on the slim row and the action is not, so the note has to pick
  // its side before the detail lands. Curating a peak always puts a formula on
  // it, which makes a formula-less 'manual' row a demotion.
  it('reads as a demotion before the detail arrives, without naming a compound', async () => {
    detailRecord = null
    const wrapper = await mountPane({ recordTooltips: true })
    const note = noteSentence(wrapper)

    expect(note).toContain(
      'Unassigned by hand when the main peak of its compound was given another assignment by hand'
    )
    expect(note).not.toContain('Assigned by hand')
  })

  // Curating a demoted row assigns it in its own right - it is no longer part
  // of anyone's family - so the override note is the true one again.
  it('reads as an override once someone assigns the row by hand', async () => {
    focusedAssignment = { ...DEMOTED, assigned_formula: 'C4H8N2O3', tier: 'candidate' }
    detailRecord = {
      ...focusedAssignment,
      provenance: { manual: { action: 'set_assignment' } }
    }
    const wrapper = await mountPane({ recordTooltips: true })

    expect(noteSentence(wrapper)).toContain('Assigned by hand')
  })
})

// Two surfaces describe a row an override stripped: the tier chip and this
// note. BaseTierTag.vue marks such a row with an eraser and deliberately not
// with the hand - the hand says "a person chose this", which is the one claim a
// stripped row cannot make - and the two sit on the same screen, so they have
// to agree about the glyph AND about how loudly it is drawn (the classes are
// what the recessive treatment keys on).
describe('PanePeakAssign manual note marks', () => {
  it('marks a row somebody chose with the hand, at full strength', async () => {
    focusedAssignment = {
      ...assignment({ formula: 'C6H12O6', tier: 'assigned' }),
      source: 'manual'
    }
    detailRecord = {
      ...focusedAssignment,
      provenance: { manual: { action: 'promote_alternative', previous_formula: 'C5H10O5' } }
    }
    const wrapper = await mountPane()

    expect(wrapper.find('.manual-note .manual-icon').classes()).toContain('ph-hand-pointing')
    expect(wrapper.find('.manual-note .ph-eraser').exists()).toBe(false)
  })

  // The chips read tier, level, then the hand, as the ledger's do.
  it('draws the hand after the tier and the level chips', async () => {
    focusedAssignment = {
      ...assignment({ formula: 'C6H12O6', tier: 'assigned' }),
      source: 'manual'
    }
    detailRecord = {
      ...focusedAssignment,
      provenance: {
        identification_level: { level: '4a' },
        manual: { action: 'set_assignment' }
      }
    }
    const wrapper = await mountPane()
    const chips = wrapper.findAll(
      '[data-testid="chips"] :is(.tier-tag, .level-tag, [data-testid="hand-row-mark"])'
    )
    expect(chips.map((chip) => chip.classes()[0])).toEqual([
      'tier-tag',
      'level-tag',
      'evidence-badge'
    ])
    expect(chips[0].attributes('data-show-hand')).toBe('false')
    expect(chips[2].classes()).toContain('plain')
    expect(chips[2].attributes('aria-label')).toBe('Assigned by hand')
  })

  // A line its M0's edit claimed: nobody chose a formula on this peak, so no
  // part of the card says one did.
  it('says a claimed line was claimed, in its hand, its note, its chip and its source', async () => {
    focusedAssignment = {
      ...assignment({ formula: 'C6H12O6', tier: 'candidate' }),
      role: 'iso_child',
      owner_peak_assignment_id: 'pa-m0',
      source: 'manual',
      manual_action: 'claim_isotope_peak'
    }
    detailRecord = {
      ...focusedAssignment,
      provenance: { manual: { action: 'claim_isotope_peak', claimed_by: 'pa-m0' } }
    }
    const wrapper = await mountPane({ recordTooltips: true })
    const claimed = 'Claimed when its M0 was assigned by hand'

    expect(wrapper.find('[data-testid="hand-row-mark"]').attributes('aria-label')).toBe(claimed)
    expect(wrapper.find('.manual-note .note-text').text()).toBe(claimed)
    expect(noteSentence(wrapper)).toContain(`${claimed}: the spectrum shows this isotope`)
    expect(noteSentence(wrapper)).not.toContain('Assigned by hand')
    expect(wrapper.find('[data-testid="chips"] .tier-tag').attributes('data-claimed')).toBe('true')
    const source = wrapper
      .findAll('[data-tooltip]')
      .filter((element) => element.text() === 'by hand')
    expect(source.map((element) => element.attributes('data-tooltip'))).toEqual([claimed])
  })

  it('draws no hand among the chips of a row a run wrote', async () => {
    focusedAssignment = assignment({ formula: 'C6H12O6', tier: 'assigned' })
    const wrapper = await mountPane()
    expect(wrapper.find('[data-testid="hand-row-mark"]').exists()).toBe(false)
  })

  it('marks a row the override stripped with the eraser, recessive', async () => {
    focusedAssignment = {
      ...assignment({ formula: null }),
      peak_assignment_id: 'pa-c1',
      source: 'manual'
    }
    detailRecord = {
      ...focusedAssignment,
      provenance: { manual: { action: 'demote_isotopologue', previous_owner_formula: 'C6H12O6' } }
    }
    const wrapper = await mountPane()

    expect(wrapper.find('.manual-note .demoted-icon').classes()).toContain('ph-eraser')
    expect(wrapper.find('.manual-note .ph-hand-pointing').exists()).toBe(false)
  })
})

// A hand edit that keeps the formula and moves the reading to another isotope
// or adduct names what it replaced by what changed, so the note does not read
// "in place of" the formula the peak still reads (#3810).
describe('PanePeakAssign the note names what the edit changed', () => {
  const FORMULA = 'C9H14O5'
  const EDITED = {
    ...assignment({ formula: FORMULA, tier: 'candidate', mz: 283.0 }),
    role: 'iso_child',
    isotope_label: 'M+2',
    ionization_mechanism_id: 'm-br',
    ion_formula: 'C9H14O5Br-',
    source: 'manual',
    manual_action: 'set_assignment'
  }
  const previousOf = (fields) => ({
    assigned_formula: FORMULA,
    ion_formula: 'C9H14O5Br-',
    ionization_mechanism_id: 'm-br',
    fit_score: 0.8,
    ...fields
  })
  const mountEdited = async (row, previous) => {
    focusedAssignment = row
    detailRecord = {
      ...row,
      alternatives: previous ? [previous] : [],
      provenance: {
        manual: { action: 'set_assignment', previous_formula: FORMULA, previous }
      }
    }
    const wrapper = await mountPane({ recordTooltips: true })
    return { line: wrapper.find('.manual-note .note-text').text(), sentence: noteSentence(wrapper) }
  }

  beforeEach(() => {
    mechanisms = [
      { ionization_mechanism_id: 'm-br', ionization_mechanism: '[M+Br]-' },
      { ionization_mechanism_id: 'm-no3', ionization_mechanism: '[M+NO3]-' }
    ]
  })

  it('names the isotope it was at, an M+1 assigned again as M+2', async () => {
    const { line, sentence } = await mountEdited(EDITED, previousOf({ isotope_label: 'M+1' }))

    expect(line).toBe(`Assigned by hand in place of ${FORMULA} at M+1`)
    expect(sentence).toMatch(
      new RegExp(
        `^Assigned by hand in place of ${FORMULA} at M\\+1, which is now among the close ` +
          'alternatives\\. Undo puts it back'
      )
    )
  })

  it('names the isotope by its formula where the reading carries one', async () => {
    const { line } = await mountEdited(
      EDITED,
      previousOf({ isotope_formula: '[13C]C8H14O5', isotope_label: 'M+1' })
    )

    expect(line).toBe(`Assigned by hand in place of ${FORMULA} at [13C]`)
  })

  it('names the main peak, a main peak assigned as its own M+1', async () => {
    const row = { ...EDITED, isotope_label: 'M+1' }

    expect((await mountEdited(row, previousOf({}))).line).toBe(
      `Assigned by hand in place of ${FORMULA} at its main peak`
    )
    expect((await mountEdited(row, previousOf({ isotope_label: 'M0' }))).line).toBe(
      `Assigned by hand in place of ${FORMULA} at its main peak`
    )
  })

  it('names the adduct it was under, by its notation', async () => {
    const row = { ...EDITED, isotope_label: 'M+1', ionization_mechanism_id: 'm-no3' }
    const { line, sentence } = await mountEdited(row, previousOf({ isotope_label: 'M+1' }))

    expect(line).toBe(`Assigned by hand in place of ${FORMULA} as [M+Br]-`)
    expect(sentence).toContain(`in place of ${FORMULA} as [M+Br]-, which is now among`)
  })

  it('names the previous ion where the map does not hold its adduct', async () => {
    const row = { ...EDITED, isotope_label: 'M+1', ionization_mechanism_id: 'm-no3' }
    const previous = previousOf({ isotope_label: 'M+1', ionization_mechanism_id: 'm-gone' })

    expect((await mountEdited(row, previous)).line).toBe(
      `Assigned by hand in place of ${FORMULA} as C9H14O5Br-`
    )
  })

  it('says nothing of an adduct it can neither name nor spell as an ion', async () => {
    const row = { ...EDITED, isotope_label: 'M+1', ionization_mechanism_id: 'm-no3' }
    const previous = previousOf({
      isotope_label: 'M+1',
      ionization_mechanism_id: 'm-gone',
      ion_formula: null
    })

    expect((await mountEdited(row, previous)).line).toBe(`Assigned by hand in place of ${FORMULA}`)
  })

  it('names the isotope first where both changed', async () => {
    const row = { ...EDITED, ionization_mechanism_id: 'm-no3' }

    expect((await mountEdited(row, previousOf({ isotope_label: 'M+1' }))).line).toBe(
      `Assigned by hand in place of ${FORMULA} at M+1 as [M+Br]-`
    )
  })

  it('says nothing of an adduct the previous reading did not name', async () => {
    const previous = previousOf({ isotope_label: 'M+1', ionization_mechanism_id: null })

    expect((await mountEdited(EDITED, previous)).line).toBe(
      `Assigned by hand in place of ${FORMULA} at M+1`
    )
  })

  it('names the formula alone where the formula changed', async () => {
    const previous = previousOf({ assigned_formula: 'C6H13O5', isotope_label: 'M+1' })
    focusedAssignment = EDITED
    detailRecord = {
      ...EDITED,
      alternatives: [previous],
      provenance: {
        manual: { action: 'set_assignment', previous_formula: 'C6H13O5', previous }
      }
    }
    const wrapper = await mountPane()

    expect(wrapper.find('.manual-note .note-text').text()).toBe(
      'Assigned by hand in place of C6H13O5'
    )
  })

  it('names the formula alone where nothing of the previous reading was archived', async () => {
    expect((await mountEdited(EDITED, undefined)).line).toBe(
      `Assigned by hand in place of ${FORMULA}`
    )
  })
})

// A hand edit that keeps the formula and moves an engine isotope reading to its
// main peak archives a winner with the row's formula and the row's ion: an engine
// isotope row stores the M0's ion, as a hand row at the main peak does. The list
// screens out entries that restate the row, but not this one: it is what Undo
// puts back (#3930).
describe('PanePeakAssign the undo of an isotope moved to its main peak', () => {
  const FORMULA = 'C9H14O5'
  const ROW = {
    ...assignment({ formula: FORMULA, tier: 'candidate', mz: 283.0 }),
    isotope_label: 'M0',
    ionization_mechanism_id: 'm-br',
    ion_formula: 'C9H14O5Br-',
    source: 'manual',
    manual_action: 'set_assignment'
  }
  const ARCHIVED = {
    assigned_formula: FORMULA,
    ion_formula: 'C9H14O5Br-',
    ionization_mechanism_id: 'm-br',
    isotope_label: 'M+1',
    fit_score: 0.8
  }
  const RIVAL = {
    assigned_formula: 'C10H18O4',
    ion_formula: 'C10H18O4Br-',
    ionization_mechanism_id: 'm-br',
    fit_score: 0.6
  }
  const OLD_WINNER = { assigned_formula: FORMULA, ion_formula: 'C9H14O5Br-', fit_score: 0.9 }
  const summary = (wrapper) =>
    wrapper.find('[data-testid="section-alternatives"] .section-summary').text()
  const formulas = (wrapper) => wrapper.findAll('.alt').map((row) => row.find('.f').text())
  const mountWith = async (alternatives, manual) => {
    focusedAssignment = ROW
    detailRecord = {
      ...ROW,
      alternatives,
      provenance: manual === undefined ? {} : { manual }
    }
    return mountPane({ recordTooltips: true })
  }
  const EDIT = { action: 'set_assignment', previous_formula: FORMULA, previous: ARCHIVED }

  beforeEach(() => {
    mechanisms = [{ ionization_mechanism_id: 'm-br', ionization_mechanism: '[M+Br]-' }]
  })

  it('offers Undo, which promotes the archived head', async () => {
    const wrapper = await mountWith([ARCHIVED, RIVAL], EDIT)

    const undo = wrapper.find('[data-testid="manual-undo"]')
    expect(undo.exists()).toBe(true)
    await undo.trigger('click')
    await flushPromises()
    expect(curate.mock.calls).toEqual([
      [
        ROW.peak_assignment_id,
        { action: 'promote_alternative', alternative_index: 0, expected_formula: FORMULA }
      ]
    ])
  })

  it('names the isotope it was at, and its promise of an Undo holds', async () => {
    const wrapper = await mountWith([ARCHIVED, RIVAL], EDIT)

    expect(wrapper.find('.manual-note .note-text').text()).toBe(
      `Assigned by hand in place of ${FORMULA} at M+1`
    )
    expect(noteSentence(wrapper)).toContain(
      `in place of ${FORMULA} at M+1, which is now among the close alternatives. Undo puts it back`
    )
    expect(wrapper.find('[data-testid="manual-undo"]').exists()).toBe(true)
  })

  it('lists it with the readings of the row ion, not among the rivals', async () => {
    const wrapper = await mountWith([ARCHIVED, RIVAL], EDIT)

    expect(formulas(wrapper)).toEqual(['C10H18O4', `${FORMULA}at M+1`])
    expect(wrapper.findAll('.alt')[1].find('.alt-where').text()).toBe('at M+1')
    expect(summary(wrapper)).toMatch(/^1 rival · C10H18O4 fit 60%$/)
  })

  it('says there are no rivals where it is all there is', async () => {
    const wrapper = await mountWith([ARCHIVED], EDIT)

    expect(formulas(wrapper)).toEqual([`${FORMULA}at M+1`])
    expect(summary(wrapper)).toBe('No rivals')
  })

  // An archive that names no ion restates the row through any adduct, so it is
  // the row's own reading even where only the adduct moved: it says no isotope.
  it('names no isotope where the archive was at the row isotope', async () => {
    const archived = { ...ARCHIVED, isotope_label: 'M0', ion_formula: null }
    const wrapper = await mountWith([archived, RIVAL], { ...EDIT, previous: archived })

    expect(formulas(wrapper)).toEqual(['C10H18O4', FORMULA])
    expect(summary(wrapper)).toMatch(/^1 rival · /)
  })

  it('names the main peak where the archive was at it', async () => {
    const archived = { ...ARCHIVED, isotope_label: 'M0', ion_formula: null }
    focusedAssignment = { ...ROW, isotope_label: 'M+1' }
    detailRecord = {
      ...focusedAssignment,
      alternatives: [archived],
      provenance: { manual: { ...EDIT, previous: archived } }
    }
    const wrapper = await mountPane()

    expect(formulas(wrapper)).toEqual([`${FORMULA}at its main peak`])
  })

  // An undo entry of another formula is a rival as it always was.
  it('counts an undo entry of another formula among the rivals', async () => {
    const wrapper = await mountWith([RIVAL], {
      ...EDIT,
      previous_formula: 'C10H18O4',
      previous: RIVAL
    })

    expect(formulas(wrapper)).toEqual(['C10H18O4'])
    expect(summary(wrapper)).toMatch(/^1 rival · C10H18O4 fit 60%$/)
  })

  it('names no isotope on a rival at another isotope', async () => {
    const wrapper = await mountWith([ARCHIVED, { ...RIVAL, isotope_label: 'M+1' }], EDIT)

    expect(formulas(wrapper)).toEqual(['C10H18O4', `${FORMULA}at M+1`])
  })

  it('Use on its row sends the index the undo does', async () => {
    const wrapper = await mountWith([ARCHIVED, RIVAL], EDIT)

    await wrapper.findAll('.alt')[1].find('.alt-use').trigger('click')
    await flushPromises()
    expect(curate.mock.calls).toEqual([
      [
        ROW.peak_assignment_id,
        { action: 'promote_alternative', alternative_index: 0, expected_formula: FORMULA }
      ]
    ])
  })

  it("still drops an older run's own winner further down the list", async () => {
    const wrapper = await mountWith([ARCHIVED, OLD_WINNER, RIVAL], EDIT)

    expect(formulas(wrapper)).toEqual(['C10H18O4', `${FORMULA}at M+1`])
  })

  it('still drops an entry restating the row at the head of a row with no hand edit', async () => {
    focusedAssignment = { ...ROW, source: 'engine', manual_action: null }
    detailRecord = { ...focusedAssignment, alternatives: [ARCHIVED, RIVAL] }
    const wrapper = await mountPane()

    expect(formulas(wrapper)).toEqual(['C10H18O4'])
    expect(wrapper.find('[data-testid="manual-undo"]').exists()).toBe(false)
  })

  it('still drops it where the edit replaced another formula', async () => {
    const wrapper = await mountWith([ARCHIVED, RIVAL], {
      ...EDIT,
      previous_formula: 'C10H18O4',
      previous: RIVAL
    })

    expect(formulas(wrapper)).toEqual(['C10H18O4'])
  })
})

// A winner can be committed with no ionization mechanism at all: the untargeted
// stage writes one when the finder echoes a notation the mechanism map does not
// hold, and an imported run reaches the same state trivially, since an imported
// row may only ever have carried a formula. Override such a row and the winner
// it displaced - archived, and pushed to the head of the alternatives as the
// undo entry - is refused by the same 422 that refuses any adductless
// candidate. So the undo is not merely inconvenient here, it does not exist:
// re-searching assigns the formula under a real adduct, which is a new
// assignment, and the isotopologues this override unassigned are restored by
// compound AND mechanism, so they stay unassigned.
describe('PanePeakAssign an override whose previous winner named no adduct', () => {
  // `_previous_winner` drops the keys it has no value for, so an adductless
  // winner is archived without `ionization_mechanism_id` at all.
  const PREVIOUS = {
    assigned_formula: 'C6H12O6',
    ion_formula: 'C6H13O6+',
    fit_score: 0.55,
    tier: 'candidate',
    source: 'untargeted'
  }
  // An ordinary formula-only shortlist entry, further down the same list: it is
  // blocked for the same reason and re-searching really is its route.
  const SHORTLIST = { assigned_formula: 'C9H8', plausibility: 0.5, source: 'untargeted' }
  const CURATED = { ...assignment({ formula: 'C4H8N2O3', tier: 'candidate' }), source: 'manual' }

  /** The manual block of an override that displaced `previous`. */
  function override(demoted = [], previous = PREVIOUS) {
    return {
      manual: {
        action: 'promote_alternative',
        previous_formula: previous.assigned_formula,
        previous,
        demoted: demoted.map((entry, i) => ({
          peak_assignment_id: `pa-c${i}`,
          owner_formula: previous.assigned_formula,
          owner_ionization_mechanism_id: previous.ionization_mechanism_id ?? null,
          ...entry
        }))
      }
    }
  }

  const useButtons = (wrapper) => wrapper.findAll('.alt .alt-use:not(.blocked)')
  const blockedButtons = (wrapper) => wrapper.findAll('.alt .alt-use.blocked')

  beforeEach(() => {
    focusedAssignment = CURATED
    detailRecord = {
      ...CURATED,
      alternatives: [PREVIOUS, SHORTLIST],
      provenance: override([{}])
    }
  })

  it('offers no working undo - the archived winner is as unassignable as any', async () => {
    const wrapper = await mountPane()

    expect(useButtons(wrapper)).toHaveLength(0)
    expect(blockedButtons(wrapper)).toHaveLength(2)

    await blockedButtons(wrapper)[0].trigger('click')
    expect(curate).not.toHaveBeenCalled()
  })

  // The undo entry is not a candidate the finder listed, and searching again
  // does not put its family back - so it says what it cannot do and what the
  // search gives instead, rather than wearing the ordinary shortlist wording.
  it('says why the undo cannot be done here, and what the search gives instead', async () => {
    const wrapper = await mountPane()
    const reason = wrapper.vm.altTooltip(PREVIOUS, 0)

    expect(reason).toContain('Cannot be undone here')
    expect(reason).toContain('the assignment this replaced had no adduct recorded')
    expect(reason).toContain('as a new assignment')
    expect(reason).toContain('stay unassigned')
    expect(reason).not.toContain('Not assignable to this peak')
  })

  it('still points a shortlist candidate on the same list at the search', async () => {
    const wrapper = await mountPane()
    const reason = wrapper.vm.altTooltip(SHORTLIST, 1)

    expect(reason).toContain('Not assignable to this peak')
    expect(reason).toContain('Find other formulas for this peak searches wider than this shortlist')
    expect(reason).not.toContain('Cannot be undone here')
  })

  // The undo wording is earned by being the archived winner, not by sitting
  // first: on a row nobody has curated, the head is just the best runner-up.
  it('reads the head of an engine row as a shortlist candidate', async () => {
    focusedAssignment = assignment({ formula: 'C4H8N2O3', tier: 'candidate' })
    detailRecord = { ...focusedAssignment, alternatives: [PREVIOUS, SHORTLIST] }
    const wrapper = await mountPane()

    expect(wrapper.vm.altTooltip(PREVIOUS, 0)).toContain('Not assignable to this peak')
  })

  it('does not promise an undo the card cannot perform', async () => {
    const wrapper = await mountPane({ recordTooltips: true })
    const note = noteSentence(wrapper)

    expect(note).toContain('in place of C6H12O6')
    expect(note).toContain('cannot be put back by hand')
    expect(note).toContain('the 1 isotopologue unassigned with it stays unassigned')
    expect(note).not.toContain('Undo puts it back')
  })

  it('keeps the undo wording when the archived winner did name an adduct', async () => {
    const previous = { ...PREVIOUS, ionization_mechanism_id: 'im-h' }
    detailRecord = {
      ...CURATED,
      alternatives: [previous, SHORTLIST],
      provenance: override([{}], previous)
    }
    const wrapper = await mountPane({ recordTooltips: true })
    const note = noteSentence(wrapper)

    expect(note).toContain('Undo puts it back')
    expect(note).toContain('together with the 1 isotopologue ')
    expect(note).not.toContain('cannot be put back')
  })

  // Nothing archived at all: an override written before the archive existed, or
  // the detail fetch still in flight. Guessing "unassignable" there would put a
  // refusal on the common case, so the wording stays the ordinary one.
  // The measurement can find an adduct for the displaced winner as readily as
  // for any other formula, and letting it enable the control would be the card
  // contradicting its own note: the isotopologues this override cleared are put
  // back by compound AND adduct, and were archived with none, so an adduct
  // found now can never match. The undo stays refused, and stays explained.
  it('will not let a measurement turn the undo entry into a working control', async () => {
    focusedAssignment = CURATED
    detailRecord = {
      ...CURATED,
      alternatives: [PREVIOUS, SHORTLIST],
      provenance: override([{}])
    }
    altScoreRecords = [
      {
        alternative_index: 0,
        assigned_formula: PREVIOUS.assigned_formula,
        plausibility: 0.9,
        adducts_tried: 3,
        adducts_matched: 1,
        fit_score: 0.93,
        mz_error_ppm: 0.2,
        ionization_mechanism_id: 'im-nh4',
        ionization_mechanism: '[M+NH4]+',
        isotope_label: 'M0'
      }
    ]
    const wrapper = await mountPane({ recordTooltips: true })

    expect(useButtons(wrapper)).toHaveLength(0)
    expect(wrapper.vm.alternatives[0].scored).toBeNull()
    expect(wrapper.vm.altTooltip(wrapper.vm.alternatives[0], 0)).toContain('Cannot be undone here')
    // The note and the control still agree with each other.
    expect(noteSentence(wrapper)).toContain('cannot be put back by hand')
  })

  // The same measurement on an ordinary shortlist entry lower down is used
  // normally: it is the undo, not the measurement, that is impossible.
  it('still uses a measurement on an ordinary entry of the same list', async () => {
    focusedAssignment = CURATED
    detailRecord = {
      ...CURATED,
      alternatives: [PREVIOUS, SHORTLIST],
      provenance: override([{}])
    }
    altScoreRecords = [
      {
        alternative_index: 1,
        assigned_formula: SHORTLIST.assigned_formula,
        plausibility: 0.5,
        adducts_tried: 3,
        adducts_matched: 1,
        fit_score: 0.71,
        mz_error_ppm: -0.3,
        abundance_error: 0.01,
        ionization_mechanism_id: 'im-h',
        ionization_mechanism: '[M+H]+',
        ion_formula: 'C9H9+',
        isotope_label: 'M0'
      }
    ]
    const wrapper = await mountPane()

    expect(useButtons(wrapper)).toHaveLength(1)
    await useButtons(wrapper)[0].trigger('click')
    expect(curate).toHaveBeenCalledWith('pa-1', {
      action: 'set_assignment',
      assigned_formula: 'C9H8',
      ionization_mechanism_id: 'im-h',
      ion_formula: 'C9H9+',
      isotope_label: 'M0',
      fit_score: 0.71,
      mz_error_ppm: -0.3,
      abundance_error: 0.01
    })
  })

  it('assumes the ordinary undo when nothing was archived', async () => {
    detailRecord = {
      ...CURATED,
      provenance: { manual: { action: 'promote_alternative', previous_formula: 'C6H12O6' } }
    }
    const wrapper = await mountPane({ recordTooltips: true })

    expect(noteSentence(wrapper)).toContain('Undo puts it back')
  })
})

// The untargeted finder's shortlist reaches a row as formulas and chemical
// plausibilities only: the run does not measure them, because doing it for
// every peak of a sample is one isotope-envelope match per candidate. For a
// single peak it is cheap, so the inspector asks the server to measure them
// when it loads a row that has any - and an entry that comes back with an
// adduct is assignable, where before it was permanently dead weight.
describe('PanePeakAssign scoring the formula-only shortlist', () => {
  // One entry the run scored and two it did not, so the measurement's effect is
  // visible against a control that needed none.
  const SCORED_RIVAL = {
    assigned_formula: 'C7H16O5',
    ionization_mechanism_id: 'im-h',
    fit_score: 0.8,
    mz_error_ppm: 0.4,
    plausibility: 0.7,
    source: 'untargeted'
  }
  const SHORTLIST_A = { assigned_formula: 'C4H8N2O3', plausibility: 0.44, source: 'untargeted' }
  const SHORTLIST_B = { assigned_formula: 'C9H8', plausibility: 0.5, source: 'untargeted' }

  /** What the server returns for a formula it could place on the peak. */
  const measured = (formula, extra = {}) => ({
    alternative_index: 1,
    assigned_formula: formula,
    plausibility: 0.44,
    adducts_tried: 3,
    adducts_matched: 1,
    fit_score: 0.72,
    mz_error_ppm: -0.9,
    abundance_error: 0.05,
    evidence: 0.32,
    ionization_mechanism_id: 'im-nh4',
    ionization_mechanism: '[M+NH4]+',
    ion_formula: 'C4H12N3O3+',
    isotope_label: 'M0',
    ...extra
  })

  const useButtons = (wrapper) => wrapper.findAll('.alt .alt-use:not(.blocked)')
  const blockedButtons = (wrapper) => wrapper.findAll('.alt .alt-use.blocked')

  beforeEach(() => {
    focusedAssignment = { ...assignment({ formula: 'C6H12O6', tier: 'assigned' }) }
    detailRecord = {
      ...focusedAssignment,
      alternatives: [SCORED_RIVAL, SHORTLIST_A, SHORTLIST_B]
    }
  })

  it('asks for a measurement only when the row has something to measure', async () => {
    await mountPane()
    expect(loadAltScores).toHaveBeenCalledTimes(1)

    // A row whose every alternative already carries an adduct has nothing to
    // gain, and the call loads peaks and builds isotope envelopes - so it is
    // not made at all rather than made and discarded.
    loadAltScores.mockClear()
    detailRecord = { ...focusedAssignment, alternatives: [SCORED_RIVAL] }
    await mountPane()
    expect(loadAltScores).not.toHaveBeenCalled()
  })

  it('shows the measured fit and mass error on an entry that arrived with neither', async () => {
    altScoreRecords = [measured('C4H8N2O3')]
    const wrapper = await mountPane()
    const rows = wrapper.findAll('.alt')

    expect(rows[1].find('.s').text()).toContain('fit 72%')
    expect(rows[1].find('.s').text()).toContain(`${num.mzError.format(-0.9)} ppm`)
    // Untouched: the run measured this one, and its own numbers stand.
    expect(rows[0].find('.s').text()).toContain('fit 80%')
    // Not measured, so it still reads as the plausibility it arrived with.
    expect(rows[2].find('.s').text()).toContain('plaus')
  })

  it('names the adduct the measurement found, which the entry never carried', async () => {
    altScoreRecords = [measured('C4H8N2O3')]
    const wrapper = await mountPane()

    expect(wrapper.vm.altTooltip(wrapper.vm.alternatives[1], 1)).toContain('adduct: [M+NH4]+')
    // The rival came with its own ion formula and needs no such line.
    expect(wrapper.vm.altTooltip(wrapper.vm.alternatives[0], 0)).not.toContain('adduct:')
  })

  it('says it is measuring rather than reporting no fit while the call is out', async () => {
    scoringNow = true
    const wrapper = await mountPane()

    expect(wrapper.findAll('.alt')[1].find('.s').text()).toContain('measuring')
    expect(wrapper.vm.altTooltip(wrapper.vm.alternatives[1], 1)).toContain('measuring')
    // The control is still disabled, but for a reason that will pass.
    expect(blockedButtons(wrapper)).toHaveLength(2)
    expect(wrapper.vm.noAdductHint(wrapper.vm.alternatives[1], 1)).toContain(
      'Measuring this formula against the peak'
    )
  })

  // A measured entry names both halves of an assignment, so the control the
  // card used to disable permanently now works.
  it('turns a measured entry into one that can be committed', async () => {
    altScoreRecords = [measured('C4H8N2O3')]
    const wrapper = await mountPane()

    expect(useButtons(wrapper)).toHaveLength(2)
    expect(blockedButtons(wrapper)).toHaveLength(1)
  })

  // The numbers are session data - measured per request, never written onto the
  // run's rows - so they are declared to the server rather than promoted out of
  // a stored list the server would read them from.
  it('commits a measured entry as a composition search, not as a stored runner-up', async () => {
    altScoreRecords = [measured('C4H8N2O3')]
    const wrapper = await mountPane()

    await useButtons(wrapper)[1].trigger('click')

    expect(curate).toHaveBeenCalledWith('pa-1', {
      action: 'set_assignment',
      assigned_formula: 'C4H8N2O3',
      ionization_mechanism_id: 'im-nh4',
      ion_formula: 'C4H12N3O3+',
      isotope_label: 'M0',
      fit_score: 0.72,
      mz_error_ppm: -0.9,
      abundance_error: 0.05
    })
  })

  // An entry the run scored still goes the other way: its numbers and its
  // adduct are on the stored row, so nothing about that request is the
  // client's word.
  it('still promotes a run-scored rival out of the stored list', async () => {
    altScoreRecords = [measured('C4H8N2O3')]
    const wrapper = await mountPane()

    await useButtons(wrapper)[0].trigger('click')

    expect(curate).toHaveBeenCalledWith('pa-1', {
      action: 'promote_alternative',
      alternative_index: 0,
      expected_formula: 'C7H16O5'
    })
  })

  // Measured and placed on this peak by nothing: the honest answer is the
  // server's own, which can tell this apart from a sample with no adducts at
  // all and from a formula that will not make an ion.
  it('gives the measurement its own reason when no adduct reaches the peak', async () => {
    altScoreRecords = [
      {
        alternative_index: 1,
        assigned_formula: 'C4H8N2O3',
        plausibility: 0.44,
        adducts_tried: 3,
        blocked_reason:
          "None of this sample's 3 adducts put this formula on this peak within the " +
          "matcher's mass tolerance, so there is no measured fit to show and nothing " +
          'to assign it under.'
      }
    ]
    const wrapper = await mountPane()
    const reason = wrapper.vm.noAdductHint(wrapper.vm.alternatives[1], 1)

    expect(reason).toContain('None of this sample')
    expect(reason).toContain('Find other formulas for this peak searches wider than this shortlist')
    expect(blockedButtons(wrapper)).toHaveLength(2)
  })

  // The rendered list is filtered and the server indexes the stored one, so
  // position is not a safe join between them.
  it('matches a measurement to its entry by formula, not by position', async () => {
    altScoreRecords = [measured('C9H8', { alternative_index: 0 })]
    const wrapper = await mountPane()

    expect(wrapper.vm.alternatives[1].scored).toBeNull()
    expect(wrapper.vm.alternatives[2].scored).toMatchObject({ assigned_formula: 'C9H8' })
    expect(wrapper.findAll('.alt')[2].find('.s').text()).toContain('fit 72%')
  })
})

describe('PanePeakAssign batch-level verdict overlay', () => {
  const ANCHOR_VERDICT = {
    batch_peak_verification_id: 'bv1',
    batch_peak_id: 'bp-1',
    sample_peak_id: 'p-1',
    assigned_formula: 'C10H12',
    ionization_mechanism_id: null,
    verdict: 'confirmed',
    evidence_level: 'pattern',
    verified_by: 3,
    verified_utc: '2026-09-04T10:00:00Z'
  }

  afterEach(() => {
    anchorVerdictRecord = null
  })

  it('shows a batch-level verdict as borrowed when the peak has none of its own', async () => {
    focusedAssignment = assignment({ formula: 'C10H12', tier: 'assigned' })
    anchorVerdictRecord = ANCHOR_VERDICT
    const wrapper = await mountPane()

    const pill = wrapper.find('.anchor-verdict')
    expect(pill.exists()).toBe(true)
    expect(pill.text()).toContain('Confirmed at batch level')
    expect(pill.text()).toContain('A verdict recorded here applies to this sample only')
    // The verdict's own icon with the batch's mark at its corner: borrowed,
    // and known, so never drawn dashed.
    expect(pill.find('.ph-check-circle').exists()).toBe(true)
    expect(pill.find('[data-testid="batch-mark"]').classes()).toContain('pi-hashtag')
    expect(wrapper.vm.anchorVerdictTooltip).toContain('Batch-level verdict on C10H12, by user #3')
    // The form still offers the exception.
    expect(wrapper.vm.showVerifyForm).toBe(true)
    expect(wrapper.text()).toContain('Confirm')
  })

  it("lets the peak's own verdict win, and hands the disagreement to its badge", async () => {
    focusedAssignment = assignment({ formula: 'C10H12', tier: 'assigned' })
    verdictRecord = VERDICT
    anchorVerdictRecord = { ...ANCHOR_VERDICT, verdict: 'rejected' }
    const wrapper = await mountPane()

    expect(wrapper.find('.anchor-verdict').exists()).toBe(false)
    expect(wrapper.find('.verdict-badge').exists()).toBe(true)
    expect(wrapper.vm.anchorConflict).toEqual(anchorVerdictRecord)
  })

  it('names no disagreement when the two agree', async () => {
    focusedAssignment = assignment({ formula: 'C10H12', tier: 'assigned' })
    verdictRecord = VERDICT
    anchorVerdictRecord = ANCHOR_VERDICT
    const wrapper = await mountPane()

    expect(wrapper.vm.anchorConflict).toBeNull()
  })

  it('shows nothing borrowed when no batch-level verdict reaches the peak', async () => {
    focusedAssignment = assignment({ formula: 'C10H12', tier: 'assigned' })
    const wrapper = await mountPane()

    expect(wrapper.find('.anchor-verdict').exists()).toBe(false)
  })
})

describe('PanePeakAssign batch curation on a derived row', () => {
  // What member_detail serves for a derived row: the anchor's other identity,
  // naming its registry index.
  const DERIVED_ALTERNATIVES = [
    {
      assigned_formula: 'C7H14O7',
      ion_formula: 'C7H15O7+',
      ionization_mechanism_id: 'm1',
      source: 'batch',
      evidence_share: 0.2,
      n_members: 1,
      candidate: 1
    }
  ]

  beforeEach(() => {
    runRecord = { engine: 'batch' }
    focusedAssignment = {
      ...assignment({ formula: 'C6H12O6', tier: 'assigned' }),
      batch_peak_id: 'bp-1'
    }
    detailRecord = {
      ...focusedAssignment,
      alternatives: DERIVED_ALTERNATIVES,
      provenance: { batch_peak: { consensus_formula: 'C6H12O6' } }
    }
    batchCurate.mockReset()
    batchRelease.mockReset()
    batchCurate.mockResolvedValue(null)
    batchRelease.mockResolvedValue(null)
  })

  const settle = async (wrapper) => {
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()
  }

  it('offers use this on a derived row and pins the identity on the batch peak', async () => {
    const wrapper = await mountPane()

    const buttons = wrapper.findAll('.alt .alt-use:not(.blocked)')
    expect(buttons).toHaveLength(1)
    expect(wrapper.text()).toContain('pins the identity on the batch peak')

    await buttons[0].trigger('click')
    await settle(wrapper)

    // The guard is the consensus the card shows, and the candidate is the
    // registry index the alternative carries.
    expect(batchCurate).toHaveBeenCalledWith({
      batch_peak_id: 'bp-1',
      candidate: 1,
      expected_formula: 'C6H12O6',
      // The sample it was measured on, so the pin records that measurement.
      sample_item_id: 'si-1'
    })
  })

  // Step 3.4c: the identity is measured on this sample before it is pinned.
  const MEASURED = {
    batch_peak_id: 'bp-1',
    sample_item_id: 'si-1',
    sample_peak_id: 'p-1',
    candidate: 1,
    assigned_formula: 'C7H14O7',
    plausibility: 0.7,
    fit_score: 0.81,
    evidence: 0.567,
    tier: 'candidate',
    mz_error_ppm: 0.9,
    lines: [
      { isotope_label: 'M0', sample_peak_id: 'p-1' },
      { isotope_label: 'M+1', sample_peak_id: 'p-2' },
      { isotope_label: 'M+2', sample_peak_id: null }
    ],
    lines_found: 2,
    takes_member: true,
    blocked_reason: null,
    current: { assigned_formula: 'C6H12O6', fit_score: 0.95, evidence: 0.9, tier: 'assigned' }
  }

  it('asks for each alternative to be measured on this sample', async () => {
    focusedAssignment.sample_item_id = 'si-1'
    await mountPane()
    await flushPromises()

    expect(loadCandidateMeasure).toHaveBeenCalledTimes(1)
    expect(loadCandidateMeasure).toHaveBeenCalledWith('sb-1', focusedAssignment, 1)
  })

  it('measures nothing on a run-backed row', async () => {
    runRecord = { engine: 'mascope' }
    await mountPane()
    await flushPromises()

    expect(loadCandidateMeasure).not.toHaveBeenCalled()
  })

  it('shows the fit, tier and lines the pin would write, beside the current reading', async () => {
    candidateMeasures.set('pa-1#1', MEASURED)
    const wrapper = await mountPane({ recordTooltips: true })

    const alt = wrapper.find('.alt')
    expect(alt.find('.s').text()).toMatch(/fit 81%\s*·\s*0\.90 ppm\s*·\s*candidate$/)
    const tooltip = alt.attributes('data-tooltip')
    expect(tooltip).toContain('fit: 81%')
    expect(tooltip).toContain('plausibility: 70%')
    expect(tooltip).toContain('evidence: 57%')
    expect(tooltip).toContain('tier if pinned: Candidate')
    expect(tooltip).toContain('lines in this spectrum: 2 of 3 lines (M0, M+1)')
    expect(tooltip).toContain('this sample now: C6H12O6, fit 95%, evidence 90%, assigned')
    expect(wrapper.text()).toContain(
      'beside the current one: C6H12O6, fit 95%, evidence 90%, assigned'
    )
  })

  it('says so when the pin would not reach this sample', async () => {
    candidateMeasures.set('pa-1#1', {
      ...MEASURED,
      fit_score: null,
      evidence: null,
      tier: null,
      mz_error_ppm: null,
      takes_member: false,
      blocked_reason: "the ion's envelope does not reach this sample's peak"
    })
    const wrapper = await mountPane({ recordTooltips: true })

    const alt = wrapper.find('.alt')
    expect(alt.find('.alt-unreached').text()).toBe('not reached here')
    const tooltip = alt.attributes('data-tooltip')
    expect(tooltip).toContain('fit: — none on this peak')
    expect(tooltip).toContain("if pinned: the ion's envelope does not reach this sample's peak")
    expect(tooltip).not.toContain('tier if pinned')
  })

  it('reads measuring while the measurement is in flight', async () => {
    candidateMeasuring.add('pa-1#1')
    const wrapper = await mountPane({ recordTooltips: true })

    expect(wrapper.find('.alt .scoring').text()).toContain('measuring')
    expect(wrapper.find('.alt').attributes('data-tooltip')).toContain('— measuring')
  })

  it('shows on the pin what was measured before it', async () => {
    detailRecord.provenance.manual = {
      action: 'promote_identity',
      candidate: 1,
      formula: 'C7H14O7',
      previous: { consensus_formula: 'C6H12O6' },
      measured: MEASURED
    }
    const wrapper = await mountPane({ recordTooltips: true })

    expect(wrapper.find('[data-testid="batch-pin-note"]').attributes('data-tooltip')).toContain(
      'Measured before the pin: fit 81%, candidate, 2 of 3 lines.'
    )
  })

  it('shows the batch curation note and releases it from there', async () => {
    detailRecord.provenance.manual = {
      action: 'promote_identity',
      candidate: 1,
      formula: 'C7H14O7',
      previous: { consensus_formula: 'C6H12O6' }
    }
    const wrapper = await mountPane({ recordTooltips: true })

    // One line, its whole sentence on hover.
    const note = wrapper.find('.manual-note')
    expect(note.exists()).toBe(true)
    expect(note.find('.note-text').text()).toBe('Curated for the batch in place of C6H12O6')
    expect(note.attributes('data-tooltip')).toContain('Curated by hand for the whole batch')
    expect(note.attributes('data-tooltip')).toContain('in place of C6H12O6')

    await note.find('.release-link').trigger('click')
    await settle(wrapper)
    expect(batchRelease).toHaveBeenCalledWith({ batch_peak_id: 'bp-1' })
  })

  it('reads a pin on a run-backed row as nothing of its own', async () => {
    runRecord = { engine: 'mascope' }
    detailRecord.provenance.manual = { action: 'promote_identity', formula: 'C7H14O7' }
    const wrapper = await mountPane()

    expect(wrapper.text()).not.toContain('Curated by hand for the whole batch')
  })
})

// The isotopologue table labels each line by how it differs from the family's M0.
// A labelled reagent's atom is bracketed like any substituted isotope, so for the
// 15N-nitrate ion C9H16O7^N- the M0 is [15N]C9H16O7-, and the only line without
// a bracket, C9H16NO7-, is the reagent's unlabelled remainder one mass unit
// below it. Read off the brackets alone, that remainder was the "M0" and the M0
// was "[15N]"; the ion formula on the rows says which brackets are labels.
describe('PanePeakAssign isotopologue labels', () => {
  const ION = 'C9H16O7^N-'

  /** A labelled family as the engine commits it: every row names its ion. */
  function labelledFamily() {
    const m0 = {
      ...assignment({ formula: 'C9H16O4', tier: 'assigned', mz: 251.0903 }),
      ion_formula: ION,
      isotope_label: 'M0',
      isotope_formula: '[15N]C9H16O7-'
    }
    const line = (id, mz, label, formula) => ({
      ...isotopologue(m0),
      peak_assignment_id: id,
      sample_peak_id: `p-${id}`,
      sample_peak_mz: mz,
      isotope_label: label,
      isotope_formula: formula
    })
    return [
      line('pa-rem', 250.0932, 'M-1', 'C9H16NO7-'),
      m0,
      line('pa-13c', 252.0936, 'M+1', '[13C][15N]C8H16O7-')
    ]
  }

  const labels = (wrapper) =>
    wrapper.findAll('.isotopologues .iso-label').map((cell) => cell.text())

  it('counts a labelled family from its labelled line, the remainder at 14N', async () => {
    familyRows = labelledFamily()
    focusedAssignment = familyRows[1]
    const wrapper = await mountPane()

    expect(labels(wrapper)).toEqual(['[14N]', 'M0', '[13C]'])
  })

  // An imported run need not repeat the ion formula on every isotopologue.
  it("reads a row that names no ion through its M0's", async () => {
    familyRows = labelledFamily().map((row) =>
      row.role === 'iso_child' ? { ...row, ion_formula: null } : row
    )
    focusedAssignment = familyRows[1]
    const wrapper = await mountPane()

    expect(labels(wrapper)).toEqual(['[14N]', 'M0', '[13C]'])
  })

  // A derived family's formulas come from the measurement, which names the ion
  // it measured; the rows themselves may name none.
  it("reads a derived family's measured formulas through the measured ion", async () => {
    runRecord = { engine: 'batch' }
    const [remainder, m0] = labelledFamily().map((row) => ({
      ...row,
      ion_formula: null,
      isotope_label: null,
      isotope_formula: null
    }))
    familyRows = [remainder, m0]
    focusedAssignment = m0
    evidenceKey = m0.peak_assignment_id
    evidenceRecord = {
      peak_assignment_id: m0.peak_assignment_id,
      sample_peak_id: m0.sample_peak_id,
      ion_formula: ION,
      isotopologues: [
        { isotope_label: 'M-1', isotope_formula: 'C9H16NO7-', sample_peak_id: 'p-pa-rem' },
        { isotope_label: 'M0', isotope_formula: '[15N]C9H16O7-', sample_peak_id: 'p-1' }
      ]
    }
    const wrapper = await mountPane()

    expect(labels(wrapper)).toEqual(['[14N]', 'M0'])
  })

  // A line assigned by hand stores its isotope formula as its ion, which names
  // no label: it counts from the M0's ion (mascope#3781).
  it('counts a hand line from its M0, not from the ion it stores', async () => {
    familyRows = labelledFamily().map((row) =>
      row.role === 'iso_child'
        ? { ...row, source: 'manual', ion_formula: row.isotope_formula }
        : row
    )
    focusedAssignment = familyRows[1]
    const wrapper = await mountPane()

    expect(labels(wrapper)).toEqual(['[14N]', 'M0', '[13C]'])
  })

  // With no M0 in the run its formula through its mechanism names the label.
  it.each([
    ['C9H16NO7-', '[14N]'],
    ['[13C][15N]C8H16O7-', '[13C]']
  ])('counts a hand line %s with no M0 through its mechanism as %s', async (isotope, label) => {
    mechanisms = [{ ionization_mechanism_id: 'mech-n15', ionization_mechanism: '[M+^NO3]-' }]
    const hand = {
      ...assignment({ formula: 'C9H16O4', tier: 'candidate', mz: 250.0932 }),
      role: 'iso_child',
      source: 'manual',
      owner_peak_assignment_id: null,
      ionization_mechanism_id: 'mech-n15',
      isotope_label: 'M-1',
      isotope_formula: isotope,
      ion_formula: isotope
    }
    familyRows = [hand]
    focusedAssignment = hand
    const wrapper = await mountPane()

    expect(labels(wrapper)).toEqual([label])
  })

  it('reads an unlabelled 13C line as [13C], whichever ion it stores', async () => {
    const m0 = {
      ...assignment({ formula: 'C6H12O6', tier: 'assigned', mz: 181.0707 }),
      ion_formula: 'C6H13O6+',
      isotope_label: 'M0',
      isotope_formula: 'C6H13O6+'
    }
    const line = (id, ion) => ({
      ...isotopologue(m0),
      peak_assignment_id: id,
      sample_peak_id: `p-${id}`,
      isotope_formula: '[13C]C5H13O6+',
      ion_formula: ion
    })
    familyRows = [m0, line('pa-run', 'C6H13O6+'), line('pa-hand', '[13C]C5H13O6+')]
    focusedAssignment = m0
    const wrapper = await mountPane()

    expect(labels(wrapper)).toEqual(['M0', '[13C]', '[13C]'])
  })

  it('keeps the brackets of an unlabelled family', async () => {
    const m0 = {
      ...assignment({ formula: 'CHBr3', tier: 'assigned', mz: 328.6817 }),
      ion_formula: 'CHBr4-',
      isotope_formula: 'CHBr4-'
    }
    familyRows = [
      m0,
      {
        ...isotopologue(m0),
        sample_peak_mz: 332.6776,
        isotope_label: 'M+4',
        isotope_formula: '[81Br]2CHBr2-'
      }
    ]
    focusedAssignment = m0
    const wrapper = await mountPane()

    expect(labels(wrapper)).toEqual(['M0', '[81Br]2'])
  })
})

describe('PanePeakAssign on-demand evidence for a derived row', () => {
  const derivedM0 = () => ({
    ...assignment({ formula: 'C6H12O6', tier: 'assigned' }),
    peak_assignment_id: 'fold-bp-1',
    batch_peak_id: 'bp-1'
  })
  const derivedChild = (m0) => ({
    ...isotopologue(m0),
    peak_assignment_id: 'fold-bp-2',
    isotope_label: null
  })
  // The measurement, keyed by the M0's derived id: the family's errors by peak.
  const MEASURED = {
    peak_assignment_id: 'fold-bp-1',
    sample_peak_id: 'p-1',
    assigned_formula: 'C6H12O6',
    fit_score: 0.9,
    measured_fit_score: 0.85,
    plausibility: 0.8,
    evidence: 0.72,
    mz_error_ppm: 0.4,
    abundance_error: 0.02,
    blocked_reason: null,
    isotopologues: [
      {
        isotope_label: 'M0',
        sample_peak_id: 'p-1',
        mz_error_ppm: 0.4,
        abundance_error: 0.02,
        relative_abundance: 1
      },
      {
        isotope_label: 'M+1',
        sample_peak_id: 'p-2',
        mz_error_ppm: 1.1,
        abundance_error: -0.05,
        relative_abundance: 0.066
      }
    ]
  }

  beforeEach(() => {
    runRecord = { engine: 'batch' }
    loadEvidence.mockClear()
  })

  // A derived row reads like a run's: the row a run fills is there, with a dash
  // that says why the ledger has none, so the card keeps its shape whether the
  // sample has a run of its own or is served from the batch ledger. The
  // probability the ledger recorded is not shown, as a run's is not.
  it('keeps the confidence row, and no probability, on a ledger-served row', async () => {
    focusedAssignment = { ...derivedM0(), p_correct: 0.87, source: 'database' }
    const wrapper = await mountPane({ recordTooltips: true })

    const confidence = wrapper.find('[data-testid="tile-confidence"]')
    expect(wrapper.text()).not.toContain('P(correct)')
    expect(wrapper.find('[data-testid="measurements"]').text()).not.toContain('87')
    expect(confidence.find('.tile-value').text()).toBe('—')
    expect(confidence.find('.tile-value').attributes('data-tooltip')).toMatch(/assignment run/)
    expect(confidence.find('.tile-caption').text()).toMatch(/batch ledger/)
  })

  // The isotopologue table is where the focused peak's m/z is read, so it is
  // there for a lone M0 too - the same place whether or not the pattern has
  // more peaks - and on a run's own row as much as on a derived one.
  it('lists a lone M0 in the isotopologue table', async () => {
    runRecord = null
    focusedAssignment = assignment({ formula: 'C6H12O6', tier: 'assigned' })
    const wrapper = await mountPane()

    const rows = wrapper.findAll('.isotopologues .iso-row')
    expect(rows).toHaveLength(1)
    expect(rows[0].text()).toContain(num.mz.format(200.12345))
  })

  it('measures a derived row through its M0 and fills what a run would have stored', async () => {
    const m0 = derivedM0()
    focusedAssignment = m0
    familyRows = [m0, derivedChild(m0)]
    evidenceKey = 'fold-bp-1'
    evidenceRecord = MEASURED
    const wrapper = await mountPane()

    expect(loadEvidence).toHaveBeenCalledWith(
      expect.objectContaining({ peak_assignment_id: 'fold-bp-1' })
    )
    const grid = wrapper.find('[data-testid="measurements"]').text()
    expect(wrapper.find('[data-testid="tile-mass"]').text()).toContain(
      `${num.mzError.format(0.4)} ppm`
    )
    expect(wrapper.find('[data-testid="product-line"]').text()).toContain('plausibility')
    expect(wrapper.find('[data-testid="evidence-bar"]').exists()).toBe(true)
    expect(grid).not.toMatch(/measuring/i)

    const rows = wrapper.findAll('.iso-row').map((row) => row.text())
    expect(rows).toHaveLength(2)
    expect(rows[1]).toContain('M+1')
    expect(rows[1]).toContain(num.mzError.format(1.1))
  })

  it('measures an isotopologue through the M0 it belongs to and shows its own error', async () => {
    const m0 = derivedM0()
    const child = derivedChild(m0)
    focusedAssignment = child
    familyRows = [m0, child]
    evidenceKey = 'fold-bp-1'
    evidenceRecord = MEASURED
    const wrapper = await mountPane()

    expect(loadEvidence).toHaveBeenCalledWith(
      expect.objectContaining({ peak_assignment_id: 'fold-bp-1' })
    )
    const grid = wrapper.find('[data-testid="tile-mass"]').text()
    expect(grid).toContain(num.mzError.format(1.1))
    // The row names no isotope of its own; the measurement labels it.
    expect(wrapper.find('[data-testid="ion-line"]').text()).toContain('M+1')
  })

  it('asks nothing for a run of its own, whose rows carry their numbers', async () => {
    runRecord = { engine: 'mascope' }
    focusedAssignment = assignment({ formula: 'C6H12O6', tier: 'assigned' })
    await mountPane()

    expect(loadEvidence).not.toHaveBeenCalled()
  })

  // A run's rows carry no predicted abundance; the column is recovered from the
  // stored errors relative to the M0 and read as a fraction of the family's most
  // abundant isotopologue, as an isotope table gives it - so a bromine-rich ion,
  // whose M0 is the lightest peak and not the tallest, tops out at 100 % rather
  // than reading 290 % on its M+2.
  it("reads a run's abundances as fractions of the family's tallest isotopologue", async () => {
    runRecord = null
    const m0 = { ...assignment({ formula: 'Br2', tier: 'assigned' }), sample_peak_intensity: 100 }
    const child = {
      ...isotopologue(m0),
      sample_peak_mz: m0.sample_peak_mz + 1.9979,
      sample_peak_intensity: 290,
      abundance_error: 0,
      isotope_label: 'M+2'
    }
    focusedAssignment = m0
    familyRows = [m0, child]
    const wrapper = await mountPane()

    expect(wrapper.findAll('.isotopologues .iso-rel').map((cell) => cell.text())).toEqual([
      '34.5%',
      '100%'
    ])
  })

  it('says it is measuring while the request is in flight, and why when nothing could be', async () => {
    focusedAssignment = derivedM0()
    evidenceKey = 'fold-bp-1'
    measuringNow = true
    let wrapper = await mountPane()
    expect(wrapper.find('[data-testid="measurements"]').text()).toMatch(/measuring/i)

    measuringNow = false
    evidenceRecord = {
      ...MEASURED,
      mz_error_ppm: null,
      blocked_reason: 'the ion did not land on this peak'
    }
    wrapper = await mountPane()
    expect(wrapper.find('[data-testid="measurements"]').text()).toContain(
      'the ion did not land on this peak'
    )
  })

  // The pattern was measured but nothing predicted paired with the family's
  // main peak: not a failed measurement - the other members keep their
  // numbers - so the card says which prediction came nearest, under its own
  // heading rather than "not measured".
  it('reports a main peak nothing paired with, without calling the measurement failed', async () => {
    focusedAssignment = derivedM0()
    evidenceKey = 'fold-bp-1'
    evidenceRecord = {
      ...MEASURED,
      mz_error_ppm: null,
      abundance_error: null,
      main_peak_note:
        "the family's main peak at m/z 238.7537 matched none of the ion's predicted " +
        "isotopologues within the sample's m/z window; the nearest, M+2 predicted at " +
        'm/z 238.7537, lies 0.1 ppm away and paired with no peak'
    }
    const wrapper = await mountPane()

    const grid = wrapper.find('[data-testid="measurements"]').text()
    expect(grid).toMatch(/main peak/i)
    expect(grid).toContain('M+2 predicted at m/z 238.7537')
    expect(grid).not.toMatch(/not measured/i)
  })
})

// The lines of the M0's predicted envelope its run asked the spectrum for and
// did not find there (step 3.4e), listed under the found lines with their
// predicted m/z and share. They are read off the M0's own record, which for a
// focused isotopologue is fetched like the focused row's.
describe('PanePeakAssign lines the run did not find', () => {
  // C6H12O6 through bromide: its 81Br line, 97 % of its own, is not in the
  // spectrum; its 13C line was found and committed.
  const envelope = (lines) => ({ predicted_envelope: { snr: 100, asks_share: 0.03, lines } })
  const BR81 = {
    line: '81Br',
    predicted_mz: 260.98023,
    predicted_share: 0.9728,
    expected_snr: 97.28,
    state: 'absent'
  }
  const C13 = {
    line: '13C',
    predicted_mz: 259.98563,
    predicted_share: 0.0654,
    state: 'found',
    peak_id: 'p-2'
  }

  function bromide() {
    const m0 = {
      ...assignment({ formula: 'C6H12O6', tier: 'candidate', mz: 258.98227, intensity: 1000 }),
      ion_formula: 'C6H12O6Br-'
    }
    const child = {
      ...isotopologue(m0),
      sample_peak_mz: 259.98563,
      sample_peak_intensity: 65.4,
      abundance_error: 0,
      isotope_label: '13C'
    }
    return { m0, child }
  }

  it('lists a line that was not found under the found ones', async () => {
    const { m0, child } = bromide()
    focusedAssignment = m0
    familyRows = [m0, child]
    detailRecord = { provenance: envelope([C13, BR81]) }
    const wrapper = await mountPane()

    const rows = wrapper.findAll('.isotopologues .iso-row')
    expect(rows).toHaveLength(3)
    const missing = wrapper.findAll('[data-testid="iso-missing"]')
    expect(missing).toHaveLength(1)
    expect(missing[0].classes()).toContain('missing')
    expect(missing[0].text()).toContain('[81Br]')
    expect(missing[0].text()).toContain(num.mz.format(260.98023))
    expect(missing[0].text()).toContain('not found')
    // The 13C line is the family's own row, not listed twice.
    expect(rows[2].text()).toContain('not found')
    expect(rows[1].text()).not.toContain('not found')
  })

  it("reads a missing line's share on the column's scale, and counts it in the scale", async () => {
    // A dibromide's M+2 is twice its own line: missing, it is still the most
    // abundant line, and the M0 reads as half of it.
    const m0 = {
      ...assignment({ formula: 'CH2Br2', tier: 'candidate', intensity: 100 }),
      ion_formula: 'CH2Br3-'
    }
    focusedAssignment = m0
    familyRows = [m0]
    detailRecord = {
      provenance: envelope([{ ...BR81, line: '81Br', predicted_share: 1.95 }])
    }
    const wrapper = await mountPane()

    expect(wrapper.findAll('.isotopologues .iso-rel').map((cell) => cell.text())).toEqual([
      '51.3%',
      '100%'
    ])
  })

  it('says a line only an artifact sat on was not tested', async () => {
    const { m0, child } = bromide()
    focusedAssignment = m0
    familyRows = [m0, child]
    detailRecord = {
      provenance: envelope([C13, { ...BR81, state: 'untestable', untestable: 'artifact' }])
    }
    const wrapper = await mountPane({ recordTooltips: true })

    const missing = wrapper.find('[data-testid="iso-missing"]')
    expect(missing.text()).toContain('not tested')
    expect(missing.attributes('data-tooltip')).toContain("only an artifact's peak")
  })

  it('names the reading whose isotope line a line not tested sat on (MAS-1518)', async () => {
    const { m0, child } = bromide()
    focusedAssignment = m0
    familyRows = [m0, child]
    detailRecord = {
      provenance: envelope([
        C13,
        {
          ...BR81,
          state: 'untestable',
          untestable: 'owner_line',
          peak_id: 'p-9',
          owner: 'C6H18O3Si3',
          owner_line: '30Si'
        }
      ])
    }
    const wrapper = await mountPane({ recordTooltips: true })

    const missing = wrapper.find('[data-testid="iso-missing"]')
    expect(missing.text()).toContain('not tested')
    expect(missing.find('[data-testid="iso-owner"]').text()).toBe("C6H18O3Si3's 30Si line")
    expect(missing.attributes('data-tooltip')).toContain("is C6H18O3Si3's 30Si line")
    // Not also listed as found on another reading's peak.
    expect(wrapper.findAll('[data-testid="iso-elsewhere"]')).toHaveLength(0)
  })

  it('names no owner on a line not tested for another reason', async () => {
    const { m0, child } = bromide()
    focusedAssignment = m0
    familyRows = [m0, child]
    detailRecord = {
      provenance: envelope([C13, { ...BR81, state: 'untestable', untestable: 'artifact' }])
    }
    const wrapper = await mountPane()
    expect(wrapper.find('[data-testid="iso-owner"]').exists()).toBe(false)
  })

  it('says on hover what a line not found does to the row', async () => {
    const { m0, child } = bromide()
    focusedAssignment = m0
    familyRows = [m0, child]
    detailRecord = { provenance: envelope([C13, BR81]) }
    const wrapper = await mountPane({ recordTooltips: true })

    const tip = wrapper.find('[data-testid="iso-missing"]').attributes('data-tooltip')
    expect(tip).toContain('no peak sits within')
    expect(tip).toContain("at this peak's signal-to-noise")
    expect(tip).toContain('keeps the row at candidate at most')
  })

  it('names the share the run asked from on a peak with no signal-to-noise', async () => {
    const { m0, child } = bromide()
    focusedAssignment = m0
    familyRows = [m0, child]
    const { expected_snr: _, ...unscored } = BR81
    detailRecord = {
      provenance: { predicted_envelope: { snr: null, asks_share: 0.1, lines: [C13, unscored] } }
    }
    const wrapper = await mountPane({ recordTooltips: true })

    const tip = wrapper.find('[data-testid="iso-missing"]').attributes('data-tooltip')
    expect(tip).toContain('every isotope from 10% of M0')
    expect(tip).not.toContain("this peak's signal-to-noise")
  })

  it("reads the M0's record when one of its isotopologues is focused", async () => {
    const { m0, child } = bromide()
    focusedAssignment = child
    familyRows = [m0, child]
    detailRecord = {
      provenance: {
        tier_reasons: [{ rule: 'inherited_from_owner', detail: 'follows', caps: true }]
      }
    }
    otherDetails.set(m0.peak_assignment_id, { provenance: envelope([C13, BR81]) })
    const wrapper = await mountPane()

    expect(loadDetail).toHaveBeenCalledWith(m0)
    expect(wrapper.findAll('[data-testid="iso-missing"]')).toHaveLength(1)
  })

  it('reads a row that carries its own provenance, from before the slim ledger', async () => {
    const { m0, child } = bromide()
    focusedAssignment = { ...m0, provenance: envelope([C13, BR81]) }
    familyRows = [focusedAssignment, child]
    const wrapper = await mountPane()

    expect(wrapper.findAll('[data-testid="iso-missing"]')).toHaveLength(1)
  })

  it('lists nothing for a row whose run asked the spectrum nothing', async () => {
    const { m0, child } = bromide()
    focusedAssignment = m0
    familyRows = [m0, child]
    detailRecord = { provenance: { tier_reasons: [] } }
    const wrapper = await mountPane()

    expect(wrapper.findAll('[data-testid="iso-missing"]')).toHaveLength(0)
    expect(wrapper.findAll('.isotopologues .iso-row')).toHaveLength(2)
  })

  // MAS-1341: every line has an outcome and its reason - found, not found, or
  // not asked, the last named by the gate since the record does not list it.
  it('states each line its outcome and reason: found, not found and not asked', async () => {
    const { m0, child } = bromide()
    focusedAssignment = m0
    familyRows = [m0, child]
    detailRecord = {
      provenance: {
        predicted_envelope: {
          snr: 100,
          detect_snr: 3,
          asks_share: 0.03,
          lines: [{ ...C13, expected_snr: 6.54 }, BR81]
        }
      }
    }
    const wrapper = await mountPane({ recordTooltips: true })

    const rows = wrapper.findAll('.isotopologues .iso-row')
    // The M0 is the line the others are asked against: it has no outcome
    expect(rows[0].attributes('data-tooltip')).not.toContain('Found')
    expect(rows[1].attributes('data-tooltip')).toContain(
      'Found. Asked: predicted at 6.5% of M0, expected signal-to-noise 6.5; the SNR threshold is 3.'
    )
    expect(rows[2].attributes('data-tooltip')).toContain('Not found:')
    expect(rows[2].attributes('data-tooltip')).toContain(
      'Asked: predicted at 97.3% of M0, expected signal-to-noise 97.3; the SNR threshold is 3.'
    )
    const note = wrapper.find('[data-testid="iso-not-asked"]')
    expect(note.text()).toContain('Not asked: any isotope with abundance under 3% of M0.')
    expect(note.text()).toContain("At the M0 peak's measured signal-to-noise of 100")
    expect(wrapper.find('[data-testid="section-isotopes"] .section-summary').text()).toBe(
      '1 of 2 asked isotopes found'
    )
    expect(wrapper.find('[data-testid="tile-isotopes"] .tile-value').text()).toBe('1 of 2')
  })

  it('says a line found under the gate was not asked for', async () => {
    const { m0, child } = bromide()
    focusedAssignment = m0
    familyRows = [m0, { ...child, isotope_label: '18O', sample_peak_id: 'p-9' }]
    detailRecord = {
      provenance: {
        predicted_envelope: { snr: 100, detect_snr: 3, asks_share: 0.03, lines: [BR81] }
      }
    }
    const wrapper = await mountPane({ recordTooltips: true })

    expect(wrapper.findAll('.isotopologues .iso-row')[1].attributes('data-tooltip')).toContain(
      'Found, though the run did not ask for it'
    )
    expect(wrapper.find('[data-testid="tile-isotopes"] .tile-caption').text()).toBe(
      '1 not found · 1 found, not asked'
    )
  })

  // MAS-1476: a person assigned the peak of the 81Br isotope the run asked for
  // and did not find, under a mass offset the record does not name.
  describe('a peak a person assigned on an isotope the run did not find', () => {
    const gated = (lines) => ({
      provenance: {
        predicted_envelope: { snr: 100, detect_snr: 3, asks_share: 0.03, lines }
      }
    })
    function withHandRow() {
      const { m0, child } = bromide()
      const hand = {
        ...child,
        peak_assignment_id: 'pa-1-hand',
        sample_peak_id: 'p-8',
        sample_peak_mz: 260.9801,
        sample_peak_intensity: 900,
        isotope_label: 'M+2',
        source: 'manual',
        manual_action: 'set_assignment'
      }
      return { m0, child, hand }
    }
    const C13_ASKED = { ...C13, expected_snr: 6.54 }

    for (const [state, word, outcome] of [
      ['absent', 'not found', 'The run asked for this isotope and did not find it.'],
      ['untestable', 'not tested', 'The run asked for this isotope and could not test it.']
    ]) {
      for (const focus of ['m0', 'hand']) {
        it(`keeps the run's count and names the hand peak apart (${word}, ${focus} in focus)`, async () => {
          const { m0, child, hand } = withHandRow()
          const line = {
            ...BR81,
            state,
            ...(state === 'untestable' ? { untestable: 'artifact' } : {})
          }
          focusedAssignment = focus === 'm0' ? m0 : hand
          familyRows = [m0, child, hand]
          if (focus === 'm0') detailRecord = gated([C13_ASKED, line])
          else {
            detailRecord = { provenance: { tier_reasons: [] } }
            otherDetails.set(m0.peak_assignment_id, gated([C13_ASKED, line]))
          }
          const wrapper = await mountPane({ recordTooltips: true })

          const tile = wrapper.find('[data-testid="tile-isotopes"]')
          expect(tile.find('.tile-value').text()).toBe('1 of 2')
          expect(tile.find('.tile-caption').text()).toMatch(
            new RegExp(`(^| · )1 ${word} · 1 assigned by hand$`)
          )
          expect(wrapper.text()).not.toContain('found, not asked')

          const rows = wrapper.findAll('.isotopologues .iso-row')
          // The isotope is listed once: as the hand peak, with no row of its own
          expect(rows).toHaveLength(3)
          expect(wrapper.findAll('[data-testid="iso-missing"]')).toHaveLength(0)
          const tip = rows[2].attributes('data-tooltip')
          expect(tip).toContain(outcome)
          expect(tip).toContain(
            'Asked: predicted at 97.3% of M0, expected signal-to-noise 97.3; the SNR threshold is 3.'
          )
          expect(tip).toContain('A person assigned this peak.')
          expect(tip).not.toContain('did not ask for it')
          const marked = wrapper.findAll('[data-testid="iso-hand"]')
          expect(marked).toHaveLength(1)
          expect(marked[0].text()).toBe(
            `[81Br] assigned by hand; ${state === 'absent' ? 'the run found none' : 'the run could not test it'}`
          )
          expect(wrapper.findAll('[data-testid="stick-absent"]')).toHaveLength(0)
          expect(wrapper.findAll('[data-testid="stick-measured"]')).toHaveLength(3)
        })
      }
    }

    it('names the hand peak apart on a record with no gate', async () => {
      // An older run's record: lines, but no asks_share to gate them by
      const { m0, child, hand } = withHandRow()
      focusedAssignment = m0
      familyRows = [m0, child, hand]
      detailRecord = { provenance: { predicted_envelope: { snr: 100, lines: [C13, BR81] } } }
      const wrapper = await mountPane({ recordTooltips: true })

      const tile = wrapper.find('[data-testid="tile-isotopes"]')
      expect(tile.find('.tile-value').text()).toBe('1 of 2')
      expect(tile.find('.tile-caption').text()).toMatch(/(^| · )1 not found · 1 assigned by hand$/)
      expect(wrapper.text()).not.toContain('found, not asked')

      const rows = wrapper.findAll('.isotopologues .iso-row')
      expect(rows).toHaveLength(3)
      const tip = rows[2].attributes('data-tooltip')
      expect(tip).toContain('The run asked for this isotope and did not find it.')
      expect(tip).toContain('Asked: predicted at 97.3% of M0.')
      expect(tip).toContain('A person assigned this peak.')
      expect(wrapper.findAll('[data-testid="iso-missing"]')).toHaveLength(0)
      expect(wrapper.findAll('[data-testid="iso-hand"]')).toHaveLength(1)
    })

    it('reads a hand peak on an isotope under the gate as found, not asked', async () => {
      const { m0, child, hand } = withHandRow()
      focusedAssignment = m0
      // 18O at the nominal mass of no asked isotope
      familyRows = [m0, child, { ...hand, isotope_label: '18O', sample_peak_mz: 261.9866 }]
      detailRecord = gated([C13_ASKED, BR81])
      const wrapper = await mountPane({ recordTooltips: true })

      expect(wrapper.find('[data-testid="tile-isotopes"] .tile-caption').text()).toBe(
        '1 not found · 1 found, not asked'
      )
      expect(wrapper.findAll('.isotopologues .iso-row')[2].attributes('data-tooltip')).toContain(
        'Found, though the run did not ask for it'
      )
      expect(wrapper.findAll('[data-testid="iso-missing"]')).toHaveLength(1)
      expect(wrapper.findAll('[data-testid="iso-hand"]')).toHaveLength(0)
    })

    it('reads a hand peak on an isotope the run found as found', async () => {
      // 34S, found on the hand peak, at the nominal mass of the absent 81Br
      const { m0, hand } = withHandRow()
      const S34 = {
        line: '34S',
        predicted_mz: 260.97806,
        predicted_share: 0.0654,
        expected_snr: 6.54,
        state: 'found',
        peak_id: 'p-8'
      }
      focusedAssignment = m0
      familyRows = [m0, hand]
      detailRecord = gated([S34, BR81])
      const wrapper = await mountPane({ recordTooltips: true })

      expect(wrapper.find('[data-testid="tile-isotopes"] .tile-caption').text()).toBe('1 not found')
      expect(wrapper.findAll('.isotopologues .iso-row')[1].attributes('data-tooltip')).toContain(
        'Found. Asked: predicted at 6.5% of M0'
      )
      expect(wrapper.findAll('[data-testid="iso-missing"]')).toHaveLength(1)
    })

    it('leaves a peak the run assigned on the nominal mass as found, not asked', async () => {
      const { m0, child, hand } = withHandRow()
      const { source: _, manual_action: __, ...runRow } = hand
      focusedAssignment = m0
      familyRows = [m0, child, runRow]
      detailRecord = gated([C13_ASKED, BR81])
      const wrapper = await mountPane({ recordTooltips: true })

      expect(wrapper.find('[data-testid="tile-isotopes"] .tile-caption').text()).toBe(
        '1 not found · 1 found, not asked'
      )
      expect(wrapper.findAll('[data-testid="iso-missing"]')).toHaveLength(1)
    })
  })

  it('says why a faint bromide reads M0 only: no line clears its gate', async () => {
    // At a signal-to-noise of 8 the gate asks lines from 3 / 8 of M0: the 81Br
    // line, 97 % of it, clears that, but a peak at 2.5 asks from 120 %.
    const { m0 } = bromide()
    focusedAssignment = m0
    familyRows = [m0]
    detailRecord = {
      provenance: {
        predicted_envelope: { snr: 2.5, detect_snr: 3, asks_share: 1.2, lines: [] }
      }
    }
    const wrapper = await mountPane({ recordTooltips: true })

    // Short enough for the folded line at the card's default width; the
    // reason in full on hover
    const summary = wrapper.find('[data-testid="section-isotopes"] .section-summary')
    expect(summary.text()).toBe('M0 only: none asked')
    expect(summary.attributes('data-tooltip')).toBe(
      'None asked: every isotope beyond M0 is predicted too small to show at this peak, under SNR threshold 3 (M0 at 2.5)'
    )
    expect(wrapper.find('[data-testid="tile-isotopes"] .tile-value').text()).toBe('M0 only')
    expect(wrapper.find('[data-testid="tile-isotopes"] .tile-caption').text()).toBe(
      'none asked: all under SNR threshold 3 (M0 at 2.5)'
    )
    expect(wrapper.find('[data-testid="iso-not-asked"]').text()).toContain(
      'such an isotope peak would be under the SNR threshold 3'
    )
  })

  it('counts a line found where the run asked none, not M0 only', async () => {
    // The scoring's envelope match does not use the gate, so a faint bromide's
    // 81Br line can be found though nothing was asked
    const { m0, child } = bromide()
    focusedAssignment = m0
    familyRows = [m0, { ...child, sample_peak_id: 'p-9' }]
    detailRecord = {
      provenance: {
        predicted_envelope: { snr: 2.5, detect_snr: 3, asks_share: 1.2, lines: [] }
      }
    }
    const wrapper = await mountPane({ recordTooltips: true })

    expect(wrapper.find('[data-testid="section-isotopes"] .section-summary').text()).toBe(
      '1 found, none asked'
    )
    expect(wrapper.find('[data-testid="tile-isotopes"] .tile-value').text()).toBe('1 found')
    expect(wrapper.find('[data-testid="tile-isotopes"] .tile-caption').text()).toBe(
      'none asked: all under SNR threshold 3 (M0 at 2.5)'
    )
    expect(wrapper.findAll('.isotopologues .iso-row')[1].attributes('data-tooltip')).toContain(
      'Found, though the run did not ask for it'
    )
  })

  it('says nothing of lines not asked where the run asked nothing', async () => {
    const { m0, child } = bromide()
    focusedAssignment = m0
    familyRows = [m0, child]
    detailRecord = { provenance: { tier_reasons: [] } }
    const wrapper = await mountPane({ recordTooltips: true })

    expect(wrapper.find('[data-testid="iso-not-asked"]').exists()).toBe(false)
    expect(wrapper.findAll('.isotopologues .iso-row')[1].attributes('data-tooltip')).not.toContain(
      'Found'
    )
  })

  // MAS-1473: the run finds a line on any peak in its window, whoever holds
  // it. The card counts the peaks the reading holds, and lists the others with
  // what holds them.
  describe("a line found on a peak that is not the reading's", () => {
    const BR81_FOUND = {
      ...BR81,
      state: 'found',
      peak_id: 'p-br',
      mz_error_ppm: 1.25
    }
    const otherRow = (fields = {}) => ({
      peak_assignment_id: 'pa-other',
      sample_peak_id: 'p-br',
      sample_peak_mz: 260.98056,
      sample_peak_intensity: 500,
      role: 'M0',
      assigned_formula: 'C9H10O5',
      ion_formula: 'C9H10NO8-',
      ionization_mechanism_id: 'mech-no3',
      isotope_label: 'M0',
      ...fields
    })
    const mountFound = async (
      lines,
      rows,
      { noGate = false, child: withChild = true, extraMechanisms = [] } = {}
    ) => {
      const { m0, child } = bromide()
      focusedAssignment = m0
      familyRows = withChild ? [m0, child] : [m0]
      ledgerRows = [...familyRows, ...rows]
      mechanisms = [
        { ionization_mechanism_id: 'mech-no3', ionization_mechanism: '[M+NO3]-' },
        ...extraMechanisms
      ]
      detailRecord = {
        provenance: noGate ? { predicted_envelope: { lines } } : envelope(lines)
      }
      return mountPane({ recordTooltips: true })
    }
    const read = (wrapper) => ({
      value: wrapper.find('[data-testid="tile-isotopes"] .tile-value').text(),
      caption: wrapper.find('[data-testid="isotope-caption"]').text(),
      hover: wrapper.find('[data-testid="tile-isotopes"] .tile-value').attributes('data-tooltip'),
      summary: wrapper.find('[data-testid="section-isotopes"] .section-summary').text()
    })

    it('lists one another row holds, names the row, and does not count it', async () => {
      const wrapper = await mountFound([C13, BR81_FOUND], [otherRow()])

      const lines = wrapper.findAll('[data-testid="iso-elsewhere"]')
      expect(lines).toHaveLength(1)
      expect(lines[0].find('.iso-label').text()).toBe('[81Br]')
      expect(lines[0].find('.iso-mz').text()).toBe(num.mz.format(260.98056))
      expect(lines[0].find('.iso-err').text()).toBe(num.mzError.format(1.25))
      expect(lines[0].find('.iso-rel').text()).toBe('97.3%')
      expect(lines[0].find('[data-testid="iso-holder"]').text()).toBe('M0 of C9H10O5 [M+NO3]-')
      expect(lines[0].attributes('data-tooltip')).toContain(
        'The peak belongs to another assignment: M0 of C9H10O5 [M+NO3]-.'
      )
      expect(lines[0].attributes('data-tooltip')).toContain('Asked: predicted at 97.3% of M0')
      // M0, the family's 13C row and the 81Br line: none is listed twice
      expect(wrapper.findAll('.isotopologues .iso-row')).toHaveLength(3)
      expect(wrapper.findAll('[data-testid="iso-missing"]')).toHaveLength(0)

      const tile = read(wrapper)
      expect(tile.value).toBe('1 of 2')
      expect(tile.caption).toContain("1 on another assignment's peak")
      expect(tile.caption).not.toContain('not found')
      expect(tile.hover).toContain('1 isotope peak found of the 2 isotopes the run asked for')
      expect(tile.hover).toContain('1 more has a peak where the isotope is predicted')
      expect(tile.summary).toBe('1 of 2 found, 1 on another peak')
    })

    it('says a peak no row holds is unassigned, and does not count it', async () => {
      const wrapper = await mountFound(
        [C13, BR81_FOUND],
        [otherRow({ role: 'unassigned', assigned_formula: null, ion_formula: null })]
      )

      const line = wrapper.find('[data-testid="iso-elsewhere"]')
      expect(line.find('[data-testid="iso-holder"]').text()).toBe('unassigned peak')
      expect(line.find('.iso-mz').text()).toBe(num.mz.format(260.98056))
      expect(line.attributes('data-tooltip')).toContain('The peak is unassigned.')
      expect(read(wrapper).value).toBe('1 of 2')
      expect(read(wrapper).caption).toContain('1 on an unassigned peak')
      expect(read(wrapper).caption).not.toContain('reading')
    })

    it("counts one on the family's own row, and lists it once", async () => {
      const wrapper = await mountFound([C13], [])

      expect(wrapper.findAll('[data-testid="iso-elsewhere"]')).toHaveLength(0)
      expect(wrapper.findAll('.isotopologues .iso-row')).toHaveLength(2)
      expect(read(wrapper).value).toBe('1 of 1')
      expect(read(wrapper).hover).not.toContain('not counted')
      expect(read(wrapper).summary).toBe('1 of 1 asked isotopes found')
    })

    it('counts none where every one is on a peak of another, and counts them in the plural', async () => {
      const second = { ...BR81_FOUND, line: '13C', predicted_mz: 259.98563, peak_id: 'p-c' }
      const held = [
        otherRow(),
        otherRow({ peak_assignment_id: 'pa-c', sample_peak_id: 'p-c', sample_peak_mz: 259.986 })
      ]
      const all = await mountFound([BR81_FOUND, second], held, { child: false })
      expect(read(all).value).toBe('0 of 2')
      expect(read(all).caption).toContain("2 on other assignments' peaks")
      expect(read(all).hover).toContain('2 more have peaks')
      expect(read(all).summary).toBe('0 of 2 found, 2 on other peaks')
      all.unmount()

      const free = held.map((row) => ({ ...row, role: 'unassigned', assigned_formula: null }))
      const none = await mountFound([BR81_FOUND, second], free, { child: false })
      expect(read(none).caption).toContain('2 on unassigned peaks')
    })

    it('counts it in the total of a record with no gate', async () => {
      const wrapper = await mountFound([C13, BR81_FOUND], [otherRow()], { noGate: true })

      expect(read(wrapper).value).toBe('1 of 2')
      expect(read(wrapper).caption).toContain("1 on another assignment's peak")
      expect(read(wrapper).hover).toContain('not counted')
    })

    it.each([
      [
        'an isotope peak of another reading',
        {
          role: 'iso_child',
          owner_peak_assignment_id: 'pa-x',
          isotope_label: 'M+1',
          isotope_formula: '[13C]C8H10NO8-'
        },
        '[13C] of C9H10O5 [M+NO3]-'
      ],
      [
        'an isotope peak known by its label alone',
        { role: 'iso_child', owner_peak_assignment_id: 'pa-x', isotope_label: '13C' },
        '[13C] of C9H10O5 [M+NO3]-'
      ],
      [
        'a peak that merges several isotopes',
        {
          role: 'iso_child',
          owner_peak_assignment_id: 'pa-x',
          isotope_formula: '[13C]C8H10NO8-/C9H10[15N]O8-'
        },
        'isotope peak of C9H10O5 [M+NO3]-'
      ],
      [
        "a reagent's isotope peak with no label",
        {
          role: 'reagent',
          owner_peak_assignment_id: 'pa-x',
          assigned_formula: null,
          ion_formula: 'Br3-',
          isotope_label: null
        },
        'isotope peak of Br3-'
      ],
      [
        "a reagent ion's main peak",
        { role: 'reagent', assigned_formula: null, ion_formula: 'Br3-', isotope_label: null },
        'M0 of Br3-'
      ],
      [
        'a reagent ion with no formula',
        { role: 'reagent', assigned_formula: null, ion_formula: null },
        'a reagent'
      ],
      ['an artifact', { role: 'artifact', assigned_formula: null }, 'an artifact']
    ])('names %s', async (_, fields, name) => {
      const wrapper = await mountFound([C13, BR81_FOUND], [otherRow(fields)])

      expect(wrapper.find('[data-testid="iso-holder"]').text()).toBe(name)
      expect(read(wrapper).caption).toContain("1 on another assignment's peak")
    })

    // A line assigned by hand stores its isotope formula as its ion, which
    // names no label: it is named from its M0's ion, or with no M0 from its
    // formula through its mechanism (mascope#3781).
    describe('a hand line of a labelled ion', () => {
      const hand = (isotope, fields = {}) =>
        otherRow({
          role: 'iso_child',
          source: 'manual',
          assigned_formula: 'C9H16O4',
          ionization_mechanism_id: 'mech-n15',
          isotope_label: null,
          isotope_formula: isotope,
          ion_formula: isotope,
          owner_peak_assignment_id: null,
          ...fields
        })
      const N15 = [{ ionization_mechanism_id: 'mech-n15', ionization_mechanism: '[M+^NO3]-' }]
      const holder = async (row, options) =>
        (await mountFound([C13, BR81_FOUND], [row], options))
          .find('[data-testid="iso-holder"]')
          .text()

      it.each([
        ['C9H16NO7-', '[14N]'],
        ['[13C][15N]C8H16O7-', '[13C]']
      ])('names %s with no M0 through its mechanism as %s', async (isotope, label) => {
        expect(await holder(hand(isotope), { extraMechanisms: N15 })).toBe(
          `${label} of C9H16O4 [M+^NO3]-`
        )
      })

      it('names it from its M0', async () => {
        ledger.set('pa-n', {
          peak_assignment_id: 'pa-n',
          role: 'M0',
          assigned_formula: 'C9H16O4',
          ion_formula: 'C9H16O7^N-'
        })
        const row = hand('C9H16NO7-', {
          owner_peak_assignment_id: 'pa-n',
          ionization_mechanism_id: 'mech-no3'
        })
        expect(await holder(row)).toBe('[14N] of C9H16O4 [M+NO3]-')
      })
    })

    it("draws its stick in the plot, set apart from the reading's own", async () => {
      const wrapper = await mountFound([C13, BR81_FOUND], [otherRow()])

      const stick = wrapper.find('[data-testid="stick-plot"] [data-line="[81Br]"]')
      const predicted = stick.find('[data-testid="stick-predicted"]')
      expect(Number(predicted.attributes('height'))).toBeCloseTo(40 * 0.9728, 5)
      const measured = stick.find('[data-testid="stick-measured"]')
      expect(measured.classes()).toContain('elsewhere')
      // Half the M0's height, on the plot's scale of 40
      expect(Number(measured.attributes('height'))).toBeCloseTo(20, 5)
      expect(wrapper.findAll('[data-testid="stick-measured"].elsewhere')).toHaveLength(1)
    })

    const heights = (wrapper, label) => {
      const stick = wrapper.find(`[data-testid="stick-plot"] [data-line="${label}"]`)
      return ['predicted', 'measured'].map((kind) =>
        Number(stick.find(`[data-testid="stick-${kind}"]`).attributes('height'))
      )
    }

    it('counts it in the abundance scale', async () => {
      const wrapper = await mountFound([{ ...BR81_FOUND, predicted_share: 1.95 }], [otherRow()], {
        child: false
      })

      expect(wrapper.findAll('.isotopologues .iso-rel').map((cell) => cell.text())).toEqual([
        '51.3%',
        '100%'
      ])
    })

    it("cuts off a much taller peak of another reading, and keeps the family's heights", async () => {
      const wrapper = await mountFound(
        [C13, BR81_FOUND],
        [otherRow({ sample_peak_intensity: 50000 })]
      )

      expect(heights(wrapper, 'M0')).toEqual([40, 40])
      expect(heights(wrapper, '[81Br]')[1]).toBe(40)
    })

    // The record is on the M0's detail: the focused isotope row has none.
    it("reads the M0's record where one of the family's isotope rows is focused", async () => {
      const { m0, child } = bromide()
      focusedAssignment = child
      focusedPeak.value = { ...PEAK, peak_id: child.sample_peak_id }
      familyRows = [m0, child]
      ledgerRows = [...familyRows, otherRow()]
      mechanisms = [{ ionization_mechanism_id: 'mech-no3', ionization_mechanism: '[M+NO3]-' }]
      detailRecord = { provenance: {} }
      otherDetails.set(m0.peak_assignment_id, { provenance: envelope([C13, BR81_FOUND]) })
      const wrapper = await mountPane({ recordTooltips: true })

      expect(read(wrapper).value).toBe('1 of 2')
      expect(read(wrapper).caption).toContain("1 on another assignment's peak")
      const lines = wrapper.findAll('[data-testid="iso-elsewhere"]')
      expect(lines).toHaveLength(1)
      expect(lines[0].find('.iso-label').text()).toBe('[81Br]')
      expect(lines[0].find('[data-testid="iso-holder"]').text()).toBe('M0 of C9H10O5 [M+NO3]-')
    })

    it("counts one whose nearer peak is the family's, whoever holds the taller one", async () => {
      const { m0, child } = bromide()
      const near = { ...child, sample_peak_id: 'p-near', isotope_label: 'M+2' }
      focusedAssignment = m0
      familyRows = [m0, near]
      ledgerRows = [...familyRows, otherRow()]
      detailRecord = { provenance: envelope([{ ...BR81_FOUND, nearest_peak_id: 'p-near' }]) }
      const wrapper = await mountPane({ recordTooltips: true })

      expect(read(wrapper).value).toBe('1 of 1')
      expect(read(wrapper).caption).not.toContain('reading')
      expect(read(wrapper).caption).not.toContain('not asked')
      expect(wrapper.findAll('[data-testid="iso-elsewhere"]')).toHaveLength(0)
      expect(wrapper.findAll('.isotopologues .iso-row')).toHaveLength(2)
    })

    it.each(['click', 'keydown.enter', 'keydown.space'])(
      'focuses its peak on %s',
      async (event) => {
        const peak = { ...PEAK, peak_id: 'p-br', mz: 260.98056 }
        peakList = [PEAK, peak]
        const wrapper = await mountFound([C13, BR81_FOUND], [otherRow()])

        await wrapper.find('[data-testid="iso-elsewhere"]').trigger(event)
        expect(peakFocus).toHaveBeenCalledWith(peak)
      }
    )
  })

  // MAS-1391: with no record of the isotopes asked for there is no total, and
  // a record that lists every isotope as found still has one.
  describe('the isotope count, with and without a record', () => {
    const readCount = async (record, children) => {
      const { m0, child } = bromide()
      focusedAssignment = m0
      familyRows = [
        m0,
        ...Array.from({ length: children }, (_, index) => ({
          ...child,
          peak_assignment_id: `${child.peak_assignment_id}-${index}`
        }))
      ]
      detailRecord = { provenance: record }
      const wrapper = await mountPane()
      return [
        wrapper.find('[data-testid="tile-isotopes"] .tile-value').text(),
        wrapper.find('[data-testid="section-isotopes"] .section-summary').text()
      ]
    }
    const found = [C13, { ...C13, line: '13C2' }, { ...C13, line: '18O' }]
    const noGate = (lines) => ({ predicted_envelope: { lines } })

    it('gives the number found alone where the row has no record', async () => {
      expect(await readCount({}, 3)).toEqual(['3 found', '3 isotope peaks found'])
      expect(await readCount({}, 1)).toEqual(['1 found', '1 isotope peak found'])
      expect(await readCount({}, 0)).toEqual(['M0 only', 'M0 only'])
    })

    it('counts of the total where a record lists its isotopes', async () => {
      expect(await readCount(noGate(found), 3)).toEqual(['3 of 3', '3 of 3 isotopes found'])
      expect(await readCount(noGate([C13, BR81]), 1)).toEqual(['1 of 2', '1 of 2 isotopes found'])
      expect(await readCount(envelope(found), 3)).toEqual(['3 of 3', '3 of 3 asked isotopes found'])
    })

    it('reads a record that lists no isotope as one', async () => {
      expect(await readCount(noGate([]), 1)).toEqual(['1 of 1', '1 of 1 isotopes found'])
      expect(await readCount(noGate([]), 0)).toEqual(['M0 only', 'M0 only'])
    })

    it('gives no total on a row the batch ledger serves', async () => {
      runRecord = { engine: 'batch' }
      expect(await readCount(envelope([C13, BR81]), 1)).toEqual(['1 found', '1 isotope peak found'])
    })
  })

  // MAS-1391: the record is on the M0's detail, which loads apart from the
  // focused line's own. A line assigned by hand carries no inherited reason,
  // so nothing but its M0 asks for that detail.
  describe("the isotope count on a line, before and after its M0's detail", () => {
    const NO_RECORD = 'There is no record of which isotopes a run asked for here'
    const HAND_LINE = {
      provenance: { manual: { action: 'set_assignment' } }
    }
    const RUN_LINE = {
      provenance: {
        tier_reasons: [{ rule: 'inherited_from_owner', detail: 'follows', caps: true }]
      }
    }
    const isotopes = (wrapper) => {
      const value = wrapper.find('[data-testid="tile-isotopes"] .tile-value')
      return { value: value.text(), hover: value.attributes('data-tooltip') }
    }
    const mountLine = (line, m0Detail, extra = {}) => {
      const { m0, child } = bromide()
      const head = { ...m0, ...extra }
      ledger.set(head.peak_assignment_id, head)
      focusedAssignment = child
      familyRows = [head, child]
      detailRecord = line
      if (m0Detail) otherDetails.set(head.peak_assignment_id, m0Detail)
      return mountPane({ recordTooltips: true })
    }

    it.each([
      ['a line assigned by hand', HAND_LINE],
      ["a run's own line", RUN_LINE]
    ])("fetches the M0's detail for %s, and gives no reason until it is in", async (_, line) => {
      const wrapper = await mountLine(line, null)

      expect(loadDetail.mock.calls.map(([row]) => row.peak_assignment_id)).toContain('pa-1')
      expect(isotopes(wrapper).value).toBe('1 found')
      expect(isotopes(wrapper).hover).toContain('1 isotope peak found')
      expect(isotopes(wrapper).hover).not.toContain(NO_RECORD)
    })

    it.each([
      ['a line assigned by hand', HAND_LINE],
      ["a run's own line", RUN_LINE]
    ])("counts of the M0's total on %s once its detail is in", async (_, line) => {
      const wrapper = await mountLine(line, { provenance: envelope([C13, BR81]) })

      expect(isotopes(wrapper).value).toBe('1 of 2')
      expect(wrapper.findAll('[data-testid="iso-missing"]')).toHaveLength(1)
    })

    // Every line of a pattern has the same M0 row, so only the line's own
    // change can ask again for a detail whose load failed.
    it.each([
      ['lines assigned by hand', HAND_LINE],
      ["a run's own lines", RUN_LINE]
    ])("asks again for an M0's detail that did not load, between %s", async (_, line) => {
      const loads = () => loadDetail.mock.calls.filter(([row]) => row.peak_assignment_id === 'pa-1')
      const wrapper = await mountLine(line, null)
      expect(loads()).toHaveLength(1)

      const [head, child] = familyRows
      const next = { ...child, peak_assignment_id: 'pa-next', sample_peak_id: 'p-next' }
      familyRows = [head, child, next]
      focusedAssignment = next
      focusedPeak.value = { ...PEAK, peak_id: 'p-next' }
      await flushPromises()

      expect(loads()).toHaveLength(2)
      wrapper.unmount()
    })

    it('fetches the detail of an M0 that comes in while its line stays in focus', async () => {
      const { m0, child } = bromide()
      focusedAssignment = child
      familyRows = reactive([child])
      detailRecord = HAND_LINE
      const loads = () => loadDetail.mock.calls.filter(([row]) => row.peak_assignment_id === 'pa-1')
      const wrapper = await mountPane()
      expect(loads()).toHaveLength(0)

      familyRows.unshift(m0)
      await flushPromises()

      expect(loads()).toHaveLength(1)
      wrapper.unmount()
    })

    // The total is the M0's whichever peak is in focus, also where its record
    // has no gate and the tile counts the family itself.
    it("counts of the M0's total on a line where its record has no gate", async () => {
      const wrapper = await mountLine(HAND_LINE, {
        provenance: { predicted_envelope: { lines: [C13, BR81] } }
      })

      expect(isotopes(wrapper).value).toBe('1 of 2')
      expect(isotopes(wrapper).hover).not.toContain(NO_RECORD)
    })

    it('gives the reason once a detail with no record is in', async () => {
      for (const provenance of [{}, null]) {
        const wrapper = await mountLine(HAND_LINE, { provenance })
        expect(isotopes(wrapper).value).toBe('1 found')
        expect(isotopes(wrapper).hover).toContain(NO_RECORD)
      }
    })

    it('reads an M0 row that carries its own provenance as loaded', async () => {
      const none = await mountLine(HAND_LINE, null, { provenance: null })
      expect(isotopes(none).hover).toContain(NO_RECORD)

      const recorded = await mountLine(HAND_LINE, null, { provenance: envelope([C13, BR81]) })
      expect(isotopes(recorded).value).toBe('1 of 2')
    })

    it('gives the reason on a batch ledger line, and fetches nothing for it', async () => {
      runRecord = { engine: 'batch' }
      const wrapper = await mountLine(HAND_LINE, null)

      expect(isotopes(wrapper).hover).toContain(NO_RECORD)
      expect(loadDetail.mock.calls.map(([row]) => row.peak_assignment_id)).not.toContain('pa-1')
    })

    // No M0 says whether there is a record: the line names its isotope and
    // says its M0 has no row, not *M0 only* (mascope#3765).
    it('gives no reason on a line with no M0, and no M0 only', async () => {
      const { child } = bromide()
      focusedAssignment = { ...child, owner_peak_assignment_id: null }
      familyRows = [focusedAssignment]
      detailRecord = { provenance: {} }
      const wrapper = await mountPane({ recordTooltips: true })

      expect(isotopes(wrapper).value).toBe('[13C]')
      expect(isotopes(wrapper).hover).toContain('This peak is an isotope peak of the formula')
      expect(isotopes(wrapper).hover).not.toContain(NO_RECORD)
      expect(wrapper.find('[data-testid="tile-isotopes"]').text()).toContain(
        'its M0 has no row in this run'
      )
      expect(wrapper.find('[data-testid="section-isotopes"] .section-summary').text()).toBe(
        'isotope peak, no M0 row'
      )
      expect(wrapper.text()).not.toContain('M0 only')
    })

    it('reads "isotope peak" on a line with no M0 that names no isotope', async () => {
      const { child } = bromide()
      focusedAssignment = { ...child, owner_peak_assignment_id: null, isotope_label: null }
      familyRows = [focusedAssignment]
      const wrapper = await mountPane()

      expect(isotopes(wrapper).value).toBe('isotope peak')
    })

    it('gives no reason on an M0 whose own detail did not load', async () => {
      const { m0, child } = bromide()
      focusedAssignment = m0
      familyRows = [m0, child]
      const wrapper = await mountPane({ recordTooltips: true })

      expect(isotopes(wrapper)).toMatchObject({ value: '1 found' })
      expect(isotopes(wrapper).hover).not.toContain(NO_RECORD)
    })
  })

  it('lists nothing for a derived row, whose family no run asked', async () => {
    runRecord = { engine: 'batch' }
    const { m0, child } = bromide()
    focusedAssignment = m0
    familyRows = [m0, child]
    detailRecord = { provenance: envelope([C13, BR81]) }
    const wrapper = await mountPane()

    expect(wrapper.findAll('[data-testid="iso-missing"]')).toHaveLength(0)
  })

  // MAS-1368: a record that lists the isotopes its run did not ask for, and
  // the pattern's total.
  describe('the isotopes the run did not ask for', () => {
    // A faint bromide: at a signal-to-noise of 2.5 the gate asks from 120 % of
    // M0, so neither its 81Br isotope nor its 13C ones were asked.
    const UNASKED = [
      { line: '13C', predicted_mz: 259.98563, predicted_share: 0.0654, expected_snr: 0.16 },
      { line: '81Br', predicted_mz: 260.98023, predicted_share: 0.9728, expected_snr: 2.43 },
      { line: '13C+81Br', predicted_mz: 261.98358, predicted_share: 0.0637, expected_snr: 0.16 }
    ]
    const TOTAL = 1 + 0.0654 + 0.9728 + 0.0637
    const faint = (extra = {}) => ({
      provenance: {
        predicted_envelope: {
          snr: 2.5,
          detect_snr: 3,
          asks_share: 1.2,
          lines: [],
          not_asked: UNASKED,
          pattern_share_total: TOTAL,
          ...extra
        }
      }
    })

    it('lists each with its numbers, names the tallest and the share found', async () => {
      const { m0 } = bromide()
      focusedAssignment = m0
      familyRows = [m0]
      detailRecord = faint()
      const wrapper = await mountPane({ recordTooltips: true })

      const unasked = wrapper.findAll('[data-testid="iso-unasked"]')
      expect(unasked).toHaveLength(3)
      expect(unasked.map((row) => row.text())).toEqual([
        expect.stringContaining('[13C]'),
        expect.stringContaining('[81Br]'),
        expect.stringContaining('[13C][81Br]')
      ])
      for (const row of unasked) expect(row.text()).toContain('not asked')
      expect(unasked[1].text()).toContain(num.mz.format(260.98023))
      expect(unasked[1].text()).toContain('97.3%')
      expect(unasked[1].attributes('data-tooltip')).toContain(
        'Not asked: predicted at 97.3% of M0, expected signal-to-noise 2.4, under the SNR threshold 3. Its absence is not evidence against the assignment.'
      )
      expect(wrapper.findAll('[data-testid="stick-unasked"]')).toHaveLength(3)

      const summary = wrapper.find('[data-testid="section-isotopes"] .section-summary')
      expect(summary.text()).toBe('M0 only: [81Br] +2 not asked')
      expect(summary.attributes('data-tooltip')).toContain(
        'The peaks found carry 47.6% of the predicted isotope pattern, M0 included.'
      )
      expect(wrapper.find('[data-testid="iso-pattern-share"]').text()).toBe(
        'The peaks found carry 47.6% of the predicted isotope pattern, M0 included.'
      )
    })

    it('lists one a row of the family sits on once, as the row, and counts it found', async () => {
      const { m0, child } = bromide()
      focusedAssignment = m0
      familyRows = [m0, child]
      detailRecord = faint()
      const wrapper = await mountPane({ recordTooltips: true })

      const unasked = wrapper.findAll('[data-testid="iso-unasked"]')
      expect(unasked.map((row) => row.text())).toEqual([
        expect.stringContaining('[81Br]'),
        expect.stringContaining('[13C][81Br]')
      ])
      expect(wrapper.find('[data-testid="iso-pattern-share"]').text()).toContain(
        `carry ${(((1 + 0.0654) / TOTAL) * 100).toFixed(1)}%`
      )
      expect(wrapper.find('[data-testid="section-isotopes"] .section-summary').text()).toBe(
        '1 found, [81Br] +1 not asked'
      )
    })

    it('names the tallest beside the asked isotopes found', async () => {
      const { m0, child } = bromide()
      focusedAssignment = m0
      familyRows = [m0, child]
      detailRecord = faint({
        snr: 100,
        asks_share: 0.03,
        lines: [{ ...C13, expected_snr: 6.54 }],
        not_asked: [{ line: '18O', predicted_mz: 260.98652, predicted_share: 0.0122 }]
      })
      const wrapper = await mountPane({ recordTooltips: true })

      expect(wrapper.find('[data-testid="section-isotopes"] .section-summary').text()).toBe(
        '1 of 1 asked isotopes found; [18O] not asked'
      )
    })

    it('reads the abundance column against a not-asked isotope taller than M0', async () => {
      // A dibromide's M+2 is about twice its M0: not asked, it is still the
      // most abundant isotope, and M0 reads as about half of it.
      const { m0 } = bromide()
      focusedAssignment = m0
      familyRows = [m0]
      detailRecord = faint({
        not_asked: [{ line: '81Br', predicted_mz: 260.98023, predicted_share: 1.95 }],
        pattern_share_total: 2.95
      })
      const wrapper = await mountPane()

      const rows = wrapper.findAll('.isotopologues .iso-row')
      expect(rows[0].find('.iso-rel').text()).toBe('51.3%')
      expect(rows[1].find('.iso-rel').text()).toBe('100%')
    })

    it('lists those of 0.1% of M0 or more in m/z order, and counts the rest', async () => {
      const { m0 } = bromide()
      focusedAssignment = m0
      familyRows = [m0]
      const tiny = { line: '2H', predicted_mz: 259.98855, predicted_share: 0.0002 }
      const tinier = { line: '13C2', predicted_mz: 260.98898, predicted_share: 0.00004 }
      detailRecord = faint({ not_asked: [UNASKED[1], tiny, UNASKED[2], UNASKED[0], tinier] })
      const wrapper = await mountPane()

      expect(wrapper.findAll('[data-testid="iso-unasked"]').map((row) => row.text())).toEqual([
        expect.stringContaining('[13C]'),
        expect.stringContaining('[81Br]'),
        expect.stringContaining('[13C][81Br]')
      ])
      expect(wrapper.find('[data-testid="iso-unasked-more"]').text()).toBe(
        '2 more isotopes not asked, each under 0.1% of M0, are not listed.'
      )
      expect(wrapper.find('[data-testid="section-isotopes"] .section-summary').text()).toBe(
        'M0 only: [81Br] +2 not asked'
      )
    })

    it('says every isotope was asked where the record lists none', async () => {
      const { m0, child } = bromide()
      focusedAssignment = m0
      familyRows = [m0, child]
      detailRecord = faint({
        snr: 100,
        asks_share: 0.03,
        lines: [{ ...C13, expected_snr: 6.54 }],
        not_asked: [],
        pattern_share_total: 1.0654
      })
      const wrapper = await mountPane({ recordTooltips: true })

      expect(wrapper.find('[data-testid="section-isotopes"] .section-summary').text()).toBe(
        '1 of 1 isotopes found'
      )
      expect(wrapper.find('[data-testid="iso-not-asked"]').text()).toBe(
        'Every isotope of the predicted pattern was asked for.'
      )
      expect(wrapper.find('[data-testid="iso-pattern-share"]').text()).toContain('carry 100%')
      expect(wrapper.findAll('[data-testid="iso-unasked"]')).toHaveLength(0)
    })

    // The owner's review: the record lists isotopes from 0.1% of M0 and
    // counts the rest (`not_asked_left_out`).
    it('does not say every isotope was asked where the record left some out', async () => {
      const { m0, child } = bromide()
      focusedAssignment = m0
      familyRows = [m0, child]
      detailRecord = faint({
        snr: 100,
        asks_share: 0.03,
        lines: [{ ...C13, expected_snr: 6.54 }],
        not_asked: [],
        not_asked_left_out: 4,
        pattern_share_total: 1.0657
      })
      const wrapper = await mountPane({ recordTooltips: true })

      expect(wrapper.find('[data-testid="section-isotopes"] .section-summary').text()).toBe(
        '1 of 1 asked isotopes found'
      )
      expect(wrapper.find('[data-testid="iso-not-asked"]').text()).toContain(
        'Not asked: any isotope with abundance under 3% of M0.'
      )
      expect(wrapper.find('[data-testid="iso-unasked-more"]').text()).toBe(
        '4 more isotopes not asked, each under 0.1% of M0, are not listed.'
      )
      expect(wrapper.findAll('[data-testid="iso-unasked"]')).toHaveLength(0)
    })

    it('matches a row on an isotope the record left out to no listed one', async () => {
      // A 13C2 row at M+2, an isotope under 0.1% of M0 the record left out:
      // by nominal mass alone it would take the 18O entry beside it.
      const { m0 } = bromide()
      const c13x2 = {
        ...isotopologue(m0),
        sample_peak_mz: 260.98898,
        sample_peak_intensity: 0.4,
        abundance_error: 0,
        isotope_label: 'M+2',
        isotope_formula: '[13C]2C4H12O6Br-'
      }
      const o18 = { line: '18O', predicted_mz: 260.98652, predicted_share: 0.0122 }
      focusedAssignment = m0
      familyRows = [m0, c13x2]
      detailRecord = faint({ not_asked: [UNASKED[1], o18], not_asked_left_out: 5 })
      const wrapper = await mountPane()

      expect(wrapper.findAll('[data-testid="iso-unasked"]').map((row) => row.text())).toEqual([
        expect.stringContaining('[81Br]'),
        expect.stringContaining('[18O]')
      ])
      expect(wrapper.find('[data-testid="iso-unasked-more"]').text()).toBe(
        '5 more isotopes not asked, each under 0.1% of M0, are not listed.'
      )
    })

    it("renders an earlier run's record, with neither key, as before", async () => {
      const { m0 } = bromide()
      focusedAssignment = m0
      familyRows = [m0]
      detailRecord = faint({ not_asked: undefined, pattern_share_total: undefined })
      const wrapper = await mountPane({ recordTooltips: true })

      expect(wrapper.findAll('[data-testid="iso-unasked"]')).toHaveLength(0)
      expect(wrapper.findAll('[data-testid="stick-unasked"]')).toHaveLength(0)
      expect(wrapper.find('[data-testid="iso-pattern-share"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="iso-unasked-more"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="section-isotopes"] .section-summary').text()).toBe(
        'M0 only: none asked'
      )
      expect(wrapper.find('[data-testid="iso-not-asked"]').text()).toContain(
        'Not asked: any isotope with abundance under 120% of M0.'
      )
    })
  })
})

// The isotope pattern's lines as the reader moves down them: the section keeps
// the state the reader gave it across the lines of one pattern, a line with no
// peak previews where it was expected in the spectrum, and every line is
// reached by the keyboard as by the mouse.
describe('PanePeakAssign moving down the isotope pattern', () => {
  const M0_PEAK = { peak_id: 'p-1', mz: 258.98227, height: 800, area: 999 }
  const CHILD_PEAK = { peak_id: 'p-2', mz: 259.98563, height: 52, area: 99 }
  const OTHER_PEAK = { peak_id: 'p-9', mz: 301.1, height: 500, area: 9 }
  const BR81 = {
    line: '81Br',
    predicted_mz: 260.98023,
    predicted_share: 0.9728,
    expected_snr: 97.28,
    state: 'absent'
  }
  const UNTESTED = {
    line: '13C2',
    predicted_mz: 260.989,
    predicted_share: 0.002,
    state: 'untestable',
    untestable: 'out_of_range'
  }
  let preview

  function pattern() {
    const m0 = {
      ...assignment({ formula: 'C6H12O6', tier: 'candidate', mz: 258.98227, intensity: 1000 }),
      ion_formula: 'C6H12O6Br-',
      isotope_label: 'M0'
    }
    const child = {
      ...isotopologue(m0),
      sample_peak_mz: 259.98563,
      sample_peak_intensity: 65.4,
      abundance_error: 0,
      isotope_label: '13C'
    }
    return { m0, child }
  }
  const toggle = (wrapper) =>
    wrapper.find('[data-testid="section-isotopes"] [data-testid="section-toggle"]')
  const isOpen = (wrapper) => toggle(wrapper).attributes('aria-expanded') === 'true'
  // What the peak store does on a focus: the card follows the focused peak.
  async function moveTo(row, peak) {
    focusedAssignment = row
    focusedPeak.value = peak
    await flushPromises()
  }

  beforeEach(async () => {
    ;({ usePreview: preview } = await import('@/lib/panes/PanePeakAssign/preview.js'))
    preview().peak = null
    peakList = [M0_PEAK, CHILD_PEAK, OTHER_PEAK]
    focusedPeak.value = M0_PEAK
  })

  it('stays open across a click on each line of the pattern', async () => {
    const { m0, child } = pattern()
    focusedAssignment = m0
    familyRows = [m0, child]
    detailRecord = { provenance: { predicted_envelope: { lines: [BR81] } } }
    const wrapper = await mountPane()
    await toggle(wrapper).trigger('click')
    expect(isOpen(wrapper)).toBe(true)

    // The isotopologue's detail is not loaded yet: the card draws its
    // skeleton in place of the sections until it lands.
    let land
    loadDetail.mockImplementationOnce(() => new Promise((resolve) => (land = resolve)))
    const rows = wrapper.findAll('.isotopologues .iso-row:not(.missing)')
    await rows[1].trigger('click')
    expect(peakFocus).toHaveBeenCalledWith(CHILD_PEAK)
    detailRecord = null
    await moveTo(child, CHILD_PEAK)
    expect(wrapper.find('[data-testid="section-isotopes"]').exists()).toBe(false)
    land()
    await flushPromises()
    expect(isOpen(wrapper)).toBe(true)

    // And back up to the M0.
    await wrapper.findAll('.isotopologues .iso-row:not(.missing)')[0].trigger('click')
    expect(peakFocus).toHaveBeenLastCalledWith(M0_PEAK)
    await moveTo(m0, M0_PEAK)
    expect(isOpen(wrapper)).toBe(true)

    // A not-found line moves the spectrum, not the card.
    await wrapper.find('[data-testid="iso-missing"]').trigger('click')
    expect(isOpen(wrapper)).toBe(true)
  })

  it('stays folded across the lines where the reader folded it', async () => {
    const { m0, child } = pattern()
    focusedAssignment = m0
    familyRows = [m0, child]
    const wrapper = await mountPane()
    await toggle(wrapper).trigger('click')
    await toggle(wrapper).trigger('click')
    await moveTo(child, CHILD_PEAK)
    expect(isOpen(wrapper)).toBe(false)
  })

  it("follows the card's default, folded, on another reading", async () => {
    const { m0, child } = pattern()
    focusedAssignment = m0
    familyRows = [m0, child]
    const wrapper = await mountPane()
    await toggle(wrapper).trigger('click')
    expect(isOpen(wrapper)).toBe(true)

    const other = {
      ...assignment({ formula: 'C7H8O3', tier: 'candidate', mz: 301.1 }),
      peak_assignment_id: 'pa-9',
      sample_peak_id: 'p-9'
    }
    familyRows = [other]
    await moveTo(other, OTHER_PEAK)
    expect(isOpen(wrapper)).toBe(false)
  })

  it('previews a not-found line at its predicted m/z, and selects no peak', async () => {
    const { m0, child } = pattern()
    focusedAssignment = m0
    familyRows = [m0, child]
    detailRecord = { provenance: { predicted_envelope: { lines: [BR81] } } }
    const wrapper = await mountPane({ recordTooltips: true })

    const missing = wrapper.find('[data-testid="iso-missing"]')
    expect(missing.attributes('data-tooltip')).toContain(
      'Click to show where it was expected in the spectrum'
    )
    await missing.trigger('click')
    // The chart zooms to the preview's m/z and draws its stick at the M0's
    // measured height times the line's predicted share.
    expect(preview().peak).toMatchObject({
      mz: BR81.predicted_mz,
      relative_abundance: BR81.predicted_share,
      abundance_reference: 1,
      intensity_reference: M0_PEAK.height
    })
    expect(peakFocus).not.toHaveBeenCalled()
    expect(missing.classes()).toContain('current')
    expect(missing.attributes('aria-pressed')).toBe('true')
    expect(missing.attributes('data-tooltip')).toContain('Click to take it off the spectrum')

    // A second click takes it away again.
    await missing.trigger('click')
    expect(preview().peak).toBeNull()
    expect(missing.classes()).not.toContain('current')
  })

  it('previews a line not tested as a line not found', async () => {
    const { m0, child } = pattern()
    focusedAssignment = m0
    familyRows = [m0, child]
    detailRecord = { provenance: { predicted_envelope: { lines: [UNTESTED] } } }
    const wrapper = await mountPane()

    await wrapper.find('[data-testid="iso-missing"]').trigger('click')
    expect(preview().peak).toMatchObject({ mz: UNTESTED.predicted_mz })
    expect(peakFocus).not.toHaveBeenCalled()
  })

  it("takes a previewed line off the spectrum when a found line's peak is focused", async () => {
    const { m0, child } = pattern()
    focusedAssignment = m0
    familyRows = [m0, child]
    detailRecord = { provenance: { predicted_envelope: { lines: [BR81] } } }
    const wrapper = await mountPane()

    await wrapper.find('[data-testid="iso-missing"]').trigger('click')
    expect(preview().peak).not.toBeNull()
    // The M0 is the focused peak already, so no focus change clears it.
    await wrapper.findAll('.isotopologues .iso-row:not(.missing)')[0].trigger('click')
    expect(peakFocus).toHaveBeenCalledWith(M0_PEAK)
    expect(preview().peak).toBeNull()
  })

  it('reaches every line from the keyboard, found or not', async () => {
    const { m0, child } = pattern()
    focusedAssignment = m0
    familyRows = [m0, child]
    detailRecord = { provenance: { predicted_envelope: { lines: [BR81] } } }
    const wrapper = await mountPane()

    const rows = wrapper.findAll('.isotopologues .iso-row')
    expect(rows).toHaveLength(3)
    for (const row of rows) {
      expect(row.attributes('tabindex')).toBe('0')
      expect(row.attributes('role')).toBe('button')
    }
    await rows[1].trigger('keydown', { key: 'Enter' })
    expect(peakFocus).toHaveBeenCalledWith(CHILD_PEAK)
    await rows[0].trigger('keydown', { key: ' ' })
    expect(peakFocus).toHaveBeenLastCalledWith(M0_PEAK)
    await rows[2].trigger('keydown', { key: 'Enter' })
    expect(preview().peak).toMatchObject({ mz: BR81.predicted_mz })
    await rows[2].trigger('keydown', { key: ' ' })
    expect(preview().peak).toBeNull()
  })

  it("reads the M0's abundance error as a dash, and says why on hover", async () => {
    const { m0, child } = pattern()
    focusedAssignment = { ...m0, abundance_error: 0 }
    familyRows = [focusedAssignment, child]
    const wrapper = await mountPane({ recordTooltips: true })

    const caption = wrapper.find('[data-testid="isotope-caption"]')
    expect(caption.text()).toBe('abundance error -')
    expect(caption.attributes('data-tooltip')).toContain('the other isotopes are measured against')
  })

  it('keeps 0.00% on an isotopologue whose error really is zero', async () => {
    const { m0, child } = pattern()
    focusedAssignment = child
    focusedPeak.value = CHILD_PEAK
    familyRows = [m0, child]
    const wrapper = await mountPane({ recordTooltips: true })

    const caption = wrapper.find('[data-testid="isotope-caption"]')
    expect(caption.text()).toBe('abundance off by 0.00%')
    expect(caption.attributes('data-tooltip')).toBe('')
  })
})

// Where a row's mass error sits against the run's own calibration, in that
// calibration's widths: the number the run's mass gate judged, which the ppm
// error beside it cannot say without the run's width.
describe('PanePeakAssign mass z', () => {
  const ROW = {
    ...assignment({ formula: 'C6H12O6', tier: 'assigned' }),
    mz_error_ppm: 0.42,
    mass_z: 1.26
  }
  const CALIBRATION = {
    mu_ppm: 0.12,
    sigma_ppm: 0.25,
    gate_sigma_ppm: 0.3,
    anchors: 212,
    centre: 'constant',
    cap_z: 3,
    floor_z: 6
  }
  const massZ = (wrapper) => wrapper.find('[data-testid="mass-z"]')
  const withCalibration = (calibration) => ({
    engine: 'mascope',
    config: { mass_calibration: calibration }
  })

  it('shows the distance under the ppm error, from the ledger row', async () => {
    focusedAssignment = ROW
    runRecord = withCalibration(CALIBRATION)
    const wrapper = await mountPane({ recordTooltips: true })

    // The mass tile's caption, under the ppm error it puts on the run's scale.
    expect(massZ(wrapper).text()).toBe("+1.3 widths from the run's centre")
    expect(massZ(wrapper).classes()).not.toContain('far')
    expect(wrapper.find('[data-testid="tile-mass"] .tile-value').text()).toBe('0.42 ppm')
    expect(massZ(wrapper).attributes('data-tooltip')).toBe(
      [
        "The m/z error in widths of the run's own mass calibration at this m/z.",
        'The run measured a centre of 0.12 ppm and a width of 0.30 ppm.',
        'Beyond 3 widths an uncorroborated row stays at candidate; beyond 6, below ' +
          'assignability.'
      ].join('\n')
    )
  })

  it('reads it off the detail for a row that carries none, marked past the cap', async () => {
    focusedAssignment = { ...ROW, mass_z: undefined }
    detailRecord = { provenance: { mass_z: -3.4 } }
    runRecord = withCalibration(CALIBRATION)
    const wrapper = await mountPane()

    expect(massZ(wrapper).text()).toBe("-3.4 widths from the run's centre")
    expect(massZ(wrapper).classes()).toContain('far')
  })

  it('names a centre that follows m/z rather than a number', async () => {
    focusedAssignment = ROW
    runRecord = withCalibration({ ...CALIBRATION, centre: 'trend' })
    const wrapper = await mountPane({ recordTooltips: true })

    expect(massZ(wrapper).attributes('data-tooltip')).toContain(
      'The run measured a centre that follows m/z and a width of 0.30 ppm.'
    )
  })

  it('says only what the number is where the run recorded no calibration', async () => {
    focusedAssignment = { ...ROW, mass_z: 9.5 }
    runRecord = { engine: 'mascope', config: {} }
    const wrapper = await mountPane({ recordTooltips: true })

    // No cap to be past: nothing on the run says where it is.
    expect(massZ(wrapper).classes()).not.toContain('far')
    expect(massZ(wrapper).attributes('data-tooltip')).toBe(
      "The m/z error in widths of the run's own mass calibration at this m/z."
    )
  })

  it('shows no row where the run measured none', async () => {
    focusedAssignment = { ...ROW, mass_z: null }
    runRecord = withCalibration(CALIBRATION)
    const wrapper = await mountPane()

    expect(massZ(wrapper).exists()).toBe(false)
  })

  // A run records one measurement model: the centre and the width its rows
  // were scored and capped at, with the gate's caps under `gate`.
  const MODEL = {
    version: 2,
    mu_ppm: -0.21,
    sigma_ppm: 0.12,
    width_ppm: 0.58,
    centre: 'constant',
    gate: { cap_z: 3, floor_z: 6 }
  }
  const withModel = (model) => ({ engine: 'mascope', config: { measurement_model: model } })

  it("reads the run's measurement model: its width and the gate's caps", async () => {
    focusedAssignment = { ...ROW, mass_z: -3.4 }
    runRecord = withModel(MODEL)
    const wrapper = await mountPane({ recordTooltips: true })

    expect(massZ(wrapper).classes()).toContain('far')
    expect(massZ(wrapper).attributes('data-tooltip')).toBe(
      [
        "The m/z error in widths of the run's own mass calibration at this m/z.",
        'The run measured a centre of -0.21 ppm and a width of 0.58 ppm.',
        'Beyond 3 widths an uncorroborated row stays at candidate; beyond 6, below ' +
          'assignability.'
      ].join('\n')
    )
  })

  it('takes the model over an older record beside it', async () => {
    focusedAssignment = { ...ROW, mass_z: -3.4 }
    runRecord = {
      engine: 'mascope',
      config: { measurement_model: MODEL, mass_calibration: { ...CALIBRATION, cap_z: 9 } }
    }
    const wrapper = await mountPane()

    expect(massZ(wrapper).classes()).toContain('far')
  })
})

// The readings of the committed ion that the run did not commit: the same ion
// split another way between neutral and adduct, which no mass or envelope tells
// apart, and which the nitrogen rule among the reasons is about.
describe('PanePeakAssign the same ion read another way', () => {
  const COMMITTED = {
    ...assignment({ formula: 'C3H7NO', tier: 'candidate' }),
    ion_formula: 'C3H8NO+',
    ionization_mechanism_id: 'm-h'
  }
  const AMBIGUOUS = {
    rule: 'ambiguous_nitrogen',
    detail: 'C3H8NO+ reads as C3H4O through [M+NH4]+ as well',
    caps: true
  }
  const SAME_ION = {
    assigned_formula: 'C3H4O',
    ion_formula: 'C3H8NO+',
    ionization_mechanism_id: 'm-nh4',
    fit_score: 0.9,
    same_ion: true
  }
  const RIVAL = { assigned_formula: 'C2H5N3', ion_formula: 'C2H6N3+', fit_score: 0.4 }
  const readings = (wrapper) => wrapper.findAll('[data-testid="same-ion"] .reading')
  // The Why box's blocks, in order.
  const blocks = (wrapper) =>
    [...wrapper.find('[data-testid="why"]').element.children].map((node) => node.classList[0])

  beforeEach(() => {
    focusedAssignment = COMMITTED
    mechanisms = [
      { ionization_mechanism_id: 'm-h', ionization_mechanism: '[M+H]+' },
      { ionization_mechanism_id: 'm-nh4', ionization_mechanism: '[M+NH4]+' }
    ]
  })

  it('lists the readings the run did not commit, with their channels, under the reasons', async () => {
    detailRecord = {
      provenance: { tier_reasons: [AMBIGUOUS] },
      alternatives: [SAME_ION, RIVAL]
    }
    const wrapper = await mountPane({ recordTooltips: true })

    expect(readings(wrapper)).toHaveLength(1)
    expect(readings(wrapper)[0].find('.reading-formula').text()).toBe('C3H4O')
    expect(readings(wrapper)[0].find('.reading-channel').text()).toBe('through [M+NH4]+')
    expect(readings(wrapper)[0].attributes('data-tooltip')).toContain(
      'The same ion explained as another neutral with another adduct.'
    )
    const order = blocks(wrapper)
    expect(order.indexOf('same-ion')).toBe(order.indexOf('tier-reasons') + 1)
  })

  it('lists them on a row no rule judged too', async () => {
    detailRecord = { alternatives: [SAME_ION] }
    const wrapper = await mountPane()

    expect(wrapper.find('.tier-reasons').exists()).toBe(false)
    expect(readings(wrapper)).toHaveLength(1)
  })

  it('shows nothing for an ion with no other reading', async () => {
    detailRecord = { provenance: { tier_reasons: [AMBIGUOUS] }, alternatives: [RIVAL] }
    const wrapper = await mountPane()

    expect(wrapper.find('[data-testid="same-ion"]').exists()).toBe(false)
  })

  it('names a reading by its formula alone where the channel is not listed', async () => {
    detailRecord = {
      alternatives: [{ ...SAME_ION, ionization_mechanism_id: 'm-retired' }]
    }
    const wrapper = await mountPane()

    expect(readings(wrapper)[0].find('.reading-formula').text()).toBe('C3H4O')
    expect(readings(wrapper)[0].find('.reading-channel').exists()).toBe(false)
  })

  it('marks each kind of close alternative, and says what it is on hover', async () => {
    detailRecord = {
      alternatives: [
        SAME_ION,
        { ...RIVAL, assigned_formula: 'C4H9NO', displaced_by_claim: true },
        { ...RIVAL, assigned_formula: 'C3H9NO', displaced_by_rival: true },
        RIVAL
      ]
    }
    const wrapper = await mountPane({ recordTooltips: true })
    const rows = wrapper.findAll('.alt')

    expect(
      rows.map((row) => (row.find('.alt-kind').exists() ? row.find('.alt-kind').text() : null))
    ).toEqual(['earlier reading', 'list compound', null, 'same ion'])
    const firstLines = rows.map((row) => row.attributes('data-tooltip').split('\n')[0])
    expect(firstLines[0]).toContain("before a neighbour's isotope line took it")
    expect(firstLines[1]).toContain("A loaded list's compound for this peak")
    expect(firstLines[2]).toBe('fit: 40%')
    expect(firstLines[3]).toContain('The same ion explained as another neutral')
  })

  it('shows a radical that is another kind too as both', async () => {
    detailRecord = {
      alternatives: [{ ...RIVAL, displaced_by_rival: true, radical_beside_molecule: true }]
    }
    const wrapper = await mountPane({ recordTooltips: true })
    const row = wrapper.find('.alt')

    expect(row.findAll('.alt-kind').map((kind) => kind.text())).toEqual([
      'list compound',
      'radical, no rival'
    ])
    expect(row.attributes('data-tooltip')).toContain("A loaded list's compound for this peak")
    expect(row.attributes('data-tooltip')).toContain(
      'A radical is not counted as a rival to a molecule'
    )
  })
})

// What the row is, named outright above the evidence: the ionization the ion
// was read through, and what a reference list calls the formula.
describe('PanePeakAssign ionization and reference lists', () => {
  const DMF = {
    ...assignment({ formula: 'C3H7NO', tier: 'below_assignability' }),
    ion_formula: 'C3H8NO+',
    ionization_mechanism_id: 'm-h',
    source: 'database'
  }
  const LISTED = { name: 'N,N-Dimethylformamide', source: 'contaminants-list' }
  const ACROLEIN = { name: 'Acrolein', source: 'organics-list' }
  const field = (wrapper, id) => wrapper.find(`[data-testid="${id}"]`)

  beforeEach(() => {
    focusedAssignment = DMF
    mechanisms = [
      { ionization_mechanism_id: 'm-h', ionization_mechanism: '[M+H]+' },
      { ionization_mechanism_id: 'm-nh4', ionization_mechanism: '[M+NH4]+' }
    ]
  })

  // The ion line opens on the mechanism, as a chemist writes the pair, then the
  // ion it made: "[M+H]+ → C3H8NO+".
  it('leads the ion line with the ionization, and says on hover what it made of it', async () => {
    const wrapper = await mountPane({ recordTooltips: true })
    const line = field(wrapper, 'ion-line')

    expect(wrapper.find('.insp-formula').text()).toBe('C3H7NO')
    expect(line.text()).toMatch(/^\[M\+H\]\+\s*→\s*C3H8NO\+\s*·/)
    expect(line.element.firstElementChild.dataset.testid).toBe('ionization')
    expect(field(wrapper, 'ionization').attributes('data-tooltip')).toBe(
      'Ionization mechanism: C3H7NO [M+H]+ → C3H8NO+'
    )
  })

  it('stands above the evidence, the list line with the list name alone', async () => {
    detailRecord = { provenance: { reference_identities: [LISTED] }, known_compounds: [] }
    const wrapper = await mountPane()
    const answer = [...field(wrapper, 'answer').element.children].map((node) => node.classList[0])
    const card = [...wrapper.find('section.inspector').element.children].map(
      (node) => node.classList[0]
    )

    // The list's name leads the answer, over the formula; the answer leads the
    // card, over the reasons and the measurements.
    expect(answer.indexOf('identity')).toBe(answer.indexOf('insp-title') - 1)
    expect(card.indexOf('answer')).toBeLessThan(card.indexOf('measurements'))
    expect(field(wrapper, 'identity').findAll('.ev').length).toBe(1)
    expect(wrapper.findAll('[data-testid="ionization"]').length).toBe(1)
  })

  // The line under the formula names the isotope beside the ion it is a line
  // of, and the isotopologue table marks the same row; a third place in the
  // evidence grid said it again.
  it('names the isotope once, in the line under the formula', async () => {
    focusedAssignment = { ...DMF, isotope_label: 'M0' }
    const wrapper = await mountPane()

    expect(field(wrapper, 'ion-line').text()).toMatch(
      /^\[M\+H\]\+\s*→\s*C3H8NO\+\s*·\s*m\/z 200\.1235\s*·\s*M0\s*·\s*list match$/
    )
    expect(wrapper.findAll('[data-part="isotope"]')).toHaveLength(1)
  })

  it('leaves the ionization out where the deployment does not list the mechanism', async () => {
    focusedAssignment = { ...DMF, ionization_mechanism_id: 'm-retired' }
    const wrapper = await mountPane()
    expect(field(wrapper, 'ionization').exists()).toBe(false)
  })

  it('names the compound a list matched, and its list', async () => {
    detailRecord = { provenance: { reference_identities: [LISTED] }, known_compounds: [] }
    const wrapper = await mountPane({ recordTooltips: true })
    const listed = field(wrapper, 'listed-as')

    expect(listed.find('.k').text()).toBe('reference list')
    expect(listed.find('.v').text()).toBe('N,N-Dimethylformamide')
    expect(listed.find('.list-source').text()).toBe('contaminants-list')
    expect(listed.attributes('data-tooltip')).toContain(
      'The run matched this formula from a reference list.'
    )
  })

  it('shows the tag a list reads its compounds by, beside the name', async () => {
    const d4 = {
      name: 'Octamethylcyclotetrasiloxane (D4)',
      source: 'cyclic-siloxanes',
      xrefs: { tags: ['background'] }
    }
    detailRecord = { provenance: { reference_identities: [d4] }, known_compounds: [] }
    const wrapper = await mountPane({ recordTooltips: true })
    const listed = field(wrapper, 'listed-as')

    expect(listed.find('[data-testid="list-tag-background"]').text()).toBe('background')
    expect(listed.attributes('data-tooltip')).toContain(
      'The cyclic-siloxanes list tags it background'
    )
  })

  it('shows no tag where the list carries none', async () => {
    detailRecord = { provenance: { reference_identities: [LISTED] }, known_compounds: [] }
    const wrapper = await mountPane()
    expect(field(wrapper, 'listed-as').find('.list-tags').exists()).toBe(false)
  })

  it('names a formula a list holds that the run did not match from it as potential', async () => {
    focusedAssignment = { ...DMF, source: 'untargeted' }
    detailRecord = { provenance: {}, known_compounds: [LISTED] }
    const wrapper = await mountPane({ recordTooltips: true })
    const listed = field(wrapper, 'listed-as')

    expect(listed.find('.k').text()).toContain('potential')
    expect(listed.find('.v').text()).toBe('N,N-Dimethylformamide')
    expect(listed.attributes('data-tooltip')).toContain('the name is a lead to check')
  })

  it("prefers the run's own match to the lookup", async () => {
    detailRecord = {
      provenance: { reference_identities: [LISTED] },
      known_compounds: [ACROLEIN]
    }
    const wrapper = await mountPane()
    expect(field(wrapper, 'listed-as').find('.v').text()).toBe('N,N-Dimethylformamide')
    expect(field(wrapper, 'listed-as').find('.potential').exists()).toBe(false)
  })

  it('shows no list line where no list names the formula', async () => {
    detailRecord = { provenance: {}, known_compounds: [] }
    const wrapper = await mountPane()
    expect(field(wrapper, 'listed-as').exists()).toBe(false)
    // Nor an empty block, which would still take its gap in the card.
    expect(field(wrapper, 'identity').exists()).toBe(false)
  })

  // What the target the row was matched to declares, beside what a list calls
  // the formula (identification claims, section 4.2).
  describe("the target's candidate", () => {
    const GLUCOSE = 'WQZGKKKJIJFFOK-GASJEMHNSA-N'
    const TARGET = { label: 'target', name: 'glucose', inchikey: GLUCOSE, listed: false }
    const ONLY_TARGET = { name: null, source: null, inchikey: null, tags: [], total: 0 }

    it('reads a target match as target and its name', async () => {
      detailRecord = {
        provenance: {},
        known_compounds: [],
        reference_listing: { ...ONLY_TARGET, target: TARGET }
      }
      const wrapper = await mountPane({ recordTooltips: true })
      const target = field(wrapper, 'target-as')

      expect(target.find('.k').text()).toBe('target')
      expect(target.find('.v').text()).toBe('glucose')
      expect(target.attributes('data-tooltip')).toContain('what the target stands for')
      // No list names it: no list line, and the key reads unlisted.
      expect(field(wrapper, 'listed-as').exists()).toBe(false)
      expect(field(wrapper, 'target-unlisted').text()).toBe('unlisted')
    })

    it('reads a reference-only match as before', async () => {
      detailRecord = { provenance: { reference_identities: [LISTED] }, known_compounds: [] }
      const wrapper = await mountPane()

      expect(field(wrapper, 'target-as').exists()).toBe(false)
      expect(field(wrapper, 'listed-as').find('.k').text()).toBe('reference list')
    })

    it('shows a target a list names by the same structure once, with both labels', async () => {
      const glucose = {
        name: 'D-glucose',
        source: 'sugars',
        inchikey: GLUCOSE,
        xrefs: { tags: ['background'] }
      }
      detailRecord = {
        provenance: { reference_identities: [glucose, ACROLEIN] },
        known_compounds: [],
        reference_listing: {
          name: 'D-glucose',
          source: 'sugars',
          inchikey: GLUCOSE,
          tags: [],
          total: 2,
          target: { ...TARGET, listed: true }
        }
      }
      const wrapper = await mountPane({ recordTooltips: true })
      const target = field(wrapper, 'target-as')

      expect(field(wrapper, 'identity').findAll('.ev').length).toBe(1)
      expect(field(wrapper, 'listed-as').exists()).toBe(false)
      expect(target.find('.k').text()).toMatch(/^target\s*·\s*reference list$/)
      expect(target.find('.v').text()).toBe('glucose +1')
      expect(target.find('.list-source').text()).toBe('sugars')
      expect(target.find('[data-testid="list-tag-background"]').exists()).toBe(true)
      expect(field(wrapper, 'target-unlisted').exists()).toBe(false)
      const tip = target.attributes('data-tooltip')
      expect(tip).toContain('The sugars list names the same structure')
      expect(tip).toContain('The run matched this formula from a reference list.')
    })

    it('says potential where the list holds the structure and the run did not match it', async () => {
      focusedAssignment = { ...DMF, source: 'untargeted' }
      detailRecord = {
        provenance: {},
        known_compounds: [{ name: 'D-glucose', source: 'sugars', inchikey: GLUCOSE }],
        reference_listing: { ...ONLY_TARGET, target: { ...TARGET, listed: true } }
      }
      const wrapper = await mountPane()

      expect(field(wrapper, 'target-as').find('.k').text()).toMatch(
        /^target\s*·\s*reference list\s*·\s*potential$/
      )
    })

    it("shows another structure's listing on a line of its own", async () => {
      detailRecord = {
        provenance: { reference_identities: [LISTED] },
        known_compounds: [],
        reference_listing: {
          name: LISTED.name,
          source: LISTED.source,
          inchikey: null,
          tags: [],
          total: 1,
          target: { ...TARGET, listed: true }
        }
      }
      const wrapper = await mountPane()

      expect(field(wrapper, 'identity').findAll('.ev').length).toBe(2)
      expect(field(wrapper, 'target-as').find('.k').text()).toBe('target')
      expect(field(wrapper, 'listed-as').find('.v').text()).toBe('N,N-Dimethylformamide')
    })

    it('shows a target with no structure by its name, and no key', async () => {
      detailRecord = {
        provenance: {},
        known_compounds: [],
        reference_listing: {
          ...ONLY_TARGET,
          target: { label: 'target', name: 'glucose', inchikey: null, listed: null }
        }
      }
      const wrapper = await mountPane({ recordTooltips: true })
      const target = field(wrapper, 'target-as')

      expect(target.find('.v').text()).toBe('glucose')
      expect(field(wrapper, 'target-unlisted').exists()).toBe(false)
      expect(target.attributes('data-tooltip')).toContain('The target has no structure recorded.')
    })
  })

  it('names what a list calls another reading of the ion', async () => {
    detailRecord = {
      provenance: {},
      alternatives: [
        {
          assigned_formula: 'C3H4O',
          ion_formula: 'C3H8NO+',
          ionization_mechanism_id: 'm-nh4',
          same_ion: true,
          known_compounds: [ACROLEIN]
        }
      ]
    }
    const wrapper = await mountPane({ recordTooltips: true })
    const reading = wrapper.find('[data-testid="same-ion"] .reading')

    expect(reading.find('.reading-listed').text()).toBe('Acrolein')
    expect(reading.find('.reading-listed').attributes('data-tooltip')).toContain(
      'Acrolein (organics-list)'
    )
  })

  it('names what a list calls a close alternative, on the row and on hover', async () => {
    detailRecord = {
      provenance: {},
      alternatives: [
        { assigned_formula: 'C4H11N', fit_score: 0.3, reference_identities: [ACROLEIN] },
        { assigned_formula: 'C2H5N3', fit_score: 0.2 }
      ]
    }
    const wrapper = await mountPane({ recordTooltips: true })
    const rows = wrapper.findAll('.alt')

    expect(rows[0].find('.alt-listed').text()).toBe('Acrolein')
    expect(rows[0].attributes('data-tooltip')).toContain(
      'The run matched this formula from a reference list.'
    )
    expect(rows[1].find('.alt-listed').exists()).toBe(false)
  })

  it('leads the reasons with the band that set the tier', async () => {
    detailRecord = {
      provenance: {
        tier_reasons: [
          {
            rule: 'evidence_band',
            detail: 'evidence 8% (fit 8% x plausibility 100%) is under the candidate band of 45%',
            caps: false,
            band: 'below_assignability'
          },
          {
            rule: 'corroborated',
            detail: 'the same neutral is committed through 2 of the run channels',
            caps: false
          }
        ]
      }
    }
    const wrapper = await mountPane({ recordTooltips: true })
    const reasons = wrapper.findAll('.tier-reasons .reason')

    expect(reasons.map((row) => row.find('.reason-rule').text())).toEqual([
      'evidence band',
      'second channel'
    ])
    expect(reasons[0].classes()).toContain('caps')
    expect(reasons[0].attributes('data-tooltip')).toBe(
      "Sets this row's tier: the reasons below can only lower it further"
    )
  })
})

describe('PanePeakAssign the row read again', () => {
  const ROW = {
    ...assignment({ formula: 'C15H32O', tier: 'candidate' }),
    ion_formula: 'C16H32O4-',
    ionization_mechanism_id: 'm-co3'
  }

  beforeEach(() => {
    focusedAssignment = ROW
    mechanisms = [
      { ionization_mechanism_id: 'm-co3', ionization_mechanism: '[M+CO3]-' },
      { ionization_mechanism_id: 'm-h', ionization_mechanism: '[M-H]-' }
    ]
  })

  it("leaves the row's own reading out of the same ion's readings, however it is spelled", async () => {
    // A run that searched a channel twice stored the row's own reading as
    // another reading of its ion; a spelling with explicit ones is still it.
    detailRecord = {
      alternatives: [
        {
          assigned_formula: 'C15H32O1',
          ion_formula: 'C16H32O4-',
          ionization_mechanism_id: 'm-co3',
          same_ion: true
        },
        {
          assigned_formula: 'C16H33O4',
          ion_formula: 'C16H32O4-',
          ionization_mechanism_id: 'm-h',
          same_ion: true
        }
      ]
    }
    const wrapper = await mountPane()
    const readings = wrapper.findAll('[data-testid="same-ion"] .reading-formula')

    expect(readings.map((reading) => reading.text())).toEqual(['C16H33O4'])
  })

  it('offers no close alternative that restates the row in another spelling', async () => {
    detailRecord = {
      alternatives: [
        { assigned_formula: 'C15H32O1', ion_formula: 'C16H32O4-', fit_score: 0.9 },
        { assigned_formula: 'C14H30O2', ion_formula: 'C15H30O5-', fit_score: 0.4 }
      ]
    }
    const wrapper = await mountPane()

    expect(wrapper.findAll('.alt .f').map((cell) => cell.text())).toEqual(['C14H30O2'])
  })

  it('leaves out the own reading even where the ledger row carries no ion formula', async () => {
    // Without the row's ion the close alternatives keep the entry, as a
    // different ion could be behind it; the same ion's readings still know it
    // is the row's own neutral.
    focusedAssignment = { ...ROW, ion_formula: null }
    detailRecord = {
      alternatives: [
        {
          assigned_formula: 'C15H32O',
          ion_formula: 'C16H32O4-',
          ionization_mechanism_id: 'm-co3',
          same_ion: true
        },
        {
          assigned_formula: 'C16H33O4',
          ion_formula: 'C16H32O4-',
          ionization_mechanism_id: 'm-h',
          same_ion: true
        }
      ]
    }
    const wrapper = await mountPane()
    const readings = wrapper.findAll('[data-testid="same-ion"] .reading-formula')

    expect(readings.map((reading) => reading.text())).toEqual(['C16H33O4'])
  })

  it('names the count of a formula the lists hold past the names it carries', async () => {
    detailRecord = {
      provenance: {},
      known_compounds: [{ name: 'Hexadecanol isomer', source: 'organics-list' }],
      known_compounds_total: 12
    }
    const wrapper = await mountPane({ recordTooltips: true })
    const listed = wrapper.find('[data-testid="listed-as"]')

    expect(listed.find('.v').text()).toBe('Hexadecanol isomer +11')
    expect(listed.attributes('data-tooltip')).toContain('and 11 more in the lists for this formula')
  })
})

// Every part of the card a reader can wonder about says what it is on hover,
// in the fewest words that say it.
describe('PanePeakAssign hover text', () => {
  const ROW = {
    ...assignment({ formula: 'C10H16O6', tier: 'candidate' }),
    ion_formula: 'C10H16NO9-',
    isotope_label: 'M0',
    source: 'untargeted',
    mz_error_ppm: 0.31,
    abundance_error: 0.04
  }
  const tip = (element) => element.attributes('data-tooltip')

  beforeEach(() => {
    focusedAssignment = ROW
  })

  it('names the neutral, the ion, its isotope line and how it was found', async () => {
    const wrapper = await mountPane({ recordTooltips: true })
    const parts = wrapper.findAll('[data-testid="ion-line"] [data-part]')

    expect(tip(wrapper.find('.insp-formula'))).toBe('Neutral formula')
    expect(parts.map(tip)).toEqual([
      'Ion formula',
      'Measured m/z',
      'Which isotope peak of the ion this is. M0 is the monoisotopic peak.',
      'Found by the formula search'
    ])
    // The source is named in words, not as the API's value ('untargeted').
    expect(parts.at(-1).text()).toMatch(/formula search$/)
  })

  it('says what fit, m/z error and abundance error measure', async () => {
    const wrapper = await mountPane({ recordTooltips: true })

    expect(tip(wrapper.find('[data-testid="product-line"] [data-part="fit"]'))).toBe(
      "How well the peak and its isotope lines match the formula's predicted pattern"
    )
    expect(tip(wrapper.find('[data-testid="tile-mass"] .tile-value'))).toBe(
      'Measured minus predicted m/z of the peak, in ppm'
    )
    expect(tip(wrapper.find('[data-testid="tile-isotopes"] .tile-value'))).toMatch(
      /\nHow far the measured isotope abundances are from the predicted ones$/
    )
  })

  // The calibrated probability leaves the card while its curve is provisional
  // (step 3.4d): not on a calibrated row, not as an "uncalibrated" placeholder,
  // and not as a provisional flag.
  it('shows no calibrated probability, calibrated or not', async () => {
    for (const provenance of [
      { calibrated: true, p_correct: 0.91, calibration: { provisional: true } },
      { calibrated: false, p_correct: null }
    ]) {
      detailRecord = { provenance }
      const wrapper = await mountPane({ recordTooltips: true })
      expect(wrapper.find('[data-testid="measurements"]').exists()).toBe(true)
      expect(wrapper.text()).not.toContain('P(correct)')
      expect(wrapper.text()).not.toMatch(/uncalibrated|prov\.|91%/)
    }
  })

  // The tier row says the tiering is still being built, beside the chips.
  it('marks the tier row provisional', async () => {
    const wrapper = await mountPane({ recordTooltips: true })
    // A caption under the chips, not a chip of its own.
    const mark = wrapper.find('[data-testid="answer"] .caption[data-testid="tiering-provisional"]')

    expect(mark.exists()).toBe(true)
    expect(wrapper.find('.insp-tiers [data-testid="tiering-provisional"]').exists()).toBe(false)
    expect(mark.text()).toBe(`tier rules ${TIERING_PROVISIONAL.label}`)
    expect(tip(mark)).toBe(TIERING_PROVISIONAL.tooltip)
  })

  it("names the isotopologue table's columns", async () => {
    const wrapper = await mountPane({ recordTooltips: true })

    expect(wrapper.findAll('.iso-head span').map(tip)).toEqual([
      'Isotope, named by its heavy isotopes',
      'Measured m/z of the peak',
      'm/z error, in ppm',
      'Predicted relative abundance, a fraction of the most abundant isotope'
    ])
  })

  // One tooltip per row: the label inside it no longer carries a second one.
  it('gives an isotopologue row its formula, its match and what a click does', async () => {
    const poor = {
      ...ROW,
      peak_assignment_id: 'pa-2',
      sample_peak_id: 'p-2',
      role: 'iso_child',
      isotope_label: 'M+1',
      isotope_formula: '[13C]C9H16NO9-',
      abundance_error: 0.9,
      mz_error_ppm: 40
    }
    familyRows = [ROW, poor]
    const wrapper = await mountPane({ recordTooltips: true })
    const rows = wrapper.findAll('.iso-row')

    expect(tip(rows[1])).toBe(
      [
        '[13C]C9H16NO9-',
        'Poor match to the prediction (abundance or m/z off)',
        'Click to focus this peak'
      ].join('\n')
    )
    expect(rows[1].find('.iso-label').attributes('data-tooltip')).toBeUndefined()
  })

  it('says what each verdict records', async () => {
    const wrapper = await mountPane({ recordTooltips: true })

    expect(wrapper.findAll('.verify-buttons .verdict-button').map(tip)).toEqual([
      'The assignment is right',
      'The assignment is wrong',
      'The available evidence does not settle it'
    ])
  })

  it('says what use this does on an alternative it can commit', async () => {
    detailRecord = {
      alternatives: [
        { assigned_formula: 'C9H12N2O5', fit_score: 0.41, ionization_mechanism_id: 'm-no3' }
      ]
    }
    const wrapper = await mountPane({ recordTooltips: true })

    expect(tip(wrapper.find('.alt-use'))).toBe('Assign this formula to the peak by hand')
  })

  it('opens its own card on the reasons and on the same ion readings', async () => {
    detailRecord = {
      provenance: { tier_reasons: [{ rule: 'no_close_rival', detail: 'none', caps: false }] },
      alternatives: [
        {
          assigned_formula: 'C9H14O7',
          ion_formula: 'C10H16NO9-',
          ionization_mechanism_id: 'm-other',
          same_ion: true
        }
      ]
    }
    const wrapper = await mountPane({ recordHelp: true })

    // The Why box opens it, and holds the same ion's readings.
    expect(wrapper.find('[data-testid="why"]').attributes('data-help')).toBe(
      'assignment-tier-reasons'
    )
    expect(wrapper.find('[data-testid="why"] [data-testid="same-ion"]').exists()).toBe(true)
  })
})

// A peak the source made names its ion and no compound. The card is headed by
// the ion, known exactly, rather than by "Unassigned", and the ion's isotope
// lines - reagent rows the pass links to its monoisotopic row - are its
// isotopologue table, read against the prediction each line carries.
describe('PanePeakAssign a peak the source made', () => {
  /** A bromide dimer as the reagent pass writes it: the ion, and its lines. */
  function dimer() {
    const ion = {
      peak_assignment_id: 'pa-ion',
      sample_peak_id: 'p-1',
      sample_peak_mz: 157.8367,
      sample_peak_intensity: 2.57e5,
      assigned_formula: null,
      ion_formula: 'Br2-',
      isotope_label: null,
      role: 'reagent',
      source: 'reagent',
      tier: 'unassigned',
      mz_error_ppm: 0.4,
      abundance_error: null
    }
    ledger.set(ion.peak_assignment_id, ion)
    const line = (id, mz, height, label, error) => ({
      ...ion,
      peak_assignment_id: id,
      sample_peak_id: `p-${id}`,
      sample_peak_mz: mz,
      sample_peak_intensity: height,
      isotope_label: label,
      owner_peak_assignment_id: ion.peak_assignment_id,
      abundance_error: error
    })
    // 81Br is predicted at 1.946 of the monoisotopic line and 81Br2 at 0.946;
    // the first reads 5 % high.
    return [
      ion,
      line('pa-81', 159.8347, 2.57e5 * 1.946 * 1.05, '81Br', 0.05),
      line('pa-81x2', 161.8326, 2.57e5 * 0.946, '81Br2', 0)
    ]
  }

  it('heads the card with the ion, and does not repeat it under the headline', async () => {
    familyRows = dimer()
    focusedAssignment = familyRows[0]
    const wrapper = await mountPane({ recordTooltips: true })

    const headline = wrapper.find('.insp-formula')
    expect(headline.text()).toBe('Br2-')
    expect(headline.attributes('data-tooltip')).toMatch(/is assigned an ion only, not a compound/)
    const line = wrapper.find('[data-testid="ion-line"]').text()
    expect(line).toMatch(/^m\/z 157\.8367\s*·\s*M0\s*·\s*reagent$/)
    expect(line).not.toContain('Br2-')
  })

  it("names a line's isotope in brackets beside where it came from", async () => {
    familyRows = dimer()
    focusedAssignment = familyRows[1]
    const wrapper = await mountPane()

    expect(wrapper.find('.insp-formula').text()).toBe('Br2-')
    expect(wrapper.find('[data-testid="ion-line"]').text()).toMatch(
      /^m\/z 159\.8347\s*·\s*\[81Br\]\s*·\s*reagent$/
    )
  })

  it("lists the ion's lines as its isotopologues, against their predictions", async () => {
    familyRows = dimer()
    focusedAssignment = familyRows[0]
    const wrapper = await mountPane()

    const labels = wrapper.findAll('.isotopologues .iso-label').map((cell) => cell.text())
    expect(labels).toEqual(['M0', '[81Br]', '[81Br]2'])
    // Fractions of the most abundant line, here the first heavy one.
    const shares = wrapper.findAll('.isotopologues .iso-rel').map((cell) => cell.text())
    expect(shares).toEqual(['51.4%', '100%', '48.6%'])
  })

  // mascope#3765: a line from a run that did not yet link lines to their ion
  // has no owner, and its label says it is no monoisotopic peak.
  describe('a line with no owner', () => {
    const read = (wrapper) => ({
      tile: wrapper.find('[data-testid="source-tile-isotopes"] .tile-value').text(),
      caption: wrapper.find('[data-testid="source-tile-isotopes"]').text(),
      summary: wrapper.find('[data-testid="section-isotopes"] .section-summary').text()
    })

    it('reads as an isotope peak whose M0 has no row, never as the M0', async () => {
      const line = { ...dimer()[1], owner_peak_assignment_id: null }
      ledger.clear()
      ledger.set(line.peak_assignment_id, line)
      familyRows = [line]
      focusedAssignment = line
      const wrapper = await mountPane({ recordTooltips: true })

      const { tile, caption, summary } = read(wrapper)
      expect(tile).toBe('[81Br]')
      expect(caption).toContain('its M0 has no row in this run')
      expect(summary).toBe('isotope peak, no M0 row')
      expect(wrapper.text()).not.toContain('M0 only')
      // Not the reference the others are measured against
      expect(caption).not.toContain('abundance error -')
      expect(wrapper.html()).not.toContain('it has no abundance error of its own')
      expect(wrapper.find('[data-testid="ion-line"]').text()).not.toMatch(/·\s*M0\s*·/)
    })

    it('still heads its family where it carries no label', async () => {
      const ion = dimer()[0]
      familyRows = [ion]
      focusedAssignment = ion
      const wrapper = await mountPane()

      const { tile, summary } = read(wrapper)
      expect(tile).toBe('M0 only')
      expect(summary).toBe('M0 only')
    })
  })

  it('still names an analyte by its formula, the ion under it', async () => {
    focusedAssignment = {
      ...assignment({ formula: 'C3H7NO', tier: 'assigned' }),
      ion_formula: 'C3H8NO+',
      source: 'database'
    }
    const wrapper = await mountPane()

    expect(wrapper.find('.insp-formula').text()).toBe('C3H7NO')
    expect(wrapper.find('[data-testid="ion-line"]').text()).toMatch(
      /^C3H8NO\+\s*·\s*m\/z 200\.1235\s*·\s*M0\s*·\s*list match$/
    )
  })
})

// The engine's own tier sits beside this server's in the inspector; its hover
// names it in words, as the chip does, not as the API's key.
describe("PanePeakAssign the engine's own tier", () => {
  it('names the tier in words on hover', async () => {
    focusedAssignment = {
      ...assignment({ formula: 'C6H12O6', tier: 'candidate' }),
      engine_tier: 'below_assignability'
    }
    const wrapper = await mountPane()

    expect(wrapper.vm.engineTierTooltip).toContain('Engine tier: below assignability,')
    expect(wrapper.vm.engineTierTooltip).not.toContain('below_assignability')
  })
})

// An imported row's engine level sits beside the run's own level, as its
// engine tier beside the tier; an in-app row has none and shows no such chip.
describe("PanePeakAssign the engine's own level", () => {
  const chip = (wrapper) => wrapper.find('[data-testid="chips"] .level-tag.engine-level')

  it("shows an imported row's engine level as a chip of its own", async () => {
    focusedAssignment = {
      ...assignment({ formula: 'C6H12O6', tier: 'candidate' }),
      engine_tier: 'candidate',
      engine_level: '4b',
      level: null
    }
    const wrapper = await mountPane()

    expect(chip(wrapper).attributes('data-level')).toBe('4b')
    // The row has no level of this server's, so it is the only level chip.
    expect(wrapper.findAll('[data-testid="chips"] .level-tag')).toHaveLength(1)
    expect(wrapper.vm.engineLevelTooltip).toContain(
      'Engine level: 4b, as the engine that made this run stated it'
    )
    expect(wrapper.vm.engineLevelTooltip).toContain('Mascope states no level of its own')
  })

  it("compares it with the run's own level where the row has one", async () => {
    focusedAssignment = {
      ...assignment({ formula: 'C6H12O6', tier: 'candidate' }),
      engine_level: '5a',
      level: '4a'
    }
    const wrapper = await mountPane()

    expect(wrapper.findAll('[data-testid="chips"] .level-tag')).toHaveLength(2)
    expect(wrapper.vm.engineLevelTooltip).toContain("Mascope's level for this row is 4a")
  })

  it('shows none where the engine stated none, or a value off the scale', async () => {
    for (const engine_level of [null, '6']) {
      focusedAssignment = {
        ...assignment({ formula: 'C6H12O6', tier: 'candidate' }),
        engine_level,
        level: '4a'
      }
      const wrapper = await mountPane()

      expect(chip(wrapper).exists()).toBe(false)
      expect(wrapper.vm.engineLevelTooltip).toBeNull()
    }
  })
})

// The card answers before it explains (docs/dev/assignment_ledger_and_card.md,
// section 4.1): the answer, why its tier, four measurements, folded sections
// and a verdict bar pinned at its foot.
describe('PanePeakAssign the card, answer first', () => {
  const ROW = {
    ...assignment({ formula: 'C3H4O4', tier: 'candidate' }),
    ion_formula: 'C3H3O4-',
    ionization_mechanism_id: 'm-hcoo',
    isotope_label: 'M0',
    evidence: 0.3,
    mz_error_ppm: 0.42,
    abundance_error: 0.12,
    level: '4b',
    level_evidence: 'a formula with its isotope pattern'
  }
  const LISTED = { name: 'Malonic acid', source: 'organics-list' }
  const field = (wrapper, id) => wrapper.find(`[data-testid="${id}"]`)
  // Folded, by `v-show`: in the page, not on screen.
  const hidden = (node) => node.element.style.display === 'none'
  const flush = async (wrapper) => {
    await flushPromises()
    await wrapper.vm.$nextTick()
  }

  beforeEach(() => {
    focusedAssignment = ROW
    mechanisms = [{ ionization_mechanism_id: 'm-hcoo', ionization_mechanism: '[M+HCOO]-' }]
  })

  describe('the answer', () => {
    it('names a listed row by its list, then the formula, the ion line and the chips', async () => {
      detailRecord = { provenance: { reference_identities: [LISTED] }, known_compounds: [] }
      verdictRecord = VERDICT
      const wrapper = await mountPane()
      const answer = field(wrapper, 'answer')

      expect(answer.find('[data-testid="listed-as"] .v').text()).toBe('Malonic acid')
      expect(answer.find('[data-testid="listed-as"] .list-source').text()).toBe('organics-list')
      expect(answer.find('.insp-formula').text()).toBe('C3H4O4')
      expect(field(wrapper, 'ion-line').text()).toMatch(
        /^\[M\+HCOO\]-\s*→\s*C3H3O4-\s*·\s*m\/z 200\.1235\s*·\s*M0$/
      )
      // One row: the tier, the level and the verdict.
      const chips = field(wrapper, 'chips')
      expect(chips.find('.tier-tag').exists()).toBe(true)
      expect(chips.find('.level-tag').attributes('data-level')).toBe('4b')
      expect(chips.find('.verdict-badge').exists()).toBe(true)
    })

    it('heads an unlisted row with its formula alone', async () => {
      detailRecord = { provenance: {}, known_compounds: [] }
      const wrapper = await mountPane()
      const answer = field(wrapper, 'answer')

      expect(answer.find('[data-testid="identity"]').exists()).toBe(false)
      expect(answer.element.firstElementChild.classList).toContain('insp-title')
      expect(field(wrapper, 'chips').find('.verdict-badge').exists()).toBe(false)
    })

    it('comes first, and the verdict bar last', async () => {
      const wrapper = await mountPane()
      const children = [...wrapper.find('section.inspector').element.children]

      expect(children[0].dataset.testid).toBe('answer')
      expect(children[1].dataset.testid).toBe('why')
      expect(children.at(-1).dataset.testid).toBe('verdict-bar')
    })
  })

  describe('the Why box', () => {
    it.each([
      ['assigned', 'Why assigned'],
      ['candidate', 'Why candidate'],
      ['below_assignability', 'Why below']
    ])('is titled for a %s row', async (tier, title) => {
      focusedAssignment = { ...ROW, tier }
      const wrapper = await mountPane()

      expect(field(wrapper, 'why-title').text()).toBe(title)
    })

    it("draws the evidence against the run's own bands, with the product line", async () => {
      runRecord = { engine: 'mascope', tier_bands: { candidate: 0.5, assigned: 0.8 } }
      detailRecord = { provenance: { plausibility: 1 } }
      const wrapper = await mountPane()
      const markers = wrapper.findAll('[data-testid="band-marker"]')

      expect(
        markers.map((marker) => [marker.attributes('data-band'), marker.element.style.left])
      ).toEqual([
        ['candidate', '50%'],
        ['assigned', '80%']
      ])
      expect(field(wrapper, 'evidence-fill').element.style.width).toBe('30%')
      expect(field(wrapper, 'product-line').text()).toMatch(
        /^fit 90%\s*×\s*plausibility 100%\s*=\s*30%$/
      )
    })

    // Evidence just under a band reads as finely as it takes not to read as
    // the band, as the evidence-band reason's sentence does (tiering._digits):
    // 0.746 under 0.75 is "74.6%", never "75%" beside the 75 % marker.
    it('writes evidence just under a band finely enough not to read as it', async () => {
      focusedAssignment = { ...ROW, tier: 'candidate', fit_score: 0.746, evidence: 0.746 }
      detailRecord = { provenance: { plausibility: 1 } }
      const wrapper = await mountPane()

      expect(field(wrapper, 'product-line').text()).toMatch(
        /^fit 74\.6%\s*×\s*plausibility 100\.0%\s*=\s*74\.6%$/
      )
      expect(field(wrapper, 'evidence-bar').find('[role="img"]').attributes('aria-label')).toMatch(
        /^Evidence 74\.6%;/
      )
    })

    it('reads the band it misses, the candidate band below both', async () => {
      runRecord = { engine: 'mascope', tier_bands: { candidate: 0.5, assigned: 0.8 } }
      focusedAssignment = {
        ...ROW,
        tier: 'below_assignability',
        fit_score: 0.4996,
        evidence: 0.4996
      }
      detailRecord = { provenance: { plausibility: 1 } }
      const wrapper = await mountPane()

      // 0.4996 reads "50.0%" at one decimal, as the candidate band does.
      expect(field(wrapper, 'product-line').text()).toMatch(/=\s*49\.96%$/)
    })

    it('marks the engine defaults where the run recorded no bands', async () => {
      const wrapper = await mountPane()
      const markers = wrapper.findAll('[data-testid="band-marker"]')

      expect(markers.map((marker) => marker.element.style.left)).toEqual(['45%', '75%'])
    })

    it('lists what holds the tier back first, each with the number it turned on', async () => {
      detailRecord = {
        provenance: {
          tier_reasons: [
            { rule: 'no_close_rival', detail: 'no rival within reach', caps: false },
            {
              rule: 'candidate_density',
              detail: "3 formulas this peak's evidence could not separate",
              caps: true
            }
          ]
        }
      }
      const wrapper = await mountPane()
      const reasons = wrapper.findAll('[data-testid="reason"]')

      expect(reasons.map((reason) => reason.find('.reason-rule').text())).toEqual([
        'rivals left standing',
        'no close rival'
      ])
      expect(reasons[0].classes()).toContain('tone-holds-back')
      expect(reasons[1].classes()).toContain('tone-supports')
      expect(reasons[0].find('[data-testid="reason-figure"]').text()).toBe('3 formulas')
    })

    it("unfolds a reason to the server's sentence", async () => {
      detailRecord = {
        provenance: {
          tier_reasons: [
            { rule: 'evidence_band', detail: 'evidence 30% is under the candidate band of 45%' }
          ]
        }
      }
      const wrapper = await mountPane()
      const reason = wrapper.find('[data-testid="reason"]')
      const toggle = reason.find('[data-testid="reason-toggle"]')

      expect(reason.find('[data-testid="reason-figure"]').text()).toBe('30%')
      expect(toggle.attributes('aria-expanded')).toBe('false')
      expect(hidden(reason.find('[data-testid="reason-detail"]'))).toBe(true)

      await toggle.trigger('click')

      expect(toggle.attributes('aria-expanded')).toBe('true')
      expect(hidden(reason.find('[data-testid="reason-detail"]'))).toBe(false)
      expect(reason.find('[data-testid="reason-detail"]').text()).toBe(
        'evidence 30% is under the candidate band of 45%'
      )
    })

    it('shows why a channel does not count, and whose lines it is', async () => {
      const detail =
        "C6H18O3Si3's 30Si line is found and kept on this peak, and its 30Si line on the " +
        'peak at m/z 285.0919 read through [M+CH5N2O]+. Two neutrals of one mass overlap ' +
        'in every channel, so [M+CH5N2O]+ does not count as a second channel of C7H12O8'
      detailRecord = {
        provenance: {
          cross_channel: { channels: ['[M+H]+'] },
          tier_reasons: [
            { rule: 'shared_isotope_lines', detail, caps: false },
            { rule: 'lone_peak', detail: 'one peak is all that saw it', caps: true }
          ]
        }
      }
      const wrapper = await mountPane()
      const [cap, note] = wrapper.findAll('[data-testid="reason"]')

      expect(cap.find('.reason-rule').text()).toBe('one peak only')
      expect(note.find('.reason-rule').text()).toBe('channel not counted')
      expect(note.find('[data-testid="reason-figure"]').text()).toBe('C6H18O3Si3')
      expect(note.find('[data-testid="reason-detail"]').text()).toBe(detail)
      expect(note.classes()).toContain('tone-neutral')
      expect(wrapper.find('[data-testid="corroboration"]').exists()).toBe(false)
    })

    it('folds every reason again for the next peak', async () => {
      detailRecord = { provenance: { tier_reasons: [{ rule: 'lone_peak', detail: 'one peak' }] } }
      const wrapper = await mountPane()
      const toggle = () => wrapper.find('[data-testid="reason-toggle"]')
      await toggle().trigger('click')
      expect(toggle().attributes('aria-expanded')).toBe('true')

      focusedAssignment = { ...ROW, peak_assignment_id: 'pa-2', sample_peak_id: 'p-9' }
      focusedPeak.value = { ...PEAK, peak_id: 'p-9' }
      await wrapper.vm.$nextTick()

      expect(toggle().attributes('aria-expanded')).toBe('false')
    })

    it('stands for a row seen through other channels, with no number of its own', async () => {
      focusedAssignment = { ...ROW, fit_score: null, evidence: null, corroboration_channels: 2 }
      const wrapper = await mountPane()

      expect(field(wrapper, 'why').find('[data-testid="corroboration"]').text()).toContain(
        'Supported by 2 channels'
      )
    })

    // A high fit at candidate reads as a mistake unless what holds it stands
    // beside it (MAS-1296): the Why box leads with it, under its title, and
    // the tier chip's hover names it.
    describe('what holds a candidate row there', () => {
      const HIGH = { ...ROW, tier: 'candidate', fit_score: 0.95, evidence: 0.95 }
      const blocks = (wrapper) =>
        [...field(wrapper, 'why').element.children].map(
          (node) => node.dataset.testid ?? node.classList[0]
        )
      const tierChip = (wrapper) => field(wrapper, 'chips').find('.tier-tag')

      it.each(CAPPING_RULES)('leads with %s, and the tier chip names it', async (rule) => {
        focusedAssignment = HIGH
        detailRecord = {
          provenance: {
            plausibility: 1,
            tier_reasons: [
              { rule: 'in_source_fragment', detail: 'a heavier ion may shed it', caps: false },
              { rule, detail: 'the rule held it', caps: true }
            ]
          }
        }
        const wrapper = await mountPane()
        const text = `Held at candidate: ${tierReasonLabel(rule)}`

        expect(blocks(wrapper).slice(0, 2)).toEqual(['why-title', 'why-hold'])
        expect(field(wrapper, 'why-hold').text()).toBe(text)
        expect(tierChip(wrapper).attributes('data-cap')).toBe(text)
        expect(tierChip(wrapper).attributes('data-cap-label')).toBe(
          `Held down by: ${tierReasonLabel(rule)}`
        )
      })

      it('names the isotope line an absent-line reason found missing', async () => {
        focusedAssignment = HIGH
        detailRecord = {
          provenance: {
            plausibility: 1,
            tier_reasons: [
              {
                rule: 'absent_line',
                line: '15N',
                detail: 'its 15N line, predicted at 0.37% of its own line, is not in the spectrum',
                caps: true
              }
            ]
          }
        }
        const wrapper = await mountPane()

        expect(field(wrapper, 'why-hold').text()).toBe(
          'Held at candidate: expected isotope absent (15N)'
        )
      })

      // The fit is not the evidence: a high fit at a low plausibility is held
      // by the band, which is no rule, so the chip carries no cap mark.
      it('says the evidence is under the assigned band when the band holds it', async () => {
        focusedAssignment = { ...HIGH, fit_score: 0.9, evidence: 0.63 }
        detailRecord = {
          provenance: {
            plausibility: 0.7,
            tier_reasons: [
              {
                rule: 'evidence_band',
                detail:
                  'evidence 63% (fit 90% x plausibility 70%) is under the assigned band of 75%',
                caps: false
              }
            ]
          }
        }
        const wrapper = await mountPane()

        expect(field(wrapper, 'why-hold').text()).toBe(
          'Held at candidate: evidence 63% is under the assigned band of 75%'
        )
        expect(tierChip(wrapper).attributes('data-cap')).toBeUndefined()
      })

      it('says so when the run judged the row and names nothing that holds it', async () => {
        focusedAssignment = HIGH
        detailRecord = {
          provenance: {
            plausibility: 1,
            tier_reasons: [{ rule: 'no_close_rival', detail: 'no rival within reach', caps: false }]
          }
        }
        const wrapper = await mountPane()

        expect(field(wrapper, 'why-hold').text()).toBe(
          'Held at candidate: no reason recorded for this row'
        )
      })

      it.each([
        ['an assigned row', { tier: 'assigned' }, [{ rule: 'lone_peak', caps: true }]],
        ['a row no tiering pass judged', {}, []]
      ])('is not drawn on %s', async (_, row, reasons) => {
        focusedAssignment = { ...HIGH, ...row }
        detailRecord = { provenance: { plausibility: 1, tier_reasons: reasons } }
        const wrapper = await mountPane()

        expect(field(wrapper, 'why-hold').exists()).toBe(false)
        expect(tierChip(wrapper).attributes('data-cap')).toBeUndefined()
      })
    })

    describe('a reason that spans rows', () => {
      const OTHER_PEAK = { peak_id: 'p-7', mz: 245.0105, height: 900 }
      const channels = {
        group_id: 'channels:C3H4O4',
        kind: 'channels',
        members: [
          {
            batch_peak_id: 'bp-1',
            formula: 'C3H4O4',
            mechanism: '[M+HCOO]-',
            mz: 200.12345,
            sample_peak_id: 'p-1'
          },
          {
            batch_peak_id: 'bp-2',
            formula: 'C3H4O4',
            mechanism: '[M+NO3]-',
            mz: 245.0105,
            sample_peak_id: 'p-7'
          },
          {
            batch_peak_id: 'bp-3',
            formula: 'C3H4O4',
            mechanism: '[M+Cl]-',
            mz: 138.9803,
            sample_peak_id: null
          }
        ]
      }

      beforeEach(() => {
        peakList = [PEAK, OTHER_PEAK]
      })

      it('lists the channels a second channel names, each m/z a link to its peak', async () => {
        detailRecord = {
          provenance: {
            tier_reasons: [{ rule: 'corroborated', detail: 'seen through 2 channels' }]
          },
          batch_groups: [channels]
        }
        const wrapper = await mountPane()
        const members = wrapper.findAll('[data-testid="group-member"]')

        expect(
          members.map((member) => [
            member.find('.member-label').text(),
            member.find('.member-mz').text()
          ])
        ).toEqual([
          ['[M+HCOO]-', mz(200.12345)],
          ['[M+NO3]-', mz(245.0105)],
          ['[M+Cl]-', mz(138.9803)]
        ])
        // This peak, and a member this sample holds no peak for, are no links.
        expect(members.map((member) => member.attributes('disabled') !== undefined)).toEqual([
          true,
          false,
          true
        ])
        await members[1].trigger('click')
        expect(peakFocus).toHaveBeenCalledWith(OTHER_PEAK)
      })

      it("labels a series' members by their step from the root", async () => {
        detailRecord = {
          provenance: { tier_reasons: [{ rule: 'series_anchor', detail: 'in the O series' }] },
          batch_series: { unit: 'O', root_formula: 'C3H4O3', root_batch_peak_id: 'bp-r' },
          batch_groups: [
            channels,
            {
              group_id: 'series:bp-r:O:im-1',
              kind: 'series',
              unit: 'O',
              root_batch_peak_id: 'bp-r',
              members: [
                { batch_peak_id: 'bp-r', mz: 184.1, step: 0, sample_peak_id: null },
                { batch_peak_id: 'bp-1', mz: 200.12345, step: 1, sample_peak_id: 'p-1' }
              ]
            }
          ]
        }
        const wrapper = await mountPane()
        const labels = wrapper.findAll('[data-testid="group-member"] .member-label')

        expect(labels.map((label) => label.text())).toEqual(['root', '+1 O'])
      })

      // A batch peak's formula lattice can reach more than one series: here an
      // O series of a lighter root, served first by root m/z, and the row's
      // own CH2 series. The reason is about the row's own (`batch_series`),
      // and each group's steps are in its own unit.
      it("lists the row's own series where the peak sits in several", async () => {
        detailRecord = {
          provenance: { tier_reasons: [{ rule: 'series_anchor', detail: 'in the CH2 series' }] },
          batch_series: { unit: 'CH2', root_formula: 'C2H2O4', root_batch_peak_id: 'bp-c' },
          batch_groups: [
            {
              group_id: 'series:bp-r:O:im-1',
              kind: 'series',
              unit: 'O',
              root_batch_peak_id: 'bp-r',
              members: [
                { batch_peak_id: 'bp-r', mz: 184.1, step: 0, sample_peak_id: null },
                { batch_peak_id: 'bp-1', mz: 200.12345, step: 1, sample_peak_id: 'p-1' }
              ]
            },
            {
              group_id: 'series:bp-c:CH2:im-1',
              kind: 'series',
              unit: 'CH2',
              root_batch_peak_id: 'bp-c',
              members: [
                { batch_peak_id: 'bp-c', mz: 186.1, step: 0, sample_peak_id: null },
                { batch_peak_id: 'bp-1', mz: 200.12345, step: 1, sample_peak_id: 'p-1' },
                { batch_peak_id: 'bp-5', mz: 214.13, step: 2, sample_peak_id: null }
              ]
            }
          ]
        }
        const wrapper = await mountPane()
        const members = wrapper.findAll('[data-testid="group-member"]')

        expect(
          members.map((member) => [
            member.find('.member-label').text(),
            member.find('.member-mz').text()
          ])
        ).toEqual([
          ['root', mz(186.1)],
          ['+1 CH2', mz(200.12345)],
          ['+2 CH2', mz(214.13)]
        ])
      })

      // The batch serves one group per series lattice, rooted at its lightest
      // root: a row whose record names the lattice's second root lists that
      // group's members all the same.
      it("lists the lattice's members where the row's record names another root", async () => {
        detailRecord = {
          provenance: { tier_reasons: [{ rule: 'series_anchor', detail: 'in the CH2 series' }] },
          batch_series: { unit: 'CH2', root_formula: 'C11H22O2', root_batch_peak_id: 'bp-r2' },
          batch_groups: [
            {
              group_id: 'series:bp-r1:CH2:im-1',
              kind: 'series',
              unit: 'CH2',
              root_batch_peak_id: 'bp-r1',
              members: [
                { batch_peak_id: 'bp-r1', mz: 160.1, step: 0, sample_peak_id: null },
                { batch_peak_id: 'bp-a', mz: 174.12, step: 1, sample_peak_id: null },
                { batch_peak_id: 'bp-r2', mz: 202.15, step: 3, sample_peak_id: null },
                { batch_peak_id: 'bp-1', mz: 216.16, step: 4, sample_peak_id: 'p-1' }
              ]
            }
          ]
        }
        const wrapper = await mountPane()
        const labels = wrapper.findAll('[data-testid="group-member"] .member-label')

        expect(labels.map((label) => label.text())).toEqual(['root', '+1 CH2', '+3 CH2', '+4 CH2'])
      })

      it('shows the group in the ledger, on this sample, among the assignments', async () => {
        const { createPinia, setActivePinia } = await import('pinia')
        setActivePinia(createPinia())
        const { useLedgerLensStore } = await import('@/lib/ledger/useLedgerLens.js')
        detailRecord = {
          provenance: {
            tier_reasons: [{ rule: 'corroborated', detail: 'seen through 2 channels' }]
          },
          batch_groups: [channels]
        }
        tab.active = 'batch'
        const wrapper = await mountPane()
        await wrapper.find('[data-testid="group-show"]').trigger('click')

        expect(tab.active).toBe('sample')
        expect(useLedgerLensStore().lenses.sample).toMatchObject({
          group: channels,
          sampleId: 'si-1'
        })
        // With the rows its group was read with: what the ledger shows.
        expect(useLedgerLensStore().readWith('sample', ledgerRows)).toBe(true)
      })

      it("plots the group's batch peaks in the batch chart", async () => {
        const { createPinia, setActivePinia } = await import('pinia')
        setActivePinia(createPinia())
        detailRecord = {
          provenance: {
            tier_reasons: [{ rule: 'corroborated', detail: 'seen through 2 channels' }]
          },
          batch_groups: [channels]
        }
        batchPeakLedger.list = ['bp-1', 'bp-2', 'bp-3', 'bp-9'].map((batch_peak_id) => ({
          batch_peak_id
        }))
        batchPeakLedger.selected = [{ batch_peak_id: 'bp-9' }]
        try {
          const wrapper = await mountPane()
          await wrapper.find('[data-testid="group-plot"]').trigger('click')
          expect(batchPeakLedger.selected.map((bp) => bp.batch_peak_id)).toEqual([
            'bp-1',
            'bp-2',
            'bp-3'
          ])
        } finally {
          batchPeakLedger.list = []
          batchPeakLedger.selected = []
        }
      })

      it('lists nothing where the batch serves no such group', async () => {
        detailRecord = {
          provenance: {
            tier_reasons: [{ rule: 'corroborated', detail: 'seen through 2 channels' }]
          },
          batch_groups: []
        }
        const wrapper = await mountPane()

        expect(wrapper.find('[data-testid="group-members"]').exists()).toBe(false)
        expect(wrapper.find('[data-testid="group-actions"]').exists()).toBe(false)
      })
    })
  })

  describe('the four measurements', () => {
    const tile = (wrapper, name) => ({
      value: wrapper.find(`[data-testid="tile-${name}"] .tile-value`).text(),
      caption: wrapper.find(`[data-testid="tile-${name}"] .tile-caption`).text()
    })
    // The batch tile's lines: each a value over its label.
    const batchLines = (wrapper) =>
      wrapper.findAll('[data-testid="tile-batch"] .tile-line').map((line) => ({
        value: line.find('.tile-value').text(),
        label: line.find('.tile-caption').text()
      }))
    const titles = (wrapper) =>
      wrapper.findAll('[data-testid^="tile-"] .tile-title').map((title) => title.text())

    it('says each value in words: mass error, isotope lines, confidence, batch', async () => {
      const child = { ...isotopologue(ROW), mz_error_ppm: 1.1, abundance_error: 0.12 }
      familyRows = [ROW, child]
      runRecord = { engine: 'mascope', config: { mass_calibration: { cap_z: 3 } } }
      focusedAssignment = { ...ROW, mass_z: 1.26 }
      detailRecord = {
        provenance: {
          confidence: 0.62,
          predicted_envelope: {
            lines: [{ line: 'M+2', predicted_mz: 202.1, predicted_share: 0.08, state: 'absent' }]
          }
        },
        batch_persistence: { n_present: 7, n_samples: 9, share: 0.78 }
      }
      const wrapper = await mountPane()

      expect(tile(wrapper, 'mass')).toEqual({
        value: '0.42 ppm',
        caption: "+1.3 widths from the run's centre"
      })
      expect(tile(wrapper, 'isotopes')).toEqual({
        value: '1 of 2',
        // The M0 is the line the others are measured against: no error of its own
        caption: 'abundance error - · 1 not found'
      })
      expect(tile(wrapper, 'confidence')).toEqual({
        value: '62%',
        caption: 'its share of the evidence among the candidates'
      })
      expect(batchLines(wrapper)).toEqual([
        { value: '7 of 9', label: 'Samples it is in' },
        { value: '1', label: 'Batch readings' }
      ])
    })

    it('titles every tile with what it measures', async () => {
      const wrapper = await mountPane()

      expect(titles(wrapper)).toEqual(['Mass error', 'Isotope peaks found', 'Confidence', 'Batch'])
    })

    it('says what the isotope count counts on hover', async () => {
      familyRows = [ROW, { ...isotopologue(ROW), mz_error_ppm: 1.1 }]
      detailRecord = {
        provenance: {
          predicted_envelope: {
            lines: [{ line: 'M+2', predicted_mz: 202.1, predicted_share: 0.08, state: 'absent' }]
          }
        }
      }
      const wrapper = await mountPane({ recordTooltips: true })

      expect(
        wrapper.find('[data-testid="tile-isotopes"] .tile-value').attributes('data-tooltip')
      ).toMatch(/^1 of 2 predicted isotope peaks found\n/)
    })

    // A dash on its own says nothing: each empty tile gives its reason.
    it('gives the reason behind every dash', async () => {
      focusedAssignment = { ...ROW, mz_error_ppm: null }
      detailRecord = { provenance: {} }
      const wrapper = await mountPane({ recordTooltips: true })
      const dash = (name) => wrapper.find(`[data-testid="tile-${name}"] .tile-value`)

      expect(dash('mass').text()).toBe('—')
      expect(dash('mass').attributes('data-tooltip')).toMatch(/^Not measured/)
      expect(tile(wrapper, 'mass').caption).toBe('no m/z error recorded for this row')
      expect(dash('confidence').text()).toBe('—')
      expect(dash('confidence').attributes('data-tooltip')).toMatch(/^Not recorded/)
      expect(dash('batch').text()).toBe('—')
      expect(dash('batch').attributes('data-tooltip')).toMatch(/^This peak is in no batch peak/)
      expect(tile(wrapper, 'batch').caption).toBe('in no batch peak')
    })

    // An untargeted winner carries a confidence only where its run measured
    // the search's shortlist (winner confidence, off by default): the tile
    // reads the run's record of the option, never the missing value alone.
    describe("an untargeted winner's confidence", () => {
      const UNTARGETED = { ...ROW, source: 'untargeted' }
      const withOption = (on, extra = {}) => ({
        engine: 'mascope',
        config: { stage_b_confidence: on, stage_b_confidence_peaks: 200, ...extra }
      })

      it('says winner confidence was off for the run, and how it is set', async () => {
        focusedAssignment = UNTARGETED
        detailRecord = { provenance: {} }
        runRecord = withOption(false)
        const wrapper = await mountPane({ recordTooltips: true })

        expect(tile(wrapper, 'confidence')).toEqual({
          value: '—',
          caption: 'not measured: winner confidence was off for this run'
        })
        const hover = wrapper
          .find('[data-testid="tile-confidence"] .tile-value')
          .attributes('data-tooltip')
        expect(hover).toBe(CONFIDENCE_OFF_TOOLTIP)
        expect(hover).toMatch(/through the API or the Python SDK only/)
      })

      it('shows the share where the run measured it', async () => {
        focusedAssignment = UNTARGETED
        detailRecord = { provenance: { confidence: 0.62 } }
        runRecord = withOption(true)
        const wrapper = await mountPane()

        expect(tile(wrapper, 'confidence')).toEqual({
          value: '62%',
          caption: 'its share of the evidence among the candidates'
        })
      })

      it("names the run's budget where the option was on and the row past it", async () => {
        focusedAssignment = UNTARGETED
        detailRecord = { provenance: {} }
        runRecord = withOption(true, { stage_b_confidence_peaks: 50 })
        const wrapper = await mountPane({ recordTooltips: true })

        expect(tile(wrapper, 'confidence').caption).toBe(
          'not measured: the run measured its 50 most intense winners only'
        )
        expect(
          wrapper.find('[data-testid="tile-confidence"] .tile-value').attributes('data-tooltip')
        ).toMatch(/^Winner confidence was on for this run/)
      })

      it('reads the source off the detail where the slim row carries none', async () => {
        focusedAssignment = ROW
        detailRecord = { source: 'untargeted', provenance: {} }
        runRecord = withOption(false)
        const wrapper = await mountPane()

        expect(tile(wrapper, 'confidence').caption).toBe(
          'not measured: winner confidence was off for this run'
        )
      })

      // The option is the untargeted stage's: a database-stage row with no
      // confidence, or a run that recorded no option at all, says no more
      // than "not recorded".
      it('says only "not recorded" for a database row or a run with no record of it', async () => {
        detailRecord = { provenance: {} }
        focusedAssignment = { ...ROW, source: 'database' }
        runRecord = withOption(false)
        const database = await mountPane({ recordTooltips: true })
        expect(tile(database, 'confidence').caption).toBe('not recorded by the run')
        expect(
          database.find('[data-testid="tile-confidence"] .tile-value').attributes('data-tooltip')
        ).toBe(EMPTY_REASONS.confidence)

        focusedAssignment = UNTARGETED
        runRecord = { engine: 'mascope', config: {} }
        const older = await mountPane()
        expect(tile(older, 'confidence').caption).toBe('not recorded by the run')
      })
    })

    // In a batch peak with no sample count served: the samples line's dash
    // carries its reason on hover, the readings line its own count.
    it('gives the reason behind the samples dash of a batch peak', async () => {
      detailRecord = { provenance: {}, batch_groups: [] }
      const wrapper = await mountPane({ recordTooltips: true })
      const value = (key) => wrapper.find(`[data-testid="batch-${key}"] .tile-value`)

      expect(value('samples').text()).toBe('—')
      expect(value('samples').attributes('data-tooltip')).toBe(EMPTY_REASONS.samples)
      expect(value('readings').attributes('data-tooltip')).toMatch(/^0 readings of the batch/)
    })

    it('writes the tie out', async () => {
      detailRecord = { provenance: { confidence: 0.51, is_tie: true } }
      const wrapper = await mountPane()

      expect(tile(wrapper, 'confidence')).toEqual({
        value: '51%',
        caption: 'a tie: the runner-up is too close to call'
      })
      expect(wrapper.find('[data-testid="tile-confidence"] .tile-caption').classes()).toContain(
        'tie'
      )
    })

    it('reads a batch-served row off its batch peak, with no contest to weigh', async () => {
      runRecord = { engine: 'batch' }
      focusedAssignment = { ...ROW, peak_assignment_id: 'fold-bp-1', batch_peak_id: 'bp-1' }
      detailRecord = { provenance: { batch_peak: { batch_peak_id: 'bp-1', n_present: 5 } } }
      const wrapper = await mountPane()

      expect(batchLines(wrapper)).toEqual([
        { value: '5', label: 'Samples it is in' },
        { value: '0', label: 'Batch readings' }
      ])
      expect(tile(wrapper, 'confidence').value).toBe('—')
    })

    // The detail's own pair goes first, ahead of the persistence admission's
    // count, and its N is never borrowed from another source.
    it("reads the batch peak's count and its partition's N where the detail serves them", async () => {
      detailRecord = {
        provenance: { batch_peak: { batch_peak_id: 'bp-1', n_present: 5 } },
        batch_n_present: 4,
        batch_n_samples: 12,
        batch_persistence: { n_present: 7, n_samples: 9, share: 0.78 }
      }
      const served = await mountPane()
      expect(batchLines(served)[0]).toEqual({ value: '4 of 12', label: 'Samples it is in' })

      detailRecord = {
        batch_n_present: 4,
        batch_n_samples: null,
        batch_persistence: { n_present: 7, n_samples: 9, share: 0.78 }
      }
      const uncounted = await mountPane()
      expect(batchLines(uncounted)[0]).toEqual({ value: '4', label: 'Samples it is in' })

      // An older server serves neither: today's sources, in today's order.
      detailRecord = {
        batch_n_present: null,
        batch_persistence: { n_present: 7, n_samples: 9, share: 0.78 }
      }
      const older = await mountPane()
      expect(batchLines(older)[0]).toEqual({ value: '7 of 9', label: 'Samples it is in' })
    })
  })

  describe('the folded sections', () => {
    it('folds each section, with a summary on its folded line', async () => {
      detailRecord = {
        alternatives: [
          { assigned_formula: 'C4H8O3', ionization_mechanism_id: 'm-hcoo', fit_score: 0.4 }
        ],
        batch_flat_series: { verdict: 'flat', normaliser: 'tic' }
      }
      const wrapper = await mountPane()
      const sections = wrapper.findAll('.card-section')

      expect(sections.map((section) => section.find('.section-title').text())).toEqual([
        'Isotope pattern',
        'Alternatives',
        'Across the batch',
        'Identification level'
      ])
      for (const section of sections) {
        expect(section.find('[data-testid="section-toggle"]').attributes('aria-expanded')).toBe(
          'false'
        )
        expect(hidden(section.find('.section-body'))).toBe(true)
      }
      expect(sections[1].find('.section-summary').text()).toBe('1 rival · C4H8O3 fit 40%')
      expect(sections[3].find('.section-summary').text()).toMatch(/^4b · /)

      await sections[1].find('[data-testid="section-toggle"]').trigger('click')
      expect(hidden(sections[1].find('.section-body'))).toBe(false)
    })

    it('draws the isotope pattern with a line not found hollow', async () => {
      const child = { ...isotopologue(ROW), abundance_error: 0 }
      familyRows = [ROW, child]
      detailRecord = {
        provenance: {
          predicted_envelope: {
            lines: [{ line: 'M+2', predicted_mz: 202.1, predicted_share: 0.08, state: 'absent' }]
          }
        }
      }
      const wrapper = await mountPane()
      const plot = wrapper.find('[data-testid="stick-plot"]')

      expect(plot.attributes('aria-label')).toBe('Predicted isotopes against the measured ones')
      expect(plot.findAll('[data-testid="stick-measured"]')).toHaveLength(2)
      expect(plot.findAll('[data-testid="stick-predicted"]')).toHaveLength(2)
      const absent = plot.findAll('[data-testid="stick-absent"]')
      expect(absent).toHaveLength(1)
      expect(absent[0].classes()).toContain('hollow')
      expect(absent[0].element.parentElement.dataset.line).toBe('M+2')
      expect(wrapper.find('[data-testid="section-isotopes"] .section-summary').text()).toBe(
        '1 of 2 isotopes found'
      )
    })

    it('shows Use on every alternative it can commit, not only on hover', async () => {
      detailRecord = {
        alternatives: [
          { assigned_formula: 'C4H8O3', ionization_mechanism_id: 'm-hcoo', fit_score: 0.4 }
        ]
      }
      const wrapper = await mountPane()

      expect(wrapper.find('.alt .alt-use').text()).toBe('Use')
      // Nothing in the card's styles hides it until the row is hovered.
      const source = readFileSync(
        join(
          import.meta.dirname,
          '..',
          '..',
          '..',
          'src',
          'lib',
          'panes',
          'PanePeakAssign',
          'card',
          'CardAlternatives.vue'
        ),
        'utf8'
      )
      expect(source).not.toMatch(/\.alt-use\s*\{[^}]*opacity:\s*0;/)
      expect(source).not.toMatch(/:hover\s+\.alt-use/)
    })

    it("lists the batch's series, ratio, reagent and blend readings as badges", async () => {
      detailRecord = {
        batch_series: { unit: 'CH2', root_formula: 'C2H4O2', depth: 1, step: 1 },
        batch_continuity: { grade: 'stable', partial: false, stale: false, detail: {} },
        batch_known_species: { verdict: 'kept', formula: 'C3H4O4' },
        batch_blend: { formulas: ['C3H4O4', 'C4H8O3'], axis: 'intensity', p: 0.01 }
      }
      const wrapper = await mountPane()
      const badges = wrapper.findAll('[data-testid="batch-badges"] .evidence-badge')

      expect(badges.map((badge) => badge.attributes('data-mark'))).toEqual([
        'series',
        'ratio',
        'reagent',
        'blend'
      ])
      // Each in the registry's tone: a stable ratio supports the reading.
      expect(badges[1].attributes('data-tone')).toBe('supports')
      expect(field(wrapper, 'batch-series').text()).toContain("In the batch's CH2 series")
      expect(field(wrapper, 'batch-readings').text()).toBe('4Batch readings')
    })
  })

  describe('the verdict bar', () => {
    it('offers Confirm, Reject and Unsure on a row no one has judged', async () => {
      const wrapper = await mountPane()
      const bar = field(wrapper, 'verdict-bar')

      expect(bar.findAll('.verdict-button').map((button) => button.text())).toEqual([
        'Confirm',
        'Reject',
        'Unsure'
      ])
      expect(bar.find('[data-testid="verdict-recorded"]').exists()).toBe(false)
    })

    it('shows the recorded verdict with Change', async () => {
      verdictRecord = VERDICT
      const wrapper = await mountPane()
      const bar = field(wrapper, 'verdict-bar')

      expect(bar.find('[data-testid="verdict-recorded"] .verdict-badge').exists()).toBe(true)
      expect(bar.find('[data-testid="verdict-change"]').text()).toBe('Change')
      expect(bar.find('.verdict-button').exists()).toBe(false)
    })

    it('turns to the three verdicts and Cancel on Change, and back on Cancel', async () => {
      verdictRecord = VERDICT
      const wrapper = await mountPane()
      const bar = () => field(wrapper, 'verdict-bar')

      await bar().find('[data-testid="verdict-change"]').trigger('click')
      expect(
        bar()
          .findAll('.verify-buttons button')
          .map((button) => button.text())
      ).toEqual(['Confirm', 'Reject', 'Unsure', 'Cancel'])

      await bar().findAll('.verify-buttons button').at(-1).trigger('click')
      expect(bar().find('[data-testid="verdict-recorded"]').exists()).toBe(true)
    })

    it('opens the search under its new name', async () => {
      const wrapper = await mountPane()
      const find = field(wrapper, 'find-other-formulas')

      expect(find.text()).toBe('Find other formulas for this peak')
      await find.trigger('click')
      expect(wrapper.emitted('update:showSearch')).toEqual([[true]])
    })
  })

  describe('a note of a change by hand', () => {
    const ALTERNATIVES = [
      { assigned_formula: 'C6H12O6', ionization_mechanism_id: 'im-h', fit_score: 0.7 },
      { assigned_formula: 'C7H16O5', ionization_mechanism_id: 'im-h', fit_score: 0.6 }
    ]

    beforeEach(() => {
      focusedAssignment = { ...ROW, source: 'manual' }
      detailRecord = {
        alternatives: ALTERNATIVES,
        provenance: { manual: { action: 'promote_alternative', previous_formula: 'C6H12O6' } }
      }
    })

    it('is one line with its action, the whole sentence on hover', async () => {
      const wrapper = await mountPane({ recordTooltips: true })
      const note = field(wrapper, 'manual-note')

      expect(note.find('.note-text').text()).toBe('Assigned by hand in place of C6H12O6')
      expect(note.find('[data-testid="manual-undo"]').text()).toBe('Undo')
      expect(note.attributes('data-tooltip')).toMatch(/^Assigned by hand in place of C6H12O6, /)
    })

    it('undoes through the same action as Use on the replaced assignment', async () => {
      const wrapper = await mountPane()

      await field(wrapper, 'manual-undo').trigger('click')
      await flush(wrapper)
      await wrapper.findAll('.alt .alt-use')[0].trigger('click')
      await flush(wrapper)

      const expected = [
        'pa-1',
        { action: 'promote_alternative', alternative_index: 0, expected_formula: 'C6H12O6' }
      ]
      expect(curate.mock.calls).toEqual([expected, expected])
    })

    // Undo commits the head alternative, so it is offered only where the head
    // is the formula the override replaced: never another entry under its name.
    it('offers no Undo where the head alternative is not the replaced formula', async () => {
      detailRecord = {
        alternatives: [...ALTERNATIVES].reverse(),
        provenance: { manual: { action: 'promote_alternative', previous_formula: 'C6H12O6' } }
      }
      const wrapper = await mountPane()

      expect(field(wrapper, 'manual-note').exists()).toBe(true)
      expect(field(wrapper, 'manual-undo').exists()).toBe(false)
    })

    it('offers no Undo where the override replaced no formula', async () => {
      detailRecord = {
        alternatives: ALTERNATIVES,
        provenance: { manual: { action: 'promote_alternative' } }
      }
      const wrapper = await mountPane()

      expect(field(wrapper, 'manual-note').exists()).toBe(true)
      expect(field(wrapper, 'manual-undo').exists()).toBe(false)
    })

    it('offers no Undo where the replaced assignment cannot be committed again', async () => {
      detailRecord = {
        alternatives: [{ assigned_formula: 'C6H12O6' }],
        provenance: { manual: { action: 'promote_alternative', previous_formula: 'C6H12O6' } }
      }
      const wrapper = await mountPane()

      expect(field(wrapper, 'manual-note').exists()).toBe(true)
      expect(field(wrapper, 'manual-undo').exists()).toBe(false)
    })
  })
})
