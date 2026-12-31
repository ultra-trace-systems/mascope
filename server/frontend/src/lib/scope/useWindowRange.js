import { computed, watch } from 'vue'

import { useApp } from '@/stores'

import { windowAxisRange } from './window'

/**
 * The x range a batch time chart takes from the scope's window: the window's
 * ends on the chart's own axis (`windowAxisRange`), or null with no window or
 * on an axis that is no time. The chart draws it in place of an autorange, so
 * a reload of its data keeps it; `onChange` runs as the range changes, before
 * the chart's layout is read again, so the chart can drop a zoom of its own
 * and let the new window in.
 *
 * @param {() => string | undefined} xField - the field the chart's x axis plots
 * @param {{ onChange?: () => void }} [options]
 * @returns {import('vue').ComputedRef<string[] | null>}
 */
export const useWindowRange = (xField, { onChange } = {}) => {
  const app = useApp()
  const range = computed(() => windowAxisRange(app.ui.scope.active, app.data.sample.list, xField()))
  watch(
    () => JSON.stringify(range.value),
    () => onChange?.(),
    { flush: 'sync' }
  )
  return range
}
