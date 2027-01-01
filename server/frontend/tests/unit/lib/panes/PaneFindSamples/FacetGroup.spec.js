import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'

import FacetGroup from '@/lib/panes/PaneFindSamples/FacetGroup.vue'

// One clause's values with their counts, each a toggle.

const row = (value, count = 1, on = false) => ({ value, count, on })
const mountGroup = (props = {}) =>
  mount(FacetGroup, {
    props: {
      clause: 'polarity',
      title: 'Polarity',
      rows: [row('+', 1204), row('-', 3, true), row(null, 0, true)],
      ...props
    }
  })
const values = (wrapper) => wrapper.findAll('button.value')

describe('a facet', () => {
  it('lists each value by name with its count, and says which are chosen', () => {
    const wrapper = mountGroup()

    expect(wrapper.find('h3').text()).toBe('Polarity')
    expect(values(wrapper).map((v) => v.find('.name').text())).toEqual([
      'Positive',
      'Negative',
      'No polarity'
    ])
    expect(values(wrapper).map((v) => v.find('.count').text())).toEqual(['1,204', '3', '0'])
    expect(values(wrapper)[0].find('.count').attributes('aria-label')).toBe('1,204 samples')
    expect(values(wrapper).map((v) => v.attributes('aria-pressed'))).toEqual([
      'false',
      'true',
      'true'
    ])
    expect(values(wrapper).map((v) => v.classes('none'))).toEqual([false, false, true])
  })

  it('names a value from the names it is given', () => {
    const names = { instrument: new Map([['orbi a', 'Orbi A']]), chemistry: new Map() }
    const wrapper = mountGroup({ clause: 'instrument', rows: [row('orbi a')], names })
    expect(values(wrapper)[0].find('.name').text()).toBe('Orbi A')
  })

  it('switches a value, null included', async () => {
    const wrapper = mountGroup()
    await values(wrapper)[0].trigger('click')
    await values(wrapper)[2].trigger('click')
    expect(wrapper.emitted('toggle')).toEqual([['+'], [null]])
  })

  describe('with many values', () => {
    const MANY = Array.from({ length: 12 }, (_, i) => row(`method ${i}`, 12 - i, i === 10))

    it('folds to the fullest and the ones chosen, and opens to all', async () => {
      const wrapper = mountGroup({ clause: 'method', rows: MANY })
      expect(values(wrapper)).toHaveLength(9)
      expect(values(wrapper).at(-1).find('.name').text()).toBe('method 10')

      const fold = wrapper.find('button.fold')
      expect(fold.text()).toBe('Show all 12')
      expect(fold.attributes('aria-expanded')).toBe('false')
      await fold.trigger('click')
      expect(values(wrapper)).toHaveLength(12)
      expect(fold.text()).toBe('Show fewer')
      expect(fold.attributes('aria-expanded')).toBe('true')
    })

    it('does not fold a list that fits', () => {
      const wrapper = mountGroup({ clause: 'method', rows: MANY.slice(0, 8) })
      expect(wrapper.find('button.fold').exists()).toBe(false)
      expect(values(wrapper)).toHaveLength(8)
    })
  })
})
