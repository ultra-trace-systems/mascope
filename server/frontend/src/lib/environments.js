// The environment registry, as the Environments pane reads and writes it.
// The server holds the rules (`/api/environments`); these helpers word an
// environment for the table and turn the pane's form into a request body.

/** A key as the server takes one: lower-case words of letters and digits joined by hyphens. */
export const KEY_PATTERN = /^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$/

/**
 * Suggest a key from a label: what a person typed, in the key's alphabet.
 *
 * @param {string} label
 * @returns {string}
 */
export const keyFromLabel = (label) =>
  (label ?? '')
    .toLowerCase()
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^[^a-z]+/, '')
    .slice(0, 64)
    .replace(/-+$/, '')

/** A form for a new environment, or for changing `environment`. */
export const environmentForm = (environment = null) => ({
  key: environment?.key ?? '',
  label: environment?.label ?? '',
  chemistryContext: environment?.chemistry_context ?? null,
  regimes: [...(environment?.regimes ?? [])]
})

/**
 * The request body for the form: every attribute when creating an
 * environment, only what changed when changing `original`. The regimes keep
 * the order the vocabulary lists them in, so ticking the same ones again is
 * no change.
 *
 * @param {object} form The pane's form (`environmentForm`).
 * @param {object|null} original The environment being changed, or null for a new one.
 * @param {string[]} order The regime keys in the vocabulary's order.
 * @returns {object}
 */
export const environmentBody = (form, original = null, order = []) => {
  const rank = (key) => {
    const at = order.indexOf(key)
    return at < 0 ? order.length : at
  }
  const body = {
    label: form.label.trim(),
    chemistry_context: form.chemistryContext || null,
    regimes: [...form.regimes].sort((a, b) => rank(a) - rank(b))
  }
  if (!original) return { key: form.key.trim(), ...body }
  const same = (name, value) => {
    const before = original[name] ?? null
    if (name === 'regimes')
      return JSON.stringify([...value].sort()) === JSON.stringify([...(before ?? [])].sort())
    return JSON.stringify(value) === JSON.stringify(before)
  }
  return Object.fromEntries(Object.entries(body).filter(([name, value]) => !same(name, value)))
}

/**
 * What a form still lacks before it can be saved, or null when nothing.
 * The server checks the same and more; this keeps an obvious gap from a
 * round trip.
 *
 * @param {object} form
 * @param {boolean} creating
 * @returns {string|null}
 */
export const formProblem = (form, creating) => {
  if (creating && !KEY_PATTERN.test(form.key.trim()))
    return 'The key is lower-case words of letters and digits joined by hyphens, a letter first.'
  if (!form.label.trim()) return 'An environment needs a label.'
  return null
}
