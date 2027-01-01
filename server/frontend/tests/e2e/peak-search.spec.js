import { test, expect } from './fixtures'
import { assignmentViewsShown, demoBatches } from './fixtures/assignment'

/**
 * The composition search beside the peak browser in the targeted layout
 * (the Sample tab with the assignment views off) searches on demand
 * (MAS-316): browsing peaks posts no search, and *Search compositions*
 * searches the focused one. It used to post one search per peak stop.
 *
 * Reads the demo data and changes nothing. Skips, saying why, on a stack with
 * the assignment views on, where the Sample tab is the assignment workspace
 * and the search opens only when the user asks for it.
 */

const SEARCH = /\/cheminfo\/mz\/match\/sample\//

/** The first demo sample, with where it is. */
async function demoSample(api) {
  for await (const place of demoBatches(api)) {
    const samples = (await api.get(`/samples?sample_batch_id=${place.batch.sample_batch_id}`)).data
    if (samples.length > 0) return { ...place, sample: samples[0] }
  }
  return null
}

test('browsing peaks in the targeted layout searches nothing until asked', async ({
  page,
  api
}) => {
  const found = await demoSample(api)
  test.skip(!found, 'The stack has no demo sample')

  const searches = []
  page.on('request', (request) => {
    if (request.method() === 'POST' && SEARCH.test(request.url())) searches.push(request.url())
  })

  await page.goto(
    `/?${new URLSearchParams({
      w: found.workspace.workspace_id,
      d: found.dataset.dataset_id,
      b: found.batch.sample_batch_id,
      s: found.sample.sample_item_id,
      tab: 'sample',
      v: '1'
    })}`
  )
  test.skip(
    await assignmentViewsShown(page),
    'The assignment views are on: the Sample tab is the assignment workspace'
  )

  const button = page.getByRole('button', { name: 'Search compositions' })
  await expect(button).toBeVisible({ timeout: 30_000 })
  // The peak browser's rows: the table with an m/z column, beside the search.
  const rows = page
    .locator('.p-datatable')
    .filter({ has: page.getByRole('columnheader', { name: 'm/z', exact: true }) })
    .first()
    .locator('tbody tr[id]')
  await expect(rows.nth(2)).toBeVisible()

  for (const index of [0, 1, 2]) {
    await rows.nth(index).click()
    await expect(rows.nth(index)).toHaveAttribute('data-p-selected', 'true')
  }
  // Past the search's debounce (800 ms unless the server sets another), which
  // is when a search following the focus would have been posted.
  await page.waitForTimeout(2_000)
  expect(searches).toEqual([])
  await expect(page.getByText('Not searched yet')).toBeVisible()

  const posted = page.waitForRequest(
    (request) => request.method() === 'POST' && SEARCH.test(request.url())
  )
  await button.click()
  await posted
  expect(searches).toHaveLength(1)
  await expect(page.getByText('Not searched yet')).toBeHidden()
})
