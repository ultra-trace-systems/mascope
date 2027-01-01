/**
 * Where a context menu opens when no pointer says where: from a "..." button,
 * or from the keyboard. PrimeVue's ContextMenu opens at its event's point, so
 * each makes an event with the point in it.
 */

/**
 * A contextmenu event at a point of the page that is no pointer's.
 *
 * @param {number} clientX
 * @param {number} clientY
 * @returns {MouseEvent}
 */
export const menuEventAt = (clientX, clientY) =>
  new MouseEvent('contextmenu', { clientX, clientY, cancelable: true })

/**
 * An event that opens a menu right under an element, at its left edge: what a
 * "..." button hands the menu it opens.
 *
 * @param {Element} element
 * @returns {MouseEvent}
 */
export function menuEventUnder(element) {
  const box = element.getBoundingClientRect()
  return menuEventAt(box.left, box.bottom)
}

// How far right of the row's start its menu opens: past the selection edge.
const ROW_INSET = 24

/**
 * The event a table row's menu opens on. The menu key and Shift+F10 send the
 * contextmenu event to the focused row itself, at a point the browser picks:
 * on a row wider than its pane, or scrolled sideways, that can be out of
 * sight. Such a menu opens under the row, inside what of it shows. A right
 * click always lands on a cell, and keeps its own point.
 *
 * @param {MouseEvent} event the row's contextmenu event
 * @returns {MouseEvent}
 */
export function rowMenuEvent(event) {
  const row = event?.target
  if (row?.tagName !== 'TR') return event
  // The browser's own menu opens on the event itself.
  event.preventDefault()
  const box = row.getBoundingClientRect()
  const pane = row.closest('.p-datatable-table-container')?.getBoundingClientRect()
  return menuEventAt(Math.max(box.left, pane?.left ?? box.left) + ROW_INSET, box.bottom)
}

/**
 * A table's capturing keydown handler: lets the menu key and Shift+F10 on a
 * focused row through to the browser, which then sends the row's contextmenu
 * event. PrimeVue's DataTable cancels every key on a selectable row that it
 * has no use for, and a cancelled key opens no menu.
 *
 * @param {KeyboardEvent} event
 */
export function passMenuKey(event) {
  const menuKey = event.key === 'ContextMenu' || (event.key === 'F10' && event.shiftKey)
  if (menuKey && event.target?.tagName === 'TR') event.stopPropagation()
}
