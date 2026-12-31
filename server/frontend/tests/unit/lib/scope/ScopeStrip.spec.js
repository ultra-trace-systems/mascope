import { describe, it, expect, beforeEach, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { reactive } from 'vue'

// The scope strip on the batch view: the batch's instruments and modes, Batch
// and Window, the range presets drawn disabled until Explore ships, and the
// coverage strip whose brush sets the window.

const h = vi.hoisted(() => ({ app: null }))
vi.mock('@/stores', () => ({ useApp: () => h.app }))
// The scope store's module is read for its presets; the stores it reads are
// not needed here.
vi.mock('@/stores/data/modules/batch', () => ({ useBatch: () => ({}) }))
vi.mock('@/stores/data/modules/sample', () => ({ useSample: () => ({}) }))

import ScopeStrip from '@/lib/scope/ScopeStrip.vue'
import CoverageStrip from '@/lib/scope/CoverageStrip.vue'

const WINDOW = { t0: '2026-01-01T10:10:00Z', t1: '2026-01-01T10:40:00Z' }
const sample = (id, utc, extra = {}) => ({
  sample_item_id: id,
  sample_batch_id: 'b1',
  datetime_utc: utc,
  datetime: new Date(Date.parse(utc) + 2 * 3600_000).toISOString().slice(0, 19),
  t0: 0,
  t1: 60,
  instrument: 'Instrument X',
  ionization_mode_id: 'm1',
  ...extra
})
const SAMPLES = [
  sample('a', '2026-01-01T10:00:00Z'),
  sample('b', '2026-01-01T10:20:00Z', { ionization_mode_id: 'm2' }),
  sample('c', '2026-01-01T10:50:00Z'),
  // Another batch's sample, still in the list while this one loads.
  sample('z', '2026-01-01T09:00:00Z', { sample_batch_id: 'b0', instrument: 'Other' })
]

beforeEach(() => {
  h.app = reactive({
    data: {
      batch: { focusedId: 'b1' },
      sample: { list: SAMPLES, inScope: SAMPLES },
      ionization: {
        mode: {
          list: [
            { ionization_mode_id: 'm1', ionization_mode_name: 'Bromide' },
            { ionization_mode_id: 'm2', ionization_mode_name: 'Iodide' }
          ]
        }
      },
      batchPeakWindow: { error: null }
    },
    ui: {
      scope: {
        active: null,
        setWindow: vi.fn(),
        clear: vi.fn(),
        toExplore: vi.fn()
      },
      help: { docUrl: (path = '') => `/docs/${path}` }
    }
  })
})

const mountStrip = () => mount(ScopeStrip, { global: { directives: { tooltip: {}, help: {} } } })
const text = (wrapper, id) => wrapper.find(`[data-testid="${id}"]`).text()

describe('the scope strip', () => {
  it("names the open batch's instruments and modes", () => {
    const wrapper = mountStrip()
    expect(wrapper.findAll('[data-testid="scope-instrument"]').map((c) => c.text())).toEqual([
      'Instrument X'
    ])
    expect(wrapper.findAll('[data-testid="scope-mode"]').map((c) => c.text())).toEqual([
      'Bromide',
      'Iodide'
    ])
  })

  it('reads Batch with no window, and counts its samples', () => {
    const wrapper = mountStrip()
    expect(wrapper.find('[data-testid="scope-batch"]').attributes('aria-pressed')).toBe('true')
    expect(wrapper.find('[data-testid="scope-window"]').attributes('aria-disabled')).toBe('true')
    expect(text(wrapper, 'scope-count')).toBe('3 samples')
    expect(wrapper.find('[data-testid="scope-clear"]').exists()).toBe(false)
  })

  it('reads Window with one, and counts the samples in it out of the batch', () => {
    h.app.ui.scope.active = WINDOW
    h.app.data.sample.inScope = [SAMPLES[1]]
    const wrapper = mountStrip()

    expect(wrapper.find('[data-testid="scope-window"]').attributes('aria-pressed')).toBe('true')
    expect(wrapper.find('[data-testid="scope-batch"]').attributes('aria-pressed')).toBe('false')
    expect(text(wrapper, 'scope-count')).toBe('1 of 3 samples')
  })

  it("draws the batch's own samples on the coverage strip, with the window", () => {
    h.app.ui.scope.active = WINDOW
    const strip = mountStrip().findComponent(CoverageStrip)
    expect(strip.props('samples').map((s) => s.sample_item_id)).toEqual(['a', 'b', 'c'])
    expect(strip.props('window')).toEqual(WINDOW)
    expect(strip.props('offset')).toBe(2 * 3600_000)
  })

  it('sets the window the coverage strip brushes', () => {
    const wrapper = mountStrip()
    wrapper.findComponent(CoverageStrip).vm.$emit('brush', WINDOW)
    expect(h.app.ui.scope.setWindow).toHaveBeenCalledWith(WINDOW)
  })

  it('returns to the whole batch from Clear or Batch', async () => {
    h.app.ui.scope.active = WINDOW
    const wrapper = mountStrip()

    await wrapper.find('[data-testid="scope-clear"]').trigger('click')
    await wrapper.find('[data-testid="scope-batch"]').trigger('click')

    expect(h.app.ui.scope.clear).toHaveBeenCalledTimes(2)
  })

  // Until Explore ships, a preset is drawn disabled and hands nothing over.
  it('draws the range presets disabled, and a click on one does nothing', async () => {
    const wrapper = mountStrip()
    const presets = wrapper.findAll('[data-testid^="scope-preset-"]')
    expect(presets.map((p) => p.text())).toEqual([
      '30 min',
      '24 h',
      '7 d',
      '30 d',
      '6 mo',
      'Custom',
      'Now'
    ])
    for (const preset of presets) expect(preset.attributes('aria-disabled')).toBe('true')

    await presets[1].trigger('click')

    expect(h.app.ui.scope.toExplore).not.toHaveBeenCalled()
  })

  it("names the instrument's zone", () => {
    expect(mountStrip().find('.zone').text()).toBe('UTC+02:00')
  })

  it('warns when the batch ledger could not be narrowed to the window', () => {
    h.app.ui.scope.active = WINDOW
    h.app.data.batchPeakWindow.error = new Error('down')
    expect(mountStrip().find('[data-testid="scope-ledger-error"]').exists()).toBe(true)

    h.app.ui.scope.active = null
    expect(mountStrip().find('[data-testid="scope-ledger-error"]').exists()).toBe(false)
  })
})
