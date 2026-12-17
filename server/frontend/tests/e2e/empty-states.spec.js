import { test, expect, openWorkspace, openDataset, outline } from './fixtures'

// With no batch open, the main area says what comes next and offers the first
// item: a dataset in an empty workspace, a batch in an empty dataset. The
// sidebar's outline says the same in a line.

test.describe('empty states', () => {
  test('an empty workspace offers its first dataset', async ({ page, api, scratch }) => {
    // The scratch workspace already holds the scratch dataset, so the empty
    // list needs a workspace of its own; it goes with the test.
    const workspace = (
      await api.post('/workspaces', { workspace_name: `e2e-empty-ws-${scratch.id}` })
    ).data
    try {
      await openWorkspace(page, workspace.workspace_name)

      await expect(page.getByText('No datasets yet', { exact: true })).toBeVisible()
      await expect(page.getByRole('button', { name: 'Create the first dataset' })).toBeVisible()
      // The outline's section header keeps its own "+".
      const nav = await outline(page)
      await expect(nav.getByText('No datasets yet.')).toBeVisible()
      await expect(nav.getByRole('button', { name: 'Create dataset' })).toBeVisible()
    } finally {
      await api.delete(`/workspaces/${workspace.workspace_id}`)
    }
  })

  test('an empty dataset offers its first batch', async ({ page, scratch }) => {
    await openWorkspace(page, scratch.workspace.workspace_name)
    const nav = await openDataset(page, scratch.dataset.dataset_name)

    await expect(page.getByText('No batches yet', { exact: true })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Create the first batch' })).toBeVisible()
    await expect(nav.getByText('No batches yet.')).toBeVisible()
    await expect(
      nav.getByRole('button', { name: `Create batch in ${scratch.dataset.dataset_name}` })
    ).toBeVisible()
  })
})
