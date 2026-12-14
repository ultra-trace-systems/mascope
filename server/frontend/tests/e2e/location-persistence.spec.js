import { test, expect, openWorkspace } from './fixtures'

/**
 * Copy the "link to this view" and return the URL the app put on the clipboard.
 * The link is the address bar once it has caught up with the stores, else one
 * built from them, so it doubles as a probe for where the app currently is -
 * more robust than reaching into PrimeVue table internals.
 */
async function copyLink(page) {
  const share = page.getByRole('button', { name: 'Copy link to this view' })
  if (!(await share.isVisible())) return ''
  await share.click()
  return page.evaluate(() => navigator.clipboard.readText())
}

/** Drill into the scratch dataset and focus a batch. */
async function focusBatch(page, scratch, batch) {
  await openWorkspace(page, scratch.workspace.workspace_name)
  await page.getByRole('row', { name: new RegExp(scratch.dataset.dataset_name) }).click()
  await page.getByRole('row', { name: new RegExp(batch.sample_batch_name) }).click()
  await expect(page.getByRole('button', { name: 'Copy link to this view' })).toBeVisible()
}

test.describe('UI location persistence', () => {
  test('restores the focused batch after a full reload', async ({ page, scratch }) => {
    const batch = await scratch.createBatch(`e2e-persist-${scratch.id}`)
    await focusBatch(page, scratch, batch)

    const before = await copyLink(page)
    expect(before).toContain(`b=${batch.sample_batch_id}`)

    // Full reload, as an auto-update restart or a manual refresh would do.
    await page.reload()
    await page.locator('#instrument-selector').waitFor({ state: 'attached', timeout: 30_000 })

    // The chain restores asynchronously; the shared link reflects the live
    // selection, so poll it until the batch is focused again.
    await expect
      .poll(() => copyLink(page), { timeout: 20_000 })
      .toContain(`b=${batch.sample_batch_id}`)
  })

  test('opens a shared link at the same location', async ({ page, scratch }) => {
    const batch = await scratch.createBatch(`e2e-share-${scratch.id}`)
    await focusBatch(page, scratch, batch)

    const url = await copyLink(page)
    expect(url).toContain(`b=${batch.sample_batch_id}`)

    // Clear the personal snapshot so only the URL can drive the restore.
    await page.evaluate(() => window.localStorage.clear())

    await page.goto(url)
    await page.locator('#instrument-selector').waitFor({ state: 'attached', timeout: 30_000 })

    await expect
      .poll(() => copyLink(page), { timeout: 20_000 })
      .toContain(`b=${batch.sample_batch_id}`)

    // The link's location stays in the address bar.
    expect(await address(page)).toContain(`b=${batch.sample_batch_id}`)
  })

  test('the address bar follows the focused batch', async ({ page, scratch }) => {
    const batch = await scratch.createBatch(`e2e-address-${scratch.id}`)
    await focusBatch(page, scratch, batch)

    await expect.poll(() => address(page)).toContain(`b=${batch.sample_batch_id}`)
  })
})

/** The address bar's query. */
const address = (page) => page.evaluate(() => window.location.search)

/** The query's value for one key, or null. */
const param = async (page, key) => new URLSearchParams(await address(page)).get(key)

/**
 * The first demo batch with samples, and another batch of the same dataset
 * when there is one. Reads the demo data and changes nothing.
 */
async function searchDemoBatch(api) {
  for (const workspace of (await api.get('/workspaces')).data) {
    const datasets = (await api.get(`/workspaces/${workspace.workspace_id}/datasets`)).data
    for (const dataset of datasets) {
      const batches = (await api.get(`/sample/batches?dataset_id=${dataset.dataset_id}`)).data
      for (const batch of batches) {
        const samples = (await api.get(`/samples?sample_batch_id=${batch.sample_batch_id}`)).data
        if (samples.length === 0) continue
        const other = batches.find((b) => b.sample_batch_id !== batch.sample_batch_id) ?? null
        return { workspace, dataset, batch, other }
      }
    }
  }
  return null
}

/** The address of a batch of the demo data, as a link to it. */
const batchUrl = (found, batch) =>
  `/?${new URLSearchParams({
    w: found.workspace.workspace_id,
    d: found.dataset.dataset_id,
    b: batch.sample_batch_id,
    tab: 'batch',
    v: '1'
  })}`

/** Open a batch by its address. */
async function openBatch(page, found, batch = found.batch) {
  await page.goto(batchUrl(found, batch))
  await page.locator('#instrument-selector').waitFor({ state: 'attached', timeout: 30_000 })
}

test.describe('the address bar and the browser history', () => {
  test('a focused sample reloads to the same place, and Back returns to the batch', async ({
    page,
    api
  }) => {
    const found = await searchDemoBatch(api)
    test.skip(!found, 'The demo data has no batch with samples')
    const { batch } = found
    await openBatch(page, found)
    // The sample table's first row, whichever sample it shows.
    const samples = page
      .getByRole('table')
      .filter({ has: page.getByRole('columnheader', { name: 'Sample' }) })
    await samples.getByRole('row').nth(1).click({ timeout: 30_000 })

    // The sample lands in the address bar, in an entry of its own.
    await expect.poll(() => param(page, 's'), { timeout: 10_000 }).not.toBeNull()
    const sample = await param(page, 's')
    expect(await param(page, 'b')).toBe(batch.sample_batch_id)
    const url = page.url()

    // Reloading the address lands on the same place.
    await page.evaluate(() => window.localStorage.clear())
    await page.reload()
    await page.locator('#instrument-selector').waitFor({ state: 'attached', timeout: 30_000 })
    await expect.poll(() => copyLink(page), { timeout: 20_000 }).toContain(`s=${sample}`)
    expect(page.url()).toBe(url)

    // Back: the batch, with no sample focused.
    await page.goBack()
    await expect.poll(() => param(page, 's')).toBeNull()
    expect(await param(page, 'b')).toBe(batch.sample_batch_id)
    await expect.poll(() => copyLink(page), { timeout: 20_000 }).not.toContain('s=')
    await expect.poll(() => copyLink(page)).toContain(`b=${batch.sample_batch_id}`)
  })

  test('with a collection and its ions focused, a sample opened is a step of its own', async ({
    page,
    api
  }) => {
    const found = await searchDemoBatch(api)
    test.skip(!found, 'The demo data has no batch with samples')
    const records = await api.get(
      `/match/records/collection?sample_batch_id=${found.batch.sample_batch_id}`
    )
    const collection = (records.data ?? records)[0]
    test.skip(!collection, 'The demo batch has no match collection')
    await page.goto(
      `${batchUrl(found, found.batch)}&c=${encodeURIComponent(collection.target_collection_id)}`
    )
    await page.locator('#instrument-selector').waitFor({ state: 'attached', timeout: 30_000 })
    // The collection's ions are selected with it, on the batch.
    await expect.poll(() => param(page, 'i'), { timeout: 20_000 }).not.toBeNull()
    expect(await param(page, 'c')).toBe(collection.target_collection_id)
    const before = await page.evaluate(() => window.history.length)

    const samples = page
      .getByRole('table')
      .filter({ has: page.getByRole('columnheader', { name: 'Sample' }) })
    await samples.getByRole('row').nth(1).click({ timeout: 30_000 })
    await expect.poll(() => param(page, 's'), { timeout: 10_000 }).not.toBeNull()
    expect(await page.evaluate(() => window.history.length)).toBe(before + 1)

    // Back: the batch again, without the sample.
    await page.goBack()
    await expect.poll(() => param(page, 's')).toBeNull()
    expect(await param(page, 'b')).toBe(found.batch.sample_batch_id)
    await expect.poll(() => copyLink(page), { timeout: 20_000 }).not.toContain('s=')
  })

  test('a collection selected is a step: Back closes it and keeps the batch', async ({
    page,
    api
  }) => {
    const found = await searchDemoBatch(api)
    test.skip(!found, 'The demo data has no batch with samples')
    const records = await api.get(
      `/match/records/collection?sample_batch_id=${found.batch.sample_batch_id}`
    )
    const collection = (records.data ?? records)[0]
    test.skip(!collection, 'The demo batch has no match collection')
    await openBatch(page, found)
    // The batch's own row, once its collections have loaded.
    const row = page
      .getByRole('table')
      .filter({ has: page.getByRole('columnheader', { name: 'Collection' }) })
      .getByRole('row')
      .filter({ hasText: collection.target_collection_name })
    await row.waitFor({ timeout: 30_000 })
    await expect.poll(() => param(page, 'b'), { timeout: 10_000 }).toBe(found.batch.sample_batch_id)
    expect(await param(page, 'c')).toBeNull()
    const before = await page.evaluate(() => window.history.length)

    // The match cell: the name cell holds buttons of its own.
    await row.getByRole('cell').first().click()
    await expect
      .poll(() => param(page, 'c'), { timeout: 10_000 })
      .toBe(collection.target_collection_id)
    expect(await page.evaluate(() => window.history.length)).toBe(before + 1)

    // Back: the same batch, without the collection.
    await page.goBack()
    await expect.poll(() => param(page, 'c')).toBeNull()
    expect(await param(page, 'b')).toBe(found.batch.sample_batch_id)
    await expect.poll(() => copyLink(page), { timeout: 20_000 }).not.toContain('c=')
  })

  test('a dataset opened is a step: Back stays in the app, on the workspace', async ({
    page,
    scratch
  }) => {
    await openWorkspace(page, scratch.workspace.workspace_name)
    await expect
      .poll(() => param(page, 'w'), { timeout: 10_000 })
      .toBe(scratch.workspace.workspace_id)
    await page.getByRole('row', { name: new RegExp(scratch.dataset.dataset_name) }).click()
    await expect.poll(() => param(page, 'd'), { timeout: 10_000 }).toBe(scratch.dataset.dataset_id)

    await page.goBack()
    await expect.poll(() => param(page, 'd')).toBeNull()
    expect(await param(page, 'w')).toBe(scratch.workspace.workspace_id)
  })

  test('two tabs on different batches show two addresses', async ({ page, api, context }) => {
    const found = await searchDemoBatch(api)
    test.skip(!found?.other, 'The demo data has no dataset with two batches')
    await openBatch(page, found)
    const second = await context.newPage()
    await openBatch(second, found, found.other)

    await expect.poll(() => param(page, 'b')).toBe(found.batch.sample_batch_id)
    await expect.poll(() => param(second, 'b')).toBe(found.other.sample_batch_id)
    // Each tab keeps its own once both have settled.
    await expect
      .poll(() => copyLink(second), { timeout: 20_000 })
      .toContain(`b=${found.other.sample_batch_id}`)
    expect(await param(page, 'b')).toBe(found.batch.sample_batch_id)
  })
})
