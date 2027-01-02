import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'

import LedgerIonText from '@/lib/ledger/LedgerIonText.vue'

const mountText = (text) =>
  mount(LedgerIonText, {
    props: { text },
    global: {
      directives: {
        tooltip: {
          mounted: (el, binding) => el.setAttribute('data-tooltip', String(binding.value))
        }
      }
    }
  })

// The Ion cell's text in two parts, so that a narrow ledger cuts the head and
// keeps the tail: an adduct and a charge stand at an ion's end (MAS-2018).
describe('LedgerIonText', () => {
  it.each([
    ['[M+CH4N2O+H]+', '[M+CH4N', '2O+H]+'],
    ['C11H35N2O6Si5+', 'C11H35N2', 'O6Si5+'],
    ['[13C][81Br]C5H14O3-', '[13C][81Br]C5', 'H14O3-']
  ])('keeps the last six characters of %s apart', (text, head, tail) => {
    const wrapper = mountText(text)
    expect(wrapper.find('.ion-head').text()).toBe(head)
    expect(wrapper.find('.ion-tail').text()).toBe(tail)
    // Nothing between the parts: a reader, and a copy, get the ion itself.
    expect(wrapper.element.textContent).toBe(text)
    expect(wrapper.attributes('data-tooltip')).toBe(text)
  })

  it('has no head to cut in a short ion', () => {
    const wrapper = mountText('[M+H]+')
    expect(wrapper.find('.ion-head').exists()).toBe(false)
    expect(wrapper.text()).toBe('[M+H]+')
  })

  it.each([[null], ['']])('draws nothing and hovers nothing for %j', (text) => {
    const wrapper = mountText(text)
    expect(wrapper.text()).toBe('')
    expect(wrapper.attributes('data-tooltip')).toBe('null')
  })

  // style.css sets the font on every element, so a part that did not take the
  // ion's own would leave the monospace face. jsdom compiles no CSS.
  it('gives both parts the font of the ion', () => {
    const source = readFileSync(
      join(import.meta.dirname, '../../../../src/lib/ledger/LedgerIonText.vue'),
      'utf8'
    )
    expect(source).toMatch(/\.ion-head,\s*\.ion-tail \{\s*font: inherit;/)
  })
})
