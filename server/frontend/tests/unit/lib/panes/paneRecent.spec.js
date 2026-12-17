import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { reactive } from 'vue'
import { mount } from '@vue/test-utils'

// The Recent destination lists the batches opened lately, and opening one goes
// to it as a shared link does: workspace, dataset and batch, back to the batch.

const mocks = vi.hoisted(() => ({ app: null, apply: null }))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/lib/location', () => ({ useLocation: () => ({ apply: mocks.apply }) }))
vi.mock('@/lib/base', async () => ({
  BaseTabbedPanel: {
    props: ['label'],
    template: '<section><h2>{{ label }}</h2><slot /></section>'
  },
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
})
afterEach(() => wrapper?.unmount())

const mountWith = (entries) => {
  mocks.app = reactive({ ui: { recent: { entries } } })
  wrapper = mount(PaneRecent)
}

describe('the Recent destination', () => {
  it('lists the batches newest first, with where each is', () => {
    mountWith([entry('b2'), entry('b1')])

    const rows = wrapper.findAll('.recent-entry')
    expect(rows.map((row) => row.find('.recent-name').text())).toEqual(['Batch b2', 'Batch b1'])
    expect(rows[0].find('.recent-where').text()).toBe('Lab › Spring')
  })

  it('opens a batch where it is', async () => {
    mountWith([entry('b2'), entry('b1')])

    await wrapper.findAll('.recent-entry')[1].trigger('click')

    expect(mocks.apply).toHaveBeenCalledWith({ workspace: 'w1', dataset: 'd1', batch: 'b1' })
  })

  it('says what fills it while it is empty', () => {
    mountWith([])

    expect(wrapper.text()).toContain('No batches opened yet')
    expect(wrapper.find('.recent-entry').exists()).toBe(false)
  })
})
