// Counts the font-size and spacing literals left in the frontend's styles.
//
// The type and spacing tokens (`--text-*`, `--space-*` in src/style.css) are
// what a new size or spacing uses. The literals that predate them move onto a
// token as their files are touched (docs/dev/frontend_design_system.md,
// sections 1 and 4), and tests/unit/style-literals.spec.js holds every file's
// count to its entry in tests/unit/style-literals.baseline.json, so the counts
// can only fall. A font-size literal under the scale's 11px floor fails that
// spec whatever its file's count (`belowFloor`).
//
//   node scripts/style-literals.js           print the totals
//   node scripts/style-literals.js --write   rewrite the baseline from the count
//                                            (npm run style:baseline); refuses
//                                            when either total would rise

import { existsSync, readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join, relative, sep } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const ROOT = join(fileURLToPath(import.meta.url), '..', '..')
export const SRC = join(ROOT, 'src')
export const BASELINE = join(ROOT, 'tests', 'unit', 'style-literals.baseline.json')

/** The two kinds counted, as the baseline's keys. */
export const KINDS = ['font_size', 'spacing']

const SIDES = ['top', 'right', 'bottom', 'left', 'inline', 'block']
const LOGICAL = ['inline-start', 'inline-end', 'block-start', 'block-end']
const SPACING_PROPERTIES = new Set([
  ...['margin', 'padding'].flatMap((p) => [p, ...[...SIDES, ...LOGICAL].map((s) => `${p}-${s}`)]),
  'gap',
  'row-gap',
  'column-gap'
])

/** Every file under `dir` that can carry CSS. */
export function styleSources(dir = SRC) {
  const found = []
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name)
    if (entry.isDirectory()) found.push(...styleSources(path))
    else if (/\.(vue|css)$/.test(entry.name)) found.push(path)
  }
  return found.sort()
}

/**
 * The index of the next `<script` start tag in `lower` from `from`, or -1. The
 * tag name must end there (whitespace, `>` or `/` follows), so a component
 * such as `<ScriptPane>` or `<script-pane>` opens no block.
 */
function nextScriptTag(lower, from) {
  for (let at = lower.indexOf('<script', from); at !== -1; at = lower.indexOf('<script', at + 1)) {
    const after = lower.charAt(at + '<script'.length)
    if (after === '>' || after === '/' || /\s/.test(after)) return at
  }
  return -1
}

/**
 * `source` with every `<script>` block removed, up to the `>` that closes its
 * end tag. A scan rather than a pattern, so `</script >` ends a block too;
 * an unclosed block runs to the end of the file.
 */
function withoutScripts(source) {
  const lower = source.toLowerCase()
  let kept = ''
  let from = 0
  for (let start = nextScriptTag(lower, from); start !== -1; start = nextScriptTag(lower, from)) {
    kept += source.slice(from, start)
    const end = lower.indexOf('</script', start)
    const close = end === -1 ? -1 : lower.indexOf('>', end)
    from = close === -1 ? source.length : close + 1
  }
  return kept + source.slice(from)
}

/**
 * The text of `source` that is CSS syntax: CSS comments removed, and in a
 * `.vue` file the `<script>` blocks and the bound attributes (`:style`,
 * `v-bind:style`, ...) removed too, since what they hold is JavaScript.
 */
function cssText(source, isVue) {
  let text = source
  if (isVue) {
    text = withoutScripts(text)
    text = text.replace(/(?:\s)(?::|v-bind:)[\w.-]+\s*=\s*("[^"]*"|'[^']*')/g, ' ')
  }
  return text.replace(/\/\*[\s\S]*?\*\//g, '')
}

/** Each declaration in `text` as { property, value }, lower-cased property. */
function declarations(text) {
  const found = []
  // A property name that does not continue another name, so `--x-font-size`
  // is not `font-size`; the value runs to `;`, a brace, or the quote that
  // closes an inline style attribute.
  const pattern = /(?<![\w-])([a-zA-Z][\w-]*)\s*:\s*([^;{}"']*)/g
  for (const match of text.matchAll(pattern)) {
    found.push({ property: match[1].toLowerCase(), value: match[2].trim() })
  }
  return found
}

const KEYWORDS = new Set(['inherit', 'initial', 'unset'])
const LENGTH = /(?<![\w.-])-?(?:\d+\.?\d*|\.\d+)(?:px|rem|em)(?![\w-])/i

/** True for a font-size value that is a literal: no token, not a keyword. */
export function isFontSizeLiteral(value) {
  const v = value.replace(/!important\s*$/i, '').trim()
  if (!v) return false
  return !v.includes('var(') && !KEYWORDS.has(v.toLowerCase())
}

/** The base every rem is of (`html` in src/style.css), and the smallest text. */
export const BASE_PX = 13
export const FLOOR_PX = 11

// A length's pixels per unit, and the keywords' sizes. What is relative to the
// parent (`em`, `%`, `smaller`) is read on the base, the size it has where
// nothing around it is smaller.
const UNIT_PX = { px: 1, pt: 4 / 3, rem: BASE_PX, em: BASE_PX, '%': BASE_PX / 100 }
const KEYWORD_PX = { 'xx-small': 9, 'x-small': 10, smaller: BASE_PX / 1.2 }

/**
 * The size in pixels of a font-size literal, or null for what this does not
 * read: a token, a keyword above the floor, an expression.
 */
export function fontSizePx(value) {
  const v = value
    .replace(/!important\s*$/i, '')
    .trim()
    .toLowerCase()
  if (Object.hasOwn(KEYWORD_PX, v)) return KEYWORD_PX[v]
  const length = v.match(/^(\d+\.?\d*|\.\d+)(px|pt|rem|em|%)$/)
  return length ? Number(length[1]) * UNIT_PX[length[2]] : null
}

/** The font-size literals of one file's text that are under the floor. */
export function belowFloor(source, { isVue = false } = {}) {
  return declarations(cssText(source, isVue))
    .filter(({ property, value }) => property === 'font-size' && fontSizePx(value) !== null)
    .filter(({ value }) => fontSizePx(value) < FLOOR_PX)
    .map(({ value }) => value)
}

/** Every font-size literal under the floor below `dir`, as { path, value }. */
export function treeBelowFloor(dir = SRC) {
  return styleSources(dir).flatMap((path) =>
    belowFloor(readFileSync(path, 'utf8'), { isVue: path.endsWith('.vue') }).map((value) => ({
      path: relative(dir, path).split(sep).join('/'),
      value
    }))
  )
}

/** True for a spacing value that holds a px, rem or em length. */
export function isSpacingLiteral(value) {
  // The lookbehind keeps the digits of a custom property's name, such as
  // `--space-2`, from reading as a length.
  return LENGTH.test(value)
}

/**
 * The literals in one file's text: { font_size, spacing }. `isVue` drops the
 * JavaScript a single-file component carries.
 */
export function countLiterals(source, { isVue = false } = {}) {
  const counts = { font_size: 0, spacing: 0 }
  for (const { property, value } of declarations(cssText(source, isVue))) {
    if (property === 'font-size' && isFontSizeLiteral(value)) counts.font_size++
    else if (SPACING_PROPERTIES.has(property) && isSpacingLiteral(value)) counts.spacing++
  }
  return counts
}

/**
 * The count of every file under `dir`, in the baseline's shape: per kind, the
 * files with at least one literal, keyed by their path under `dir` with
 * forward slashes, sorted.
 */
export function countTree(dir = SRC) {
  const counts = Object.fromEntries(KINDS.map((k) => [k, {}]))
  for (const path of styleSources(dir)) {
    const key = relative(dir, path).split(sep).join('/')
    const found = countLiterals(readFileSync(path, 'utf8'), { isVue: path.endsWith('.vue') })
    for (const kind of KINDS) if (found[kind] > 0) counts[kind][key] = found[kind]
  }
  return counts
}

function sortCounts(counts) {
  return Object.fromEntries(
    KINDS.map((kind) => [
      kind,
      Object.fromEntries(
        Object.entries(counts[kind] ?? {}).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
      )
    ])
  )
}

/** Per kind, the sum of a count or a baseline. */
export function totals(counts) {
  return Object.fromEntries(
    KINDS.map((kind) => [kind, Object.values(counts[kind] ?? {}).reduce((a, b) => a + b, 0)])
  )
}

/**
 * Every file whose count differs from its entry, as { kind, path, count,
 * entry }: a file above or below its entry, a file with literals and no entry
 * (entry 0), and an entry for a file that has none or is gone (count 0).
 */
export function compareToBaseline(counts, baseline) {
  const differences = []
  for (const kind of KINDS) {
    const have = counts[kind] ?? {}
    const want = baseline[kind] ?? {}
    const paths = [...new Set([...Object.keys(have), ...Object.keys(want)])].sort()
    for (const path of paths) {
      const count = have[path] ?? 0
      const entry = want[path] ?? 0
      if (count !== entry) differences.push({ kind, path, count, entry })
    }
  }
  return differences
}

/**
 * Whether the baseline may be rewritten from `counts`: { ok, before, after,
 * rises }. A rise of either total refuses; a move between files, with the
 * totals unchanged, and a fall are accepted. No baseline (null) accepts.
 */
export function planBaseline(counts, baseline) {
  const after = totals(counts)
  if (!baseline) return { ok: true, before: null, after, rises: [] }
  const before = totals(baseline)
  const rises = KINDS.filter((kind) => after[kind] > before[kind])
  return { ok: rises.length === 0, before, after, rises }
}

/** The baseline file's text: sorted, one file per line. */
export function formatBaseline(counts) {
  return JSON.stringify(sortCounts(counts), null, 2) + '\n'
}

export function readBaseline(path = BASELINE) {
  return existsSync(path) ? JSON.parse(readFileSync(path, 'utf8')) : null
}

function main(argv) {
  const counts = countTree()
  const now = totals(counts)
  const files = (kind) => Object.keys(counts[kind]).length
  const summary = KINDS.map((k) => `${k} ${now[k]} in ${files(k)} files`).join(', ')
  if (!argv.includes('--write')) {
    console.log(summary)
    return 0
  }
  const plan = planBaseline(counts, readBaseline())
  if (!plan.ok) {
    for (const kind of plan.rises) {
      console.error(
        `${kind}: the total would rise from ${plan.before[kind]} to ${plan.after[kind]}.`
      )
    }
    console.error(
      'Refused, nothing written. A new size or spacing uses a token ' +
        '(docs/dev/frontend_design_system.md, sections 1 and 4); one no token covers ' +
        'is a line in that note first (section 11).'
    )
    return 1
  }
  writeFileSync(BASELINE, formatBaseline(counts))
  console.log(`Wrote ${relative(ROOT, BASELINE)}: ${summary}`)
  return 0
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  process.exit(main(process.argv.slice(2)))
}
