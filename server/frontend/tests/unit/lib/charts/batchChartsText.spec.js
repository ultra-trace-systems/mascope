import { describe, it, expect, vi, afterEach } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import { nextTick } from 'vue'

// Plotly renders HTML-like tags in the titles the two batch charts hand it. The
// charts write some of their own; a name someone typed shows as it was typed.

const { app, chart } = vi.hoisted(() => ({
  app: {
    data: {
      batch: { focused: { sample_batch_name: 'Batch <b>1</b> & "dry"' } },
      sample: { list: [], selectedIds: [], unfocus: () => {} },
      match: {
        collection: { focused: { target_collection_name: 'Acids <i>x</i> & "co"' } },
        ion: { selected: [] }
      }
    },
    ui: { darkmode: { active: false }, help: { docUrl: (path = '') => `/docs/${path}` } }
  },
  chart: { error: null }
}))

vi.mock('@/stores', () => ({ useApp: () => app }))
vi.mock('@/lib/toolbars', () => ({ ToolbarDrawMode: true, ToolbarIntensityScale: true }))
vi.mock('@/lib/panes/PaneBrowserSample/stores', () => ({
  useSampleScroller: () => ({ scrollToSamples: () => {} }),
  focusSamplePeak: () => {}
}))
const chartData = () => ({
  traces: [],
  xFields: [],
  xField: { field: 'f', kind: 'custom', label: 'Inlet <u>t</u> & "p"' },
  resetChart: false,
  pending: false,
  error: chart.error
})
vi.mock('@/lib/charts/ChartBatchOverview/data', () => ({ useChartData: chartData }))
vi.mock('@/lib/charts/ChartBatchAssignments/data', () => ({
  useChartAssignmentsData: chartData
}))
vi.mock('@/lib/charts/BaseChartPlotly.vue', () => ({
  default: {
    props: ['id', 'title', 'subtitle', 'data', 'layout', 'selectedPoints', 'loading'],
    methods: { resetZoom: () => {} },
    template: '<div class="plot" />'
  }
}))

const { default: BaseChartPlotly } = await import('@/lib/charts/BaseChartPlotly.vue')
const { default: ChartBatchOverview } =
  await import('@/lib/charts/ChartBatchOverview/ChartBatchOverview.vue')
const { default: ChartBatchAssignments } =
  await import('@/lib/charts/ChartBatchAssignments/ChartBatchAssignments.vue')

enableAutoUnmount(afterEach)

afterEach(() => {
  chart.error = null
})

const plotProps = async (Chart) => {
  const wrapper = mount(Chart, {
    global: { stubs: { Select: true, FloatLabel: true }, directives: { help: {} } }
  })
  await nextTick()
  return wrapper.findComponent(BaseChartPlotly).props()
}

describe.each([
  ['ChartBatchOverview', ChartBatchOverview],
  ['ChartBatchAssignments', ChartBatchAssignments]
])('%s titles', (name, Chart) => {
  it('shows the batch name as typed, inside its own markup', async () => {
    const { title } = await plotProps(Chart)
    expect(title).toContain('<b> Batch &lt;b&gt;1&lt;/b&gt; &amp; "dry" </b>')
  })

  it("shows the X axis field's label as typed", async () => {
    const { layout } = await plotProps(Chart)
    expect(layout.xaxis.title.text).toBe('Inlet &lt;u&gt;t&lt;/u&gt; &amp; "p"')
  })
})

describe('subtitles', () => {
  it('shows the collection name as typed', async () => {
    const { subtitle } = await plotProps(ChartBatchOverview)
    expect(subtitle).toContain('<i>Targets:</i>\t\t Acids &lt;i&gt;x&lt;/i&gt; &amp; "co"')
  })

  it("shows the server's error as written", async () => {
    chart.error = 'No batch <b>7</b> & "x"'
    const { subtitle } = await plotProps(ChartBatchAssignments)
    expect(subtitle).toBe(
      '<i>Could not load the selected batch peaks:</i> No batch &lt;b&gt;7&lt;/b&gt; &amp; "x"'
    )
  })
})
