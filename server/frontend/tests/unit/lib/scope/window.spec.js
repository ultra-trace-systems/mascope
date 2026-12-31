import { describe, it, expect } from 'vitest'

import {
  acquisitionOffset,
  batchOffset,
  coverage,
  durationLabel,
  inWindow,
  makeWindow,
  normalizeWindow,
  sampleEnd,
  sampleMid,
  sampleStart,
  samplesInWindow,
  wallTime,
  windowAxisRange,
  windowsEqual,
  zoneLabel
} from '@/lib/scope/window'

// A sample of a file that started at `utc`, with the instrument's clock two
// hours ahead, reading seconds t0 to t1 of it.
const sample = (id, utc, { t0 = 0, t1 = 60, length = 60, offsetHours = 2 } = {}) => {
  const local = new Date(Date.parse(utc) + offsetHours * 3600_000).toISOString().slice(0, 19)
  return {
    sample_item_id: id,
    datetime_utc: utc,
    datetime: local,
    t0,
    t1,
    length
  }
}

const ms = (iso) => Date.parse(iso)

describe('a sample in time', () => {
  it("starts at its file's start plus its own t0 (decision 17)", () => {
    const s = sample('s1', '2026-01-01T10:00:00Z', { t0: 30, t1: 90 })
    expect(sampleStart(s)).toBe(ms('2026-01-01T10:00:30Z'))
    expect(sampleEnd(s)).toBe(ms('2026-01-01T10:01:30Z'))
    expect(sampleMid(s)).toBe(ms('2026-01-01T10:01:00Z'))
  })

  it('ends at the file length when it has no t1, and never before it starts', () => {
    expect(sampleEnd({ ...sample('s', '2026-01-01T10:00:00Z'), t1: null, length: 120 })).toBe(
      ms('2026-01-01T10:02:00Z')
    )
    expect(sampleEnd({ ...sample('s', '2026-01-01T10:00:00Z'), t1: null, length: null })).toBe(
      ms('2026-01-01T10:00:00Z')
    )
    expect(sampleEnd(sample('s', '2026-01-01T10:00:00Z', { t0: 50, t1: 10 }))).toBe(
      ms('2026-01-01T10:00:50Z')
    )
  })

  it('reads the naive datetime as UTC where the record has no instant', () => {
    expect(sampleStart({ datetime: '2026-01-01T10:00:00', t0: 0 })).toBe(ms('2026-01-01T10:00:00Z'))
    expect(sampleStart({})).toBeNull()
    expect(sampleMid({})).toBeNull()
  })

  it("knows the acquisition clock's offset from UTC", () => {
    expect(acquisitionOffset(sample('s', '2026-01-01T10:00:00Z'))).toBe(2 * 3600_000)
    expect(acquisitionOffset({ datetime: '2026-01-01T10:00:00' })).toBe(0)
    expect(batchOffset([{ datetime: 'x' }, sample('s', '2026-01-01T10:00:00Z')])).toBe(2 * 3600_000)
    expect(batchOffset([])).toBe(0)
  })
})

describe('a window', () => {
  it('is two instants in order, to whole seconds and widened to hold both', () => {
    expect(makeWindow(ms('2026-01-01T10:30:00.700Z'), ms('2026-01-01T10:00:00.400Z'))).toEqual({
      t0: '2026-01-01T10:00:00Z',
      t1: '2026-01-01T10:30:01Z'
    })
  })

  it('is none for the same second, or for what is no instant', () => {
    expect(makeWindow(ms('2026-01-01T10:00:00Z'), ms('2026-01-01T10:00:00Z'))).toBeNull()
    expect(makeWindow('nonsense', ms('2026-01-01T10:00:00Z'))).toBeNull()
  })

  it('normalizes what a link or storage holds, and refuses what is not one', () => {
    expect(normalizeWindow({ t0: '2026-01-01T10:00:00.000Z', t1: '2026-01-01T11:00:00Z' })).toEqual(
      { t0: '2026-01-01T10:00:00Z', t1: '2026-01-01T11:00:00Z' }
    )
    expect(normalizeWindow({ t0: '2026-01-01T11:00:00Z', t1: '2026-01-01T10:00:00Z' })).toBeNull()
    expect(normalizeWindow({ t0: 'x', t1: '2026-01-01T10:00:00Z' })).toBeNull()
    expect(normalizeWindow(null)).toBeNull()
    expect(normalizeWindow('2026')).toBeNull()
  })

  it('compares by span', () => {
    const a = { t0: '2026-01-01T10:00:00Z', t1: '2026-01-01T11:00:00Z' }
    expect(windowsEqual(a, { t0: '2026-01-01T10:00:00.000Z', t1: a.t1 })).toBe(true)
    expect(windowsEqual(a, null)).toBe(false)
    expect(windowsEqual(null, null)).toBe(true)
  })
})

describe('the samples inside a window', () => {
  const samples = [
    sample('a', '2026-01-01T10:00:00Z'),
    sample('b', '2026-01-01T10:20:00Z'),
    sample('c', '2026-01-01T10:40:00Z', { t0: 600, t1: 660 })
  ]
  const window = { t0: '2026-01-01T10:10:00Z', t1: '2026-01-01T10:45:00Z' }

  it('are those that start inside it, both ends included', () => {
    expect(samplesInWindow(samples, window).map((s) => s.sample_item_id)).toEqual(['b'])
    expect(inWindow(samples[1], { t0: '2026-01-01T10:20:00Z', t1: '2026-01-01T10:21:00Z' })).toBe(
      true
    )
    expect(inWindow(samples[1], { t0: '2026-01-01T10:19:00Z', t1: '2026-01-01T10:20:00Z' })).toBe(
      true
    )
  })

  it("place a split file's part by its own start, not the file's", () => {
    // c's file starts at 10:40, inside the window; the part starts at 10:50.
    expect(inWindow(samples[2], window)).toBe(false)
    expect(inWindow(samples[2], { t0: '2026-01-01T10:45:00Z', t1: '2026-01-01T11:00:00Z' })).toBe(
      true
    )
  })

  it('are all of them with no window', () => {
    expect(samplesInWindow(samples, null)).toBe(samples)
    expect(inWindow(samples[0], null)).toBe(true)
    expect(samplesInWindow(null, window)).toEqual([])
  })
})

describe('the coverage strip', () => {
  it('spans the batch and marks each sample at its middle, in time order', () => {
    const drawn = coverage([
      sample('late', '2026-01-01T11:00:00Z'),
      sample('early', '2026-01-01T10:00:00Z'),
      { sample_item_id: 'no-time' }
    ])
    expect(drawn.start).toBe(ms('2026-01-01T10:00:00Z'))
    expect(drawn.end).toBe(ms('2026-01-01T11:01:00Z'))
    expect(drawn.marks.map((m) => [m.id, m.at])).toEqual([
      ['early', ms('2026-01-01T10:00:30Z')],
      ['late', ms('2026-01-01T11:00:30Z')]
    ])
  })

  it('gives a batch of one instant a width, and draws nothing for none', () => {
    const drawn = coverage([sample('a', '2026-01-01T10:00:00Z', { t1: 0, length: 0 })])
    expect(drawn.end - drawn.start).toBe(60_000)
    expect(coverage([])).toBeNull()
  })
})

describe('labels', () => {
  it("write an instant on the instrument's clock", () => {
    expect(wallTime(ms('2026-01-01T23:30:05Z'), 2 * 3600_000)).toBe('2026-01-02 01:30:05')
  })

  it('name the zone', () => {
    expect(zoneLabel(0)).toBe('UTC')
    expect(zoneLabel(2 * 3600_000)).toBe('UTC+02:00')
    expect(zoneLabel(-(5 * 3600_000 + 30 * 60_000))).toBe('UTC-05:30')
  })

  it('say a duration briefly', () => {
    expect(durationLabel(45_000)).toBe('45 s')
    expect(durationLabel(12 * 60_000)).toBe('12 min')
    expect(durationLabel(3 * 3600_000)).toBe('3 h')
    expect(durationLabel(3 * 3600_000 + 5 * 60_000)).toBe('3 h 5 min')
    expect(durationLabel(2 * 86400_000)).toBe('2 d')
    expect(durationLabel(2 * 86400_000 + 4 * 3600_000)).toBe('2 d 4 h')
  })
})

describe("the window on a batch chart's x axis", () => {
  const samples = [sample('a', '2026-01-01T10:00:00Z')]
  const window = { t0: '2026-01-01T10:10:00Z', t1: '2026-01-01T10:40:00Z' }

  it("is the window's ends on the acquisition clock on the Datetime axis", () => {
    expect(windowAxisRange(window, samples, 'datetime')).toEqual([
      '2026-01-01 12:10:00',
      '2026-01-01 12:40:00'
    ])
  })

  it("is the same clock on the chart's dummy day on Time of day, within one day", () => {
    expect(windowAxisRange(window, samples, 'time_of_day')).toEqual([
      '1970-01-01 12:10:00',
      '1970-01-01 12:40:00'
    ])
    const overnight = { t0: '2026-01-01T21:30:00Z', t1: '2026-01-01T22:30:00Z' }
    expect(windowAxisRange(overnight, samples, 'time_of_day')).toBeNull()
  })

  it('is none on an axis that is no time, and with no window', () => {
    expect(windowAxisRange(window, samples, 'tic')).toBeNull()
    expect(windowAxisRange(null, samples, 'datetime')).toBeNull()
  })
})
