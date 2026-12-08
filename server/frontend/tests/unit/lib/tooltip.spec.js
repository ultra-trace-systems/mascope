import { describe, it, expect, afterEach } from 'vitest'
import { defineComponent, h, ref, nextTick, withDirectives } from 'vue'
import { mount } from '@vue/test-utils'
import PrimeVue from 'primevue/config'
import Tooltip, { givesTooltip } from '@/lib/tooltip.js'

// The wrapper around PrimeVue's own tooltip directive: what is asserted is
// what the real directive draws into the document.

let wrapper

// A button whose tooltip is whatever `tip` holds.
const open = (initial) => {
  const tip = ref(initial)
  const Host = defineComponent({
    setup: () => () => withDirectives(h('button', { type: 'button' }, 'Go'), [[Tooltip, tip.value]])
  })
  wrapper = mount(Host, { attachTo: document.body, global: { plugins: [PrimeVue] } })
  return tip
}

const button = () => wrapper.get('button').element

// The directive shows and hides on zero-delay timers.
const settle = async () => {
  await new Promise((resolve) => setTimeout(resolve, 0))
  await nextTick()
  await new Promise((resolve) => setTimeout(resolve, 0))
}
const tooltips = () =>
  [...document.body.querySelectorAll('[role="tooltip"]')].map((node) => node.textContent.trim())

const enter = () => button().dispatchEvent(new MouseEvent('mouseenter'))
const leave = () => button().dispatchEvent(new MouseEvent('mouseleave'))

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  document.body.innerHTML = ''
})

describe('the tooltip directive', () => {
  it.each([
    ['null', null],
    ['an empty string', ''],
    ['an object with an empty text', { value: '' }],
    ['an object with white space', { value: '  ' }],
    ['an object with no text', { value: null }]
  ])('draws nothing when the value turns %s while its show is queued', async (_, empty) => {
    const tip = open('Confirm the verdict')
    enter()
    tip.value = empty
    await nextTick()
    await settle()
    expect(tooltips()).toEqual([])
  })

  it('removes a tooltip already shown when its value turns empty', async () => {
    const tip = open('Confirm the verdict')
    enter()
    await settle()
    expect(tooltips()).toEqual(['Confirm the verdict'])
    tip.value = null
    await nextTick()
    await settle()
    expect(tooltips()).toEqual([])
  })

  it('shows the new text when the value changes to another while its show is queued', async () => {
    const tip = open('Confirm the verdict')
    enter()
    tip.value = 'Saving the verdict'
    await nextTick()
    await settle()
    expect(tooltips()).toEqual(['Saving the verdict'])
  })

  it('shows the new text of an object value after the change', async () => {
    const tip = open({ value: 'Confirm the verdict' })
    tip.value = { value: 'Saving the verdict' }
    await nextTick()
    enter()
    await settle()
    expect(tooltips()).toEqual(['Saving the verdict'])
  })

  it('shows and hides an unchanged value on hover, also after a re-render', async () => {
    const tip = open('Confirm the verdict')
    enter()
    await settle()
    expect(tooltips()).toEqual(['Confirm the verdict'])
    leave()
    await settle()
    expect(tooltips()).toEqual([])

    // An update that keeps the text: the events are bound again.
    tip.value = 'Confirm the verdict'
    wrapper.vm.$forceUpdate()
    await nextTick()
    enter()
    await settle()
    expect(tooltips()).toEqual(['Confirm the verdict'])
    leave()
    await settle()
    expect(tooltips()).toEqual([])
  })

  it('shows again once an emptied value is given text back', async () => {
    const tip = open('Confirm the verdict')
    enter()
    tip.value = null
    await nextTick()
    await settle()
    expect(tooltips()).toEqual([])

    tip.value = 'Saving the verdict'
    await nextTick()
    leave()
    enter()
    await settle()
    expect(tooltips()).toEqual(['Saving the verdict'])
  })
})

describe('givesTooltip', () => {
  it.each([
    ['text', true],
    [' ', true],
    ['', false],
    [null, false],
    [undefined, false],
    [false, false],
    [{ value: 'text' }, true],
    [{ value: 'text', disabled: true }, true],
    [{ value: ' ' }, false],
    [{ value: '' }, false],
    [{}, false]
  ])('reads %j as %s, as PrimeVue 4.5.4 does', (value, expected) => {
    expect(givesTooltip(value)).toBe(expected)
  })
})
