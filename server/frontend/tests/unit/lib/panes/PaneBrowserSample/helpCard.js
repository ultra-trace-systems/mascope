// The help popover renders a card's message with v-html. Render the message a
// pane registered the same way, so a test reads what a user would see.
export const MARKUP_NAME = '<b>bold</b><img src="x">'

export function renderedHelp(rightSpy) {
  const [message] = rightSpy.mock.calls.at(-1)
  const card = document.createElement('div')
  card.innerHTML = message
  return card
}
