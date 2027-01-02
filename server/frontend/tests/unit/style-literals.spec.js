import { describe, it, expect, afterAll } from 'vitest'
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import theme from '@/theme'
import {
  BASE_PX,
  FLOOR_PX,
  SRC,
  belowFloor,
  compareToBaseline,
  countLiterals,
  countTree,
  fontSizePx,
  formatBaseline,
  planBaseline,
  readBaseline,
  treeBelowFloor
} from '../../scripts/style-literals.js'

// The font-size and spacing literals left in src/ may only fall.
//
// A new size or spacing uses a token: `--text-*` and `--space-*` on :root in
// src/style.css (docs/dev/frontend_design_system.md, sections 1 and 4). One no
// token covers is a line in that note first (section 11). The literals that
// predate the tokens move onto one as their files are touched.
//
// style-literals.baseline.json holds each file's count, and a file's count
// must equal its entry:
// - above it: use a token instead of the literal you added;
// - below it: run `npm run style:baseline` and commit the baseline with the
//   change, so the fall is written down and cannot be spent later.
// The command refuses when either total would rise, so a rename or a split
// goes through and a new literal does not. A PR never raises a total, and a
// baseline edited upward by hand is a review finding.
//
// Nothing in the app reads under 11px (section 1), so a font-size literal under
// it fails whatever the count: a badge that cannot take `--text-sm` changes its
// padding or its shape.

describe('countLiterals', () => {
  const fontSize = (css, opts) => countLiterals(css, opts).font_size
  const spacing = (css, opts) => countLiterals(css, opts).spacing

  it.each([
    ['.a { font-size: 0.8rem; }'],
    ['.a { font-size: 12px; }'],
    ['.a { font-size: 1.1em; }'],
    ['.a { font-size: small; }'],
    ['.a { font-size: smaller; }'],
    ['.a { font-size: 12px !important; }']
  ])('counts the font-size literal in %s', (css) => {
    expect(fontSize(css)).toBe(1)
  })

  it.each([
    ['.a { font-size: var(--text-sm); }'],
    ['.a { font-size: calc(var(--text-sm) * 0.9); }'],
    ['.a { font-size: inherit; }'],
    ['.a { font-size: initial; }'],
    ['.a { font-size: unset; }'],
    ['.a { font-size: inherit !important; }'],
    [':root { --x-font-size: 12px; }'],
    [':root { --font-size: 12px; }'],
    ['.a { font-size: ; }'],
    ['.a { /* font-size: 12px; */ color: red; }']
  ])('does not count %s as a font-size literal', (css) => {
    expect(fontSize(css)).toBe(0)
  })

  it.each([
    ['.a { padding: 0.5rem 1rem; }'],
    ['.a { margin-top: -4px; }'],
    ['.a { gap: 1em; }'],
    ['.a { row-gap: 2px; }'],
    ['.a { column-gap: 2px; }'],
    ['.a { padding-inline-start: 2px; }'],
    ['.a { margin-block: 2px 0; }'],
    ['.a { margin: 0.5rem auto 0 auto; }'],
    ['.a { padding: calc(var(--space-2) + 1px); }']
  ])('counts %s once as a spacing literal', (css) => {
    expect(spacing(css)).toBe(1)
  })

  it.each([
    ['.a { margin: 0 auto; }'],
    ['.a { gap: var(--space-2); }'],
    ['.a { gap: var(--gap-2px); }'],
    ['.a { padding: var(--space-1) var(--space-2); }'],
    ['.a { padding: 50%; }'],
    ['.a { margin: 0; }'],
    ['.a { width: 12px; height: 1rem; }'],
    ['.a { grid-template-columns: 1fr 2em; }'],
    ['.a { /* padding: 4px; */ }']
  ])('does not count %s as a spacing literal', (css) => {
    expect(spacing(css)).toBe(0)
  })

  it('counts each declaration in a block', () => {
    expect(countLiterals('.a { font-size: 12px; margin: 4px; padding: 2px }')).toEqual({
      font_size: 1,
      spacing: 2
    })
  })

  it('counts an inline style attribute', () => {
    const vue = '<template><span style="font-size: 12px; margin-left: 0.4rem">x</span></template>'
    expect(countLiterals(vue, { isVue: true })).toEqual({ font_size: 1, spacing: 1 })
  })

  it('does not count JavaScript', () => {
    const vue = [
      '<template>',
      `  <h3 :style="'font-size: medium; margin: 0 4px'">x</h3>`,
      `  <h3 v-bind:style="{ fontSize: '12px' }">x</h3>`,
      '</template>',
      '<script setup>',
      "const pt = { text: { style: 'font-size: 13px; padding: 2px' } }",
      'const layout = { font: { size: 12 }, margin: { l: 4 } }',
      'const style = { fontSize: 12 }',
      '</script>',
      '<style scoped>',
      '.a { padding: 2px; }',
      '</style>'
    ].join('\n')
    expect(countLiterals(vue, { isVue: true })).toEqual({ font_size: 0, spacing: 1 })
  })

  it('ends a script block at an end tag with a space before its >', () => {
    const vue = "<script>const s = 'padding: 2px'</script >\n<style>.a { margin: 1px }</style>"
    expect(countLiterals(vue, { isVue: true })).toEqual({ font_size: 0, spacing: 1 })
  })

  it.each(['ScriptPane', 'script-pane'])('opens no script block at a <%s> tag', (tag) => {
    const vue = [
      '<script setup>const a = 1</script>',
      `<template><${tag} /><div style="margin: 2px" /></template>`,
      '<style>.a { padding: 2px }</style>'
    ].join('\n')
    expect(countLiterals(vue, { isVue: true })).toEqual({ font_size: 0, spacing: 2 })
  })

  it.each(['<script>', '<script setup>', '<script\nlang="ts">', '<SCRIPT/>'])(
    'opens a script block at %j',
    (open) => {
      const vue = `${open}const s = 'padding: 2px'</script>\n<style>.a { margin: 1px }</style>`
      expect(countLiterals(vue, { isVue: true })).toEqual({ font_size: 0, spacing: 1 })
    }
  )

  it('does not take a selector or a media query for a declaration', () => {
    const css =
      '.gap:hover { color: red; } @media (max-width: 600px) { .padding:focus { margin: 0; } }'
    expect(countLiterals(css)).toEqual({ font_size: 0, spacing: 0 })
  })
})

describe('belowFloor', () => {
  it.each([
    ['0.84rem'],
    ['.7rem'],
    ['10.9px'],
    ['8pt'],
    ['8px !important'],
    ['0.8em'],
    ['80%'],
    ['smaller'],
    ['x-small'],
    ['XX-SMALL']
  ])('reports %s', (value) => {
    expect(belowFloor(`.a { font-size: ${value}; }`)).toEqual([value])
  })

  it.each([
    ['0.85rem'],
    ['11px'],
    ['9pt'],
    ['0.85em'],
    ['85%'],
    ['small'],
    ['1rem'],
    ['inherit'],
    ['var(--text-sm)'],
    ['calc(var(--text-sm) * 0.9)']
  ])('lets %s through', (value) => {
    expect(belowFloor(`.a { font-size: ${value}; }`)).toEqual([])
  })

  it('reads no other property, no comment and no JavaScript', () => {
    const vue = [
      '<script setup>',
      "const style = 'font-size: 9px'",
      '</script>',
      '<template><b style="font-size: 9px">x</b></template>',
      '<style>.a { width: 9px; /* font-size: 8px; */ }</style>'
    ].join('\n')
    expect(belowFloor(vue, { isVue: true })).toEqual(['9px'])
  })
})

describe('countTree', () => {
  const dir = mkdtempSync(join(tmpdir(), 'style-literals-'))
  afterAll(() => rmSync(dir, { recursive: true, force: true }))
  mkdirSync(join(dir, 'lib', 'panes'), { recursive: true })
  writeFileSync(join(dir, 'z.css'), '.a { padding: 2px; }')
  writeFileSync(
    join(dir, 'lib', 'panes', 'B.vue'),
    '<style>.a { font-size: 1rem; margin: 1px; gap: 2px }</style>'
  )
  writeFileSync(join(dir, 'lib', 'A.vue'), '<style>.a { font-size: 12px; font-size: 1em }</style>')
  writeFileSync(join(dir, 'lib', 'Clean.vue'), '<style>.a { padding: var(--space-1) }</style>')
  writeFileSync(join(dir, 'notes.js'), "const s = 'font-size: 12px'")

  it('names the file of each literal under the floor', () => {
    writeFileSync(join(dir, 'lib', 'Small.vue'), '<style>.a { font-size: 9px }</style>')
    expect(treeBelowFloor(dir)).toEqual([{ path: 'lib/Small.vue', value: '9px' }])
    rmSync(join(dir, 'lib', 'Small.vue'))
  })

  it('keys files by their path under the folder, sorted, and leaves out a file with none', () => {
    const counts = countTree(dir)
    expect(counts).toEqual({
      font_size: { 'lib/A.vue': 2, 'lib/panes/B.vue': 1 },
      spacing: { 'lib/panes/B.vue': 2, 'z.css': 1 }
    })
    expect(Object.keys(counts.font_size)).toEqual(['lib/A.vue', 'lib/panes/B.vue'])
    expect(Object.keys(counts.spacing)).toEqual(['lib/panes/B.vue', 'z.css'])
  })
})

describe('compareToBaseline', () => {
  const baseline = {
    font_size: { 'a.vue': 2, 'b.vue': 3, 'gone.vue': 1 },
    spacing: { 'a.vue': 4 }
  }

  it('reports nothing when every count equals its entry', () => {
    expect(compareToBaseline(structuredClone(baseline), baseline)).toEqual([])
  })

  it('reports a file above, a file below, a new file and a gone one, with both numbers', () => {
    const counts = {
      font_size: { 'a.vue': 3, 'b.vue': 1, 'new.vue': 2 },
      spacing: { 'a.vue': 4 }
    }
    expect(compareToBaseline(counts, baseline)).toEqual([
      { kind: 'font_size', path: 'a.vue', count: 3, entry: 2 },
      { kind: 'font_size', path: 'b.vue', count: 1, entry: 3 },
      { kind: 'font_size', path: 'gone.vue', count: 0, entry: 1 },
      { kind: 'font_size', path: 'new.vue', count: 2, entry: 0 }
    ])
  })

  it('reports the spacing kind on its own', () => {
    const counts = { font_size: baseline.font_size, spacing: { 'a.vue': 5 } }
    expect(compareToBaseline(counts, baseline)).toEqual([
      { kind: 'spacing', path: 'a.vue', count: 5, entry: 4 }
    ])
  })
})

describe('planBaseline', () => {
  const baseline = { font_size: { 'a.vue': 2, 'b.vue': 1 }, spacing: { 'a.vue': 4 } }

  it('refuses when the font-size total rises', () => {
    const counts = { font_size: { 'a.vue': 2, 'b.vue': 2 }, spacing: { 'a.vue': 4 } }
    expect(planBaseline(counts, baseline)).toMatchObject({ ok: false, rises: ['font_size'] })
  })

  it('refuses when the spacing total rises, even if the other falls', () => {
    const counts = { font_size: {}, spacing: { 'a.vue': 4, 'c.vue': 1 } }
    expect(planBaseline(counts, baseline)).toMatchObject({ ok: false, rises: ['spacing'] })
  })

  it('accepts a move between files with the totals unchanged', () => {
    const counts = { font_size: { 'a.vue': 1, 'c.vue': 2 }, spacing: { 'c.vue': 4 } }
    expect(planBaseline(counts, baseline)).toMatchObject({ ok: true, rises: [] })
  })

  it('accepts a fall', () => {
    const counts = { font_size: { 'a.vue': 1 }, spacing: { 'a.vue': 3 } }
    expect(planBaseline(counts, baseline)).toEqual({
      ok: true,
      before: { font_size: 3, spacing: 4 },
      after: { font_size: 1, spacing: 3 },
      rises: []
    })
  })

  it('accepts anything when there is no baseline yet', () => {
    expect(planBaseline({ font_size: { 'a.vue': 9 }, spacing: {} }, null).ok).toBe(true)
  })
})

describe('formatBaseline', () => {
  it('writes the paths sorted, one per line', () => {
    const text = formatBaseline({ font_size: { 'b.vue': 1, 'a.vue': 2 }, spacing: {} })
    expect(text).toBe(
      '{\n  "font_size": {\n    "a.vue": 2,\n    "b.vue": 1\n  },\n  "spacing": {}\n}\n'
    )
  })
})

describe('the 11px floor', () => {
  it('has no font-size literal in src/ under it', () => {
    const lines = treeBelowFloor().map(
      ({ path, value }) =>
        `  ${path}: font-size ${value} is under ${FLOOR_PX}px - use var(--text-sm) ` +
        '(docs/dev/frontend_design_system.md, section 1)'
    )
    expect(lines, `Text under the floor:\n${lines.join('\n')}\n`).toEqual([])
  })

  // PrimeVue's own text: Aura sets a badge and a floating label smaller.
  it('has no component size in the theme under it', () => {
    const under = []
    const walk = (node, path) => {
      for (const [key, value] of Object.entries(node)) {
        if (value && typeof value === 'object') walk(value, [...path, key])
        else if (key === 'fontSize' && (fontSizePx(value) ?? FLOOR_PX) < FLOOR_PX)
          under.push(`${[...path, key].join('.')}: ${value}`)
      }
    }
    walk(theme, [])
    expect(under).toEqual([])
  })

  it('has its tokens at or over it', () => {
    const css = readFileSync(join(SRC, 'style.css'), 'utf8')
    const tokens = [...css.matchAll(/--text-[\w-]+:\s*([^;]+);/g)].map(([, value]) => value)
    expect(tokens).toHaveLength(3)
    for (const value of tokens) expect(fontSizePx(value)).toBeGreaterThanOrEqual(FLOOR_PX)
    expect(css).toContain(`font-size: ${BASE_PX}px;`)
  })
})

describe('the font-size and spacing literals in src/', () => {
  it('equal the committed baseline, file by file', () => {
    const baseline = readBaseline()
    expect(baseline, 'tests/unit/style-literals.baseline.json is missing').not.toBeNull()
    const differences = compareToBaseline(countTree(), baseline)
    const lines = differences.map(
      ({ kind, path, count, entry }) =>
        `  ${path}: ${kind} ${count}, baseline ${entry} - ` +
        (count > entry
          ? 'use a token (docs/dev/frontend_design_system.md, sections 1 and 4)'
          : 'run `npm run style:baseline` and commit the baseline')
    )
    expect(differences, `Literals differ from the baseline:\n${lines.join('\n')}\n`).toEqual([])
  })

  it('has a baseline file in the form the command writes', () => {
    // A hand edit that leaves the file unsorted or misshapen is caught here.
    const baseline = readBaseline()
    expect(formatBaseline(baseline)).toBe(JSON.stringify(baseline, null, 2) + '\n')
    expect(Object.keys(baseline)).toEqual(['font_size', 'spacing'])
    for (const entries of Object.values(baseline)) {
      for (const n of Object.values(entries)) expect(Number.isInteger(n) && n > 0).toBe(true)
    }
  })
})
