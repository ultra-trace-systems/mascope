import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { reactive } from 'vue'
import { mount } from '@vue/test-utils'

// The Recent destination lists the batches opened lately, and opening one goes
// to it as a shared link does: workspace, dataset and batch, back to the batch.

const mocks = vi.hoisted(() => ({ app: null, apply: null }))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/lib/location', () => ({ useLocation: () => ({ apply: mocks.apply }) }))
vi.mock('@/lib/base', async () => ({
  BaseEmptyState: (await import('@/lib/base/BaseEmptyState.vue')).default
}))

import PaneRecent from '@/lib/panes/PaneRecent.vue'

const entry = (id) => ({
  workspace_id: 'w1',
  workspace_name: 'Lab',
  dataset_id: 'd1',
  dataset_name: 'Spring',
  sample_batch_id: id,
  sample_batch_name: `Batch ${id}`,
  opened_utc: '2026-12-17T09:00:00Z'
})

let wrapper
beforeEach(() => {
  mocks.apply = vi.fn()
  vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] })
  vi.setSystemTime(new Date('2026-12-17T09:05:00Z'))
})
afterEach(() => {
  wrapper?.unmount()
  vi.useRealTimers()
})

const mountWith = (entries) => {
  mocks.app = reactive({ ui: { recent: { entries } } })
  wrapper = mount(PaneRecent, {
    global: { directives: { tooltip: (el, { value }) => (el.dataset.tip = value ?? '') } }
  })
}

describe('the Recent destination', () => {
  it('lists the batches newest first, with where each is', () => {
    mountWith([entry('b2'), entry('b1')])

    const rows = wrapper.findAll('.recent-entry')
    expect(rows.map((row) => row.find('.recent-name').text())).toEqual(['Batch b2', 'Batch b1'])
    expect(rows[0].find('.recent-where').text()).toBe('Lab › Spring')
  })

  // How long ago reads at a glance in a list by recency; the time itself, as
  // the app writes times, is in the tooltip. The clock moves it on.
  it('says when each was opened as how long ago, the time in its tooltip', async () => {
    mountWith([entry('b2')])
    const when = () => wrapper.find('.recent-when')

    expect(when().text()).toBe('5 minutes ago')
    expect(when().attributes('data-tip')).toMatch(/^2026-12-17 \d\d:00$/)

    vi.advanceTimersByTime(60 * 60 * 1000)
    await wrapper.vm.$nextTick()
    expect(when().text()).toBe('1 hour ago')
  })

  it('opens a batch where it is', async () => {
    mountWith([entry('b2'), entry('b1')])

    await wrapper.findAll('.recent-entry')[1].trigger('click')

    expect(mocks.apply).toHaveBeenCalledWith({ workspace: 'w1', dataset: 'd1', batch: 'b1' })
  })

  // The breadcrumb names the page: a heading over the list would say Recent
  // a second time, right under it.
  it('starts with the list, under no heading of its own', () => {
    mountWith([entry('b2')])

    expect(wrapper.find('h1, h2, h3, .p-panel-header').exists()).toBe(false)
    expect(wrapper.find('section.recent > :first-child').classes()).toContain('recent-list')
    expect(wrapper.find('section.recent').attributes('aria-label')).toBe('Recent')
  })

  it('says what fills it while it is empty', () => {
    mountWith([])

    expect(wrapper.text()).toContain('No batches opened yet')
    expect(wrapper.find('.recent-entry').exists()).toBe(false)
  })
})
