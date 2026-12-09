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
/** The style block of a single-file component. */
const style = (path) => read(path).split('<style')[1]

// The boxes the brief named, and the two that hold the batch chart beside them.
const SIZED_BY_CONTAINER = [
  'routes/Dashboard.vue',
  'lib/charts/BaseChartPlotly.vue',
  'lib/charts/ChartBatchOverview/ChartBatchOverview.vue',
  'lib/charts/ChartBatchAssignments/ChartBatchAssignments.vue',
  'lib/panes/PaneTabBatch.vue',
  'lib/panes/PaneTabSample.vue',
  'lib/panes/PaneBrowserSample/SampleTable.vue'
]

describe('the dashboard layout', () => {
  it('has the toolbar as its one fixed height', () => {
    const rows = style('routes/Dashboard.vue').match(/grid-template-rows:\s*([^;]+);/)[1]

    expect(rows).toBe('60px minmax(0, 1fr) 5px')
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
    const css = style('routes/Dashboard.vue').replace(/\/\*[\s\S]*?\*\//g, '')
    const rule = (selector) => {
      const blocks = [...css.matchAll(/([^{}]+)\{([^}]*)\}/g)]
      return blocks
        .filter(([, selectors]) => selectors.split(',').some((s) => s.trim() === selector))
        .map(([, , body]) => body)
        .join('\n')
    }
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
})
