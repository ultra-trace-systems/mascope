import { describe, it, expect } from 'vitest'
import { effectScope, nextTick, ref } from 'vue'

import { useSumOffered } from '@/lib/charts/sumMode'

// The Sum mode is offered where every sample drawn is served a unit for it, and
// a scale left on Sum follows when the samples change.

const tof = { intensity_units: { intensity_sum: 'ions·ns' } }
const orbi = { intensity_units: { intensity_sum: null } }

function setup(drawn, mode = 'sum') {
  const samples = ref(drawn)
  const scale = ref({ mode, max: 5000, log: false })
  const offered = effectScope().run(() => useSumOffered(scale, samples, 'intensity_sum'))
  return { samples, scale, offered }
}

describe('useSumOffered', () => {
  it.each([
    ['TOF samples', [tof, tof], true],
    ['Orbitrap samples', [orbi, orbi], false],
    ['both', [tof, orbi], false],
    ['no samples', [], false]
  ])('offers Sum by the samples drawn: %s', (_, drawn, expected) => {
    expect(setup(drawn).offered.value).toBe(expected)
  })

  it('goes back to the average, and drops the maximum set for the sum', async () => {
    const { samples, scale } = setup([tof])
    samples.value = [orbi]
    await nextTick()
    expect(scale.value).toEqual({ mode: 'average', max: null, log: false })
  })

  it('keeps Sum from one TOF batch to the next, through the empty list between', async () => {
    const { samples, scale } = setup([tof])
    samples.value = []
    await nextTick()
    expect(scale.value.mode).toBe('sum')
    samples.value = [tof, tof]
    await nextTick()
    expect(scale.value).toEqual({ mode: 'sum', max: 5000, log: false })
  })

  it('leaves an average scale and its maximum alone', async () => {
    const { samples, scale } = setup([tof], 'average')
    samples.value = [orbi]
    await nextTick()
    expect(scale.value).toEqual({ mode: 'average', max: 5000, log: false })
  })
})
