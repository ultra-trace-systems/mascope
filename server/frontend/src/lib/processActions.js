/**
 * The Process actions of a dataset, a batch and a sample: what each is called
 * and what it does, in one line under the name. The context menus of all
 * three read this table, and so does every button that opens one of them, so
 * an action has one name wherever it is met. The user docs use the same names
 * (docs/user/getting-started/first-steps.md, "Process").
 *
 * *Refresh matches* and *Rematch from scratch* differ in what they keep: a
 * refresh removes the matches whose target or mechanism is gone and computes
 * the missing ones, a rematch removes them all first.
 */
export const PROCESS_ACTIONS = Object.freeze({
  recalibrate: Object.freeze({
    label: 'Recalibrate m/z',
    icon: 'pi ph ph-scales',
    description: 'Opens the calibration dialog to refit the m/z axis'
  }),
  refresh: Object.freeze({
    label: 'Refresh matches',
    icon: 'pi ph ph-arrow-counter-clockwise',
    description: 'Computes missing or outdated matches and keeps the rest'
  }),
  rematch: Object.freeze({
    label: 'Rematch from scratch',
    icon: 'pi ph ph-list-magnifying-glass',
    description: 'Removes every match and computes them all again'
  }),
  detectPeaks: Object.freeze({
    label: 'Re-detect peaks',
    icon: 'pi pi-wave-pulse',
    description: "Finds the file's peaks again, then rematches its samples"
  })
})

/**
 * A menu entry for one action of the table.
 *
 * @param {keyof typeof PROCESS_ACTIONS} action
 * @param {Object} entry the rest of the entry: its `command`, `visible`,
 *   `disabled`
 * @returns {Object} the entry, as PrimeVue's menu model takes it, with the
 *   `description` BaseContextMenu draws
 */
export const processEntry = (action, entry) => ({ ...PROCESS_ACTIONS[action], ...entry })

/**
 * Why a batch's menu does not open now, and neither do its samples', or null.
 * The stores open none while the batch is processed; the "..." that would open
 * one is off and says this.
 *
 * @param {Object|null|undefined} batch
 * @returns {string|null}
 */
export const menuBlockedBy = (batch) =>
  batch?.status === 'processing'
    ? 'The batch is being processed: its actions are back when that is done'
    : null
