import { test, expect } from './fixtures'

/**
 * A click on a row of the sample table selects the sample wherever it lands
 * (MAS-2015). A button shown on hover, under the pointer, used to take it:
 * only a real pointer over a laid-out row shows that. Reads the demo data and
 * changes nothing.
 */

/** The first demo batch with three samples or more. */
async function findBatch(api) {
  for (const workspace of (await api.get('/workspaces')).data) {
    const datasets = (await api.get(`/workspaces/${workspace.workspace_id}/datasets`)).data
    for (const dataset of datasets) {
      const batches = (await api.get(`/sample/batches?dataset_id=${dataset.dataset_id}`)).data
      for (const batch of batches) {
        const samples = (await api.get(`/samples?sample_batch_id=${batch.sample_batch_id}`)).data
        if (samples.length >= 3) return { workspace, dataset, batch, samples }
      }
    }
  }
  return null
}

/** Open the batch with its sample table unfolded, and return the table's rows. */
async function openTable(page, { workspace, dataset, batch }) {
  await page.goto(
    `/?${new URLSearchParams({
      w: workspace.workspace_id,
      d: dataset.dataset_id,
      b: batch.sample_batch_id,
      tab: 'batch',
      v: '2'
    })}`
  )
  await page.locator('#instrument-selector').waitFor({ state: 'attached', timeout: 30_000 })

  // Where the assignment views are on, the table is folded to a strip.
  const tab = page.getByTestId('sample-strip-tab')
  const rows = page.locator('.browser tbody tr[data-p-selectable-row="true"]')
  await expect(rows.or(tab).first()).toBeVisible({ timeout: 30_000 })
  if ((await tab.count()) && (await tab.getAttribute('aria-expanded')) === 'false') {
    await tab.click()
  }
  await expect(rows.nth(2)).toBeVisible({ timeout: 30_000 })
  return rows
}

test.describe('the sample table', () => {
  test.use({ viewport: { width: 1920, height: 1080 } })
  // A dev server takes most of the default 30 s to load the page.
  test.setTimeout(60_000)

  test('selects the sample clicked, across its row, and copies its name from the menu', async ({
    page,
    api
  }) => {
    const found = await findBatch(api)
    test.skip(!found, 'The demo data has no batch with three samples')
    const rows = await openTable(page, found)
    // The element of the text alone: a wrapper's box could take in a hidden button.
    const nameOf = (row) => row.locator('.field-row span:not(:has(*))').first()
    // The focused sample, by the address. Told by its name: that is what the
    // row shows, in whatever order the table is sorted.
    const focused = async () => {
      const id = await page.evaluate(() => new URLSearchParams(window.location.search).get('s'))
      return found.samples.find((sample) => sample.sample_item_id === id)?.sample_item_name
    }

    /** Point at a place of a row, let what hovering shows appear, and click. */
    const clickAt = async (row, x, y) => {
      await page.mouse.move(x, y, { steps: 3 })
      await expect(row).toHaveCSS('cursor', 'pointer')
      await page.mouse.click(x, y)
    }

    // The horizontal middle of a row.
    const middle = await rows.nth(1).boundingBox()
    await clickAt(rows.nth(1), middle.x + middle.width / 2, middle.y + middle.height / 2)
    await expect(rows.nth(1)).toHaveAttribute('aria-selected', 'true')
    const clicked = (await nameOf(rows.nth(1)).textContent()).trim()
    await expect.poll(focused, { timeout: 10_000 }).toBe(clicked)

    // Right after the end of a name, where the copy button used to appear.
    const name = nameOf(rows.nth(0))
    const text = await name.boundingBox()
    await clickAt(rows.nth(0), text.x + text.width + 16, text.y + text.height / 2)
    await expect(rows.nth(0)).toHaveAttribute('aria-selected', 'true')
    await expect(page.locator('.browser tbody tr[aria-selected="true"]')).toHaveCount(1)

    // Ctrl adds one row, Shift takes the rows between.
    await rows.nth(2).click({ modifiers: ['Control'] })
    await expect(rows.nth(1)).toHaveAttribute('aria-selected', 'false')
    await expect(page.locator('.browser tbody tr[aria-selected="true"]')).toHaveCount(2)
    await rows.nth(0).click()
    await rows.nth(2).click({ modifiers: ['Shift'] })
    await expect(page.locator('.browser tbody tr[aria-selected="true"]')).toHaveCount(3)

    await rows.nth(0).click()
    await rows.nth(0).click({ button: 'right' })
    await page.getByRole('menuitem', { name: 'Copy name', exact: true }).click()
    await expect
      .poll(() => page.evaluate(() => navigator.clipboard.readText()))
      .toBe((await name.textContent()).trim())

    // The list ends at its last row: a row is as high as the scroller reckons.
    const scroller = page.locator('.browser .p-virtualscroller').first()
    const last = scroller.locator('tbody tr[data-p-selectable-row="true"]').last()
    await expect
      .poll(
        async () => {
          await scroller.evaluate((el) => el.scrollTo(0, el.scrollHeight))
          const [box, row] = [await scroller.boundingBox(), await last.boundingBox()]
          return Math.abs(box.y + box.height - (row.y + row.height))
        },
        { timeout: 10_000 }
      )
      .toBeLessThan(5)
  })

  test('ends a value too long for its column in an ellipsis', async ({ page, api }) => {
    const found = await findBatch(api)
    test.skip(!found, 'The demo data has no batch with three samples')
    // The demo samples carry no attributes of their own: give the page some.
    const note = 'A custom attribute longer than its column'
    await page.route(/\/samples\?/, async (route) => {
      const response = await route.fetch()
      const json = await response.json()
      for (const sample of json.data) sample.sample_item_attributes = { note }
      await route.fulfill({ response, json })
    })
    // The columns as the customizer stores them: one of each kind of value.
    await page.addInitScript(() => {
      const columns = [
        { field: 'sample_item_name', kind: 'standard', label: 'Sample', type: 'string' },
        { field: 'filename', kind: 'standard', label: 'Filename', type: 'string' },
        { field: 'note', kind: 'custom', label: 'Note', type: 'string' }
      ]
      const config = { columns, sortField: 'sample_item_name', sortOrder: 1 }
      localStorage.setItem('mascope.browser.sample.tableConfig', JSON.stringify(config))
    })
    const rows = await openTable(page, found)
    // The table shares its spare width out again, so narrow the fields themselves.
    await page.addStyleTag({ content: '.browser td > .field { width: 60px }' })

    const values = rows.nth(0).locator('td > .field > span:first-child')
    await expect(values).toHaveCount(3)
    await expect(values.nth(2)).toHaveText(note)
    for (const value of await values.all()) {
      await expect(value).toHaveCSS('text-overflow', 'ellipsis')
      // The text is cut by its own box, which draws the "...", not by the field's.
      await expect
        .poll(() =>
          value.evaluate((el) => ({
            cut: el.scrollWidth > el.clientWidth,
            inside:
              el.getBoundingClientRect().right <= el.parentElement.getBoundingClientRect().right
          }))
        )
        .toEqual({ cut: true, inside: true })
    }
  })
})
