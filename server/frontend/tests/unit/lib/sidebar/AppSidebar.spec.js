import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { reactive, nextTick } from 'vue'
import { createPinia, setActivePinia, disposePinia } from 'pinia'
import { mount, flushPromises } from '@vue/test-utils'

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

  // The finder (MAS-338) adds its entry when it is built: until then there
  // is none to click.
  it('hold no entry for the finder before it is built', async () => {
    await setup()

    expect(wrapper.find('ul.destinations').text()).toBe('Raw filesRecent')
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
