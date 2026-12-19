import { test, expect, sidebar } from './fixtures'

// Settings opens the Reference lists dialog: the lists the deployment has
// loaded, read only, with a list's species a page at a time. The demo seed
// loads the lists Mascope ships by default, the monoterpene HOM list among
// them.

const HOM_LABEL = 'Monoterpene OH-oxidation HOM'
const HOM_SPECIES = 573
// The thesis the list comes from, which has an ISBN and no DOI.
const HOM_ISBN = 'ISBN 978-3-95806-596-3'

test.describe('reference lists', () => {
  test('Settings lists the loaded lists, cites them, and pages through a list species', async ({
    page
  }) => {
    // Settings, at the foot of the navigation sidebar, opens the drawer on
    // its tab.
    await sidebar(page).getByRole('button', { name: 'Settings', exact: true }).click()
    const drawer = page.locator('.p-drawer')
    await drawer.getByRole('button', { name: 'Reference lists' }).click()

    const dialog = page.locator('.p-dialog').filter({ hasText: 'Reference lists' })
    await expect(dialog).toBeVisible()
    const row = dialog.getByRole('row').filter({ hasText: HOM_LABEL })
    await expect(row).toHaveCount(1)
    await expect(row.getByRole('cell', { name: String(HOM_SPECIES), exact: true })).toBeVisible()
    await expect(row.getByText(HOM_ISBN)).toBeVisible()

    await row.locator('button.p-datatable-row-toggle-button').click()
    await expect(dialog.getByText(`1-25 of ${HOM_SPECIES}`)).toBeVisible()
    await dialog.getByRole('button', { name: 'Next species page' }).click()
    await expect(dialog.getByText(`26-50 of ${HOM_SPECIES}`)).toBeVisible()
  })
})
