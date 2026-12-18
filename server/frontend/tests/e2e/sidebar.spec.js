import { test, expect, outline, sidebar } from './fixtures'

// The navigation sidebar (MAS-712): the demo workspace's dataset and batch in
// its outline, another batch picked in place of the open one, the rail and its
// flyout on a narrow window, a shared link to Raw files, and the ways back
// from it to the batch.

/**
 * The first demo batch with samples, and another of its dataset. Reads the
 * demo data and changes nothing.
 */
async function demoBatches(api) {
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

const link = (found, extra = {}) =>
  `/?${new URLSearchParams({
    w: found.workspace.workspace_id,
    d: found.dataset.dataset_id,
    b: found.batch.sample_batch_id,
    v: '1',
    ...extra
  })}`

const address = (page) => page.evaluate(() => window.location.search)
const param = async (page, key) => new URLSearchParams(await address(page)).get(key)

/**
 * A batch's name as the outline lists it. In an instrument's acquisition
 * workspace a batch sits under its month, and one whose name opens with a
 * date in that month reads by its day and the rest of the name
 * (lib/sidebar/outline.js, dayLabel): `11 - Bromide` for `2025-08-11 Bromide`.
 * The demo's batches are such ones.
 */
const listed = (found, batch) => {
  const { workspace } = found
  const acquisition = workspace.is_system && /acqui/i.test(workspace.workspace_name)
  const match = /^(\d{4}-\d{2})-(\d{2})(?![\d:])[\s_-]*(.*)$/s.exec(batch.sample_batch_name)
  const time = new Date(batch.first_sample_datetime_utc ?? batch.sample_batch_utc_created)
  const month = `${time.getFullYear()}-${String(time.getMonth() + 1).padStart(2, '0')}`
  if (!acquisition || !match || match[1] !== month) return batch.sample_batch_name
  return match[3] ? `${match[2]} - ${match[3]}` : match[2]
}

/** The batch named in the top bar's breadcrumb. */
const crumb = (page, name) => page.locator('menu.breadcrum').getByRole('button', { name })

test.describe('the navigation sidebar at 1920px', () => {
  test.use({ viewport: { width: 1920, height: 1080 } })

  test('shows the demo batch in its dataset, and picks another in its place', async ({
    page,
    api
  }) => {
    const found = await demoBatches(api)
    test.skip(!found?.other, 'The demo data has no dataset with two batches')
    await page.goto(link(found))

    // Open beside the main area, no rail.
    await expect(page.locator('aside.sidebar')).toBeVisible()
    await expect(page.locator('aside.sidebar.rail')).toHaveCount(0)
    const nav = await outline(page)
    await expect(
      nav.getByRole('button', { name: found.dataset.dataset_name, exact: true })
    ).toBeVisible()
    const open = nav.getByRole('button', { name: listed(found, found.batch), exact: true })
    await expect(open).toHaveAttribute('aria-current', 'page', { timeout: 30_000 })
    await expect(crumb(page, found.batch.sample_batch_name)).toBeVisible()

    // Another batch in place of the open one: no step back to an empty area.
    await nav.getByRole('button', { name: listed(found, found.other), exact: true }).click()
    await expect(crumb(page, found.other.sample_batch_name)).toBeVisible({ timeout: 30_000 })
    await expect(
      nav.getByRole('button', { name: listed(found, found.other), exact: true })
    ).toHaveAttribute('aria-current', 'page')
    await expect(page.getByText('No batch open')).toHaveCount(0)
    await expect(page.locator('#charts')).toBeVisible()
    await expect.poll(() => param(page, 'b')).toBe(found.other.sample_batch_id)
  })
})

test.describe('the navigation sidebar at 1280px', () => {
  test.use({ viewport: { width: 1280, height: 720 } })

  test('is a rail, and its outline opens as a flyout', async ({ page, api }) => {
    const found = await demoBatches(api)
    test.skip(!found, 'The demo data has no batch with samples')
    await page.goto(link(found))

    await expect(page.locator('aside.sidebar.rail')).toBeVisible()
    const rail = await page.locator('aside.sidebar.rail').boundingBox()
    expect(rail.width).toBeLessThanOrEqual(60)
    await expect(page.getByRole('navigation', { name: 'Outline' })).toHaveCount(0)

    await sidebar(page).getByRole('button', { name: 'Outline', exact: true }).click()
    const nav = page.getByRole('navigation', { name: 'Outline' })
    await expect(nav).toBeVisible()
    await expect(
      nav.getByRole('button', { name: listed(found, found.batch), exact: true })
    ).toHaveAttribute('aria-current', 'page', { timeout: 30_000 })

    // Escape folds it away again.
    await page.keyboard.press('Escape')
    await expect(nav).toHaveCount(0)
  })
})

test.describe('a shared link to Raw files', () => {
  test('opens on Raw files, and Back goes to the batch', async ({ page, api }) => {
    const found = await demoBatches(api)
    test.skip(!found, 'The demo data has no batch with samples')
    await page.goto(link(found))
    await expect(crumb(page, found.batch.sample_batch_name)).toBeVisible({ timeout: 30_000 })

    await page.goto(link(found, { to: 'raw-files' }))

    const destination = sidebar(page).getByRole('button', { name: 'Raw files', exact: true })
    await expect(destination).toHaveAttribute('aria-current', 'page')
    await expect(page.locator('#instrument-selector')).toBeVisible()
    await expect(page.locator('#charts')).toBeHidden()
    expect(await param(page, 'to')).toBe('raw-files')

    // Picking the batch in the outline brings it back, and Back returns to
    // Raw files.
    const nav = await outline(page)
    await nav.getByRole('button', { name: listed(found, found.batch), exact: true }).click()
    await expect(page.locator('#charts')).toBeVisible()
    await expect.poll(() => param(page, 'to')).toBeNull()

    await page.goBack()
    await expect(destination).toHaveAttribute('aria-current', 'page')
    await expect(page.locator('#instrument-selector')).toBeVisible()
  })

  // A destination is a place to come back from, in one step at any width:
  // the batch named, dimmed, after Raw files in the breadcrumb; a second
  // click on Raw files; Escape.
  test('goes back to the batch from the breadcrumb, a second click and Escape', async ({
    page,
    api
  }) => {
    const found = await demoBatches(api)
    test.skip(!found, 'The demo data has no batch with samples')
    await page.goto(link(found, { to: 'raw-files' }))
    const destination = sidebar(page).getByRole('button', { name: 'Raw files', exact: true })
    const charts = page.locator('#charts')
    const onRawFiles = async () => {
      await expect(destination).toHaveAttribute('aria-current', 'page')
      await expect(page.locator('#instrument-selector')).toBeVisible()
      await expect(charts).toBeHidden()
    }
    const onBatch = async () => {
      await expect(charts).toBeVisible({ timeout: 30_000 })
      await expect(destination).not.toHaveAttribute('aria-current', 'page')
      await expect.poll(() => param(page, 'to')).toBeNull()
    }
    await onRawFiles()

    await crumb(page, found.batch.sample_batch_name).click()
    await onBatch()

    await destination.click()
    await onRawFiles()
    await destination.click()
    await onBatch()

    await destination.click()
    await onRawFiles()
    await page.keyboard.press('Escape')
    await onBatch()
  })
})
