/**
 * The keys a table lets through to the handler PrimeVue puts on a focused row,
 * which cancels those it has no use for: the menu key and Shift+F10 must not
 * be among them, or the browser opens no menu for the row.
 *
 * @param {Element} table the mounted table, whose own key handlers are read
 * @returns {string[]} of the keys pressed, the ones the row's handler got
 */
export function keysReachingRow(table) {
  const row = document.createElement('tr')
  const reached = []
  row.addEventListener('keydown', (event) => reached.push(event.key))
  table.appendChild(row)
  for (const init of [
    { key: 'ContextMenu' },
    { key: 'F10', shiftKey: true },
    { key: 'F10' },
    { key: 'ArrowDown' }
  ]) {
    row.dispatchEvent(new KeyboardEvent('keydown', { ...init, bubbles: true, cancelable: true }))
  }
  row.remove()
  return reached
}
