import { describe, it, expect, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { reactive } from 'vue'

// The sample and target chips say only what the top bar's breadcrumb does not
// (MAS-155). The breadcrumb names the open sample and the collection, so the
// sample's selection draws no chip, and the collection's chip names the ions
// selected for the Batch chart. Both still register, so "clear all" clears them.

let app
vi.mock('@/stores', () => ({ useApp: () => app }))
vi.mock('primevue/chip', () => ({
  default: {
    props: ['label', 'icon', 'removable'],
    emits: ['remove'],
    template: `<div class="chip">{{ label }}<button class="remove" @click="$emit('remove')" /></div>`
  }
}))

const FilterSample = (await import('@/lib/toolbars/ToolbarAppFilters/FilterSample.vue')).default
const FilterTarget = (await import('@/lib/toolbars/ToolbarAppFilters/FilterTarget.vue')).default

const tooltip = {
  mounted: (el, { value }) => (el.dataset.tooltip = value),
  updated: (el, { value }) => (el.dataset.tooltip = value)
}

function mountChip(component) {
  const registered = []
  const wrapper = mount(component, {
    global: {
      provide: { 'register-filter': (filter) => registered.push(filter) },
      directives: { tooltip }
    }
  })
  return { wrapper, filter: registered[0] }
}

describe('FilterSample', () => {
  it('draws no chip for an open sample, and clear all still closes it', () => {
    app = reactive({
      data: {
        sample: {
          selected: [{ sample_item_id: 's1', sample_item_name: 'Sample 1' }],
          unfocus: vi.fn()
        }
      }
    })
    const { wrapper, filter } = mountChip(FilterSample)

    expect(wrapper.find('.chip').exists()).toBe(false)
    expect(wrapper.text()).toBe('')
    expect(filter.active.value).toBe(true)
    filter.clear()
    expect(app.data.sample.unfocus).toHaveBeenCalledOnce()
  })

  it('is not active with no sample open', () => {
    app = reactive({ data: { sample: { selected: [], unfocus: vi.fn() } } })

    expect(mountChip(FilterSample).filter.active.value).toBe(false)
  })
})

describe('FilterTarget', () => {
  const ION = {
    target_ion_id: 'ti1',
    target_ion_formula: 'HNO3NO3-',
    target_compound_name: 'Nitric acid'
  }
  const makeApp = (selected, focused = null) =>
    reactive({
      data: {
        match: {
          collection: { focused: { target_collection_name: 'Calibrants' }, unfocus: vi.fn() },
          ion: { selected, focused, unfocus: vi.fn() }
        }
      }
    })

  it.each([
    [0, '0 ions selected'],
    [3, '3 ions selected']
  ])('counts %i selected ions without naming the collection', (n, label) => {
    app = makeApp(Array.from({ length: n }, (_, i) => ({ target_ion_id: `ti${i}` })))
    const { wrapper } = mountChip(FilterTarget)

    expect(wrapper.find('.chip').text()).toBe(label)
    expect(wrapper.find('.chip').attributes('data-tooltip')).toContain(`Calibrants ❯ ${label}`)
  })

  it('names a single selected ion by its compound and formula', () => {
    app = makeApp([ION], ION)
    const { wrapper } = mountChip(FilterTarget)

    expect(wrapper.find('.chip').text()).toBe('Nitric acid ❯ HNO3NO3-')
    expect(wrapper.find('.chip').attributes('data-tooltip')).toContain('Calibrants')
  })

  it('closes the collection and its ions when removed', async () => {
    app = makeApp([ION], ION)
    const { wrapper } = mountChip(FilterTarget)

    await wrapper.find('.remove').trigger('click')

    expect(app.data.match.ion.unfocus).toHaveBeenCalledOnce()
    expect(app.data.match.collection.unfocus).toHaveBeenCalledOnce()
  })
})
