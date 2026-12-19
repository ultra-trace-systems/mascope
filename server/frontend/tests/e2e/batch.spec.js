import { test, expect, openWorkspace, openDataset as openInOutline } from './fixtures'

/** Open the scratch dataset in the sidebar's outline, which lists its batches. */
async function openDataset(page, scratch) {
  await openWorkspace(page, scratch.workspace.workspace_name)
  const nav = await openInOutline(page, scratch.dataset.dataset_name)
  await expect(
    nav.getByRole('button', { name: `Create batch in ${scratch.dataset.dataset_name}` })
  ).toBeVisible()
  return nav
}

test.describe('batch ops', () => {
  test('create batch', async ({ page, scratch }) => {
    const name = `e2e-created-batch-${scratch.id}`
    const nav = await openDataset(page, scratch)

    await nav
      .getByRole('button', { name: `Create batch in ${scratch.dataset.dataset_name}` })
      .click()
    const dialog = page.getByRole('dialog', { name: /batch/i })
    await dialog.getByRole('textbox', { name: 'Name' }).fill(name)
    await dialog.getByRole('button', { name: /Create|Save/ }).click()

    await expect(nav.getByRole('button', { name, exact: true })).toBeVisible()
  })

  test('rename batch', async ({ page, scratch }) => {
    const batch = await scratch.createBatch(`e2e-batch-${scratch.id}`)
    const renamed = `e2e-renamed-batch-${scratch.id}`
    const nav = await openDataset(page, scratch)

    await nav
      .getByRole('button', { name: batch.sample_batch_name, exact: true })
      .click({ button: 'right' })
    await page.getByRole('menuitem', { name: 'Edit batch', exact: true }).click()
    const dialog = page.getByRole('dialog', { name: /Edit.*batch/i })
    await dialog.getByRole('textbox', { name: 'Name' }).fill(renamed)
    // The batch dialog title re-renders live with the typed name and keeps
    // shifting layout, so position-based clicks (even forced) are racy -
    // dispatch the click event directly instead.
    await dialog.getByRole('button', { name: 'Save' }).dispatchEvent('click')

    await expect(nav.getByRole('button', { name: renamed, exact: true })).toBeVisible()
  })

  test('delete batch', async ({ page, scratch }) => {
    const batch = await scratch.createBatch(`e2e-batch-${scratch.id}`)
    const nav = await openDataset(page, scratch)

    const row = nav.getByRole('button', { name: batch.sample_batch_name, exact: true })
    await row.click({ button: 'right' })
    await page.getByRole('menuitem', { name: 'Delete batch' }).click()
    // The confirmation renders as an alertdialog, unlike the edit dialogs.
    const dialog = page.getByRole('alertdialog', { name: /Delete.*batch/i })
    await dialog.getByRole('button', { name: 'Delete' }).click({ force: true })

    await expect(row).toHaveCount(0)
  })
})
