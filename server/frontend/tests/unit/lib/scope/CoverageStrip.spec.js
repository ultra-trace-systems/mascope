import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'

import CoverageStrip from '@/lib/scope/CoverageStrip.vue'

// The coverage strip draws one mark per sample at its middle, or one bar per
// counted span, and emits the window a drag across it brushes. The strip is
// 100 px wide here. Over the samples it runs from 10:00 to 11:00 UTC, so a
// pixel is 36 seconds.

const sample = (id, utc, seconds = 60) => ({
  sample_item_id: id,
  datetime_utc: utc,
  t0: 0,
  t1: seconds
})
// The first starts at 10:00, the last ends at 11:00.
const SAMPLES = [
  sample('a', '2026-01-01T10:00:00Z'),
  sample('b', '2026-01-01T10:20:00Z'),
  sample('c', '2026-01-01T10:59:00Z')
]

const mountStrip = (props = {}) => {
  const wrapper = mount(CoverageStrip, {
    props: { samples: SAMPLES, ...props },
    attachTo: document.body
  })
  wrapper.find('svg').element.getBoundingClientRect = () => ({
    left: 0,
    top: 0,
    width: 100,
    height: 20,
    right: 100,
    bottom: 20
  })
  return wrapper
}

const drag = async (wrapper, from, to) => {
  const svg = wrapper.find('svg')
  await svg.trigger('pointerdown', { button: 0, clientX: from, pointerId: 1 })
  await svg.trigger('pointermove', { clientX: to, pointerId: 1 })
  await svg.trigger('pointerup', { clientX: to, pointerId: 1 })
}

describe('the coverage strip', () => {
  it('marks each sample, with the gaps between them', () => {
    const wrapper = mountStrip()
    const marks = wrapper.findAll('[data-testid="coverage-mark"]')
    expect(marks).toHaveLength(3)
    // b's middle, 10:20:30, is 20.5 / 60 of the way along.
    expect(Number(marks[1].attributes('x1'))).toBeCloseTo((20.5 / 60) * 100, 5)
  })

  it('brushes a window across a drag, in either direction', async () => {
    const wrapper = mountStrip()

    await drag(wrapper, 10, 40)
    await drag(wrapper, 40, 10)

    const window = { t0: '2026-01-01T10:06:00Z', t1: '2026-01-01T10:24:00Z' }
    expect(wrapper.emitted('brush')).toEqual([[window], [window]])
  })

  it('brushes nothing for a click', async () => {
    const wrapper = mountStrip()

    await drag(wrapper, 30, 31)

    expect(wrapper.emitted('brush')).toBeUndefined()
  })

  it('brushes nothing for another button, or on a strip with no width', async () => {
    const wrapper = mountStrip()
    const svg = wrapper.find('svg')
    await svg.trigger('pointerdown', { button: 2, clientX: 10 })
    await svg.trigger('pointerup', { clientX: 40 })
    expect(wrapper.emitted('brush')).toBeUndefined()

    svg.element.getBoundingClientRect = () => ({ left: 0, width: 0 })
    await drag(wrapper, 10, 40)
    expect(wrapper.emitted('brush')).toBeUndefined()
  })

  it('draws the window in force, with the samples starting in it marked', () => {
    const wrapper = mountStrip({
      window: { t0: '2026-01-01T10:15:00Z', t1: '2026-01-01T10:30:00Z' }
    })

    const brush = wrapper.find('[data-testid="coverage-brush"]')
    expect(Number(brush.attributes('x'))).toBeCloseTo(25, 5)
    expect(Number(brush.attributes('width'))).toBeCloseTo(25, 5)
    const inside = wrapper
      .findAll('[data-testid="coverage-mark"]')
      .map((mark) => mark.classes('inside'))
    expect(inside).toEqual([false, true, false])
  })

  // Marked by its start, as the list and the ledger narrow, not by where its
  // mark stands: b starts at 10:20:00, its middle is 10:20:30.
  it('marks a sample inside by its start, not its middle', () => {
    const wrapper = mountStrip({
      window: { t0: '2026-01-01T10:15:00Z', t1: '2026-01-01T10:20:10Z' }
    })
    const inside = wrapper
      .findAll('[data-testid="coverage-mark"]')
      .map((mark) => mark.classes('inside'))
    expect(inside).toEqual([false, true, false])
  })

  it('draws no window with none, and nothing without samples', () => {
    expect(mountStrip().find('[data-testid="coverage-brush"]').exists()).toBe(false)
    expect(mountStrip({ samples: [] }).findAll('[data-testid="coverage-mark"]')).toHaveLength(0)
  })

  it("labels its ends on the instrument's clock, and says what it holds", () => {
    const wrapper = mountStrip({ offset: 2 * 3600_000 })
    expect(wrapper.find('.ends').text()).toContain('2026-01-01 12:00:00')
    expect(wrapper.find('.ends').text()).toContain('2026-01-01 13:00:00')
    expect(wrapper.find('svg').attributes('aria-label')).toBe(
      '3 samples from 2026-01-01 12:00:00 to 2026-01-01 13:00:00. Drag across the strip to set a window.'
    )
  })
})

// The finder's strip: the same one over counts per month. January to May 2026
// is 151 days, with no sample in March or April.
describe('the coverage strip over counts', () => {
  const month = (m, count) => ({
    id: `2026-0${m}`,
    start: Date.UTC(2026, m - 1),
    end: Date.UTC(2026, m),
    count
  })
  const BARS = [month(1, 10), month(2, 1), month(5, 1000)]
  const mountBars = (props = {}) => mountStrip({ samples: undefined, bars: BARS, ...props })
  const barRects = (wrapper) => wrapper.findAll('[data-testid="coverage-bar"]')

  it('draws one bar per span over the span, with the gaps between them', () => {
    const bars = barRects(mountBars())

    expect(bars).toHaveLength(3)
    expect(Number(bars[0].attributes('x'))).toBe(0)
    expect(Number(bars[0].attributes('width'))).toBeCloseTo((31 / 151) * 100, 5)
    expect(Number(bars[2].attributes('x'))).toBeCloseTo((120 / 151) * 100, 5)
    expect(Number(bars[2].attributes('width'))).toBeCloseTo((31 / 151) * 100, 5)
  })

  it('stands each bar on the floor, the fullest highest and the emptiest still seen', () => {
    const bars = barRects(mountBars())
    const box = (bar) => [Number(bar.attributes('y')), Number(bar.attributes('height'))]

    expect(box(bars[2])).toEqual([1, 9])
    expect(box(bars[1])).toEqual([8.5, 1.5])
  })

  it('names each bar with its count', () => {
    const bars = barRects(mountBars())
    expect(bars.map((bar) => bar.text())).toEqual([
      '2026-01: 10 samples',
      '2026-02: 1 sample',
      '2026-05: 1000 samples'
    ])
  })

  it('names its ends by the first and the last bar, and says what it holds', () => {
    const wrapper = mountBars()

    expect(wrapper.findAll('.ends span').map((end) => end.text())).toEqual(['2026-01', '2026-05'])
    expect(wrapper.find('svg').attributes('aria-label')).toBe(
      '1011 samples from 2026-01 to 2026-05. ' +
        'Drag across the strip to set a time range, or click a bar.'
    )
  })

  it('marks every bar the window takes a part of', () => {
    const wrapper = mountBars({
      window: { t0: '2026-01-31T00:00:00Z', t1: '2026-05-01T00:00:00Z' }
    })

    expect(barRects(wrapper).map((bar) => bar.classes('inside'))).toEqual([true, true, false])
    expect(wrapper.find('[data-testid="coverage-brush"]').exists()).toBe(true)
  })

  it('brushes a window across a drag', async () => {
    const wrapper = mountBars()

    await drag(wrapper, 0, 100)

    expect(wrapper.emitted('brush')).toEqual([
      [{ t0: '2026-01-01T00:00:00Z', t1: '2026-06-01T00:00:00Z' }]
    ])
  })

  it("brushes a bar's own span for a click on it, and nothing for one between bars", async () => {
    const wrapper = mountBars()

    await drag(wrapper, 30, 30)
    await drag(wrapper, 60, 60)

    expect(wrapper.emitted('brush')).toEqual([
      [{ t0: '2026-02-01T00:00:00Z', t1: '2026-03-01T00:00:00Z' }]
    ])
  })

  it('draws nothing without a count, and says so', () => {
    const wrapper = mountBars({ bars: [] })

    expect(barRects(wrapper)).toHaveLength(0)
    expect(wrapper.find('.ends').text()).toBe('')
    expect(wrapper.find('svg').attributes('aria-label')).toBe(
      'No samples to choose a time range from'
    )
  })
})
