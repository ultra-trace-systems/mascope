import { computed, toValue, watchEffect } from 'vue'

import { sharedUnit } from '@/lib/intensityUnits'

/**
 * Whether a chart offers the Sum mode of its intensity scale: only where the
 * backend serves one unit for the sum on every sample drawn. It serves none on
 * an Orbitrap, whose values are counts and not rates, so a chart that draws one
 * shows averages, a batch of Orbitrap and TOF samples included.
 *
 * A scale left on Sum goes back to the average when the samples now drawn rule
 * it out. The switch itself cannot do that: it is mounted only while the
 * chart's settings are open. With no sample to judge by, as between two
 * batches, the scale stays as it is.
 *
 * @param {import('vue').Ref<{ mode: string, max: number|null }>} scale the chart's scale
 * @param {import('vue').MaybeRefOrGetter<object[]>} samples the sample rows drawn
 * @param {string} quantity what the sum is served as: `spectrum_sum` or `intensity_sum`
 * @returns {import('vue').ComputedRef<boolean>}
 */
export function useSumOffered(scale, samples, quantity) {
  const offered = computed(() => sharedUnit(toValue(samples), quantity) !== null)
  watchEffect(() => {
    if (scale.value.mode !== 'sum' || !toValue(samples).length || offered.value) return
    scale.value.mode = 'average'
    // The maximum was set for summed values
    scale.value.max = null
  })
  return offered
}
