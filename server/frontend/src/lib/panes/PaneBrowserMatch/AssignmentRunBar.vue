<script setup>
import { computed, useId } from 'vue'

import Button from 'primevue/button'
import Select from 'primevue/select'
import Tag from 'primevue/tag'

import { BaseRunProvenance } from '@/lib/base'
import { isRunInFlight, runStatusLabel } from '@/lib/runStatus'
import { useApp } from '@/stores'

import { assignHoldReason, assignRefusalReason, useAssignmentLauncher } from './stores'

/**
 * Which run the assignment ledger is showing, and the way to start another one.
 *
 * Both used to sit in a header of the ledger's own, beside the view controls,
 * which left four controls competing for a pane that is often half a window
 * wide - the run selector was the first to be squeezed out of it. They belong a
 * row up regardless: the run is what the whole Assignments paradigm is reading,
 * the same way the Targets/Assignments switch beside them picks the paradigm
 * itself, and both outlive whichever ledger happens to be on screen.
 *
 * Rendered inside PaneBrowserMatch's switch bar, so it inherits the bar's
 * feature-flag gate rather than carrying a second copy of it, and only for a
 * focused sample: the batch level takes the same corner for its own action
 * (BatchAssignControl).
 */
const app = useApp()
const launcher = useAssignmentLauncher()

const runs = computed(() => app.data.peakAssignment.run)

// One dropdown option per run, labelled with its ordinal and its status in
// words (runStatus.js) rather than the API's value. The ellipsis marks only
// runs still in flight - failed/cancelled runs are done, just not completed
// (runStatus.js, mirroring the backend's non-terminal statuses).

// Label a run from the run itself rather than from a property carried on the
// option copy. The `#value` slot is handed the raw v-model value - the record
// straight off the run store - not the matched option, so a label that lived
// only on the option would render blank in the closed selector.
function runLabel(run) {
  if (!run) return ''
  const list = runs.value.list
  const index = list.findIndex((r) => r.peak_assignment_run_id === run.peak_assignment_run_id)
  const ordinal = index === -1 ? '' : `#${list.length - index} · `
  return `${ordinal}${runStatusLabel(run.status)}${isRunInFlight(run) ? '…' : ''}`
}

const runOptions = computed(() => runs.value.list.map((run) => ({ ...run, _label: runLabel(run) })))

// A run whose rows name peaks the sample no longer has: its peaks were found
// again after it ran. The runs listing says so (`peaks_current`), so the
// selector can mark it before it is opened; the ledger's own notice says the
// same once it is. Null - not completed, no rows, not checked - marks nothing.
const STALE_RUN_TOOLTIP =
  "The sample's peaks were detected again after this run, so its rows cannot be opened. " +
  'Assign the sample again to get rows for the current peaks.'
const isStale = (run) => run?.peaks_current === false

const selectedRun = computed({
  get: () => runs.value.focused,
  set: (run) => (run ? runs.value.focus(run) : runs.value.unfocus())
})

// The parent only renders this bar for a focused sample - the batch level gets
// BatchAssignControl in the same corner instead - so what is left to decide
// here is the sample that has no runs yet: nothing to select and nothing to
// show, rather than a dead "Select run" box over an empty ledger.
//
// The button outlives the selector by one state: a run list that failed to
// load has no empty state to carry the call to action, and a failed load must
// not also cost the user the way to start a run. Its counterpart in the
// ledger's empty state (the `v-else` "No assignment runs" branch of
// PaneBrowserAssignment's `#state` slot) fills in for the other direction, so exactly one of the two is
// offered at any time. The four run states are a set maintained in two files;
// no single mount can see both halves, because every spec that mounts
// PaneBrowserMatch stubs the ledger at the module boundary. Change one branch,
// read the other.
const canAssign = computed(() => runs.value.list.length > 0 || Boolean(runs.value.error))

// A run of this sample still in flight, or a launch on its way for it: the
// server would refuse another run as busy, so the button waits with a spinner
// and says why. It comes back once the run list shows the run ended - failed
// and cancelled included - or the reader moves to a sample with none running.
// A viewer is refused outright: the server answers their launch with a 403,
// so the button is disabled with what would enable it, as the inspector
// card's is (stores/assignmentLauncher.js, one answer for both), and no spinner.
const holdReason = computed(() => assignHoldReason(app, launcher))
const blockedReason = computed(() => assignRefusalReason(app, launcher))
const reasonId = useId()
</script>

<template>
  <!-- Nothing at all rather than an empty box: this grows to fill the bar, so
       an always-rendered wrapper would sit there as a blank flex item, taking
       the room from a switch it has nothing to show beside. -->
  <div v-if="runOptions.length || canAssign" class="run-bar">
    <Select
      v-if="runOptions.length"
      v-model="selectedRun"
      :options="runOptions"
      optionLabel="_label"
      dataKey="peak_assignment_run_id"
      size="small"
      placeholder="Select run"
      ariaLabel="Assignment run"
      class="run-select"
      :pt="
        app.ui.help.bottom(
          { title: 'Assignment Runs', helpKey: 'assignment-runs' },
          { doc: app.ui.help.docUrl('how-it-works/peak-assignment/#assignment-runs') }
        )
      "
    >
      <!-- Which engine produced the run travels with the run itself, in
           both the closed selector and the open list: a published run is
           first-class and the ledger defaults to the newest completed run
           whatever produced it, so the engine has to be visible wherever a
           run is named rather than only after opening a menu. -->
      <template #value="{ value, placeholder }">
        <span v-if="value" class="run-option">
          <!-- Named on hover too: a narrow bar cuts it. -->
          <span class="run-name" v-tooltip.bottom="runLabel(value)">{{ runLabel(value) }}</span>
          <BaseRunProvenance :run="value" compact />
          <Tag
            v-if="isStale(value)"
            value="old peaks"
            severity="warn"
            icon="pi ph ph-warning"
            class="stale-run"
            data-testid="stale-run"
            style="font-size: 11px"
            v-tooltip.top="STALE_RUN_TOOLTIP"
          />
        </span>
        <span v-else>{{ placeholder }}</span>
      </template>
      <template #option="{ option }">
        <span class="run-option">
          <span class="run-name">{{ option._label }}</span>
          <BaseRunProvenance :run="option" />
          <Tag
            v-if="isStale(option)"
            value="old peaks"
            severity="warn"
            icon="pi ph ph-warning"
            class="stale-run"
            data-testid="stale-run"
            style="font-size: 11px"
            v-tooltip.top="STALE_RUN_TOOLTIP"
          />
        </span>
      </template>
    </Select>

    <!-- The tooltip sits on a wrapper: a disabled button gets no hover of
         its own, and the reason is what a disabled button most needs. -->
    <span
      v-if="canAssign"
      v-tooltip.bottom="blockedReason"
      class="assign-wrap"
      data-testid="assign-sample-wrap"
    >
      <Button
        label="Assign sample"
        icon="pi ph ph-magic-wand"
        size="small"
        :loading="Boolean(holdReason)"
        :disabled="!app.data.sample.focused || Boolean(blockedReason)"
        :aria-describedby="blockedReason ? reasonId : undefined"
        @click="launcher.configVisible = true"
        :pt="
          app.ui.help.bottom(
            `
            <h1>Assign Sample</h1>
            <p>
            Launches an assignment run for this sample: every peak is matched
            against the known target library first, then optionally through the
            untargeted composition search. Opens the run configuration. While a
            run of the sample is in progress, it waits for that run to end.
            It needs the editor role in the workspace.
            </p>`,
            { doc: app.ui.help.docUrl('how-it-works/peak-assignment/#the-two-stages') }
          )
        "
      />
      <span v-if="blockedReason" :id="reasonId" class="visually-hidden">{{ blockedReason }}</span>
    </span>
  </div>
</template>

<style scoped>
/* Takes the width the switch and the count beside it do not, so the run - the
   thing this whole paradigm is reading - gets the room rather than a gap in the
   middle of the bar. Its basis is what the button and the selector at its
   narrowest take: with less than that left, it moves to a line of its own
   rather than off the edge of the column. */
.run-bar {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: var(--space-2);
  flex: 1 1 16rem;
  min-width: 0;
  container: run-bar / inline-size;
}

/* Grows into that room and shrinks out of it again: the browser column is
   user-resizable, and the label ellipses inside (.run-name), so a squeezed
   selector loses characters instead of pushing the button out of the bar -
   which is what the ledger header used to do. */
.run-select {
  flex: 0 1 auto;
  min-width: 7rem;
}
/* With no room for the whole selector, its chips show their icons alone: their
   words leave the eye, not the page, and each chip's hover names it. The open
   list, which is not in the bar, keeps them. */
@container run-bar (max-width: 370px) {
  .run-select :deep(.p-tag-label) {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
    white-space: nowrap;
  }
}

/* Run label + its provenance chips, in the closed selector and the open list.
   Applied inside Select's teleported overlay too, so these rules have to live
   wherever the Select is declared. */
.run-option {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  min-width: 0;
}
/* Never squeezed out by the label beside it: the mark is what tells a reader
   the run cannot be opened against the current peaks. */
.stale-run {
  flex: none;
}
.assign-wrap {
  display: inline-flex;
  flex: none;
}
.run-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
/* The reason, read by a screen reader: the tooltip is hover-only. */
.visually-hidden {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
}
</style>
