import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick, reactive } from 'vue'

import { LEDGER_COUNT_HOST } from '@/lib/ledger/scope.js'

// The ledger column of the chemistry-first main area (MAS-713). With peak
// assignment on, a bar with the scope switch - This sample, Whole batch - and
// the scope's action, over the scope's ledger, in one flex column; the scope
// is the tab store's `active` (lib/ledger/scope.js). With it off, the target
// browser as it always was, with no bar.

const flags = vi.hoisted(() => ({ on: true }))
vi.mock('@/lib/features', () => ({
  get peakAssignmentEnabled() {
    return flags.on
  }
}))

const helpStub = {
  set: vi.fn(),
  docUrl: (path = '') => `/docs/${path}`,
  directive: () => ({}),
  right: () => ({}),
  left: () => ({}),
  top: () => ({}),
  bottom: () => ({}),
  bottom_end: () => ({})
}

let app
function makeApp({ tab = 'batch', sample = null, collection = null } = {}) {
  return reactive({
    data: {
      batch: { focused: 'test-batch' },
      sample: { focused: sample },
      match: {
        collection: { focused: collection },
        ion: { focused: null, unfocus: vi.fn() },
        visualized: { clear: vi.fn() }
      }
    },
    ui: { help: helpStub, tab: { active: tab, moved: null, pick: vi.fn() } }
  })
}
vi.mock('@/stores', () => ({ useApp: () => app }))

// The way back and forth between the two ledgers, as steps of the browser's
// history; its own spec covers what it writes.
const ledgerReturn = vi.hoisted(() => ({ available: false, back: null, showSample: null }))
const useBatchLedgerReturn = vi.hoisted(() => vi.fn(() => ledgerReturn))
vi.mock('@/lib/panes/PaneBrowserMatch/stores/batchLedgerReturn.js', () => ({
  useBatchLedgerReturn
}))

// Stubbed at the module boundary: the panes themselves are covered elsewhere,
// and compiling them here would drag in the whole store and api tree.
const paneStub = (name) => ({ default: { name, template: `<div class="${name}" />` } })
vi.mock('@/lib/panes/PaneBrowserMatch/AssignmentRunBar.vue', () => paneStub('AssignmentRunBar'))
vi.mock('@/lib/panes/PaneBrowserMatch/BatchAssignControl.vue', () => paneStub('BatchAssignControl'))
vi.mock('@/lib/panes/PaneBrowserMatch/MatchCollectionTable.vue', () =>
  paneStub('MatchCollectionTable')
)
vi.mock('@/lib/panes/PaneBrowserMatch/MatchIonTable.vue', () => paneStub('MatchIonTable'))
vi.mock('@/lib/panes/PaneBrowserMatch/PaneBrowserAssignment.vue', () =>
  paneStub('PaneBrowserAssignment')
)
vi.mock('@/lib/panes/PaneBrowserMatch/PaneBrowserBatchPeaks.vue', () =>
  paneStub('PaneBrowserBatchPeaks')
)

const { default: PaneBrowserMatch } =
  await import('@/lib/panes/PaneBrowserMatch/PaneBrowserMatch.vue')

// The tooltip's text, kept on the element so a test can read what it would say.
const tooltip = {
  mounted: (el, { value }) => (el.dataset.tooltip = value ?? ''),
  updated: (el, { value }) => (el.dataset.tooltip = value ?? '')
}

const SelectButtonStub = {
  name: 'SelectButton',
  props: ['modelValue', 'options', 'optionLabel', 'optionValue', 'optionDisabled'],
  emits: ['update:modelValue'],
  template: '<div class="select-button" />'
}

function mountColumn(options) {
  app = makeApp(options)
  return mount(PaneBrowserMatch, {
    global: {
      stubs: { SelectButton: SelectButtonStub },
      directives: { tooltip, help: {} }
    }
  })
}
const children = (wrapper) =>
  [...wrapper.find('.browser-switch').element.children].map((el) => el.className)
const scopeSwitch = (wrapper) => wrapper.findComponent({ name: 'SelectButton' })

beforeEach(() => {
  flags.on = true
  ledgerReturn.available = false
  ledgerReturn.back = vi.fn()
  ledgerReturn.showSample = vi.fn()
})

describe('PaneBrowserMatch with peak assignment', () => {
  it('stacks the bar over the batch ledger on Whole batch, in one flex column', () => {
    const wrapper = mountColumn({ tab: 'batch' })

    // Order is the whole mechanism: the bar takes its natural height as the
    // first row and the ledger takes what is left.
    expect(children(wrapper)).toEqual(['switch-bar', 'PaneBrowserBatchPeaks'])
    expect(scopeSwitch(wrapper).props('modelValue')).toBe('batch')
    const bar = wrapper.find('.switch-bar')
    expect(bar.find('.BatchAssignControl').exists()).toBe(true)
    expect(bar.find('.AssignmentRunBar').exists()).toBe(false)
  })

  // The scope swaps the row source, and the bar's action with it, so the bar
  // always offers the action that fills the table underneath it.
  it("shows the sample's ledger and its run bar on This sample", () => {
    const wrapper = mountColumn({ tab: 'sample', sample: { sample_item_id: 'si-1' } })

    expect(children(wrapper)).toEqual(['switch-bar', 'PaneBrowserAssignment'])
    expect(scopeSwitch(wrapper).props('modelValue')).toBe('sample')
    expect(wrapper.find('.switch-bar .AssignmentRunBar').exists()).toBe(true)
    expect(wrapper.find('.BatchAssignControl').exists()).toBe(false)
  })

  // On Whole batch a sample may be focused for the spectrum; the scope, not
  // the focus, picks the ledger and its action.
  it('keeps the batch ledger and Assign batch on Whole batch with a sample focused', () => {
    const wrapper = mountColumn({ tab: 'batch', sample: { sample_item_id: 'si-1' } })

    expect(children(wrapper)).toEqual(['switch-bar', 'PaneBrowserBatchPeaks'])
    expect(wrapper.find('.switch-bar .BatchAssignControl').exists()).toBe(true)
    expect(wrapper.find('.AssignmentRunBar').exists()).toBe(false)
  })

  // The ledger under the bar draws its count there (AssignmentLedger.vue).
  it.each([
    ['batch', 'BatchAssignControl'],
    ['sample', 'AssignmentRunBar']
  ])("gives the %s ledger's count a place between the switch and its action", (tab, action) => {
    const wrapper = mountColumn({ tab, sample: { sample_item_id: 'si-1' } })
    const host = wrapper.find('.switch-bar > .count-host').element
    expect(wrapper.vm.$.provides[LEDGER_COUNT_HOST].value).toBe(host)
    const order = [...wrapper.find('.switch-bar').element.children].map((el) => el.className)
    expect(order).toEqual(['scope-switch-wrap', 'count-host', action])
  })

  it('swaps the ledger as the scope moves', async () => {
    const wrapper = mountColumn({ tab: 'batch', sample: { sample_item_id: 'si-1' } })
    app.ui.tab.active = 'sample'
    await wrapper.vm.$nextTick()
    expect(children(wrapper)).toEqual(['switch-bar', 'PaneBrowserAssignment'])

    app.ui.tab.active = 'batch'
    await wrapper.vm.$nextTick()
    expect(children(wrapper)).toEqual(['switch-bar', 'PaneBrowserBatchPeaks'])
  })

  // The flag-off layout's Match tab value, from a shared link, is no scope.
  it('reads any other tab value as Whole batch', () => {
    const wrapper = mountColumn({ tab: 'match', sample: { sample_item_id: 'si-1' } })
    expect(children(wrapper)).toEqual(['switch-bar', 'PaneBrowserBatchPeaks'])
    expect(scopeSwitch(wrapper).props('modelValue')).toBe('batch')
  })

  it('draws neither the target browser nor a ledger without a batch', () => {
    app = makeApp()
    app.data.batch.focused = null
    const wrapper = mount(PaneBrowserMatch, {
      global: { stubs: { SelectButton: SelectButtonStub }, directives: { tooltip, help: {} } }
    })
    expect(children(wrapper)).toEqual(['switch-bar'])
  })

  it('offers the two scopes, This sample disabled with its reason while no sample is focused', () => {
    const wrapper = mountColumn({ tab: 'batch' })
    const options = scopeSwitch(wrapper).props('options')

    expect(options.map((option) => [option.label, option.value, option.disabled])).toEqual([
      ['This sample', 'sample', true],
      ['Whole batch', 'batch', false]
    ])
    const wrap = wrapper.find('.scope-switch-wrap')
    const reason = 'This sample needs a sample: select one in the sample strip'
    expect(wrap.attributes('data-tooltip')).toBe(reason)
    expect(wrapper.find(`[id="${wrap.attributes('aria-describedby')}"]`).text()).toBe(reason)
  })

  it('enables This sample, with no reason, once a sample is focused', () => {
    const wrapper = mountColumn({ tab: 'batch', sample: { sample_item_id: 'si-1' } })

    expect(scopeSwitch(wrapper).props('options')[0].disabled).toBe(false)
    expect(wrapper.find('.scope-switch-wrap').attributes('data-tooltip')).toBe('')
    expect(wrapper.find('.scope-switch-wrap').attributes('aria-describedby')).toBeUndefined()
  })

  it("opens This sample as a step of the browser's history", () => {
    const wrapper = mountColumn({ tab: 'batch', sample: { sample_item_id: 'si-1' } })
    scopeSwitch(wrapper).vm.$emit('update:modelValue', 'sample')

    expect(ledgerReturn.showSample).toHaveBeenCalledTimes(1)
    expect(ledgerReturn.back).not.toHaveBeenCalled()
    // Recorded as the user's pick after the step, which does nothing once the
    // scope is This sample.
    expect(app.ui.tab.pick.mock.calls).toEqual([['sample']])
    expect(app.ui.tab.pick.mock.invocationCallOrder[0]).toBeGreaterThan(
      ledgerReturn.showSample.mock.invocationCallOrder[0]
    )
  })

  it('flashes the scope switch when the tab store moved the scope by itself', async () => {
    const wrapper = mountColumn({ tab: 'batch' })
    expect(wrapper.find('.scope-moved').exists()).toBe(false)

    app.ui.tab.moved = 'batch'
    await nextTick()
    expect(wrapper.find('.scope-switch-wrap').classes()).toContain('scope-moved')

    // Back on This sample by hand before the flash ends: not the scope moved to.
    app.ui.tab.active = 'sample'
    await nextTick()
    expect(wrapper.find('.scope-moved').exists()).toBe(false)
  })

  it("goes back to Whole batch by the ledger's way back, where it has one", () => {
    ledgerReturn.available = true
    const wrapper = mountColumn({ tab: 'sample', sample: { sample_item_id: 'si-1' } })
    scopeSwitch(wrapper).vm.$emit('update:modelValue', 'batch')

    expect(ledgerReturn.back).toHaveBeenCalledTimes(1)
    // The way back moves the scope itself (its own spec).
    expect(app.ui.tab.active).toBe('sample')
  })

  it('switches to Whole batch at once where there is no way back', () => {
    const wrapper = mountColumn({ tab: 'sample', sample: { sample_item_id: 'si-1' } })
    scopeSwitch(wrapper).vm.$emit('update:modelValue', 'batch')

    expect(ledgerReturn.back).not.toHaveBeenCalled()
    expect(app.ui.tab.active).toBe('batch')
  })

  it('does nothing for the scope already shown, or for none', () => {
    ledgerReturn.available = true
    const wrapper = mountColumn({ tab: 'sample', sample: { sample_item_id: 'si-1' } })
    scopeSwitch(wrapper).vm.$emit('update:modelValue', 'sample')
    scopeSwitch(wrapper).vm.$emit('update:modelValue', null)

    expect(ledgerReturn.showSample).not.toHaveBeenCalled()
    expect(ledgerReturn.back).not.toHaveBeenCalled()
    expect(app.ui.tab.active).toBe('sample')
  })

  it('provides no table height for the panes to consume', () => {
    const wrapper = mountColumn()

    // The panes measure their own container; a height provided here would be
    // the window-derived value coming back.
    expect(wrapper.vm.$.provides?.['match-table-height']).toBeUndefined()
  })
})

describe('PaneBrowserMatch without peak assignment', () => {
  beforeEach(() => (flags.on = false))

  // No bar, so the pane gets the whole column: the legacy layout, frozen by
  // decision D2. Whatever the tab says, no assignment pane or action shows.
  it('is the target browser, with no bar, on any tab', () => {
    for (const tab of ['batch', 'sample']) {
      const wrapper = mountColumn({ tab, sample: { sample_item_id: 'si-1' } })
      expect(children(wrapper)).toEqual(['MatchCollectionTable'])
      expect(wrapper.find('.switch-bar').exists()).toBe(false)
      expect(wrapper.find('.AssignmentRunBar').exists()).toBe(false)
      expect(wrapper.find('.BatchAssignControl').exists()).toBe(false)
    }
  })

  // The store listens to the browser's Back and Forward for the ledgers'
  // steps; where no ledger is drawn it is not made.
  it("makes no store of the ledgers' history steps", () => {
    useBatchLedgerReturn.mockClear()
    mountColumn()
    expect(useBatchLedgerReturn).not.toHaveBeenCalled()
  })

  it("drills into a collection's ions", () => {
    const wrapper = mountColumn({ collection: { target_collection_id: 'tc-1' } })
    expect(children(wrapper)).toEqual(['MatchIonTable'])
  })
})
