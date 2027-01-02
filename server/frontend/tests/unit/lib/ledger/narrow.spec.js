import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import { hiddenAt, outOfSightAt, parseNarrowRules, styleAt } from './narrowRules.js'

// The ledger at narrow widths (docs/dev/assignment_ledger_and_card.md, section
// 3.3): a container query drops the Level column, then the samples, then the
// batch's badges, then the intensity's bar, and the level's chips show in the
// Tier cell only where the Level column is gone. Others narrow instead of
// dropping: the tier chip's word goes from sight with the badges, and the
// Intensity column's minimum width with the bar. Under a lens, whose Channel
// or Step column takes room of its own, each step comes LENS px sooner, in the
// same order (MAS-1498). jsdom evaluates no container query, so these read the
// rules the ledger loads and work out what each width hides.

const source = (...path) =>
  readFileSync(join(import.meta.dirname, '..', '..', '..', '..', 'src', 'lib', ...path), 'utf8')
const LEDGER = source('ledger', 'AssignmentLedger.vue')
const TIER_TAG = source('base', 'BaseTierTag.vue')
const PROVISIONAL = source('base', 'BaseProvisionalMark.vue')
const SAMPLE_SCOPE = source('panes', 'PaneBrowserMatch', 'PaneBrowserAssignment.vue')
const BATCH_SCOPE = source('panes', 'PaneBrowserMatch', 'PaneBrowserBatchPeaks.vue')

// How much sooner each step comes under a lens: the channel lens's column,
// measured on the demo with its labels alone.
const LENS = 104
// Each step, by the width it comes at without a lens.
const BAR_STEP = 710
const STEPS = [
  ['.ledger .col-level', 1080],
  ['.ledger .col-samples', 980],
  ['.ledger .col-across', 900],
  ['.ledger .intensity-bar', BAR_STEP]
]
// The steps that narrow a cell and drop none: the tier's word goes from sight,
// the Ion cell's text is cut, and last the padding, the formula and a list's
// name give way (MAS-1791).
const WORD_STEP = 770
const ION_STEP = 670
const LAST_STEP = 600
// Either side of every step, with and without a lens: a rule holds from one
// step to the next, so these are all the widths that can differ.
const EDGES = [
  ...new Set(
    parseNarrowRules().flatMap(({ minWidth, maxWidth }) => {
      const at = minWidth ?? maxWidth
      return at == null ? [] : [at - 0.5, at, at + 0.5]
    })
  )
]
// The ledger's width in a window of 1280, 1600 and 1920 px, at the usual split.
const USUAL = [496.9, 524.8, 659.2]
const LEDGERS = [
  ['without a lens', false, 0],
  ['under a lens', true, LENS]
]
// The three longest loops make over 10,000 checks a test: under 2 s alone, and
// up to 9 s in a run of the whole suite on a slow machine, past the default 5 s.
const SLOW = { timeout: 20_000 }

describe('the narrow ledger', () => {
  // The rules apply only where the ledger loads them and names itself the
  // container they measure.
  it('is loaded by the ledger, which is the container it measures', () => {
    expect(LEDGER).toMatch(/^import '\.\/narrow\.css'$/m)
    expect(LEDGER).toMatch(/\.ledger \{[^}]*container: ledger \/ inline-size;/)
  })

  // A scoped rule weighs as much as `.ledger .x`, or more, and comes later in
  // the bundle, so one that sets a property of a class these rules set would
  // win at every width (the intensity's bar kept its display so). That holds
  // for the ledger's styles, the tier chip's and the provisional mark's,
  // whose words they hide, and the scopes', whose Ion text they cut.
  it.each([
    ['the ledger', LEDGER],
    ['the tier chip', TIER_TAG],
    ['the provisional mark', PROVISIONAL],
    ['the sample scope', SAMPLE_SCOPE],
    ['the batch scope', BATCH_SCOPE]
  ])("is not overridden by %s's own style of what it sets", (_, file) => {
    // A rule under :where() weighs nothing and is exempt: that is how the
    // ledger gives the bar its display.
    const style = file.slice(file.indexOf('<style')).replace(/\/\*[\s\S]*?\*\//g, '')
    for (const { selector, declarations } of parseNarrowRules()) {
      const cls = selector.split(' ').at(-1).replace('.', '\\.')
      for (const property of Object.keys(declarations)) {
        const own = new RegExp(
          `(^|\\})(?!\\s*:where\\()[^{}]*${cls}(?![\\w-])[^{}]*\\{[^}]*(^|[\\s;])${property}\\s*:`
        )
        expect(style, `${selector} ${property}`).not.toMatch(own)
      }
    }
  })

  // The minimum widths the narrow rules lower are theirs alone: an inline
  // style on the Column would hold against every query.
  it('leaves no inline minimum width on the Tier, Intensity and lens columns', () => {
    for (const cls of ['col-tier', 'col-intensity', 'col-lens']) {
      const column = LEDGER.match(new RegExp(`<Column[^>]*headerClass="${cls}"[^>]*>`))
      expect(column, cls).not.toBeNull()
      expect(column[0], cls).toContain(`bodyClass="${cls}"`)
      expect(column[0], cls).not.toMatch(/style=/)
    }
  })

  it('reads every rule it holds', () => {
    expect(parseNarrowRules()).toHaveLength(69)
  })

  // The rules for a ledger with no lens are as they were: a lens's rules are
  // its own (`.ledger.under-lens`), and the few a lens moves stand aside for it
  // (`.ledger:not(.under-lens)`).
  it("leaves a ledger without a lens to its rules, and a lens's to it", () => {
    for (const { selector } of parseNarrowRules()) {
      expect(selector).toMatch(/^\.ledger(\.under-lens|:not\(\.under-lens\))? \S/)
    }
  })

  it.each(LEDGERS)(
    'drops the Level column first, then the samples, then the badges, then the bar, %s',
    (_, lens) => {
      for (let width = 300; width <= 1600; width++) {
        // A lens's ledger takes the plain rule too where it holds: a cell once.
        const drops = [...new Set(hiddenAt(width, { lens }))].filter((selector) =>
          STEPS.some(([cell]) => cell === selector)
        )
        // Whatever the width, the dropped cells are the first steps.
        expect(drops, `at ${width} px`).toEqual(STEPS.slice(0, drops.length).map(([cell]) => cell))
      }
    }
  )

  // The steps' widths: today's without a lens, each LENS px sooner under one.
  it.each(LEDGERS)("drops each step's cells at its width %s", SLOW, (_, lens, sooner) => {
    for (const [cell, at] of STEPS) {
      for (let width = 300; width <= 1600; width += 0.5) {
        expect(hiddenAt(width, { lens }).includes(cell), `${cell} at ${width} px`).toBe(
          width <= at + sooner
        )
      }
    }
  })

  // The level moves rather than drops: its chips in the Tier cell are hidden
  // at exactly the widths that keep the Level column, and shown at exactly the
  // widths that drop it, so a row carries the level once at every width.
  it.each(LEDGERS)(
    'shows the level in the Tier cell exactly where the Level column is gone, %s',
    (_, lens) => {
      // In half pixels: a ledger's width is the splitter's, and fractional.
      for (let width = 300; width <= 1600; width += 0.5) {
        const hidden = hiddenAt(width, { lens })
        const column = hidden.includes('.ledger .col-level')
        const inTier = hidden.includes('.ledger .tier-level')
        expect(column !== inTier, `at ${width} px`).toBe(true)
      }
    }
  )

  it('keeps every cell at a wide width, and drops them in order as it narrows', () => {
    // The short labels, the Intensity header's and the provisional mark's,
    // are the things dropped at a wide width: their full words stand there.
    const short = '.ledger .intensity-label-short'
    const mark = '.ledger .provisional-short'
    expect(hiddenAt(1200)).toEqual(['.ledger .tier-level', short, mark])
    expect(hiddenAt(1081)).toEqual(['.ledger .tier-level', short, mark])
    expect(hiddenAt(1080)).toEqual([short, mark, '.ledger .col-level'])
    expect(hiddenAt(981)).toEqual([short, mark, '.ledger .col-level'])
    expect(hiddenAt(901)).toEqual([short, mark, '.ledger .col-level', '.ledger .col-samples'])
    expect(hiddenAt(750)).toEqual([
      short,
      '.ledger .col-level',
      '.ledger .col-samples',
      '.ledger .col-across'
    ])
    expect(hiddenAt(400)).toEqual([
      '.ledger .col-level',
      '.ledger .col-samples',
      '.ledger .col-across',
      '.ledger .intensity-bar',
      '.ledger .compound-listing .listing-source'
    ])
  })

  // The tier chip shows its dot alone after the badges are gone, at WORD_STEP and
  // below, and its word above. Taken from sight, not dropped: the word stays
  // the chip's accessible name. A role chip's word is no `tier-word`.
  it.each(LEDGERS)(
    "takes the tier's word from sight at its step and below, %s",
    (_, lens, sooner) => {
      const word = '.ledger .tier-cell .tier-word'
      for (let width = 300; width <= 1600; width++) {
        expect(outOfSightAt(width, { lens }).includes(word), `at ${width} px`).toBe(
          width <= WORD_STEP + sooner
        )
        expect(hiddenAt(width, { lens }), `at ${width} px`).not.toContain(word)
      }
    }
  )

  // A rule that clips an element from sight takes it out of the layout too:
  // the absolute 1 px box is what narrows the column, so a clip without it
  // hides the word and leaves the column as wide as before.
  it('takes every clipped element out of the layout as well as from sight', () => {
    const clipped = parseNarrowRules().filter((rule) => rule.declarations['clip-path'])
    expect(clipped.map((rule) => rule.selector)).toEqual([
      '.ledger .tier-cell .tier-word',
      '.ledger .col-tier .provisional-word',
      '.ledger .intensity-label',
      '.ledger.under-lens .tier-cell .tier-word',
      '.ledger.under-lens .col-tier .provisional-word',
      '.ledger.under-lens .intensity-label'
    ])
    for (const rule of clipped) {
      expect(rule.effect, rule.selector).toBe('sight')
      expect(rule.declarations, rule.selector).toMatchObject({
        position: 'absolute',
        width: '1px',
        height: '1px',
        overflow: 'hidden',
        'clip-path': 'inset(50%)'
      })
    }
  })

  // Hiding the word narrows nothing while the column holds its 7 rem: its
  // minimum gives way at the same width.
  it.each(
    LEDGERS.flatMap(([name, lens, sooner]) => [
      ['.ledger .col-tier', WORD_STEP + sooner, name, lens],
      ['.ledger .col-intensity', BAR_STEP + sooner, name, lens]
    ])
  )('lowers the minimum width of %s at %i px and below, %s', (selector, at, _, lens) => {
    for (let width = 300; width <= 1600; width++) {
      expect(styleAt(selector, 'min-width', width, { lens }), `at ${width} px`).toBe(
        width <= at ? '0' : '7rem'
      )
    }
  })

  // With its bar gone the Intensity header is no wider than its number: its
  // short label in sight, its full label taken from sight but kept as its
  // name, at exactly the widths that lower the column's minimum width.
  it.each(LEDGERS)(
    'shows the short Intensity label exactly where the full one leaves sight, %s',
    (_, lens, sooner) => {
      // In half pixels too: a ledger's width is fractional, and the two rules
      // must leave no width where both labels, or neither, are in sight.
      for (let width = 300; width <= 1600; width += 0.5) {
        const fullGone = outOfSightAt(width, { lens }).includes('.ledger .intensity-label')
        const shortShown = !hiddenAt(width, { lens }).includes('.ledger .intensity-label-short')
        expect(fullGone, `at ${width} px`).toBe(width <= BAR_STEP + sooner)
        expect(shortShown, `at ${width} px`).toBe(fullGone)
        expect(hiddenAt(width, { lens }), `at ${width} px`).not.toContain(
          '.ledger .intensity-label'
        )
      }
    }
  )

  // The Tier header's provisional mark shortens with the tier chips' words,
  // at WORD_STEP and below: its asterisk in sight, its word taken from sight but
  // kept as its name, so the header no longer holds the column wider than its
  // cells. The mark's hover explains it at every width.
  it.each(LEDGERS)(
    'shows the provisional mark short exactly where its word leaves sight, %s',
    (_, lens, sooner) => {
      for (let width = 300; width <= 1600; width += 0.5) {
        const wordGone = outOfSightAt(width, { lens }).includes(
          '.ledger .col-tier .provisional-word'
        )
        const shortShown = !hiddenAt(width, { lens }).includes('.ledger .provisional-short')
        expect(wordGone, `at ${width} px`).toBe(width <= WORD_STEP + sooner)
        expect(shortShown, `at ${width} px`).toBe(wordGone)
        expect(hiddenAt(width, { lens }), `at ${width} px`).not.toContain(
          '.ledger .col-tier .provisional-word'
        )
      }
    }
  )

  // The lens column: its 5 rem minimum and the note's 15 rem cap live here.
  // The note under a label that differs shortens to "differs" from the lens's
  // first step, before any cell drops, and with the bar the label is cut,
  // the column's minimum width gone with it. Without a lens neither changes.
  it.each(LEDGERS)('narrows the lens column only at its own steps, %s', SLOW, (_, lens) => {
    for (let width = 300; width <= 1600; width += 0.5) {
      const at = `at ${width} px`
      expect(styleAt('.ledger .lens-differs', 'max-width', width, { lens }), at).toBe(
        lens && width <= 1080 + LENS ? '3.8em' : '15rem'
      )
      expect(styleAt('.ledger .col-lens', 'min-width', width, { lens }), at).toBe(
        lens && width <= BAR_STEP + LENS ? '0' : '5rem'
      )
      const cut = lens && width <= BAR_STEP + LENS
      expect(styleAt('.ledger .lens-label', 'max-width', width, { lens }), at).toBe(
        cut ? '4.5rem' : undefined
      )
      expect(styleAt('.ledger .lens-label', 'text-overflow', width, { lens }), at).toBe(
        cut ? 'ellipsis' : undefined
      )
      expect(styleAt('.ledger .lens-label', 'overflow', width, { lens }), at).toBe(
        cut ? 'hidden' : undefined
      )
      expect(styleAt('.ledger .lens-label', 'display', width, { lens }), at).toBe(
        cut ? 'block' : undefined
      )
    }
  })

  // The Ion cell's text is cut from ION_STEP px down, to the column's own
  // 5 rem: the cell holds 4 rem, the column's minimum less its padding. It
  // narrows a cell and drops none, and the xN pill beside the text is styled
  // by no rule.
  it.each(LEDGERS)("cuts the Ion cell's text at its step, %s", SLOW, (_, lens, sooner) => {
    for (let width = 300; width <= 1600; width += 0.5) {
      const at = `at ${width} px`
      const cut = width <= ION_STEP + sooner
      expect(styleAt('.ledger .ion-cell', 'max-width', width, { lens }), at).toBe(
        cut ? '4rem' : undefined
      )
      expect(styleAt('.ledger .ion-cell', 'display', width, { lens }), at).toBe(
        cut ? 'inline-flex' : undefined
      )
      expect(styleAt('.ledger .ion-cell', 'align-items', width, { lens }), at).toBe(
        cut ? 'baseline' : undefined
      )
      expect(styleAt('.ledger .ion-text', 'text-overflow', width, { lens }), at).toBe(
        cut ? 'ellipsis' : undefined
      )
      expect(styleAt('.ledger .ion-text', 'overflow', width, { lens }), at).toBe(
        cut ? 'hidden' : undefined
      )
      expect(styleAt('.ledger .ion-text', 'min-width', width, { lens }), at).toBe(
        cut ? '0' : undefined
      )
      expect(hiddenAt(width, { lens }), at).not.toContain('.ledger .ion-text')
      expect(outOfSightAt(width, { lens }), at).not.toContain('.ledger .ion-text')
    }
    for (const { selector } of parseNarrowRules()) {
      expect(selector).not.toMatch(/channel-pill/)
    }
  })

  // The m/z, the Ion, the verdict and the actions column hold their width until the last
  // step, where each takes no more than its cells: the widths are here, and not
  // inline, so the step can lower them. The m/z's text takes the small size there.
  it.each(
    LEDGERS.flatMap(([name, lens, sooner]) => [
      ['col-mz', '5.5rem', name, lens, sooner],
      ['col-ion', '5rem', name, lens, sooner],
      ['col-verdict', '3rem', name, lens, sooner],
      ['col-actions', '5rem', name, lens, sooner]
    ])
  )('holds %s at %s down to the last step, %s', (cls, held, _, lens, sooner) => {
    for (const width of EDGES) {
      expect(styleAt(`.ledger .${cls}`, 'min-width', width, { lens }), `at ${width} px`).toBe(
        width <= LAST_STEP + sooner ? '0' : held
      )
    }
    const column = LEDGER.match(new RegExp(`<Column[^>]*headerClass="${cls}"[^>]*>`))
    expect(column[0]).toContain(`bodyClass="${cls}"`)
    expect(column[0]).not.toMatch(/width/)
  })

  it.each(LEDGERS)('sets the m/z at the small size at the last step, %s', (_, lens, sooner) => {
    for (const width of EDGES) {
      expect(
        styleAt('.ledger .p-datatable-tbody > tr > .col-mz', 'font-size', width, { lens }),
        `at ${width} px`
      ).toBe(width <= LAST_STEP + sooner ? 'var(--text-sm)' : undefined)
    }
  })

  // The copy button beside a formula keeps its place in the layout while it is
  // hidden; from the badges' step on it is taken out of it. The ripple sets its
  // position inline, so the rule must be important.
  it.each(LEDGERS)(
    'lays the copy button over the row from the badges on, %s',
    (_, lens, sooner) => {
      const button = '.ledger .compound-formula .field > .p-button'
      for (const width of EDGES) {
        const over = width <= 900 + sooner
        const at = `at ${width} px`
        expect(styleAt(button, 'position', width, { lens }), at).toBe(
          over ? 'absolute !important' : undefined
        )
        expect(styleAt(button, 'left', width, { lens }), at).toBe(over ? '100%' : undefined)
        expect(styleAt(button, 'margin-left', width, { lens }), at).toBe(over ? '0' : undefined)
        // Over the next cell's text, it must hide what it covers.
        expect(styleAt(button, 'z-index', width, { lens }), at).toBe(over ? '1' : undefined)
        expect(styleAt(button, 'background', width, { lens }), at).toBe(
          over ? 'var(--p-content-background)' : undefined
        )
        expect(styleAt('.ledger .compound-formula .field', 'position', width, { lens }), at).toBe(
          over ? 'relative' : undefined
        )
      }
    }
  )

  it.each(LEDGERS)('narrows the padding, the formula and the name last, %s', (_, lens, sooner) => {
    const text = '.ledger .compound-formula .field > span'
    for (const width of EDGES) {
      const last = width <= LAST_STEP + sooner
      const read = (selector, property) => styleAt(selector, property, width, { lens })
      expect(
        [
          read('.ledger .p-datatable-tbody > tr > td', 'padding-inline'),
          read('.ledger .p-datatable-thead > tr > th', 'padding-inline'),
          read('.ledger .compound-formula .formula', 'font-size'),
          read('.ledger .compound-listing', 'max-width'),
          read('.ledger .compound-listing .listing-source', 'display'),
          read('.ledger .compound-listing .listing-name', 'flex-shrink'),
          read('.ledger .compound-listing .listing-name', 'min-width'),
          read('.ledger .compound-listing .listing-tag', 'min-width'),
          read('.ledger .compound-listing .listing-tag', 'overflow'),
          read('.ledger .compound-listing .listing-tag', 'text-overflow'),
          read(text, 'max-width'),
          read(text, 'overflow'),
          read(text, 'text-overflow')
        ],
        `at ${width} px`
      ).toEqual(
        last
          ? [
              'var(--space-tight)',
              'var(--space-tight)',
              'var(--text-sm)',
              '8rem',
              'none',
              '1000',
              '3rem',
              '0',
              'hidden',
              'ellipsis',
              '6.25rem',
              'hidden',
              'ellipsis'
            ]
          : Array(13).fill(undefined)
      )
    }
  })

  // What a reader gets at the usual windows: the last step at 1280 and 1600 px,
  // the tier's dot and the cut ion at 1920.
  it('fits its steps to the usual windows', () => {
    const dot = '.ledger .tier-cell .tier-word'
    const reads = USUAL.map((width) => [
      styleAt('.ledger .col-actions', 'min-width', width) === '0',
      styleAt('.ledger .ion-cell', 'max-width', width) === '4rem',
      outOfSightAt(width).includes(dot),
      hiddenAt(width).includes('.ledger .intensity-bar')
    ])
    expect(reads).toEqual([
      [true, true, true, true],
      [true, true, true, true],
      [false, true, true, true]
    ])
  })
})
