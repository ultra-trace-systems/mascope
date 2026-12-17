import { describe, it, expect, beforeEach } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import { useDestination } from '@/stores/ui/destination'

// What the main area shows: a destination of the sidebar, or the batch (null).
describe('the destination', () => {
  beforeEach(() => setActivePinia(createPinia()))

  it('opens on the batch', () => {
    expect(useDestination().active).toBeNull()
  })

  it('goes to Raw files or Recent, and home to the batch', () => {
    const destination = useDestination()

    destination.go('raw-files')
    expect(destination.active).toBe('raw-files')
    destination.go('recent')
    expect(destination.active).toBe('recent')
    destination.home()
    expect(destination.active).toBeNull()
  })

  it('takes anything else for the batch', () => {
    const destination = useDestination()
    destination.go('raw-files')

    destination.go('find')

    expect(destination.active).toBeNull()
  })
})
