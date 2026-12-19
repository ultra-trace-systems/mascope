import { describe, it, expect, afterEach, vi } from 'vitest'
import { reactive, nextTick } from 'vue'
import { mount } from '@vue/test-utils'

// The top bar's filter chips belong to the open batch's views. Raw files and
// Recent are lists nothing there filters, so the chips step aside while one is
// open, and come back as they were with the batch.

const mocks = vi.hoisted(() => ({ app: null, filtering: true }))

vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/lib/base', () => ({ BaseBrandLogo: { template: '<span class="logo" />' } }))
vi.mock('@/lib/toolbars/ToolbarAppFilters/SidebarMenu', () => ({
  SidebarMenu: { template: '<span class="breadcrumb-stub" />' }
}))
vi.mock('@/lib/toolbars/ToolbarAppFilters/LocationShareButton.vue', () => ({
  default: { template: '<span class="share-stub" />' }
}))
// The chips say whether a filter is on through v-model:filtering, as the
// real ones do once a filter registers as active.
vi.mock('@/lib/toolbars/ToolbarAppFilters/AppFilterChips.vue', () => ({
  default: {
    emits: ['update:filtering'],
    mounted() {
      this.$emit('update:filtering', mocks.filtering)
    },
    template: '<menu class="chips-stub">Sample: 3</menu>'
  }
}))

import ToolbarAppFilters from '@/lib/toolbars/ToolbarAppFilters/ToolbarAppFilters.vue'

let wrapper

afterEach(() => {
  wrapper?.unmount()
  mocks.filtering = true
})

const mountBar = async (destination = null) => {
  mocks.app = reactive({
    data: { batch: { focused: { sample_batch_id: 'b1' } } },
    ui: {
      destination: { active: destination },
      help: { bottom: () => ({}), docUrl: (path) => `/docs/${path}` }
    }
  })
  wrapper = mount(ToolbarAppFilters, {
    attachTo: document.body,
    global: {
      stubs: {
        Toolbar: {
          template:
            '<div class="toolbar"><slot name="start" /><slot name="center" /><slot name="end" /></div>'
        }
      }
    }
  })
  await nextTick()
}

const chips = () => wrapper.find('.chips-stub')

describe('the filter chips', () => {
  it('show while the batch is open', async () => {
    await mountBar()

    expect(chips().isVisible()).toBe(true)
  })

  it('show nothing with no filter on', async () => {
    mocks.filtering = false
    await mountBar()

    expect(chips().isVisible()).toBe(false)
  })

  it.each(['raw-files', 'recent'])('step aside while %s is open, and come back', async (key) => {
    await mountBar(key)

    expect(chips().exists()).toBe(true)
    expect(chips().isVisible()).toBe(false)

    mocks.app.ui.destination.active = null
    await nextTick()
    expect(chips().isVisible()).toBe(true)
  })
})
