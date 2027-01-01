import { describe, it, expect, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import PrimeVue from 'primevue/config'

// The filter as chips: the finder's can be taken out one by one, a batch's
// recipe in the refresh dialog only says what it is.

vi.mock('@/stores', () => ({
  useApp: () => ({
    data: {
      instrument: { list: [{ instrument: 'Orbi A' }] },
      ionization: {
        mode: { list: [{ ionization_mode_name: 'Urea', ionization_mechanism_ids: ['m3'] }] }
      }
    }
  })
}))

import FilterChips from '@/lib/finder/FilterChips.vue'

const FILTER = { v: 1, instrument: ['orbi a'], chemistry: ['m3', 'm4'] }
const mountChips = (props = {}, slots = {}) =>
  mount(FilterChips, {
    props: { filter: FILTER, ...props },
    slots,
    global: { plugins: [PrimeVue] }
  })
const texts = (wrapper) => wrapper.findAll('.filter-chip').map((chip) => chip.text())

describe('the filter chips', () => {
  it("name each value from the app's lists, and from the facets over them", () => {
    expect(texts(mountChips())).toEqual([
      'Instrument:Orbi A',
      'Chemistry:Urea',
      'Chemistry:Unknown chemistry'
    ])
    const facets = { chemistry: [{ value: 'm4', count: 0, label: 'Ammonium' }] }
    expect(texts(mountChips({ facets })).at(-1)).toBe('Chemistry:Ammonium')
  })

  it('give the filter left when one is taken out', async () => {
    const wrapper = mountChips({ removable: true })

    await wrapper.find('button[aria-label="Remove Chemistry: Urea"]').trigger('click')

    expect(wrapper.emitted('change')).toEqual([
      [{ v: 1, instrument: ['orbi a'], chemistry: ['m4'] }]
    ])
  })

  it('have no button where they only say what the filter is', () => {
    expect(mountChips().findAll('button')).toHaveLength(0)
  })

  it('leave room for what their owner puts after them', () => {
    const wrapper = mountChips({ filter: { v: 1 } }, { default: '<li class="after">All</li>' })
    expect(wrapper.find('ul > .after').exists()).toBe(true)
  })
})
