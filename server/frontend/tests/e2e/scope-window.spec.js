import { test, expect } from './fixtures'

/**
 * The window scope (MAS-1025): a window brushed on the scope strip's coverage
 * strip narrows the sample list, and the address bar, a reload and a shared
 * link carry it. Reads the demo data and changes nothing.
 */

/** The address bar's query value for one key, or null. */
const param = async (page, key) =>
  new URLSearchParams(await page.evaluate(() => window.location.search)).get(key)

/** The first demo batch with two samples or more. */
async function searchDemoBatch(api) {
  for (const workspace of (await api.get('/workspaces')).data) {
    const datasets = (await api.get(`/workspaces/${workspace.workspace_id}/datasets`)).data
    for (const dataset of datasets) {
      const batches = (await api.get(`/sample/batches?dataset_id=${dataset.dataset_id}`)).data
      for (const batch of batches) {
        const samples = (await api.get(`/samples?sample_batch_id=${batch.sample_batch_id}`)).data
        if (samples.length >= 2) return { workspace, dataset, batch, samples }
      }
    }
  }
  return null
}

const batchUrl = ({ workspace, dataset, batch }) =>
  `/?${new URLSearchParams({
    w: workspace.workspace_id,
    d: dataset.dataset_id,
    b: batch.sample_batch_id,
    tab: 'batch',
    v: '2'
  })}`

const waitForApp = (page) =>
  page.locator('#instrument-selector').waitFor({ state: 'attached', timeout: 30_000 })

/** What the strip counts: "N of M samples" with a window, "M samples" without. */
const count = (page) => page.getByTestId('scope-count')

test.describe('the window scope', () => {
  test('a brushed window narrows the list, and a reload and a shared link bring it back', async ({
    page,
    api
  }) => {
    const found = await searchDemoBatch(api)
    test.skip(!found, 'The demo data has no batch with two samples')
    const total = found.samples.length
    await page.goto(batchUrl(found))
    await waitForApp(page)

    const strip = page.getByTestId('coverage-strip').locator('svg')
    await expect(count(page)).toHaveText(`${total} samples`, { timeout: 30_000 })

    // Brush from 60 % of the strip back past its left end: the window starts
    // at the batch's first sample, so it holds one sample at least.
    const box = await strip.boundingBox()
    await page.mouse.move(box.x + box.width * 0.6, box.y + box.height / 2)
    await page.mouse.down()
    await page.mouse.move(box.x + box.width * 0.3, box.y + box.height / 2, { steps: 5 })
    await page.mouse.move(box.x - 10, box.y + box.height / 2, { steps: 5 })
    await page.mouse.up()

    await expect(count(page)).toHaveText(new RegExp(`^\\d+ of ${total} samples$`))
    const narrowed = await count(page).textContent()
    const inWindow = Number(narrowed.split(' ')[0])
    expect(inWindow).toBeGreaterThan(0)
    // The sample list holds the window's samples alone.
    await expect(page.getByText(new RegExp(`Samples \\(${inWindow}[,)]`))).toBeVisible()
    await expect(page.getByTestId('scope-window')).toHaveAttribute('aria-pressed', 'true')

    // The window lands in the address bar.
    await expect.poll(() => param(page, 'win'), { timeout: 10_000 }).not.toBeNull()
    const brushed = await param(page, 'win')
    const url = page.url()

    // A reload brings the window and the narrowed list back.
    await page.reload()
    await waitForApp(page)
    await expect(count(page)).toHaveText(narrowed, { timeout: 30_000 })
    expect(await param(page, 'win')).toBe(brushed)

    // So does the shared link, with nothing of this browser's own to go by.
    await page.evaluate(() => window.localStorage.clear())
    await page.goto('about:blank')
    await page.goto(url)
    await waitForApp(page)
    await expect(count(page)).toHaveText(narrowed, { timeout: 30_000 })
    await page.getByRole('button', { name: 'Copy link to this view' }).click()
    const shared = await page.evaluate(() => navigator.clipboard.readText())
    expect(new URL(shared).searchParams.get('win')).toBe(brushed)

    // Clear: the whole batch again, and no window in the address.
    await page.getByTestId('scope-clear').click()
    await expect(count(page)).toHaveText(`${total} samples`)
    await expect.poll(() => param(page, 'win')).toBeNull()
  })
})
