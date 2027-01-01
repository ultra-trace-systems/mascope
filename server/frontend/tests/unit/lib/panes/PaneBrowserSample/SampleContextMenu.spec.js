import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import PrimeVue from 'primevue/config'

// A disabled entry says why: in a tooltip, which needs an element of its own
// to open on, and as the entry's description. PrimeVue runs an entry's command
// on any click inside it, disabled or not, so the click stops there.

const menu = vi.hoisted(() => ({ store: null }))

vi.mock('@/lib/panes/PaneBrowserSample/stores', async () => {
  const { reactive } = await import('vue')
  menu.store = reactive({ entries: [], clear: vi.fn(), ref: null })
  return { useSampleContextMenu: () => menu.store }
})

import SampleContextMenu from '@/lib/panes/PaneBrowserSample/SampleContextMenu.vue'

const REASON = 'It cannot be edited.'
const tooltip = vi.fn()
let wrapper
let edit
let copy

const item = (label) => document.querySelector(`[role="menuitem"][aria-label="${label}"]`)
const target = (label) => item(label).querySelector('[data-testid="disabled-reason"]')

async function show({ disabled }) {
  edit = vi.fn()
  copy = vi.fn()
  menu.store.entries = [
    {
      label: 'Edit sample',
      icon: 'pi pi-file-edit',
      disabled,
      disabledReason: disabled ? REASON : null,
      command: edit
    },
    { separator: true },
    { label: 'Copy sample', icon: 'pi pi-copy', command: copy }
  ]
  wrapper = mount(SampleContextMenu, {
    attachTo: document.body,
    global: {
      plugins: [PrimeVue],
      directives: { tooltip: (el, { value }) => tooltip(el, value), ripple: {} },
      stubs: { transition: false }
    }
  })
  menu.store.ref.show(new MouseEvent('contextmenu'))
  await nextTick()
  await nextTick()
}

beforeEach(() => tooltip.mockClear())
afterEach(() => wrapper.unmount())

describe('SampleContextMenu', () => {
  it('says why an entry is disabled, in a tooltip and as its description', async () => {
    await show({ disabled: true })

    expect(tooltip).toHaveBeenCalledWith(target('Edit sample'), REASON)
    const description = document.getElementById(
      item('Edit sample').getAttribute('aria-describedby')
    )
    expect(description.textContent.trim()).toBe(REASON)
    // Outside the entry, or it would be read as part of the name too.
    expect(item('Edit sample').contains(description)).toBe(false)
  })

  it('does not run a disabled entry clicked on its reason', async () => {
    await show({ disabled: true })

    target('Edit sample').click()

    expect(edit).not.toHaveBeenCalled()
  })

  it('leaves the other entries as they are, icons included', async () => {
    await show({ disabled: false })

    for (const label of ['Edit sample', 'Copy sample']) {
      expect(target(label)).toBe(null)
      expect(item(label).getAttribute('aria-describedby')).toBe(null)
    }
    expect(item('Copy sample').querySelector('.p-contextmenu-item-icon.pi-copy')).not.toBe(null)

    item('Edit sample').querySelector('a').click()
    expect(edit).toHaveBeenCalledOnce()
  })

  it('says why an entry of a submenu is disabled', async () => {
    const detect = vi.fn()
    await show({ disabled: false })
    menu.store.entries = [
      {
        label: 'Process',
        items: [{ label: 'Detect peaks', disabled: true, disabledReason: REASON, command: detect }]
      }
    ]
    await nextTick()
    item('Process').querySelector('a').click()
    await nextTick()

    expect(tooltip).toHaveBeenCalledWith(target('Detect peaks'), REASON)
    const description = document.getElementById(
      item('Detect peaks').getAttribute('aria-describedby')
    )
    expect(description.textContent.trim()).toBe(REASON)

    target('Detect peaks').click()
    expect(detect).not.toHaveBeenCalled()
  })

  it('closes through the store, which drops its selection', async () => {
    await show({ disabled: false })
    menu.store.clear.mockClear()

    menu.store.ref.hide()

    await vi.waitFor(() => expect(item('Edit sample')).toBe(null))
    expect(menu.store.clear).toHaveBeenCalledOnce()
  })
})
