<script setup>
import { computed, provide, ref, useId, watch } from 'vue'

import SelectButton from 'primevue/selectbutton'

import { useApp } from '@/stores'
import { peakAssignmentEnabled } from '@/lib/features'
import {
  LEDGER_COUNT_HOST,
  SCOPE_BATCH,
  SCOPE_LABELS,
  SCOPE_SAMPLE,
  scopeOf
} from '@/lib/ledger/scope.js'

import AssignmentRunBar from './AssignmentRunBar.vue'
import BatchAssignControl from './BatchAssignControl.vue'
import MatchCollectionTable from './MatchCollectionTable.vue'
import MatchIonTable from './MatchIonTable.vue'
import PaneBrowserAssignment from './PaneBrowserAssignment.vue'
import PaneBrowserBatchPeaks from './PaneBrowserBatchPeaks.vue'
import { useBatchLedgerReturn } from './stores/batchLedgerReturn.js'

const app = useApp()

// Two layouts share this pane. With peak-centric assignment off it is the
// targeted browser: the target collections, then a collection's ions, as it
// always was. With it on it is the ledger column of the chemistry-first main
// area (MAS-713, docs/dev/ux_review_2026_10.md, M8): the assignment ledger,
// the first thing the main area shows, in one of two scopes.
//
// The scope switch, This sample or Whole batch, is the ledger's header: the
// focused sample's own assignments, or the batch's batch peaks. The targets
// are a chip in the ledger's tier strip (the Targets chip), not a mode of
// their own, since a target match is a ledger row (the fold,
// docs/dev/peak_assignment_paradigm.md, section 5.4). The scope is the tab
// store's `active` (lib/ledger/scope.js), so the location keeps it and the tab
// store's rules move it: a batch opens on Whole batch, and a sample unfocused
// leaves This sample.
//
// The ledger under the bar draws its count in it, beside the switch: the switch
// names the ledger, so the ledger has no header row of its own (MAS-2017).
const countHost = ref(null)
provide(LEDGER_COUNT_HOST, countHost)

// The bar also carries the action that fills whichever ledger is showing: the
// run selector and Assign sample on This sample (AssignmentRunBar), Assign
// batch and where the batch stands on Whole batch (BatchAssignControl). Both
// apply to the scope as a whole rather than to a row of the table below. They
// render inside this bar rather than as a row beside it, so the column's height
// arithmetic below keeps covering them.
// The way between the two ledgers as steps of the browser's history, made only
// where the ledgers are drawn: it listens to the browser's Back and Forward.
const ledgerReturn = peakAssignmentEnabled ? useBatchLedgerReturn() : null
const scope = computed(() => scopeOf(app.ui.tab.active))

// This sample needs a sample: without one it is disabled and says what
// enables it, in a tooltip on the switch and as its accessible description.
const noSample = computed(() => !app.data.sample.focused)
const NO_SAMPLE_REASON = 'This sample needs a sample: select one in the sample strip'
const reasonId = useId()
const scopeOptions = computed(() => [
  { label: SCOPE_LABELS[SCOPE_SAMPLE], value: SCOPE_SAMPLE, disabled: noSample.value },
  { label: SCOPE_LABELS[SCOPE_BATCH], value: SCOPE_BATCH, disabled: false }
])

// A switch of scope is a step of the browser's history, as opening a sample
// from a batch row is (stores/batchLedgerReturn.js): Back returns to the
// scope left, with its row.
function setScope(next) {
  if (!next || next === scope.value) return
  if (next === SCOPE_SAMPLE) {
    ledgerReturn.showSample()
    // The user's own pick, which the tab store's watchers leave alone for a
    // moment. Whole batch needs none: no watcher leaves it in this layout.
    app.ui.tab.pick(SCOPE_SAMPLE)
  } else if (ledgerReturn.available) {
    ledgerReturn.back()
  } else {
    app.ui.tab.active = SCOPE_BATCH
  }
}

/**
 * Utility function to allow scrolling to matches in the watchers below
 * Lock prevents race conditions when focusing propagates through hierarchy,
 * ensuring only the initially focused level is scrolled to.
 */
let scrollLock = false
const scrollToMatch = (target) => {
  if (!scrollLock && target) {
    scrollLock = true
    setTimeout(() => {
      const element = document.getElementById(
        `match-${target.target_collection_id || target.target_ion_id}`
      )
      element?.scrollIntoView({ behavior: 'smooth', block: 'start' })
      scrollLock = false
    }, 300)
  }
}

/**
 * Watch collection focus changes
 * Clear visualized matches when collection changes or is deselected
 */
watch(
  () => app.data.match.collection.focused,
  (collection, oldCollection) => {
    const collectionChanged =
      collection?.target_collection_id !== oldCollection?.target_collection_id

    // Clear visualized match on collection change or deselection
    if (!collection || collectionChanged) {
      app.data.match.visualized.clear()
    }

    // Clear ion selection when collection changes (but not when first selecting)
    if (collectionChanged && oldCollection) {
      app.data.match.ion.unfocus()
    }

    if (collection) {
      scrollToMatch(collection)
    }
  }
)

/**
 * Watch ion focus changes
 */
watch(
  () => app.data.match.ion.focused,
  (ion) => {
    if (ion) {
      scrollToMatch(ion)
    } else {
      // Clear visualized match when ion is unfocused
      app.data.match.visualized.clear()
    }
  }
)

/**
 * Watch sample changes - re-scroll to current selection
 */
watch(
  () => app.data.sample.focused,
  () => {
    const currentSelection = app.data.match.ion.focused ?? app.data.match.collection.focused
    if (currentSelection) {
      scrollToMatch(currentSelection)
    }
  }
)
</script>

<template>
  <div class="browser-switch">
    <template v-if="peakAssignmentEnabled">
      <div
        class="switch-bar"
        v-help.bottom="{
          message: `
            <h1>The ledger</h1>
            <p>
            The assignments, in one of two scopes. <b>This sample</b> lists
            every peak of the focused sample. <b>Whole batch</b> lists each
            species seen across the batch's samples, with the formula they
            agree on. Beside the switch are the count of rows and the scope's
            action: the run shown and <b>Assign sample</b>, or where the batch
            stands and <b>Assign batch</b>. Hover text that is cut short to
            read it whole. Below, the search box and the tier chips narrow the
            rows, the <b>Targets</b> chip keeps those a target compound names,
            and <b>Show</b> chooses what they show. Each scope keeps its own
            choices.
            </p>`,
          doc: app.ui.help.docUrl('how-it-works/peak-assignment/#the-assignment-ledger')
        }"
      >
        <span
          v-tooltip.bottom="noSample ? NO_SAMPLE_REASON : null"
          :aria-describedby="noSample ? reasonId : undefined"
          class="scope-switch-wrap"
          :class="{ 'scope-moved': app.ui.tab.moved === scope }"
        >
          <SelectButton
            :modelValue="scope"
            :options="scopeOptions"
            optionLabel="label"
            optionValue="value"
            optionDisabled="disabled"
            :allowEmpty="false"
            size="small"
            aria-label="Ledger scope"
            data-testid="scope-switch"
            @update:modelValue="setScope"
          />
        </span>
        <span v-if="noSample" :id="reasonId" hidden>{{ NO_SAMPLE_REASON }}</span>
        <!-- The ledger's count is drawn in here by the ledger. -->
        <span ref="countHost" class="count-host" />
        <template v-if="app.data.batch.focused">
          <BatchAssignControl v-if="scope === SCOPE_BATCH" />
          <AssignmentRunBar v-else />
        </template>
      </div>
      <template v-if="app.data.batch.focused">
        <PaneBrowserBatchPeaks v-if="scope === SCOPE_BATCH" />
        <PaneBrowserAssignment v-else />
      </template>
    </template>
    <template v-else>
      <MatchIonTable v-if="app.data.match.collection.focused" />
      <MatchCollectionTable v-else />
    </template>
  </div>
</template>

<style scoped>
/* The panes below size themselves from this column, not from the window: the
   switch bar takes its natural height and whatever is left is the pane's, so
   the bar cannot push a table past the bottom of the splitter panel. */
.browser-switch {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  container: ledger-column / inline-size;
}
/* One row: the scope switch on the left, the ledger's count, then the scope's
   own action - the run selector and Assign sample, or where the batch stands
   and Assign batch - in the rest. Left rather than centred, so the switch
   keeps its place whatever the action beside it. The action narrows to what
   its controls need (its flex-basis) before the bar wraps, so the bar is one
   row at the default column widths from a 1280 px window up. Below that it
   wraps rather than overflows: the ledger column is user-resizable, and a
   header that clips its own last control is what this row exists to replace. */
.switch-bar {
  display: flex;
  flex-flow: row wrap;
  align-items: center;
  justify-content: flex-start;
  gap: var(--space-1) var(--space-2);
  padding: var(--space-1);
}
.scope-switch-wrap,
.count-host {
  display: inline-flex;
  flex: none;
}
/* No gap for a count that is not drawn: no run, no rows, a failed load. */
.count-host:empty {
  display: none;
}
/* In a narrow column the count is its number alone: what it counts leaves the
   eye, not the page, and its hover says it. The search box comes next there,
   and needs no more room over it than its row's gap. */
@container ledger-column (max-width: 560px) {
  .switch-bar {
    padding-bottom: 0;
  }
  .count-host :deep(.count-noun) {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
    white-space: nowrap;
  }
}
.browser-switch > :not(.switch-bar) {
  flex: 1 1 auto;
  min-height: 0;
}
</style>
