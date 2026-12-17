import { test, expect, skipUnlessRequired } from './fixtures'
import {
  RUN_TIMEOUT,
  assignedCopy,
  assignmentViewsShown,
  findAssignedSample,
  findDemoSample
} from './fixtures/assignment'

/**
 * The peak inspector answers before it explains
 * (docs/dev/assignment_ledger_and_card.md, section 4.1): at the column's
 * default width, on a 1280 px window, its first screen holds the answer, the
 * Why box and the verdict bar, whatever the folded sections below hold.
 *
 * It needs a sample with a completed assignment run, and the assignment views
 * switched on. A sample that already has a run is read as it is. Otherwise,
 * since the demo bundle ships no runs, it makes one (fixtures/assignment.js):
 * it copies a demo sample into a batch of a scratch workspace and assigns the
 * copy, so the demo data stays as shipped and the run goes with the workspace
 * after the test.
 *
 * It skips, saying why, where the views are off (the demo's default, and the
 * CI stack's first run, which switches assignment on in the backend only) or
 * where the backend refuses to assign. CI runs it a second time on a frontend
 * recreated with the views on (.github/docker-compose.demo.assignment.yaml),
 * with MASCOPE_E2E_REQUIRE_ASSIGNMENT set: there it fails where it would skip.
 */

/** Open the sample in the Sample tab; whether the assignment views show. */
async function openSample(page, target) {
  const query = new URLSearchParams({
    w: target.workspace.workspace_id,
    d: target.dataset.dataset_id,
    b: target.batch.sample_batch_id,
    s: target.sample.sample_item_id,
    tab: 'sample',
    v: '1'
  })
  await page.goto(`/?${query}`)
  return assignmentViewsShown(page)
}

test.describe('the peak inspector card', () => {
  test.use({ viewport: { width: 1280, height: 800 } })

  test('shows the answer, the Why box and the verdict bar on its first screen', async ({
    page,
    api,
    scratch
  }) => {
    // A run of its own takes about a minute on the CI stack, the copy and
    // the page around it the rest.
    test.setTimeout(RUN_TIMEOUT + 120_000)
    let target = await findAssignedSample(api)
    const source = target ?? (await findDemoSample(api))
    // Whether the views are on, before a run is made for nothing.
    const shown = await openSample(page, source)
    skipUnlessRequired(!shown, 'The assignment views are switched off on this stack')
    if (!target) {
      target = await assignedCopy(api, scratch, source)
      expect(await openSample(page, target)).toBe(true)
    }
    await page.getByText('Assignments', { exact: true }).first().click()

    // The ledger's first row with an assigned formula, the one the card
    // gives a Why box: its m/z cell opens it. Every row offers a verdict, the
    // reagent's and an unassigned peak's too, so the row is found by Curate,
    // which only a row with an assigned formula offers.
    const row = page
      .locator('tr')
      .filter({
        has: page.getByRole('button', { name: 'Curate: search other formulas for this peak' })
      })
      .first()
    await expect(row).toBeVisible({ timeout: 30_000 })
    // The formula itself, not the family's caret beside it nor the listed
    // name under it; and its m/z opens the peak in the inspector.
    const formula = (
      await row.getByTestId('compound-cell').locator('.field > span').first().innerText()
    ).trim()
    await row.getByTestId('ledger-mz').click()

    const card = page.locator('section.inspector')
    const answer = card.getByTestId('answer')
    const why = card.getByTestId('why')
    const bar = card.getByTestId('verdict-bar')
    await expect(answer.locator('.insp-formula')).toHaveText(formula)

    // On the first screen: each is inside the window, not below it.
    for (const part of [answer, why, bar]) {
      await expect(part).toBeInViewport()
    }
    // The sections are folded, and the verdict bar is the card's foot.
    for (const toggle of await card.getByTestId('section-toggle').all()) {
      await expect(toggle).toHaveAttribute('aria-expanded', 'false')
    }
    await expect(
      bar.getByRole('button', { name: /Find other formulas for this peak/ })
    ).toBeVisible()
  })
})
