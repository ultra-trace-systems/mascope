// Shared acquisition metadata, as a batch shows it beside its annotations.
//
// Acquisition metadata is written on the raw file and every sample of the
// file, in every batch, reads it through (docs/dev/
// sample_filters_and_metadata.md, section 4.4). The sample list carries each
// sample's effective values (`acquisition_metadata`: registry field key ->
// value); the registry (`app.data.metadataField`) says each field's type. These
// helpers turn the two into typed columns, a cell's text, an edit's request
// body and the overview chart's axis.

/** The column kind of a shared field, beside `standard` and `custom`. */
export const METADATA_KIND = 'metadata'

/** The sample's key that holds its effective acquisition metadata. */
export const METADATA_FIELD = 'acquisition_metadata'

const PREFIX = `${METADATA_FIELD}.`

/**
 * A shared field's column field: the path to its value in a sample, which
 * PrimeVue resolves for sorting, and which no sample attribute can take.
 *
 * @param {string} key The registry field's key.
 * @returns {string}
 */
export const metadataColumnField = (key) => `${PREFIX}${key}`

/** The registry key of a shared field's column field. */
export const metadataKeyOf = (field) =>
  field.startsWith(PREFIX) ? field.slice(PREFIX.length) : field

/**
 * The label a shared field's column carries: its registry label, and its unit.
 *
 * @param {object} field A registry field.
 * @returns {string}
 */
export const metadataLabel = (field) =>
  field.unit ? `${field.label} (${field.unit})` : field.label

/**
 * The shared fields a batch can show as columns: every field of the registry
 * that is not retired, and a retired one a sample still carries a value of.
 * A key a sample carries that the registry lacks is shown as text.
 *
 * @param {object[]} fields The registry's fields.
 * @param {object[]} samples The batch's samples.
 * @returns {{field: string, kind: string, key: string, label: string, type: string}[]}
 *   In the registry's order, then the unknown keys.
 */
export function metadataColumns(fields, samples) {
  const carried = new Set(
    (samples ?? []).flatMap((sample) => Object.keys(sample?.[METADATA_FIELD] ?? {}))
  )
  const known = new Set()
  const columns = []
  for (const field of fields ?? []) {
    known.add(field.key)
    if (field.retired && !carried.has(field.key)) continue
    columns.push({
      field: metadataColumnField(field.key),
      kind: METADATA_KIND,
      key: field.key,
      label: metadataLabel(field),
      type: field.type
    })
  }
  for (const key of [...carried].filter((key) => !known.has(key)).sort()) {
    columns.push({
      field: metadataColumnField(key),
      kind: METADATA_KIND,
      key,
      label: key,
      type: 'text'
    })
  }
  return columns
}

const pad = (n) => String(n).padStart(2, '0')

/**
 * A stored instant as a person reads it, in UTC: the value is one instant
 * wherever the reader is.
 *
 * @param {string} value An ISO 8601 instant.
 * @returns {string} `YYYY-MM-DD HH:MM UTC`, with seconds where it has any;
 *   the value as it is where it is no date.
 */
export function formatInstant(value) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return String(value)
  const day = `${date.getUTCFullYear()}-${pad(date.getUTCMonth() + 1)}-${pad(date.getUTCDate())}`
  const seconds = date.getUTCSeconds() ? `:${pad(date.getUTCSeconds())}` : ''
  return `${day} ${pad(date.getUTCHours())}:${pad(date.getUTCMinutes())}${seconds} UTC`
}

/**
 * A value as its cell shows it.
 *
 * @param {string} type The registry field's type.
 * @param {*} value The effective value.
 * @returns {string} Empty where the sample has none.
 */
export function formatMetadataValue(type, value) {
  if (value === null || value === undefined) return ''
  if (type === 'datetime') return formatInstant(value)
  if (Array.isArray(value)) return value.join(', ')
  return String(value)
}

/**
 * The value a cell's editor starts from.
 *
 * @param {object} field A registry field.
 * @param {*} value The effective value.
 * @returns {*} An array for a tags field with allowed values (the picker's),
 *   a number for a number field, and text for the rest.
 */
export function editorValue(field, value) {
  if (field.type === 'tags' && field.allowed_values?.length) return value ?? []
  if (field.type === 'number') return value ?? null
  if (field.type === 'datetime') return value ? formatInstant(value).replace(/ UTC$/, '') : ''
  return formatMetadataValue(field.type, value)
}

/**
 * The write an edited cell makes on its file: the value set, or the field
 * unset when the editor was emptied, so that it inherits again.
 *
 * @param {object} field A registry field.
 * @param {*} input What the editor holds.
 * @returns {{values?: object, unset?: string[], error?: string}} The request
 *   body, or why the input is not a value of the field. A datetime with no
 *   offset is taken as UTC, as the cell shows it; the server checks the rest.
 */
export function metadataWrite(field, input) {
  const unset = { unset: [field.key] }
  const set = (value) => ({ values: { [field.key]: value } })
  if (input === null || input === undefined) return unset
  if (field.type === 'number') {
    if (typeof input === 'string' && !input.trim()) return unset
    const number = Number(input)
    return Number.isFinite(number) ? set(number) : { error: `${field.label} takes a number.` }
  }
  if (field.type === 'tags') {
    const tags = Array.isArray(input)
      ? input
      : String(input)
          .split(',')
          .map((tag) => tag.trim())
          .filter(Boolean)
    return tags.length ? set([...new Set(tags)]) : unset
  }
  const text = String(input).trim()
  if (!text) return unset
  if (field.type === 'datetime') {
    const iso = text.replace(' ', 'T')
    return Number.isNaN(new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`).getTime())
      ? { error: `${field.label} takes a date and time, such as 2026-06-01 12:00.` }
      : set(iso)
  }
  return set(text)
}

/**
 * The overview chart's axis type for a shared field: numbers on a linear
 * axis, instants on a date axis, the rest as categories.
 *
 * @param {string} type The registry field's type.
 * @returns {'linear'|'date'|'category'}
 */
export const metadataAxis = (type) =>
  type === 'number' ? 'linear' : type === 'datetime' ? 'date' : 'category'

/**
 * A sample's value of a shared field as the overview chart plots it.
 *
 * @param {object} sample
 * @param {string} key The registry field's key.
 * @returns {*} The value, tags joined; null where the sample has none.
 */
export function metadataXValue(sample, key) {
  const value = sample?.[METADATA_FIELD]?.[key]
  if (value === null || value === undefined) return null
  return Array.isArray(value) ? value.join(', ') : value
}
