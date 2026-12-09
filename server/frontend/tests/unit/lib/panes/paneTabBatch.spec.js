import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

// The Batch tab's column for the batch peak's card, beside the chart: there
// while a batch peak is open in Assignments mode, and gone from the layout
// otherwise, with the chart mounted throughout.

const { mounted } = vi.hoisted(() => ({ mounted: vi.fn() }))

const flags = vi.hoisted(() => ({ on: true }))
vi.mock('@/lib/features', () => ({
  get peakAssignmentEnabled() {
    return flags.on
  }
}))
vi.mock('@/lib/charts', () => ({
  ChartBatchOverview: { template: '<div class="overview" />' },
  ChartBatchAssignments: { mounted, template: '<div class="assignments" />' }
}))
vi.mock('@/lib/panes/PanePeakAssign/PaneBatchPeak.vue', () => ({
  default: { template: '<div class="card" />' }
}))
let app
vi.mock('@/stores', () => ({ useApp: () => app }))

const { default: PaneTabBatch } = await import('@/lib/panes/PaneTabBatch.vue')
const { useBatchPeakCard } = await import('@/lib/panes/PaneBrowserMatch/stores/batchPeakCard.js')

const STUBS = {
  Splitter: {
    name: 'SplitterStub',
    props: ['stateKey', 'stateStorage'],
    emits: ['resizeend'],
    template: '<div class="splitter"><slot /></div>'
  },
  SplitterPanel: {
    name: 'PanelStub',
    props: ['size', 'minSize'],
    template: '<div class="panel"><slot /></div>'
  },
  Button: { emits: ['click'], template: '<button @click="$emit(\'click\')" />' }
}

let wrapper
let card
beforeEach(() => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  flags.on = true
  app = reactive({
    data: { batch: { focusedId: 'b-1' }, sample: {}, batchPeak: { list: [] } },
    ui: { matchMode: { mode: 'assignments' }, tab: { active: 'batch' } }
  })
  card = useBatchPeakCard()
  wrapper = mount(PaneTabBatch, { global: { stubs: STUBS, directives: { tooltip: {} } } })
})
afterEach(() => wrapper.unmount())

describe('PaneTabBatch: the card beside the chart', () => {
  it('gives the chart the whole tab until a batch peak is opened', () => {
    expect(wrapper.find('.splitter').classes()).toContain('card-closed')
    expect(wrapper.find('.card').exists()).toBe(false)
    expect(wrapper.find('.assignments').exists()).toBe(true)
  })

  it("opens the column with the Sample tab's default width, and closing restores the chart", async () => {
    card.open('bp-1')
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()
    expect(wrapper.find('.splitter').classes()).not.toContain('card-closed')
    expect(wrapper.find('.card').exists()).toBe(true)
    expect(
      wrapper.findAllComponents({ name: 'PanelStub' }).map((panel) => panel.props('size'))
    ).toEqual([36, 64])
    expect(wrapper.findComponent({ name: 'SplitterStub' }).props('stateKey')).toBe(
      'batch-tab-assign-columns'
    )

    await wrapper.find('[data-testid="batch-card-close"]').trigger('click')
    await wrapper.vm.$nextTick()
    expect(card.openId).toBeNull()
    expect(wrapper.find('.splitter').classes()).toContain('card-closed')
    expect(wrapper.find('.card').exists()).toBe(false)
    // The same chart throughout, so it keeps its zoom.
    expect(mounted).toHaveBeenCalledTimes(1)
  })

  it('closes the column as another batch is focused behind another tab', async () => {
    card.open('bp-1')
    await flushPromises()
    app.ui.tab.active = 'sample'
    app.data.batch.focusedId = 'b-2'
    await flushPromises()
    expect(wrapper.find('.splitter').classes()).toContain('card-closed')
  })

  it('moves the focus to the tab as it closes, where no row takes it', async () => {
    wrapper.unmount()
    const host = document.createElement('div')
    // As the dashboard draws them: the help gives the tab an id of its own,
    // which the panel's label does not name.
    host.className = 'p-tabs'
    host.innerHTML =
      '<button role="tab" aria-selected="false"></button>' +
      '<button id="help-1" role="tab" aria-selected="true"></button>' +
      '<div role="tabpanel" aria-labelledby="pv_id_1_tab_batch"><div></div></div>'
    document.body.append(host)
    wrapper = mount(PaneTabBatch, {
      attachTo: host.querySelector('[role="tabpanel"] > div'),
      global: { stubs: STUBS, directives: { tooltip: {} } }
    })
    const close = async () => {
      card.open('bp-1')
      await flushPromises()
      const button = wrapper.find('[data-testid="batch-card-close"]')
      button.element.focus()
      await button.trigger('click')
      expect(card.openId).toBeNull()
    }
    await close()
    const tab = document.getElementById('help-1')
    expect(document.activeElement).toBe(tab)

    // The row takes it.
    tab.blur()
    card.registerLedger(() => true)
    await close()
    expect(document.activeElement).not.toBe(tab)
    host.remove()
  })

  it('hides the closed column and gives the chart its width, in the style', () => {
    const source = readFileSync(
      join(import.meta.dirname, '../../../../src/lib/panes/PaneTabBatch.vue'),
      'utf8'
    )
    expect(source).toMatch(
      /\.card-closed > \.card-panel,\s*\.card-closed > :deep\(\.p-splitter-gutter\) \{\s*display: none;/
    )
    expect(source).toMatch(/\.card-closed > \.chart-panel \{\s*flex-basis: 100% !important;/)
  })

  // The chart follows its container by itself (BaseChartPlotly), so the
  // column and the tab are as tall as the dashboard gives them, and no height
  // is worked out from the window.
  it('fills the tab, with the column, in the style', () => {
    const source = readFileSync(
      join(import.meta.dirname, '../../../../src/lib/panes/PaneTabBatch.vue'),
      'utf8'
    )
    expect(source).toMatch(/\.batch-tab,\s*\.batch-splitter \{[^}]*height: 100%;/)
    expect(source).not.toMatch(/100vh/)
  })

  it('shows no card in Targets mode, or with assignment off', async () => {
    card.open('bp-1')
    app.ui.matchMode.mode = 'targets'
    await wrapper.vm.$nextTick()
    expect(wrapper.find('.overview').exists()).toBe(true)
    expect(wrapper.find('.card').exists()).toBe(false)

    wrapper.unmount()
    flags.on = false
    app.ui.matchMode.mode = 'assignments'
    wrapper = mount(PaneTabBatch, { global: { stubs: STUBS, directives: { tooltip: {} } } })
    expect(wrapper.find('.overview').exists()).toBe(true)
  })
})
