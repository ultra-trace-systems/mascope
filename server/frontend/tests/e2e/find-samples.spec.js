import { test, expect, outline, outlineName, sidebar } from './fixtures'

// The finder, against the demo data: a filter on its instrument finds the
// samples its acquisition batches hold, comes back with a reload and a shared
// link, and makes a batch that a refresh then has nothing to add to.

const param = (page, key) => new URL(page.url()).searchParams.get(key)
const filterInAddress = (page) => JSON.parse(param(page, 'f') ?? 'null')

const waitForApp = (page) =>
  page.locator('#instrument-selector').waitFor({ state: 'attached', timeout: 30_000 })

const count = (page) => page.getByTestId('finder-count')
const facet = (page, clause) => page.getByTestId(`facet-${clause}`)
const samples = (n) => `${n.toLocaleString('en-US')} sample${n === 1 ? '' : 's'}`

/**
 * An instrument of the demo data, and the samples in its acquisition batches,
 * read batch by batch: what the finder should find, from other routes than
 * the finder's own.
 */
async function acquired(api) {
  for (const workspace of (await api.get('/workspaces')).data) {
    if (!workspace.is_system) continue
    const rows = []
    const datasets = (await api.get(`/workspaces/${workspace.workspace_id}/datasets`)).data ?? []
    for (const dataset of datasets.filter((d) => d.dataset_type === 'ACQUISITION')) {
      const batches = (await api.get(`/sample/batches?dataset_id=${dataset.dataset_id}`)).data ?? []
      for (const batch of batches) {
        rows.push(...(await api.get(`/samples?sample_batch_id=${batch.sample_batch_id}`)).data)
      }
    }
    if (rows.length) return rows
  }
  return []
}

test.describe('Find samples', () => {
  // Key by key into the picker itself: it reads a date out of a half-typed one.
  test('a typed date is the day typed', async ({ page }) => {
    await page.goto('/?v=3&to=find-samples')
    await waitForApp(page)
    const type = async (label, day) => {
      const box = page.getByRole('combobox', { name: label })
      await box.click()
      await expect(box).toHaveAttribute('aria-expanded', 'true')
      await box.pressSequentially(day, { delay: 50 })
      await expect(box).toHaveValue(day)
      await box.press('Tab')
      await expect(box).toHaveValue(day)
    }
    await type('First day', '2025-08-10')
    await type('Last day', '2025-08-25')
    await expect
      .poll(() => filterInAddress(page)?.datetime_utc)
      .toEqual({ from: '2025-08-10T00:00:00Z', to: '2025-08-26T00:00:00Z' })
  })

  test('a filter finds the samples, comes back with the link, and makes a batch to refresh', async ({
    page,
    api,
    scratch
  }) => {
    test.slow()
    const rows = await acquired(api)
    test.skip(!rows.length, 'The demo data has no acquisition samples')
    // One polarity keeps the batch under the count the server asks about.
    const polarity = '-'
    const chosen = rows.filter((row) => row.polarity === polarity)
    expect(chosen.length).toBeGreaterThan(0)
    expect(chosen.length).toBeLessThan(rows.length)

    // The workspace was made after the page opened.
    await page.reload()
    await waitForApp(page)
    await sidebar(page).getByRole('button', { name: 'Find samples' }).click()
    await expect.poll(() => param(page, 'to')).toBe('find-samples')

    // The demo's instrument, then one polarity of it.
    const instrument = facet(page, 'instrument').getByRole('button').first()
    await expect(instrument).toBeVisible({ timeout: 30_000 })
    await instrument.click()
    await expect(instrument).toHaveAttribute('aria-pressed', 'true')
    await expect(count(page)).toHaveText(samples(rows.length))

    const negative = facet(page, 'polarity').getByRole('button', { name: /Negative/ })
    await expect(negative).toContainText(String(chosen.length))
    await negative.click()
    await expect(count(page)).toHaveText(samples(chosen.length))

    // A reload brings the filter back, and so does the link alone.
    await expect.poll(() => filterInAddress(page)?.polarity).toEqual([polarity])
    const filter = filterInAddress(page)
    const url = page.url()
    await page.reload()
    await waitForApp(page)
    await expect(count(page)).toHaveText(samples(chosen.length), { timeout: 30_000 })
    await page.evaluate(() => window.localStorage.clear())
    await page.goto('about:blank')
    await page.goto(url)
    await waitForApp(page)
    await expect(count(page)).toHaveText(samples(chosen.length), { timeout: 30_000 })
    await expect(negative).toHaveAttribute('aria-pressed', 'true')
    expect(filterInAddress(page)).toEqual(filter)

    // The filter makes a batch in the scratch workspace.
    await page.getByRole('button', { name: 'Create batch from this filter' }).click()
    const dialog = page.getByRole('dialog', { name: 'Create batch from this filter' })
    await expect(dialog.getByTestId('from-filter-count')).toHaveText(samples(chosen.length))
    await dialog.getByRole('combobox', { name: 'Workspace' }).click()
    await page.getByRole('option', { name: scratch.workspace.workspace_name }).click()
    await expect(dialog.getByRole('combobox', { name: 'Dataset' })).toHaveText(
      scratch.dataset.dataset_name
    )
    const name = `e2e-found-${scratch.id}`
    await dialog.getByLabel('Name', { exact: true }).fill(name)
    await dialog.getByRole('button', { name: 'Create', exact: true }).click()
    await expect(page.getByTestId('finder-outcome')).toContainText(samples(chosen.length))

    // It fills in the background, with the samples the filter found.
    const batch = async () =>
      (await api.get(`/sample/batches?dataset_id=${scratch.dataset.dataset_id}`)).data.find(
        (b) => b.sample_batch_name === name
      )
    const { sample_batch_id, source_filter } = await batch()
    expect(source_filter.filter).toEqual(filter)
    const held = async () =>
      (await api.get(`/samples?sample_batch_id=${sample_batch_id}`)).data.map(
        (row) => row.sample_file_id
      )
    await expect.poll(async () => (await held()).length, { timeout: 60_000 }).toBe(chosen.length)
    expect((await held()).sort()).toEqual(chosen.map((row) => row.sample_file_id).sort())

    // The way to it, and a refresh that finds nothing new.
    await page.getByRole('button', { name: 'Open the batch' }).click()
    await expect.poll(() => param(page, 'b'), { timeout: 15_000 }).toBe(sample_batch_id)
    expect(param(page, 'to')).toBeNull()
    const nav = await outline(page)
    await outlineName(nav, name).click({ button: 'right' })
    await page.getByRole('menuitem', { name: 'Refresh from its filter' }).click()
    await expect(page.getByTestId('refresh-new')).toContainText('No new samples', {
      timeout: 15_000
    })
    await expect(page.getByTestId('form-dialog-primary').getByRole('button')).toBeDisabled()
  })
})
