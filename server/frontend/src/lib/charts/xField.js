import { ref, watch } from 'vue'

/**
 * The picked entry of a batch chart's X-axis menu, starting on Datetime.
 *
 * `xFields` recomputes on every reload of the sample list. The pick is kept
 * across it by re-pointing it at the recomputed entry of the same field and kind
 * (its type or label may have changed), and falls back to Datetime only when
 * that field is gone.
 *
 * @param {import('vue').Ref<{ field: string, kind: string }[]>} xFields the menu's entries
 * @returns {import('vue').Ref} the picked entry, writable by the menu
 */
export const useXFieldPick = (xFields) => {
  const xField = ref()
  watch(
    xFields,
    (fields) => {
      const current = xField.value
      const kept =
        current &&
        fields.find(({ field, kind }) => field === current.field && kind === current.kind)
      xField.value = kept ?? fields.find(({ field }) => field === 'datetime')
    },
    { immediate: true }
  )
  return xField
}
