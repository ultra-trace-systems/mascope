import { describe, it, expect, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import PrimeVue from 'primevue/config'

// The picker of a raw file's samples when they are in more than one batch
// (docs/dev/raw_file_sample_links.md, section 4.4): each batch headed by its
// chain and tagged with its kind, its items under it, and a button for the
// whole batch and one for each item. The dialog says where to go; its owner
// goes there.

// Pure, but its module would bring the location store and the API with it.
vi.mock('@/api', () => ({ api: {} }))
vi.mock('@/stores', () => ({ useApp: () => ({}) }))
vi.mock('@/lib/location', () => ({ useLocation: () => ({}) }))

import { groupByBatch } from '@/lib/sampleLinks'
import DialogOpenSamples from '@/lib/dialogs/DialogOpenSamples.vue'

const item = (id, batch, overrides = {}) => ({
  sample_item_id: id,
  sample_item_name: `sample ${id}`,
  polarity: '-',
  t0: 0,
  t1: 1800,
  sample_batch_id: batch,
  sample_batch_name: `batch ${batch}`,
  sample_batch_type: 'ANALYSIS',
  dataset_id: `d-${batch}`,
  dataset_name: `dataset ${batch}`,
  workspace_id: `w-${batch}`,
  workspace_name: `workspace ${batch}`,
  workspace_is_system: false,
  workspace_status: 'active',
  ...overrides
})

const ROWS = [
  item('i1', 'b1'),
  item('i2', 'b1', { polarity: '+', t0: 600, t1: 1500 }),
  item('i3', 'b2', { workspace_status: 'archived' }),
  item('i4', 'acq', {
    sample_batch_type: 'ACQUISITION',
    workspace_is_system: true,
    sample_item_name: null
  })
]

// The real buttons and tags, so their labels are what a reader gets; the
// dialog's frame only shows its content while open.
const STUBS = {
  Dialog: {
    props: ['visible', 'header'],
    template: '<div v-if="visible" class="dialog"><h2>{{ header }}</h2><slot /></div>'
  }
}

const mountDialog = (rows = ROWS, props = {}) =>
  mount(DialogOpenSamples, {
    props: { visible: true, groups: groupByBatch(rows), filename: 'Orbi_f1.raw', ...props },
    global: { plugins: [PrimeVue], stubs: STUBS, directives: { tooltip: {} } }
  })

const group = (wrapper, batch) => wrapper.find(`[data-batch="${batch}"]`)

describe('DialogOpenSamples', () => {
  it("is titled by the file's name", () => {
    expect(mountDialog().find('h2').text()).toBe('Samples of Orbi_f1.raw')
  })

  it('heads each batch with its chain, own workspaces first', () => {
    const wrapper = mountDialog()

    const heads = wrapper.findAll('.chain').map((chain) => chain.text().replace(/\s+/g, ' '))
    expect(heads).toEqual([
      'workspace b1 > dataset b1 > batch b1',
      'workspace b2 > dataset b2 > batch b2',
      'workspace acq > dataset acq > batch acq'
    ])
  })

  it('tags each batch by its kind, and an archived workspace as Archived', () => {
    const wrapper = mountDialog()

    const tags = (batch) =>
      group(wrapper, batch)
        .findAll('.p-tag')
        .map((tag) => tag.text())
    expect(tags('b1')).toEqual(['Analysis'])
    expect(tags('b2')).toEqual(['Analysis', 'Archived'])
    expect(tags('acq')).toEqual(['Acquisition'])
  })

  it('lists each item with its name, polarity and time window in minutes', () => {
    const wrapper = mountDialog()

    const items = group(wrapper, 'b1').findAll('.item')
    expect(items).toHaveLength(2)
    expect(items[0].find('.item-name').text()).toBe('sample i1')
    expect(items[1].findAll('.item-meta').map((meta) => meta.text())).toEqual([
      'Polarity +',
      '10-25 min'
    ])
    // An item with no name is told by its id.
    expect(group(wrapper, 'acq').find('.item-name').text()).toBe('i4')
  })

  it('opens the whole batch from its button', async () => {
    const wrapper = mountDialog()

    await group(wrapper, 'b1').find('button.open-group').trigger('click')

    expect(wrapper.emitted('open')).toEqual([
      [
        {
          workspace: 'w-b1',
          dataset: 'd-b1',
          batch: 'b1',
          samples: ['i1', 'i2'],
          tab: 'batch',
          destination: null
        }
      ]
    ])
  })

  it('opens one item alone from its own button', async () => {
    const wrapper = mountDialog()

    await group(wrapper, 'b1').findAll('button.open-item')[1].trigger('click')

    expect(wrapper.emitted('open')).toEqual([
      [
        {
          workspace: 'w-b1',
          dataset: 'd-b1',
          batch: 'b1',
          samples: ['i2'],
          tab: 'sample',
          destination: null
        }
      ]
    ])
  })

  // Buttons rather than row clicks: each says what it opens to a reader who
  // cannot see the row it sits in.
  it('names what each button opens', () => {
    const wrapper = mountDialog()

    expect(group(wrapper, 'b2').find('button.open-group').attributes('aria-label')).toBe(
      'Open in this batch: workspace b2 > dataset b2 > batch b2'
    )
    expect(group(wrapper, 'b1').find('button.open-item').attributes('aria-label')).toBe(
      'Open the sample sample i1'
    )
  })

  it('shows nothing while shut', () => {
    expect(mountDialog(ROWS, { visible: false }).find('.dialog').exists()).toBe(false)
  })
})
