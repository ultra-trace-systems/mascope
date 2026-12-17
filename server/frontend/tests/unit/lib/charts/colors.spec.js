import { describe, it, expect } from 'vitest'

import {
  GRID_CONTRAST,
  chartGrounds,
  chartInk,
  glasbey,
  glasbeySource,
  ink
} from '@/lib/charts/colors.js'

// The batch charts colour their series from the glasbey lists, one per theme.
// A chart line is a graphic, which needs 3:1 against the ground it is drawn on
// (WCAG 2.2, 1.4.11). Each list keeps only the colours that read at 3:1 on all
// of its own theme's grounds, in colorcet's order.

// WCAG 2.2's relative luminance and contrast ratio, computed here on their own
// rather than through the module's, so a mistake there cannot pass itself.
const channel = (v) => {
  const c = v / 255
  return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4)
}
const luminance = (hex) => {
  const n = parseInt(hex.replace('#', ''), 16)
  return (
    0.2126 * channel((n >> 16) & 255) + 0.7152 * channel((n >> 8) & 255) + 0.0722 * channel(n & 255)
  )
}
const ratio = (a, b) => {
  const la = luminance(a)
  const lb = luminance(b)
  return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05)
}

/** Whether `list` is `source` with some colours left out, the rest in order. */
const isOrderedSubsequence = (list, source) => {
  let at = 0
  for (const colour of list) {
    at = source.indexOf(colour, at)
    if (at < 0) return false
    at += 1
  }
  return true
}

describe('chart grounds', () => {
  // Pinned, so a ground that moves in the app's theme is moved here on purpose.
  it('names the content, body and plot grounds of each theme', () => {
    expect(chartGrounds).toEqual({
      light: { content: '#ffffff', body: '#f1f1ee', plot: '#f7f7f6' },
      dark: { content: '#1b1c1d', body: '#101112', plot: '#212223' }
    })
  })

  it('checks the WCAG ratio on known pairs', () => {
    expect(ratio('#000000', '#ffffff')).toBeCloseTo(21, 5)
    expect(ratio('#777777', '#ffffff')).toBeCloseTo(4.48, 2)
  })
})

describe.each(['light', 'dark'])('glasbey.%s', (theme) => {
  const list = glasbey[theme]
  const grounds = Object.entries(chartGrounds[theme])

  it('reaches 3:1 on every ground of its theme with every colour', () => {
    const failing = list.flatMap((colour) =>
      grounds
        .filter(([, ground]) => ratio(colour, ground) < 3)
        .map(
          ([name, ground]) => `${colour} on ${name} ${ground}: ${ratio(colour, ground).toFixed(2)}`
        )
    )
    expect(failing).toEqual([])
  })

  it("keeps every colour of colorcet's list that reaches 3:1", () => {
    const passing = glasbeySource[theme].filter((colour) =>
      grounds.every(([, ground]) => ratio(colour, ground) >= 3)
    )
    expect(list).toEqual(passing)
  })

  it("keeps colorcet's order", () => {
    expect(isOrderedSubsequence(list, glasbeySource[theme])).toBe(true)
  })

  it('holds no colour twice', () => {
    expect(new Set(list).size).toBe(list.length)
  })
})

describe('list lengths', () => {
  // Pinned, so a colour cannot leave or join a list unseen.
  it("keeps 96 of colorcet's 256 light colours and 165 of its 256 dark ones", () => {
    expect(glasbeySource.light).toHaveLength(256)
    expect(glasbeySource.dark).toHaveLength(256)
    expect(glasbey.light).toHaveLength(96)
    expect(glasbey.dark).toHaveLength(165)
  })

  it('draws the same first colours', () => {
    // The first colours a chart draws, pinned so a reorder shows.
    expect(glasbey.light.slice(0, 4)).toEqual(['#d60000', '#018700', '#b500ff', '#79525e'])
    expect(glasbey.dark.slice(0, 4)).toEqual(['#8c3bff', '#018700', '#00acc6', '#e6a500'])
  })
})

// A colour as drawn over `ground`: an eight-digit hex is blended at its alpha,
// as a grid line with alpha is drawn over the plot.
const over = (colour, ground) => {
  if (colour.length !== 9) return colour
  const alpha = parseInt(colour.slice(7), 16) / 255
  const at = (hex, i) => parseInt(hex.slice(i, i + 2), 16)
  return (
    '#' +
    [1, 3, 5]
      .map((i) => Math.round(at(colour, i) * alpha + at(ground, i) * (1 - alpha)))
      .map((v) => v.toString(16).padStart(2, '0'))
      .join('')
  )
}

/** Every colour of an ink set by its path: `grid`, `tiers.candidate`, ... */
const flatten = (set, prefix = '') =>
  Object.entries(set).flatMap(([key, value]) =>
    typeof value === 'string' ? [[prefix + key, value]] : flatten(value, `${prefix}${key}.`)
  )

/**
 * The paths of a theme's ink whose colour is below 3:1 on any of its grounds,
 * but for the grid, which `GRID_CONTRAST` bounds instead.
 */
const below = (theme) =>
  flatten(ink[theme])
    .filter(([path]) => path !== 'grid')
    .filter(([, colour]) =>
      Object.values(chartGrounds[theme]).some((ground) => ratio(over(colour, ground), ground) < 3)
    )
    .map(([path]) => path)

describe('ink', () => {
  it('gives both themes the same colours to name', () => {
    expect(flatten(ink.dark).map(([path]) => path)).toEqual(
      flatten(ink.light).map(([path]) => path)
    )
  })

  it('reads at 3:1 on every dark ground with every colour but the grid', () => {
    expect(below('dark')).toEqual([])
  })

  it('names the light colours that read below 3:1, and no others', () => {
    // Kept as the charts drew them before the dark-mode audit (MAS-159), which
    // changed only the grid in the light theme. The Sum line is #3874's, the
    // rest #4105's: a fix takes its colour off this list.
    expect(below('light')).toEqual([
      'sum',
      'focusedPeak',
      'tiers.candidate',
      'tiers.below_assignability'
    ])
  })

  it('keeps the light theme as the charts drew it, but for the grid', () => {
    // The literals the charts named before they read them from here: `grey`
    // is #808080, `red` #ff0000, `#222` #222222. The grid was #33333399.
    expect(ink.light).toEqual({
      grid: '#00000026',
      tic: '#222222',
      sum: '#9aa2b1',
      peak: '#808080',
      focusedPeak: '#fb8f74',
      previewPeak: '#ff0000',
      theoretical: '#d1345b',
      tiers: {
        assigned: '#1f9d63',
        candidate: '#d99a2b',
        below_assignability: '#8a94a6',
        reagent: '#8a5ed0',
        unassigned: '#808080'
      }
    })
  })

  it('moves only the grid in the dark theme, and the TIC as it was there', () => {
    expect(ink.dark).toEqual({ ...ink.light, grid: '#ffffff2e', tic: '#888888' })
  })

  it('gives the set of the theme in use', () => {
    expect(chartInk(true)).toBe(ink.dark)
    expect(chartInk(false)).toBe(ink.light)
  })
})

describe('GRID_CONTRAST', () => {
  // Pinned, so the range a grid must keep moves here on purpose.
  it('bounds a grid between 1.3:1 and 2:1', () => {
    expect(GRID_CONTRAST).toEqual({ min: 1.3, max: 2 })
  })
})

describe.each(['light', 'dark'])('the %s grid', (theme) => {
  const grounds = Object.entries(chartGrounds[theme])
  const grid = (ground) => ratio(over(ink[theme].grid, ground), ground)

  it('reads inside GRID_CONTRAST on every ground of its theme, at its alpha', () => {
    const outside = grounds
      .filter(([, ground]) => grid(ground) < GRID_CONTRAST.min || grid(ground) > GRID_CONTRAST.max)
      .map(([name, ground]) => `${name}: ${grid(ground).toFixed(2)}`)
    expect(outside).toEqual([])
  })

  it('reads fainter on every ground than any colour a chart draws over it', () => {
    // A grid as strong as a series crowds the series (MAS-159). The light
    // colours below 3:1 are drawn too, so they count here as well.
    const marks = [
      ...flatten(ink[theme])
        .filter(([path]) => path !== 'grid')
        .map(([, colour]) => colour),
      ...glasbey[theme]
    ]
    for (const [name, ground] of grounds) {
      const faintest = Math.min(...marks.map((colour) => ratio(colour, ground)))
      expect(grid(ground), name).toBeLessThan(faintest)
    }
  })
})

// The charts' sources, but this module: none may name a colour of its own, so
// none can draw one theme's grey on the other's ground. A colour is a hex
// literal in quotes, an rgb() or hsl() call, or a CSS colour name in quotes.
const sources = import.meta.glob(['/src/lib/charts/**/*.{js,vue}', '!/src/lib/charts/colors.js'], {
  query: '?raw',
  import: 'default',
  eager: true
})
const NAMES = [
  'black',
  'white',
  'grey',
  'gray',
  'silver',
  'red',
  'green',
  'blue',
  'orange',
  'yellow',
  'purple',
  'pink',
  'brown',
  'cyan',
  'magenta',
  'lime',
  'navy',
  'teal',
  'maroon',
  'olive',
  'lightgrey',
  'lightgray',
  'darkgrey',
  'darkgray',
  'dimgrey',
  'dimgray',
  'gainsboro',
  'whitesmoke',
  'darkred',
  'darkgreen',
  'darkblue'
]
const LITERAL = new RegExp(
  `['"\`]#[0-9a-fA-F]{3,8}['"\`]|\\b(rgba?|hsla?)\\(\\s*\\d|['"\`](${NAMES.join('|')})['"\`]`
)

describe('chart sources', () => {
  it('reads every chart source but this module', () => {
    expect(Object.keys(sources)).toContain('/src/lib/charts/ChartBatchOverview/data.js')
    expect(Object.keys(sources)).toContain('/src/lib/charts/BaseChartPlotly.vue')
    expect(Object.keys(sources)).not.toContain('/src/lib/charts/colors.js')
  })

  it('names no colour outside colors.js', () => {
    const found = Object.entries(sources).flatMap(([path, text]) =>
      text
        .split('\n')
        .map((line, index) => [index + 1, line])
        .filter(([, line]) => LITERAL.test(line))
        .map(([number, line]) => `${path}:${number}: ${line.trim()}`)
    )
    expect(found).toEqual([])
  })

  it('finds a colour written in any of those ways', () => {
    for (const line of [
      "gridcolor: '#33333399'",
      "color: app.ui.darkmode.active ? '#888' : '#222'",
      'color: "rgb(1, 2, 3)"',
      "peakTrace('Peak', 'grey', peaks)",
      'color: `#fb8f74`'
    ]) {
      expect(LITERAL.test(line), line).toBe(true)
    }
    for (const line of [
      '// The trace colour is already a CSS rgb() string',
      "bgcolor: 'transparent'"
    ]) {
      expect(LITERAL.test(line), line).toBe(false)
    }
  })
})
