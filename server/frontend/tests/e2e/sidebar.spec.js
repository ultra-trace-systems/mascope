import { test, expect, outline, outlineName, outlineNode, sidebar } from './fixtures'

// The navigation sidebar (MAS-712): the demo workspace's dataset and batch in
// its outline, another batch picked in place of the open one, the rail and its
// flyout on a narrow window, a shared link to Raw files, and the ways back
// from it to the batch; a batch opened from the keyboard alone (MAS-1728); and
// a dragged width kept over a reload and taken by the flyout (MAS-1729).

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

// A menu's own entries in order, without the submenus PrimeVue draws closed.
const menuEntries = (page) =>
  page
    .locator('.p-contextmenu > ul > li > .p-contextmenu-item-content .p-contextmenu-item-label')
    .allInnerTexts()

const address = (page) => page.evaluate(() => window.location.search)
const param = async (page, key) => new URLSearchParams(await address(page)).get(key)

// A node of the outline is named by its record's whole name, also where its
// row shortens it (a batch under its month reads by its day, outline.js
// dayLabel): the name a screen reader reads and a locator finds.

/** The batch named in the top bar's breadcrumb. */
const crumb = (page, name) =>
  page.locator('menu.breadcrum').getByRole('button', { name, exact: true })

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
    await expect(outlineName(nav, found.dataset.dataset_name)).toBeVisible()
    const open = outlineNode(nav, found.batch.sample_batch_name)
    await expect(open).toHaveAttribute('aria-current', 'page', { timeout: 30_000 })
    await expect(crumb(page, found.batch.sample_batch_name)).toBeVisible()

    // Another batch in place of the open one: no step back to an empty area.
    await outlineName(nav, found.other.sample_batch_name).click()
    await expect(crumb(page, found.other.sample_batch_name)).toBeVisible({ timeout: 30_000 })
    await expect(outlineNode(nav, found.other.sample_batch_name)).toHaveAttribute(
      'aria-current',
      'page'
    )
    await expect(page.getByText('No batch open')).toHaveCount(0)
    await expect(page.locator('#charts')).toBeVisible()
    await expect.poll(() => param(page, 'b')).toBe(found.other.sample_batch_id)
  })
})

// The outline is a tree with one tab stop (MAS-1728): Tab reaches it on the
// node where the app is, the arrow keys walk its nodes, whatever levels the
// workspace has (an acquisition workspace's months), and Enter opens a batch.
test.describe('the outline from the keyboard at 1920px', () => {
  test.use({ viewport: { width: 1920, height: 1080 } })

  test('opens a batch with the keyboard alone', async ({ page, api }) => {
    const found = await demoBatches(api)
    test.skip(!found, 'The demo data has no batch with samples')
    const { workspace, dataset, batch } = found
    await page.goto(
      `/?${new URLSearchParams({ w: workspace.workspace_id, d: dataset.dataset_id, v: '1' })}`
    )
    const nav = await outline(page)
    const home = outlineNode(nav, dataset.dataset_name)
    await expect(home).toHaveAttribute('aria-current', 'page', { timeout: 30_000 })
    await expect(nav.getByRole('tree').locator('[role="treeitem"][tabindex="0"]')).toHaveCount(1)

    // Tab from the top of the page reaches the outline on the open dataset.
    const focused = () =>
      page.evaluate(() => {
        const item = document.activeElement
        return item?.getAttribute('role') === 'treeitem'
          ? {
              name: item.getAttribute('aria-label'),
              expanded: item.getAttribute('aria-expanded')
            }
          : null
      })
    let at = null
    for (let tabs = 0; tabs < 60 && !at; tabs++) {
      await page.keyboard.press('Tab')
      at = await focused()
    }
    expect(at?.name).toBe(dataset.dataset_name)

    // One tab stop: Tab leaves the tree at once, Shift+Tab comes back to it.
    await page.keyboard.press('Tab')
    expect(await focused()).toBeNull()
    await page.keyboard.press('Shift+Tab')
    expect((await focused())?.name).toBe(dataset.dataset_name)

    // Down the dataset to the batch, opening what is closed on the way.
    const target = batch.sample_batch_name
    for (let steps = 0; steps < 200 && at?.name !== target; steps++) {
      await page.keyboard.press(at?.expanded === 'false' ? 'ArrowRight' : 'ArrowDown')
      await page.waitForTimeout(50)
      at = await focused()
    }
    expect(at?.name).toBe(target)

    await page.keyboard.press('Enter')
    await expect(crumb(page, batch.sample_batch_name)).toBeVisible({ timeout: 30_000 })
    await expect(outlineNode(nav, batch.sample_batch_name)).toHaveAttribute('aria-current', 'page')
    await expect(page.locator('#charts')).toBeVisible()
    await expect.poll(() => param(page, 'b')).toBe(batch.sample_batch_id)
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
    await expect(outlineNode(nav, found.batch.sample_batch_name)).toHaveAttribute(
      'aria-current',
      'page',
      { timeout: 30_000 }
    )

    // Escape folds it away again.
    await page.keyboard.press('Escape')
    await expect(nav).toHaveCount(0)
  })
})

// The same menu from a right-click, a "..." and the keyboard (MAS-157).
test.describe('the "..." beside the context menus', () => {
  const openMenu = (page) => page.locator('.p-contextmenu')
  // Open and with the focus, which PrimeVue gives it once it has faded in: an
  // Escape before that goes to what had the focus.
  const expectMenu = (page) =>
    expect(openMenu(page).locator('.p-contextmenu-root-list')).toBeFocused()

  test.describe('at 1920px', () => {
    test.use({ viewport: { width: 1920, height: 1080 } })

    test('shows on a hovered tree node, with the entries of its right-click', async ({
      page,
      api
    }) => {
      const found = await demoBatches(api)
      test.skip(!found, 'The demo data has no batch with samples')
      await page.goto(link(found))
      const nav = await outline(page)
      const name = outlineName(nav, found.batch.sample_batch_name)
      await expect(name).toBeVisible({ timeout: 30_000 })

      const more = outlineNode(nav, found.batch.sample_batch_name).getByRole('button', {
        name: /^Actions for/
      })
      await expect(more).toBeHidden()

      await name.click({ button: 'right' })
      await expectMenu(page)
      const clicked = await menuEntries(page)
      expect(clicked.length).toBeGreaterThan(3)
      await page.keyboard.press('Escape')
      await expect(openMenu(page)).toHaveCount(0)

      await name.hover()
      await expect(more).toBeVisible()
      await more.click()
      await expectMenu(page)
      expect(await menuEntries(page)).toEqual(clicked)
      // Closed, it leaves the arrow keys to the node it is the menu of.
      await page.keyboard.press('Escape')
      await expect(openMenu(page)).toHaveCount(0)
      await expect(outlineNode(nav, found.batch.sample_batch_name)).toBeFocused()

      await name.hover()
      await more.click()
      await expectMenu(page)
      // A Process entry says what it does, in its name and under it.
      await openMenu(page).getByText('Process', { exact: true }).hover()
      await expect(page.getByRole('menuitem', { name: /^Refresh matches/ })).toBeVisible()
      await expect(page.getByRole('menuitem', { name: /^Rematch from scratch/ })).toBeVisible()
      await page.keyboard.press('Escape')
    })
  })

  test.describe('at 1280px', () => {
    test.use({ viewport: { width: 1280, height: 720 } })

    test('opens the batch menu from the top bar with the sidebar a rail', async ({ page, api }) => {
      const found = await demoBatches(api)
      test.skip(!found, 'The demo data has no batch with samples')
      await page.goto(link(found))
      await expect(page.locator('aside.sidebar.rail')).toBeVisible()
      await expect(page.getByRole('navigation', { name: 'Outline' })).toHaveCount(0)

      await page.getByTestId('batch-crumb-menu').click({ timeout: 30_000 })
      await expectMenu(page)
      const fromBar = await menuEntries(page)
      await page.keyboard.press('Escape')
      await expect(openMenu(page)).toHaveCount(0)

      const nav = await outline(page)
      await outlineName(nav, found.batch.sample_batch_name).click({ button: 'right' })
      await expectMenu(page)
      expect(await menuEntries(page)).toEqual(fromBar)
    })
  })

  // PrimeVue's table cancels the keys of a focused row, so only a browser
  // shows that the menu key gets through it.
  test('opens the sample menu from the end of a row, and with Shift+F10', async ({ page, api }) => {
    const found = await demoBatches(api)
    test.skip(!found, 'The demo data has no batch with samples')
    await page.goto(link(found))
    // In the chemistry-first layout the table is folded to the sample strip.
    const strip = page.getByTestId('sample-strip-tab')
    await expect(crumb(page, found.batch.sample_batch_name)).toBeVisible({ timeout: 30_000 })
    await expect(
      strip.or(page.locator('.p-datatable-tbody > tr')).filter({ visible: true }).first()
    ).toBeVisible({ timeout: 30_000 })
    if ((await strip.count()) && (await strip.getAttribute('aria-expanded')) === 'false') {
      await strip.click()
    }
    const row = page
      .locator('.p-datatable-tbody > tr')
      .filter({
        has: page.getByRole('button', { name: /^Actions for sample/, includeHidden: true })
      })
      .first()
    await expect(row).toBeVisible({ timeout: 30_000 })

    await row.hover()
    await row.getByRole('button', { name: /^Actions for sample/ }).click()
    await expectMenu(page)
    const pressed = await menuEntries(page)
    expect(pressed).toContain('Process')
    await page.keyboard.press('Escape')
    await expect(openMenu(page)).toHaveCount(0)
    await expect(row).toBeFocused()

    // The "..." is no column to resize: the last data column has no handle.
    const handles = page.locator('th:has(+ th.actions-column) .p-datatable-column-resizer')
    await expect(handles).toHaveCount(1)
    await expect(handles).toBeHidden()

    await row.focus()
    await page.keyboard.press('Shift+F10')
    await expectMenu(page)
    expect(await menuEntries(page)).toEqual(pressed)
  })
})

test.describe('the sidebar width', () => {
  test.use({ viewport: { width: 1920, height: 1080 } })

  test('is dragged wider, kept over a reload, taken by the flyout, and reset', async ({
    page,
    api
  }) => {
    const found = await demoBatches(api)
    test.skip(!found, 'The demo data has no batch with samples')
    await page.goto(link(found))
    const aside = page.locator('aside.sidebar')
    const width = async (locator) => Math.round((await locator.boundingBox()).width)
    await expect(aside).toBeVisible()
    expect(await width(aside)).toBe(236)
    const main = await width(page.locator('#main'))

    // Drag the edge 100px to the right: the main area gives up the room.
    const handle = sidebar(page).getByRole('separator', { name: 'Sidebar width' })
    const box = await handle.boundingBox()
    const y = box.y + box.height / 2
    await page.mouse.move(box.x + box.width / 2, y)
    await page.mouse.down()
    await page.mouse.move(box.x + box.width / 2 + 50, y, { steps: 5 })
    await page.mouse.move(box.x + box.width / 2 + 100, y, { steps: 5 })
    await page.mouse.up()
    await expect(handle).toHaveAttribute('aria-valuenow', '336')
    expect(await width(aside)).toBe(336)
    await expect.poll(() => width(page.locator('#main'))).toBe(main - 100)

    // Kept over a reload.
    await page.reload()
    await expect(aside).toBeVisible()
    expect(await width(aside)).toBe(336)

    // Folded to the rail, the flyout takes the same width.
    await sidebar(page).getByRole('button', { name: 'Collapse the sidebar' }).click()
    await expect(page.locator('aside.sidebar.rail')).toBeVisible()
    await sidebar(page).getByRole('button', { name: 'Outline', exact: true }).click()
    await expect(page.locator('.flyout')).toBeVisible()
    expect(await width(page.locator('.flyout'))).toBe(336)
    await page.keyboard.press('Escape')
    await sidebar(page).getByRole('button', { name: 'Expand the sidebar' }).click()

    // A double-click returns the default.
    await sidebar(page).getByRole('separator', { name: 'Sidebar width' }).dblclick()
    await expect.poll(() => width(aside)).toBe(236)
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
    await outlineName(nav, found.batch.sample_batch_name).click()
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

    // From a dropdown too: its open list closes first.
    await destination.click()
    await onRawFiles()
    const status = page
      .getByRole('region', { name: 'Raw files' })
      .getByRole('combobox', { name: 'Processing status' })
    await status.click()
    await expect(status).toHaveAttribute('aria-expanded', 'true')
    await page.keyboard.press('Escape')
    await expect(status).toHaveAttribute('aria-expanded', 'false')
    await onRawFiles()
    await page.keyboard.press('Escape')
    await onBatch()
  })
})
