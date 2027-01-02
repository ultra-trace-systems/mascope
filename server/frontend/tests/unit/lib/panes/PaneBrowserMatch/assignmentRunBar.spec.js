import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { ref } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

import { useAssignmentLauncher } from '@/lib/panes/PaneBrowserMatch/stores'

// Which run the assignment ledger is showing, and the way to start another one.
// Both used to sit in the ledger's own panel header; they moved into the
// browser's switch bar, one row up, where they belong to the paradigm rather
// than to whichever of its two ledgers is on screen.

let runList
let runError
let focusedSample
// The reader's role in the focused workspace, and whether they are a
// superuser: who may start a run at all.
let workspaceRole
let superuser
// Bumped to tell the bar the three above changed after it mounted: a run that
// ends, or the reader moving to another sample.
const rev = ref(0)

const runFocus = vi.fn()
const runUnfocus = vi.fn()

const helpStub = {
  set: vi.fn(),
  docUrl: (path = '') => `/docs/${path}`,
  directive: () => ({}),
  right: () => ({}),
  left: () => ({}),
  top: () => ({}),
  bottom: () => ({}),
  bottom_end: () => ({})
}

function makeApp() {
  return {
    auth: { user: { id: 1, is_superuser: superuser } },
    data: {
      workspace: { focused: { workspace_id: 'w-1', my_role: workspaceRole } },
      sample: {
        get focused() {
          rev.value
          return focusedSample
        }
      },
      peakAssignment: {
        run: {
          get list() {
            rev.value
            return runList
          },
          get error() {
            rev.value
            return runError
          },
          get focused() {
            rev.value
            return runList[0] ?? null
          },
          focus: runFocus,
          unfocus: runUnfocus
        }
      }
    },
    ui: { help: helpStub }
  }
}

vi.mock('@/stores', () => ({ useApp: () => makeApp() }))

vi.mock('@/lib/base', async () => ({
  // Real: the point of the provenance tests below is that the bar hands this
  // component each run, which a stub could not tell us.
  BaseRunProvenance: (await vi.importActual('@/lib/base/BaseRunProvenance.vue')).default
}))

const GLOBAL_STUBS = {
  // No declared props, so `label` falls through as a DOM attribute and the
  // `[label="Assign sample"]` selector matches - the same shape the ledger's
  // spec uses, so the two halves of the "never two buttons" rule are counted
  // the same way.
  Button: { template: '<button><slot /></button>' },
  // Renders both slots the run selector fills, so what a user sees closed and
  // what they see in the open list are both under test - and reports a choice
  // through v-model the way PrimeVue does, so the binding is exercised rather
  // than bypassed.
  Select: {
    props: ['options', 'modelValue'],
    emits: ['update:modelValue'],
    template:
      '<div class="select">' +
      '<span class="select-value"><slot name="value" :value="modelValue" placeholder="Select run" /></span>' +
      '<button v-for="o in options" :key="o.peak_assignment_run_id" class="select-option" ' +
      '@click="$emit(\'update:modelValue\', o)">' +
      '<slot name="option" :option="o" /></button>' +
      '</div>'
  }
}

const { default: AssignmentRunBar } =
  await import('@/lib/panes/PaneBrowserMatch/AssignmentRunBar.vue')

// Records the tooltip text on the element, so a test can read what it says.
const TOOLTIP = {
  mounted(el, binding) {
    el.dataset.tooltip = binding.value ?? ''
  },
  updated(el, binding) {
    el.dataset.tooltip = binding.value ?? ''
  }
}

async function mountBar() {
  const wrapper = mount(AssignmentRunBar, {
    global: { stubs: GLOBAL_STUBS, directives: { tooltip: TOOLTIP, help: {} } }
  })
  await wrapper.vm.$nextTick()
  return wrapper
}

const SAMPLE = { sample_item_id: 'si-1', sample_item_name: 'Sample 1' }

const IMPORTED = {
  peak_assignment_run_id: 'run-2',
  engine: 'peaky',
  engine_version: '0.6.0',
  status: 'completed',
  tier_bands: { assigned: 0.6, candidate: 0.3 },
  calibration: { method: 'offset-aware' }
}
const IN_APP = {
  peak_assignment_run_id: 'run-1',
  engine: 'mascope',
  engine_version: '0.2.0',
  status: 'completed',
  tier_bands: { assigned: 0.8, candidate: 0.5 },
  calibration: null
}

beforeEach(() => {
  setActivePinia(createPinia())
  workspaceRole = 'editor'
  superuser = false
  runList = []
  runError = null
  focusedSample = SAMPLE
})
afterEach(() => vi.clearAllMocks())

// The run selector is where a reader learns which engine produced the ledger
// they are looking at. It matters here rather than only in the badge's own test
// because the bar auto-shows the newest completed run whatever produced it: an
// imported run is what a user sees by default, without ever opening the list.
describe('AssignmentRunBar run provenance', () => {
  const runSelect = (wrapper) => wrapper.find('.select')

  it('names the producing engine on the selected run, not only in the open list', async () => {
    runList = [IMPORTED, IN_APP]
    const wrapper = await mountBar()

    expect(runSelect(wrapper).find('.select-value').text()).toContain('peaky')
  })

  it('keeps the run label in the closed selector', async () => {
    // The #value slot is handed the raw v-model value - the record off the run
    // store - not the matched option, so a label carried only on the option
    // copy renders blank here while every other assertion still passes.
    runList = [IMPORTED, IN_APP]
    const wrapper = await mountBar()
    const closed = runSelect(wrapper).find('.select-value').text()

    expect(closed).toContain('#2')
    expect(closed).toContain('completed')
  })

  // A narrow bar cuts the label, so the hover has it whole.
  it('names the selected run on hover', async () => {
    runList = [IMPORTED, IN_APP]
    const wrapper = await mountBar()
    const name = runSelect(wrapper).find('.select-value .run-name')
    expect(name.attributes('data-tooltip')).toBe('#2 · completed')
  })

  it('carries each run its own provenance in the list', async () => {
    runList = [IMPORTED, IN_APP]
    const wrapper = await mountBar()
    const options = runSelect(wrapper).findAll('.select-option')

    expect(options).toHaveLength(2)
    // Newest first, so the import is #2 and the in-app run is #1.
    expect(options[0].text()).toContain('#2')
    expect(options[0].text()).toContain('peaky 0.6.0')
    expect(options[0].text()).toContain('calibration')
    expect(options[1].text()).toContain('Mascope 0.2.0')
    // An in-app run has no disclosure to make: its calibration is the sample's.
    expect(options[1].text()).not.toContain('calibration')
  })

  it('still marks an in-flight import as in progress', async () => {
    runList = [{ ...IMPORTED, status: 'importing' }]
    const wrapper = await mountBar()

    expect(runSelect(wrapper).find('.select-option').text()).toContain('importing…')
  })

  // 'pending' is the API's word for a run no task has taken up yet.
  it('names a run waiting for its task as queued, not by its status value', async () => {
    runList = [{ ...IN_APP, status: 'pending' }]
    const wrapper = await mountBar()
    const option = runSelect(wrapper).find('.select-option').text()

    expect(option).toContain('queued…')
    expect(option).not.toContain('pending')
  })

  it('reports the choice back to the run store', async () => {
    runList = [IMPORTED, IN_APP]
    const wrapper = await mountBar()

    // Through the control, not through the computed: the selector's v-model is
    // the half that would silently stop working if the writable computed were
    // ever bound one-way.
    await runSelect(wrapper).findAll('.select-option')[1].trigger('click')

    expect(runFocus).toHaveBeenCalledTimes(1)
    expect(runFocus.mock.calls[0][0].peak_assignment_run_id).toBe('run-1')
  })
})

// A run whose rows name peaks the sample no longer has (its peaks were found
// again after it ran) is marked where the run is chosen, not only once its
// ledger is open: the listing's `peaks_current` says so for every run.
describe('AssignmentRunBar stale-peaks mark', () => {
  const runSelect = (wrapper) => wrapper.find('.select')
  const closedMark = (wrapper) => runSelect(wrapper).find('.select-value [data-testid="stale-run"]')
  const optionMark = (wrapper) =>
    runSelect(wrapper).find('.select-option [data-testid="stale-run"]')

  it('marks a run whose peaks are gone, closed and in the list', async () => {
    runList = [{ ...IN_APP, peaks_current: false }]
    const wrapper = await mountBar()

    expect(closedMark(wrapper).exists()).toBe(true)
    expect(optionMark(wrapper).exists()).toBe(true)
    // Says what the ledger's notice says, before the run is opened.
    expect(optionMark(wrapper).attributes('data-tooltip')).toContain(
      "The sample's peaks were detected again after this run"
    )
    expect(closedMark(wrapper).attributes('data-tooltip')).toContain(
      'Assign the sample again to get rows for the current peaks'
    )
  })

  it.each([
    ['current', true],
    ['not checked', null],
    ['from a server that predates the field', undefined]
  ])('marks nothing for a run whose peaks are %s', async (_name, peaksCurrent) => {
    runList = [{ ...IN_APP, peaks_current: peaksCurrent }]
    const wrapper = await mountBar()

    expect(closedMark(wrapper).exists()).toBe(false)
    expect(optionMark(wrapper).exists()).toBe(false)
  })

  it('marks only the run that is stale', async () => {
    runList = [
      { ...IMPORTED, peaks_current: true },
      { ...IN_APP, peaks_current: false }
    ]
    const wrapper = await mountBar()
    const options = runSelect(wrapper).findAll('.select-option')

    // The closed selector shows the newest run, which is current.
    expect(closedMark(wrapper).exists()).toBe(false)
    expect(options[0].find('[data-testid="stale-run"]').exists()).toBe(false)
    expect(options[1].find('[data-testid="stale-run"]').exists()).toBe(true)
  })
})

// The bar renders in both assignment views - the batch-peak ledger and the
// per-sample one - so what it offers has to be right in a state the ledger's
// own spec never sees: no focused sample, and so no runs at all.
describe('AssignmentRunBar states', () => {
  const assignButton = (wrapper) => wrapper.find('[label="Assign sample"]')

  it('collapses to nothing at batch level', async () => {
    // The run store only loads for a focused sample, so at batch level there is
    // nothing to select and nothing to add to. A dead "Select run" box over the
    // batch-peak ledger would be worse than an empty bar - and so would an empty
    // wrapper, which grows to fill the bar and would push the paradigm switch
    // off centre.
    focusedSample = null
    const wrapper = await mountBar()

    expect(wrapper.find('.run-bar').exists()).toBe(false)
    // Nothing rendered at all, comments aside - not an empty div.
    expect(wrapper.element.children).toHaveLength(0)
  })

  // Not the same state, and the one the previous test would pass in by
  // accident: the sample is gone but the run list has not caught up yet. The
  // selector is still worth showing; the launch button has nothing to launch
  // for, so it is offered but disabled.
  it('disables the launch button when the run list outlives its sample', async () => {
    focusedSample = null
    runList = [IN_APP]
    const wrapper = await mountBar()

    expect(wrapper.find('.select').exists()).toBe(true)
    expect(assignButton(wrapper).attributes('disabled')).toBeDefined()
  })

  it('offers the selector and the launch button once a run exists', async () => {
    runList = [IN_APP]
    const wrapper = await mountBar()

    expect(wrapper.find('.select').exists()).toBe(true)
    expect(assignButton(wrapper).exists()).toBe(true)
    expect(assignButton(wrapper).attributes('disabled')).toBeUndefined()
  })

  // The ledger's other half of the "never two Assign peaks buttons at once"
  // rule: with no runs the ledger's empty state carries the only call to
  // action, so the bar must not offer a second one a row above it.
  it('leaves the call to action to the ledger when there are no runs', async () => {
    const wrapper = await mountBar()

    expect(assignButton(wrapper).exists()).toBe(false)
  })

  // ...but a run list that failed to load gets the load error, not the empty
  // state, so there is no button down there to defer to. A failed load must not
  // also cost the user the way to start a run.
  it('keeps the launch button when the run list failed to load', async () => {
    runError = new Error('nope')
    const wrapper = await mountBar()

    expect(wrapper.find('.select').exists()).toBe(false)
    expect(assignButton(wrapper).exists()).toBe(true)
  })

  it('opens the dialog the ledger owns', async () => {
    runList = [IN_APP]
    const wrapper = await mountBar()

    await assignButton(wrapper).trigger('click')

    // The bar holds no dialog of its own: the launch, its configuration and the
    // refusal it may come back with all stay beside the ledger they are about.
    expect(useAssignmentLauncher().configVisible).toBe(true)
  })
})

// A run of the focused sample still in flight holds the sample: the server
// refuses a second one as busy, so the button waits for it rather than inviting
// a click that does nothing useful.
describe('AssignmentRunBar while a run is in flight', () => {
  const assignButton = (wrapper) => wrapper.find('[label="Assign sample"]')
  const assignWrap = (wrapper) => wrapper.find('[data-testid="assign-sample-wrap"]')
  const run = (status) => ({ ...IN_APP, peak_assignment_run_id: `run-${status}`, status })

  it.each(['pending', 'running', 'importing'])(
    'waits with a spinner while the run is %s, and says why',
    async (status) => {
      runList = [run(status), IN_APP]
      const wrapper = await mountBar()

      expect(assignButton(wrapper).attributes('disabled')).toBeDefined()
      expect(assignButton(wrapper).attributes('loading')).toBe('true')
      expect(assignWrap(wrapper).attributes('data-tooltip')).toContain(
        "This sample's assignment run is in progress"
      )
    }
  )

  it.each(['completed', 'failed', 'cancelled'])(
    'is offered once the newest run is %s',
    async (status) => {
      runList = [run(status), IN_APP]
      const wrapper = await mountBar()

      expect(assignButton(wrapper).attributes('disabled')).toBeUndefined()
      expect(assignButton(wrapper).attributes('loading')).toBe('false')
      expect(assignWrap(wrapper).attributes('data-tooltip')).toBe('')
    }
  )

  it('is offered for a sample whose run list failed to load, with no run to wait for', async () => {
    runError = new Error('nope')
    const wrapper = await mountBar()

    expect(assignButton(wrapper).attributes('disabled')).toBeUndefined()
  })

  it.each(['failed', 'cancelled', 'completed'])(
    'comes back when the run ends %s',
    async (status) => {
      runList = [run('running')]
      const wrapper = await mountBar()
      expect(assignButton(wrapper).attributes('disabled')).toBeDefined()

      runList = [run(status)]
      rev.value++
      await wrapper.vm.$nextTick()

      expect(assignButton(wrapper).attributes('disabled')).toBeUndefined()
      expect(assignWrap(wrapper).attributes('data-tooltip')).toBe('')
    }
  )

  it('comes back when the reader moves to a sample with no run in flight', async () => {
    runList = [run('running')]
    const wrapper = await mountBar()
    expect(assignButton(wrapper).attributes('disabled')).toBeDefined()

    // The run list holds the focused sample's runs only.
    focusedSample = { sample_item_id: 'si-2', sample_item_name: 'Sample 2' }
    runList = [IN_APP]
    rev.value++
    await wrapper.vm.$nextTick()

    expect(assignButton(wrapper).attributes('disabled')).toBeUndefined()
  })

  // The run list learns of a new run only when it is read again, so the launch
  // itself holds the button until it does.
  it('waits while a launch is on its way for this sample', async () => {
    runList = [IN_APP]
    const wrapper = await mountBar()
    useAssignmentLauncher().launchingId = 'si-1'
    await wrapper.vm.$nextTick()

    expect(assignButton(wrapper).attributes('disabled')).toBeDefined()
    expect(assignWrap(wrapper).attributes('data-tooltip')).toContain('Starting the assignment run')

    useAssignmentLauncher().launchingId = null
    await wrapper.vm.$nextTick()
    expect(assignButton(wrapper).attributes('disabled')).toBeUndefined()
  })

  it('is not held by a launch for another sample', async () => {
    runList = [IN_APP]
    useAssignmentLauncher().launchingId = 'si-other'
    const wrapper = await mountBar()

    expect(assignButton(wrapper).attributes('disabled')).toBeUndefined()
  })
})

// The server answers a viewer's launch with a 403, so a viewer is not offered
// one: the button is disabled with what would enable it, the same answer the
// inspector card's Assign sample gives (stores/assignmentLauncher.js).
describe('AssignmentRunBar for a viewer', () => {
  const VIEWER_REASON = 'Ask an editor of this workspace to assign the sample'
  const assignButton = (wrapper) => wrapper.find('[label="Assign sample"]')
  const assignWrap = (wrapper) => wrapper.find('[data-testid="assign-sample-wrap"]')

  it('disables Assign sample with the reason, and opens nothing', async () => {
    workspaceRole = 'viewer'
    runList = [IN_APP]
    const wrapper = await mountBar()

    const button = assignButton(wrapper)
    expect(button.attributes('disabled')).toBeDefined()
    // Refused, not waiting: no spinner.
    expect(button.attributes('loading')).toBe('false')
    expect(assignWrap(wrapper).attributes('data-tooltip')).toBe(VIEWER_REASON)
    const described = button.attributes('aria-describedby')
    expect(described).toBeTruthy()
    expect(wrapper.find(`[id="${described}"]`).text()).toBe(VIEWER_REASON)

    await button.trigger('click')
    expect(useAssignmentLauncher().configVisible).toBe(false)
  })

  it("gives a viewer the role's reason, not the run's, while a run is in flight", async () => {
    workspaceRole = 'viewer'
    runList = [{ ...IN_APP, status: 'running' }]
    const wrapper = await mountBar()

    expect(assignButton(wrapper).attributes('loading')).toBe('false')
    expect(assignWrap(wrapper).attributes('data-tooltip')).toBe(VIEWER_REASON)
  })

  it('offers it to a superuser who only views the workspace', async () => {
    workspaceRole = 'viewer'
    superuser = true
    runList = [IN_APP]
    const wrapper = await mountBar()

    expect(assignButton(wrapper).attributes('disabled')).toBeUndefined()
    expect(assignButton(wrapper).attributes('aria-describedby')).toBeUndefined()
    expect(assignWrap(wrapper).attributes('data-tooltip')).toBe('')
  })

  it('offers it to an editor, with no hidden reason', async () => {
    runList = [IN_APP]
    const wrapper = await mountBar()

    expect(assignButton(wrapper).attributes('disabled')).toBeUndefined()
    expect(assignButton(wrapper).attributes('aria-describedby')).toBeUndefined()
    expect(wrapper.find('.visually-hidden').exists()).toBe(false)
  })
})
