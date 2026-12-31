import { test, expect, newApi } from './fixtures'
import { assignmentViewsShown, findDemoSample } from './fixtures/assignment'

/**
 * With the assignment views off, an open batch keeps the targeted layout, as
 * decision D2 froze it: the sample table over the target browser, beside the
 * Batch, Sample and Match tabs. The chemistry-first main area (MAS-713) is
 * the views' alone; ledger.spec.js drives it where they are on, and this file
 * skips there.
 */

let place
test.beforeAll(async ({ playwright }) => {
  const { api, dispose } = await newApi(playwright)
  try {
    place = await findDemoSample(api)
  } finally {
    await dispose()
  }
})

test.describe('the main area with the assignment views off', () => {
  test.use({ viewport: { width: 1600, height: 900 } })

  test('keeps the sample table, the target browser and the chart tabs', async ({ page }) => {
    await page.goto(
      `/?${new URLSearchParams({
        w: place.workspace.workspace_id,
        d: place.dataset.dataset_id,
        b: place.batch.sample_batch_id,
        v: '1'
      })}`
    )
    test.skip(await assignmentViewsShown(page), 'The assignment views are on on this stack')

    for (const name of [/Batch$/, /Sample$/, /Match$/]) {
      await expect(page.getByRole('tab', { name })).toHaveCount(1)
    }
    // The sample table where it always was, by its panel's label: the Raw files
    // list stays in the main area hidden, its own table first in the page.
    await expect(page.getByText(/Samples \(\d+/).first()).toBeVisible({ timeout: 30_000 })
    await expect(page.getByTestId('sample-strip')).toHaveCount(0)
    await expect(page.getByTestId('detail-column')).toHaveCount(0)
    await expect(page.getByRole('group', { name: 'Ledger scope' })).toHaveCount(0)
  })
})
