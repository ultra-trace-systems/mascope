import { describe, it, expect, beforeEach, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { reactive } from 'vue'
import PrimeVue from 'primevue/config'

// The rating is saved for the focused sample, with the ion of the match on
// screen. Whether the two belong together is the match store's `ratable`.

const mocks = vi.hoisted(() => ({ post: vi.fn(), require: vi.fn(), app: null }))
vi.mock('@/api', () => ({ api: { http: { post: mocks.post } } }))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('primevue/useconfirm', () => ({ useConfirm: () => ({ require: mocks.require }) }))
vi.mock('@/lib/dialogs', () => ({
  DialogMatchRating: { props: ['visible', 'rating'], template: '<i class="dialog" />' }
}))

const { default: ToolbarMatchRating } = await import('@/lib/toolbars/ToolbarMatchRating.vue')

const tooltips = new Map()
const setTooltip = (element, { value }) => tooltips.set(element, value)

const mountToolbar = () =>
  mount(ToolbarMatchRating, {
    global: {
      plugins: [PrimeVue],
      directives: { tooltip: { mounted: setTooltip, updated: setTooltip } },
      stubs: {
        // The popup, always open.
        ConfirmPopup: {
          template: '<div><slot name="container" :acceptCallback="() => {}" /></div>'
        }
      }
    }
  })

let app
beforeEach(() => {
  vi.clearAllMocks()
  tooltips.clear()
  app = mocks.app = reactive({
    data: {
      sample: { focused: { sample_item_id: 'S1', mz_calibration: 'cal-1' } },
      match: {
        params: { changed: false, ui: { possible_match_threshold: 0.7 } },
        visualized: {
          ratable: true,
          ion: { target_ion_id: 'A', match: { sample_item_id: 'S1', match_score: 0.9 } }
        }
      }
    }
  })
})

const star = (wrapper) => wrapper.get('[data-testid="rate-match"] button')
const starTooltip = (wrapper) => tooltips.get(wrapper.get('[data-testid="rate-match"]').element)
const verdicts = (wrapper) => wrapper.findAll('.row button')

describe('ToolbarMatchRating', () => {
  it("rates the focused sample's match", async () => {
    const wrapper = mountToolbar()
    expect(star(wrapper).attributes('disabled')).toBeUndefined()
    expect(starTooltip(wrapper)).toBe('Rate Match')

    await verdicts(wrapper)[2].trigger('click')

    expect(mocks.post).toHaveBeenCalledOnce()
    expect(mocks.post.mock.calls[0][1]).toMatchObject({
      sample_item_id: 'S1',
      target_ion_id: 'A',
      rating: 2
    })
  })

  it("is off, and says why, while the match is not the focused sample's", async () => {
    const wrapper = mountToolbar()
    app.data.match.visualized.ratable = false
    await wrapper.vm.$nextTick()

    expect(star(wrapper).attributes('disabled')).toBeDefined()
    expect(starTooltip(wrapper)).toMatch(/off until the match of the sample in focus is shown/)
  })

  it('turns its open popup off as well', async () => {
    const wrapper = mountToolbar()
    app.data.match.visualized.ratable = false
    await wrapper.vm.$nextTick()

    expect(verdicts(wrapper).map((button) => button.attributes('disabled'))).toEqual(['', '', ''])
  })

  // The click lands before the popup is drawn again.
  it.each([0, 1, 2])('saves and asks nothing for verdict %i given too late', async (rating) => {
    const wrapper = mountToolbar()
    const button = verdicts(wrapper)[rating]
    app.data.match.visualized.ratable = false
    button.element.click()
    await wrapper.vm.$nextTick()

    expect(mocks.post).not.toHaveBeenCalled()
    expect(wrapper.findComponent('.dialog').props('visible')).toBe(false)
  })
})
