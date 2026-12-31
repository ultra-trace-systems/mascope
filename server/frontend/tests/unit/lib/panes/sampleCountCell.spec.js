import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { defineComponent, h, reactive, ref } from 'vue'
import PrimeVue from 'primevue/config'
import DataTable from 'primevue/datatable'
import Column from 'primevue/column'

// The Samples cell of a Raw files row (docs/dev/raw_file_sample_links.md,
// section 4.3): a count of one or more is the link to the file's samples, a 0
// says why there is nothing to open, and a click on the count follows it
// without selecting the row, whose selection Process selected acts on.

const mocks = vi.hoisted(() => ({ links: null }))

vi.mock('@/lib/sampleLinks', async (importOriginal) => ({
  ...(await importOriginal()),
  useSampleLinks: () => mocks.links
}))
// What the real module would bring in with it, unused here.
vi.mock('@/api', () => ({ api: {} }))
vi.mock('@/stores', () => ({ useApp: () => ({}) }))
vi.mock('@/lib/location', () => ({ useLocation: () => ({}) }))

import SampleCountCell from '@/lib/panes/SampleCountCell.vue'

const file = (overrides = {}) => ({
  sample_file_id: 'f1',
  filename: 'Orbi_f1.raw',
  processing_status: 'done',
  sample_item_count: 3,
  ...overrides
})

// The tooltip's text, kept on the element where a test can read it.
const tooltip = {
  mounted(el, binding) {
    el.dataset.tooltip = binding.value?.value ?? binding.value
  },
  updated(el, binding) {
    el.dataset.tooltip = binding.value?.value ?? binding.value
  }
}

const global = { plugins: [PrimeVue], directives: { tooltip } }

const mountCell = (row) => mount(SampleCountCell, { props: { file: row }, global })

describe('SampleCountCell', () => {
  beforeEach(() => {
    const busy = reactive(new Set())
    mocks.links = reactive({
      busy,
      isBusy: (row) => busy.has(row.sample_file_id),
      openSamples: vi.fn()
    })
  })

  describe('a count of one or more', () => {
    it('is a button with the count, named for what it opens', () => {
      const button = mountCell(file()).find('button')

      expect(button.text()).toBe('3')
      expect(button.attributes('aria-label')).toBe('Open the 3 samples of Orbi_f1.raw')
      expect(button.attributes('data-tooltip')).toBe('Open its 3 samples')
      expect(button.attributes('disabled')).toBeUndefined()
    })

    it('names one sample as one', () => {
      const button = mountCell(file({ sample_item_count: 1 })).find('button')

      expect(button.attributes('aria-label')).toBe('Open the sample of Orbi_f1.raw')
      expect(button.attributes('data-tooltip')).toBe('Open its sample')
    })

    it("follows the file's link on a click", async () => {
      const row = file()
      await mountCell(row).find('button').trigger('click')

      expect(mocks.links.openSamples).toHaveBeenCalledWith(row)
    })

    // PrimeVue's table already lets a click on a button pass, but a row's
    // own click listeners (a context menu's, a future row-click) would not.
    it('keeps its click from the row', async () => {
      const onRowClick = vi.fn()
      const Row = defineComponent({
        setup: () => () => h('div', { onClick: onRowClick }, [h(SampleCountCell, { file: file() })])
      })

      await mount(Row, { global }).find('button').trigger('click')

      expect(mocks.links.openSamples).toHaveBeenCalled()
      expect(onRowClick).not.toHaveBeenCalled()
    })

    it('shows a spinner and takes no click while its request is out', async () => {
      const wrapper = mountCell(file())
      mocks.links.busy.add('f1')
      await wrapper.vm.$nextTick()

      const button = wrapper.find('button')
      expect(button.attributes('disabled')).toBeDefined()
      expect(button.find('.p-button-loading-icon').exists()).toBe(true)
    })

    it("is not busy for another file's request", async () => {
      const wrapper = mountCell(file())
      mocks.links.busy.add('other')
      await wrapper.vm.$nextTick()

      expect(wrapper.find('button').attributes('disabled')).toBeUndefined()
    })
  })

  describe('a count of 0', () => {
    it.each([
      ['queued', 'Still being processed'],
      ['needs_chemistry', 'Choose its chemistry first'],
      ['done', 'No samples that you can open']
    ])('is muted text that says why, for a %s file', (status, reason) => {
      const wrapper = mountCell(file({ sample_item_count: 0, processing_status: status }))

      expect(wrapper.find('button').exists()).toBe(false)
      const zero = wrapper.find('.sample-count-zero')
      expect(zero.attributes('data-tooltip')).toBe(reason)
      // The reason beside the 0, for a reader the tooltip never reaches.
      expect(zero.text()).toBe(`0: ${reason}`)
    })

    // A row the list route did not count (an older server).
    it('stands for a row with no count at all', () => {
      const wrapper = mountCell(file({ sample_item_count: undefined }))

      expect(wrapper.find('button').exists()).toBe(false)
      expect(wrapper.find('.sample-count-zero').exists()).toBe(true)
    })
  })

  // In the table it sits in: a multi-select DataTable whose selection is what
  // Process selected and the rest act on.
  describe('in the Raw files table', () => {
    const rows = [file(), file({ sample_file_id: 'f2', filename: 'Orbi_f2.raw' })]

    const Table = defineComponent({
      setup() {
        const selection = ref([rows[1]])
        return () =>
          h(
            DataTable,
            {
              value: rows,
              dataKey: 'filename',
              selectionMode: 'multiple',
              metaKeySelection: true,
              selection: selection.value,
              'onUpdate:selection': (next) => (selection.value = next)
            },
            () => [
              h(Column, { field: 'filename', header: 'Filename' }),
              h(
                Column,
                { field: 'sample_item_count', header: 'Samples' },
                { body: ({ data }) => h(SampleCountCell, { file: data }) }
              )
            ]
          )
      }
    })

    const mountTable = () => mount(Table, { global, attachTo: document.body })
    const selectionOf = (wrapper) => wrapper.findComponent(DataTable).props('selection')

    it('leaves the selection as it was when the count is clicked', async () => {
      const wrapper = mountTable()

      await wrapper.findAll('tbody tr')[0].find('button').trigger('click')

      expect(mocks.links.openSamples).toHaveBeenCalledWith(rows[0])
      expect(selectionOf(wrapper)).toEqual([rows[1]])
      wrapper.unmount()
    })

    // The control: a click elsewhere in the same row does select it, so the
    // case above is the count's doing.
    it('selects the row on a click elsewhere in it', async () => {
      const wrapper = mountTable()

      await wrapper.findAll('tbody tr')[0].find('td').trigger('click')

      expect(selectionOf(wrapper)).toEqual([rows[0]])
      wrapper.unmount()
    })
  })
})
