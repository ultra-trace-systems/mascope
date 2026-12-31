import { test, expect } from './fixtures'

/**
 * The top bar's breadcrumb is the one spelling of where you are (MAS-155):
 * at the deepest level of the Targets view it names the workspace, dataset,
 * batch, sample, target collection and open ion, on one line at 1280px with
 * the sidebar as a rail, and no pane header under it names the batch again.
 * The arrows beside the sample step the spectrum to another sample.
 *
 * Reads the demo data and changes nothing: it finds a sample with a matched
 * ion through the API and opens that location by URL.
 */

/** The first demo sample with a matched ion, in a batch of two or more samples. */
async function searchDeepest(api) {
  for (const workspace of (await api.get('/workspaces')).data) {
    const datasets = (await api.get(`/workspaces/${workspace.workspace_id}/datasets`)).data
    for (const dataset of datasets) {
      const batches = (await api.get(`/sample/batches?dataset_id=${dataset.dataset_id}`)).data
      for (const batch of batches) {
        const samples = (await api.get(`/samples?sample_batch_id=${batch.sample_batch_id}`)).data
        if (samples.length < 2) continue
        for (const sample of samples.slice(0, 3)) {
          const collections = (
            await api.get(`/match/records/collection?sample_item_id=${sample.sample_item_id}`)
          ).data
          for (const collection of collections) {
            const ions = (
              await api.post('/match/records/ion', {
                sample_item_ids: [sample.sample_item_id],
                target_collection_id: collection.target_collection_id
              })
            ).data
            const ion = ions.find((i) => i.match?.match_score > 0)
            if (ion) return { workspace, dataset, batch, samples, sample, collection, ion }
          }
        }
      }
    }
  }
  return null
}

const link = (found, extra = {}) =>
  `/?${new URLSearchParams({
    w: found.workspace.workspace_id,
    d: found.dataset.dataset_id,
    b: found.batch.sample_batch_id,
    s: found.sample.sample_item_id,
    v: '1',
    ...extra
  })}`

const breadcrumb = (page) => page.locator('menu.breadcrum')
const crumbs = (page) => breadcrumb(page).locator('button.crumb')
const param = async (page, key) =>
  new URLSearchParams(await page.evaluate(() => window.location.search)).get(key)

// Searched once per worker: the `api` fixture is per test, so not in beforeAll.
let found

test.describe('the breadcrumb at 1280px', () => {
  test.use({ viewport: { width: 1280, height: 720 } })

  test.beforeEach(async ({ api }) => {
    // A link to an open match converges level by level, one read each.
    test.slow()
    found ??= await searchDeepest(api)
    test.skip(!found, 'The demo data has no sample with a matched ion in a batch of two')
  })

  test('names the whole chain on one line, and no pane header names the batch', async ({
    page
  }) => {
    await page.goto(
      link(found, { c: found.collection.target_collection_id, vi: found.ion.target_ion_id })
    )

    await expect(page.locator('aside.sidebar.rail')).toBeVisible()
    // Down to the open ion, the deepest level, where the person is.
    await expect(crumbs(page)).toHaveCount(6, { timeout: 60_000 })
    const deepest = crumbs(page).last()
    await expect(deepest).toHaveAttribute('aria-current', 'location')
    await expect(deepest).toHaveAttribute('data-level', 'ions')
    await expect(breadcrumb(page).locator('[data-level="samples"].crumb')).toContainText(
      found.sample.sample_item_name.slice(0, 10)
    )
    await expect(breadcrumb(page).locator('[data-level="collection"].crumb')).toContainText(
      found.collection.target_collection_name.slice(0, 10)
    )

    // One line: every crumb on the same row, inside the window.
    const boxes = await crumbs(page).evaluateAll((buttons) =>
      buttons.map((button) => button.getBoundingClientRect().toJSON())
    )
    const tops = boxes.map((box) => Math.round(box.top))
    expect(Math.max(...tops) - Math.min(...tops)).toBeLessThanOrEqual(2)
    expect(Math.max(...boxes.map((box) => box.right))).toBeLessThanOrEqual(1280)
    const bar = await breadcrumb(page).boundingBox()
    expect(bar.height).toBeLessThan(2 * boxes[0].height)

    // The panes say what they list; the batch is the breadcrumb's alone.
    const headers = page.locator('.p-panel-header')
    await expect(headers.filter({ hasText: 'Ions' }).first()).toBeVisible()
    for (const text of await headers.allInnerTexts()) {
      expect(text).not.toContain(found.batch.sample_batch_name)
    }
    await expect(page.getByRole('button', { name: 'Collections' })).toBeVisible()
  })

  test('steps the spectrum to the next sample from its arrows', async ({ page }) => {
    await page.goto(link(found, { tab: 'sample' }))
    const sampleCrumb = breadcrumb(page).locator('[data-level="samples"].crumb')
    await expect(sampleCrumb).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('#ChartSampleSpectrum')).toBeVisible({ timeout: 30_000 })

    // The open sample is at one end of the list or the other: step away from it.
    const next = breadcrumb(page).getByRole('button', { name: 'Next sample', exact: true })
    const previous = breadcrumb(page).getByRole('button', { name: 'Previous sample', exact: true })
    const arrow = (await next.isEnabled()) ? next : previous
    await expect(arrow).toBeEnabled()

    const others = found.samples.filter((s) => s.sample_item_id !== found.sample.sample_item_id)
    const spectrum = page.waitForResponse((response) =>
      others.some((s) => response.url().includes(`/samples/${s.sample_item_id}/`))
    )
    await arrow.click()

    const loaded = await spectrum
    const to = others.find((s) => loaded.url().includes(`/samples/${s.sample_item_id}/`))
    await expect.poll(() => param(page, 's')).toBe(to.sample_item_id)
    await expect(sampleCrumb).toContainText(to.sample_item_name.slice(0, 10))
    await expect(page.locator('#ChartSampleSpectrum')).toBeVisible()
  })
})
