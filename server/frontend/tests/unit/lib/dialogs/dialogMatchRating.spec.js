import { describe, it, expect, beforeEach, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { reactive } from 'vue'

// The dialog stays open while the samples are stepped, and its answers are about
// the match it was opened on.

const mocks = vi.hoisted(() => ({ post: vi.fn(), app: null }))
vi.mock('@/api', () => ({ api: { http: { post: mocks.post } } }))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/lib/base', () => ({ BaseMatchTag: { template: '<i />' } }))

const { default: DialogMatchRating } = await import('@/lib/dialogs/DialogMatchRating.vue')

const slot = { template: '<div><slot /></div>' }
const tooltips = new Map()
const setTooltip = (element, { value }) => tooltips.set(element, value)

/** Put a match on screen, for the focused sample. */
const show = (sampleId, ionId = 'A') => {
  const { data } = mocks.app
  data.sample.focused = { sample_item_id: sampleId, sample_item_name: sampleId }
  data.match.visualized.ion = {
    target_ion_id: ionId,
    match: { sample_item_id: sampleId, match_score: 0.9 }
  }
  data.match.visualized.isotopes = [
    {
      target_isotope_id: 'M0',
      mz: '250.0932',
      match: { match_mz_error: 0, match_abundance_error: 0, sample_peak_intensity: 1 }
    }
  ]
  data.match.visualized.ratable = true
}

const openDialog = async () => {
  const wrapper = mount(DialogMatchRating, {
    props: { visible: false, rating: 1 },
    global: {
      directives: { tooltip: { mounted: setTooltip, updated: setTooltip } },
      stubs: {
        Dialog: slot,
        Tabs: slot,
        TabList: slot,
        Tab: slot,
        TabPanels: slot,
        TabPanel: slot,
        ScrollPanel: slot,
        Rating: true,
        Textarea: true,
        // Reads its rows, as the table does.
        DataTable: { props: ['value'], template: '<ul><li v-for="row in value" /></ul>' },
        Column: true,
        // Answers its question once clicked.
        SelectButton: {
          emits: ['update:modelValue'],
          template: `<button class="answer" @click="$emit('update:modelValue', true)" />`
        },
        Button: {
          props: ['disabled'],
          template: '<button class="submit" :disabled="disabled" />'
        }
      }
    }
  })
  await wrapper.setProps({ visible: true })
  for (const question of wrapper.findAll('.answer')) await question.trigger('click')
  return wrapper
}
const submit = (wrapper) => wrapper.get('.submit')
const submitTooltip = (wrapper) => tooltips.get(wrapper.get('.submit-rating').element)

beforeEach(() => {
  vi.clearAllMocks()
  tooltips.clear()
  mocks.app = reactive({
    data: {
      sample: { focused: null },
      match: {
        params: {
          ui: {
            possible_match_threshold: 0.7,
            mz_tolerance: 5,
            isotope_ratio_tolerance: 0.3,
            peak_min_intensity: 0
          }
        },
        visualized: { ratable: false, ion: null, isotopes: null }
      }
    }
  })
  show('S1')
})

describe('DialogMatchRating', () => {
  it('submits the rating of the match it was opened on', async () => {
    const wrapper = await openDialog()
    expect(submit(wrapper).attributes('disabled')).toBeUndefined()
    expect(submitTooltip(wrapper)).toBeNull()

    await submit(wrapper).trigger('click')

    expect(mocks.post).toHaveBeenCalledOnce()
    expect(mocks.post.mock.calls[0][1]).toMatchObject({ sample_item_id: 'S1', target_ion_id: 'A' })
  })

  it.each([
    [
      "the next sample's match is still loading",
      () => (mocks.app.data.match.visualized.ratable = false)
    ],
    ["the next sample's match is shown", () => show('S2')],
    ["another ion's match is shown", () => show('S1', 'B')]
  ])('is off, and says why, once %s', async (_, change) => {
    const wrapper = await openDialog()
    change()
    await wrapper.vm.$nextTick()

    expect(submit(wrapper).attributes('disabled')).toBeDefined()
    expect(submitTooltip(wrapper)).toMatch(/no longer the one this rating is for/)
  })

  it('saves nothing when the sample changes under the click', async () => {
    const wrapper = await openDialog()
    show('S2')
    submit(wrapper).element.click()
    await wrapper.vm.$nextTick()

    expect(mocks.post).not.toHaveBeenCalled()
  })

  it('stays up while the next match loads', async () => {
    const wrapper = await openDialog()
    Object.assign(mocks.app.data.match.visualized, { isotopes: null, ratable: false })
    await wrapper.vm.$nextTick()

    expect(wrapper.findAll('li')).toHaveLength(0)
  })

  it('can be submitted again back on its own match', async () => {
    const wrapper = await openDialog()
    show('S2')
    await wrapper.vm.$nextTick()
    show('S1')
    await wrapper.vm.$nextTick()

    expect(submit(wrapper).attributes('disabled')).toBeUndefined()
  })
})
