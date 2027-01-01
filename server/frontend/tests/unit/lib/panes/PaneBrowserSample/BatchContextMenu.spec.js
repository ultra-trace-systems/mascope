import { describe, it, expect, vi } from 'vitest'
import { shallowMount } from '@vue/test-utils'
import { nextTick, reactive } from 'vue'

// The batch menu carries the dialogs its entries open, each on the batch the
// menu was opened on.

const mocks = vi.hoisted(() => ({ menu: null }))
vi.mock('@/lib/dialogs', () => {
  const dialog = (name) => ({ name, props: ['visible', 'batch'], template: '<div />' })
  return {
    DialogBatchOp: dialog('DialogBatchOp'),
    DialogBatchRefresh: dialog('DialogBatchRefresh'),
    DialogCalibration: dialog('DialogCalibration')
  }
})
vi.mock('@/lib/panes/PaneBrowserSample/stores', () => ({
  useBatchContextMenu: () => mocks.menu
}))

import BatchContextMenu from '@/lib/panes/PaneBrowserSample/BatchContextMenu.vue'

describe('the batch menu', () => {
  it('opens the refresh on its batch, and closes it', async () => {
    const batch = { sample_batch_id: 'b1' }
    mocks.menu = reactive({
      entries: [],
      row: batch,
      clear: vi.fn(),
      dialog: { op: null, calibration: false, refresh: false }
    })
    const wrapper = shallowMount(BatchContextMenu)
    const refresh = wrapper.findComponent({ name: 'DialogBatchRefresh' })
    expect(refresh.props()).toMatchObject({ visible: false, batch })

    mocks.menu.dialog.refresh = true
    await nextTick()
    expect(refresh.props('visible')).toBe(true)

    refresh.vm.$emit('update:visible', false)
    expect(mocks.menu.dialog.refresh).toBe(false)
  })
})
