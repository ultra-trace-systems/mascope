import { describe, it, expect, afterEach, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import PrimeVue from 'primevue/config'

import BaseContextMenu from '@/lib/base/BaseContextMenu.vue'

// PrimeVue's own menu, so what the entries say lands where a person and a
// screen reader meet it. The disabled reason's click is pinned by
// PaneBrowserSample/SampleContextMenu.spec.js.

let wrapper
let opener
const item = (label) => document.querySelector(`[role="menuitem"][aria-label="${label}"]`)
const described = (label) =>
  document.getElementById(item(label).getAttribute('aria-describedby'))?.textContent ?? null
const labelOf = (label) => item(label).querySelector('.p-contextmenu-item-label')
const settle = async () => {
  await nextTick()
  await nextTick()
}

async function open(model, attrs = {}) {
  opener = document.createElement('button')
  document.body.append(opener)
  opener.focus()
  wrapper = mount(BaseContextMenu, {
    props: { model },
    attrs,
    attachTo: document.body,
    global: {
      plugins: [PrimeVue],
      directives: { tooltip: {}, ripple: {} },
      stubs: { transition: false }
    }
  })
  wrapper.vm.show(new MouseEvent('contextmenu'))
  await settle()
  // PrimeVue focuses the list once its transition has ended.
  document.querySelector('.p-contextmenu-root-list').focus()
}
afterEach(() => {
  wrapper.unmount()
  opener.remove()
})

describe('BaseContextMenu', () => {
  it('draws a description under its label, in a submenu too', async () => {
    await open([
      { label: 'Copy', icon: 'pi pi-copy' },
      {
        label: 'Process',
        items: [{ label: 'Refresh', description: 'Keeps the rest' }, { label: 'Rate' }]
      }
    ])
    item('Process').querySelector('.p-contextmenu-item-content').click()
    await settle()

    expect(labelOf('Refresh').dataset.description).toBe('Keeps the rest')
    expect(described('Refresh')).toBe('Keeps the rest')
    for (const label of ['Copy', 'Rate']) {
      expect(labelOf(label).dataset.description).toBeUndefined()
      expect(item(label).getAttribute('aria-describedby')).toBeNull()
    }
  })

  it('tells a reader both what an entry does and why it is off', async () => {
    await open([
      { label: 'Refit', description: 'Fits again', disabled: true, disabledReason: 'Not yours' },
      { label: 'Export', disabled: false, disabledReason: 'Stale' }
    ])
    expect(described('Refit')).toBe('Fits again. Not yours')
    expect(item('Export').getAttribute('aria-describedby')).toBeNull()
  })

  it('gives the focus back to what had it, before the entry it ran opens anything', async () => {
    await open([{ label: 'Copy', command: () => {} }])
    expect(document.activeElement).not.toBe(opener)
    item('Copy').querySelector('a').click()
    expect(document.activeElement).toBe(opener)
  })

  // A right-click on another node while the menu is open opens it again.
  it('gives the focus back to what had it first when it is opened again', async () => {
    await open([{ label: 'Copy' }])
    wrapper.vm.show(new MouseEvent('contextmenu'))
    wrapper.vm.hide()
    expect(document.activeElement).toBe(opener)
  })

  it('leaves the focus where a click elsewhere took it', async () => {
    await open([{ label: 'Copy' }])
    const other = document.createElement('input')
    document.body.append(other)
    other.focus()
    wrapper.vm.hide()
    await settle()
    expect(document.activeElement).toBe(other)
    other.remove()
  })

  it('says it has closed, and passes its attributes to the menu', async () => {
    const onHide = vi.fn()
    await open([{ label: 'Copy' }], { 'data-testid': 'row-menu', onHide })
    expect(document.querySelector('.p-contextmenu').dataset.testid).toBe('row-menu')
    wrapper.vm.toggle(new MouseEvent('contextmenu'))
    await settle()
    expect(onHide).toHaveBeenCalledOnce()
  })
})
