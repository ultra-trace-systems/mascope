import { ref } from 'vue'
import { defineStore } from 'pinia'

/**
 * The sizes of the dashboard's splitters, as each was last left, in percent.
 *
 * With peak assignment off the open batch is the sample table over the
 * target browser (`top`, `bottom`) beside the chart tabs (`left`, `right`).
 * With it on, the chemistry-first main area (MAS-713) is the ledger beside
 * the detail column (`ledger`, `detail`), right of the sample strip, whose
 * folded or expanded state is stores/ui/sampleStrip.js's.
 */
export const useSplit = defineStore('app.ui.split', () => {
  const defaultHSplit = [40, 60]
  const defaultVSplit = [50, 50]
  const defaultMainSplit = [42, 58]

  const hsplit = JSON.parse(localStorage.getItem('mascope-dashboard-split')) ?? defaultHSplit
  const left = ref(hsplit[0])
  const right = ref(hsplit[1])

  const vsplit = JSON.parse(localStorage.getItem('mascope-browser-split')) ?? defaultVSplit
  const top = ref(vsplit[0])
  const bottom = ref(vsplit[1])

  const mainSplit = JSON.parse(localStorage.getItem('mascope-main-split')) ?? defaultMainSplit
  const ledger = ref(mainSplit[0])
  const detail = ref(mainSplit[1])

  return {
    left,
    right,
    top,
    bottom,
    ledger,
    detail
  }
})
