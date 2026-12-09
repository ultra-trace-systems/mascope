import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'

import BaseMatchTag from '@/lib/base/BaseMatchTag.vue'

// The chip of a target match's score. Its colour is its category's: the
// probable match is the best result there is and reads green, never as an
// alarm; nothing is faded by default; a match of an alarming collection is the
// one chip drawn emphasised.

const mountTag = (props) =>
  mount(BaseMatchTag, {
    props: { matchScore: 0.9, ...props },
    global: {
      stubs: {
        Tag: {
          props: ['value', 'severity'],
          template: '<span class="tag" :data-severity="severity">{{ value }}</span>'
        }
      },
      directives: { tooltip: {} }
    }
  })

const tag = (wrapper) => wrapper.find('.tag')

describe('BaseMatchTag severity', () => {
  it.each([
    [2, 'success'],
    [1, 'warn'],
    [0, 'secondary']
  ])('category %i reads %s', (matchCategory, severity) => {
    const wrapper = mountTag({ matchCategory })
    expect(tag(wrapper).attributes('data-severity')).toBe(severity)
  })

  it('draws no chip faded', () => {
    for (const matchCategory of [0, 1, 2]) {
      const classes = tag(mountTag({ matchCategory })).classes()
      expect(classes).not.toContain('pale')
      expect(classes).not.toContain('match-alarming')
    }
  })

  it('emphasises an alarming match without turning it red', () => {
    for (const [matchCategory, severity] of [
      [2, 'success'],
      [1, 'warn'],
      [0, 'secondary']
    ]) {
      const el = tag(mountTag({ matchCategory, alarming: true }))
      expect(el.classes()).toContain('match-alarming')
      expect(el.attributes('data-severity')).toBe(severity)
    }
  })

  it('shows the score as a percentage', () => {
    expect(tag(mountTag({ matchScore: 0.8123, matchCategory: 2 })).text()).toBe('81.23%')
  })
})
