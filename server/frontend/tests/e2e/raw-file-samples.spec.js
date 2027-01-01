import { test, expect, sidebar } from './fixtures'

/**
 * Raw files counts the samples made from each file, and the count opens them
 * (docs/dev/raw_file_sample_links.md, MAS-246).
 *
 * Seeds its own case rather than resting on the demo's acquisition layout:
 * one sample of a file on the first page of Raw files (newest first, all
 * time) is copied into two batches of the scratch dataset, so the file has
 * samples in at least two batches of a workspace the test made. Its row's
 * count takes both in, the count opens the picker with both batches (and the
 * acquisition batch, if the demo has one), and opening one of them lands on
 * its Sample tab, as the link to the view says.
 */

const escape = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

/** The first page of Raw files with All time chosen: newest first. */
const FIRST_PAGE = '/sample/files?sort=datetime_utc&order=desc&page=0&limit=100'

/** The newest file on that page with a sample to copy, and its samples. */
async function findFile(api) {
  for (const file of (await api.get(FIRST_PAGE)).data) {
    const items = (await api.get(`/sample/files/${file.sample_file_id}/items`)).data
    if (items.length) return { file, items }
  }
  throw new Error('No file on the first page of Raw files has a sample')
}

/** Copy a sample into a batch, and wait for the background copy to land. */
async function copyInto(api, item, batch) {
  await api.post('/sample/items/copy', {
    sample_item_ids: [item.sample_item_id],
    sample_batch_id: batch.sample_batch_id
  })
  let copied = []
  await expect
    .poll(
      async () => {
        copied = (await api.get(`/samples?sample_batch_id=${batch.sample_batch_id}`)).data
        return copied.length
      },
      { timeout: 60_000 }
    )
    .toBe(1)
  return copied[0]
}

/** Copy the link to the current view, and read it off the clipboard. */
async function copyLink(page) {
  await page.getByRole('button', { name: 'Copy link to this view' }).click()
  return page.evaluate(() => navigator.clipboard.readText())
}

test.describe('the Samples column of Raw files', () => {
  test("opens a file's samples in another batch from its count", async ({ page, api, scratch }) => {
    test.setTimeout(180_000)
    const { file, items } = await findFile(api)
    const first = await scratch.createBatch(`e2e-links-a-${scratch.id}`)
    const second = await scratch.createBatch(`e2e-links-b-${scratch.id}`)
    const copied = await copyInto(api, items[0], first)
    await copyInto(api, items[0], second)
    const count = items.length + 2

    // The newest files, on the first page, with nothing narrowing it.
    await page.reload()
    await page.locator('#instrument-selector').waitFor({ state: 'attached', timeout: 30_000 })
    await sidebar(page).getByRole('button', { name: 'Raw files', exact: true }).click()
    await page.locator('#time').click()
    await page.getByRole('option', { name: 'All time', exact: true }).click()
    await page.getByPlaceholder('Search filenames').fill(file.filename)

    const row = page.getByRole('row', { name: new RegExp(escape(file.filename)) })
    const link = row.getByRole('button', {
      name: `Open the ${count} samples of ${file.filename}`
    })
    await expect(link).toBeVisible({ timeout: 30_000 })
    await expect(link).toHaveText(String(count))

    await link.click()

    // Its batches, the scratch workspace's first: it is the person's own.
    const picker = page.locator('.p-dialog').filter({ hasText: `Samples of ${file.filename}` })
    await expect(picker).toBeVisible()
    const chain = (batch) =>
      `${scratch.workspace.workspace_name} > ${scratch.dataset.dataset_name} > ${batch.sample_batch_name}`
    await expect(picker.getByText(chain(first))).toBeVisible()
    await expect(picker.getByText(chain(second))).toBeVisible()
    const acquisition = items.find((item) => item.sample_batch_type === 'ACQUISITION')
    if (acquisition) {
      await expect(
        picker.getByText(
          `${acquisition.workspace_name} > ${acquisition.dataset_name} > ${acquisition.sample_batch_name}`
        )
      ).toBeVisible()
    }
    // Following the count selected nothing: Process selected asks for files.
    await expect(page.getByRole('row', { selected: true })).toHaveCount(0)

    await picker.getByRole('button', { name: `Open in this batch: ${chain(first)}` }).click()

    // One sample in that batch: its Sample tab, in place of Raw files.
    await expect(picker).toBeHidden()
    await expect(page.getByRole('tab', { name: 'Sample' })).toHaveAttribute(
      'aria-selected',
      'true',
      { timeout: 30_000 }
    )
    // The batch, and the sample selected in it, once its samples have loaded.
    await expect
      .poll(() => copyLink(page), { timeout: 20_000 })
      .toMatch(new RegExp(`b=${first.sample_batch_id}.*s=${copied.sample_item_id}`))
  })

  // PrimeVue's table cancels the keys of a focused row, so only a browser shows
  // that they get through it (MAS-157).
  test("opens a file's menu with Shift+F10, and gives the focus back", async ({ page }) => {
    await page.goto('/')
    await page.locator('#instrument-selector').waitFor({ state: 'attached', timeout: 30_000 })
    await sidebar(page).getByRole('button', { name: 'Raw files', exact: true }).click()
    await page.locator('#time').click()
    await page.getByRole('option', { name: 'All time', exact: true }).click()

    const row = page.locator('#uppy-drop-target tbody tr[data-p-selectable-row="true"]').first()
    await expect(row).toBeVisible({ timeout: 30_000 })
    await row.focus()
    await page.keyboard.press('Shift+F10')
    await expect(page.getByRole('menuitem', { name: 'Re-process' })).toBeVisible()
    await expect(page.locator('.p-contextmenu-root-list')).toBeFocused()
    await page.keyboard.press('Escape')
    await expect(page.locator('.p-contextmenu')).toHaveCount(0)
    await expect(row).toBeFocused()
  })
})
