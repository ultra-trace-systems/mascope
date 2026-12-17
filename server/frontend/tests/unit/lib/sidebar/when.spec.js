import { describe, it, expect, afterAll } from 'vitest'

import { ago, dateTime } from '@/lib/sidebar/when'

// Times as the app writes them, in the browser's zone (Helsinki here, so a
// day of 23 hours is in reach), and how long ago they were. The zone is set
// as the file loads: the tables below are read in it as they are collected,
// before any hook runs, and the runner's own zone (UTC on CI) must not leak
// into them.
const zone = process.env.TZ
process.env.TZ = 'Europe/Helsinki'
afterAll(() => {
  if (zone === undefined) delete process.env.TZ
  else process.env.TZ = zone
})

// A local time in the test's zone, in milliseconds.
const local = (y, mo, d, h = 0, mi = 0, sec = 0) => new Date(y, mo - 1, d, h, mi, sec).getTime()

describe('a time as the app writes it', () => {
  it('reads YYYY-MM-DD HH:MM in the browser zone, without the seconds', () => {
    expect(dateTime(local(2026, 12, 7, 9, 5) + 48_000)).toBe('2026-12-07 09:05')
    expect(dateTime('2026-12-17T10:47:48Z')).toBe('2026-12-17 12:47')
  })

  it('reads nothing for no time, or one it cannot read', () => {
    expect(dateTime(null)).toBe('')
    expect(dateTime('not a time')).toBe('')
  })
})

describe('how long ago', () => {
  const now = local(2026, 12, 17, 14, 0)

  it.each([
    [local(2026, 12, 17, 13, 59, 30), 'just now'],
    [local(2026, 12, 17, 13, 55), '5 minutes ago'],
    [local(2026, 12, 17, 13, 1), '59 minutes ago'],
    [local(2026, 12, 17, 13, 0), '1 hour ago'],
    [local(2026, 12, 17, 0, 10), '13 hours ago'],
    // By the date, not by 24 hours: late last night was yesterday.
    [local(2026, 12, 16, 23, 50), 'yesterday'],
    [local(2026, 12, 16, 15, 0), 'yesterday'],
    [local(2026, 12, 15, 15, 0), '2 days ago'],
    [local(2026, 12, 11, 0, 0), '6 days ago']
  ])('says %s is %s', (time, said) => {
    expect(ago(time, now)).toBe(said)
  })

  it('says the time itself a week or more ago, and for a time ahead of the clock', () => {
    expect(ago(local(2026, 12, 10, 14, 0), now)).toBe('2026-12-10 14:00')
    expect(ago(local(2026, 12, 17, 14, 5), now)).toBe('2026-12-17 14:05')
  })

  // The last Sunday of March has 23 hours in Helsinki: a time early on the
  // Saturday is still two days before the Monday, not three.
  it('counts the days by their dates across a change of clocks', () => {
    const monday = local(2026, 3, 30, 1, 0)
    expect(ago(local(2026, 3, 28, 0, 30), monday)).toBe('2 days ago')
    expect(ago(local(2026, 3, 29, 23, 0), monday)).toBe('yesterday')
  })

  it('says nothing for no time', () => {
    expect(ago(null, now)).toBe('')
  })
})
