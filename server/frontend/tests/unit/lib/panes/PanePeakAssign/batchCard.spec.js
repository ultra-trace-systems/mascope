import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

// The inspector card's batch scope (docs/dev/assignment_ledger_and_card.md,
// section 4.4): the sample card's own answer, notice and Why box on a batch
// peak's model, with the level block and the samples strip. Mounted whole,
// with the reads it makes answered here.

const get = vi.fn()
const post = vi.fn()
vi.mock('@/api', () => ({
  api: { http: { get: (...args) => get(...args), post: (...args) => post(...args) } }
}))

let app
vi.mock('@/stores', () => ({ useApp: () => app }))

const openMember = vi.fn(() => Promise.resolve('peak'))
vi.mock('@/lib/panes/PaneBrowserMatch/stores/batchPeakJump.js', () => ({
  useBatchPeakJump: () => ({ openMember })
}))

vi.mock('@/lib/base', () => ({
  BaseTierTag: {
    name: 'BaseTierTag',
    props: ['tier', 'role', 'cap'],
    template: '<span class="tier-tag" :data-tier="tier" :data-role="role" :data-cap="cap?.label" />'
  },
  BaseLevelTag: {
    name: 'BaseLevelTag',
    props: ['level', 'tooltip', 'fromBatch'],
    template: '<span class="level-tag" :data-level="level" />'
  },
  BaseVerdictBadge: {
    props: ['record'],
    template: '<span class="verdict-badge" :data-verdict="record?.verdict" />'
  },
  BaseClaimEvidence: { template: '<div />' },
  BaseClaimStructure: { template: '<div />' },
  BaseClaimWindow: { template: '<div />' },
  BaseEvidenceBadge: {
    props: ['mark', 'record'],
    template: '<span class="badge" :data-mark="mark" />'
  },
  BaseLoadError: {
    props: ['error', 'fallback', 'onRetry'],
    template:
      '<div class="load-error"><button @click="onRetry">{{ error ?? fallback }}</button></div>'
  }
}))

const { default: PaneBatchPeak } = await import('@/lib/panes/PanePeakAssign/PaneBatchPeak.vue')
const { useBatchPeakCard } = await import('@/lib/panes/PaneBrowserMatch/stores/batchPeakCard.js')

enableAutoUnmount(afterEach)

// Listed out of acquisition order: s-3 was acquired first.
const SAMPLES = [
  { sample_item_id: 's-1', sample_item_name: 'One', datetime: '2026-01-01T10:00:00' },
  { sample_item_id: 's-2', sample_item_name: 'Two', datetime: '2026-01-01T11:00:00' },
  { sample_item_id: 's-3', sample_item_name: 'Three', datetime: '2026-01-01T09:00:00' },
  { sample_item_id: 's-4', sample_item_name: 'Four', datetime: '2026-01-01T12:00:00' }
]

const ROW = {
  batch_peak_id: 'bp-1',
  mz: 103.0035,
  consensus_formula: 'C3H6O3',
  consensus_ion_formula: 'C3H5O3-',
  ionization_mechanism_id: 'm-1',
  consensus_tier: 'assigned',
  consensus_role: null,
  n_present: 3,
  n_assigned: 3,
  n_winner: 3,
  is_ambiguous: false,
  max_intensity: 900,
  member_level: '4a',
  member_levels: { '4a': 3 },
  level: null,
  tier_reasons: null,
  line_owner_id: null
}

const SERIES = {
  peak_series: {
    sample_item_ids: ['s-1', 's-2', 's-3'],
    sample_peak_ids: ['p1', 'p2', 'p3'],
    intensities: [300, 900, 90],
    tiers: ['assigned', 'assigned', 'candidate']
  }
}
const reading = (id, extra = {}) => ({
  sample_item_id: id,
  peak_assignment_id: `pa-${id}`,
  assigned_formula: 'C3H6O3',
  ion_formula: 'C3H5O3-',
  tier: 'assigned',
  role: 'M0',
  unstated: null,
  member_stage: null,
  ...extra
})
const SPLIT = [
  reading('s-1'),
  reading('s-2'),
  reading('s-3', { assigned_formula: 'C3H5O4', tier: 'candidate', unstated: 'other_formula' })
]

let series
let readings
let levels

// The batch-level verdicts as the store serves them: one list, read by the
// ledger's Verdict column and the card's bar alike (`forAnchor`), and written
// by either (`verify`), which lands the new record in it.
function verdictStore() {
  const store = reactive({
    list: [],
    forAnchor: (row) => store.list.find((r) => r.batch_peak_id === row.batch_peak_id) ?? null,
    isStale: (record, row) =>
      record.assigned_formula != null && record.assigned_formula !== row.consensus_formula,
    verify: vi.fn(async (body) => {
      store.list.push({
        batch_peak_id: body.batch_peak_id,
        verdict: body.verdict,
        assigned_formula: body.expected_formula
      })
    }),
    retract: vi.fn()
  })
  return store
}

function makeApp(row) {
  return reactive({
    data: {
      batch: { focusedId: 'b-1' },
      batchPeak: {
        list: row ? [row] : [],
        rowsRun: null,
        pending: false,
        error: null,
        load: vi.fn()
      },
      batchPeakRun: { viewingId: null, viewing: null, ordinal: () => 2 },
      batchPeakVerification: verdictStore(),
      workspace: { focused: { my_role: 'editor' } },
      ionization: {
        mechanism: {
          list: [{ ionization_mechanism_id: 'm-1', ionization_mechanism: '[M-H]-' }]
        }
      },
      sample: { list: SAMPLES, focusedId: null, unfocus: vi.fn() }
    },
    auth: { user: { id: 'u-1' } },
    ui: {
      matchMode: { mode: 'targets' },
      tab: { active: 'sample' },
      help: { docUrl: (path = '') => `/docs/${path}` }
    }
  })
}

const STUBS = {
  Button: {
    props: ['label', 'disabled'],
    emits: ['click'],
    template: '<button :disabled="disabled" @click="$emit(\'click\', $event)">{{ label }}</button>'
  },
  Popover: { template: '<div />' },
  Select: { template: '<div />' },
  InputText: { template: '<input />' },
  Skeleton: { template: '<span class="skeleton" />' }
}

let store
async function mountCard({ settle = true } = {}) {
  store = useBatchPeakCard()
  store.open('bp-1')
  const wrapper = mount(PaneBatchPeak, {
    attachTo: document.body,
    global: {
      stubs: STUBS,
      directives: {
        tooltip: (el, binding) => el.setAttribute('data-tooltip', binding.value ?? ''),
        help: {}
      }
    }
  })
  if (settle) await flushPromises()
  return wrapper
}

const byId = (wrapper, id) => wrapper.find(`[data-testid="${id}"]`)
const allById = (wrapper, id) => wrapper.findAll(`[data-testid="${id}"]`)
const textOf = (wrapper, id) => byId(wrapper, id).text().replace(/\s+/g, ' ')
const memberReads = () => get.mock.calls.filter(([url]) => url.includes('/members/'))
const levelReads = () => get.mock.calls.filter(([url]) => url.includes('/levels/'))

beforeEach(() => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  app = makeApp({ ...ROW })
  series = SERIES
  readings = [reading('s-1'), reading('s-2'), reading('s-3', { tier: 'candidate' })]
  levels = {
    member_levels: { '4a': 3 },
    member_level: '4a',
    unstated: {},
    data: ['s-2', 's-1', 's-3'].map((id, i) => ({
      sample_item_id: id,
      sample_item_name: id,
      sample_peak_id: `p-${id}`,
      level: '4a',
      intensity: 900 - i
    }))
  }
  post.mockImplementation(() => Promise.resolve([series]))
  get.mockImplementation((url) =>
    Promise.resolve(url.includes('/members/') ? readings : { data: levels })
  )
})

describe('the batch card: an agreed batch peak', () => {
  // A part the model lacks, a template ref above all, is a warning here and a
  // broken card in the production build.
  it('serves every part the shared sections read', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    await mountCard()
    expect(warn).not.toHaveBeenCalled()
    warn.mockRestore()
  })

  it('heads with the consensus, its ion line and the tier and level chips', async () => {
    const wrapper = await mountCard()

    expect(wrapper.find('.insp-formula').text()).toBe('C3H6O3')
    expect(textOf(wrapper, 'ion-line')).toMatch(/^\[M-H\]- → C3H5O3- · m\/z 103\.0035 · M0$/)
    expect(wrapper.find('[data-part="mz"]').attributes('data-tooltip')).toContain(
      'groups the peaks'
    )
    expect(wrapper.find('[data-testid="chips"] .tier-tag').attributes('data-tier')).toBe('assigned')
    expect(wrapper.find('[data-testid="chips"] .level-tag').attributes('data-level')).toBe('4a')
    expect(textOf(wrapper, 'batch-agreement-count')).toBe('in 3 of 4 samples, all 3 agree')
    expect(byId(wrapper, 'batch-other-reading').exists()).toBe(false)
    expect(byId(wrapper, 'batch-split').exists()).toBe(false)
    expect(byId(wrapper, 'batch-open-sample').exists()).toBe(false)
    // A sample card's line is not the batch card's.
    expect(byId(wrapper, 'batch-opened').exists()).toBe(false)
  })

  it('shows the answer, the level block, the strip and Why, in that order', async () => {
    const wrapper = await mountCard()
    const order = ['answer', 'batch-level-block', 'samples-strip', 'why'].map(
      (id) => byId(wrapper, id).element
    )
    expect(order.every(Boolean)).toBe(true)
    for (let i = 1; i < order.length; i++) {
      expect(
        order[i - 1].compareDocumentPosition(order[i]) & Node.DOCUMENT_POSITION_FOLLOWING
      ).toBeTruthy()
    }
  })

  it("opens a level's sample with the members at that level", async () => {
    const wrapper = await mountCard()

    expect(levelReads()).toEqual([['/batch-peaks/batch/b-1/levels/bp-1', expect.any(Object)]])
    await byId(wrapper, 'level-open').trigger('click')

    expect(openMember).toHaveBeenCalledWith(
      expect.objectContaining({ batch_peak_id: 'bp-1' }),
      levels.data[0],
      levels.data,
      '4a'
    )
  })

  it("shows the batch's own level over its members', and theirs until they are read", async () => {
    app = makeApp({ ...ROW, level: '3c', level_evidence: 'the lock' })
    get.mockImplementation((url) =>
      url.includes('/levels/') ? new Promise(() => {}) : Promise.resolve(readings)
    )
    const wrapper = await mountCard()
    expect(textOf(wrapper, 'level-batch')).toContain('the lock')
    expect(textOf(wrapper, 'level-split-row')).toContain('3 samples')
    expect(byId(wrapper, 'level-shown-mark').text()).toBe("samples' level")
  })

  it('draws a tick per sample in acquisition order, and a gap where none is', async () => {
    const wrapper = await mountCard()

    const slots = wrapper.findAll('.slot').map((slot) => slot.attributes('aria-label') ?? 'gap')
    expect(slots.map((label) => label.split(' · ')[0])).toEqual([
      'Open Three',
      'Open One',
      'Open Two',
      'gap'
    ])
    const ticks = allById(wrapper, 'strip-tick')
    expect(ticks.map((tick) => tick.attributes('data-tone'))).toEqual([
      'candidate',
      'assigned',
      'assigned'
    ])
    expect(ticks.map((tick) => tick.find('.bar').element.style.height)).toEqual([
      '10.0%',
      '33.3%',
      '100.0%'
    ])
    expect(textOf(wrapper, 'strip-legend')).toBe('assignedcandidate')
    expect(textOf(wrapper, 'strip-caption')).toBe('In 3 of 4 samples, by acquisition time')
    await ticks[0].trigger('pointerenter')
    expect(textOf(wrapper, 'strip-caption')).toMatch(/^Three · intensity .* · candidate · C3H6O3$/)
    await ticks[0].trigger('pointerleave')
    expect(textOf(wrapper, 'strip-caption')).toMatch(/^In 3 of 4 samples/)
  })

  it('describes the tick under the pointer, else the one with the focus', async () => {
    series = {
      peak_series: { ...SERIES.peak_series, sample_item_ids: ['s-3', 's-2', 's-4'] }
    }
    const wrapper = await mountCard()
    const caption = () => textOf(wrapper, 'strip-caption').split(' ')[0]
    const [three, two] = allById(wrapper, 'strip-tick')
    const gap = byId(wrapper, 'strip-gap')

    // Off a tick and onto the gap beside it, still on the strip.
    await three.trigger('pointerenter')
    expect(caption()).toBe('Three')
    await three.trigger('pointerleave')
    await gap.trigger('pointerenter')
    expect(caption()).toBe('In')

    two.element.focus()
    await wrapper.vm.$nextTick()
    expect(caption()).toBe('Two')
    await three.trigger('pointerenter')
    expect(caption()).toBe('Three')
    await three.trigger('pointerleave')
    expect(caption()).toBe('Two')
    two.element.blur()
    await wrapper.vm.$nextTick()
    expect(caption()).toBe('In')
  })

  // A hydrate the batch claimed in samples with no run of their own.
  it('colours and names the members the batch claimed for the source by its role', async () => {
    app = makeApp({ ...ROW, consensus_formula: null, consensus_role: 'reagent' })
    series = {
      peak_series: { ...SERIES.peak_series, tiers: Array(3).fill('unassigned') }
    }
    readings = ['s-1', 's-2', 's-3'].map((id) => ({
      sample_item_id: id,
      peak_assignment_id: null,
      role: null,
      unstated: 'no_run',
      batch_stage: null,
      member_stage: 'water_ladders'
    }))
    const wrapper = await mountCard()
    const ticks = allById(wrapper, 'strip-tick')
    expect(ticks.map((tick) => tick.attributes('data-tone'))).toEqual(Array(3).fill('reagent'))
    expect(ticks[0].attributes('aria-label')).toMatch(/ · reagent$/)
    expect(textOf(wrapper, 'strip-legend')).toBe('reagent')
  })

  // Its vote is the batch's, so the card names its run's formula as just that.
  it("says what a rewritten member's run reads, and counts it as no other reading", async () => {
    readings[2] = reading('s-3', { assigned_formula: 'C3H5O4', member_stage: 'series' })
    const wrapper = await mountCard()
    expect(byId(wrapper, 'batch-other-reading').exists()).toBe(false)
    const tick = allById(wrapper, 'strip-tick')[0]
    expect(tick.attributes('data-tone')).toBe('candidate')
    expect(tick.attributes('aria-label')).toMatch(
      /its own run assigned C3H5O4, which the batch changed$/
    )
  })

  it("says no run reads what an earlier stage wrote on a rewritten member's row", async () => {
    readings[2] = reading('s-3', {
      assigned_formula: 'C3H5O4',
      member_stage: 'series',
      batch_stage: 'known_species'
    })
    const wrapper = await mountCard()
    expect(byId(wrapper, 'batch-other-reading').exists()).toBe(false)
    expect(allById(wrapper, 'strip-tick')[0].attributes('aria-label')).toMatch(/ · candidate$/)
  })

  it("opens a tick's sample, to step through every member from the brightest", async () => {
    const wrapper = await mountCard()
    await allById(wrapper, 'strip-tick')[0].trigger('click')

    const [row, member, members, level] = openMember.mock.calls[0]
    expect(row.batch_peak_id).toBe('bp-1')
    expect(member).toMatchObject({ sample_item_id: 's-3', sample_peak_id: 'p3' })
    expect(members.map((m) => m.sample_item_id)).toEqual(['s-2', 's-1', 's-3'])
    expect(level).toBeNull()
  })

  it('says the tier is a vote of the samples, with their tiers', async () => {
    const wrapper = await mountCard()
    expect(byId(wrapper, 'why-title').text()).toBe('Why assigned')
    expect(textOf(wrapper, 'why-batch-note')).toBe(
      'The tier comes from a vote of the samples assigned C3H6O3, weighted by fit and intensity: ' +
        '2 assigned, 1 candidate.'
    )
  })
})

describe('the batch card: the other cases', () => {
  it('names what the others read, and the rules and readings that hold a split one', async () => {
    readings = SPLIT
    app = makeApp({
      ...ROW,
      consensus_tier: 'candidate',
      n_winner: 2,
      tier_reasons: [{ rule: 'persistence_only', detail: 'searched on its presence', caps: true }],
      continuity: {},
      continuity_grade: 'red'
    })
    const wrapper = await mountCard()

    expect(textOf(wrapper, 'batch-firmness')).toBe(
      'in 3 of 4 samples, 2 of the 3 agree · 1 has C3H5O4'
    )
    expect(byId(wrapper, 'batch-other-reading').find('.mono').text()).toBe('C3H5O4')
    // The chip's cap mark, as the ledger's chip has it.
    expect(wrapper.find('[data-testid="chips"] .tier-tag').attributes('data-cap')).toBe(
      'persistence only'
    )
    expect(byId(wrapper, 'why-title').text()).toBe('Why candidate')
    const reason = byId(wrapper, 'reason')
    expect(reason.text()).toContain('persistence only')
    expect(reason.classes()).toContain('tone-holds-back')
    const marks = allById(wrapper, 'why-batch-reading')
    expect(marks.map((mark) => mark.find('.badge').attributes('data-mark'))).toEqual(['ratio'])
    expect(marks[0].text()).toContain('Ratio stability')
    // Settled, so the ticks stay coloured by tier.
    expect(allById(wrapper, 'strip-tick')[0].attributes('data-tone')).toBe('candidate')
  })

  it('says an unassigned one is, with its m/z, the strip and what kept it out', async () => {
    app = makeApp({
      ...ROW,
      consensus_formula: null,
      consensus_ion_formula: null,
      ionization_mechanism_id: null,
      consensus_tier: null,
      n_assigned: null,
      n_winner: null,
      member_level: null,
      member_levels: null
    })
    readings = [
      reading('s-1', { assigned_formula: null, ion_formula: null, unstated: 'no_formula' }),
      reading('s-2', { assigned_formula: null, ion_formula: null, unstated: 'no_formula' }),
      reading('s-3', {
        peak_assignment_id: null,
        assigned_formula: null,
        ion_formula: null,
        tier: null,
        unstated: 'no_run'
      })
    ]
    const wrapper = await mountCard()

    expect(wrapper.find('.insp-formula').text()).toBe('Unassigned')
    expect(textOf(wrapper, 'peak-summary')).toContain('m/z 103.0035')
    expect(textOf(wrapper, 'peak-summary')).toContain('max intensity')
    expect(textOf(wrapper, 'batch-agreement-count')).toBe('in 3 of 4 samples')
    expect(byId(wrapper, 'batch-level-block').exists()).toBe(false)
    expect(levelReads()).toHaveLength(0)
    expect(allById(wrapper, 'strip-tick')).toHaveLength(3)
    expect(byId(wrapper, 'why-title').text()).toBe('Why unassigned')
    expect(allById(wrapper, 'why-batch-note').map((note) => note.text())).toEqual([
      'No sample has a formula for this peak that the batch can count.',
      expect.stringContaining('The batch did not record why it found no formula here'),
      "2 samples' runs assign no formula to it.",
      '1 sample has no run of its own.'
    ])
  })

  it("says an earlier run's snapshot keeps no record of why, with no cause or remedy", async () => {
    app = makeApp({
      ...ROW,
      consensus_formula: null,
      consensus_ion_formula: null,
      ionization_mechanism_id: null,
      consensus_tier: null,
      n_assigned: null,
      n_winner: null,
      member_level: null,
      member_levels: null,
      unexplained: null
    })
    app.data.batchPeakRun.viewingId = 'run-old'
    app.data.batchPeakRun.viewing = { batch_peak_run_id: 'run-old', action: 'assign' }
    app.data.batchPeak.rowsRun = 'run-old'
    const wrapper = await mountCard()

    expect(byId(wrapper, 'why-title').text()).toBe('Why unassigned')
    const notes = allById(wrapper, 'why-batch-note').map((note) => note.text())
    expect(notes).toContain(
      "An earlier run's snapshot keeps no record of why the batch found no formula here."
    )
    expect(notes.join(' ')).not.toMatch(/folded|Re-assign/)
  })

  it('names both formulas of a blend, and colours the ticks by formula', async () => {
    app = makeApp({
      ...ROW,
      n_winner: 2,
      is_ambiguous: true,
      blend: { formulas: ['C3H6O3', 'C3H5O4'], ions: [], n: [2, 1], axis: 'time', time: null }
    })
    readings = SPLIT
    const wrapper = await mountCard()

    expect(textOf(wrapper, 'batch-split')).toBe(
      'Probable blend of C3H6O3 and C3H5O4, separated by acquisition time.'
    )
    expect(allById(wrapper, 'strip-tick').map((tick) => tick.attributes('data-tone'))).toEqual([
      'second',
      'first',
      'first'
    ])
    expect(textOf(wrapper, 'strip-legend')).toBe('C3H6O3C3H5O4')
    expect(wrapper.findAll('[data-testid="why-batch-reading"] .badge')).toHaveLength(1)
  })

  it('names the two formulas of an unsettled consensus with no blend found', async () => {
    app = makeApp({ ...ROW, n_winner: 2, is_ambiguous: true })
    readings = SPLIT
    const wrapper = await mountCard()

    expect(textOf(wrapper, 'batch-split')).toBe('Not settled between C3H6O3 and C3H5O4.')
    expect(allById(wrapper, 'strip-tick')[0].attributes('data-tone')).toBe('second')
  })

  it('names two of the other readings, and counts the rest together', async () => {
    const formulas = ['A1', 'A1', 'A1', 'B2', 'B2', 'C3', 'D4']
    const ids = formulas.map((_, i) => `x-${i}`)
    app = makeApp({ ...ROW, n_present: 8, n_assigned: 8, n_winner: 1 })
    series = { peak_series: { sample_item_ids: ids, intensities: ids.map(() => 1) } }
    readings = ids.map((id, i) =>
      reading(id, { assigned_formula: formulas[i], unstated: 'other_formula' })
    )
    const wrapper = await mountCard()
    expect(
      allById(wrapper, 'batch-other-reading').map((other) => other.text().replace(/\s+/g, ' '))
    ).toEqual(['· 3 have A1', '· 2 have B2', '· 2 have other formulas'])
  })

  it('names what a list calls the consensus, and the target it was matched to', async () => {
    app = makeApp({
      ...ROW,
      reference_listing: { name: 'Lactic acid', source: 'a list', total: 1 }
    })
    let wrapper = await mountCard()
    expect(byId(wrapper, 'listed-as').text()).toContain('Lactic acid')
    wrapper.unmount()

    app = makeApp({
      ...ROW,
      reference_listing: { total: 0, target: { name: 'The target', inchikey: 'K', listed: true } }
    })
    wrapper = await mountCard()
    expect(byId(wrapper, 'target-as').text()).toContain('The target')
  })

  it('offers the one sample of a batch peak in one alone', async () => {
    app = makeApp({ ...ROW, n_present: 1, n_assigned: 1, n_winner: 1 })
    series = {
      peak_series: {
        sample_item_ids: ['s-2'],
        sample_peak_ids: ['p2'],
        intensities: [900],
        tiers: ['assigned']
      }
    }
    readings = [reading('s-2')]
    const wrapper = await mountCard()

    expect(textOf(wrapper, 'batch-agreement-count')).toBe('in 1 of 4 samples')
    expect(allById(wrapper, 'strip-tick')).toHaveLength(1)
    expect(allById(wrapper, 'strip-gap')).toHaveLength(3)
    await byId(wrapper, 'batch-open-sample').trigger('click')
    expect(openMember.mock.calls[0][1]).toMatchObject({ sample_item_id: 's-2' })
  })

  it("marks a batch peak pinned by hand, and names a source's role in Why", async () => {
    app = makeApp({ ...ROW, curated: true, n_assigned: 0, n_winner: 0 })
    let wrapper = await mountCard()
    expect(byId(wrapper, 'hand-row-mark').attributes('data-mark')).toBe('manual')
    expect(textOf(wrapper, 'why-batch-note')).toContain(
      'pinned by hand and no sample is assigned it'
    )
    wrapper.unmount()

    app = makeApp({ ...ROW, consensus_formula: null, consensus_role: 'reagent' })
    wrapper = await mountCard()
    expect(wrapper.find('.insp-formula').text()).toBe('C3H5O3-')
    expect(wrapper.find('[data-testid="chips"] .tier-tag').attributes('data-role')).toBe('reagent')
    expect(byId(wrapper, 'why-title').text()).toBe('Why reagent')
    wrapper.unmount()

    // An artifact is no ion: the role is its heading.
    app = makeApp({
      ...ROW,
      consensus_formula: null,
      consensus_ion_formula: null,
      consensus_role: 'artifact'
    })
    wrapper = await mountCard()
    expect(wrapper.find('.insp-formula').text()).toBe('Artifact')
    wrapper.unmount()

    app = makeApp({ ...ROW, consensus_formula: null, consensus_role: 'reagent' })
    wrapper = await mountCard()
    expect(textOf(wrapper, 'why-batch-note')).toContain(
      'have it as a source ion or a detector artifact'
    )
    expect(byId(wrapper, 'hand-row-mark').exists()).toBe(false)
  })

  it('names an isotope line by its substitution, not as an M0', async () => {
    app = makeApp({
      ...ROW,
      line_owner_id: 'bp-m0',
      stamped_isotopologue_of: { batch_peak_id: 'bp-m0', label: '13C' }
    })
    let wrapper = await mountCard()
    expect(textOf(wrapper, 'ion-line')).toContain('[13C]')
    expect(textOf(wrapper, 'ion-line')).not.toContain('M0')
    wrapper.unmount()

    // A stamp of another family's peak names nothing of this one.
    app.data.batchPeak.list = [
      {
        ...ROW,
        line_owner_id: 'bp-m0',
        stamped_isotopologue_of: { batch_peak_id: 'bp-other', label: '13C' }
      }
    ]
    wrapper = await mountCard()
    expect(textOf(wrapper, 'ion-line')).toMatch(/m\/z 103\.0035$/)
  })
})

describe('the batch card: the keyboard', () => {
  it('takes the focus on its heading once, as it opens', async () => {
    const wrapper = await mountCard()
    const heading = wrapper.find('[data-card-heading]').element
    expect(document.activeElement).toBe(heading)
    expect(store.focusHeading).toBe(false)

    // Opened again while it is up: again.
    heading.blur()
    store.open('bp-1')
    await flushPromises()
    expect(document.activeElement).toBe(heading)
  })

  it('steps the ticks with the arrows from one Tab stop', async () => {
    const wrapper = await mountCard()
    const ticks = () => allById(wrapper, 'strip-tick')
    const stops = () => ticks().map((tick) => tick.attributes('tabindex'))
    // The strip scrolls on its own arrow keys otherwise.
    const press = async (key) => {
      const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })
      wrapper.find('.slots').element.dispatchEvent(event)
      await wrapper.vm.$nextTick()
      return event.defaultPrevented
    }
    expect(await press('Tab')).toBe(false)
    expect(stops()).toEqual(['0', '-1', '-1'])

    ticks()[0].element.focus()
    expect(await press('ArrowRight')).toBe(true)
    expect(document.activeElement).toBe(ticks()[1].element)
    expect(stops()).toEqual(['-1', '0', '-1'])
    expect(textOf(wrapper, 'strip-caption')).toMatch(/^One/)
    await press('End')
    expect(document.activeElement).toBe(ticks()[2].element)
    await press('ArrowRight')
    expect(document.activeElement).toBe(ticks()[2].element)
    await press('ArrowLeft')
    expect(document.activeElement).toBe(ticks()[1].element)
    await press('Home')
    expect(document.activeElement).toBe(ticks()[0].element)

    await wrapper.find('.slots').trigger('focusout')
    expect(textOf(wrapper, 'strip-caption')).toMatch(/^In 3 of 4 samples/)
  })

  it("leaves the browser's own shortcuts alone", async () => {
    const wrapper = await mountCard()
    const ticks = allById(wrapper, 'strip-tick').map((tick) => tick.element)
    ticks[1].focus()
    for (const held of ['altKey', 'ctrlKey', 'metaKey', 'shiftKey']) {
      for (const key of ['ArrowLeft', 'End']) {
        const event = new KeyboardEvent('keydown', {
          key,
          [held]: true,
          bubbles: true,
          cancelable: true
        })
        ticks[1].dispatchEvent(event)
        expect(event.defaultPrevented).toBe(false)
        expect(document.activeElement).toBe(ticks[1])
      }
    }
  })

  it('goes to the first and the last tick with Home and End', async () => {
    series = {
      peak_series: {
        sample_item_ids: SAMPLES.map((sample) => sample.sample_item_id),
        intensities: [1, 1, 1, 1]
      }
    }
    const wrapper = await mountCard()
    const ticks = allById(wrapper, 'strip-tick').map((tick) => tick.element)
    expect(ticks).toHaveLength(4)
    for (const [from, key, to] of [
      [1, 'End', 3],
      [2, 'Home', 0]
    ]) {
      ticks[from].focus()
      await wrapper.find('.slots').trigger('keydown', { key })
      expect(document.activeElement).toBe(ticks[to])
    }
  })

  const escape = (wrapper) => {
    const event = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })
    wrapper.find('[data-card-heading]').element.dispatchEvent(event)
    return event.defaultPrevented
  }

  it('gives the focus back to the row on Escape, which the lens does not see', async () => {
    const wrapper = await mountCard()
    const focusRow = vi.fn(() => true)
    store.registerLedger(focusRow)

    expect(escape(wrapper)).toBe(true)
    expect(focusRow).toHaveBeenCalledWith('bp-1')
    expect(store.openId).toBe('bp-1')
  })

  it('leaves Escape to the lens where there is no row to go back to', async () => {
    const wrapper = await mountCard()
    // A sample's ledger in its place.
    expect(escape(wrapper)).toBe(false)
    // A filter that hides the row.
    store.registerLedger(() => false)
    expect(escape(wrapper)).toBe(false)
  })
})

describe('the batch card: its states', () => {
  it('shows skeletons until the members are in, under the answer', async () => {
    let land
    post.mockImplementation(() => new Promise((resolve) => (land = resolve)))
    const wrapper = await mountCard()

    expect(wrapper.find('.insp-formula').text()).toBe('C3H6O3')
    expect(byId(wrapper, 'skeleton-strip').exists()).toBe(true)
    expect(byId(wrapper, 'skeleton-why').exists()).toBe(true)
    expect(byId(wrapper, 'skeleton-measurements').exists()).toBe(false)
    expect(byId(wrapper, 'samples-strip').exists()).toBe(false)

    land([SERIES])
    await flushPromises()
    expect(byId(wrapper, 'skeleton-strip').exists()).toBe(false)
    expect(allById(wrapper, 'strip-tick')).toHaveLength(3)
  })

  it('says a failed members read, keeps Why, and reads again on Retry', async () => {
    post.mockImplementationOnce(() => Promise.reject(new Error('down')))
    const wrapper = await mountCard()
    expect(byId(wrapper, 'members-error').exists()).toBe(true)
    expect(byId(wrapper, 'samples-strip').exists()).toBe(false)
    expect(byId(wrapper, 'why').exists()).toBe(true)

    let land
    post.mockImplementationOnce(() => new Promise((resolve) => (land = resolve)))
    await byId(wrapper, 'members-error').find('button').trigger('click')
    expect(byId(wrapper, 'skeleton-strip').exists()).toBe(true)
    land([SERIES])
    await flushPromises()
    expect(allById(wrapper, 'strip-tick')).toHaveLength(3)
  })

  it('says when the ledger is loading, failed, or no longer holds the batch peak', async () => {
    app = makeApp(null)
    app.data.batchPeak.pending = true
    const wrapper = await mountCard()
    expect(byId(wrapper, 'batch-peak-loading').find('.skeleton').exists()).toBe(true)
    expect(document.activeElement).toBe(wrapper.find('[data-card-heading]').element)

    app.data.batchPeak.pending = false
    await flushPromises()
    expect(byId(wrapper, 'batch-peak-gone').text()).toContain('is no longer in the batch ledger')
    expect(post).not.toHaveBeenCalled()

    app.data.batchPeak.error = 'refused'
    await flushPromises()
    await byId(wrapper, 'batch-peak-error').find('button').trigger('click')
    expect(app.data.batchPeak.load).toHaveBeenCalledWith('retry')
  })

  it('reads again when the ledger reloads, keeping what it shows', async () => {
    const wrapper = await mountCard()
    let land
    post.mockImplementation(() => new Promise((resolve) => (land = resolve)))
    app.data.batchPeak.list = [{ ...ROW, n_winner: 2 }]
    readings = SPLIT
    await flushPromises()

    expect(memberReads()).toHaveLength(2)
    expect(levelReads()).toHaveLength(2)
    expect(byId(wrapper, 'skeleton-strip').exists()).toBe(false)
    expect(allById(wrapper, 'strip-tick')).toHaveLength(3)
    land([SERIES])
    await flushPromises()
    expect(textOf(wrapper, 'batch-firmness')).toContain('1 has C3H5O4')
  })

  it('keeps the level block while its samples are read again', async () => {
    const wrapper = await mountCard()
    get.mockImplementation((url) =>
      url.includes('/levels/') ? new Promise(() => {}) : Promise.resolve(readings)
    )
    app.data.batchPeak.list = [{ ...ROW }]
    await flushPromises()
    expect(byId(wrapper, 'level-open').attributes('disabled')).toBeUndefined()
  })

  it('folds its reasons again for another batch peak', async () => {
    const tier_reasons = [{ rule: 'persistence_only', detail: 'on its presence', caps: true }]
    app = makeApp({ ...ROW, tier_reasons })
    app.data.batchPeak.list.push({ ...ROW, batch_peak_id: 'bp-2', tier_reasons })
    const wrapper = await mountCard()
    const open = () => byId(wrapper, 'reason-toggle').attributes('aria-expanded')
    await byId(wrapper, 'reason-toggle').trigger('click')
    expect(open()).toBe('true')

    store.open('bp-2')
    await wrapper.vm.$nextTick()
    // Another batch peak's samples are not this one's.
    expect(byId(wrapper, 'skeleton-strip').exists()).toBe(true)
    await flushPromises()
    expect(open()).toBe('false')
  })

  it("reads another run's ledger anew, with the same row in both", async () => {
    const wrapper = await mountCard()
    let land
    post.mockImplementation(() => new Promise((resolve) => (land = resolve)))
    app.data.batchPeakRun.viewingId = 'run-old'
    app.data.batchPeak.rowsRun = 'run-old'
    await flushPromises()
    expect(post.mock.calls.at(-1)[1]).toMatchObject({ batch_peak_run_id: 'run-old' })
    expect(byId(wrapper, 'skeleton-strip').exists()).toBe(true)
    land([SERIES])
    await flushPromises()
    expect(allById(wrapper, 'strip-tick')).toHaveLength(3)
  })

  // The store keeps the old run's rows until the new ones are in, and after
  // their load fails (useLoader).
  it("never shows one run's row as another's", async () => {
    const wrapper = await mountCard()
    const { batchPeak, batchPeakRun } = app.data
    post.mockClear()
    batchPeakRun.viewingId = 'run-old'
    batchPeakRun.viewing = { batch_peak_run_id: 'run-old', action: 'assign' }
    batchPeak.pending = true
    await flushPromises()
    expect(byId(wrapper, 'batch-peak-loading').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('C3H6O3')

    batchPeak.pending = false
    batchPeak.error = 'refused'
    await flushPromises()
    await byId(wrapper, 'batch-peak-error').find('button').trigger('click')
    expect(batchPeak.load).toHaveBeenCalledWith('retry')
    expect(wrapper.text()).not.toContain('C3H6O3')
    expect(post).not.toHaveBeenCalled()

    // Back to the live ledger, whose rows these are, as it loads again.
    batchPeakRun.viewingId = null
    batchPeak.error = null
    batchPeak.pending = true
    await flushPromises()
    expect(wrapper.find('.insp-formula').text()).toBe('C3H6O3')
    expect(allById(wrapper, 'strip-tick')).toHaveLength(3)

    // The old run's ledger read after all, and left for the live one.
    batchPeakRun.viewingId = 'run-old'
    batchPeak.rowsRun = 'run-old'
    batchPeak.list = [{ ...ROW, consensus_formula: 'C3H5O4' }]
    batchPeak.pending = false
    await flushPromises()
    expect(wrapper.find('.insp-formula').text()).toBe('C3H5O4')
    batchPeakRun.viewingId = null
    batchPeak.pending = true
    await flushPromises()
    expect(byId(wrapper, 'batch-peak-loading').exists()).toBe(true)
  })

  it('drops an answer that a newer read has passed', async () => {
    const landings = []
    post.mockImplementation(() => new Promise((resolve) => landings.push(resolve)))
    const wrapper = await mountCard()
    app.data.batchPeak.list = [{ ...ROW }]
    await flushPromises()
    landings[1]([SERIES])
    await flushPromises()
    landings[0]([{ peak_series: { sample_item_ids: [] } }])
    await flushPromises()
    expect(allById(wrapper, 'strip-tick')).toHaveLength(3)
  })

  it('drops a failure that a newer read has passed', async () => {
    let fail
    post.mockImplementationOnce(() => new Promise((_, reject) => (fail = reject)))
    const wrapper = await mountCard()
    app.data.batchPeak.list = [{ ...ROW }]
    await flushPromises()
    fail(new Error('late'))
    await flushPromises()
    expect(byId(wrapper, 'members-error').exists()).toBe(false)
    expect(allById(wrapper, 'strip-tick')).toHaveLength(3)
  })

  it("reads an earlier run's members off its snapshot, and says so", async () => {
    app.data.batchPeakRun.viewingId = 'run-old'
    app.data.batchPeakRun.viewing = { batch_peak_run_id: 'run-old', action: 'assign' }
    app.data.batchPeak.rowsRun = 'run-old'
    const wrapper = await mountCard()

    expect(post.mock.calls[0][1]).toEqual({
      sample_batch_id: 'b-1',
      batch_peak_ids: ['bp-1'],
      batch_peak_run_id: 'run-old'
    })
    expect(get).not.toHaveBeenCalled()
    expect(byId(wrapper, 'run-notice-earlier').text()).toContain('run #2, Assignment')
    expect(byId(wrapper, 'level-snapshot').exists()).toBe(true)
    // The snapshot's own tiers, and no formulas.
    expect(allById(wrapper, 'strip-tick').map((tick) => tick.attributes('data-tone'))).toEqual([
      'candidate',
      'assigned',
      'assigned'
    ])

    app.data.batchPeak.list = []
    await flushPromises()
    expect(byId(wrapper, 'batch-peak-gone').text()).toContain(
      'This batch peak is not in the ledger of run #2, Assignment'
    )
  })

  it("shows a live claim's level, and not a stale one's", async () => {
    const claim = { level: 3, level_letter: 'd', context: {} }
    app.data.batchPeakVerification.forAnchor = () => claim
    let wrapper = await mountCard()
    expect(wrapper.find('[data-testid="chips"] .level-tag').attributes('data-level')).toBe('3d')
    expect(byId(wrapper, 'level-claim').exists()).toBe(true)
    wrapper.unmount()

    app.data.batchPeakVerification.isStale = () => true
    wrapper = await mountCard()
    expect(wrapper.find('[data-testid="chips"] .level-tag').attributes('data-level')).toBe('4a')
    expect(byId(wrapper, 'level-claim').exists()).toBe(false)
  })
})

// --- The folded sections and the verdict bar (MAS-1322) -------------------------

const { useLedgerLensStore } = await import('@/lib/ledger/useLedgerLens.js')

const unfold = async (wrapper, id) => {
  await byId(wrapper, id).find('[data-testid="section-toggle"]').trigger('click')
}
const isOpen = (wrapper, id) =>
  byId(wrapper, id).find('[data-testid="section-toggle"]').attributes('aria-expanded')
const memberNames = (wrapper) => allById(wrapper, 'member-open').map((button) => button.text())

describe('the batch card: Across the batch, in full', () => {
  const SERIES_GROUP = {
    group_id: 'g-series',
    kind: 'series',
    unit: 'CH2',
    root_formula: 'C2H4O3',
    members: [{ batch_peak_id: 'bp-0' }, { batch_peak_id: 'bp-1' }]
  }

  it("lists each reading with its whole line, and a spanning one's group opens the lens", async () => {
    app = makeApp({
      ...ROW,
      series: { unit: 'CH2', root_formula: 'C2H4O3', depth: 1, step: 1 },
      co_variation: { verdict: 'untestable' }
    })
    app.data.batchPeak.groups = [SERIES_GROUP]
    const wrapper = await mountCard()

    expect(isOpen(wrapper, 'section-batch-across')).toBe('false')
    expect(textOf(wrapper, 'section-batch-across')).toContain('2 readings')
    await unfold(wrapper, 'section-batch-across')

    const series = byId(wrapper, 'batch-reading-series')
    expect(series.find('[data-testid="batch-reading-text"]').text()).toBe(
      "In the batch's CH2 series: one CH2 heavier than C2H4O3, which the batch assigns."
    )
    // A reading that names no other rows opens nothing.
    expect(byId(wrapper, 'batch-reading-coVariation').exists()).toBe(true)
    expect(
      byId(wrapper, 'batch-reading-coVariation')
        .find('[data-testid="batch-reading-group"]')
        .exists()
    ).toBe(false)

    const group = series.find('[data-testid="batch-reading-group"]')
    expect(group.text()).toContain('see its 2 rows together')
    await group.trigger('click')
    expect(useLedgerLensStore().lenses.batch).toMatchObject({
      group: { group_id: 'g-series' },
      batchId: 'b-1'
    })
  })

  it('is left out where the batch read nothing of the peak', async () => {
    const wrapper = await mountCard()
    expect(byId(wrapper, 'section-batch-across').exists()).toBe(false)
  })
})

describe('the batch card: what the batch decided, and the members', () => {
  beforeEach(() => {
    // The known-species claim marks the member and rewrites its run row; the
    // search marks the member alone, the isotope lines' strip the row alone.
    readings = [
      reading('s-1', { member_stage: 'known_species', batch_stage: 'known_species' }),
      reading('s-2', { member_stage: 'search' }),
      reading('s-3', {
        assigned_formula: 'C3H5O4',
        tier: 'candidate',
        unstated: 'other_formula',
        batch_stage: 'isotope_lines',
        level: '4b'
      })
    ]
  })

  it("counts each decision's samples off the members' flags", async () => {
    const wrapper = await mountCard()
    expect(textOf(wrapper, 'section-batch-decided')).toContain('3 decisions, 3 samples')
    await unfold(wrapper, 'section-batch-decided')

    const decision = (stage) =>
      ['.label', '.count'].map((part) => byId(wrapper, `decided-${stage}`).find(part).text())
    expect(decision('known_species')).toEqual(['Decide known species', 'changed 1 sample'])
    expect(decision('search')).toEqual(['Search untargeted', 'changed 1 sample'])
    expect(decision('isotope_lines')).toEqual(['Isotope lines', 'changed 1 sample'])
    // The table flags the same members the counts count.
    expect(allById(wrapper, 'member-changed').map((mark) => mark.attributes('aria-label'))).toEqual(
      [
        'Changed by the batch: Isotope lines',
        'Changed by the batch: Decide known species',
        'Changed by the batch: Search untargeted'
      ]
    )
  })

  it("narrows the members to a decision's samples, and back", async () => {
    const wrapper = await mountCard()
    expect(isOpen(wrapper, 'section-members')).toBe('false')
    await unfold(wrapper, 'section-batch-decided')

    await byId(wrapper, 'decided-known_species').trigger('click')
    expect(isOpen(wrapper, 'section-members')).toBe('true')
    expect(memberNames(wrapper)).toEqual(['One'])
    expect(textOf(wrapper, 'section-members')).toContain('1 of 3, Decide known species')

    await byId(wrapper, 'decided-isotope_lines').trigger('click')
    expect(memberNames(wrapper)).toEqual(['Three'])
    // A second click on the same decision shows every member again.
    await byId(wrapper, 'decided-isotope_lines').trigger('click')
    expect(memberNames(wrapper)).toEqual(['Three', 'One', 'Two'])

    await byId(wrapper, 'decided-known_species').trigger('click')
    await byId(wrapper, 'members-show-all').trigger('click')
    expect(memberNames(wrapper)).toHaveLength(3)
  })

  it('says no decision changed a sample where none did', async () => {
    readings = [reading('s-1'), reading('s-2'), reading('s-3', { tier: 'candidate' })]
    const wrapper = await mountCard()
    expect(textOf(wrapper, 'section-batch-decided')).toContain('no sample changed')
    expect(byId(wrapper, 'decided-none').exists()).toBe(true)
    expect(byId(wrapper, 'member-changed').exists()).toBe(false)
  })

  it("says a pin's changes are not counted, rather than 0", async () => {
    readings = [reading('s-1'), reading('s-2'), reading('s-3', { tier: 'candidate' })]
    app = makeApp({ ...ROW, curated: true })
    const wrapper = await mountCard()
    expect(textOf(wrapper, 'section-batch-decided')).toContain('a pin, not counted')
    expect(textOf(wrapper, 'decided-uncounted')).toContain('not counted here')
    expect(byId(wrapper, 'decided-none').exists()).toBe(false)
    expect(textOf(wrapper, 'section-batch-decided')).not.toMatch(/\b0\b/)
  })

  it("says an earlier run's ledger keeps no member's stage", async () => {
    app.data.batchPeakRun.viewingId = 'run-old'
    app.data.batchPeak.rowsRun = 'run-old'
    const wrapper = await mountCard()
    expect(byId(wrapper, 'decided-unknown').exists()).toBe(true)
    expect(byId(wrapper, 'decided-known_species').exists()).toBe(false)
    expect(memberNames(wrapper)).toEqual(['Three', 'One', 'Two'])
    // Its members' levels were not read: not known, rather than none.
    expect(allById(wrapper, 'member-tier-level').map((cell) => cell.text())).toEqual(
      Array(3).fill(expect.stringMatching(/ · -$/))
    )
  })

  it('drops the narrowing when another run is on view', async () => {
    const wrapper = await mountCard()
    await unfold(wrapper, 'section-batch-decided')
    await byId(wrapper, 'decided-known_species').trigger('click')
    expect(memberNames(wrapper)).toEqual(['One'])

    app.data.batchPeakRun.viewingId = 'run-old'
    app.data.batchPeak.rowsRun = 'run-old'
    await flushPromises()
    expect(byId(wrapper, 'members-narrowed').exists()).toBe(false)
    expect(memberNames(wrapper)).toEqual(['Three', 'One', 'Two'])
  })

  it('drops the narrowing when a reload leaves no member on its stage', async () => {
    const wrapper = await mountCard()
    await unfold(wrapper, 'section-batch-decided')
    await byId(wrapper, 'decided-search').trigger('click')
    expect(memberNames(wrapper)).toEqual(['Two'])

    readings = [readings[0], reading('s-2'), readings[2]]
    // A pass of the batch changes the ledger's row, and the card reads again.
    app.data.batchPeak.list = [{ ...app.data.batchPeak.list[0] }]
    await flushPromises()
    expect(memberReads()).toHaveLength(2)
    expect(byId(wrapper, 'members-narrowed').exists()).toBe(false)
    expect(memberNames(wrapper)).toHaveLength(3)
  })

  it("marks a rewritten member's formula as its run's", async () => {
    readings[1] = reading('s-2', { assigned_formula: 'C3H5O4', member_stage: 'series' })
    const wrapper = await mountCard()
    const rows = allById(wrapper, 'member-row')
    const two = rows[2]
    expect(two.find('[data-testid="member-run"]').text()).toBe('run:')
    expect(two.find('[data-testid="member-formula-text"]').text()).toBe('C3H5O4')
    expect(two.find('[data-testid="member-other"]').exists()).toBe(false)
    // A member reading its own formula carries neither mark.
    expect(rows[1].find('[data-testid="member-run"]').exists()).toBe(false)
    expect(rows[1].find('[data-testid="member-tier-level"]').text()).not.toMatch(/ · -$/)
  })

  it('lists the members in acquisition order, one on another formula said plainly', async () => {
    const wrapper = await mountCard()
    expect(textOf(wrapper, 'section-members')).toContain('3 samples')
    const rows = allById(wrapper, 'member-row')
    expect(memberNames(wrapper)).toEqual(['Three', 'One', 'Two'])
    const cell = (row, id) => row.find(`[data-testid="${id}"]`).text().replace(/\s+/g, ' ')
    expect(
      ['member-time', 'member-formula', 'member-tier-level', 'member-intensity'].map((id) =>
        cell(rows[0], id)
      )
    ).toEqual(['2026-01-01 09:00', 'other: C3H5O4 candidate · 4b', 'candidate · 4b', '9.000E1'])
    expect(rows[0].find('[data-testid="member-other"]').exists()).toBe(true)
    expect(rows[1].find('[data-testid="member-other"]').exists()).toBe(false)
    expect(rows[1].find('[data-testid="member-formula-text"]').text()).toBe('C3H6O3')
  })

  it("opens a member's sample from its row, as a strip tick does", async () => {
    const wrapper = await mountCard()
    await allById(wrapper, 'member-row')[0].trigger('click')
    await allById(wrapper, 'member-open')[1].trigger('click')

    const opened = openMember.mock.calls.map(([row, member]) => [
      row.batch_peak_id,
      member.sample_item_id
    ])
    expect(opened).toEqual([
      ['bp-1', 's-3'],
      ['bp-1', 's-1']
    ])
    // With the members the strip steps through.
    expect(openMember.mock.calls[0][2].map((m) => m.sample_item_id)).toEqual(['s-2', 's-1', 's-3'])
  })

  it('is folded shut again for another batch peak', async () => {
    app.data.batchPeak.list.push({ ...ROW, batch_peak_id: 'bp-2' })
    const wrapper = await mountCard()
    await unfold(wrapper, 'section-batch-decided')
    await byId(wrapper, 'decided-known_species').trigger('click')
    store.open('bp-2')
    await flushPromises()
    expect(isOpen(wrapper, 'section-members')).toBe('false')
    expect(isOpen(wrapper, 'section-batch-decided')).toBe('false')
    expect(memberNames(wrapper)).toHaveLength(3)
  })
})

describe('the batch card: the verdict bar', () => {
  const OpenPopover = {
    template: '<div class="popover"><slot /></div>',
    methods: { toggle() {}, hide() {} }
  }
  const mountWithForm = async () => {
    STUBS.Popover = OpenPopover
    try {
      return await mountCard()
    } finally {
      STUBS.Popover = { template: '<div />' }
    }
  }

  it('records what the ledger popover records, and the ledger row reads it', async () => {
    const wrapper = await mountWithForm()
    expect(byId(wrapper, 'batch-verdict-none').exists()).toBe(true)
    expect(byId(wrapper, 'batch-verdict-open').attributes('disabled')).toBeUndefined()

    const unsure = wrapper.findAll('.popover button').find((b) => b.text() === 'Unsure')
    await unsure.trigger('click')
    await flushPromises()

    const verdicts = app.data.batchPeakVerification
    expect(verdicts.verify).toHaveBeenCalledWith(
      expect.objectContaining({
        batch_peak_id: 'bp-1',
        verdict: 'unsure',
        expected_formula: 'C3H6O3'
      })
    )
    // The ledger's Verdict column reads the same store: the row has it.
    expect(verdicts.forAnchor(ROW)).toMatchObject({ verdict: 'unsure' })
    expect(byId(wrapper, 'batch-verdict-recorded').attributes('data-verdict')).toBe('unsure')
    expect(byId(wrapper, 'batch-verdict-open').text()).toBe('Change')
  })

  it('shows a verdict the ledger popover wrote, without a reload', async () => {
    const wrapper = await mountCard()
    const reads = get.mock.calls.length + post.mock.calls.length
    app.data.batchPeakVerification.list.push({
      batch_peak_id: 'bp-1',
      verdict: 'confirmed',
      assigned_formula: 'C3H6O3'
    })
    await flushPromises()
    expect(byId(wrapper, 'batch-verdict-recorded').attributes('data-verdict')).toBe('confirmed')
    expect(byId(wrapper, 'batch-verdict-stale').exists()).toBe(false)
    expect(get.mock.calls.length + post.mock.calls.length).toBe(reads)
  })

  it('says a verdict on a formula the consensus has left is stale', async () => {
    app.data.batchPeakVerification.list.push({
      batch_peak_id: 'bp-1',
      verdict: 'confirmed',
      assigned_formula: 'C3H5O4'
    })
    const wrapper = await mountCard()
    expect(textOf(wrapper, 'batch-verdict-stale')).toBe(
      'Confirmed as C3H5O4: the consensus is now C3H6O3. Re-judge or retract.'
    )
  })

  it('is disabled for a viewer, with its reason', async () => {
    app.data.workspace.focused.my_role = 'viewer'
    const wrapper = await mountCard()
    expect(byId(wrapper, 'batch-verdict-open').attributes('disabled')).toBeDefined()
    expect(textOf(wrapper, 'batch-verdict-blocked')).toBe(
      'Recording a verdict needs the editor role in this workspace.'
    )
  })

  it('is disabled on an earlier run and on a peak with no consensus, with the reason', async () => {
    app.data.batchPeakRun.viewingId = 'run-old'
    app.data.batchPeak.rowsRun = 'run-old'
    let wrapper = await mountCard()
    expect(byId(wrapper, 'batch-verdict-open').attributes('disabled')).toBeDefined()
    expect(textOf(wrapper, 'batch-verdict-blocked')).toContain('earlier run')
    wrapper.unmount()

    app = makeApp({ ...ROW, consensus_formula: null, consensus_ion_formula: null })
    wrapper = await mountCard()
    expect(byId(wrapper, 'batch-verdict-open').attributes('disabled')).toBeDefined()
    expect(textOf(wrapper, 'batch-verdict-blocked')).toContain('no consensus formula')
  })

  it('comes last in the Tab order, after the sections, which come after Why', async () => {
    app = makeApp({ ...ROW, series: { unit: 'CH2' } })
    const wrapper = await mountCard()
    const focusable = [
      ...wrapper.element.querySelectorAll('button:not([disabled]), [tabindex="0"]')
    ]
    const toggles = wrapper.findAll('[data-testid="section-toggle"]').map((t) => t.element)
    expect(toggles).toHaveLength(3)
    expect(focusable.at(-1)).toBe(byId(wrapper, 'batch-verdict-open').element)
    const why = byId(wrapper, 'why').element
    for (const toggle of toggles) {
      expect(why.compareDocumentPosition(toggle) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    }
    expect(focusable.indexOf(toggles[2])).toBeLessThan(
      focusable.indexOf(byId(wrapper, 'batch-verdict-open').element)
    )
  })
})

describe("the batch card: each member's own reading, served (MAS-1507)", () => {
  // As the members read serves a member beside its run row's keys.
  const own = (id, extra = {}) =>
    reading(id, {
      member_formula: 'C3H6O3',
      member_ion_formula: 'C3H5O3-',
      member_role: 'M0',
      pinned: false,
      batch_stage: null,
      ...extra
    })
  const cell = (row, id) => row.find(`[data-testid="${id}"]`).text().replace(/\s+/g, ' ')

  it("shows a rewritten member's own formula, with its run's under it", async () => {
    // The series stage moved s-2 to another formula and left its row alone.
    readings = [
      own('s-1'),
      own('s-2', {
        member_formula: 'C4H8O3',
        member_ion_formula: 'C4H7O3-',
        member_stage: 'series'
      }),
      own('s-3', { tier: 'candidate' })
    ]
    const wrapper = await mountCard()
    const two = allById(wrapper, 'member-row')[2]
    expect(cell(two, 'member-formula-text')).toBe('C4H8O3')
    expect(two.find('[data-testid="member-other"]').exists()).toBe(true)
    expect(cell(two, 'member-run-reads')).toBe('its run: C3H6O3')
    expect(two.find('[data-testid="member-run"]').exists()).toBe(false)
    // A member reading what its run reads carries no run line.
    expect(
      allById(wrapper, 'member-row')[1].find('[data-testid="member-run-reads"]').exists()
    ).toBe(false)
  })

  it("names the run's formula under a member the batch reads on the consensus", async () => {
    // Its run reads another formula; the series stage moved the member onto
    // the consensus and left the row alone.
    readings = [
      own('s-1', { assigned_formula: 'C3H5O4', member_stage: 'series' }),
      own('s-2'),
      own('s-3', { tier: 'candidate' })
    ]
    const wrapper = await mountCard()
    const one = allById(wrapper, 'member-row')[1]
    expect(cell(one, 'member-formula-text')).toBe('C3H6O3')
    expect(cell(one, 'member-run-reads')).toBe('its run: C3H5O4')
    expect(one.find('[data-testid="member-run"]').exists()).toBe(false)
    expect(one.find('[data-testid="member-other"]').exists()).toBe(false)
  })

  it('says which members carry the pin', async () => {
    app = makeApp({ ...ROW, curated: true })
    readings = [own('s-1', { pinned: true }), own('s-2'), own('s-3', { pinned: true })]
    const wrapper = await mountCard()
    const pinned = allById(wrapper, 'member-row').map((row) =>
      row.find('[data-testid="member-pinned"]').exists()
    )
    // In acquisition order: Three, One, Two.
    expect(pinned).toEqual([true, true, false])
    expect(cell(allById(wrapper, 'member-row')[0], 'member-tier-level')).toMatch(/· pinned/)
  })

  it("says an earlier run's member whose role is not kept is not known, not unassigned", async () => {
    app.data.batchPeakRun.viewingId = 'run-old'
    app.data.batchPeak.rowsRun = 'run-old'
    series = {
      peak_series: {
        ...SERIES.peak_series,
        tiers: ['unassigned', 'unassigned', 'candidate'],
        roles: ['reagent', null, null]
      }
    }
    const wrapper = await mountCard()
    const names = allById(wrapper, 'member-tier-level').map((c) => c.text().split(' · ')[0].trim())
    // In acquisition order: Three (candidate), One (reagent), Two (not known).
    expect(names).toEqual(['candidate', 'reagent', 'role not known'])
  })
})
