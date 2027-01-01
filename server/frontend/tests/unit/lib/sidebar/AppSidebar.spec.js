import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { reactive, nextTick } from 'vue'
import { createPinia, setActivePinia, disposePinia } from 'pinia'
import { mount, flushPromises } from '@vue/test-utils'
import PrimeVue from 'primevue/config'
import Select from 'primevue/select'

// The navigation sidebar's frame: the destinations and what they open, the
// foot (the drawer's tabs, Help and the account), and the fold to a rail with
// the outline as a flyout. The real sidebar, destination and drawer stores;
// the switcher and the outline are stand-ins (they have specs of their own),
// and a menu lists its entries as buttons, through the entry slot where the
// menu has one.

const mocks = vi.hoisted(() => ({ app: null }))

vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/lib/sidebar/SidebarOutline.vue', () => ({
  default: { template: '<nav class="outline-stub" aria-label="Outline" />' }
}))
vi.mock('@/lib/sidebar/SidebarSwitcher.vue', () => ({
  default: {
    props: { compact: Boolean },
    template: '<div class="switcher-stub" :data-compact="compact" />'
  }
}))
vi.mock('@/lib/toolbars/ToolbarAppFilters/SidebarMenu/NotificationOverlay.vue', () => ({
  default: { template: '<span class="overlay"><slot /></span>' }
}))

import AppSidebar from '@/lib/sidebar/AppSidebar.vue'
import { RAIL_BELOW_PX, useSidebar } from '@/stores/ui/sidebar'
import { useDestination } from '@/stores/ui/destination'
import { useSidebarMenu } from '@/lib/toolbars/ToolbarAppFilters/SidebarMenu/state.js'

let pinia
let wrapper

// PrimeVue's popup menu, open: each entry a button, or what the menu's entry
// slot draws of it, given the click that runs its command.
const MenuStub = {
  props: ['model'],
  methods: { toggle: () => {} },
  template: `<ul class="menu-stub">
    <template v-for="item in model.filter((entry) => !entry.separator)" :key="item.label">
      <li>
        <slot name="item" :item="item" :props="{ action: { onClick: () => item.command?.() } }">
          <button type="button" class="menu-entry" @click="item.command?.()">{{ item.label }}</button>
        </slot>
      </li>
    </template>
  </ul>`
}

const setup = async ({ width = 1920, workspace = { workspace_name: 'Lab' } } = {}) => {
  vi.spyOn(window, 'matchMedia').mockImplementation(() => ({
    matches: width < RAIL_BELOW_PX,
    addEventListener: () => {}
  }))
  mocks.app = reactive({
    data: {
      workspace: { focused: workspace },
      batch: { focusedId: 'b1' }
    },
    auth: { user: { username: 'karsa', role_name: 'editor' }, logout: vi.fn() },
    ui: {
      sidebar: useSidebar(),
      destination: useDestination(),
      help: {
        active: false,
        toggle: vi.fn(() => (mocks.app.ui.help.active = !mocks.app.ui.help.active)),
        directive: () => ({}),
        docUrl: (path) => `/docs/${path}`
      }
    }
  })
  wrapper = mount(AppSidebar, {
    attachTo: document.body,
    global: {
      directives: { tooltip: {} },
      stubs: {
        Button: {
          props: ['icon', 'ariaLabel'],
          emits: ['click'],
          template: '<button type="button" :aria-label="ariaLabel" @click="$emit(\'click\')" />'
        },
        Menu: MenuStub
      }
    }
  })
  await flushPromises()
}

const button = (name) =>
  wrapper.findAll('button').find((b) => b.attributes('aria-label') === name || b.text() === name)
const flyout = () => wrapper.find('.flyout')
// The open menu that offers an entry, and the entry.
const menuWith = (label) =>
  wrapper.findAll('.menu-stub').find((menu) => menu.text().includes(label))
const entry = (label) =>
  menuWith(label)
    .findAll('li > *')
    .find((element) => element.text().includes(label))

beforeEach(() => {
  localStorage.clear()
  pinia = createPinia()
  setActivePinia(pinia)
})

afterEach(() => {
  wrapper?.unmount()
  disposePinia(pinia)
  vi.restoreAllMocks()
  vi.useRealTimers()
  document.body.innerHTML = ''
})

describe('the destinations', () => {
  it('open Raw files and Recent in the main area, the active one marked', async () => {
    await setup()

    await button('Raw files').trigger('click')
    expect(useDestination().active).toBe('raw-files')
    expect(button('Raw files').attributes('aria-current')).toBe('page')
    expect(button('Recent').attributes('aria-current')).toBeUndefined()

    await button('Recent').trigger('click')
    expect(useDestination().active).toBe('recent')
    expect(button('Recent').attributes('aria-current')).toBe('page')
  })

  it('put the finder beside the raw files, before the recent batches', async () => {
    await setup()

    expect(wrapper.find('ul.destinations').text()).toBe('Raw filesFind samplesRecent')

    await button('Find samples').trigger('click')
    expect(useDestination().active).toBe('find-samples')
    expect(button('Find samples').attributes('aria-current')).toBe('page')
  })

  it('show the outline with a workspace open, and say to choose one without', async () => {
    await setup()
    expect(wrapper.find('.outline-stub').exists()).toBe(true)

    wrapper.unmount()
    await setup({ workspace: null })
    expect(wrapper.find('.outline-stub').exists()).toBe(false)
    expect(wrapper.text()).toContain('Choose a workspace above')
  })
})

// A destination is a place to come back from: the way back to the open batch
// is a second click on it, or Escape.
describe('the way back from a destination', () => {
  // Escape pressed in an element of the page, the body when none is given.
  const escape = (target = document.body, key = 'Escape') => {
    const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })
    target.dispatchEvent(event)
    return event
  }
  const element = (html) => {
    const holder = document.createElement('div')
    holder.innerHTML = html
    document.body.appendChild(holder)
    return holder.firstElementChild
  }

  it('is a second click on the open destination, in the sidebar and on the rail', async () => {
    await setup()
    await button('Raw files').trigger('click')

    await button('Raw files').trigger('click')
    expect(useDestination().active).toBeNull()
    expect(button('Raw files').attributes('aria-current')).toBeUndefined()

    wrapper.unmount()
    await setup({ width: 1280 })
    await button('Recent').trigger('click')
    await button('Recent').trigger('click')
    expect(useDestination().active).toBeNull()
  })

  it('is Escape, wherever the focus is, and the key is taken', async () => {
    await setup()
    useDestination().go('recent')

    const event = escape()

    expect(useDestination().active).toBeNull()
    expect(event.defaultPrevented).toBe(true)
  })

  // A checkbox, such as a row's in Raw files, is no text field.
  it('is Escape from a checkbox too', async () => {
    await setup()
    useDestination().go('raw-files')

    escape(element('<input type="checkbox">'))

    expect(useDestination().active).toBeNull()
  })

  // With no destination open Escape is left to whoever else wants it: the
  // ledger's lens closes on it.
  it('leaves Escape alone with no destination open', async () => {
    await setup()

    expect(escape().defaultPrevented).toBe(false)
    expect(useDestination().active).toBeNull()
  })

  it('takes no other key', async () => {
    await setup()
    useDestination().go('recent')

    escape(document.body, 'Enter')

    expect(useDestination().active).toBe('recent')
  })

  it('leaves an Escape already taken', async () => {
    await setup()
    useDestination().go('recent')
    const target = element('<button type="button">menu entry</button>')
    target.addEventListener('keydown', (event) => event.preventDefault())

    escape(target)

    expect(useDestination().active).toBe('recent')
  })

  // A text field keeps its Escape: typing in Raw files' search and pressing
  // it leaves the list where it is.
  it.each(['<input type="text">', '<input>', '<input type="search">', '<textarea></textarea>'])(
    'leaves Escape in a text field, %s',
    async (html) => {
      await setup()
      useDestination().go('raw-files')

      const event = escape(element(html))

      expect(useDestination().active).toBe('raw-files')
      expect(event.defaultPrevented).toBe(false)
    }
  )

  // PrimeVue's own Select, which stops every Escape pressed in it, its list
  // open or not: after a pick on Raw files the focus stays on the dropdown.
  describe('from a dropdown', () => {
    let select
    const press = async (code) => {
      const event = new KeyboardEvent('keydown', {
        key: code,
        code,
        bubbles: true,
        cancelable: true
      })
      select.find('[role="combobox"]').element.dispatchEvent(event)
      // The Select hides its list a task later.
      await new Promise((resolve) => setTimeout(resolve))
      await flushPromises()
      return event
    }
    const expanded = () => select.find('[role="combobox"]').attributes('aria-expanded')

    beforeEach(() => {
      select = mount(Select, {
        attachTo: document.body,
        props: { options: ['+', '-'], modelValue: '+' },
        global: { plugins: [PrimeVue], stubs: { transition: false } }
      })
    })
    afterEach(() => select.unmount())

    it('is Escape with its list closed', async () => {
      await setup()
      useDestination().go('raw-files')

      const event = await press('Escape')

      expect(useDestination().active).toBeNull()
      expect(event.defaultPrevented).toBe(true)
    })

    it('closes an open list first, and goes back on the next Escape', async () => {
      await setup()
      useDestination().go('raw-files')
      await press('ArrowDown')
      expect(expanded()).toBe('true')

      await press('Escape')
      expect(expanded()).toBe('false')
      expect(useDestination().active).toBe('raw-files')

      await press('Escape')
      expect(useDestination().active).toBeNull()
    })

    it('leaves Escape to a dialog open over the page', async () => {
      await setup()
      useDestination().go('raw-files')
      element('<div class="p-dialog-mask"></div>')

      await press('Escape')

      expect(useDestination().active).toBe('raw-files')
    })

    it('takes no other key', async () => {
      await setup()
      useDestination().go('raw-files')

      await press('Home')

      expect(useDestination().active).toBe('raw-files')
    })
  })

  // What is open over the page closes on that Escape, and that is all it does.
  it.each([
    '<div class="p-dialog-mask"></div>',
    '<div class="p-overlay-mask"></div>',
    '<div class="p-popover"></div>',
    '<div class="p-confirmpopup"></div>',
    '<div class="p-contextmenu"></div>',
    '<div class="p-menu p-menu-overlay"></div>',
    '<div class="p-tieredmenu p-tieredmenu-overlay"></div>',
    '<div class="uppy-Dashboard--modal" aria-hidden="false"></div>'
  ])('leaves Escape to %s open over the page', async (html) => {
    await setup()
    useDestination().go('raw-files')
    element(html)

    escape()

    expect(useDestination().active).toBe('raw-files')
  })

  // The upload dialog's markup stays in the page while it is closed.
  it('takes Escape beside a closed upload dialog', async () => {
    await setup()
    useDestination().go('raw-files')
    element('<div class="uppy-Dashboard--modal" aria-hidden="true"></div>')

    escape()

    expect(useDestination().active).toBeNull()
  })

  // A menu that closes on the key pressed in it can be out of the page
  // before the key reaches the document; the key was still its.
  it('leaves Escape pressed in a menu that closed on it', async () => {
    await setup()
    useDestination().go('recent')
    const menu = element('<ul class="p-menu p-menu-overlay"><li tabindex="0">Log out</li></ul>')
    const entry = menu.querySelector('li')
    entry.addEventListener('keydown', () => menu.parentElement.remove())

    escape(entry)

    expect(document.querySelector('.p-menu')).toBeNull()
    expect(useDestination().active).toBe('recent')
  })

  // On the rail the open flyout folds first; the next Escape goes back.
  it('folds the flyout first, and goes back on the next Escape', async () => {
    await setup({ width: 1280 })
    useDestination().go('recent')
    await button('Outline').trigger('click')
    expect(flyout().exists()).toBe(true)

    expect(escape().defaultPrevented).toBe(true)
    await nextTick()
    expect(flyout().exists()).toBe(false)
    expect(useDestination().active).toBe('recent')

    escape()
    expect(useDestination().active).toBeNull()
  })
})

describe('the foot', () => {
  it('opens the drawer on Notifications and on Settings', async () => {
    await setup()
    const drawer = useSidebarMenu()

    for (const [label, tab] of [
      ['Notifications', 'notifications'],
      ['Settings', 'settings']
    ]) {
      drawer.open = false
      await button(label).trigger('click')
      expect(drawer.open).toBe(true)
      expect(drawer.tab).toBe(tab)
    }
  })

  // Who is signed in, at the foot, and the account's menu: Settings, About
  // and Log out, which sat three levels down in the drawer.
  it("says who is signed in, and opens the account's Settings, About and Log out", async () => {
    await setup()
    const drawer = useSidebarMenu()
    const account = button('Account: karsa')

    expect(account.text()).toBe('Kkarsa' + 'Editor')
    expect(menuWith('Log out').text()).toBe('SettingsAboutLog out')
    for (const [label, tab] of [
      ['Settings', 'settings'],
      ['About', 'about']
    ]) {
      drawer.open = false
      await entry(label).trigger('click')
      expect(drawer.open, label).toBe(true)
      expect(drawer.tab).toBe(tab)
    }
    await entry('Log out').trigger('click')
    expect(mocks.app.auth.logout).toHaveBeenCalled()
  })

  // Help mode and the user guide, which sat as two icons over the chart
  // tabs, are Help's menu; help mode says its key and whether it is on.
  it('offers help mode, which it says is on, and the user guide in a new tab', async () => {
    await setup()
    const help = button('Help')
    expect(help.classes()).not.toContain('on')
    expect(entry('Help mode').text()).toBe('Help modeAlt+H')

    await entry('Help mode').trigger('click')
    expect(mocks.app.ui.help.toggle).toHaveBeenCalled()
    expect(help.classes()).toContain('on')
    expect(entry('Help mode').find('.menu-check').exists()).toBe(true)

    const docs = entry('Documentation')
    expect(docs.attributes('href')).toBe('/docs/')
    expect(docs.attributes('target')).toBe('_blank')
    expect(docs.attributes('rel')).toBe('noopener')
  })
})

describe('the fold', () => {
  it('is open at 1920px and folds to the rail, and back', async () => {
    await setup()
    expect(wrapper.classes()).not.toContain('rail')

    await button('Collapse the sidebar').trigger('click')
    expect(wrapper.classes()).toContain('rail')
    expect(wrapper.find('.switcher-stub').attributes('data-compact')).toBe('true')
    expect(button('Raw files').text()).toBe('')

    await button('Expand the sidebar').trigger('click')
    expect(wrapper.classes()).not.toContain('rail')
  })

  it('is a rail at 1280px, every destination there by its name', async () => {
    await setup({ width: 1280 })

    expect(wrapper.classes()).toContain('rail')
    for (const name of [
      'Raw files',
      'Recent',
      'Outline',
      'Notifications',
      'Help',
      'Settings',
      'Account: karsa'
    ]) {
      expect(button(name), name).toBeTruthy()
    }
    expect(wrapper.find('.outline-stub').exists()).toBe(false)
    expect(button('Account: karsa').text()).toBe('K')
  })
})

describe('the flyout', () => {
  it('opens on a click of the outline button and stays until clicked again', async () => {
    vi.useFakeTimers()
    await setup({ width: 1280 })

    // The pointer is on the button as it is clicked: the hover's own opening,
    // due later, makes no transient flyout of the one the click keeps.
    await button('Outline').trigger('mouseenter')
    await button('Outline').trigger('click')
    expect(flyout().exists()).toBe(true)
    expect(flyout().find('.outline-stub').exists()).toBe(true)
    expect(button('Outline').attributes('aria-expanded')).toBe('true')

    vi.advanceTimersByTime(250)
    await flyout().trigger('mouseleave')
    vi.advanceTimersByTime(400)
    await nextTick()
    expect(flyout().exists()).toBe(true)

    await button('Outline').trigger('click')
    expect(flyout().exists()).toBe(false)
  })

  it('opens once the pointer rests on it, and closes a moment after the pointer leaves', async () => {
    vi.useFakeTimers()
    await setup({ width: 1280 })

    // A pass over the button on the way to the main area opens nothing.
    await button('Outline').trigger('mouseenter')
    vi.advanceTimersByTime(199)
    await nextTick()
    expect(flyout().exists()).toBe(false)
    await button('Outline').trigger('mouseleave')
    vi.advanceTimersByTime(100)
    await nextTick()
    expect(flyout().exists()).toBe(false)
    vi.advanceTimersByTime(1000)
    await nextTick()
    expect(flyout().exists()).toBe(false)

    await button('Outline').trigger('mouseenter')
    vi.advanceTimersByTime(200)
    await nextTick()
    expect(flyout().exists()).toBe(true)

    await button('Outline').trigger('mouseleave')
    await flyout().trigger('mouseenter')
    vi.advanceTimersByTime(1000)
    await nextTick()
    expect(flyout().exists()).toBe(true)

    await flyout().trigger('mouseleave')
    vi.advanceTimersByTime(349)
    await nextTick()
    expect(flyout().exists()).toBe(true)
    vi.advanceTimersByTime(1)
    await nextTick()
    expect(flyout().exists()).toBe(false)
  })

  // Escape while the pointer still rests on the button: the opening due is
  // called off with the rest.
  it('opens nothing after Escape pressed while it was about to', async () => {
    vi.useFakeTimers()
    await setup({ width: 1280 })

    await button('Outline').trigger('mouseenter')
    vi.advanceTimersByTime(100)
    await wrapper.trigger('keydown', { key: 'Escape' })
    vi.advanceTimersByTime(300)
    await nextTick()

    expect(flyout().exists()).toBe(false)
  })

  it('closes when the foot opens the drawer', async () => {
    await setup({ width: 1280 })
    await button('Outline').trigger('click')

    await button('Settings').trigger('click')

    expect(flyout().exists()).toBe(false)
    expect(useSidebarMenu().open).toBe(true)
  })

  it('closes on Escape, and when a destination is opened', async () => {
    await setup({ width: 1280 })
    await button('Outline').trigger('click')

    await wrapper.trigger('keydown', { key: 'Escape' })
    expect(flyout().exists()).toBe(false)

    await button('Outline').trigger('click')
    await button('Recent').trigger('click')
    expect(flyout().exists()).toBe(false)
  })

  // A click elsewhere closes a flyout opened by a click. One in an overlay
  // the flyout opened (the switcher's list, a context menu, a dialog) is no
  // click elsewhere: those live outside it, under the body.
  it('closes on a click elsewhere, but not on one in an overlay it opened', async () => {
    await setup({ width: 1280 })
    await button('Outline').trigger('click')
    const place = (className) => {
      const element = document.createElement('div')
      element.className = className
      element.innerHTML = '<button type="button">in it</button>'
      document.body.appendChild(element)
      return element.querySelector('button')
    }
    // The listener takes one click per task: each press is a task of its own.
    const task = () => new Promise((resolve) => setTimeout(resolve, 0))
    const press = async (target) => {
      await task()
      target.dispatchEvent(new Event('pointerdown', { bubbles: true }))
      target.click()
      await nextTick()
    }

    for (const overlay of ['p-popover', 'p-contextmenu', 'p-dialog-mask']) {
      await press(place(overlay))
      expect(flyout().exists(), overlay).toBe(true)
    }
    await press(flyout().element)
    expect(flyout().exists()).toBe(true)

    await press(place('main-area'))
    expect(flyout().exists()).toBe(false)
  })

  // A page load converging on its batch while the flyout is out moves the
  // focus: that is no pick, and the flyout stays.
  it('stays out while the focus moves by itself', async () => {
    await setup({ width: 1280 })
    await button('Outline').trigger('click')

    mocks.app.data.batch.focusedId = 'b2'
    await nextTick()

    expect(flyout().exists()).toBe(true)
  })

  it('pins the sidebar open', async () => {
    await setup({ width: 1280 })
    await button('Outline').trigger('click')

    await button('Pin the sidebar open').trigger('click')

    expect(wrapper.classes()).not.toContain('rail')
    expect(useSidebar().pinned).toBe('open')
  })
})

// The open sidebar's width is the person's: its right edge is a handle to
// drag, double-click or step from the keyboard, and one custom property
// carries the width to the sidebar and to the rail's flyout.
describe('the width', () => {
  const handle = () => wrapper.find('[role="separator"]')
  const aside = () => wrapper.find('aside.sidebar')
  const key = (name) => handle().trigger('keydown', { key: name })
  const pointer = (target, type, clientX, button = 0) =>
    target.dispatchEvent(new PointerEvent(type, { clientX, button, bubbles: true }))

  it('is a separator on the open sidebar that announces its value and range', async () => {
    await setup()

    expect(handle().attributes()).toMatchObject({
      'aria-orientation': 'vertical',
      'aria-label': 'Sidebar width',
      'aria-valuenow': '236',
      'aria-valuemin': '200',
      'aria-valuemax': '400',
      tabindex: '0'
    })
    expect(aside().attributes('style')).toContain('--sidebar-width: 236px')
  })

  it('steps with the arrow keys, and Home and End go to the ends', async () => {
    await setup()

    await key('ArrowRight')
    expect(useSidebar().width).toBe(244)
    expect(handle().attributes('aria-valuenow')).toBe('244')
    expect(aside().attributes('style')).toContain('--sidebar-width: 244px')
    await key('ArrowLeft')
    await key('ArrowLeft')
    expect(useSidebar().width).toBe(228)
    await key('End')
    expect(useSidebar().width).toBe(400)
    await key('ArrowRight')
    expect(useSidebar().width).toBe(400)
    await key('Home')
    expect(useSidebar().width).toBe(200)
    await key('ArrowDown')
    expect(useSidebar().width).toBe(200)
  })

  it('takes a plain key for itself and leaves a chord to the browser', async () => {
    await setup()
    const press = (init) => {
      const event = new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init })
      handle().element.dispatchEvent(event)
      return event
    }

    expect(press({ key: 'ArrowRight' }).defaultPrevented).toBe(true)
    expect(useSidebar().width).toBe(244)
    for (const modifier of ['altKey', 'ctrlKey', 'metaKey']) {
      const event = press({ key: 'ArrowLeft', [modifier]: true })
      expect(event.defaultPrevented).toBe(false)
      expect(useSidebar().width).toBe(244)
    }
    expect(press({ key: 'End', ctrlKey: true }).defaultPrevented).toBe(false)
    expect(useSidebar().width).toBe(244)
  })

  it('returns to the default on a double-click', async () => {
    await setup()
    useSidebar().setWidth(360)

    await handle().trigger('dblclick')

    expect(useSidebar().width).toBe(236)
  })

  it('follows a drag from where it started, and stops at the pointer going up', async () => {
    await setup()
    const element = handle().element

    pointer(element, 'pointerdown', 236)
    await nextTick()
    expect(aside().classes()).toContain('resizing')
    // The handle keeps the focus, so the arrow keys step it straight after.
    expect(document.activeElement).toBe(element)
    pointer(window, 'pointermove', 300)
    expect(useSidebar().width).toBe(300)
    pointer(window, 'pointermove', 1000)
    expect(useSidebar().width).toBe(400)
    pointer(window, 'pointermove', 250)
    expect(useSidebar().width).toBe(250)
    pointer(window, 'pointerup', 250)
    await nextTick()
    expect(aside().classes()).not.toContain('resizing')

    pointer(window, 'pointermove', 380)
    expect(useSidebar().width).toBe(250)
    // Another button is no drag.
    pointer(element, 'pointerdown', 250, 2)
    pointer(window, 'pointermove', 380)
    expect(useSidebar().width).toBe(250)
  })

  it('stops following when the browser cancels the drag', async () => {
    await setup()
    const element = handle().element

    pointer(element, 'pointerdown', 236)
    pointer(window, 'pointermove', 280)
    expect(useSidebar().width).toBe(280)
    pointer(window, 'pointercancel', 280)
    await nextTick()
    expect(aside().classes()).not.toContain('resizing')

    pointer(window, 'pointermove', 360)
    expect(useSidebar().width).toBe(280)
  })

  it('is taken by the flyout, while the rail has no handle', async () => {
    await setup({ width: 1280 })
    useSidebar().setWidth(320)
    useSidebar().openFlyout()
    await nextTick()

    expect(handle().exists()).toBe(false)
    expect(aside().attributes('style')).toContain('--sidebar-width: 320px')
    expect(flyout().exists()).toBe(true)
  })
})
