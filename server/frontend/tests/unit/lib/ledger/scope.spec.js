import { describe, it, expect } from 'vitest'

import { SCOPE_LABELS, scopeOf } from '@/lib/ledger/scope.js'

// The ledger's scope is the tab store's `active` (MAS-713): the Sample tab's
// value is This sample, and everything else the Whole batch a batch opens on.
describe('scopeOf', () => {
  it('reads sample as This sample, and every other value as Whole batch', () => {
    expect(scopeOf('sample')).toBe('sample')
    for (const active of ['batch', 'match', null, undefined, '']) {
      expect(scopeOf(active)).toBe('batch')
    }
  })

  it('names the two scopes as the switch labels them', () => {
    expect(SCOPE_LABELS).toEqual({ sample: 'This sample', batch: 'Whole batch' })
  })
})
