/**
 * The top bar's breadcrumb: the one spelling of where the app is, from the
 * workspace down to the deepest thing open (docs/dev/ux_review_2026_10.md,
 * item M1). Pure, as the rest of the location's schema is: it is handed the
 * records the stores hold at the levels the location serialises
 * (LOCATION_LEVELS in ./schema.js), so the breadcrumb, the sidebar's marked
 * nodes and a shared link read the same chain.
 *
 * Below the sample the chain follows the view the main area shows: the target
 * collection and the ion whose match is open in the Targets view, the focused
 * row of the sample's ledger (its peak) in the Assignments view. Without the
 * peak-assignment feature the view is always Targets; with it, Assignments but
 * while *Open match* shows a match in the detail column (MAS-713; the caller,
 * SidebarMenu/locationChain.js, says which).
 */

/**
 * The record before and after `id` in `order`, or null where there is none.
 *
 * A record the list does not hold (a search of the sample table hides it, or
 * the list is still the previous dataset's while the next one loads) has no
 * previous one, and its next is the list's first: the arrow steps into the
 * list. `outside` marks it, so an arrow that is off can say why.
 */
const neighbours = (order, key, id) => {
  const list = order ?? []
  const index = list.findIndex((record) => record?.[key] === id)
  if (index === -1) return { previous: null, next: list[0] ?? null, outside: true }
  return { previous: list[index - 1] ?? null, next: list[index + 1] ?? null }
}

/** `n` and its noun, in the plural unless `n` is one. */
const counted = (n, noun) => `${n.toLocaleString('en-US')} ${noun}${n === 1 ? '' : 's'}`

/** A peak's m/z as the ledger writes it. */
const mzLabel = (mz) => (Number.isFinite(mz) ? `m/z ${mz.toFixed(4)}` : 'Peak')

/**
 * The crumbs of a location, shallowest first.
 *
 * Each crumb: `level` (the field of LOCATION_LEVELS it stands for), `icon`,
 * `label`, `tooltip`, `record` (what its context menu acts on: a single
 * record, or the selected samples for a crumb of several), and `current` on
 * the last one. The batch and sample crumbs carry `previous` and `next`, the
 * neighbours their arrows step to, or null at an end of the list, and
 * `outside` when their record is not in the list they step in.
 *
 * @param {Object} state
 * @param {Object|null} state.workspace the focused workspace
 * @param {Object|null} state.dataset the focused dataset
 * @param {Object|null} state.batch the focused batch
 * @param {Object[]} [state.batchOrder] the dataset's batches, in the order
 *   the sidebar's outline lists them
 * @param {Object[]} [state.samples] the selected samples; one is the focused
 *   sample
 * @param {Object[]} [state.sampleOrder] the batch's samples, sorted and
 *   filtered as the sample table shows them
 * @param {'targets'|'assignments'} [state.mode] the view below the sample
 * @param {Object|null} [state.collection] the focused target collection
 * @param {Object|null} [state.ion] the ion whose match is open
 * @param {Object|null} [state.peak] the focused peak of the sample
 * @param {string|null} [state.peakFormula] the formula the ledger assigns
 *   to that peak
 * @param {boolean} [state.behind] a destination of the sidebar takes the main
 *   area: the chain stops at the batch, which is behind it
 * @returns {Object[]}
 */
export function locationCrumbs(state) {
  const {
    workspace = null,
    dataset = null,
    batch = null,
    batchOrder = [],
    samples = [],
    sampleOrder = [],
    mode = 'targets',
    collection = null,
    ion = null,
    peak = null,
    peakFormula = null,
    behind = false
  } = state ?? {}

  const crumbs = []
  if (!workspace) return crumbs
  crumbs.push({
    level: 'workspace',
    icon: null,
    label: workspace.workspace_name,
    tooltip: `${workspace.workspace_name}\n${workspace.workspace_description || 'No description'} (right click for options)`,
    record: workspace
  })

  if (dataset) {
    crumbs.push({
      level: 'dataset',
      icon: 'pi ph ph-folder-open',
      label: dataset.dataset_name,
      tooltip: `${dataset.dataset_name}\n${dataset.dataset_description || 'No description'} (right click for options)`,
      record: dataset
    })
  }

  if (dataset && batch) {
    crumbs.push({
      level: 'batch',
      icon: 'pi pi-hashtag',
      label: batch.sample_batch_name,
      tooltip: `${batch.sample_batch_name}\n${batch.sample_batch_description || 'No description'} (right click for options)`,
      record: batch,
      ...neighbours(batchOrder, 'sample_batch_id', batch.sample_batch_id)
    })
  }

  if (!batch || behind) return finish(crumbs)

  const sample = samples.length === 1 ? samples[0] : null
  if (sample) {
    crumbs.push({
      level: 'samples',
      icon: 'pi pi-tag',
      label: sample.sample_item_name,
      tooltip: `${sample.sample_item_name} (right click for options)`,
      record: sample,
      ...neighbours(sampleOrder, 'sample_item_id', sample.sample_item_id)
    })
  } else if (samples.length > 1) {
    crumbs.push({
      level: 'samples',
      icon: 'pi pi-tags',
      label: counted(samples.length, 'sample'),
      tooltip: `${counted(samples.length, 'sample')} selected (right click for options)`,
      record: samples
    })
  }

  if (mode === 'assignments') {
    if (sample && peak) {
      const at = mzLabel(peak.mz)
      crumbs.push({
        level: 'peak',
        icon: 'pi ph ph-chart-line-up',
        label: peakFormula ? `${peakFormula} · ${at}` : at,
        tooltip: peakFormula
          ? `The ledger's row of the peak at ${at}, assigned ${peakFormula}`
          : `The ledger's row of the peak at ${at}`,
        record: peak
      })
    }
    return finish(crumbs)
  }

  if (collection) {
    const type = collection.target_collection_type?.toLowerCase()
    crumbs.push({
      level: 'collection',
      icon: 'pi ph ph-crosshair',
      label: collection.target_collection_name,
      tooltip: `${collection.target_collection_name}\n${
        collection.target_collection_description
          ? `${collection.target_collection_description} (${type}; right click for options)`
          : `Target collection${type ? ` (${type})` : ''} (right click for options)`
      }`,
      record: collection
    })
    if (ion) {
      crumbs.push({
        level: 'ions',
        icon: 'pi ph ph-atom',
        label: ion.target_ion_formula || ion.target_compound_name || 'Ion',
        tooltip: [ion.target_ion_formula, ion.target_compound_name, ion.ionization_mechanism]
          .filter(Boolean)
          .concat('(right click for options)')
          .join(' '),
        record: ion
      })
    }
  }

  return finish(crumbs)
}

const finish = (crumbs) => {
  if (crumbs.length) crumbs[crumbs.length - 1].current = true
  return crumbs
}

/**
 * Which crumbs give up their place, and how narrow the others may get, in the
 * room the breadcrumb has.
 *
 * A name is cut down to `floor` and no further: a shorter one names nothing.
 * When the chain does not fit with every name at its floor, it folds from the
 * left: the workspace to its icon, then the levels after it, one by one, into
 * one crumb that opens a menu of them. The deepest level never folds, and with
 * `whole` it keeps its name whole, so a room too small even for that overflows.
 *
 * All widths in px, each with the gap after it.
 *
 * @param {Object} sizes
 * @param {number} sizes.room what the breadcrumb may take
 * @param {number} sizes.fixed what stands in it beside the chain
 * @param {number} sizes.floor the narrowest a cut name may be
 * @param {number} sizes.button a crumb without its name
 * @param {number} sizes.separator a separator
 * @param {{level: string, name: number, beside: number}[]} sizes.levels the
 *   chain, shallowest first: the width of its name up to the cap, and of what
 *   stands beside its crumb (its separator, arrows and menu button)
 * @param {boolean} [sizes.whole] the deepest level keeps its name whole
 * @returns {{icon: boolean, folded: string[], names: Object<string, number>}}
 *   `icon`, the workspace is its icon alone; `folded`, the levels in the menu;
 *   `names`, the least width of each level's name
 */
export function foldCrumbs({ room, fixed, floor, button, separator, levels, whole = true }) {
  const last = levels.length - 1
  const names = {}
  let needed = fixed
  levels.forEach(({ level, name, beside }, index) => {
    names[level] = index === last && whole ? name : Math.min(name, floor)
    needed += beside + button + names[level]
  })

  const folded = []
  if (needed <= room || last < 1) return { icon: false, folded, names }
  needed -= names[levels[0].level]
  for (const { level, beside } of levels.slice(1, last)) {
    if (needed <= room) break
    // The first one leaves its place to the crumb that opens the menu.
    if (!folded.length) needed += separator + button
    needed -= beside + button + names[level]
    folded.push(level)
  }
  return { icon: true, folded, names }
}
