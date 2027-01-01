import { describe, it, onTestFinished, expect, vi, beforeEach, afterEach } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'

import { num } from '@/lib/formatters'
import {
  ASSIGN_IN_FLIGHT_REASON,
  ASSIGN_LAUNCHING_REASON
} from '@/lib/panes/PaneBrowserMatch/stores/assignmentLauncher.js'
import {
  M0_ABUNDANCE_TOOLTIP,
  runName,
  runNotice
} from '@/lib/panes/PanePeakAssign/card/cardReadings.js'

// The inspector card's states (docs/dev/assignment_ledger_and_card.md,
// section 4.2): an earlier run, a decoy, the viewer role, loading, a focused
// peak with no ledger row, and a card opened from the batch scope. The card
// itself is covered by panePeakAssign.spec.js; this file mounts it with a
// small app whose run store, workspace role and batch jump a test sets.

const PEAK = { peak_id: 'p-1', mz: 200.12345, height: 12345 }

const ROW = {
  peak_assignment_id: 'pa-1',
  peak_assignment_run_id: 'run-2',
  sample_item_id: 'si-1',
  sample_peak_id: 'p-1',
  sample_peak_mz: 200.12345,
  sample_peak_intensity: 12345,
  assigned_formula: 'C6H12O6',
  ion_formula: 'C6H11O6-',
  tier: 'assigned',
  role: 'M0',
  fit_score: 0.9
}

// The alternatives' Use and a hand override's Undo both read the detail.
const DETAIL = {
  ...ROW,
  provenance: {
    manual: {
      action: 'promote_alternative',
      previous_formula: 'C7H16O5',
      previous: { assigned_formula: 'C7H16O5', ionization_mechanism_id: 'mech-1' }
    }
  },
  alternatives: [
    { assigned_formula: 'C7H16O5', ion_formula: 'C7H15O5-', ionization_mechanism_id: 'mech-1' }
  ]
}

const RUN_OLD = {
  peak_assignment_run_id: 'run-1',
  sample_item_id: 'si-1',
  status: 'completed',
  peak_assignment_run_utc_completed: '2026-11-01T10:00:00Z'
}
const RUN_NEW = {
  peak_assignment_run_id: 'run-2',
  sample_item_id: 'si-1',
  status: 'completed',
  peak_assignment_run_utc_completed: '2026-11-20T10:00:00Z'
}

const verify = vi.fn(() => Promise.resolve(null))
const release = vi.fn(() => Promise.resolve(null))
const curate = vi.fn(() => Promise.resolve(null))
const stepTo = vi.fn(() => Promise.resolve('peak'))
const loadDetail = vi.fn(() => Promise.resolve())

// The browser's paradigm switch and the Assign sample launcher, which the
// card's own Assign sample sets: one object each, so a test reads them back.
const matchMode = reactive({ mode: 'targets' })
const launcher = reactive({ configVisible: false, launchingId: null })

// What a test sets, read by the app through getters so a change after the
// mount reaches the card's computeds.
const state = reactive({})

function reset() {
  Object.assign(state, {
    focusedPeak: PEAK,
    focusedAssignment: { ...ROW, source: 'manual' },
    detail: DETAIL,
    run: RUN_NEW,
    runs: [RUN_NEW, RUN_OLD],
    latest: RUN_NEW,
    role: 'editor',
    verdict: null,
    opened: null,
    samples: [
      { sample_item_id: 'si-1', sample_item_name: 'Sample one' },
      { sample_item_id: 'si-2', sample_item_name: 'Sample two' },
      { sample_item_id: 'si-3', sample_item_name: 'Sample three' }
    ],
    sampleId: 'si-1',
    measuring: false,
    family: null
  })
}

function makeApp() {
  return {
    auth: { user: { id: 1, is_superuser: false } },
    data: {
      workspace: {
        get focused() {
          return { workspace_id: 'w-1', my_role: state.role }
        }
      },
      sample: {
        get focusedId() {
          return state.sampleId
        },
        get list() {
          return state.samples
        }
      },
      batch: { focusedId: 'sb-1' },
      peak: {
        get list() {
          return [PEAK]
        },
        get focused() {
          return state.focusedPeak
        },
        focus: vi.fn()
      },
      peakAssignment: {
        run: {
          get list() {
            return state.runs
          },
          get latestCompleted() {
            return state.latest
          }
        },
        peak: {
          list: [],
          get run() {
            return state.run
          },
          forPeak: () => state.focusedAssignment,
          detailOf: (id) =>
            id != null && id === state.focusedAssignment?.peak_assignment_id ? state.detail : null,
          familyOf: () =>
            state.family ?? (state.focusedAssignment ? [state.focusedAssignment] : []),
          m0Of: (row) => row,
          loadDetail,
          altScoresOf: () => null,
          altScoresPending: () => false,
          loadAltScores: vi.fn(() => Promise.resolve([])),
          evidenceOf: () => null,
          evidencePending: () => state.measuring,
          loadEvidence: vi.fn(() => Promise.resolve(null)),
          candidateMeasureKey: () => null,
          candidateMeasureOf: () => null,
          candidateMeasurePending: () => false,
          loadCandidateMeasure: vi.fn(() => Promise.resolve(null)),
          curate
        },
        verification: { forAssignment: () => state.verdict, verify },
        anchorContext: { overlayFor: () => null }
      },
      ionization: { mechanism: { list: [] } }
    },
    ui: {
      matchMode,
      help: { set: vi.fn(), docUrl: (path = '') => `/docs/${path}` }
    }
  }
}

vi.mock('@/stores', () => ({ useApp: () => makeApp() }))
// The spectrum chart's preview store, which a not-found isotope line writes:
// a reactive stand-in, read back through the mocked module.
vi.mock('@/lib/panes/PanePeakAssign/preview.js', async () => {
  const { reactive } = await import('vue')
  const store = reactive({ peak: null })
  return { usePreview: () => store }
})

// The store is a stand-in; the hold the bar's button reads is the real one.
vi.mock('@/lib/panes/PaneBrowserMatch/stores/assignmentLauncher.js', async (importOriginal) => ({
  ...(await importOriginal()),
  useAssignmentLauncher: () => launcher
}))
vi.mock('@/lib/panes/PanePeakAssign/stores/batchPeakCuration.js', () => ({
  useBatchPeakCuration: () => ({ curating: false, curate: vi.fn(), release })
}))
vi.mock('@/lib/panes/PaneBrowserMatch/stores/batchPeakJump.js', () => ({
  useBatchPeakJump: () => ({
    get opened() {
      return state.opened
    },
    stepTo
  })
}))
const openFromSample = vi.fn()
vi.mock('@/lib/panes/PaneBrowserMatch/stores/batchPeakCard.js', () => ({
  useBatchPeakCard: () => ({ openFromSample })
}))
vi.mock('@/lib/base', () => ({
  BaseClaimStructure: { template: '<div />' },
  BaseTierTag: {
    name: 'BaseTierTag',
    props: ['tier', 'role', 'cap'],
    template: '<span class="tier-tag" />'
  },
  BaseLevelTag: {
    props: ['level', 'fromBatch'],
    template: '<span class="level-stub" :data-from-batch="fromBatch ? \'yes\' : \'no\'" />'
  },
  BaseVerdictBadge: { props: ['record'], template: '<span class="verdict-badge" />' },
  BaseEvidenceBadge: { template: '<span />' }
}))

const PopoverStub = {
  data: () => ({ visible: false }),
  methods: {
    show() {
      this.visible = true
    },
    hide() {
      this.visible = false
    }
  },
  template: '<div v-if="visible" class="popover" role="dialog"><slot /></div>'
}

const STUBS = {
  // Draws `disabled` and `loading`, so a test reads whether a control is live
  // and whether it shows the bar's waiting mark.
  Button: {
    props: ['label', 'disabled', 'loading'],
    emits: ['click'],
    template:
      '<button :disabled="disabled" :data-loading="loading ? \'yes\' : null" @click="$emit(\'click\', $event)">{{ label }}</button>'
  },
  InputText: { template: '<input />' },
  Popover: PopoverStub,
  RadioButton: { template: '<input type="radio" />' },
  Skeleton: { template: '<span class="skeleton" />' }
}

const { default: PanePeakAssign } = await import('@/lib/panes/PanePeakAssign/PanePeakAssign.vue')

async function mountCard() {
  const record = (el, binding) => el.setAttribute('data-tooltip', binding.value ?? '')
  const wrapper = mount(PanePeakAssign, {
    global: {
      stubs: STUBS,
      directives: { tooltip: { mounted: record, updated: record }, help: {} }
    }
  })
  await flushPromises()
  return wrapper
}

// Every test reads the one `state`, so a card left mounted would answer it too.
enableAutoUnmount(afterEach)

const byTestId = (wrapper, id) => wrapper.find(`[data-testid="${id}"]`)
const buttonsLabelled = (wrapper, label) =>
  wrapper.findAll('button').filter((button) => button.text() === label)

beforeEach(() => {
  reset()
  matchMode.mode = 'targets'
  launcher.configVisible = false
  launcher.launchingId = null
  loadDetail.mockImplementation(() => Promise.resolve())
})
afterEach(() => vi.clearAllMocks())

describe('card states: the run on view', () => {
  it("offers the sample's latest run its controls, with no notice", async () => {
    state.focusedAssignment = { ...ROW, source: 'manual' }
    const wrapper = await mountCard()

    expect(wrapper.find('.run-notice').exists()).toBe(false)
    for (const label of ['Confirm', 'Reject', 'Unsure']) {
      expect(buttonsLabelled(wrapper, label)[0].attributes('disabled')).toBeUndefined()
    }
    expect(byTestId(wrapper, 'manual-undo').exists()).toBe(true)
    expect(buttonsLabelled(wrapper, 'Use')).toHaveLength(1)
  })

  it('names an earlier run, disables the verdict bar with its reason and hides Use and Undo', async () => {
    state.run = RUN_OLD
    const wrapper = await mountCard()

    const notice = byTestId(wrapper, 'run-notice-earlier')
    expect(notice.exists()).toBe(true)
    expect(notice.text()).toContain('Read only: an earlier run, run #1 of 2')
    // Under the answer, before anything else of the card.
    const answer = byTestId(wrapper, 'answer').element
    expect(answer.nextElementSibling).toBe(notice.element)

    for (const label of ['Confirm', 'Reject', 'Unsure']) {
      const [button] = buttonsLabelled(wrapper, label)
      expect(button.attributes('disabled')).toBeDefined()
    }
    expect(byTestId(wrapper, 'verify-read-only').text()).toContain('latest completed run')

    expect(byTestId(wrapper, 'manual-undo').exists()).toBe(false)
    expect(buttonsLabelled(wrapper, 'Use')).toHaveLength(0)
    expect(byTestId(wrapper, 'curate-read-only').exists()).toBe(true)

    // A disabled button sends nothing, and nor does the model's own guard.
    await buttonsLabelled(wrapper, 'Confirm')[0].trigger('click')
    expect(wrapper.find('.popover').exists()).toBe(false)
    wrapper.vm.openVerdict('confirmed', new MouseEvent('click'))
    await flushPromises()
    expect(wrapper.find('.popover').exists()).toBe(false)
    expect(await wrapper.vm.submitVerdict('rejected')).toBe(false)
    await wrapper.vm.promoteAlternative(DETAIL.alternatives[0], 0)
    expect(verify).not.toHaveBeenCalled()
    expect(curate).not.toHaveBeenCalled()
  })

  it('keeps a recorded verdict on an earlier run, with no Change', async () => {
    state.run = RUN_OLD
    state.verdict = { verdict: 'confirmed', evidence_level: 'msms' }
    const wrapper = await mountCard()

    expect(byTestId(wrapper, 'verdict-recorded').exists()).toBe(true)
    expect(byTestId(wrapper, 'verdict-change').exists()).toBe(false)
  })

  it('names the batch ledger as the batch ledger, not as an earlier run', async () => {
    // Listed last, with its last batch-peak write as its completion time.
    const ledger = {
      peak_assignment_run_id: 'fold-si-1',
      sample_item_id: 'si-1',
      engine: 'batch',
      status: 'completed',
      peak_assignment_run_utc_completed: '2026-11-21T10:00:00Z'
    }
    state.run = ledger
    state.runs = [RUN_NEW, RUN_OLD, ledger]
    const wrapper = await mountCard()

    const notice = byTestId(wrapper, 'run-notice-ledger')
    expect(notice.text()).toContain('Read only: the batch ledger, derived from the batch peaks')
    expect(notice.text()).not.toContain('earlier')
    expect(byTestId(wrapper, 'run-notice-earlier').exists()).toBe(false)
    expect(buttonsLabelled(wrapper, 'Confirm')[0].attributes('disabled')).toBeDefined()
    expect(byTestId(wrapper, 'verify-read-only').text()).toContain('not a run of this sample')
  })

  it('names a newer run that has not completed as newer, with its state', async () => {
    const running = {
      peak_assignment_run_id: 'run-3',
      sample_item_id: 'si-1',
      status: 'running',
      peak_assignment_run_utc_created: '2026-11-21T10:00:00Z'
    }
    state.run = running
    state.runs = [running, RUN_NEW, RUN_OLD]
    const wrapper = await mountCard()

    const notice = byTestId(wrapper, 'run-notice-newer')
    expect(notice.text()).toContain('Read only: a newer run still running, run #3 of 3, started')
    expect(byTestId(wrapper, 'run-notice-earlier').exists()).toBe(false)
    expect(buttonsLabelled(wrapper, 'Confirm')[0].attributes('disabled')).toBeDefined()
    expect(byTestId(wrapper, 'verify-read-only').text()).toContain('has not completed')
  })

  it('marks a decoy run with its arm, and records nothing on it', async () => {
    state.run = { ...RUN_NEW, peak_assignment_run_id: 'run-3', decoy: 'mz_shift_ppm=+9' }
    const wrapper = await mountCard()

    const notice = byTestId(wrapper, 'run-notice-decoy')
    expect(notice.text()).toContain('arm mz_shift_ppm=+9')
    expect(byTestId(wrapper, 'run-notice-earlier').exists()).toBe(false)
    expect(buttonsLabelled(wrapper, 'Confirm')[0].attributes('disabled')).toBeDefined()
    expect(buttonsLabelled(wrapper, 'Use')).toHaveLength(0)
  })
})

describe('card states: the viewer role', () => {
  it('offers a viewer no control and sends no request', async () => {
    state.role = 'viewer'
    state.verdict = { verdict: 'confirmed', evidence_level: 'msms' }
    const wrapper = await mountCard()

    // The recorded verdict, and nothing to change it with.
    expect(byTestId(wrapper, 'verdict-recorded').exists()).toBe(true)
    expect(byTestId(wrapper, 'verdict-change').exists()).toBe(false)
    expect(byTestId(wrapper, 'manual-undo').exists()).toBe(false)
    expect(buttonsLabelled(wrapper, 'Use')).toHaveLength(0)
    expect(byTestId(wrapper, 'curate-denied').exists()).toBe(true)

    expect(await wrapper.vm.submitVerdict('rejected')).toBe(false)
    await wrapper.vm.promoteAlternative(DETAIL.alternatives[0], 0)
    expect(verify).not.toHaveBeenCalled()
    expect(curate).not.toHaveBeenCalled()
  })

  it("offers a viewer neither a batch pin's Release nor a derived row's Use", async () => {
    state.role = 'viewer'
    state.run = { ...RUN_NEW, engine: 'batch' }
    state.focusedAssignment = { ...ROW, batch_peak_id: 'bp-1' }
    state.detail = {
      ...ROW,
      batch_peak_id: 'bp-1',
      provenance: {
        batch_peak: { consensus_formula: 'C6H12O6' },
        manual: { action: 'promote_identity', previous: { consensus_formula: 'C7H16O5' } }
      },
      alternatives: [{ assigned_formula: 'C7H16O5', ionization_mechanism_id: 'm-1', candidate: 1 }]
    }
    const wrapper = await mountCard()

    expect(byTestId(wrapper, 'batch-pin-note').exists()).toBe(true)
    expect(byTestId(wrapper, 'batch-release').exists()).toBe(false)
    expect(buttonsLabelled(wrapper, 'Use')).toHaveLength(0)
    expect(wrapper.text()).not.toContain('From the batch ledger')
    await wrapper.vm.releaseOverride()
    expect(release).not.toHaveBeenCalled()

    // An editor on the same row gets both.
    state.role = 'editor'
    await flushPromises()
    expect(byTestId(wrapper, 'batch-release').exists()).toBe(true)
    expect(wrapper.text()).toContain('From the batch ledger')
  })

  it('says why a viewer has no verdict buttons where nothing is recorded', async () => {
    state.role = 'viewer'
    const wrapper = await mountCard()

    for (const label of ['Confirm', 'Reject', 'Unsure']) {
      expect(buttonsLabelled(wrapper, label)).toHaveLength(0)
    }
    expect(byTestId(wrapper, 'verify-denied').text()).toContain('Editor access is required')
    expect(byTestId(wrapper, 'verify-read-only').exists()).toBe(false)
  })

  it('tells a viewer on an earlier run of the role, not of the run', async () => {
    state.role = 'viewer'
    state.run = RUN_OLD
    const wrapper = await mountCard()

    expect(byTestId(wrapper, 'run-notice-earlier').exists()).toBe(true)
    expect(byTestId(wrapper, 'verify-denied').exists()).toBe(true)
    expect(byTestId(wrapper, 'verify-read-only').exists()).toBe(false)
  })
})

describe('card states: loading', () => {
  it('draws skeletons in each section until the detail lands, then the content', async () => {
    state.detail = null
    let finish
    loadDetail.mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve
        })
    )
    const wrapper = await mountCard()

    expect(byTestId(wrapper, 'skeleton-why').exists()).toBe(true)
    expect(byTestId(wrapper, 'skeleton-measurements').exists()).toBe(true)
    expect(wrapper.findAll('[data-testid="skeleton-section"]')).toHaveLength(4)
    expect(byTestId(wrapper, 'measurements').exists()).toBe(false)
    // The answer and the verdict bar do not wait for it.
    expect(byTestId(wrapper, 'answer').exists()).toBe(true)
    expect(byTestId(wrapper, 'verdict-bar').exists()).toBe(true)

    state.detail = DETAIL
    finish(DETAIL)
    await flushPromises()

    expect(wrapper.find('.card-skeleton').exists()).toBe(false)
    expect(byTestId(wrapper, 'measurements').exists()).toBe(true)
  })

  it('draws no skeleton for a row whose detail is already loaded', async () => {
    loadDetail.mockImplementation(() => new Promise(() => {}))
    const wrapper = await mountCard()

    expect(wrapper.find('.card-skeleton').exists()).toBe(false)
    expect(byTestId(wrapper, 'measurements').exists()).toBe(true)
  })

  // The rows reload while a row's detail is asked for, and the row keeps its
  // id: the cache drops the first answer, so only the second one is the detail.
  it('keeps loading past an answer from before the rows reloaded', async () => {
    const { createDetailLoader } = await import('@/stores/data/modules/peakAssignment/detail.js')
    const answers = []
    const loader = createDetailLoader(() => new Promise((resolve) => answers.push(resolve)))
    const row = { ...ROW, source: 'manual' }
    delete row.alternatives
    delete row.provenance
    Object.defineProperty(state, 'detail', {
      get: () => loader.detailOf(row.peak_assignment_id),
      set: () => {},
      configurable: true
    })
    onTestFinished(() => delete state.detail)
    loadDetail.mockImplementation((assignment) => loader.loadDetail(assignment))
    state.focusedAssignment = row
    const wrapper = await mountCard()
    const loading = () => wrapper.find('.card-skeleton').exists()
    expect(loading()).toBe(true)

    loader.clear()
    state.focusedAssignment = { ...row }
    await flushPromises()
    expect(answers).toHaveLength(2)
    answers[0](DETAIL)
    await flushPromises()
    expect(loading()).toBe(true)

    answers[1](DETAIL)
    await flushPromises()
    expect(loading()).toBe(false)
    expect(byTestId(wrapper, 'measurements').exists()).toBe(true)
  })

  it('follows the focused row: an earlier row landing late leaves the new one loading', async () => {
    state.detail = null
    const pending = []
    loadDetail.mockImplementation(() => new Promise((resolve) => pending.push(resolve)))
    const wrapper = await mountCard()
    expect(wrapper.find('.card-skeleton').exists()).toBe(true)

    state.focusedAssignment = { ...ROW, peak_assignment_id: 'pa-2', source: 'manual' }
    await flushPromises()
    expect(pending).toHaveLength(2)
    // The first row's detail lands after the focus moved on: still loading.
    pending[0](null)
    await flushPromises()
    expect(wrapper.find('.card-skeleton').exists()).toBe(true)

    pending[1](null)
    await flushPromises()
    expect(wrapper.find('.card-skeleton').exists()).toBe(false)
  })

  it('leaves a row whose detail is cached unloaded, while another row still loads', async () => {
    state.detail = null
    loadDetail.mockImplementation(() => new Promise(() => {}))
    const wrapper = await mountCard()
    expect(wrapper.find('.card-skeleton').exists()).toBe(true)

    // The next row's detail is in the cache: it is drawn at once.
    state.detail = DETAIL
    state.focusedAssignment = { ...ROW, peak_assignment_id: 'pa-2', source: 'manual' }
    await flushPromises()
    expect(wrapper.find('.card-skeleton').exists()).toBe(false)
  })

  it("draws a derived row's measurement tiles as skeletons while it is measured", async () => {
    state.run = { ...RUN_NEW, engine: 'batch' }
    state.measuring = true
    const wrapper = await mountCard()

    expect(byTestId(wrapper, 'measurements-loading').exists()).toBe(true)
    expect(byTestId(wrapper, 'tile-mass').exists()).toBe(false)

    state.measuring = false
    await flushPromises()
    expect(byTestId(wrapper, 'measurements-loading').exists()).toBe(false)
    expect(byTestId(wrapper, 'tile-mass').exists()).toBe(true)
  })

  it('drops the skeletons when the detail fails to load', async () => {
    state.detail = null
    loadDetail.mockImplementation(() => Promise.reject(new Error('down')))
    const wrapper = await mountCard()

    expect(wrapper.find('.card-skeleton').exists()).toBe(false)
    expect(byTestId(wrapper, 'measurements').exists()).toBe(true)
  })
})

describe('card states: a focused peak with no ledger row', () => {
  it('says so with the peak, and offers the formula search', async () => {
    state.focusedAssignment = null
    const wrapper = await mountCard()

    const card = byTestId(wrapper, 'no-row-card')
    expect(card.text()).toContain('No assignment')
    expect(byTestId(wrapper, 'no-row-line').text()).toBe(
      'The selected run did not include this peak.'
    )
    const summary = byTestId(wrapper, 'peak-summary').text()
    expect(summary).toContain(`m/z ${num.mz.format(PEAK.mz)}`)
    expect(summary).toContain(`intensity ${num.peakIntensity.format(PEAK.height)}`)

    const search = byTestId(wrapper, 'find-other-formulas')
    expect(search.text()).toBe('Find other formulas for this peak')
    await search.trigger('click')
    expect(wrapper.vm.showSearch).toBe(true)
  })

  it('names the run on view on the no-row card too', async () => {
    state.focusedAssignment = null
    state.run = RUN_OLD
    const wrapper = await mountCard()

    const card = byTestId(wrapper, 'no-row-card')
    const notice = byTestId(wrapper, 'run-notice-earlier')
    expect(notice.exists()).toBe(true)
    expect(card.element.contains(notice.element)).toBe(true)
    expect(notice.text()).toContain('Read only: an earlier run, run #1 of 2')
  })

  it('says when no run has assigned the sample', async () => {
    state.focusedAssignment = null
    state.run = null
    const wrapper = await mountCard()

    expect(byTestId(wrapper, 'no-row-line').text()).toBe('No run has assigned this sample yet.')
  })
})

describe('card states: a sample with no run of its own', () => {
  // The batch ledger's run for the sample, and a row it serves: the batch's
  // formula, tier and fit for the peak, with none of a run's provenance.
  const LEDGER = {
    peak_assignment_run_id: 'fold-si-1',
    sample_item_id: 'si-1',
    engine: 'batch',
    status: 'completed',
    peak_assignment_run_utc_completed: '2026-11-21T10:00:00Z'
  }
  const DERIVED = {
    ...ROW,
    peak_assignment_id: 'fold-bp-1',
    peak_assignment_run_id: 'fold-si-1',
    batch_peak_id: 'bp-1'
  }
  const serveFromLedger = (runs = [LEDGER]) => {
    state.run = LEDGER
    state.runs = runs
    state.latest = runs.find((run) => run.status === 'completed') ?? null
    state.focusedAssignment = DERIVED
    state.detail = { ...DERIVED, provenance: {}, alternatives: [] }
  }
  const NOTES = ['why-ledger-note', 'iso-ledger-note', 'level-ledger-note']

  it('says so under the answer, offers Assign sample, and says why each part is missing', async () => {
    serveFromLedger()
    const wrapper = await mountCard()

    const note = byTestId(wrapper, 'no-own-run')
    expect(note.exists()).toBe(true)
    expect(byTestId(wrapper, 'no-own-run-text').text()).toBe(
      'This sample has no assignment run of its own: the card shows what the batch ledger has for it.'
    )
    expect(note.find('.note-line').attributes('data-tooltip')).toContain(
      'the other channels of the neutral and the isotopes not found need an assignment run'
    )
    // Under the answer, in the place of a run notice: a state, not a lock.
    expect(byTestId(wrapper, 'answer').element.nextElementSibling).toBe(note.element)
    expect(wrapper.find('.run-notice').exists()).toBe(false)

    expect(byTestId(wrapper, 'why-ledger-note').text()).toContain(
      "The tier's reasons and the other channels of this neutral come from an assignment run"
    )
    expect(byTestId(wrapper, 'iso-ledger-note').text()).toContain(
      'Isotopes expected and not found come from an assignment run of the sample.'
    )
    // The true reason: this sample has no run of its own. Never that the
    // batch states none, which it may well.
    expect(byTestId(wrapper, 'level-ledger-note').text()).toBe(
      'The batch peak has no level for this formula.'
    )
    expect(byTestId(wrapper, 'section-level').text()).toContain(
      'none: this sample has no run of its own, and the batch states none for this peak'
    )
    expect(byTestId(wrapper, 'section-level').text()).not.toContain('the batch ledger states')
    // A verdict can still be recorded on it, as on the sample's own result.
    expect(buttonsLabelled(wrapper, 'Confirm')[0].attributes('disabled')).toBeUndefined()
  })

  it("opens the bar's run configuration over the Assignments ledger", async () => {
    serveFromLedger()
    const wrapper = await mountCard()

    const assign = byTestId(wrapper, 'no-own-run-assign')
    expect(assign.text()).toBe('Assign sample')
    expect(assign.attributes('disabled')).toBeUndefined()
    await assign.trigger('click')
    expect(launcher.configVisible).toBe(true)
    expect(matchMode.mode).toBe('assignments')
  })

  it('offers a viewer Assign sample disabled, with what would enable it', async () => {
    serveFromLedger()
    state.role = 'viewer'
    const wrapper = await mountCard()

    const assign = byTestId(wrapper, 'no-own-run-assign')
    expect(assign.attributes('disabled')).toBeDefined()
    const reason = 'Ask an editor of this workspace to assign the sample'
    expect(assign.element.parentElement.getAttribute('data-tooltip')).toBe(reason)
    const described = assign.attributes('aria-describedby')
    expect(wrapper.find(`[id="${described}"]`).text()).toBe(reason)
    wrapper.vm.assignSample()
    expect(launcher.configVisible).toBe(false)
  })

  describe("Assign sample waits as the bar's does", () => {
    const VIEWER_REASON = 'Ask an editor of this workspace to assign the sample'
    const runOf = (status) => ({ peak_assignment_run_id: `run-${status}`, status })
    const held = async (wrapper, reason) => {
      const assign = byTestId(wrapper, 'no-own-run-assign')
      expect(assign.attributes('disabled')).toBeDefined()
      expect(assign.element.parentElement.getAttribute('data-tooltip')).toBe(reason)
      const described = assign.attributes('aria-describedby')
      expect(wrapper.find(`[id="${described}"]`).text()).toBe(reason)
      // A click while held opens nothing, nor switches the browser.
      wrapper.vm.assignSample()
      await assign.trigger('click')
      expect(launcher.configVisible).toBe(false)
      expect(matchMode.mode).toBe('targets')
      return assign
    }

    for (const status of ['pending', 'running', 'importing']) {
      it(`holds an editor while a run of the sample is ${status}`, async () => {
        serveFromLedger([runOf(status), LEDGER])
        const wrapper = await mountCard()

        expect(byTestId(wrapper, 'no-own-run').exists()).toBe(true)
        const assign = await held(wrapper, ASSIGN_IN_FLIGHT_REASON)
        expect(assign.attributes('data-loading')).toBe('yes')
      })
    }

    it('holds an editor while a launch for the sample is on its way', async () => {
      serveFromLedger()
      launcher.launchingId = 'si-1'
      const wrapper = await mountCard()

      const assign = await held(wrapper, ASSIGN_LAUNCHING_REASON)
      expect(assign.attributes('data-loading')).toBe('yes')
    })

    it("frees it when the launch on its way is another sample's", async () => {
      serveFromLedger()
      launcher.launchingId = 'si-2'
      const wrapper = await mountCard()

      const assign = byTestId(wrapper, 'no-own-run-assign')
      expect(assign.attributes('disabled')).toBeUndefined()
      expect(assign.attributes('data-loading')).toBeUndefined()
    })

    for (const status of ['completed', 'failed', 'cancelled', null]) {
      it(`offers it to an editor with ${status ? `a ${status} run` : 'no run'}`, async () => {
        // A completed run here is the batch ledger's, or a decoy: the sample
        // still has no run of its own.
        const other = status === 'completed' ? { ...runOf(status), decoy: 'swap' } : null
        serveFromLedger(status ? [other ?? runOf(status), LEDGER] : [LEDGER])
        state.latest = LEDGER
        const wrapper = await mountCard()

        const assign = byTestId(wrapper, 'no-own-run-assign')
        expect(assign.attributes('disabled')).toBeUndefined()
        expect(assign.attributes('aria-describedby')).toBeUndefined()
        expect(assign.element.parentElement.getAttribute('data-tooltip')).toBe('')
        await assign.trigger('click')
        expect(launcher.configVisible).toBe(true)
      })
    }

    it('frees it once the run in flight ends', async () => {
      const run = runOf('running')
      serveFromLedger([run, LEDGER])
      const wrapper = await mountCard()
      await held(wrapper, ASSIGN_IN_FLIGHT_REASON)

      state.runs = [{ ...run, status: 'failed' }, LEDGER]
      await flushPromises()
      expect(byTestId(wrapper, 'no-own-run-assign').attributes('disabled')).toBeUndefined()
    })

    for (const hold of [
      'pending',
      'running',
      'importing',
      'launching',
      'failed',
      'cancelled',
      null
    ]) {
      it(`keeps a viewer's reason with ${hold ?? 'no run'}`, async () => {
        const runs = hold && hold !== 'launching' ? [runOf(hold), LEDGER] : [LEDGER]
        serveFromLedger(runs)
        if (hold === 'launching') launcher.launchingId = 'si-1'
        state.role = 'viewer'
        const wrapper = await mountCard()

        const assign = await held(wrapper, VIEWER_REASON)
        // A viewer is refused, not kept waiting: no waiting mark.
        expect(assign.attributes('data-loading')).toBeUndefined()
      })
    }
  })

  it('counts a running run, a failed one and a decoy as no run of its own', async () => {
    const running = { peak_assignment_run_id: 'run-3', status: 'running' }
    const failed = { peak_assignment_run_id: 'run-2', status: 'failed' }
    const decoy = { peak_assignment_run_id: 'run-1', status: 'completed', decoy: 'swap' }
    serveFromLedger([running, failed, decoy, LEDGER])
    state.latest = LEDGER
    const wrapper = await mountCard()

    expect(byTestId(wrapper, 'no-own-run').exists()).toBe(true)
  })

  it("leaves a sample read on the batch ledger by choice to the ledger's notice", async () => {
    serveFromLedger([RUN_NEW, LEDGER])
    const wrapper = await mountCard()

    expect(byTestId(wrapper, 'no-own-run').exists()).toBe(false)
    expect(byTestId(wrapper, 'run-notice-ledger').exists()).toBe(true)
    // The row is still the ledger's: each missing part still says why.
    for (const id of NOTES) expect(byTestId(wrapper, id).exists()).toBe(true)
    // In words that hold beside the notice: the sample does have a run.
    const level = byTestId(wrapper, 'section-level').text()
    expect(level).toContain(
      'none: this assignment comes from the batch ledger, not from a run of the sample'
    )
    expect(level).not.toContain('no run of its own')
  })

  // The row is the batch's reading of this sample's peak, so the level its
  // batch peak states is shown, marked as the batch's, with whose it is.
  it("shows the batch peak's level, and says whose it is, with or without a run", async () => {
    const BATCH_LEVEL = { level: '4a', evidence: 'the Br lock', lift: 'MS/MS' }
    serveFromLedger()
    state.focusedAssignment = { ...DERIVED, level: null, batch_level: BATCH_LEVEL }
    let wrapper = await mountCard()
    expect(byTestId(wrapper, 'section-level').text()).toContain("molecule's formula, supported")
    expect(byTestId(wrapper, 'level-served-note').text()).toBe(
      "The level is the batch's; this sample has no run of its own."
    )
    const chip = byTestId(wrapper, 'section-level').find('.level-stub')
    expect(chip.attributes('data-from-batch')).toBe('yes')
    expect(byTestId(wrapper, 'level-ledger-note').exists()).toBe(false)

    serveFromLedger([RUN_NEW, LEDGER])
    state.focusedAssignment = { ...DERIVED, level: null, batch_level: BATCH_LEVEL }
    wrapper = await mountCard()
    expect(byTestId(wrapper, 'level-served-note').text()).toBe(
      "The level is the batch's: this assignment comes from the batch ledger, not from a run of the sample."
    )
  })

  it('shows none of it on a sample read on its own run', async () => {
    state.focusedAssignment = { ...ROW }
    const wrapper = await mountCard()

    expect(byTestId(wrapper, 'no-own-run').exists()).toBe(false)
    expect(byTestId(wrapper, 'no-own-run-assign').exists()).toBe(false)
    for (const id of NOTES) expect(byTestId(wrapper, id).exists()).toBe(false)
    expect(byTestId(wrapper, 'section-isotopes').exists()).toBe(true)
  })

  it("says nothing of the ledger on the rows of the sample's first run, still running", async () => {
    const running = { peak_assignment_run_id: 'run-1', sample_item_id: 'si-1', status: 'running' }
    state.run = running
    state.runs = [running]
    state.latest = null
    state.focusedAssignment = { ...ROW, peak_assignment_run_id: 'run-1' }
    const wrapper = await mountCard()

    expect(byTestId(wrapper, 'no-own-run').exists()).toBe(false)
    for (const id of NOTES) expect(byTestId(wrapper, id).exists()).toBe(false)
  })

  it('says so on the card of a peak the batch ledger has no row for', async () => {
    serveFromLedger()
    state.focusedAssignment = null
    const wrapper = await mountCard()

    const card = byTestId(wrapper, 'no-row-card')
    expect(card.element.contains(byTestId(wrapper, 'no-own-run').element)).toBe(true)
  })
})

describe('card states: opened from the batch scope', () => {
  // The batch's reading as the ledger row has it: ROW's formula, read by two
  // of the three samples, each of whose run reads a formula.
  const opened = (reading = {}) => ({
    batch_peak_id: 'bp-1',
    sample_batch_id: 'sb-1',
    consensus_formula: 'C6H12O6',
    consensus_ion_formula: 'C6H11O6-',
    consensus_tier: 'candidate',
    consensus_role: null,
    support_fraction: 0.6667,
    n_present: 3,
    n_assigned: 3,
    n_winner: 2,
    is_ambiguous: false,
    tier_reasons: null,
    ...reading,
    members: [
      { sample_item_id: 'si-1', sample_peak_id: 'p-1', intensity: 900 },
      { sample_item_id: 'si-2', sample_peak_id: 'q-7', intensity: 300 },
      { sample_item_id: 'si-3', sample_peak_id: 'r-2', intensity: 10 }
    ]
  })
  const textOf = (wrapper, id) => byTestId(wrapper, id).text().replace(/\s+/g, ' ')

  it("names the batch's consensus, its tier and count, then the sample, which agrees", async () => {
    state.opened = opened()
    const wrapper = await mountCard()

    const line = byTestId(wrapper, 'batch-opened')
    expect(textOf(wrapper, 'batch-reading')).toBe(
      'Batch: C6H12O6 · in 3 samples, 2 of the 3 agree.'
    )
    expect(byTestId(wrapper, 'batch-consensus').classes()).toContain('mono')
    // The ledger's tier chip, beside the consensus: the batch's tier, not the sample's.
    const chips = line.findAllComponents({ name: 'BaseTierTag' })
    expect(chips).toHaveLength(1)
    expect(chips[0].props('tier')).toBe('candidate')
    expect(textOf(wrapper, 'batch-showing')).toBe('Showing Sample one, the brightest.')
    expect(textOf(wrapper, 'batch-agreement')).toBe('This sample agrees.')
    // The batch first, the sample second.
    expect(line.text().indexOf('Batch:')).toBeLessThan(line.text().indexOf('Showing'))

    const step = byTestId(wrapper, 'batch-other-samples')
    expect(step.attributes('data-tooltip')).toContain('Sample two')
    await step.trigger('click')
    expect(stepTo).toHaveBeenCalledWith(1)
  })

  it("goes up to the batch peak's card, and shows none of its parts itself", async () => {
    state.opened = opened()
    const wrapper = await mountCard()
    const up = byTestId(wrapper, 'batch-open-peak')
    expect(up.text()).toBe('Open the batch peak')
    await up.trigger('click')
    expect(openFromSample).toHaveBeenCalledWith('bp-1')
    expect(byTestId(wrapper, 'batch-firmness').exists()).toBe(false)
    expect(byTestId(wrapper, 'why-batch-note').exists()).toBe(false)
  })

  it('counts the samples that agree among those whose run reads a formula', async () => {
    // Two of five samples' runs read no formula: they are left out, not
    // counted as disagreeing.
    state.opened = opened({ n_present: 5, support_fraction: 0.6667 })
    let wrapper = await mountCard()
    expect(textOf(wrapper, 'batch-count')).toBe('in 5 samples, 2 of the 3 with a formula agree')

    state.opened = opened({ support_fraction: 1, n_winner: 3 })
    wrapper = await mountCard()
    expect(textOf(wrapper, 'batch-count')).toBe('in 3 samples, all 3 agree')

    state.opened = opened({ n_present: 5, support_fraction: 1, n_winner: 3 })
    wrapper = await mountCard()
    expect(textOf(wrapper, 'batch-count')).toBe('in 5 samples, all 3 with a formula agree')

    state.opened = opened({ n_present: 4, support_fraction: 1, n_assigned: 1, n_winner: 1 })
    wrapper = await mountCard()
    expect(textOf(wrapper, 'batch-count')).toBe('in 4 samples, the one with a formula agrees')

    state.opened = opened({ support_fraction: 0.3333, n_winner: 1 })
    wrapper = await mountCard()
    expect(textOf(wrapper, 'batch-count')).toBe('in 3 samples, 1 of the 3 agrees')

    // A pin every assigned sample reads against: 0 of them is true.
    state.opened = opened({ support_fraction: 0, n_winner: 0 })
    wrapper = await mountCard()
    expect(textOf(wrapper, 'batch-count')).toBe('in 3 samples, 0 of the 3 agree')
    expect(byTestId(wrapper, 'batch-count').attributes('data-tooltip')).toContain(
      'of those with a formula for it'
    )
  })

  it('gives the sample count alone where no sample is counted for agreement', async () => {
    // A pin no sample's run reads a formula for: no agreement, and no "0%".
    state.opened = opened({ n_present: 4, support_fraction: 0, n_assigned: 0, n_winner: 0 })
    let wrapper = await mountCard()
    expect(textOf(wrapper, 'batch-count')).toBe('in 4 samples')
    expect(textOf(wrapper, 'batch-reading')).not.toContain('%')

    // A row whose consensus counts none: the share alone says no count.
    state.opened = opened({ n_assigned: null, n_winner: null })
    wrapper = await mountCard()
    expect(textOf(wrapper, 'batch-count')).toBe('in 3 samples')

    state.opened = opened({ n_winner: null })
    wrapper = await mountCard()
    expect(textOf(wrapper, 'batch-count')).toBe('in 3 samples')

    state.opened = opened({ n_present: 1, n_assigned: 1, n_winner: 1 })
    wrapper = await mountCard()
    expect(textOf(wrapper, 'batch-count')).toBe('in 1 sample')

    // A source's ion, with no compound: nothing to agree on.
    state.opened = opened({ consensus_formula: null })
    wrapper = await mountCard()
    expect(textOf(wrapper, 'batch-count')).toBe('in 3 samples')
  })

  it('says how many of the samples another engine read, and only where one did', async () => {
    state.opened = opened({ member_engines: { mascope: 2, peaky: 1 } })
    let wrapper = await mountCard()
    expect(textOf(wrapper, 'batch-reading')).toBe(
      'Batch: C6H12O6 · in 3 samples, 2 of the 3 agree · 1 of 3 samples read by peaky.'
    )
    expect(byTestId(wrapper, 'batch-engines').attributes('data-tooltip')).toContain(
      'another engine'
    )

    // Every member the in-app engine's, or a row with no count: no clause.
    for (const engines of [{ mascope: 3 }, null, undefined]) {
      state.opened = opened({ member_engines: engines })
      wrapper = await mountCard()
      expect(byTestId(wrapper, 'batch-engines').exists()).toBe(false)
      expect(textOf(wrapper, 'batch-reading')).toBe(
        'Batch: C6H12O6 · in 3 samples, 2 of the 3 agree.'
      )
    }
  })

  it("marks the batch's tier chip with the cap its own rules hold it at", async () => {
    const held = [
      {
        rule: 'persistence_only',
        detail: "searched because its peak is in 11 of its partition's 12 spectra",
        caps: true
      }
    ]
    state.opened = opened({ tier_reasons: held })
    let wrapper = await mountCard()
    let [chip] = byTestId(wrapper, 'batch-opened').findAllComponents({ name: 'BaseTierTag' })
    expect(chip.props('cap')).toEqual({
      label: 'persistence only',
      tooltip: expect.stringContaining('Keeps this row at candidate')
    })

    state.opened = opened()
    wrapper = await mountCard()
    ;[chip] = byTestId(wrapper, 'batch-opened').findAllComponents({ name: 'BaseTierTag' })
    expect(chip.props('cap')).toBeNull()
  })

  it("names the sample's own formula where its run reads another", async () => {
    state.opened = opened({ consensus_formula: 'C3H6O3', consensus_ion_formula: 'C3H5O3-' })
    const wrapper = await mountCard()

    expect(textOf(wrapper, 'batch-reading')).toContain('Batch: C3H6O3')
    expect(textOf(wrapper, 'batch-agreement')).toBe("This sample's run assigned C6H12O6.")
    expect(byTestId(wrapper, 'batch-own-formula').text()).toBe('C6H12O6')
    // The card still heads with the sample's own formula.
    expect(wrapper.find('.insp-formula').text()).toBe('C6H12O6')
  })

  it("names the source's ion a sample's run claimed the peak as, under a compound", async () => {
    state.opened = opened()
    state.focusedAssignment = {
      ...ROW,
      assigned_formula: null,
      ion_formula: 'C2H3O2-',
      role: 'reagent'
    }
    const wrapper = await mountCard()

    expect(textOf(wrapper, 'batch-agreement')).toBe("This sample's run assigned C2H3O2-.")
  })

  it("says when the sample's run reads no formula on the peak", async () => {
    state.opened = opened()
    state.focusedAssignment = {
      ...ROW,
      assigned_formula: null,
      ion_formula: null,
      tier: 'unassigned'
    }
    const wrapper = await mountCard()

    expect(textOf(wrapper, 'batch-agreement')).toBe(
      "This sample's run assigned no formula to this peak."
    )
  })

  it('says the consensus is not settled in place of agreeing, and still names another formula', async () => {
    state.opened = opened({ is_ambiguous: true })
    let wrapper = await mountCard()
    expect(textOf(wrapper, 'batch-agreement')).toBe("The batch's consensus is not settled.")

    state.opened = opened({ is_ambiguous: true, consensus_formula: 'C3H6O3' })
    wrapper = await mountCard()
    expect(textOf(wrapper, 'batch-agreement')).toBe(
      "The batch's consensus is not settled. This sample's run assigned C6H12O6."
    )
  })

  it('compares by the ion where the batch names an ion and no compound', async () => {
    state.opened = opened({
      consensus_formula: null,
      consensus_ion_formula: 'C6H11O6-',
      consensus_tier: 'unassigned',
      consensus_role: 'reagent'
    })
    state.focusedAssignment = { ...ROW, assigned_formula: null, role: 'reagent' }
    let wrapper = await mountCard()
    expect(textOf(wrapper, 'batch-reading')).toBe('Batch: C6H11O6- · in 3 samples.')
    expect(
      byTestId(wrapper, 'batch-opened').findComponent({ name: 'BaseTierTag' }).props('role')
    ).toBe('reagent')
    expect(textOf(wrapper, 'batch-agreement')).toBe('This sample agrees.')

    state.focusedAssignment = { ...ROW, assigned_formula: null, ion_formula: 'C2H3O2-' }
    wrapper = await mountCard()
    expect(textOf(wrapper, 'batch-agreement')).toBe("This sample's run assigned C2H3O2-.")
  })

  it('says when the batch has no consensus formula', async () => {
    state.opened = opened({
      consensus_formula: null,
      consensus_ion_formula: null,
      consensus_tier: 'unassigned',
      support_fraction: null
    })
    const wrapper = await mountCard()
    expect(textOf(wrapper, 'batch-reading')).toBe('Batch: no consensus formula · in 3 samples.')
    expect(textOf(wrapper, 'batch-agreement')).toBe("This sample's run assigned C6H12O6.")
  })

  it('re-reads the agreement for the sample stepped to', async () => {
    state.opened = opened()
    const wrapper = await mountCard()
    expect(textOf(wrapper, 'batch-agreement')).toBe('This sample agrees.')

    // What stepTo lands on: the next member's sample and peak, and its run's row.
    state.sampleId = 'si-2'
    state.focusedPeak = { ...PEAK, peak_id: 'q-7' }
    state.focusedAssignment = { ...ROW, sample_item_id: 'si-2', assigned_formula: 'C7H16O5' }
    await flushPromises()

    expect(textOf(wrapper, 'batch-showing')).toBe('Showing Sample two, 2 of 3, by intensity.')
    expect(textOf(wrapper, 'batch-agreement')).toBe("This sample's run assigned C7H16O5.")
  })

  it('leaves the agreement out on a sample with no run of its own', async () => {
    const ledger = {
      peak_assignment_run_id: 'fold-si-1',
      sample_item_id: 'si-1',
      engine: 'batch',
      status: 'completed'
    }
    state.run = ledger
    state.runs = [ledger]
    state.latest = ledger
    state.opened = opened({ consensus_formula: 'C3H6O3' })
    const wrapper = await mountCard()

    expect(textOf(wrapper, 'batch-reading')).toContain('Batch: C3H6O3')
    expect(byTestId(wrapper, 'batch-agreement').exists()).toBe(false)
    expect(byTestId(wrapper, 'no-own-run').exists()).toBe(true)
  })

  it('leaves the agreement out on a sample read on the batch ledger by choice', async () => {
    const ledger = {
      peak_assignment_run_id: 'fold-si-1',
      sample_item_id: 'si-1',
      engine: 'batch',
      status: 'completed'
    }
    state.run = ledger
    state.runs = [RUN_NEW, ledger]
    state.latest = RUN_NEW
    state.opened = opened({ consensus_formula: 'C3H6O3' })
    const wrapper = await mountCard()

    expect(textOf(wrapper, 'batch-reading')).toContain('Batch: C3H6O3')
    expect(byTestId(wrapper, 'batch-agreement').exists()).toBe(false)
    // The sample has a run of its own: the ledger's notice, not the no-own-run note.
    expect(byTestId(wrapper, 'no-own-run').exists()).toBe(false)
    expect(byTestId(wrapper, 'run-notice-ledger').exists()).toBe(true)
  })

  it('says the level the members were opened by, from a row of the batch ledger', async () => {
    state.opened = { ...opened(), level: '4a' }
    const wrapper = await mountCard()

    expect(textOf(wrapper, 'batch-showing')).toBe('Showing Sample one, the brightest of 3 at 4a.')
  })

  it('names a later member by its place, and wraps from the last to the first', async () => {
    state.opened = opened()
    state.sampleId = 'si-3'
    state.focusedPeak = { ...PEAK, peak_id: 'r-2' }
    const wrapper = await mountCard()

    expect(textOf(wrapper, 'batch-showing')).toBe('Showing Sample three, 3 of 3, by intensity.')
    await byTestId(wrapper, 'batch-other-samples').trigger('click')
    expect(stepTo).toHaveBeenCalledWith(0)
  })

  it('says nothing of the batch on another peak, in another batch, or from a sample row', async () => {
    state.opened = opened()
    state.focusedPeak = { ...PEAK, peak_id: 'p-other' }
    let wrapper = await mountCard()
    expect(byTestId(wrapper, 'batch-opened').exists()).toBe(false)

    state.focusedPeak = PEAK
    state.opened = { ...opened(), sample_batch_id: 'sb-other' }
    wrapper = await mountCard()
    expect(byTestId(wrapper, 'batch-opened').exists()).toBe(false)

    // Opened from the sample's own ledger: the batch never opened the peak.
    state.opened = null
    wrapper = await mountCard()
    expect(byTestId(wrapper, 'batch-opened').exists()).toBe(false)

    state.opened = { ...opened(), members: opened().members.slice(0, 1) }
    wrapper = await mountCard()
    expect(textOf(wrapper, 'batch-showing')).toBe('Showing Sample one, the brightest.')
    expect(byTestId(wrapper, 'batch-other-samples').exists()).toBe(false)
  })
})

describe('runNotice', () => {
  it('reads nothing on the latest run, or with no completed run to compare', () => {
    expect(runNotice(RUN_NEW, RUN_NEW, [RUN_NEW, RUN_OLD])).toBeNull()
    expect(runNotice(RUN_OLD, null, [RUN_OLD])).toBeNull()
    expect(runNotice(null, RUN_NEW, [RUN_NEW])).toBeNull()
  })

  it('puts a decoy first, even with nothing completed', () => {
    expect(runNotice({ ...RUN_OLD, decoy: 'swap_adducts' }, null, []).kind).toBe('decoy')
  })

  it('names a run by its place and when it finished', () => {
    expect(runName(RUN_OLD, [RUN_NEW, RUN_OLD])).toMatch(/^run #1 of 2, completed /)
    expect(runName({ peak_assignment_run_id: 'x' }, [])).toBe('run')
  })

  it('says a run that has not finished started, at its creation time', () => {
    const created = '2026-11-21T10:00:00Z'
    const run = { peak_assignment_run_id: 'run-3', peak_assignment_run_utc_created: created }
    expect(runName(run, [run, RUN_NEW])).toBe(
      `run #2 of 2, started ${new Date(created).toLocaleString()}`
    )
  })

  it('names the batch ledger by its last write, wherever it is listed', () => {
    const written = '2026-11-21T10:00:00Z'
    const ledger = {
      peak_assignment_run_id: 'fold-si-1',
      engine: 'batch',
      status: 'completed',
      peak_assignment_run_utc_completed: written
    }
    const notice = runNotice(ledger, RUN_NEW, [RUN_NEW, RUN_OLD, ledger])
    expect(notice.kind).toBe('ledger')
    expect(notice.text).toBe(
      `Read only: the batch ledger, derived from the batch peaks, last written ${new Date(written).toLocaleString()}`
    )
    expect(notice.reason).toContain('latest completed run')
    const undated = { ...ledger, peak_assignment_run_utc_completed: null }
    expect(runNotice(undated, RUN_NEW, [RUN_NEW, undated]).text).toBe(
      'Read only: the batch ledger, derived from the batch peaks'
    )
    // The sample's only completed run is its result, ledger or not.
    expect(runNotice(ledger, ledger, [ledger])).toBeNull()
  })

  it('names a run listed before the latest completed one as newer, by its state', () => {
    const newer = (status) => ({ peak_assignment_run_id: 'run-3', status })
    const read = (status) => runNotice(newer(status), RUN_NEW, [newer(status), RUN_NEW, RUN_OLD])
    expect(read('running').kind).toBe('newer')
    expect(read('running').text).toBe('Read only: a newer run still running, run #3 of 3')
    expect(read('pending').text).toContain('a newer run waiting to start')
    expect(read('failed').text).toContain('a newer run that failed')
    expect(read('cancelled').text).toContain('a newer run that was cancelled')
    expect(read('mystery').text).toContain('a newer run that has not completed')
    expect(read('failed').reason).toContain('has not completed')
  })

  it('names a run listed after the latest completed one as earlier, whatever its state', () => {
    const failed = { peak_assignment_run_id: 'run-0', status: 'failed' }
    const notice = runNotice(failed, RUN_NEW, [RUN_NEW, RUN_OLD, failed])
    expect(notice.kind).toBe('earlier')
    expect(notice.text).toBe('Read only: an earlier run, run #1 of 3')
    // A run the list does not hold cannot be placed: it reads as earlier.
    expect(runNotice(failed, RUN_NEW, [RUN_NEW]).kind).toBe('earlier')
  })
})

describe('card states: a row the source or the detector made', () => {
  const REAGENT_ROW = {
    ...ROW,
    assigned_formula: null,
    ion_formula: 'Br-',
    role: 'reagent',
    source: 'reagent',
    tier: 'unassigned',
    fit_score: null,
    mz_error_ppm: 0.42,
    sample_peak_intensity: 5.0e6
  }
  const LINE_ROW = {
    ...REAGENT_ROW,
    peak_assignment_id: 'pa-2',
    sample_peak_id: 'p-2',
    isotope_label: '81Br',
    owner_peak_assignment_id: 'pa-1'
  }
  const MODEL = { mu_ppm: 0.3, anchors: { commits: 40, source_lines: 3, source_capped: 0 } }

  function reagent(provenance = {}) {
    state.focusedAssignment = REAGENT_ROW
    state.family = [REAGENT_ROW, LINE_ROW]
    state.detail = {
      ...REAGENT_ROW,
      alternatives: null,
      provenance: { reagent: { ion: 'Br-', family: 'reagent', mz: 78.91889, ...provenance } }
    }
    state.run = { ...RUN_NEW, config: { measurement_model: MODEL } }
  }

  it("states a reagent row's ion and claim in place of the Why box and the four tiles", async () => {
    reagent()
    const wrapper = await mountCard()

    expect(byTestId(wrapper, 'source-card').exists()).toBe(true)
    expect(byTestId(wrapper, 'why').exists()).toBe(false)
    expect(byTestId(wrapper, 'measurements').exists()).toBe(false)
    expect(byTestId(wrapper, 'source-title').text()).toBe('Why reagent')
    expect(byTestId(wrapper, 'source-lead').text()).toBe(
      "Br- is an ion of the run's chemistry, from the reagent ion and its clusters: the source made it, not the sample."
    )
    expect(byTestId(wrapper, 'source-claim').text()).toBe(
      "Recognised as one of the source ions of the run's chemistry."
    )
  })

  it('shows what was measured of it, each tile under its title', async () => {
    reagent()
    const wrapper = await mountCard()

    const tile = (key) => byTestId(wrapper, `source-tile-${key}`)
    expect(tile('mass').find('.tile-title').text()).toBe('Mass error')
    expect(tile('mass').find('.tile-value').text()).toBe('0.42 ppm')
    expect(tile('mass').find('.tile-caption').text()).toBe(
      `against Br- at m/z ${num.mz.format(78.91889)}`
    )
    expect(tile('intensity').find('.tile-title').text()).toBe('Intensity')
    expect(tile('intensity').find('.tile-value').text()).toBe(num.peakIntensity.format(5.0e6))
    // The ion's 81Br twin, its family's one line.
    expect(tile('isotopes').find('.tile-title').text()).toBe('Isotope peaks found')
    expect(tile('isotopes').find('.tile-value').text()).toBe('1 found')
    expect(tile('anchor').find('.tile-title').text()).toBe('Calibration anchor')
    expect(tile('anchor').find('.tile-value').text()).toBe('3 source lines')
    expect(tile('anchor').find('.tile-caption').text()).toContain('+0.30 ppm')
    expect(tile('batch').find('.tile-title').text()).toBe('Batch')
    // Its isotope pattern still folds under the card, as an analyte's does.
    expect(byTestId(wrapper, 'section-isotopes').exists()).toBe(true)
  })

  it("hovers the isotope tile as an analyte's: what it counts, its abundance error, the M0's", async () => {
    reagent()
    state.focusedAssignment = { ...REAGENT_ROW, abundance_error: 0 }
    state.family = [state.focusedAssignment, LINE_ROW]
    state.detail = { ...state.detail, ...state.focusedAssignment }
    const wrapper = await mountCard()

    const iso = byTestId(wrapper, 'source-tile-isotopes')
    expect(iso.find('.tile-value').attributes('data-tooltip')).toContain(
      'How far the measured isotope abundances are from the predicted ones'
    )
    expect(byTestId(wrapper, 'source-caption-isotopes').attributes('data-tooltip')).toBe(
      M0_ABUNDANCE_TOOLTIP
    )
  })

  it('says in one line each what a reagent row has no reading of', async () => {
    reagent()
    const wrapper = await mountCard()

    expect(byTestId(wrapper, 'source-absent-tier').text()).toBe(
      'No tier contest. A reagent row has no formula assigned, so there is no evidence to weigh and no tier.'
    )
    expect(byTestId(wrapper, 'source-absent-rivals').text()).toContain('No rivals.')
    expect(byTestId(wrapper, 'source-absent-level').text()).toBe(
      'No identification level. An identification level belongs to a formula, and this row has none.'
    )
    expect(byTestId(wrapper, 'source-absent-pattern').exists()).toBe(false)
  })

  it('points to the reading the claim displaced, under Alternatives', async () => {
    reagent()
    state.detail = {
      ...state.detail,
      alternatives: [
        {
          assigned_formula: 'CHBr3',
          ion_formula: 'CHBr3-',
          source: 'database',
          displaced_by_claim: true
        }
      ]
    }
    const wrapper = await mountCard()

    expect(byTestId(wrapper, 'source-absent-rivals').text()).toBe(
      'No rivals. No formula competes with it. The assignment it replaced is under Alternatives.'
    )
  })

  it('names what the stages had read a fragment as, from its provenance', async () => {
    reagent({
      ion: 'C6H7+',
      family: 'fragment',
      parent: { label: 'a monoterpene', ratio: 0.12, max_ratio: 0.5 },
      read_as: { formula: 'C6H6', ionization: '[M+H]+', tier: 'candidate' }
    })
    const wrapper = await mountCard()

    expect(byTestId(wrapper, 'source-absent-rivals').text()).toBe(
      'No rivals. No formula competes with it. The peak was assigned C6H6 [M+H]+ before it was recognised as a source ion.'
    )
  })

  it("counts the samples a claim on the batch's word was decided present in", async () => {
    reagent({
      reason: 'batch_known_species',
      batch_known_species: { verdict: 'present', present: 5, files: 6 }
    })
    const wrapper = await mountCard()

    expect(byTestId(wrapper, 'source-claim').text()).toBe(
      'The batch identified it: Decide known species found it present in 5 of 6 samples.'
    )
    expect(
      byTestId(wrapper, 'source-tile-batch').find('[data-testid="batch-samples"]').text()
    ).toContain('5 of 6')
  })

  // The detail serves the batch peak's own count on every row whose peak sits
  // in one: the tile reads it, and the claim keeps its own count.
  it("reads a claim's batch peak count where the detail serves it", async () => {
    reagent({
      reason: 'batch_known_species',
      batch_known_species: { verdict: 'present', present: 5, files: 6 }
    })
    state.detail = { ...state.detail, batch_n_present: 4, batch_n_samples: 7 }
    const wrapper = await mountCard()

    expect(byTestId(wrapper, 'source-claim').text()).toBe(
      'The batch identified it: Decide known species found it present in 5 of 6 samples.'
    )
    expect(
      byTestId(wrapper, 'source-tile-batch').find('[data-testid="batch-samples"]').text()
    ).toContain('4 of 7')
  })

  it("counts a reagent row the sample's own pass claimed", async () => {
    reagent()
    state.detail = { ...state.detail, batch_n_present: 3, batch_n_samples: 8 }
    const wrapper = await mountCard()

    expect(
      byTestId(wrapper, 'source-tile-batch').find('[data-testid="batch-samples"]').text()
    ).toContain('3 of 8')
  })

  it('states an artifact row, dashes what it has no reading of and drops its isotope pattern', async () => {
    const row = {
      ...ROW,
      assigned_formula: null,
      ion_formula: null,
      role: 'artifact',
      source: 'artifact',
      tier: 'unassigned',
      fit_score: null,
      mz_error_ppm: null
    }
    state.focusedAssignment = row
    state.detail = { ...row, alternatives: null, provenance: { artifact: { kind: 'ft_sidelobe' } } }
    const wrapper = await mountCard()

    // Headed by what it is, not by the word an unexplained peak gets.
    expect(wrapper.find('.insp-formula').text()).toBe('Artifact')
    expect(wrapper.find('.insp-formula').attributes('data-tooltip')).toBe(
      'A peak the detector made, not an ion'
    )
    expect(byTestId(wrapper, 'source-title').text()).toBe('Why artifact')
    expect(byTestId(wrapper, 'source-lead').text()).toMatch(/^A side lobe: /)
    expect(byTestId(wrapper, 'source-tile-mass').find('.tile-value').text()).toBe('—')
    const isotopes = byTestId(wrapper, 'source-tile-isotopes')
    expect(isotopes.find('.tile-value').text()).toBe('—')
    expect(isotopes.find('.tile-caption').text()).toBe('no ion, so no isotope peaks')
    expect(isotopes.find('.tile-value').attributes('data-tooltip')).toBe(
      'An artifact is no ion: it has no isotope pattern to find peaks of'
    )
    expect(byTestId(wrapper, 'source-absent-pattern').text()).toBe(
      'No isotope pattern. An artifact is no ion, so it has no isotope peaks.'
    )
    expect(byTestId(wrapper, 'section-isotopes').exists()).toBe(false)
  })

  it("leaves an analyte's card as it was", async () => {
    state.focusedAssignment = ROW
    const wrapper = await mountCard()

    expect(byTestId(wrapper, 'source-card').exists()).toBe(false)
    expect(byTestId(wrapper, 'measurements').exists()).toBe(true)
    expect(byTestId(wrapper, 'section-isotopes').exists()).toBe(true)
  })
})

describe('card states: a peak without a formula (MAS-1656)', () => {
  const UNREAD = {
    ...ROW,
    assigned_formula: null,
    ion_formula: null,
    tier: 'unassigned',
    role: 'unassigned',
    fit_score: null
  }
  const RUN_SEARCHED = {
    ...RUN_NEW,
    config: {
      // Off, as on an arriving sample: the one run whose search_off the
      // switch would reach.
      run_untargeted: false,
      peak_intensity_threshold: 500,
      max_untargeted_peaks: 200,
      search_scope: { ceiling: 5000 },
      resolved_profile: {
        profile: 'nitrate',
        element_ranges: 'C1-30 H0-60 N0-3 O0-15',
        mz_precision_ppm: 3
      }
    }
  }
  const REFUSED = [
    { formula: 'C9H8O4', mz_error_ppm: 1.24, score: 0.41, refused_by: 'senior' },
    { formula: 'C8H4N2O3', mz_error_ppm: -2.5, score: null, refused_by: 'required_lines' }
  ]
  function unread(record) {
    state.focusedAssignment = { ...UNREAD }
    state.detail = { ...UNREAD, provenance: record ? { unexplained: record } : {} }
  }

  it.each([
    ['search_off', {}, 'Not searched: this run searched no formula.', 'search'],
    [
      'below_height_limit',
      {},
      `under the run's peak intensity threshold of ${num.peakIntensity.format(500)}.`,
      'limits'
    ],
    ['past_peak_limit', {}, 'its limit of 200 on untargeted peaks left it out', 'limits'],
    [
      'no_formula_in_window',
      {},
      'Searched over C1-30 H0-60 N0-3 O0-15 within 3 ppm: no formula of the opened elements',
      'chemistry'
    ],
    [
      'every_candidate_refused',
      { refused: 7 },
      'Searched over C1-30 H0-60 N0-3 O0-15 within 3 ppm: 7 formulas were found, and a test refused every one.',
      null
    ],
    [
      'reading_taken_away',
      { rule: 'election' },
      'a later step of the run took it away: the election of one reading per peak',
      null
    ],
    ['cleared_by_hand', {}, "A person's edit of another row took this peak's reading away.", null]
  ])('says why for %s, with its next step', async (reason, extra, text, step) => {
    state.run = RUN_SEARCHED
    state.runs = [RUN_SEARCHED, RUN_OLD]
    state.latest = RUN_SEARCHED
    unread({ reason, ...extra })
    const wrapper = await mountCard()

    expect(byTestId(wrapper, 'why').exists()).toBe(false)
    const sentence = byTestId(wrapper, 'unexplained-sentence')
    expect(sentence.attributes('data-reason')).toBe(reason)
    expect(sentence.text()).toContain(text)
    expect(byTestId(wrapper, 'unexplained-not-recorded').exists()).toBe(false)
    const next = byTestId(wrapper, 'next-step')
    expect(next.exists()).toBe(step != null)
    if (step) expect(next.attributes('data-kind')).toBe(step)
  })

  it.each([
    [
      'search_off',
      { run_untargeted: true },
      "this run's untargeted search was on, but no ionization of the sample's polarity was open"
    ],
    ['past_peak_limit', { max_untargeted_peaks: null }, 'the ceiling on the untargeted peaks'],
    ['past_peak_limit', { max_untargeted_peaks: 5000 }, 'the ceiling on the untargeted peaks']
  ])(
    'offers no step for %s where the setting cannot reach the peak (%o)',
    async (reason, config, text) => {
      const run = { ...RUN_SEARCHED, config: { ...RUN_SEARCHED.config, ...config } }
      state.run = run
      state.runs = [run, RUN_OLD]
      state.latest = run
      unread({ reason })
      const wrapper = await mountCard()

      expect(byTestId(wrapper, 'unexplained-sentence').text()).toContain(text)
      expect(byTestId(wrapper, 'next-step').exists()).toBe(false)
    }
  )

  it('says a run made before the record did not record why, and guesses nothing', async () => {
    unread(null)
    const wrapper = await mountCard()

    expect(byTestId(wrapper, 'unexplained-not-recorded').text()).toContain(
      'This run did not record why the peak has no formula.'
    )
    expect(byTestId(wrapper, 'unexplained-sentence').exists()).toBe(false)
    expect(byTestId(wrapper, 'refused').exists()).toBe(false)
    expect(byTestId(wrapper, 'next-step').exists()).toBe(false)
  })

  it('lists the closest refused formulas as refused, with no tier and no level', async () => {
    unread({ reason: 'every_candidate_refused', refused: 4, refused_candidates: REFUSED })
    const wrapper = await mountCard()

    const refused = byTestId(wrapper, 'refused')
    expect(refused.text()).toContain('Refused, not suggestions')
    expect(
      refused
        .findAll('[data-testid="refused-row"]')
        .map((row) => row.findAll('span').map((cell) => cell.text()))
    ).toEqual([
      ['C9H8O4', '+1.2 ppm', "Senior's rules"],
      ['C8H4N2O3', '-2.5 ppm', 'missing line']
    ])
    expect(refused.find('.tier-tag').exists()).toBe(false)
    expect(refused.find('.level-stub').exists()).toBe(false)
    // Never the card's formula: the headline still reads Unassigned.
    expect(wrapper.find('.insp-formula').text()).toBe('Unassigned')
  })

  it("reads the slim row's columns before the detail lands", async () => {
    state.focusedAssignment = { ...UNREAD, unexplained: 'past_peak_limit' }
    state.detail = null
    const wrapper = await mountCard()

    expect(byTestId(wrapper, 'unexplained-sentence').attributes('data-reason')).toBe(
      'past_peak_limit'
    )
  })

  it('opens Assign sample from the next step', async () => {
    unread({ reason: 'below_height_limit' })
    const wrapper = await mountCard()

    expect(byTestId(wrapper, 'next-step').text()).toContain('Lower Peak intensity threshold')
    await byTestId(wrapper, 'next-step-open').trigger('click')
    expect(launcher.configVisible).toBe(true)
    expect(matchMode.mode).toBe('assignments')
  })

  it('says nothing of it on a row with a formula or a row the source made', async () => {
    const wrapper = await mountCard()
    expect(byTestId(wrapper, 'unexplained').exists()).toBe(false)

    // An artifact names no ion and no formula: the detector made it, which
    // its own statement says (CardSource).
    state.focusedAssignment = { ...UNREAD, role: 'artifact' }
    state.detail = { ...state.focusedAssignment, provenance: {} }
    await flushPromises()
    expect(byTestId(wrapper, 'unexplained').exists()).toBe(false)
  })
})
