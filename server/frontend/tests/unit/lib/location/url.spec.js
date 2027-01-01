import { describe, it, expect } from 'vitest'
import {
  locationToQuery,
  locationFromQuery,
  locationToUrl,
  hasLocationQuery
} from '@/lib/location/url'
import { LOCATION_VERSION } from '@/lib/location/schema'

describe('location URL codec', () => {
  it('round-trips a full location through the query string', () => {
    const loc = {
      workspace: 'w1',
      dataset: 'd1',
      batch: 'b1',
      samples: ['s1', 's2'],
      peak: 'p1',
      collection: 'c1',
      ions: ['i1', 'i2'],
      visualizedIon: 'i2',
      isotope: 'iso1',
      tab: 'match'
    }

    const query = locationToQuery(loc).toString()
    const back = locationFromQuery(query)

    expect(back).toMatchObject(loc)
    expect(back.v).toBe(LOCATION_VERSION)
  })

  it('uses compact keys and stamps the version', () => {
    const params = locationToQuery({ workspace: 'w1', samples: ['s1', 's2'] })
    expect(params.get('w')).toBe('w1')
    expect(params.get('s')).toBe('s1,s2')
    expect(params.get('v')).toBe(String(LOCATION_VERSION))
  })

  it('produces an empty query for an empty location', () => {
    expect(locationToQuery({}).toString()).toBe('')
    expect(locationToUrl({}, { origin: 'https://x', pathname: '/' })).toBe('https://x/')
  })

  it('builds a full shareable URL', () => {
    const url = locationToUrl(
      { batch: 'b1', tab: 'batch' },
      { origin: 'https://mascope.example', pathname: '/' }
    )
    expect(url).toMatch(/^https:\/\/mascope\.example\/\?/)
    expect(url).toContain('b=b1')
    expect(url).toContain('tab=batch')
  })

  it('detects whether a query carries a location', () => {
    expect(hasLocationQuery('w=w1')).toBe(true)
    expect(hasLocationQuery('?b=b1&v=1')).toBe(true)
    expect(hasLocationQuery('v=1')).toBe(false) // version alone is not a location
    expect(hasLocationQuery('')).toBe(false)
    expect(hasLocationQuery('foo=bar')).toBe(false)
  })

  it("round-trips the sidebar's destination", () => {
    const query = locationToQuery({ workspace: 'w1', destination: 'raw-files' })
    expect(query.get('to')).toBe('raw-files')
    expect(locationFromQuery(query.toString())).toMatchObject({
      workspace: 'w1',
      destination: 'raw-files',
      tab: null
    })
    expect(locationFromQuery('w=w1&to=recent').destination).toBe('recent')
  })

  it('is a location with a destination alone', () => {
    expect(hasLocationQuery('to=raw-files')).toBe(true)
    expect(locationToQuery({ destination: 'raw-files' }).toString()).toBe('to=raw-files&v=3')
  })

  it("round-trips the finder's filter", () => {
    const filter = { v: 1, instrument: ['orbi a'], chemistry: ['m1,m2', null] }
    const query = locationToQuery({ destination: 'find-samples', filter })

    expect(JSON.parse(query.get('f'))).toEqual(filter)
    expect(locationFromQuery(query.toString())).toMatchObject({
      destination: 'find-samples',
      filter
    })
  })

  it('carries no filter with none set, and reads none from a broken one', () => {
    expect(locationToQuery({ destination: 'find-samples' }).toString()).toBe('to=find-samples&v=3')
    expect(locationFromQuery('to=find-samples&f=%7Bx').filter).toBeNull()
    expect(locationFromQuery('to=find-samples&f=%7Bx').destination).toBe('find-samples')
  })

  it('drops a destination it does not know', () => {
    expect(locationFromQuery('w=w1&to=elsewhere').destination).toBeNull()
  })

  // Raw files was a chart tab before it was a destination: a link written
  // then opens on Raw files still, and carries no tab.
  it('opens a link to the old Raw files tab on the Raw files destination', () => {
    const loc = locationFromQuery('w=w1&tab=raw+files&v=1')
    expect(loc.destination).toBe('raw-files')
    expect(loc.tab).toBeNull()
  })

  it("round-trips the open batch peak's card", () => {
    const query = locationToQuery({ workspace: 'w1', batch: 'b1', batchPeak: 'bp1' })
    expect(query.get('bp')).toBe('bp1')
    expect(locationFromQuery(query.toString())).toMatchObject({ batch: 'b1', batchPeak: 'bp1' })
    expect(hasLocationQuery('bp=bp1')).toBe(true)
  })

  it('reads a location without a card as no card open', () => {
    expect(locationFromQuery('w=w1&b=b1&v=1').batchPeak).toBeNull()
    expect(locationFromQuery('w=w1&b=b1&bp=&v=1').batchPeak).toBeNull()
    expect(locationToQuery({ workspace: 'w1', batch: 'b1' }).has('bp')).toBe(false)
  })

  it('drops malformed / unknown query params via normalization', () => {
    const loc = locationFromQuery('w=w1&s=,,s2,&tab=bogus')
    expect(loc.workspace).toBe('w1')
    expect(loc.samples).toEqual(['s2']) // empty segments filtered
    expect(loc.tab).toBe(null) // invalid tab rejected
  })

  // The window inside the batch (MAS-1025): its two instants in one key, as
  // ISO 8601 writes an interval.
  describe('the window', () => {
    const window = { t0: '2026-01-01T10:00:00Z', t1: '2026-01-01T10:30:00Z' }

    it('round-trips through the query', () => {
      const query = locationToQuery({ workspace: 'w1', dataset: 'd1', batch: 'b1', window })
      expect(query.get('win')).toBe('2026-01-01T10:00:00Z/2026-01-01T10:30:00Z')
      expect(locationFromQuery(query.toString()).window).toEqual(window)
      expect(hasLocationQuery('win=2026-01-01T10:00:00Z/2026-01-01T10:30:00Z')).toBe(true)
    })

    it('is left out with none, and read as none from a link of version 1', () => {
      expect(locationToQuery({ batch: 'b1' }).has('win')).toBe(false)
      expect(locationFromQuery('w=w1&d=d1&b=b1&v=1').window).toBeNull()
    })

    it('is none for a key that is no interval', () => {
      for (const value of [
        '2026-01-01T10:00:00Z',
        'a/b',
        '2026-01-01T10:00:00Z/2026-01-01T10:30:00Z/2026-01-01T11:00:00Z',
        ''
      ]) {
        expect(locationFromQuery(`b=b1&win=${encodeURIComponent(value)}`).window).toBeNull()
      }
    })
  })
})
