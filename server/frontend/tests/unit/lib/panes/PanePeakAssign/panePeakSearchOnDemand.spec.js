import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { ref } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

// Every pane goes when its test does, so no earlier pane can launch a search
// in a later test.
enableAutoUnmount(afterEach)

// Embedded beside the peak browser (the legacy Sample layout), the composition
// search searches on demand: browsing peaks there used to post one search per
// peak stop (ux_review_2026_10.md, F16). The Re-search takeover, which the
// user opens to search, still follows the focused peak.

const PEAK_A = { peak_id: 'p-a', mz: 250.1234, height: 1000 }
const PEAK_B = { peak_id: 'p-b', mz: 431.7001, height: 500 }
const PEAK_C = { peak_id: 'p-c', mz: 512.0042, height: 200 }

// Each search is acknowledged as the route does it, with a 202 whose
// `Process-ID` header names the background task.
const { search, handlers, claim } = vi.hoisted(() => {
  let launched = 0
  return {
    search: vi.fn(() =>
      Promise.resolve({ status: 202, headers: { 'process-id': `p-${++launched}` } })
    ),
    handlers: new Map(),
    claim: vi.fn()
  }
})

let focusedPeak

vi.mock('@/stores', () => ({
  useApp: () => ({
    data: {
      sample: { focusedId: 'si-1', focused: { ionization_mode_id: 'mode-1' } },
      batch: { focused: null },
      peak: {
        list: [PEAK_A, PEAK_B, PEAK_C],
        get focused() {
          return focusedPeak.value
        }
      },
      target: { compound: { list: [] } },
      ionization: {
        mode: { list: [{ ionization_mode_id: 'mode-1', ionization_mechanism_ids: ['mech-1'] }] },
        mechanism: {
          list: [{ ionization_mechanism_id: 'mech-1', ionization_mechanism: '[M+NO3]-' }]
        }
      },
      match: { params: { typeDefaults: {} } },
      peakAssignment: { peak: { forPeak: () => null, curate: vi.fn() } }
    },
    ui: {
      density: { rowHeight: (px) => px },
      help: {
        docUrl: (path = '') => `/docs/${path}`,
        top: () => ({}),
        bottom: () => ({}),
        bottom_end: () => ({}),
        left: () => ({}),
        right: () => ({})
      },
      notification: { on: (type, handler) => handlers.set(type, handler), claim }
    }
  })
}))

// /params with both fields set and no debounce, so a search that is going to
// launch has launched by the time the promises are flushed.
vi.mock('@/api', () => ({
  api: {
    http: {
      get: (url) => {
        if (url.startsWith('/cheminfo/mz/match/result/')) {
          return Promise.resolve([
            { target_compound_formula: 'C10H16O4', ionization_mechanism_id: 'mech-1' }
          ])
        }
        if (url === '/params') {
          return Promise.resolve({
            data: {
              data: {
                params: {
                  peak_assignment: { mz_precision_ppm: 3, formula_ranges: 'C1-30 H0-60 O0-20' },
                  cheminfo_config: { DEBOUNCE_DELAY_MS: 0 }
                }
              }
            }
          })
        }
        return Promise.reject(new Error('Not found'))
      },
      post: search
    }
  }
}))

vi.mock('@/lib/features', () => ({ peakAssignmentEnabled: true }))
vi.mock('@/lib/base', () => ({
  BaseTierTag: { template: '<span />' },
  BaseMatchTag: { template: '<span />' }
}))
vi.mock('@/lib/dialogs', () => ({ PopoverTargetCompoundAdd: { template: '<span />' } }))
vi.mock('@/lib/panes/PanePeakAssign/preview.js', () => ({
  usePreview: () => ({ peak: ref(null) })
}))

const STUBS = {
  DataTable: { props: ['value'], template: '<div class="dt">{{ value.length }}</div>' },
  Column: true,
  Button: {
    props: ['disabled', 'label'],
    template: '<button :disabled="disabled">{{ label }}</button>'
  },
  ToggleSwitch: {
    props: ['modelValue', 'inputId'],
    emits: ['update:modelValue'],
    template:
      '<input type="checkbox" :id="inputId" :checked="modelValue" ' +
      '@change="$emit(\'update:modelValue\', $event.target.checked)" />'
  },
  FloatLabel: { template: '<div><slot /></div>' },
  MultiSelect: true,
  ProgressSpinner: true,
  InputNumber: true,
  InputText: true
}

const { default: PanePeakSearch } = await import('@/lib/panes/PanePeakAssign/PanePeakSearch.vue')

async function mountPane(props = { embedded: true }) {
  const wrapper = mount(PanePeakSearch, {
    props,
    global: { stubs: STUBS, directives: { tooltip: {}, help: {} } }
  })
  await flushPromises()
  await flushPromises()
  return wrapper
}

async function focus(peak) {
  focusedPeak.value = peak
  await flushPromises()
  await flushPromises()
}

/** The m/z of every search posted so far. */
const searchedMz = () => search.mock.calls.map(([, body]) => body.mz)
const searchButton = (wrapper) => wrapper.find('[data-testid="search-now"]')
const followSwitch = (wrapper) => wrapper.find('input#peakSearchFollow')

async function setFollow(wrapper, on) {
  await followSwitch(wrapper).setValue(on)
  await flushPromises()
  await flushPromises()
}

/** Deliver the finished search the pane launched last, with one row. */
async function finishLastSearch(peak) {
  const { headers } = await search.mock.results.at(-1).value
  const processId = headers['process-id']
  handlers.get('match_compositions_by_mz')({
    status: 'success',
    process_id: processId,
    data: { sample_item_id: 'si-1', mz: peak.mz, total: 1, results: 1 }
  })
  await flushPromises()
}

beforeEach(() => {
  localStorage.clear()
  setActivePinia(createPinia())
  focusedPeak = ref(PEAK_A)
  handlers.clear()
})
afterEach(() => vi.clearAllMocks())

describe('PanePeakSearch embedded beside the peak browser', () => {
  it('posts nothing on mount, and says how to search', async () => {
    const wrapper = await mountPane()

    expect(search).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="search-on-demand"]').exists()).toBe(true)
    expect(searchButton(wrapper).attributes('disabled')).toBeUndefined()
  })

  it('posts nothing while three peaks are browsed', async () => {
    await mountPane()

    await focus(PEAK_B)
    await focus(PEAK_C)
    await focus(PEAK_A)

    expect(search).not.toHaveBeenCalled()
  })

  it('searches the focused peak once when the button is pressed', async () => {
    const wrapper = await mountPane()
    await focus(PEAK_B)

    await searchButton(wrapper).trigger('click')
    await flushPromises()

    expect(searchedMz()).toEqual([PEAK_B.mz])
    expect(search.mock.calls[0][0]).toBe('/cheminfo/mz/match/sample/si-1')
    // Pressed again on the same peak, it has nothing to add.
    expect(searchButton(wrapper).attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="search-on-demand"]').exists()).toBe(false)
  })

  // The toast rule of MAS-149: the outcome is on screen, so it is not toasted.
  it('claims the search it was asked for, so its result is not toasted', async () => {
    const wrapper = await mountPane()

    await searchButton(wrapper).trigger('click')
    await flushPromises()

    const { headers } = await search.mock.results[0].value
    expect(claim).toHaveBeenCalledWith(headers['process-id'])
  })

  it('takes the rows away when the focus moves on, and searches nothing', async () => {
    const wrapper = await mountPane()
    await searchButton(wrapper).trigger('click')
    await flushPromises()
    await finishLastSearch(PEAK_A)
    expect(wrapper.vm.results).toHaveLength(1)

    await focus(PEAK_B)

    expect(search).toHaveBeenCalledTimes(1)
    expect(wrapper.vm.results).toHaveLength(0)
    expect(wrapper.vm.resultsPeakId).toBeNull()
    // The counts went with the rows: the header never reads the last
    // search's numbers under the new peak's m/z.
    expect(wrapper.find('.search-sub').text()).toMatch(/showing\s+0 \/ 0\s+compounds/)
    expect(wrapper.find('[data-testid="search-on-demand"]').exists()).toBe(true)
    expect(searchButton(wrapper).attributes('disabled')).toBeUndefined()
  })

  it('moves on from a search in flight when the focus moves on', async () => {
    const wrapper = await mountPane()
    await searchButton(wrapper).trigger('click')
    await flushPromises()
    expect(wrapper.vm.loading).toBe(true)

    await focus(PEAK_B)

    expect(wrapper.vm.loading).toBe(false)
    await finishLastSearch(PEAK_A)
    expect(wrapper.vm.results).toHaveLength(0)
  })

  it('can be pressed again after the launch was refused', async () => {
    search.mockImplementationOnce(() => Promise.reject(new Error('refused')))
    const wrapper = await mountPane()

    await searchButton(wrapper).trigger('click')
    await flushPromises()
    expect(wrapper.vm.loading).toBe(false)
    expect(searchButton(wrapper).attributes('disabled')).toBeUndefined()

    await searchButton(wrapper).trigger('click')
    await flushPromises()
    expect(searchedMz()).toEqual([PEAK_A.mz, PEAK_A.mz])
  })

  it('can be pressed again after the search reported an error', async () => {
    const wrapper = await mountPane()
    await searchButton(wrapper).trigger('click')
    await flushPromises()
    const { headers } = await search.mock.results.at(-1).value

    handlers.get('match_compositions_by_mz')({
      status: 'error',
      process_id: headers['process-id']
    })
    await flushPromises()
    expect(wrapper.vm.loading).toBe(false)
    expect(searchButton(wrapper).attributes('disabled')).toBeUndefined()

    await searchButton(wrapper).trigger('click')
    await flushPromises()
    expect(searchedMz()).toEqual([PEAK_A.mz, PEAK_A.mz])
  })

  // An error from a search the pane has moved on from says nothing of the
  // rows on screen now.
  it("keeps a finished search's button state when an old search errs", async () => {
    const wrapper = await mountPane()
    await searchButton(wrapper).trigger('click')
    await flushPromises()
    const first = (await search.mock.results.at(-1).value).headers['process-id']
    await focus(PEAK_B)
    await searchButton(wrapper).trigger('click')
    await flushPromises()
    await finishLastSearch(PEAK_B)

    handlers.get('match_compositions_by_mz')({ status: 'error', process_id: first })
    await flushPromises()

    expect(wrapper.vm.results).toHaveLength(1)
    expect(searchButton(wrapper).attributes('disabled')).toBeDefined()
  })

  it('offers no search button with no peak focused', async () => {
    focusedPeak.value = null
    const wrapper = await mountPane()

    expect(searchButton(wrapper).attributes('disabled')).toBeDefined()
  })
})

describe('PanePeakSearch embedded, following the selected peak', () => {
  it('is off by default', async () => {
    const wrapper = await mountPane()

    expect(followSwitch(wrapper).element.checked).toBe(false)
  })

  it('searches at once when turned on, and then on every focus change', async () => {
    const wrapper = await mountPane()

    await setFollow(wrapper, true)
    expect(searchedMz()).toEqual([PEAK_A.mz])
    expect(searchButton(wrapper).exists()).toBe(false)

    await focus(PEAK_B)
    expect(searchedMz()).toEqual([PEAK_A.mz, PEAK_B.mz])
  })

  it('survives a remount', async () => {
    const first = await mountPane()
    await setFollow(first, true)
    first.unmount()
    search.mockClear()

    const wrapper = await mountPane()

    expect(followSwitch(wrapper).element.checked).toBe(true)
    expect(searchedMz()).toEqual([PEAK_A.mz])
  })

  it('keeps the rows on screen when turned off, and then searches no more', async () => {
    const wrapper = await mountPane()
    await setFollow(wrapper, true)
    await finishLastSearch(PEAK_A)

    await setFollow(wrapper, false)
    expect(wrapper.vm.results).toHaveLength(1)
    expect(searchButton(wrapper).attributes('disabled')).toBeDefined()

    await focus(PEAK_B)
    expect(searchedMz()).toEqual([PEAK_A.mz])
  })
})

describe('PanePeakSearch as the Re-search takeover', () => {
  it('searches on mount and follows the focused peak, with no button', async () => {
    const wrapper = await mountPane({})

    expect(searchButton(wrapper).exists()).toBe(false)
    expect(followSwitch(wrapper).exists()).toBe(false)
    expect(searchedMz()).toEqual([PEAK_A.mz])

    await focus(PEAK_B)
    await focus(PEAK_C)
    expect(searchedMz()).toEqual([PEAK_A.mz, PEAK_B.mz, PEAK_C.mz])
  })

  // A pane kept in this browser to follow is the embedded one's choice; the
  // takeover follows whatever it says.
  it('follows even when the embedded pane was left not following', async () => {
    localStorage.setItem('mascope.peakSearch.embeddedFollow', 'false')
    await mountPane({})

    await focus(PEAK_B)
    expect(searchedMz()).toEqual([PEAK_A.mz, PEAK_B.mz])
  })
})
