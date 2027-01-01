import { describe, it, expect, beforeEach, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick, reactive } from 'vue'
import PrimeVue from 'primevue/config'

import { withClause } from '@/lib/finder/filter'

// The finder's two dates, typed into PrimeVue's own DatePicker, key by key
// (the pane's own spec stubs it). The picker reads a date out of a half-typed
// one and writes it back over the typing, which is what is kept from it here.

const mocks = vi.hoisted(() => ({ app: null }))

vi.mock('@/api', () => ({ api: { http: {} } }))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/lib/location', () => ({ useLocation: () => ({}) }))
vi.mock('@/lib/dialogs', () => ({
  DialogBatchFromFilter: { template: '<div />' },
  DialogBatchAddFiltered: { template: '<div />' }
}))
vi.mock('@/lib/panes/PaneBrowserSample/stores/clipboard.js', () => ({ useClipboard: () => ({}) }))
vi.mock('@/lib/panes/SampleCountCell.vue', () => ({ default: { template: '<i />' } }))
vi.mock('@/lib/base', () => ({
  BaseCopyableField: { template: '<span />' },
  BaseEmptyState: { template: '<div />' },
  BaseLoadError: { template: '<div />' }
}))

import PaneFindSamples from '@/lib/panes/PaneFindSamples/PaneFindSamples.vue'

// The finder with its real time clause: what is taken comes back to the boxes.
const finder = () => mocks.app.data.finder
const range = () => finder().filter.datetime_utc
const given = (from, to) =>
  (finder().filter = withClause(finder().filter, 'datetime_utc', { from, to }))

beforeEach(() => {
  mocks.app = reactive({
    auth: { user: {} },
    data: {
      finder: {
        filter: { v: 1 },
        list: [],
        selected: [],
        total: 0,
        loaded: true,
        setWatching: vi.fn(),
        setRange: vi.fn((range) => {
          finder().filter = withClause(finder().filter, 'datetime_utc', range)
        })
      },
      workspace: { list: [] },
      batch: { focused: null },
      instrument: { list: [] },
      ionization: { mode: { list: [] } }
    },
    ui: {
      help: { directive: () => ({}), docUrl: (path) => path },
      notification: { on: vi.fn() }
    }
  })
})

const mountPane = () =>
  mount(PaneFindSamples, {
    attachTo: document.body,
    global: { plugins: [PrimeVue], directives: { tooltip: {}, help: {} } }
  })
const box = (wrapper, label) => wrapper.find(`input[aria-label="${label}"]`).element

const settle = async () => {
  for (let i = 0; i < 3; i++) await nextTick()
}
// The calendar opens with the focus, before the first key.
const enter = async (el, from = 0) => {
  el.focus()
  await settle()
  el.setSelectionRange(from, el.value.length)
}
// Each key goes in at the caret, over what is selected, as a browser puts it.
const press = async (el, key) => {
  if (key === 'Backspace') {
    if (el.selectionStart === el.selectionEnd) el.selectionStart -= 1
    el.setRangeText('', el.selectionStart, el.selectionEnd, 'end')
  } else {
    el.setRangeText(key, el.selectionStart, el.selectionEnd, 'end')
  }
  el.dispatchEvent(new Event('input', { bubbles: true }))
  await settle()
}
const type = async (el, text) => {
  await enter(el)
  for (const key of text) await press(el, key)
}

describe('a typed date', () => {
  it.each(['2025-08-05', '2025-08-25', '2025-12-31'])('is the day typed: %s', async (day) => {
    const wrapper = mountPane()
    const first = box(wrapper, 'First day')
    await type(first, day)
    expect(first.value).toBe(day)
    expect(range()).toEqual({ from: `${day}T00:00:00Z` })
    wrapper.unmount()
  })

  it('leaves the other end alone while it is half typed', async () => {
    given('2025-08-10T00:00:00Z', null)
    const wrapper = mountPane()
    const last = box(wrapper, 'Last day')
    await type(last, '2025-08-2')
    expect(last.value).toBe('2025-08-2')
    expect(finder().setRange).not.toHaveBeenCalled()

    await press(last, '5')
    expect(range()).toEqual({ from: '2025-08-10T00:00:00Z', to: '2025-08-26T00:00:00Z' })
    wrapper.unmount()
  })

  it('is taken once the one in the box is changed to another whole one', async () => {
    given('2025-08-10T00:00:00Z', null)
    const wrapper = mountPane()
    const first = box(wrapper, 'First day')
    await enter(first, 10)
    await press(first, 'Backspace')
    expect(first.value).toBe('2025-08-1')
    expect(finder().setRange).not.toHaveBeenCalled()

    await press(first, '7')
    expect(range()).toEqual({ from: '2025-08-17T00:00:00Z' })
    wrapper.unmount()
  })

  it('goes back to the one in force when it is left half typed', async () => {
    given('2025-08-10T00:00:00Z', null)
    const wrapper = mountPane()
    const first = box(wrapper, 'First day')
    await type(first, '2025-08-2')
    first.blur()
    await settle()
    expect(first.value).toBe('2025-08-10')
    expect(range()).toEqual({ from: '2025-08-10T00:00:00Z' })
    wrapper.unmount()
  })

  it('opens the end when the box is emptied', async () => {
    given('2025-08-10T00:00:00Z', '2025-08-12T00:00:00Z')
    const wrapper = mountPane()
    const last = box(wrapper, 'Last day')
    await enter(last)
    await press(last, 'Backspace')
    expect(range()).toEqual({ from: '2025-08-10T00:00:00Z' })
    wrapper.unmount()
  })
})
