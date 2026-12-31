import { describe, it, expect, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

// The Batch tab of the targeted layout, drawn with peak assignment off: the
// batch overview of the selected target ions, the whole tab. With assignment
// on there is no Batch tab; the batch chart and the batch peak's card are the
// detail column's (paneDetail.spec.js).

vi.mock('@/lib/charts', () => ({
  ChartBatchOverview: { template: '<div class="overview" />' },
  ChartBatchAssignments: { template: '<div class="assignments" />' }
}))

const { default: PaneTabBatch } = await import('@/lib/panes/PaneTabBatch.vue')

describe('PaneTabBatch', () => {
  it('is the batch overview, and nothing of the assignment views', () => {
    const wrapper = mount(PaneTabBatch)
    expect(wrapper.find('.overview').exists()).toBe(true)
    expect(wrapper.find('.assignments').exists()).toBe(false)
    expect(wrapper.find('.p-splitter').exists()).toBe(false)
  })

  // The chart follows its container by itself (BaseChartPlotly), so the tab
  // is as tall as the dashboard gives it, and no height is worked out from
  // the window.
  it('fills the tab, in the style', () => {
    const source = readFileSync(
      join(import.meta.dirname, '../../../../src/lib/panes/PaneTabBatch.vue'),
      'utf8'
    )
    expect(source).toMatch(/\.batch-tab \{[^}]*height: 100%;/)
    expect(source).not.toMatch(/100vh/)
  })
})
