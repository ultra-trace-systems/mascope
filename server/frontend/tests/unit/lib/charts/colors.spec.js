import { describe, it, expect } from 'vitest'

import { chartGrounds, glasbey, glasbeySource } from '@/lib/charts/colors.js'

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
