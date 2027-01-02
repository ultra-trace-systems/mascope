import { ref, watch } from 'vue'
import { defineStore } from 'pinia'

/**
 * What the sum spectrum zooms to when a peak is focused (MAS-2019): the peak
 * itself, or the whole isotope pattern predicted for its formula
 * (lib/charts/ChartSampleSpectrum).
 *
 * The peak by default. The choice holds from peak to peak and is kept in this
 * browser. On a peak with no pattern the chart shows the peak, and the choice
 * stays as it is for the next one. A stored value this store does not know
 * reads as the peak.
 */

export const SPECTRUM_VIEW_KEY = 'mascope-spectrum-view'
export const VIEW_PEAK = 'peak'
export const VIEW_PATTERN = 'pattern'

const readView = () => {
  try {
    return localStorage.getItem(SPECTRUM_VIEW_KEY) === VIEW_PATTERN ? VIEW_PATTERN : VIEW_PEAK
  } catch {
    return VIEW_PEAK
  }
}

export const useSpectrumView = defineStore('app.ui.spectrumView', () => {
  const view = ref(readView())

  watch(view, (value) => {
    try {
      localStorage.setItem(SPECTRUM_VIEW_KEY, value)
    } catch {
      // Storage refused (quota, private mode): the choice holds for the session.
    }
  })

  return { view }
})
