import { test, expect, env, newApi, newScratch, skipUnlessRequired } from './fixtures'
import {
  RUN_TIMEOUT,
  assignedCopy,
  assignmentViewsShown,
  findAssignedSample,
  findDemoSample,
  runsOf
} from './fixtures/assignment'

/**
 * One ledger in two scopes (docs/dev/assignment_ledger_and_card.md, section
 * 3.1): the batch's Batch peaks ledger and a sample's Assignments ledger are
 * the same component, with the same count in the bar above, the same columns in
 * sentence case and multi-select tier chips.
 *
 * It needs the assignment views switched on and a sample with a completed
 * assignment run, whose batch therefore holds batch peaks. Once for the file,
 * before any test, it looks for the views, then for such a sample. Where the
 * stack has none (the demo bundle ships no runs), it makes its own batch
 * (fixtures/assignment.js): two samples of one demo batch copied into a batch
 * of a scratch workspace, each assigned, and waited for until both runs have
 * folded into the batch's batch peaks; then the batch's pass, for the stages a
 * sample's run never runs (the series). The batch gets a copy of the demo
 * batch's target compounds before the runs, so its rows name targets (Open
 * match). Two samples, since the batch ledger
 * keeps by default the batch peaks seen in two. The workspace is deleted
 * after the file, so the demo data stays as shipped. On a local instance the
 * whole file took about 100 s, the runs and the pass about half of it.
 *
 * Every test skips, saying why, where the views are off (the demo's default,
 * and the CI stack's first run, which switches assignment on in the backend
 * only), in seconds and before any run is made, or where the backend refuses
 * to assign. CI runs it a second time on a frontend recreated with the views
 * on (.github/docker-compose.demo.assignment.yaml), with
 * MASCOPE_E2E_REQUIRE_ASSIGNMENT set: there it fails where it would skip. Two
 * tests also skip on what the batch holds, not the stack: the family's fold,
 * where no batch peak has an isotopologue line, and the series lens, where
 * the batch's series stage has not run (a batch found assigned on the stack,
 * which is read as it is, may not have had its pass).
 */

/** How long the batch's pass may take on a batch of two; seconds locally. */
const PASS_TIMEOUT = 180_000

/**
 * Run the batch's pass (Assign batch) and wait until it has ended, for the
 * stages a sample's run never runs: the series lens reads the series stage's
 * groups. Sent again while another batch run holds the ledger (409), as the
 * fold of the last run can for a moment.
 */
async function assignBatch(api, batchId) {
  let launch
  await expect
    .poll(
      async () => {
        launch = await api.attempt('POST', `/batch-peaks/batch/${batchId}/assign`, {})
        return launch.status
      },
      { timeout: 60_000, intervals: [2_000] }
    )
    .not.toBe(409)
  expect(launch.status, `assign batch -> ${launch.status}: ${JSON.stringify(launch.body)}`).toBe(
    202
  )
  // Until the pass has ended, then how: a pass that stopped reads `failed` or
  // `cancelled`, and the series test would skip on it quietly. `folded_only`
  // is the batch before its first pass, so a pass not started yet waits too.
  let state
  await expect
    .poll(
      async () => {
        state = (await api.get(`/batch-peaks/batch/${batchId}/assignment-status`)).data.state
        return ['running', 'folded_only'].includes(state)
      },
      { timeout: PASS_TIMEOUT, intervals: [2_000] }
    )
    .toBe(false)
  expect(['current', 'behind'], `the batch's pass ended ${state}`).toContain(state)
}

/** The batch every test reads: its place, and the sample whose ledger they open. */
let target
/** The scratch workspace of a batch made here, removed after the file. */
let made

test.beforeAll(async ({ browser, playwright }) => {
  // Two runs of their own take about a minute each on the CI stack, the
  // batch's pass a few more, and the copy and the fold the rest. Set first:
  // the search and the views check before them run under it too, and a stack
  // with the views off still skips in seconds.
  test.setTimeout(2 * RUN_TIMEOUT + PASS_TIMEOUT + 120_000)
  const { api, dispose } = await newApi(playwright)
  try {
    const assigned = await findAssignedSample(api)
    const source = assigned ?? (await findDemoSample(api, { batchSize: 2 }))
    // Whether the views are on, before a run is made for nothing.
    const context = await browser.newContext({
      baseURL: env.baseURL,
      storageState: env.storageStatePath,
      viewport: { width: 1600, height: 900 }
    })
    try {
      const page = await context.newPage()
      await page.goto(
        `/?${new URLSearchParams({
          w: source.workspace.workspace_id,
          d: source.dataset.dataset_id,
          b: source.batch.sample_batch_id,
          tab: 'batch',
          v: '1'
        })}`
      )
      const shown = await assignmentViewsShown(page)
      skipUnlessRequired(!shown, 'The assignment views are switched off on this stack')
    } finally {
      await context.close()
    }
    if (assigned) {
      target = assigned
      return
    }
    made = await newScratch(api)
    target = await assignedCopy(api, made.scratch, source, { folded: true, targets: true })
    await assignBatch(api, target.batch.sample_batch_id)
  } finally {
    await dispose()
  }
})

test.afterAll(async ({ playwright }) => {
  if (!made) return
  const { api, dispose } = await newApi(playwright)
  try {
    await api.delete(`/workspaces/${made.scratch.workspace.workspace_id}`)
  } finally {
    await dispose()
  }
})

/**
 * Open the app on the batch's ledger, Whole batch, or on one of its samples'
 * ledgers, This sample: the scope is the address's `tab` (lib/ledger/scope.js).
 */
async function openLedger(page, target, { sample = false } = {}) {
  const query = new URLSearchParams({
    w: target.workspace.workspace_id,
    d: target.dataset.dataset_id,
    b: target.batch.sample_batch_id,
    ...(sample ? { s: target.sample.sample_item_id } : {}),
    tab: sample ? 'sample' : 'batch',
    v: '1'
  })
  await page.goto(`/?${query}`)
}

/**
 * The ledger's column headers, as the table shows them. The count in the bar
 * above can show while the rows still load, the table not yet drawn, so wait
 * for the table first.
 */
async function headers(page) {
  const cells = page.locator('.ledger .p-datatable thead th')
  await cells.first().waitFor({ timeout: 30_000 })
  return (await cells.allInnerTexts()).map((text) => text.trim().split('\n')[0])
}

test.describe('the assignment ledger', () => {
  test.use({ viewport: { width: 1600, height: 900 } })

  test('opens the batch ledger and a sample ledger, one ledger in both scopes', async ({
    page
  }) => {
    // The batch scope: its count in the bar above, its columns, its chips.
    await openLedger(page, target)
    const count = page.getByTestId('ledger-count')
    await expect(count).toHaveText(/^[\d,]+ batch peaks?$/, { timeout: 30_000 })
    const batchHeaders = await headers(page)
    for (const name of [
      'm/z',
      'Compound',
      'Ion',
      'Max intensity',
      'Tier',
      'Samples',
      'Across the batch'
    ]) {
      expect(batchHeaders).toContain(name)
    }
    expect(batchHeaders).not.toContain('Listed')

    // Multi-select in both scopes: two chips on at once.
    const chip = (name) => page.locator('.tier-stat').filter({ hasText: new RegExp(` ${name}$`) })
    await chip('assigned').click()
    await chip('candidate').click()
    await expect(chip('assigned')).toHaveAttribute('aria-pressed', 'true')
    await expect(chip('candidate')).toHaveAttribute('aria-pressed', 'true')

    // The sample scope: the same count and columns, and its own.
    await openLedger(page, target, { sample: true })
    await expect(count).toHaveText(/^[\d,]+ peaks?$/, { timeout: 30_000 })
    const sampleHeaders = await headers(page)
    for (const name of ['m/z', 'Compound', 'Ion', 'Intensity', 'Tier']) {
      expect(sampleHeaders).toContain(name)
    }
    expect(sampleHeaders).not.toContain('Samples')
    await chip('assigned').click()
    await chip('candidate').click()
    await expect(chip('assigned')).toHaveAttribute('aria-pressed', 'true')
    await expect(chip('candidate')).toHaveAttribute('aria-pressed', 'true')
    // A ledger row with a formula, its verdict cell the button that judges it.
    await expect(
      page.getByRole('button', { name: /Record a verdict|Verification verdict/ }).first()
    ).toBeVisible()
  })

  // The ledger fits its pane at the usual window widths (section 3.3), so its
  // row actions show in full and nothing scrolls sideways under a popover,
  // which PrimeVue hides when a scroll parent of its target scrolls.
  test('fits its pane, and a popover opened from a row action stays open', async ({ page }) => {
    const overflow = () =>
      page
        .locator('.ledger .p-virtualscroller')
        .evaluate((scroller) => scroller.scrollWidth - scroller.clientWidth)
    const add = page.getByRole('button', { name: /^Add .+ to a collection$/ }).first()
    await openLedger(page, target)
    for (const width of [1920, 1600, 1280]) {
      await page.setViewportSize({ width, height: 900 })
      await add.waitFor({ state: 'attached', timeout: 30_000 })
      await expect.poll(overflow, { message: `at ${width} px` }).toBe(0)
    }

    await add.click()
    const popover = page.locator('.p-popover').filter({ hasText: 'Add to collection' })
    await expect(popover).toBeVisible()
    // Long enough for a scroll the click made to have closed it.
    await page.waitForTimeout(1_000)
    await expect(popover).toBeVisible()

    await page.setViewportSize({ width: 1600, height: 900 })
    await openLedger(page, target, { sample: true })
    await add.waitFor({ state: 'attached', timeout: 30_000 })
    await expect.poll(overflow, { message: "the sample's, at 1600 px" }).toBe(0)
  })

  // What stands over the rows (MAS-2017): the bar with the scope switch is one
  // row at the default column widths, and the filter bar two at most, so the
  // rows start high on a small screen. Nothing of the bar runs past its edge.
  test('keeps the rows over the table few on a small screen, in both scopes', async ({ page }) => {
    // Two ledgers to load, each measured at three sizes.
    test.setTimeout(90_000)
    const readings = () =>
      page.evaluate(() => {
        const box = (selector) => document.querySelector(selector).getBoundingClientRect()
        const column = box('.browser-switch')
        const last = (selector) =>
          Math.max(
            ...[...document.querySelectorAll(selector)].map(
              (el) => el.getBoundingClientRect().right
            )
          )
        return {
          bar: box('.switch-bar').height,
          filters: box('.filter-bar').height,
          above: box('.ledger tbody tr .mz-link').top - column.top,
          past: last('.switch-bar button') - column.right,
          // How far the scope's action reaches over the count, on its row.
          over: Math.max(
            ...[...document.querySelectorAll('.run-select, .assign-status, .assign-details-toggle')]
              .map((el) => el.getBoundingClientRect())
              .filter((control) => control.top < box('.count-host').bottom)
              .map((control) => box('.count-host').right - control.left),
            0
          ),
          // The fields are drawn as fields whatever else is on the page: their
          // border once came with a panel the ledger no longer has.
          borders: ['.ledger-search input', '.ledger tbody .p-checkbox-box'].map(
            (selector) => getComputedStyle(document.querySelector(selector)).borderTopWidth
          )
        }
      })
    for (const sample of [false, true]) {
      await openLedger(page, target, { sample })
      await page.getByTestId('ledger-mz').first().waitFor({ timeout: 30_000 })
      for (const [width, height] of [
        [1280, 720],
        [1440, 900],
        [1920, 1080]
      ]) {
        await page.setViewportSize({ width, height })
        const where = `${sample ? 'This sample' : 'Whole batch'} at ${width} px`
        // One row of 30 px controls and its padding; a second adds 30 more.
        await expect.poll(async () => (await readings()).bar, { message: where }).toBeLessThan(45)
        const { filters, above, past, borders } = await readings()
        expect(borders, where).toEqual(['1px', '1px'])
        // A row each for the search and the chips; a third adds 20 or more.
        expect(filters, where).toBeLessThan(75)
        expect(above, where).toBeLessThan(150)
        expect(past, where).toBeLessThanOrEqual(0)
      }
      // Dragged narrower than it starts, the bar wraps before its controls run
      // past the column's edge or over the count.
      for (const width of [480, 440, 400, 360]) {
        await page.locator('.browser-switch').evaluate((column, width) => {
          column.style.width = `${width}px`
        }, width)
        const where = `${sample ? 'This sample' : 'Whole batch'} in a ${width} px column`
        await expect
          .poll(
            async () => {
              const { past, over } = await readings()
              return Math.max(past, over)
            },
            { message: where }
          )
          .toBeLessThanOrEqual(0)
      }
    }
  })

  // The columns and rows (docs/dev/assignment_ledger_and_card.md, sections 3.2
  // and 3.3): the batch ledger opens sorted by its max intensity, brightest
  // first, and a family's caret unfolds its isotopologue lines under it.
  test('opens the batch ledger sorted by intensity, and unfolds a family', async ({ page }) => {
    await openLedger(page, target)
    await expect(page.getByTestId('ledger-count')).toHaveText(/^[\d,]+ batch peaks?$/, {
      timeout: 30_000
    })
    // Sorted by intensity, descending, the header says so.
    const intensity = page.locator('.ledger thead th').filter({ hasText: 'Max intensity' })
    await expect(intensity).toHaveAttribute('aria-sort', 'descending')
    // The compact numbers down the first rows, read back, never rise.
    const values = (await page.getByTestId('intensity-cell').allInnerTexts())
      .slice(0, 8)
      .map((text) => {
        const [, n, unit] = text.trim().match(/^(-?[\d.]+)([kMGT]?)$/) ?? []
        return Number(n) * 1000 ** ['', 'k', 'M', 'G', 'T'].indexOf(unit ?? '')
      })
    expect(values.length).toBeGreaterThan(1)
    for (let i = 1; i < values.length; i++) expect(values[i]).toBeLessThanOrEqual(values[i - 1])

    // A family unfolds from its caret: its lines show under its row.
    const caret = page.getByTestId('family-caret').first()
    const hasFamily = await caret
      .waitFor({ timeout: 10_000 })
      .then(() => true)
      .catch(() => false)
    test.skip(!hasFamily, 'No batch peak of the demo batch has an isotopologue line')
    const lines = Number((await caret.innerText()).trim())
    const subRows = page.locator('.ledger tbody tr.ledger-line')
    await expect(subRows).toHaveCount(0)
    await expect(caret).toHaveAttribute('aria-expanded', 'false')
    await caret.click()
    await expect(caret).toHaveAttribute('aria-expanded', 'true')
    await expect(subRows).toHaveCount(lines)
    // A sub-row carries its label, and no verdict of its own.
    await expect(subRows.first().getByTestId('line-cell')).toBeVisible()
    await expect(subRows.first().locator('.verdict-cell')).toHaveCount(0)
    await caret.click()
    await expect(subRows).toHaveCount(0)
  })

  // The filter bar's choices are the scope's and outlive the pane: opening a
  // sample swaps the batch ledger out, and coming back finds the search and
  // the chips where they were left, while the sample's ledger keeps its own.
  test('keeps a filter set in the batch scope after visiting a sample and coming back', async ({
    page
  }) => {
    await openLedger(page, target)
    const count = page.getByTestId('ledger-count')
    await expect(count).toHaveText(/^[\d,]+ batch peaks?$/, { timeout: 30_000 })
    const search = page.getByTestId('ledger-search')
    const chip = (name) => page.locator('.tier-stat').filter({ hasText: new RegExp(` ${name}$`) })
    const firstChip = page.locator('.tier-stat').first()
    const chipName = (await firstChip.innerText()).replace(/^[\d,]+\s+/, '')

    await firstChip.click()
    await search.fill('C')
    await expect(chip(chipName)).toHaveAttribute('aria-pressed', 'true')
    const rows = page.locator('.ledger .p-datatable tbody tr')
    await expect(rows.first()).toBeVisible()

    // Visit a sample from the ledger itself: its brightest one, in focus.
    await page
      .getByRole('button', { name: 'Open the brightest sample with this peak in focus' })
      .first()
      .click()
    await expect(count).toHaveText(/^[\d,]+ peaks?$/, { timeout: 30_000 })
    // The sample's ledger keeps its own choices.
    await expect(search).toHaveValue('')

    // And back to the batch, as a reader goes: the batch's crumb in the top
    // bar's breadcrumb, which names the sample after it.
    await page.locator('menu.breadcrum button.crumb[data-level="batch"]').click()
    await expect(count).toHaveText(/^[\d,]+ batch peaks?$/, { timeout: 30_000 })
    await expect(search).toHaveValue('C')
    await expect(chip(chipName)).toHaveAttribute('aria-pressed', 'true')

    // And after a reload.
    await page.reload()
    await expect(count).toHaveText(/^[\d,]+ batch peaks?$/, { timeout: 30_000 })
    await expect(search).toHaveValue('C')
    await expect(chip(chipName)).toHaveAttribute('aria-pressed', 'true')
  })

  // A batch row opens the batch peak's card and a sample row the sample's,
  // and each links to the other (section 4.4): from the m/z to the card, a
  // tick of its strip, the sample's card and back up. The keyboard's way in
  // and back is the same card's.
  test("opens a batch peak's card, one of its samples, and the batch peak again", async ({
    page
  }) => {
    test.setTimeout(90_000)
    await openLedger(page, target)
    const count = page.getByTestId('ledger-count')
    await expect(count).toHaveText(/^[\d,]+ batch peaks?$/, { timeout: 30_000 })
    const card = page.getByTestId('batch-peak-card')
    const heading = card.locator('[data-card-heading]')
    await expect(card).toHaveCount(0)

    // Enter on the m/z: the card, with the focus on its heading, and the row
    // not selected for the chart. Escape goes back to the m/z.
    const mz = page.getByTestId('ledger-mz').first()
    await mz.focus()
    await page.keyboard.press('Enter')
    await expect(heading).toBeFocused()
    await expect(page.locator('.ledger tbody tr[aria-selected="true"]')).toHaveCount(0)
    await page.keyboard.press('Escape')
    await expect(mz).toBeFocused()
    await expect(card).toBeVisible()

    // A tick opens its sample's card, which names the batch peak, on This
    // sample: the sample's ledger beside it.
    const formula = (await heading.innerText()).trim()
    await card.getByTestId('strip-tick').first().click()
    const up = page.getByTestId('batch-open-peak')
    await expect(up).toBeVisible({ timeout: 30_000 })
    await expect(count).toHaveText(/^[\d,]+ peaks?$/)
    await expect(card).toHaveCount(0)

    // And back up, with the batch's ledger beside the same card.
    await up.click()
    await expect(heading).toHaveText(formula)
    await expect(heading).toBeFocused()
    await expect(count).toHaveText(/^[\d,]+ batch peaks?$/, { timeout: 30_000 })

    // Closed, the detail says how to open one again, and the focus is back on
    // the row's m/z.
    await page.getByTestId('batch-card-close').click()
    await expect(card).toHaveCount(0)
    await expect(page.getByTestId('detail-card')).toContainText('No batch peak open')
    await expect(mz).toBeFocused()
  })

  // The open card rides in the address: another card in its place is a step
  // of the browser's history, and a reload opens the card again.
  test('goes Back from one batch peak card to the one before, and keeps it over a reload', async ({
    page
  }) => {
    test.setTimeout(90_000)
    await openLedger(page, target)
    const count = page.getByTestId('ledger-count')
    await expect(count).toHaveText(/^[\d,]+ batch peaks?$/, { timeout: 30_000 })
    const heading = page.getByTestId('batch-peak-card').locator('[data-card-heading]')
    const mzs = page.getByTestId('ledger-mz')
    const openCard = () => new URL(page.url()).searchParams.get('bp')

    await mzs.nth(0).click()
    await expect(heading).toBeVisible()
    await expect.poll(openCard).not.toBeNull()
    const first = openCard()
    const firstHeading = (await heading.innerText()).trim()

    await mzs.nth(1).click()
    await expect.poll(openCard).not.toBe(first)

    await page.goBack()
    await expect.poll(openCard).toBe(first)
    await expect(heading).toHaveText(firstHeading)

    await page.reload()
    await expect(count).toHaveText(/^[\d,]+ batch peaks?$/, { timeout: 30_000 })
    await expect(heading).toHaveText(firstHeading, { timeout: 30_000 })
    expect(openCard()).toBe(first)
  })

  // The rows a reading spans (section 3.5): a series badge opens the series
  // lens, the ledger narrowed to the series' batch peaks in step order, each
  // labelled by its step, and Escape gives the ledger back. Needs a batch the
  // series detection has read.
  test('opens the series lens from a series badge, and Escape closes it', async ({ page, api }) => {
    // The batch serves its series as groups once its series stage has run.
    const read = await api.get(`/batch-peaks/batch/${target.batch.sample_batch_id}?min_n_present=1`)
    const servesSeries = (read?.batch_groups ?? []).some((group) => group.kind === 'series')
    test.skip(!servesSeries, "The demo batch's series stage has not run: it serves no series")

    // Wide enough that the ledger keeps its Across the batch column, which a
    // narrow ledger drops first.
    await page.setViewportSize({ width: 2700, height: 1200 })
    await openLedger(page, target)
    const count = page.getByTestId('ledger-count')
    await expect(count).toHaveText(/^[\d,]+ batch peaks?$/, { timeout: 30_000 })
    // Show > Carrying the badge: the series, so a badge is in the first rows.
    await page.getByRole('button', { name: 'Show', exact: true }).click()
    await page.locator('.badge-filter [data-value="series"]').click()
    await page.keyboard.press('Escape')

    await page.getByTestId('lens-series').first().click()

    const bar = page.getByTestId('lens-bar')
    await expect(bar).toBeVisible()
    await expect(page.getByTestId('lens-title')).toHaveText(/series from .*\d+ batch peaks?/)
    await expect(page.locator('.ledger thead th').filter({ hasText: /^Step$/ })).toHaveCount(1)
    const steps = await page.getByTestId('lens-label').allInnerTexts()
    expect(steps.length).toBeGreaterThan(1)
    for (const step of steps) expect(step.trim()).toMatch(/^(root|[+\u2212]\d+ \S+)$/)

    await page.keyboard.press('Escape')
    await expect(bar).toHaveCount(0)
    await expect(count).toHaveText(/^[\d,]+ batch peaks?$/)
  })

  // Add to collection from a listed row (docs/dev/reference_lists_as_target_collections.md,
  // section 5.4): the row's formula and the list's first identity become a
  // target in a collection of the batch, with its InChIKey. Needs a row of
  // the sample's run that a list names. The demo's lists carry no InChIKeys,
  // so where the row's listing has none, the test gives it one on its way to
  // the page: what it checks is that the key the row offers reaches the
  // collection.
  test('adds a listed row to a collection of the batch, with its InChIKey', async ({
    page,
    api
  }) => {
    test.setTimeout(120_000)
    const sampleId = target.sample.sample_item_id
    const run = (await runsOf(api, sampleId)).find((each) => each.status === 'completed')
    const served = await api.get(
      `/peak-assignments/sample/${sampleId}?peak_assignment_run_id=${run.peak_assignment_run_id}&limit=5000`
    )
    const rows = Array.isArray(served) ? served : (served?.data ?? [])
    const analyte = (row) =>
      row.assigned_formula &&
      !['reagent', 'artifact', 'iso_child'].includes(row.role) &&
      row.reference_listing?.name
    const listed =
      rows.find((row) => analyte(row) && row.reference_listing.inchikey) ?? rows.find(analyte)
    test.skip(!listed, "No row of the sample's run is listed")
    const formula = listed.assigned_formula
    const name = listed.reference_listing.name
    // Shaped as an InChIKey, and no compound's: a made-up key, removed with
    // the collection.
    const inchikey = listed.reference_listing.inchikey ?? 'TESTTESTTESTTE-ADDTOCOLLE-N'
    if (!listed.reference_listing.inchikey) {
      await page.route(
        (url) => url.pathname === `/api/peak-assignments/sample/${sampleId}`,
        async (route) => {
          const response = await route.fetch()
          const body = await response.json()
          for (const row of (Array.isArray(body) ? body : body?.data) ?? []) {
            // Every row of the formula, whichever channel and run the
            // ledger shows first: the button picked is the first of them.
            if (row.assigned_formula === formula && row.reference_listing?.name) {
              row.reference_listing = { ...row.reference_listing, inchikey }
            }
          }
          await route.fulfill({ response, json: body })
        }
      )
    }

    // A collection of the batch's own, removed after the test.
    const collection = (
      await api.post('/target/collections', {
        target_collection_name: `e2e-add-${Math.random().toString(36).slice(2, 8)}`,
        workspace_id: target.workspace.workspace_id,
        target_collection_type: 'TARGETS',
        sample_batch_ids: [target.batch.sample_batch_id]
      })
    ).data
    try {
      await openLedger(page, target, { sample: true })
      await expect(page.getByTestId('ledger-count')).toHaveText(/^[\d,]+ peaks?$/, {
        timeout: 30_000
      })
      await page.getByTestId('ledger-search').fill(formula)
      const add = page.getByRole('button', { name: `Add ${formula} to a collection` }).first()
      await add.hover()
      await add.click()

      const popover = page.locator('.p-popover').filter({ hasText: 'Add to collection' })
      await expect(popover).toBeVisible()
      await popover.getByTestId('add-compound-collection').click()
      await page.getByRole('option', { name: collection.target_collection_name }).click()
      await expect(popover.locator('#add-compound-formula')).toHaveValue(formula)
      await expect(popover.locator('#add-compound-inchikey')).toHaveValue(inchikey)
      if (!(await popover.locator('#add-compound-name').isDisabled())) {
        await expect(popover.locator('#add-compound-name')).toHaveValue(name)
      }
      await popover.getByRole('button', { name: /^(Create|Add)$/ }).click()
      await expect(popover).toBeHidden({ timeout: 30_000 })

      // In the collection, with the structure the list gave.
      await expect
        .poll(
          async () => {
            const read = await api.get(`/target/collections/${collection.target_collection_id}`)
            return ((read?.data ?? read)?.target_compounds ?? []).map((each) => each.inchikey)
          },
          { timeout: 30_000 }
        )
        .toContain(inchikey)
    } finally {
      await api.delete(
        `/target/collections/${collection.target_collection_id}?delete_orphan_compounds=true`
      )
    }
  })
})

/**
 * The chemistry-first main area (MAS-713): the sample strip, the ledger and the
 * detail, with no tabs. Here rather than a file of its own: this file is one CI
 * runs with the assignment views on.
 */
test.describe('the chemistry-first main area', () => {
  test.use({ viewport: { width: 1600, height: 900 } })

  /** The x-axis tick labels a Plotly chart draws now: SVG text, which has no innerText. */
  const ticks = (chart) => chart.locator('.xtick text').allTextContents()

  test('opens a batch on its ledger, with rows and no further click, and no tabs', async ({
    page
  }) => {
    // The batch alone, as the outline opens it: no tab, no sample.
    await page.goto(
      `/?${new URLSearchParams({
        w: target.workspace.workspace_id,
        d: target.dataset.dataset_id,
        b: target.batch.sample_batch_id,
        v: '1'
      })}`
    )
    await expect(page.getByTestId('ledger-count')).toHaveText(/^[\d,]+ batch peaks?$/, {
      timeout: 30_000
    })
    await expect(page.locator('.ledger .p-datatable tbody tr').first()).toBeVisible()
    const scopes = page.getByRole('group', { name: 'Ledger scope' })
    await expect(scopes.getByRole('button', { name: 'Whole batch' })).toHaveAttribute(
      'aria-pressed',
      'true'
    )
    // No sample is focused yet, so This sample waits for one.
    await expect(scopes.getByRole('button', { name: 'This sample' })).toBeDisabled()
    await expect(page.getByTestId('detail-column')).toBeVisible()
    await expect(page.getByRole('tab')).toHaveCount(0)
  })

  test('opens the sample table from the strip and folds it again', async ({ page }) => {
    await openLedger(page, target)
    const tab = page.getByTestId('sample-strip-tab')
    await expect(tab).toHaveAttribute('aria-expanded', 'false')
    await expect(page.getByTestId('sample-strip-count')).toHaveText(/^[\d,]+ samples?$/)
    const table = page.locator('#sample-strip-table .p-datatable')
    await expect(table).toHaveCount(0)

    await tab.click()
    await expect(tab).toHaveAttribute('aria-expanded', 'true')
    await expect(table).toBeVisible()
    // Open, it is the sample table: picking a sample names it on the strip.
    await table.locator('tbody tr').first().click()
    await expect(page.getByTestId('sample-strip-focus')).not.toHaveText('No sample selected')

    // And it stays open through a reload.
    await page.reload()
    await expect(page.locator('#sample-strip-table .p-datatable')).toBeVisible({
      timeout: 30_000
    })
    await page.getByTestId('sample-strip-tab').click()
    await expect(page.locator('#sample-strip-table')).toHaveCount(0)
  })

  test("switches between This sample and Whole batch, the ledger's rows with it", async ({
    page
  }) => {
    await openLedger(page, target, { sample: true })
    const count = page.getByTestId('ledger-count')
    await expect(count).toHaveText(/^[\d,]+ peaks?$/, { timeout: 30_000 })
    const scopes = page.getByRole('group', { name: 'Ledger scope' })

    await scopes.getByRole('button', { name: 'Whole batch' }).click()
    await expect(count).toHaveText(/^[\d,]+ batch peaks?$/, { timeout: 30_000 })
    // The sample stays focused: the strip still names it.
    await expect(page.getByTestId('sample-strip-focus')).not.toHaveText('No sample selected')

    await scopes.getByRole('button', { name: 'This sample' }).click()
    await expect(count).toHaveText(/^[\d,]+ peaks?$/, { timeout: 30_000 })

    // Each switch is a step of the browser's history.
    await page.goBack()
    await expect(count).toHaveText(/^[\d,]+ batch peaks?$/, { timeout: 30_000 })
  })

  test('updates the spectrum and the time series as a row of This sample is opened', async ({
    page
  }) => {
    // The sample's peaks, its ledger and then the family's series, in turn.
    test.setTimeout(90_000)
    await openLedger(page, target, { sample: true })
    await expect(page.getByTestId('ledger-count')).toHaveText(/^[\d,]+ peaks?$/, {
      timeout: 30_000
    })
    const spectrum = page.locator('#ChartSampleSpectrum')
    await expect(spectrum.locator('.xtick').first()).toBeVisible({ timeout: 30_000 })
    const before = await ticks(spectrum)

    // A row with an assigned formula: only one offers Curate.
    const row = page
      .locator('.ledger tbody tr')
      .filter({
        has: page.getByRole('button', { name: 'Curate: search other formulas for this peak' })
      })
      .first()
    await row.getByTestId('ledger-mz').click()

    // The spectrum zooms to the peak, and its family's time series is drawn.
    await expect.poll(() => ticks(spectrum), { timeout: 30_000 }).not.toEqual(before)
    const series = page.locator('#ChartAssignmentTimeseries')
    await expect(series.locator('.legendtext').first()).toBeVisible({ timeout: 30_000 })
  })

  // Open match on a target row (MAS-1772): the one way into the Match view,
  // and with it the match-parameter drawer, in this layout.
  test("opens a target row's match from its menu, the match parameters there, and back", async ({
    page
  }) => {
    test.setTimeout(90_000)
    await openLedger(page, target, { sample: true })
    await expect(page.getByTestId('ledger-count')).toHaveText(/^[\d,]+ peaks?$/, {
      timeout: 30_000
    })
    // The chip is drawn once the rows are in, a moment after the count. The
    // batch made here gets a copy of the demo batch's target compounds
    // (assignedCopy), so where the views are required a missing chip fails.
    const chip = page.getByTestId('targets-chip')
    const targets = await chip.waitFor({ timeout: 15_000 }).then(
      () => true,
      () => false
    )
    skipUnlessRequired(!targets, "No row of this sample's ledger names a target")
    await chip.click()
    await expect(chip).toHaveAttribute('aria-pressed', 'true')

    // The same menu from the "..." at the row's end, Shift+F10 on the row and a
    // right-click (MAS-157).
    const row = page.locator('.ledger tbody tr').first()
    const open = page.getByRole('menuitem', { name: 'Open match' })
    // The menu takes the keys once it has faded in, so Escape waits for that.
    const keys = page.locator('.p-contextmenu-root-list')
    await row.hover()
    await row.getByRole('button', { name: /^Actions for peak/ }).click()
    await expect(open).toBeVisible()
    await expect(keys).toBeFocused()
    await page.keyboard.press('Escape')
    await expect(open).toHaveCount(0)
    await expect(row).toBeFocused()
    await page.keyboard.press('Shift+F10')
    await expect(open).toBeVisible()
    await expect(keys).toBeFocused()
    await page.keyboard.press('Escape')
    await expect(open).toHaveCount(0)

    await row.click({ button: 'right' })
    await open.click()

    const match = page.getByTestId('detail-match')
    await expect(match).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('#detail-heading')).toHaveText('Match')
    // The match loads after the view shows: its isotopes first, then its
    // parameters.
    await expect(match.locator('.p-datatable tbody tr').first()).toBeVisible({ timeout: 30_000 })
    await match.locator('button:has(.pi-sliders-h)').click()
    await expect(page.locator('.p-drawer').filter({ hasText: 'Match parameters' })).toBeVisible()
    await page.keyboard.press('Escape')

    await page.getByTestId('match-back').click()
    await expect(match).toHaveCount(0)
    await expect(page.getByTestId('detail-card')).toBeVisible()
  })

  test('draws the batch chart under the spectrum once a row of Whole batch is plotted', async ({
    page
  }) => {
    await openLedger(page, target)
    await expect(page.getByTestId('ledger-count')).toHaveText(/^[\d,]+ batch peaks?$/, {
      timeout: 30_000
    })
    const series = page.getByTestId('detail-series')
    await expect(series.locator('#ChartBatchAssignments')).toHaveCount(0)

    await page.locator('.ledger tbody tr').first().locator('td .p-checkbox').click()
    const chart = series.locator('#ChartBatchAssignments')
    await expect(chart).toBeVisible({ timeout: 30_000 })
    await expect(chart.locator('.legendtext').first()).toBeVisible({ timeout: 30_000 })
  })
})
