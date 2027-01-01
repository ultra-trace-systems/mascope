import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { reactive, nextTick } from 'vue'
import { createPinia, setActivePinia, disposePinia } from 'pinia'
import { mount, flushPromises } from '@vue/test-utils'

// The top bar's breadcrumb below the batch (MAS-155): the sample with its
// arrows, then the collection and the ion in the Targets view or the ledger's
// row in the Assignments view. A click on a crumb closes what is open below
// it; a right-click opens its level's own menu. The sample arrows step in the
// order the sample table shows the samples, on the real sample-scroller store.

const mocks = vi.hoisted(() => ({
  app: null,
  // With peak assignment on, the view below the sample is the detail
  // column's: the ledger's row, or the match *Open match* shows (MAS-713).
  flags: { peakAssignment: false },
  openMatch: null,
  menus: {
    batch: null,
    dataset: null,
    sample: null,
    collection: null,
    ion: null
  }
}))

vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/lib/features', () => ({
  get peakAssignmentEnabled() {
    return mocks.flags.peakAssignment
  }
}))
vi.mock('@/lib/panes/PaneBrowserMatch/stores/openMatch.js', () => ({
  useOpenMatch: () => mocks.openMatch
}))
vi.mock('@/stores/auth', () => ({ useAuth: () => ({ user: { user_id: 1 } }) }))
vi.mock('@/stores/data/modules/workspace', async (importOriginal) => ({
  ...(await importOriginal()),
  workspaceIcon: () => 'ph-flask'
}))
vi.mock('@/api', () => ({
  api: {
    http: { get: vi.fn() },
    socket: { on: vi.fn(), off: vi.fn(), addSubscription: vi.fn(), removeSubscription: vi.fn() }
  }
}))
vi.mock('@/lib/dialogs', () => ({ DialogWorkspaceOp: true, DialogWorkspaceMembership: true }))
vi.mock('@/lib/panes', async () => ({
  BatchContextMenu: true,
  DatasetContextMenu: true,
  DialogPasteIntoNew: true,
  useBatchContextMenu: () => mocks.menus.batch,
  useDatasetContextMenu: () => mocks.menus.dataset,
  useSampleContextMenu: () => mocks.menus.sample
}))
vi.mock('@/lib/panes/PaneBrowserMatch/stores/collectionContextMenu.js', () => ({
  useCollectionContextMenu: () => mocks.menus.collection
}))
vi.mock('@/lib/panes/PaneBrowserMatch/stores/ionContextMenu.js', () => ({
  useIonContextMenu: () => mocks.menus.ion
}))
vi.mock('@/lib/toolbars/ToolbarAppFilters/SidebarMenu/state.js', () => ({
  useSidebarMenu: () => ({ open: false, tab: 'notifications' })
}))
const pane = vi.hoisted(() => ({ default: { template: '<div><slot /></div>' } }))
vi.mock('@/lib/toolbars/ToolbarAppFilters/SidebarMenu/UserSettingsPane.vue', () => pane)
vi.mock('@/lib/toolbars/ToolbarAppFilters/SidebarMenu/NotificationPane.vue', () => pane)
vi.mock('@/lib/toolbars/ToolbarAppFilters/SidebarMenu/AboutPane.vue', () => pane)

import SidebarMenu from '@/lib/toolbars/ToolbarAppFilters/SidebarMenu/SidebarMenu.vue'
import { useSampleScroller } from '@/lib/panes/PaneBrowserSample/stores/sampleScroller.js'

const WORKSPACE = { workspace_id: 'w1', workspace_name: 'Workspace 1' }
const DATASET = { dataset_id: 'd1', dataset_name: 'Dataset 1' }
const BATCH = { sample_batch_id: 'b1', sample_batch_name: 'Batch 1', dataset_id: 'd1' }
const sample = (id, name) => ({ sample_item_id: id, sample_item_name: name })
// The store's list, and the table's order of it: sorted another way, one
// sample filtered out.
const SAMPLES = [sample('s1', 'Alpha'), sample('s2', 'Beta'), sample('s3', 'Gamma')]
const SHOWN = [SAMPLES[2], SAMPLES[0]]
const COLLECTION = {
  target_collection_id: 'tc1',
  target_collection_name: 'Calibrants',
  target_collection_type: 'Calibrant'
}
const ION = { target_ion_id: 'ti1', target_ion_formula: 'HNO3NO3-' }
const PEAK = { peak_id: 7, mz: 124.98366 }

let pinia
let wrapper
let scrollInView
const workspaceMenu = vi.fn()
// The order the unfocus calls came in, by level.
let closed

// `mode` is the view below the sample: 'targets' is the layout without peak
// assignment, 'assignments' the layout with it, the detail column on the
// ledger's row, and 'match' that layout with *Open match*'s view open.
const mountMenu = async ({
  samples = [SAMPLES[0]],
  mode = 'targets',
  collection = COLLECTION,
  ion = ION,
  peak = null,
  destination = null,
  table = true,
  shown = SHOWN
} = {}) => {
  closed = []
  const close = (level) => vi.fn(() => closed.push(level))
  mocks.flags.peakAssignment = mode !== 'targets'
  mocks.openMatch = reactive({ viewOpen: mode === 'match' })
  mocks.app = reactive({
    data: {
      workspace: { focused: WORKSPACE, unfocus: close('workspace') },
      dataset: { focused: DATASET, focusedId: 'd1', unfocus: close('dataset') },
      batch: {
        focused: BATCH,
        focusedId: 'b1',
        list: [BATCH],
        focus: vi.fn(),
        unfocus: close('batch')
      },
      sample: {
        selected: samples,
        list: SAMPLES,
        focus: vi.fn(({ sample_item_id }) => {
          mocks.app.data.sample.selected = SAMPLES.filter(
            (s) => s.sample_item_id === sample_item_id
          )
        }),
        unfocus: close('samples')
      },
      peak: { focused: peak, unfocus: close('peak') },
      match: {
        collection: { focused: collection, unfocus: close('collection') },
        visualized: { ion, clear: close('ions') }
      },
      peakAssignment: {
        peak: { forPeak: (id) => (id === 7 ? { assigned_formula: 'HNO3NO3-' } : null) }
      }
    },
    auth: { user: { username: 'user' }, logout: vi.fn() },
    ui: {
      destination: {
        active: destination,
        home: vi.fn(() => (mocks.app.ui.destination.active = null))
      },
      split: { left: 30 },
      help: { set: vi.fn() },
      notification: { clearRecentBadge: vi.fn() }
    }
  })
  mocks.menus = {
    batch: { onClick: vi.fn() },
    dataset: { onClick: vi.fn() },
    sample: { onClick: vi.fn() },
    collection: { onClick: vi.fn() },
    ion: { onClick: vi.fn() }
  }
  scrollInView = vi.fn()
  if (table) {
    // The sample table as it binds itself: its rows in the order it shows them.
    useSampleScroller().bind(
      { processedData: shown, getVirtualScrollerRef: () => ({ scrollInView }) },
      () => SAMPLES,
      () => ({ sortField: null, sortOrder: 1 })
    )
  }
  wrapper = mount(SidebarMenu, {
    global: {
      directives: { tooltip: (el, { value }) => (el.dataset.tip = value ?? '') },
      stubs: {
        Button: {
          props: ['icon', 'label', 'disabled'],
          template: '<button :disabled="disabled" :data-icon="icon">{{ label }}</button>'
        },
        Drawer: true,
        Tabs: true,
        // The workspace's menu, the one the top bar holds itself.
        ContextMenu: { template: '<div />', methods: { toggle: workspaceMenu } }
      }
    }
  })
  await flushPromises()
}

const crumbs = () => wrapper.findAll('button.crumb')
const said = () => crumbs().map((crumb) => crumb.text())
const crumb = (level) => wrapper.get(`button.crumb[data-level="${level}"]`)
const arrow = (level, side) =>
  wrapper.get(`.arrow-wrap[data-level="${level}"] [data-icon="pi pi-arrow-${side}"]`)
const tip = (level, side) => arrow(level, side).element.closest('.arrow-wrap').dataset.tip

beforeEach(() => {
  localStorage.clear()
  pinia = createPinia()
  setActivePinia(pinia)
})

afterEach(() => {
  wrapper?.unmount()
  disposePinia(pinia)
})

// The open batch's "...", beside its crumb: the batch's actions with the
// sidebar collapsed to its rail, and behind a destination.
describe("the open batch's menu button", () => {
  const button = () => wrapper.find('[data-testid="batch-crumb-menu"] button')

  it.each([null, 'recent'])(
    'opens the menu a right-click on the crumb does (%s)',
    async (destination) => {
      await mountMenu({ destination })
      expect(button().attributes('aria-label')).toBe('Actions for batch Batch 1')

      await button().trigger('click')
      await crumb('batch').trigger('contextmenu')

      const [[pressed], [clicked]] = mocks.menus.batch.onClick.mock.calls
      expect(pressed.type).toBe('contextmenu')
      // Neither names a row, which makes it the open batch's.
      expect(pressed.data).toBeUndefined()
      expect(clicked.data).toBeUndefined()
    }
  )

  it('is off with the reason while the batch is processed', async () => {
    await mountMenu()
    mocks.app.data.batch.focused = { ...BATCH, status: 'processing' }
    await nextTick()

    expect(button().element.disabled).toBe(true)
    expect(button().element.parentElement.dataset.tip).toMatch(/being processed/)
  })
})

describe('the chain below the batch', () => {
  it('goes through the sample to the collection and the open ion', async () => {
    await mountMenu()

    expect(said()).toEqual([
      'Workspace 1',
      'Dataset 1',
      'Batch 1',
      'Alpha',
      'Calibrants',
      'HNO3NO3-'
    ])
    // The deepest level is where the person is, and the only one marked so.
    expect(wrapper.findAll('[aria-current="location"]')).toHaveLength(1)
    expect(crumb('ions').attributes('aria-current')).toBe('location')
    expect(crumb('ions').classes()).toContain('current')
    expect(crumb('collection').classes()).not.toContain('current')
    // The workspace's crumb takes its kind's icon.
    expect(crumb('workspace').attributes('data-icon')).toBe('pi ph ph-flask')
    expect(crumb('dataset').attributes('data-icon')).toBe('pi ph ph-folder-open')
    // One separator between each two crumbs.
    expect(wrapper.findAll('.separator')).toHaveLength(5)
  })

  it("goes to the sample ledger's focused row in the Assignments view", async () => {
    await mountMenu({ mode: 'assignments', peak: PEAK })

    expect(said()).toEqual([
      'Workspace 1',
      'Dataset 1',
      'Batch 1',
      'Alpha',
      'HNO3NO3- · m/z 124.9837'
    ])
    expect(crumb('peak').attributes('aria-current')).toBe('location')
  })

  it('goes to the collection and the ion while Open match shows a match', async () => {
    await mountMenu({ mode: 'match', peak: PEAK })

    expect(said()).toEqual([
      'Workspace 1',
      'Dataset 1',
      'Batch 1',
      'Alpha',
      'Calibrants',
      'HNO3NO3-'
    ])
    expect(crumb('ions').attributes('aria-current')).toBe('location')
  })

  it('counts several selected samples, with no sample arrows', async () => {
    await mountMenu({ samples: SAMPLES, collection: null })

    expect(said()).toEqual(['Workspace 1', 'Dataset 1', 'Batch 1', '3 samples'])
    expect(wrapper.find('.arrow-wrap[data-level="samples"]').exists()).toBe(false)
  })

  it('stops at the batch behind a destination, with no arrows', async () => {
    await mountMenu({ destination: 'recent' })

    expect(said()).toEqual(['Workspace 1', 'Dataset 1', 'Batch 1'])
    expect(wrapper.find('.arrow-wrap').exists()).toBe(false)
    expect(wrapper.find('[aria-current="location"]').exists()).toBe(false)
  })
})

describe('the sample arrows', () => {
  it("step in the sample table's order, and the spectrum follows", async () => {
    // Alpha is the table's last row: Gamma comes before it, nothing after.
    await mountMenu()

    expect(tip('samples', 'left')).toBe('Previous sample: Gamma')
    expect(tip('samples', 'right')).toBe('This is the last sample in the sample list')
    expect(arrow('samples', 'right').element.disabled).toBe(true)

    await arrow('samples', 'left').trigger('click')
    await flushPromises()
    await new Promise((resolve) => setTimeout(resolve, 0))

    expect(mocks.app.data.sample.focus).toHaveBeenCalledWith({ sample_item_id: 's3' })
    expect(said()[3]).toBe('Gamma')
    expect(scrollInView).toHaveBeenCalledWith(0)
    expect(arrow('samples', 'left').element.disabled).toBe(true)
    expect(tip('samples', 'left')).toBe('This is the first sample in the sample list')
    expect(tip('samples', 'right')).toBe('Next sample: Alpha')
  })

  it("step through the store's list while the table is not on screen", async () => {
    await mountMenu({ samples: [SAMPLES[1]], table: false })

    expect(tip('samples', 'left')).toBe('Previous sample: Alpha')
    expect(tip('samples', 'right')).toBe('Next sample: Gamma')

    await arrow('samples', 'right').trigger('click')
    expect(mocks.app.data.sample.focus).toHaveBeenCalledWith({ sample_item_id: 's3' })
  })

  // The table's search hides Beta, the open sample: the next arrow steps into
  // the rows the table shows, and the previous one says why it is off rather
  // than calling Beta the first sample.
  it('step into the shown rows from a sample the search hides', async () => {
    await mountMenu({ samples: [SAMPLES[1]] })

    expect(arrow('samples', 'left').element.disabled).toBe(true)
    expect(tip('samples', 'left')).toBe(
      'The open sample is not among the samples the sample list shows'
    )
    expect(tip('samples', 'right')).toBe('Next sample: Gamma')

    await arrow('samples', 'right').trigger('click')
    expect(mocks.app.data.sample.focus).toHaveBeenCalledWith({ sample_item_id: 's3' })
  })

  // A search that matches nothing leaves the table bound with no rows: the
  // arrows do not fall back to the store's list and step to hidden samples.
  it('are both off when the search matches no sample', async () => {
    await mountMenu({ samples: [SAMPLES[1]], shown: [] })

    for (const side of ['left', 'right']) {
      expect(arrow('samples', side).element.disabled).toBe(true)
      expect(tip('samples', side)).toBe(
        'The open sample is not among the samples the sample list shows'
      )
    }
  })

  it("leave the batch's own arrows where they were", async () => {
    await mountMenu()

    // The batch is its dataset's only one.
    expect(arrow('batch', 'left').element.disabled).toBe(true)
    expect(tip('batch', 'left')).toBe("This is the first batch in the sidebar's order")
    expect(wrapper.findAll('[aria-label="Previous batch"]')).toHaveLength(1)
    expect(wrapper.findAll('[aria-label="Previous sample"]')).toHaveLength(1)
  })
})

describe('a click on a crumb', () => {
  it.each([
    ['ions', []],
    ['collection', ['ions']],
    ['samples', ['ions', 'collection']],
    ['batch', ['ions', 'collection', 'samples']],
    ['dataset', ['ions', 'collection', 'samples', 'batch']],
    ['workspace', ['ions', 'collection', 'samples', 'batch', 'dataset']]
  ])('on %s closes what is open below it, deepest first', async (level, expected) => {
    await mountMenu()

    await crumb(level).trigger('click')

    expect(closed).toEqual(expected)
    expect(mocks.app.ui.destination.home).not.toHaveBeenCalled()
  })

  // Behind a destination the batch's crumb goes back to the batch as it was
  // left: once the destination is gone the chain is whole again, and the
  // sample, collection and ion it had stay open.
  it('on the batch behind a destination goes back to it, closing nothing', async () => {
    await mountMenu({ destination: 'raw-files' })

    await crumb('batch').trigger('click')

    expect(mocks.app.ui.destination.home).toHaveBeenCalledOnce()
    expect(closed).toEqual([])
    expect(said()).toEqual([
      'Workspace 1',
      'Dataset 1',
      'Batch 1',
      'Alpha',
      'Calibrants',
      'HNO3NO3-'
    ])
  })

  it('on the dataset behind a destination leaves for the dataset', async () => {
    await mountMenu({ destination: 'raw-files' })

    await crumb('dataset').trigger('click')

    expect(mocks.app.ui.destination.home).toHaveBeenCalledOnce()
    expect(closed.at(-1)).toBe('batch')
  })

  it("on the sample closes the ledger's row in the Assignments view", async () => {
    await mountMenu({ mode: 'assignments', peak: PEAK })

    await crumb('samples').trigger('click')

    expect(closed).toEqual(['peak'])
  })
})

describe('a right-click on a crumb', () => {
  const rightClick = async (level) => {
    const event = new MouseEvent('contextmenu', { bubbles: true, cancelable: true })
    crumb(level).element.dispatchEvent(event)
    await nextTick()
    return event
  }

  it.each([
    ['samples', 'sample', SAMPLES[0]],
    ['collection', 'collection', COLLECTION],
    ['ions', 'ion', ION],
    ['dataset', 'dataset', DATASET]
  ])("on %s opens that level's menu for its record", async (level, menu, record) => {
    await mountMenu()

    const event = await rightClick(level)

    expect(event.defaultPrevented).toBe(true)
    expect(mocks.menus[menu].onClick).toHaveBeenCalledWith({ data: record, originalEvent: event })
  })

  it('on several samples opens the menu of the selection', async () => {
    await mountMenu({ samples: SAMPLES, collection: null })

    const event = await rightClick('samples')

    // A row of the selection keeps the others selected (sampleContextMenu.js).
    expect(mocks.menus.sample.onClick).toHaveBeenCalledWith({
      data: SAMPLES[0],
      originalEvent: event
    })
  })

  it("on the workspace opens the workspace's menu", async () => {
    workspaceMenu.mockClear()
    await mountMenu()

    const event = await rightClick('workspace')

    expect(workspaceMenu).toHaveBeenCalledWith(event)
  })

  it("on the batch opens the batch's menu", async () => {
    await mountMenu()

    const event = await rightClick('batch')

    expect(mocks.menus.batch.onClick).toHaveBeenCalledWith(event)
  })

  it("on the ledger's row opens no menu and leaves the browser's alone", async () => {
    await mountMenu({ mode: 'assignments', peak: PEAK })

    const event = await rightClick('peak')

    expect(event.defaultPrevented).toBe(true)
    for (const menu of Object.values(mocks.menus)) expect(menu.onClick).not.toHaveBeenCalled()
  })
})
