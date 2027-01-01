import { describe, it, expect, afterEach } from 'vitest'

import { menuEventUnder, passMenuKey, rowMenuEvent } from '@/lib/menuEvent'

import { keysReachingRow } from './menuKeys'

// Where a menu opens when no pointer says where.

const box = (element, rect) => {
  element.getBoundingClientRect = () => rect
  return element
}
const at = ({ clientX, clientY }) => [clientX, clientY]

afterEach(() => (document.body.innerHTML = ''))

describe('the event of a "..." button', () => {
  it('is right under it, and can be cancelled as a right-click is', () => {
    const event = menuEventUnder(
      box(document.createElement('button'), { left: 30, bottom: 50, right: 52, top: 28 })
    )
    expect(event.type).toBe('contextmenu')
    expect(at(event)).toEqual([30, 50])
    expect(event.cancelable).toBe(true)
  })
})

describe('the event of a table row', () => {
  const mount = (rowBox, paneBox) => {
    document.body.innerHTML =
      '<div class="p-datatable-table-container"><table><tbody><tr><td>x</td></tr></tbody></table></div>'
    box(document.querySelector('div'), paneBox)
    return box(document.querySelector('tr'), rowBox)
  }
  // As the browser sends it: to the focused row, at a point of its own.
  const fire = (element) => {
    let sent
    let given
    document.body.addEventListener(
      'contextmenu',
      (event) => {
        sent = event
        given = rowMenuEvent(event)
      },
      { once: true }
    )
    element.dispatchEvent(
      new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 5, clientY: 900 })
    )
    return { sent, given }
  }

  it('from the menu key or Shift+F10 is under the row', () => {
    const { sent, given } = fire(mount({ left: 10, bottom: 80 }, { left: 10 }))
    expect(at(given)).toEqual([34, 80])
    // The browser's own menu opens on the event it sent.
    expect(sent.defaultPrevented).toBe(true)
  })

  it('stays inside what shows of a row scrolled sideways', () => {
    const { given } = fire(mount({ left: -300, bottom: 80 }, { left: 10 }))
    expect(at(given)).toEqual([34, 80])
  })

  it('from a right-click on a cell is its own', () => {
    mount({ left: 10, bottom: 80 }, { left: 10 })
    const { sent, given } = fire(document.querySelector('td'))
    expect(given).toBe(sent)
    expect(sent.defaultPrevented).toBe(false)
  })
})

// The row's own handler, PrimeVue's, would cancel the key, and a cancelled key
// sends no contextmenu event.
describe('the menu keys on a table row', () => {
  const table = () => {
    const element = document.createElement('table')
    element.addEventListener('keydown', passMenuKey, true)
    return element
  }

  it('are kept from the row, and no other key is', () => {
    expect(keysReachingRow(table())).toEqual(['F10', 'ArrowDown'])
  })

  it('reach a control inside the row, and are not cancelled', () => {
    const element = table()
    element.innerHTML = '<tbody><tr><td><input /></td></tr></tbody>'
    const input = element.querySelector('input')
    let got = null
    input.addEventListener('keydown', (event) => (got = event))
    input.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'ContextMenu', bubbles: true, cancelable: true })
    )
    expect(got).not.toBeNull()
    expect(got.defaultPrevented).toBe(false)
  })
})
