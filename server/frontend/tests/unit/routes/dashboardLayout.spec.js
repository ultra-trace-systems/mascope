import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

// The dashboard's heights come from one number, the toolbar's: the dashboard
// row takes what is left of the window, and every box below it down to the
// open tab fills its share of that. Before, each pane worked its height out
// from the window with a constant of its own for the chrome above it
// (calc(100vh - 200px), a padding of 180 or 100), and a taller toolbar or tab
// header put them all out silently. Read from the source: the test runner lays
// nothing out, and what matters is that no such constant is written down.

const SRC = join(import.meta.dirname, '..', '..', '..', 'src')
const read = (path) => readFileSync(join(SRC, path), 'utf8')
/** The style block of a single-file component, after its opening tag. */
const style = (path) =>
  read(path)
    .split('<style')[1]
    .replace(/^[^>]*>/, '')

// Every box that used to work its height out from the window: the dashboard
// grid, its tabs, the charts and tables in them, and the sidebar's lists.
const SIZED_BY_CONTAINER = [
  'routes/Dashboard.vue',
  'lib/charts/BaseChartPlotly.vue',
  'lib/charts/ChartBatchOverview/ChartBatchOverview.vue',
  'lib/charts/ChartBatchAssignments/ChartBatchAssignments.vue',
  'lib/charts/ChartMatchSpectra/ChartMatchSpectra.vue',
  'lib/charts/ChartMatchTimeseries/ChartMatchTimeseries.vue',
  'lib/panes/PaneTabBatch.vue',
  'lib/panes/PaneTabSample.vue',
  'lib/panes/PaneDetail.vue',
  'lib/panes/PaneBrowserSample/SampleStrip.vue',
  'lib/panes/PaneBrowserMatch/PaneBrowserMatch.vue',
  'lib/panes/PaneTabMatch/PaneTabMatch.vue',
  'lib/panes/PaneBrowserSample/SampleTable.vue',
  'lib/panes/PaneFindSamples/PaneFindSamples.vue',
  'lib/panes/PaneRecent.vue',
  'lib/panes/PaneBrowserPeak/PaneBrowserPeak.vue',
  'lib/panes/PanePeakAssign/PanePeakSearch.vue',
  'lib/toolbars/ToolbarAppFilters/SidebarMenu/SidebarMenu.vue',
  'lib/toolbars/ToolbarAppFilters/SidebarMenu/NotificationPane.vue',
  'lib/sidebar/AppSidebar.vue',
  'lib/sidebar/SidebarOutline.vue',
  'lib/sidebar/MainAreaEmpty.vue'
]

// The charts that draw in a tab of the dashboard.
const TAB_CHARTS = [
  'lib/charts/ChartSampleSpectrum/ChartSampleSpectrum.vue',
  'lib/charts/ChartAssignmentTimeseries/ChartAssignmentTimeseries.vue',
  'lib/charts/ChartBatchOverview/ChartBatchOverview.vue',
  'lib/charts/ChartBatchAssignments/ChartBatchAssignments.vue',
  'lib/charts/ChartMatchSpectra/ChartMatchSpectra.vue',
  'lib/charts/ChartMatchTimeseries/ChartMatchTimeseries.vue'
]

/** The bodies of the CSS rules for one selector, comments left out. */
const rules = (css, selector) =>
  [...css.replace(/\/\*[\s\S]*?\*\//g, '').matchAll(/([^{}]+)\{([^}]*)\}/g)]
    .filter(([, selectors]) => selectors.split(',').some((s) => s.trim() === selector))
    .map(([, , body]) => body)
    .join('\n')

describe('the dashboard layout', () => {
  it('has the toolbar as its one fixed height', () => {
    const rows = style('routes/Dashboard.vue').match(/grid-template-rows:\s*([^;]+);/)[1]

    expect(rows).toBe('60px minmax(0, 1fr) 5px')
  })

  // The navigation sidebar takes the left column at its own width, the height
  // of the toolbar and the dashboard together; the main area takes the rest.
  it('gives the sidebar the left column beside the toolbar and the dashboard', () => {
    const css = style('routes/Dashboard.vue')

    expect(css.match(/grid-template-columns:\s*([^;]+);/)[1]).toBe('auto minmax(0, 1fr)')
    expect(css).toMatch(/'sidebar filters'\s*'sidebar dashboard'\s*'progress progress'/)
  })

  // One of the destinations, or the open batch, fills the main area: it is a
  // flex column with min-height 0, and each of its children takes all of it.
  it('fills the main area with what it shows', () => {
    const rule = (selector) => rules(style('routes/Dashboard.vue'), selector)

    expect(rule('#main')).toMatch(/grid-area: dashboard;/)
    expect(rule('#main')).toMatch(/display: flex;\s*flex-direction: column;\s*min-height: 0;/)
    expect(rule('#main > *')).toMatch(/flex: 1 1 0;\s*min-height: 0;/)
  })

  it('works no height out from the window', () => {
    const offenders = SIZED_BY_CONTAINER.filter((path) =>
      /calc\(100vh|useWindowSize|innerHeight/.test(read(path))
    )

    expect(offenders).toEqual([])
  })

  // A flex item's min-height is its content's by default, so a box without
  // min-height: 0 grows to its content and pushes the tab past the window.
  it('is a flex column with min-height 0 from the charts panel down to the open tab', () => {
    const rule = (selector) => rules(style('routes/Dashboard.vue'), selector)
    const chain = [
      '#charts :deep(.p-panel-content-container)',
      '#charts :deep(.p-panel-content-wrapper)',
      '#charts :deep(.p-panel-content)',
      '#charts :deep(.p-tabs)',
      '#charts :deep(.p-tabpanels)'
    ]

    expect(rule('#charts')).toMatch(/height: 100%/)
    for (const selector of ['#charts', ...chain]) {
      expect(rule(selector), selector).toMatch(/display: flex;\s*flex-direction: column;/)
    }
    for (const selector of [...chain, '#charts :deep(.p-tabpanel)']) {
      expect(rule(selector), selector).toMatch(/flex: 1 1 0;\s*min-height: 0;/)
    }
  })

  // The chemistry-first main area (MAS-713): a row of the strip and the
  // ledger-detail splitter, each the main area's height; the detail a column
  // of its header and its rows, which take what the header leaves.
  it('fills the main area with the strip, the ledger and the detail, with peak assignment on', () => {
    const dashboard = (selector) => rules(style('routes/Dashboard.vue'), selector)
    expect(dashboard('.chemistry-main')).toMatch(
      /display: flex;\s*flex-direction: row;[^}]*min-height: 0;\s*min-width: 0;/
    )
    expect(dashboard('.ledger-detail')).toMatch(/flex: 1 1 0;\s*min-width: 0;\s*height: 100%;/)

    const detail = (selector) => rules(style('lib/panes/PaneDetail.vue'), selector)
    expect(detail('.detail')).toMatch(
      /display: flex;\s*flex-direction: column;\s*height: 100%;\s*min-height: 0;/
    )
    expect(detail('.detail-header')).toMatch(/flex: 0 0 auto;/)
    expect(detail('.rows')).toMatch(/flex: 1 1 0;\s*min-height: 0;/)
    expect(detail('.card-panel')).toMatch(/overflow-y: auto;/)

    const strip = (selector) =>
      rules(style('lib/panes/PaneBrowserSample/SampleStrip.vue'), selector)
    expect(strip('.sample-strip')).toMatch(/height: 100%;\s*min-height: 0;/)
    expect(strip('.strip-tab')).toMatch(/width: 30px;/)
    expect(strip('.strip-table')).toMatch(/flex: 1 1 0;\s*min-width: 0;\s*min-height: 0;/)
  })

  it('gives a tab pane the whole tab', () => {
    const wrapper = read('style.css').match(/\.pane-wrapper \{([^}]*)\}/)[1]

    expect(wrapper).toMatch(/height: 100%;/)
    expect(wrapper).not.toMatch(/100vh/)
  })

  it('fills the batch tab with its chart', () => {
    for (const path of [
      'lib/charts/ChartBatchOverview/ChartBatchOverview.vue',
      'lib/charts/ChartBatchAssignments/ChartBatchAssignments.vue'
    ]) {
      expect(read(path), path).toMatch(/<figure[^>]*style="height: 100%; position: relative"/)
    }
  })

  // A chart follows its container by itself (BaseChartPlotly's observer),
  // also when its hidden tab comes forward and the container gets its size
  // back; a tab watcher of its own would only resize it a second time.
  it('has no chart resize itself when its tab shows, or take a height to resize by', () => {
    const offenders = TAB_CHARTS.filter((path) =>
      /watch\(\s*\(\) => app\.ui\.tab\.active|\.resize\(|height: \{\s*type: Number/.test(read(path))
    )

    expect(offenders).toEqual([])
  })
})

describe('the sidebar', () => {
  // The drawer's body is a flex column down to the open tab, which takes at
  // least what the drawer's header and footer leave; the drawer is teleported
  // to the body, so these rules are not scoped.
  it('is a flex column from the drawer body down to the open tab', () => {
    const source = read('lib/toolbars/ToolbarAppFilters/SidebarMenu/SidebarMenu.vue')
    const css = source.split('<style>')[1]

    expect(source).toMatch(/<Drawer\s+class="sidebar-drawer"/)
    expect(rules(css, '.sidebar-drawer .p-drawer-content')).toMatch(
      /display: flex;\s*flex-direction: column;/
    )
    for (const selector of [
      '.sidebar-drawer .p-tabpanels',
      '.sidebar-drawer .p-tabpanel.fill-tab'
    ]) {
      expect(rules(css, selector), selector).toMatch(
        /flex: 1 0 auto;\s*display: flex;\s*flex-direction: column;/
      )
    }
  })

  // Only the tab that fills the drawer is a flex column. Settings has no
  // root of its own, so as a flex column its tab would stop its heading's
  // margins collapsing and push its sections down.
  it('lays out only the notifications tab as a flex column', () => {
    const source = read('lib/toolbars/ToolbarAppFilters/SidebarMenu/SidebarMenu.vue')
    const css = source.split('<style>')[1]
    const tabs = Object.fromEntries(
      [...source.matchAll(/<TabPanel value="(\w+)"([^>]*)>/g)].map(([, value, attrs]) => [
        value,
        attrs.trim()
      ])
    )

    expect(tabs).toEqual({
      notifications: 'class="fill-tab"',
      settings: '',
      about: ''
    })
    expect(rules(css, '.sidebar-drawer .p-tabpanel')).toBe('')
  })

  // The outline scrolls in what the sidebar leaves it between the
  // destinations and the foot, with min-height 0, so a long outline does not
  // push the sidebar past the window.
  it('scrolls the outline in what the sidebar leaves it', () => {
    const css = style('lib/sidebar/AppSidebar.vue')

    expect(rules(css, '.sidebar')).toMatch(/flex-direction: column;/)
    expect(rules(css, '.sidebar')).toMatch(/height: 100%;\s*min-height: 0;/)
    expect(rules(css, '.sidebar-scroll')).toMatch(
      /flex: 1 1 auto;\s*min-height: 0;\s*overflow-y: auto;/
    )
  })

  it('fills the notifications tab, and grows past it with the log', () => {
    const path = 'lib/toolbars/ToolbarAppFilters/SidebarMenu/NotificationPane.vue'

    expect(read(path)).toMatch(/class="notification-pane"/)
    expect(rules(style(path), '.notification-pane')).toMatch(/flex: 1 0 auto;/)
  })

  // The empty state's own height: 100% would be the whole pane, which has the
  // tab's height, and an empty log would scroll the drawer.
  it('keeps an empty log to its own height, under the search field', () => {
    const path = 'lib/toolbars/ToolbarAppFilters/SidebarMenu/NotificationPane.vue'

    expect(rules(style(path), '.notification-pane > .empty-state')).toMatch(/height: auto;/)
  })
})
