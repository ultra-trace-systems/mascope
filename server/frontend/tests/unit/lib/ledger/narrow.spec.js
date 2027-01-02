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
// measured on the demo with its labels alone (91 px), rounded up to 6 rem.
const LENS = 96
// Each step, by the width it comes at without a lens.
const STEPS = [
  ['.ledger .col-level', 1060],
  ['.ledger .col-samples', 960],
  ['.ledger .col-across', 880],
  ['.ledger .intensity-bar', 680]
]
// The steps that narrow a cell and drop none: the tier's word goes from sight,
// the row's buttons leave their column to the Ion (MAS-2018), and last the
// padding, the formula and a list's name give way (MAS-1791).
const WORD_STEP = 720
const ION_STEP = 630
const LAST_STEP = 550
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
const USUAL = [482.9, 610.9, 738.9]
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
      const cls = selector.split(' ').at(-1).replace(/[.*]/g, '\\$&')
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
    expect(parseNarrowRules()).toHaveLength(65)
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
    expect(hiddenAt(1061)).toEqual(['.ledger .tier-level', short, mark])
    expect(hiddenAt(1060)).toEqual([short, mark, '.ledger .col-level'])
    expect(hiddenAt(961)).toEqual([short, mark, '.ledger .col-level'])
    expect(hiddenAt(881)).toEqual([short, mark, '.ledger .col-level', '.ledger .col-samples'])
    expect(hiddenAt(700)).toEqual([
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

  // The tier chip shows its dot alone after the badges are gone, at 720 px and
  // below, and its word above. Taken from sight, not dropped: the word stays
  // the chip's accessible name. A role chip's word is no `tier-word`.
  it.each(LEDGERS)(
    "takes the tier's word from sight at 720 px and below, %s",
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
      ['.ledger .col-intensity', 680 + sooner, name, lens]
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
        expect(fullGone, `at ${width} px`).toBe(width <= 680 + sooner)
        expect(shortShown, `at ${width} px`).toBe(fullGone)
        expect(hiddenAt(width, { lens }), `at ${width} px`).not.toContain(
          '.ledger .intensity-label'
        )
      }
    }
  )

  // The Tier header's provisional mark shortens with the tier chips' words,
  // at 720 px and below: its asterisk in sight, its word taken from sight but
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
        lens && width <= 1060 + LENS ? '3.8em' : '15rem'
      )
      expect(styleAt('.ledger .col-lens', 'min-width', width, { lens }), at).toBe(
        lens && width <= 680 + LENS ? '0' : '5rem'
      )
      const cut = lens && width <= 680 + LENS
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

  // From ION_STEP px down the Ion cell is capped at 19 characters, and past the
  // cap the ion's head is cut, never its tail, where the adduct and the charge
  // are. A lens's last step caps it at 4 rem. The xN pill goes under the text,
  // and is styled by no rule.
  it.each(LEDGERS)('caps the Ion cell at its step, %s', SLOW, (_, lens, sooner) => {
    for (const width of EDGES) {
      const at = `at ${width} px`
      const capped = width <= ION_STEP + sooner
      const read = (selector, property) => styleAt(selector, property, width, { lens })
      expect(read('.ledger .ion-cell', 'max-width'), at).toBe(
        lens && width <= LAST_STEP + LENS ? '4rem' : capped ? '10.5rem' : undefined
      )
      expect(
        [
          read('.ledger .ion-cell', 'display'),
          read('.ledger .ion-cell', 'flex-direction'),
          read('.ledger .ion-cell', 'align-items'),
          read('.ledger .ion-cell', 'vertical-align'),
          read('.ledger .ion-text', 'display'),
          read('.ledger .ion-text', 'max-width'),
          read('.ledger .ion-head', 'min-width'),
          read('.ledger .ion-head', 'overflow'),
          read('.ledger .ion-head', 'text-overflow')
        ],
        at
      ).toEqual(
        capped
          ? [
              'inline-flex',
              'column',
              'flex-start',
              'middle',
              'inline-flex',
              '100%',
              '0',
              'hidden',
              'ellipsis'
            ]
          : Array(9).fill(undefined)
      )
    }
    for (const { selector } of parseNarrowRules()) {
      expect(selector).not.toMatch(/channel-pill|ion-tail/)
    }
  })

  // The Column's inline 5 rem is the floor the cap stops at: no query lowers it.
  it('keeps the Ion column its inline 5 rem minimum', () => {
    expect(LEDGER).toMatch(/<Column :field="fields\.ion" sortable style="min-width: 5rem">/)
  })

  // The row's buttons hold a column of 5 rem until the Ion needs the room: from
  // ION_STEP px down they stand one over the other at the row's end, laid over
  // it, and the column keeps none. Its width is here, and not inline, so the
  // step can lower it.
  it.each(LEDGERS)('lays the row buttons over its end at the Ion step, %s', (_, lens, sooner) => {
    for (const width of EDGES) {
      const over = width <= ION_STEP + sooner
      const read = (selector, property) => styleAt(selector, property, width, { lens })
      expect(
        [
          read('.ledger .col-actions', 'min-width'),
          read('.ledger .col-actions', 'width'),
          read('.ledger .col-actions', 'padding-inline'),
          read('.ledger .col-actions', 'position'),
          read('.ledger .col-actions', 'overflow'),
          read('.ledger .row-actions', 'position'),
          read('.ledger .row-actions', 'inset'),
          read('.ledger .row-actions', 'flex-direction'),
          read('.ledger .row-actions', 'justify-content'),
          read('.ledger .row-actions > *', 'width'),
          read('.ledger .row-actions > *', 'height')
        ],
        `at ${width} px`
      ).toEqual(
        over
          ? [
              '0',
              '0.5rem',
              '0',
              'relative',
              'visible',
              'absolute',
              '0 0 0 auto',
              'column',
              'center',
              '1.5rem',
              '1.5rem'
            ]
          : ['5rem', ...Array(10).fill(undefined)]
      )
    }
    const column = LEDGER.match(/<Column[^>]*headerClass="col-actions"[^>]*>/)
    expect(column[0]).toContain('bodyClass="col-actions"')
    expect(column[0]).not.toMatch(/width/)
  })

  // The copy button beside a formula keeps its place in the layout while it is
  // hidden; from the badges' step on it is taken out of it. The ripple sets its
  // position inline, so the rule must be important.
  it.each(LEDGERS)(
    'lays the copy button over the row from the badges on, %s',
    (_, lens, sooner) => {
      const button = '.ledger .compound-formula .field > .p-button'
      for (const width of EDGES) {
        const over = width <= 880 + sooner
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
              '6.75rem',
              'hidden',
              'ellipsis'
            ]
          : Array(13).fill(undefined)
      )
    }
  })

  // What a reader gets at the usual windows: the last step at 1280 px, the
  // tier's dot and the buttons over the row's end at 1600, the tier's word and the bar at 1920.
  it('fits its steps to the usual windows', () => {
    const dot = '.ledger .tier-cell .tier-word'
    const reads = USUAL.map((width) => [
      styleAt('.ledger .compound-listing', 'max-width', width) === '8rem',
      styleAt('.ledger .ion-cell', 'max-width', width) === '10.5rem',
      outOfSightAt(width).includes(dot),
      hiddenAt(width).includes('.ledger .intensity-bar')
    ])
    expect(reads).toEqual([
      [true, true, true, true],
      [false, true, true, true],
      [false, false, false, false]
    ])
  })
})
