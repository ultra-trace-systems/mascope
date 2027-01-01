import { computed } from 'vue'

import { peakAssignmentEnabled } from '@/lib/features'
import { locationCrumbs } from '@/lib/location/crumbs'
import { outlineOrder } from '@/lib/sidebar/outline'
import { useOpenMatch } from '@/lib/panes/PaneBrowserMatch/stores/openMatch.js'
import { useSampleScroller } from '@/lib/panes/PaneBrowserSample/stores/sampleScroller.js'
import { useApp } from '@/stores'
import { isAcquisitionWorkspace } from '@/stores/data/modules/workspace'

/**
 * The top bar's chain, read off the stores at the levels the location
 * serialises (lib/location/schema.js), and what a click on each crumb does.
 *
 * A click on a crumb unfocuses every level shown after it, deepest first: the
 * crumb's own level is then the deepest one open. The workspace's and the
 * dataset's crumbs, and the batch's behind a destination, also leave the
 * destination (SidebarMenu.vue).
 *
 * @returns {Object} crumbs, the chain (lib/location/crumbs.js); unfocusBelow,
 *   which takes a crumb; and step, which focuses the neighbour an arrow of
 *   the batch or the sample crumb names
 */
export function useLocationChain() {
  const app = useApp()
  const sampleScroller = useSampleScroller()
  // With peak assignment on, the chain below the sample follows the detail
  // column: the ledger's row, or the collection and the ion while *Open
  // match* shows a match there (MAS-713). Without it, the Targets view.
  const openMatch = peakAssignmentEnabled ? useOpenMatch() : null

  // The samples in the order the sample table shows them, sorted and
  // filtered: none when its search matches nothing. The store's own list only
  // while the table is not on screen.
  const sampleOrder = computed(() =>
    sampleScroller.bound ? (sampleScroller.sortedSamples ?? []) : (app.data.sample?.list ?? [])
  )

  const crumbs = computed(() => {
    const peak = app.data.peak?.focused ?? null
    return locationCrumbs({
      workspace: app.data.workspace.focused,
      dataset: app.data.dataset.focused,
      batch: app.data.batch.focused,
      batchOrder: outlineOrder(
        app.data.batch.list ?? [],
        isAcquisitionWorkspace(app.data.workspace.focused)
      ),
      samples: app.data.sample?.selected ?? [],
      sampleOrder: sampleOrder.value,
      mode: openMatch && !openMatch.viewOpen ? 'assignments' : 'targets',
      collection: app.data.match?.collection.focused ?? null,
      ion: app.data.match?.visualized.ion ?? null,
      peak,
      peakFormula: peak
        ? (app.data.peakAssignment?.peak.forPeak(peak.peak_id)?.assigned_formula ?? null)
        : null,
      behind: Boolean(app.ui.destination.active)
    })
  })

  // How each level below the workspace is closed.
  const unfocus = {
    dataset: () => app.data.dataset.unfocus(),
    batch: () => app.data.batch.unfocus(),
    samples: () => app.data.sample.unfocus(),
    peak: () => app.data.peak.unfocus(),
    collection: () => app.data.match.collection.unfocus(),
    ions: () => app.data.match.visualized.clear()
  }

  /** Close every level the chain shows after `crumb`, deepest first. */
  const unfocusBelow = (crumb) => {
    const chain = crumbs.value
    const index = chain.findIndex((c) => c.level === crumb.level)
    for (const below of chain.slice(index + 1).reverse()) unfocus[below.level]()
  }

  // By id, so what is focused is the store's current record.
  const step = (level, record) => {
    if (level === 'batch') {
      app.data.batch.focus({ sample_batch_id: record.sample_batch_id })
    } else if (level === 'samples') {
      app.data.sample.focus({ sample_item_id: record.sample_item_id })
      sampleScroller.scrollToSample(record.sample_item_id)
    }
  }

  return { crumbs, unfocusBelow, step }
}
