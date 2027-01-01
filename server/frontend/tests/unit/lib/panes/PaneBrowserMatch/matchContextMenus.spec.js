import { describe, it, expect, afterEach, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick, reactive } from 'vue'
import PrimeVue from 'primevue/config'

// The collection and ion tables' row menus open with the menu key too, so they
// give the focus back to the row as they close: the arrow keys go on from it.

const menus = vi.hoisted(() => ({ collection: null, ion: null }))
vi.mock('@/stores', () => ({ useApp: () => ({}) }))
vi.mock('primevue/useconfirm', () => ({ useConfirm: () => ({}) }))
vi.mock('@/lib/dialogs', () => ({
  DialogBatchOp: true,
  DialogTargetCollectionOp: true,
  DialogTargetCompoundUpdate: true
}))
vi.mock('@/lib/panes/PaneBrowserMatch/stores', () => ({
  useCollectionContextMenu: () => menus.collection,
  useIonContextMenu: () => menus.ion
}))

import MatchCollectionContextMenu from '@/lib/panes/PaneBrowserMatch/MatchCollectionContextMenu.vue'
import MatchIonContextMenu from '@/lib/panes/PaneBrowserMatch/MatchIonContextMenu.vue'

let wrapper
let row
afterEach(() => {
  wrapper.unmount()
  row.remove()
})

describe.each([
  ['collection', MatchCollectionContextMenu],
  ['ion', MatchIonContextMenu]
])('the %s menu', (name, component) => {
  it('gives the focus back to the row it was opened on', async () => {
    row = document.createElement('tr')
    row.tabIndex = -1
    document.body.append(row)
    menus[name] = reactive({
      ref: null,
      dialog: {},
      selection: null,
      entries: [{ label: 'Edit' }],
      clear: vi.fn()
    })
    wrapper = mount(component, {
      attachTo: document.body,
      global: {
        plugins: [PrimeVue],
        directives: { tooltip: {}, ripple: {} },
        stubs: { transition: false }
      }
    })

    row.focus()
    menus[name].ref.show(new MouseEvent('contextmenu'))
    await nextTick()
    document.querySelector('.p-contextmenu-root-list').focus()
    expect(document.activeElement).not.toBe(row)
    menus[name].ref.hide()
    expect(document.activeElement).toBe(row)
  })
})
