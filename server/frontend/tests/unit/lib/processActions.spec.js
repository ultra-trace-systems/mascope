import { describe, it, expect } from 'vitest'

import { PROCESS_ACTIONS, menuBlockedBy, processEntry } from '@/lib/processActions'

// One table names the Process actions, so the dataset's, the batch's and the
// sample's menus agree (the menus' specs read their entries off it).

describe('the Process actions', () => {
  it('are called what the user docs call them', () => {
    expect(Object.values(PROCESS_ACTIONS).map(({ label }) => label)).toEqual([
      'Recalibrate m/z',
      'Refresh matches',
      'Rematch from scratch',
      'Re-detect peaks'
    ])
  })

  it('each say what they do in one line of their own', () => {
    const lines = Object.values(PROCESS_ACTIONS).map(({ description }) => description)
    expect(new Set(lines).size).toBe(4)
    for (const line of lines) expect(line).toMatch(/^[A-Z].{20,60}[^.]$/)
  })

  it('become a menu entry with the command it is given', () => {
    const command = () => {}
    expect(processEntry('refresh', { command, disabled: true })).toEqual({
      ...PROCESS_ACTIONS.refresh,
      command,
      disabled: true
    })
  })
})

describe('why a batch menu does not open', () => {
  it('is said while the batch is processed, and only then', () => {
    expect(menuBlockedBy({ status: 'processing' })).toMatch(/being processed/)
    expect(menuBlockedBy({ status: 'ready' })).toBeNull()
    expect(menuBlockedBy(null)).toBeNull()
  })
})
