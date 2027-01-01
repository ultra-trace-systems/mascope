import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

// A ledger row's context menu (MAS-713): Open match on a target row, decided
// in MAS-1772. The look up runs before the menu shows, so the menu opens with
// the entry it offers; a row it has nothing for opens no menu and leaves the
// browser's own alone.

let app
vi.mock('@/stores', () => ({ useApp: () => app }))

const { default: LedgerRowMenu } = await import('@/lib/ledger/LedgerRowMenu.vue')

const show = vi.fn()
// The menu as PrimeVue draws it, near enough: an entry per item, the icon
// slot in it, and a click that runs the entry's command.
const ContextMenuStub = {
  props: ['model', 'pt'],
  emits: ['hide'],
  methods: { show },
  template: `<ul class="menu">
    <li v-for="item in model" :key="item.label" :data-disabled="item.disabled || undefined"
        @click="item.command()">
      {{ item.label }}<slot name="itemicon" :item="item" class="icon" />
    </li>
  </ul>`
}

let holding
const makeApp = ({ sampleId = 's-1' } = {}) =>
  reactive({
    data: {
      sample: { focusedId: sampleId },
      peakAssignment: {
        peak: {
          list: [
            { assigned_formula: 'HNO3', ionization_mechanism_id: 'm-1', target_ion_id: 'ti-1' }
          ]
        }
      },
      match: {
        collection: {
          list: [{ target_collection_id: 'tc-1', target_collection_name: 'Nitrates' }],
          focusedId: null,
          pending: false,
          focus: vi.fn()
        },
        // The one collection holds the ions in `holding`.
        ion: { ionIdsIn: vi.fn(async () => new Set(holding)) },
        visualized: { ion: null, set: vi.fn(), clear: vi.fn() }
      }
    }
  })

const TARGET = { sample_peak_id: 'p-1', target_compound_id: 'tco-1', target_ion_id: 'ti-1' }
const PLAIN = { sample_peak_id: 'p-2', target_compound_id: null, target_ion_id: null }
const BATCH_TARGET = {
  batch_peak_id: 'bp-1',
  consensus_formula: 'HNO3',
  ionization_mechanism_id: 'm-1',
  target: { name: 'Nitric acid' }
}

let wrapper
const mountMenu = ({ scope = 'sample', sampleId = 's-1' } = {}) => {
  app = makeApp({ sampleId })
  const hasTarget =
    scope === 'batch' ? (row) => row.target != null : (row) => row.target_compound_id != null
  wrapper = mount(LedgerRowMenu, {
    props: { scope, hasTarget },
    global: { stubs: { ContextMenu: ContextMenuStub }, directives: { tooltip: {} } }
  })
  return wrapper
}
const rightClick = async (data) => {
  const originalEvent = new MouseEvent('contextmenu', { cancelable: true })
  await wrapper.vm.open({ originalEvent, data })
  await flushPromises()
  return originalEvent
}
const entries = () => wrapper.findAll('li')

beforeEach(() => {
  setActivePinia(createPinia())
  holding = ['ti-1']
})
afterEach(() => {
  wrapper?.unmount()
  vi.clearAllMocks()
})

describe('the ledger row menu', () => {
  it('offers Open match on a target row, and opens the match from it', async () => {
    mountMenu()
    const event = await rightClick(TARGET)

    expect(event.defaultPrevented).toBe(true)
    expect(show).toHaveBeenCalledWith(event)
    expect(entries().map((li) => li.text())).toEqual(['Open match'])
    expect(entries()[0].attributes('data-disabled')).toBeUndefined()

    await entries()[0].trigger('click')
    expect(app.data.match.visualized.set).toHaveBeenCalledWith({
      sampleId: 's-1',
      ionId: 'ti-1',
      collectionId: 'tc-1'
    })
  })

  it("opens no menu on a row no target names, and leaves the browser's", async () => {
    mountMenu()
    const event = await rightClick(PLAIN)

    expect(event.defaultPrevented).toBe(false)
    expect(show).not.toHaveBeenCalled()
    expect(app.data.match.ion.ionIdsIn).not.toHaveBeenCalled()
  })

  it('opens no menu for a target row whose ion is in no collection of the batch', async () => {
    holding = []
    mountMenu()
    await rightClick(TARGET)

    expect(app.data.match.ion.ionIdsIn).toHaveBeenCalled()
    expect(show).not.toHaveBeenCalled()
    expect(wrapper.vm.row).toBeNull()
  })

  // The row's "..." was on screen and was pressed: it opens the menu with the
  // entry off and the reason, where the right-click leaves the row alone.
  it('opens from the button for such a row too, the entry off with the reason', async () => {
    holding = []
    mountMenu()
    const event = new MouseEvent('contextmenu', { cancelable: true })
    await wrapper.vm.openFromButton(TARGET, event)

    expect(show).toHaveBeenCalledWith(event)
    expect(entries()[0].attributes('data-disabled')).toBe('true')
    expect(wrapper.text()).toContain('no target collection of this batch holds')

    // And the right-click after it is the right-click's.
    show.mockClear()
    await rightClick(TARGET)
    expect(show).not.toHaveBeenCalled()
  })

  it('opens the same entry from the button as from a right-click', async () => {
    mountMenu()
    await rightClick(TARGET)
    const [clicked] = wrapper.findComponent(ContextMenuStub).props('model')
    await wrapper.vm.openFromButton(TARGET, new MouseEvent('contextmenu'))
    const [pressed] = wrapper.findComponent(ContextMenuStub).props('model')
    expect({ ...pressed, command: null }).toEqual({ ...clicked, command: null })
  })

  it('opens under the row on the menu key, which the browser sends to the row', async () => {
    mountMenu()
    const row = document.createElement('tr')
    row.getBoundingClientRect = () => ({ left: 10, bottom: 80 })
    const originalEvent = new MouseEvent('contextmenu', { cancelable: true, clientY: 900 })
    row.dispatchEvent(originalEvent)
    await wrapper.vm.open({ originalEvent, data: TARGET })

    expect(originalEvent.defaultPrevented).toBe(true)
    expect(show.mock.calls[0][0].clientY).toBe(80)
  })

  // The menu holds the row it is open on, which the table marks.
  it('holds the row it is open on until it hides', async () => {
    mountMenu()
    await rightClick(TARGET)
    expect(wrapper.vm.row).toEqual(TARGET)

    wrapper.findComponent(ContextMenuStub).vm.$emit('hide')
    await flushPromises()
    expect(wrapper.vm.row).toBeNull()
  })

  it('on Whole batch opens the match on the focused sample', async () => {
    mountMenu({ scope: 'batch' })
    await rightClick(BATCH_TARGET)
    await entries()[0].trigger('click')

    expect(app.data.match.visualized.set).toHaveBeenCalledWith({
      sampleId: 's-1',
      ionId: 'ti-1',
      collectionId: 'tc-1'
    })
  })

  it('on Whole batch with no sample focused is off, says why, and runs nothing', async () => {
    mountMenu({ scope: 'batch', sampleId: null })
    await rightClick(BATCH_TARGET)

    expect(show).toHaveBeenCalled()
    const entry = entries()[0]
    expect(entry.attributes('data-disabled')).toBe('true')
    const reason = entry.get('[data-testid="disabled-reason"]')
    expect(wrapper.text()).toContain('Pick a sample in the strip first')
    // The reason is the entry's description for a reader the tooltip misses.
    expect(reason.exists()).toBe(true)

    await entry.trigger('click')
    expect(app.data.match.visualized.set).not.toHaveBeenCalled()
  })

  it('shows the menu of the last row right-clicked only', async () => {
    holding = ['ti-1', 'ti-2']
    mountMenu()
    let answer
    app.data.match.ion.ionIdsIn.mockImplementationOnce(
      () => new Promise((resolve) => (answer = () => resolve(new Set(holding))))
    )
    const slow = wrapper.vm.open({
      originalEvent: new MouseEvent('contextmenu', { cancelable: true }),
      data: TARGET
    })
    await flushPromises()
    // Another sample's row, whose collections are read on their own.
    app.data.sample.focusedId = 's-2'
    const other = { ...TARGET, sample_peak_id: 'p-3', target_ion_id: 'ti-2' }
    const event = await rightClick(other)
    expect(show).toHaveBeenCalledOnce()
    expect(show).toHaveBeenCalledWith(event)

    answer(true)
    await slow
    expect(show).toHaveBeenCalledOnce()
    expect(wrapper.vm.row).toEqual(other)
  })
})
