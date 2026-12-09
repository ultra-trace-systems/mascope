import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import PrimeVue from 'primevue/config'

import BaseMatchTag from '@/lib/base/BaseMatchTag.vue'
import { ALARM_TEXT } from '@/lib/matchCategories'

// The chip of a target match's score. Its colour is its category's and says how
// confident the match is, alarm or not: the probable match reads green, as an
// assigned peak does; nothing is faded by default. An alarm is a mark of its
// own, a red siren, on a match the server flagged alarming at or above the
// possible threshold.

const recordTooltip = (el, binding) => {
  el.dataset.tooltip = binding.value ?? ''
}

const mountTag = (props) =>
  mount(BaseMatchTag, {
    props: { matchScore: 0.9, ...props },
    global: {
      stubs: {
        Tag: {
          props: ['value', 'severity'],
          template:
            '<span class="tag" :data-severity="severity"><slot name="icon" />{{ value }}</span>'
        }
      },
      directives: { tooltip: { mounted: recordTooltip, updated: recordTooltip } }
    }
  })

const tag = (wrapper) => wrapper.find('.tag')
const mark = (wrapper) => wrapper.find('.match-alarm-icon')

describe('BaseMatchTag severity', () => {
  it.each([
    [2, 'success'],
    [1, 'warn'],
    [0, 'secondary']
  ])('category %i reads %s', (matchCategory, severity) => {
    const wrapper = mountTag({ matchCategory })
    expect(tag(wrapper).attributes('data-severity')).toBe(severity)
  })

  it('draws no chip faded and no chip bold', () => {
    for (const matchCategory of [0, 1, 2]) {
      for (const alarming of [false, true]) {
        const classes = tag(mountTag({ matchCategory, alarming })).classes()
        expect(classes).not.toContain('pale')
        expect(classes).not.toContain('match-alarming')
      }
    }
  })

  it('shows the score as a percentage', () => {
    expect(tag(mountTag({ matchScore: 0.8123, matchCategory: 2 })).text()).toBe('81.23%')
  })
})

describe('BaseMatchTag alarm', () => {
  it.each([
    [2, 'success'],
    [1, 'warn']
  ])('marks an alarming category-%i match and keeps its colour, %s', (matchCategory, severity) => {
    const wrapper = mountTag({ matchCategory, alarming: true })
    expect(mark(wrapper).exists()).toBe(true)
    expect(mark(wrapper).attributes('aria-label')).toBe('Alarm')
    expect(mark(wrapper).classes()).toContain('ph-siren')
    expect(tag(wrapper).attributes('data-severity')).toBe(severity)
  })

  it('marks nothing below the possible threshold: nothing was found', () => {
    const wrapper = mountTag({ matchCategory: 0, alarming: true })
    expect(mark(wrapper).exists()).toBe(false)
    expect(tag(wrapper).attributes('data-severity')).toBe('secondary')
  })

  it('marks no match the server did not flag alarming', () => {
    for (const matchCategory of [0, 1, 2]) {
      expect(mark(mountTag({ matchCategory })).exists()).toBe(false)
      expect(mark(mountTag({ matchCategory, alarming: false })).exists()).toBe(false)
    }
  })

  it('says it is an alarm on hover, ahead of the caller text', () => {
    const wrapper = mountTag({ matchCategory: 2, alarming: true, tooltip: 'Peak intensity: 5' })
    expect(tag(wrapper).attributes('data-tooltip')).toBe(`${ALARM_TEXT}. Peak intensity: 5`)
    expect(tag(mountTag({ matchCategory: 2, alarming: true })).attributes('data-tooltip')).toBe(
      ALARM_TEXT
    )
  })

  it('leaves the caller text alone without an alarm', () => {
    const wrapper = mountTag({ matchCategory: 2, tooltip: 'Peak intensity: 5' })
    expect(tag(wrapper).attributes('data-tooltip')).toBe('Peak intensity: 5')
  })
})

// The cases above stub the Tag; this one draws PrimeVue's own, so a Tag whose
// icon slot changed could not leave the mark unrendered with the tests green.
describe('BaseMatchTag with PrimeVue Tag', () => {
  it('draws the alarm mark as the chip icon', () => {
    const wrapper = mount(BaseMatchTag, {
      props: { matchScore: 0.9, matchCategory: 2, alarming: true },
      global: { plugins: [PrimeVue], directives: { tooltip: {} } }
    })
    expect(wrapper.find('.p-tag .match-alarm-icon.ph-siren').exists()).toBe(true)
    expect(wrapper.find('.p-tag-label').text()).toBe('90.00%')
  })
})
