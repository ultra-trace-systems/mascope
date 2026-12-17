import { describe, it, expect, beforeEach } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import { useBatchStatus } from '@/lib/panes/PaneBrowserSample/stores/batchStatus'

// A batch's status icon, in the samples header and down the sidebar's
// outline. The accent is Mascope's and the one primary action's, never a
// state: a batch up to date is muted, and the states that ask for something
// keep their colours.
describe("a batch's status", () => {
  beforeEach(() => setActivePinia(createPinia()))

  it('draws a batch up to date muted, never in the accent', () => {
    const { config } = useBatchStatus()

    expect(config.ready.severity).toBe('secondary')
    for (const status of Object.values(config)) expect(status.severity).not.toBe('primary')
    expect(config.recalibrate.severity).toBe('warn')
  })
})
