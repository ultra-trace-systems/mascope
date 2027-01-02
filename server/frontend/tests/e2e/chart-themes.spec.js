import { test, expect } from './fixtures'

import { GRID_CONTRAST, chartGrounds, contrastRatio } from '../../src/lib/charts/colors.js'

/**
 * The Batch and Sample tabs' charts in both colour schemes (MAS-159). Each
 * chart's drawn colours are read off the figure Plotly drew and measured
 * against the panel ground the page really paints, so a colour that cannot be
 * seen on its theme fails here by number; and each chart is compared with a
 * picture of it, so a change that hides a marker, a line or a legend glyph
 * fails as a difference a person can look at in the report.
 *
 * Reads the demo data and changes nothing: it finds a batch with samples and
 * a target collection through the API and opens it by URL, with the
 * collection's ions selected, so the batch chart draws ion series and the TIC.
 *
 * The pictures are Chromium's on Linux, taken on CI's demo stack: a refreshed
 * one is the actual image of a failed run, from the job's Playwright report.
 */

/** The first demo batch with samples and a target collection, and a sample of it. */
async function searchBatch(api) {
  for (const workspace of (await api.get('/workspaces')).data) {
    const datasets = (await api.get(`/workspaces/${workspace.workspace_id}/datasets`)).data
    for (const dataset of datasets) {
      const batches = (await api.get(`/sample/batches?dataset_id=${dataset.dataset_id}`)).data
      for (const batch of batches) {
        const samples = (await api.get(`/samples?sample_batch_id=${batch.sample_batch_id}`)).data
        if (samples.length === 0) continue
        const records = await api.get(
          `/match/records/collection?sample_batch_id=${batch.sample_batch_id}`
        )
        const collection = (records.data ?? records)[0]
        if (!collection) continue
        return { workspace, dataset, batch, collection, sample: samples[0] }
      }
    }
  }
  return null
}

/** The address of the found batch on `tab`, with `more` in the query. */
const address = (found, tab, more = {}) =>
  `/?${new URLSearchParams({
    w: found.workspace.workspace_id,
    d: found.dataset.dataset_id,
    b: found.batch.sample_batch_id,
    tab,
    v: '1',
    ...more
  })}`

/** Open `path` in the colour scheme `scheme`, as the app's setting stores it. */
async function openIn(page, scheme, path) {
  await page.addInitScript(
    (dark) => {
      window.localStorage.setItem('mascope-darkmode', dark)
    },
    String(scheme === 'dark')
  )
  await page.goto(path)
  await page.locator('#instrument-selector').waitFor({ state: 'attached', timeout: 30_000 })
  await expect(page.locator('html')).toHaveClass(scheme === 'dark' ? /darkmode/ : /^(?!.*darkmode)/)
  await page.evaluate(() => document.fonts.ready)
}

/** A colour as `#rrggbb` (or `#rrggbbaa`), from an `rgb()` or `rgba()` string or a hex. */
function hex(colour) {
  const value = colour.trim()
  if (value.startsWith('#')) {
    return value.length === 4 || value.length === 5
      ? '#' + [...value.slice(1)].map((c) => c + c).join('')
      : value
  }
  const parts = value.match(/[\d.]+/g).map(Number)
  const [r, g, b] = parts
  const alpha = parts.length > 3 ? [Math.round(parts[3] * 255)] : []
  return '#' + [r, g, b, ...alpha].map((v) => v.toString(16).padStart(2, '0')).join('')
}

/** `colour` drawn over `ground`: an eight-digit hex blended at its alpha. */
function over(colour, ground) {
  if (colour.length !== 9) return colour
  const alpha = parseInt(colour.slice(7), 16) / 255
  const at = (value, i) => parseInt(value.slice(i, i + 2), 16)
  return (
    '#' +
    [1, 3, 5]
      .map((i) => Math.round(at(colour, i) * alpha + at(ground, i) * (1 - alpha)))
      .map((v) => v.toString(16).padStart(2, '0'))
      .join('')
  )
}

/** The panel ground the page paints, as `#rrggbb`. */
const panelGround = (page) =>
  page.evaluate(() => {
    const probe = document.createElement('div')
    probe.style.background = 'var(--p-content-background)'
    document.body.append(probe)
    const colour = getComputedStyle(probe).backgroundColor
    probe.remove()
    return colour
  })

/**
 * What the chart `id` drew, read off Plotly's figure: each trace's name and
 * colour, its legend glyph's stroke or fill, and the axes' grid colours, each
 * colour as the browser computes it (`rgb()` or `rgba()`), so a named colour
 * is measured as well as a hex one.
 */
const drawn = (page, id) =>
  page.evaluate((id) => {
    const probe = document.createElement('div')
    document.body.append(probe)
    const computed = (colour) => {
      if (typeof colour !== 'string') return null
      probe.style.color = ''
      probe.style.color = colour
      return getComputedStyle(probe).color
    }
    const figure = document.getElementById(id)
    const glyphs = new Map(
      [...figure.querySelectorAll('.legend .traces')].map((entry) => {
        const point = entry.querySelector('.legendpoints path')
        const style = point ? getComputedStyle(point) : null
        const glyph = style ? (style.stroke !== 'none' ? style.stroke : style.fill) : null
        return [entry.querySelector('.legendtext')?.textContent, glyph]
      })
    )
    const result = {
      traces: figure._fullData
        .filter((trace) => trace.visible === true)
        .map((trace) => ({
          name: trace.name,
          colour: computed(
            trace.mode?.includes('markers') ? trace.marker.color : trace.line?.color
          ),
          glyph: glyphs.get(trace.name) ?? null
        })),
      grids: [figure._fullLayout.xaxis.gridcolor, figure._fullLayout.yaxis.gridcolor].map(computed)
    }
    probe.remove()
    return result
  }, id)

/** Each named colour with its contrast on `ground`, at its alpha. */
const measured = (named, ground) =>
  named
    .filter(([, colour]) => typeof colour === 'string')
    .map(([name, colour]) => [name, contrastRatio(over(hex(colour), ground), ground)])

/** Each drawn trace colour below 3:1 on `ground`, named, for a readable failure. */
const below = ({ traces }, ground) =>
  measured(
    traces.map(({ name, colour }) => [name, colour]),
    ground
  )
    .filter(([, ratio]) => ratio < 3)
    .map(([name, ratio]) => `${name}: ${ratio.toFixed(2)}`)

/**
 * Each axis's grid outside `GRID_CONTRAST` on `ground`, named: too faint to
 * be seen, or as strong as the series it sits under.
 */
const gridOff = ({ grids }, ground) =>
  measured(
    grids.map((grid, i) => [`grid ${i ? 'y' : 'x'}`, grid]),
    ground
  )
    .filter(([, ratio]) => ratio < GRID_CONTRAST.min || ratio > GRID_CONTRAST.max)
    .map(([name, ratio]) => `${name}: ${ratio.toFixed(2)}`)

/** Wait until the chart `id` has drawn and stopped changing its traces. */
async function settled(page, id, atLeast) {
  await expect
    .poll(() => page.evaluate((id) => document.getElementById(id)?._fullData?.length ?? 0, id), {
      timeout: 30_000
    })
    .toBeGreaterThanOrEqual(atLeast)
  // The chart's container shows an overlay while it loads.
  await expect(page.locator(`#${id}`).locator('xpath=..').locator('.overlay')).toHaveCount(0)
  // Plotly draws a WebGL trace on the next frames.
  await page.waitForTimeout(500)
}

// How far a picture may move before it counts as a change. `threshold` is the
// colour difference at which a pixel counts as changed (pixelmatch's YIQ
// measure; Playwright's default is 0.2). The grid is faint (MAS-159): a grid
// line gone from the plot ground differs by 0.14 in light and 0.15 in dark,
// and the dark grid back at #33333399, which could not be seen, by 0.11. Each
// passes at 0.2 and is a changed pixel at 0.1. `maxDiffPixelRatio` is the
// share of pixels that may change: a font's anti-aliasing is far less, a
// hidden grid or TIC marker far more.
const SHOT = { threshold: 0.1, maxDiffPixelRatio: 0.002, animations: 'disabled', caret: 'hide' }

let found

test.beforeEach(async ({ api, browserName }) => {
  test.skip(browserName !== 'chromium', "The pictures are Chromium's")
  found ??= await searchBatch(api)
  test.skip(!found, 'The demo data has no batch with samples and a target collection')
})

for (const scheme of ['light', 'dark']) {
  test.describe(`charts in the ${scheme} theme`, () => {
    test('the Batch tab draws its ion series, the TIC and the grid where they can be seen', async ({
      page
    }) => {
      await openIn(
        page,
        scheme,
        address(found, 'batch', { c: found.collection.target_collection_id })
      )
      // The collection's ions and the TIC.
      await settled(page, 'ChartBatchOverview', 2)

      const ground = hex(await panelGround(page))
      expect(ground).toBe(chartGrounds[scheme].content)

      const chart = await drawn(page, 'ChartBatchOverview')
      expect(chart.traces.map((trace) => trace.name)).toContain('TIC')
      expect(below(chart, ground)).toEqual([])
      expect(gridOff(chart, ground)).toEqual([])
      // The legend's TIC glyph is drawn in the TIC's own colour.
      const tic = chart.traces.find((trace) => trace.name === 'TIC')
      expect(hex(tic.glyph)).toBe(hex(tic.colour))
      // The TIC is the first legend entry, above the fold however many ions
      // are listed (MAS-1720), though its trace is drawn last.
      expect(chart.traces.at(-1).name).toBe('TIC')
      await expect(page.locator('#ChartBatchOverview .legend .legendtext').first()).toHaveText(
        'TIC'
      )

      await page.mouse.move(0, 0)
      await expect(page.locator('#ChartBatchOverview')).toHaveScreenshot(
        `batch-${scheme}.png`,
        SHOT
      )
    })

    test('the Sample tab draws its spectrum and peaks where they can be seen', async ({ page }) => {
      await openIn(page, scheme, address(found, 'sample', { s: found.sample.sample_item_id }))
      // The signal and the peaks.
      await settled(page, 'ChartSampleSpectrum', 2)

      const ground = hex(await panelGround(page))
      expect(ground).toBe(chartGrounds[scheme].content)
      const chart = await drawn(page, 'ChartSampleSpectrum')
      expect(below(chart, ground)).toEqual([])
      expect(gridOff(chart, ground)).toEqual([])

      await page.mouse.move(0, 0)
      await expect(page.locator('#ChartSampleSpectrum')).toHaveScreenshot(
        `sample-${scheme}.png`,
        SHOT
      )
    })
  })
}
