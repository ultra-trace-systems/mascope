import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

// The detail column of the chemistry-first main area (MAS-713): no tabs, three
// rows - the inspector card, the spectrum, the time series - in a vertical
// splitter. The scope (the tab store's `active`) picks the card, and on Whole
// batch with batch peaks plotted the time series is the batch chart. A match
// opened from a target row (Open match, MAS-1772) takes the three rows' place.

vi.mock('@/lib/charts', () => ({
  ChartSampleSpectrum: { template: '<div class="spectrum" />' },
  ChartAssignmentTimeseries: { template: '<div class="timeseries" />' },
  ChartBatchAssignments: { template: '<div class="batch-chart" />' }
}))
vi.mock('@/lib/base', () => ({
  BaseEmptyState: {
    props: ['icon', 'title', 'hint'],
    template: '<div class="empty">{{ title }}</div>'
  }
}))
vi.mock('@/lib/panes/PanePeakAssign/PanePeakAssign.vue', () => ({
  default: {
    name: 'PanePeakAssign',
    props: ['showSearch'],
    emits: ['update:showSearch'],
    template: '<div class="inspector" />'
  }
}))
vi.mock('@/lib/panes/PanePeakAssign/PanePeakSearch.vue', () => ({
  default: { name: 'PanePeakSearch', emits: ['close'], template: '<div class="search" />' }
}))
vi.mock('@/lib/panes/PanePeakAssign/PaneBatchPeak.vue', () => ({
  default: { template: '<div class="batch-card" />' }
}))
vi.mock('@/lib/panes/PaneTabMatch', () => ({
  PaneTabMatch: { template: '<div class="match-pane" />' }
}))

let app
vi.mock('@/stores', () => ({ useApp: () => app }))

const { default: PaneDetail } = await import('@/lib/panes/PaneDetail.vue')
const { useBatchPeakCard } = await import('@/lib/panes/PaneBrowserMatch/stores/batchPeakCard.js')
const { usePeakSearch } = await import('@/lib/panes/PanePeakAssign/stores/peakSearch.js')
const { useOpenMatch } = await import('@/lib/panes/PaneBrowserMatch/stores/openMatch.js')

const SplitterStub = {
  name: 'SplitterStub',
  props: ['layout', 'stateKey', 'stateStorage'],
  template:
    '<div class="splitter" :data-layout="layout ?? \'horizontal\'" :data-key="stateKey">' +
    '<slot /></div>'
}
const STUBS = {
  Splitter: SplitterStub,
  SplitterPanel: {
    name: 'PanelStub',
    props: ['size', 'minSize'],
    template: '<div class="panel"><slot /></div>'
  },
  Button: { emits: ['click'], template: '<button @click="$emit(\'click\')" />' }
}

function makeApp({
  tab = 'sample',
  selected = [],
  list = [],
  sample = { sample_item_id: 's-1' }
} = {}) {
  return reactive({
    data: {
      batch: { focusedId: 'b-1' },
      sample: { focusedId: sample?.sample_item_id ?? null, focused: sample },
      batchPeak: { list, selected },
      match: {
        collection: { list: [], focusedId: null, pending: false },
        visualized: {
          ion: null,
          isotopes: null,
          clear: vi.fn(() => (app.data.match.visualized.ion = null))
        }
      }
    },
    ui: { tab: { active: tab }, help: { docUrl: (path = '') => `/docs/${path}` } }
  })
}

let wrapper
const mountDetail = (options = {}, mountOptions = {}) => {
  app = makeApp(options)
  wrapper = mount(PaneDetail, {
    ...mountOptions,
    global: { stubs: STUBS, directives: { tooltip: {}, help: {} } }
  })
  return wrapper
}
// What each row holds, top to bottom.
const rows = () =>
  wrapper
    .findAllComponents({ name: 'PanelStub' })
    .map((panel) => panel.element.firstElementChild?.classList[0])

beforeEach(() => {
  localStorage.clear()
  setActivePinia(createPinia())
})
afterEach(() => wrapper?.unmount())

describe('PaneDetail on This sample', () => {
  it('stacks the card, the spectrum and the time series, in a splitter of its own', () => {
    mountDetail()
    const splitter = wrapper.findComponent({ name: 'SplitterStub' })

    expect(splitter.props('layout')).toBe('vertical')
    expect(splitter.props('stateKey')).toBe('detail-rows-split')
    expect(rows()).toEqual(['inspector', 'spectrum', 'timeseries'])
    expect(
      wrapper.findAllComponents({ name: 'PanelStub' }).map((panel) => panel.props('size'))
    ).toEqual([42, 30, 28])
    expect(wrapper.find('#detail-heading').text()).toBe('Peak')
    expect(wrapper.find('[data-testid="batch-card-close"]').exists()).toBe(false)
  })

  // The charts fill their rows and follow them by themselves (BaseChartPlotly),
  // so the column hands them no height.
  it('hands the charts no height', () => {
    mountDetail()
    expect(wrapper.find('.spectrum').attributes('height')).toBeUndefined()
    expect(wrapper.find('.timeseries').attributes('height')).toBeUndefined()
  })

  it('shows the search in place of the time series while the inspector asks for it', async () => {
    mountDetail()
    wrapper.findComponent({ name: 'PanePeakAssign' }).vm.$emit('update:showSearch', true)
    await wrapper.vm.$nextTick()
    expect(rows()).toEqual(['inspector', 'spectrum', 'search'])

    wrapper.findComponent({ name: 'PanePeakSearch' }).vm.$emit('close')
    await wrapper.vm.$nextTick()
    expect(rows()).toEqual(['inspector', 'spectrum', 'timeseries'])
  })

  // The sample ledger's Curate opens the search through the store; the column
  // closes it when it goes.
  it('shows the search the ledger asks for, and closes it when it goes', () => {
    const search = usePeakSearch()
    search.open = true
    mountDetail()
    expect(rows()).toEqual(['inspector', 'spectrum', 'search'])
    expect(wrapper.findComponent({ name: 'PanePeakAssign' }).props('showSearch')).toBe(true)

    wrapper.unmount()
    wrapper = null
    expect(search.open).toBe(false)
  })

  it("keeps the time series with batch peaks plotted: the batch chart is Whole batch's", () => {
    mountDetail({ selected: [{ batch_peak_id: 'bp-1' }, { batch_peak_id: 'bp-2' }] })
    expect(rows()).toEqual(['inspector', 'spectrum', 'timeseries'])
  })
})

// The batch peak's card is Whole batch's: an opened one waits there while
// This sample shows the sample's card.
describe("PaneDetail on This sample, a batch peak's card open", () => {
  it("shows the sample's card, and no close for the batch peak's", async () => {
    mountDetail()
    useBatchPeakCard().open('bp-1')
    // Opening it switches to Whole batch; back to This sample by hand.
    app.ui.tab.active = 'sample'
    await flushPromises()
    expect(rows()[0]).toBe('inspector')
    expect(wrapper.find('[data-testid="batch-card-close"]').exists()).toBe(false)
  })
})

describe('PaneDetail on Whole batch', () => {
  // A batch opens on Whole batch with no sample focused: the spectrum's row
  // says what brings one in, rather than drawing empty axes.
  it('says how to bring a spectrum in while no sample is focused', async () => {
    mountDetail({ tab: 'batch', sample: null })
    expect(rows()[1]).toBe('empty')
    expect(wrapper.find('[data-testid="detail-spectrum"]').text()).toBe('No sample focused')

    app.data.sample.focused = { sample_item_id: 's-2' }
    await wrapper.vm.$nextTick()
    expect(rows()[1]).toBe('spectrum')
  })

  it('says how to open a batch peak while none is open', () => {
    mountDetail({ tab: 'batch' })
    expect(rows()).toEqual(['empty', 'spectrum', 'timeseries'])
    expect(wrapper.find('.empty').text()).toBe('No batch peak open')
    expect(wrapper.find('#detail-heading').text()).toBe('Batch peak')
    expect(wrapper.find('[data-testid="batch-card-close"]').exists()).toBe(false)
  })

  it("shows the batch peak's card once one is open, and its close", async () => {
    mountDetail({ tab: 'batch' })
    useBatchPeakCard().open('bp-1')
    await flushPromises()
    expect(rows()).toEqual(['batch-card', 'spectrum', 'timeseries'])
    expect(wrapper.find('[data-testid="batch-card-close"]').exists()).toBe(true)
  })

  // The card counts only while its batch is the focused one.
  it('drops the card as another batch is focused', async () => {
    mountDetail({ tab: 'batch' })
    useBatchPeakCard().open('bp-1')
    await flushPromises()
    app.data.batch.focusedId = 'b-2'
    await flushPromises()
    expect(rows()[0]).toBe('empty')
  })

  it('draws the batch chart in place of the time series once a batch peak is plotted', async () => {
    mountDetail({ tab: 'batch' })
    expect(rows()[2]).toBe('timeseries')
    app.data.batchPeak.selected = [{ batch_peak_id: 'bp-1' }]
    await wrapper.vm.$nextTick()
    expect(rows()[2]).toBe('batch-chart')
  })

  // MAS-2016: the open batch peak is plotted whether or not its row is ticked.
  it('draws the batch chart for an open card with nothing ticked, until it closes', async () => {
    mountDetail({ tab: 'batch', list: [{ batch_peak_id: 'bp-1' }] })
    const card = useBatchPeakCard()
    card.open('bp-1')
    await flushPromises()
    expect(rows()).toEqual(['batch-card', 'spectrum', 'batch-chart'])
    expect(app.data.batchPeak.selected).toEqual([])

    card.close()
    await flushPromises()
    expect(rows()[2]).toBe('timeseries')

    // Ticked as well, its row keeps the chart.
    app.data.batchPeak.selected = [{ batch_peak_id: 'bp-1' }]
    card.open('bp-1')
    await flushPromises()
    card.close()
    await flushPromises()
    expect(rows()[2]).toBe('batch-chart')
  })

  it('never shows the search here, which belongs to a sample', () => {
    usePeakSearch().open = true
    mountDetail({ tab: 'batch' })
    expect(rows()[2]).toBe('timeseries')
  })

  it('moves the focus to its heading as the card closes, where no row takes it', async () => {
    const host = document.createElement('div')
    document.body.append(host)
    mountDetail({ tab: 'batch' }, { attachTo: host })
    const card = useBatchPeakCard()
    const close = async () => {
      card.open('bp-1')
      await flushPromises()
      const button = wrapper.find('[data-testid="batch-card-close"]')
      button.element.focus()
      await button.trigger('click')
      expect(card.openId).toBeNull()
    }
    await close()
    const heading = wrapper.find('#detail-heading').element
    expect(document.activeElement).toBe(heading)

    // The row takes it.
    heading.blur()
    card.registerLedger(() => true)
    await close()
    expect(document.activeElement).not.toBe(heading)
    wrapper.unmount()
    wrapper = null
    host.remove()
  })
})

describe('PaneDetail with a match open', () => {
  const ION = { target_ion_id: 'ti-1', target_ion_formula: 'NO3-' }

  it.each(['sample', 'batch'])(
    'shows the Match view in place of the three rows on %s, and Back closes it',
    async (tab) => {
      mountDetail({ tab })
      app.data.match.visualized.ion = ION
      await wrapper.vm.$nextTick()

      expect(wrapper.find('[data-testid="detail-match"] .match-pane').exists()).toBe(true)
      expect(wrapper.findComponent({ name: 'SplitterStub' }).exists()).toBe(false)
      expect(wrapper.find('#detail-heading').text()).toBe('Match')

      await wrapper.find('[data-testid="match-back"]').trigger('click')
      expect(app.data.match.visualized.clear).toHaveBeenCalledOnce()
      expect(rows()[1]).toBe('spectrum')
      expect(wrapper.find('[data-testid="match-back"]').exists()).toBe(false)
    }
  )

  // `set` is debounced and the match loads after it: the view shows from the
  // click, saying it is opening, and mounts the match once it arrives (its
  // parts read the ion).
  it('says the match is opening from the click on, and shows it once it arrives', async () => {
    mountDetail()
    useOpenMatch().requested = true
    await wrapper.vm.$nextTick()
    const view = wrapper.find('[data-testid="detail-match"]')
    expect(view.exists()).toBe(true)
    expect(view.find('.match-pane').exists()).toBe(false)
    expect(view.find('.empty').text()).toBe('Opening the match')

    app.data.match.visualized.ion = ION
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-testid="detail-match"] .match-pane').exists()).toBe(true)
  })

  it('says so where the match could not be read', async () => {
    mountDetail()
    useOpenMatch().requested = true
    app.data.match.visualized.isotopes = []
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-testid="detail-match"] .empty').text()).toBe('No match to show')
    expect(wrapper.find('[data-testid="match-back"]').exists()).toBe(true)
  })

  it("puts the batch peak's close away while the match shows", async () => {
    mountDetail({ tab: 'batch' })
    useBatchPeakCard().open('bp-1')
    app.data.match.visualized.ion = ION
    await flushPromises()
    expect(wrapper.find('[data-testid="batch-card-close"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="match-back"]').exists()).toBe(true)
  })

  it('moves the focus to its heading as Back closes the match', async () => {
    const host = document.createElement('div')
    document.body.append(host)
    mountDetail({}, { attachTo: host })
    app.data.match.visualized.ion = ION
    await wrapper.vm.$nextTick()
    const back = wrapper.find('[data-testid="match-back"]')
    back.element.focus()
    await back.trigger('click')
    expect(document.activeElement).toBe(wrapper.find('#detail-heading').element)
    wrapper.unmount()
    wrapper = null
    host.remove()
  })
})
