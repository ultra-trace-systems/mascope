import { describe, it, expect, afterEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import PrimeVue from 'primevue/config'

import BaseContextMenu from '@/lib/base/BaseContextMenu.vue'
import BaseOverflowButton from '@/lib/base/BaseOverflowButton.vue'

let wrapper
const clicks = []
const mountButton = (props = {}) => {
  clicks.length = 0
  wrapper = mount(
    {
      components: { BaseOverflowButton },
      setup: () => ({ props, log: (what) => clicks.push(what) }),
      template:
        '<div @click="log(\'click\')" @dblclick="log(\'dblclick\')"><BaseOverflowButton subject="batch Spring" v-bind="props" @menu="log" /></div>'
    },
    {
      attachTo: document.body,
      global: {
        plugins: [PrimeVue],
        directives: { tooltip: (el, { value }) => (el.dataset.tip = value) }
      }
    }
  )
  return wrapper.get('button')
}
afterEach(() => wrapper.unmount())

describe('BaseOverflowButton', () => {
  it('names what its menu acts on, and says it opens a menu', () => {
    const button = mountButton()
    expect(button.attributes('aria-label')).toBe('Actions for batch Spring')
    expect(button.attributes('aria-haspopup')).toBe('menu')
    expect(button.element.closest('[data-tip]').dataset.tip).toBe('Actions for batch Spring')
    expect(button.attributes('tabindex')).toBeUndefined()
  })

  it('asks for the menu right under itself, and leaves the row under it alone', async () => {
    const button = mountButton()
    button.element.getBoundingClientRect = () => ({ left: 30, bottom: 50 })
    await button.trigger('click')
    await button.trigger('dblclick')

    expect(clicks).toHaveLength(1)
    expect(clicks[0].type).toBe('contextmenu')
    expect([clicks[0].clientX, clicks[0].clientY]).toEqual([30, 50])
  })

  it('is off with the reason while the menu cannot open', () => {
    const button = mountButton({ blocked: 'The batch is busy' })
    expect(button.element.disabled).toBe(true)
    // On the wrapper: a disabled button takes no hover.
    expect(button.element.parentElement.dataset.tip).toBe('The batch is busy')
    const reason = document.getElementById(button.attributes('aria-describedby'))
    expect(reason.textContent).toBe('The batch is busy')
  })

  it('leaves the tab order where the keys have the row', () => {
    expect(mountButton({ tabbable: false }).attributes('tabindex')).toBe('-1')
  })
})

// The arrow keys are the row's and the node's, so the focus must be there once
// the menu has closed, however it was opened.
describe('where the focus is after the menu of a "..." closes', () => {
  const holder = (html) => ({
    components: { BaseOverflowButton, BaseContextMenu },
    template: `<div>${html.replace(
      '...',
      '<BaseOverflowButton subject="it" @menu="(event) => $refs.menu.show(event)" />'
    )}<BaseContextMenu ref="menu" :model="[{ label: 'Copy' }]" /></div>`
  })
  const closeFrom = async (html) => {
    wrapper = mount(holder(html), {
      attachTo: document.body,
      global: {
        plugins: [PrimeVue],
        directives: { tooltip: {}, ripple: {} },
        stubs: { transition: false }
      }
    })
    const button = wrapper.get('button')
    // A browser focuses the button on the press, before the click.
    button.element.focus()
    await button.trigger('click')
    await nextTick()
    const list = document.querySelector('.p-contextmenu-root-list')
    list.focus()
    expect(document.activeElement).toBe(list)
    wrapper.getComponent(BaseContextMenu).vm.hide()
    return button.element
  }

  it.each([
    ['its table row', '<table><tbody><tr tabindex="-1"><td>...</td></tr></tbody></table>', 'tr'],
    [
      'its tree node, not the one above',
      '<ul><li role="treeitem" tabindex="-1"><ul><li id="own" role="treeitem" tabindex="-1">...</li></ul></li></ul>',
      '#own'
    ]
  ])('is %s', async (_, html, target) => {
    await closeFrom(html)
    expect(document.activeElement).toBe(wrapper.get(target).element)
  })

  it('is the button itself outside both', async () => {
    const button = await closeFrom('<header>...</header>')
    expect(document.activeElement).toBe(button)
  })
})
