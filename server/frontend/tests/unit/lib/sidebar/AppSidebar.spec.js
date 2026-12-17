import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { reactive, nextTick } from 'vue'
import { createPinia, setActivePinia, disposePinia } from 'pinia'
import { mount, flushPromises } from '@vue/test-utils'

// The navigation sidebar's frame: the destinations and what they open, the
// foot's drawer tabs, and the fold to a rail with the outline as a flyout.
// The real sidebar, destination and drawer stores; the switcher and the
// outline are stand-ins (they have specs of their own).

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
    ui: {
      sidebar: useSidebar(),
      destination: useDestination(),
      help: { directive: () => ({}), docUrl: (path) => `/docs/${path}` }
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
        }
      }
    }
  })
  await flushPromises()
}

const button = (name) =>
  wrapper.findAll('button').find((b) => b.attributes('aria-label') === name || b.text() === name)
const flyout = () => wrapper.find('.flyout')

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

  // The finder is not built yet (MAS-338): the entry is there, says why it is
  // off, and goes nowhere.
  it('offer Find samples, off, saying why', async () => {
    await setup()
    const find = button('Find samples')
    await button('Raw files').trigger('click')

    await find.trigger('click')

    expect(useDestination().active).toBe('raw-files')
    expect(find.attributes('aria-disabled')).toBe('true')
    const reason = document.getElementById(find.attributes('aria-describedby'))
    expect(reason.textContent).toContain('Not available yet')
  })

  it('open the drawer on its tab from the foot', async () => {
    await setup()
    const drawer = useSidebarMenu()

    for (const [label, tab] of [
      ['Notifications', 'notifications'],
      ['Settings', 'settings'],
      ['About', 'about']
    ]) {
      drawer.open = false
      await button(label).trigger('click')
      expect(drawer.open).toBe(true)
      expect(drawer.tab).toBe(tab)
    }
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
    for (const name of ['Find samples', 'Raw files', 'Recent', 'Outline', 'Notifications']) {
      expect(button(name), name).toBeTruthy()
    }
    expect(wrapper.find('.outline-stub').exists()).toBe(false)
  })
})

describe('the flyout', () => {
  it('opens on a click of the outline button and stays until clicked again', async () => {
    await setup({ width: 1280 })

    await button('Outline').trigger('click')
    expect(flyout().exists()).toBe(true)
    expect(flyout().find('.outline-stub').exists()).toBe(true)
    expect(button('Outline').attributes('aria-expanded')).toBe('true')

    await flyout().trigger('mouseleave')
    await new Promise((resolve) => setTimeout(resolve, 400))
    await nextTick()
    expect(flyout().exists()).toBe(true)

    await button('Outline').trigger('click')
    expect(flyout().exists()).toBe(false)
  })

  it('opens on a hover, and closes a moment after the pointer leaves', async () => {
    vi.useFakeTimers()
    await setup({ width: 1280 })

    await button('Outline').trigger('mouseenter')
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
