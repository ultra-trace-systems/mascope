import { describe, it, expect, vi, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'

import PrimeVue from 'primevue/config'

// The "Add compounds" panel renders the collection picker, the compounds table
// and the manual-input form as three sibling v-if branches in one fragment, and
// Vue numbers the branch keys it injects itself (0, 1, 2...). The table carries
// its own remount key, so that key has to stay clear of those numbers -
// otherwise flipping the source toggle warns "Duplicate keys found during
// update: 0" (#1061).
//
// Panel is deliberately NOT stubbed: it wraps its content in a <Transition>,
// and it is that Transition which drops the v-if comment placeholders and so
// forces the keyed diff that runs Vue's duplicate-key check. A passthrough
// stub keeps the placeholders, patches the fragment as a block and never
// reaches the check - which is also why the warning's component trace on the
// issue starts at <BaseTransition>.

vi.mock('@/api', () => ({ api: { http: { get: vi.fn().mockResolvedValue([]) } } }))

// The confirmation a create asks for, and the collection calls a save makes.
const { confirmRequire, collectionApi } = vi.hoisted(() => ({
  confirmRequire: vi.fn(),
  collectionApi: { create: vi.fn(), update: vi.fn() }
}))
vi.mock('primevue/useconfirm', () => ({ useConfirm: () => ({ require: confirmRequire }) }))

// The paste context drags in the whole base barrel. Its stub keeps wrapping
// the panel's changes table; a test pastes by emitting its `validated` event
// with what the real parser makes of the clipboard.
vi.mock('@/lib/base', () => ({
  BaseClipboardContext: { name: 'BaseClipboardContext', template: '<div><slot /></div>' }
}))

const noPt = () => ({})
// The stored compounds the "All compounds" source lists; empty unless a test
// fills it.
const { compoundList } = vi.hoisted(() => ({ compoundList: [] }))
// The collection an update opens on; none unless a test sets one.
const { opened } = vi.hoisted(() => ({ opened: { collection: null } }))
// The collections the Add compounds picker lists and reads, by id; none
// unless a test adds them. A test that needs to hold a read sets `pending`.
const { sources } = vi.hoisted(() => ({ sources: { byId: {}, pending: {} } }))
// The account and the workspaces it sees; a scope test replaces them and the
// afterEach puts these back.
const { account, DEFAULT_ACCOUNT } = vi.hoisted(() => {
  const DEFAULT_ACCOUNT = () => ({
    user: { role_id: 100 },
    focusedId: 'w1',
    workspaces: [{ workspace_id: 'w1', workspace_name: 'Scratch', is_system: false }]
  })
  return { account: DEFAULT_ACCOUNT(), DEFAULT_ACCOUNT }
})
// One spy across the store's calls: useApp() builds a fresh object each time.
const density = vi.hoisted(() => ({ rowHeight: vi.fn((px) => px) }))
vi.mock('@/stores', () => ({
  useApp: () => ({
    auth: {
      get user() {
        return account.user
      }
    },
    ui: {
      density,
      help: {
        left: noPt,
        right: noPt,
        bottom: noPt,
        docUrl: (path) => `/docs/${path}`,
        set: vi.fn()
      }
    },
    data: {
      batch: { focused: null, focusedId: null },
      dataset: { focused: null, focusedId: null, list: [] },
      workspace: {
        get focusedId() {
          return account.focusedId
        },
        get list() {
          return account.workspaces
        }
      },
      target: {
        collection: {
          get detailed() {
            return opened.collection
          },
          get list() {
            return Object.values(sources.byId)
          },
          read: vi.fn((id) => sources.pending[id] ?? Promise.resolve(sources.byId[id] ?? null)),
          create: collectionApi.create,
          update: collectionApi.update,
          delete: vi.fn()
        },
        compound: { list: compoundList }
      }
    }
  })
}))

import DialogTargetCollectionOp from '@/lib/dialogs/DialogTargetCollectionOp.vue'
import { parseCompoundPaste } from '@/lib/chem'

// The defect is in the dialog's own slot content, so every other PrimeVue piece
// is reduced to a passthrough that still renders its default slot.
const PRIMEVUE = [
  'ConfirmDialog',
  'Dialog',
  'FloatLabel',
  'SelectButton',
  'Tabs',
  'TabList',
  'Tab',
  'TabPanels',
  'TabPanel',
  'RadioButton',
  'InputText',
  'Button',
  'Checkbox',
  'DataTable',
  'Column',
  'Message',
  'Listbox',
  'Select',
  'IconField',
  'InputIcon'
]
const stubs = Object.fromEntries(
  PRIMEVUE.map((name) => [
    name,
    {
      name,
      props: ['modelValue', 'selection', 'value', 'options', 'visible', 'dataKey'],
      emits: ['update:modelValue', 'update:selection', 'update:visible'],
      // The footer slot too: BaseFormDialog's Cancel and primary live there.
      template: '<div><slot /><slot name="footer" /></div>'
    }
  ])
)

// Passthrough stubs render every tab (the real Tabs is lazy), so the batches
// table is on screen too - pick the compounds one by its dataKey.
const compoundTables = (wrapper) =>
  wrapper
    .findAllComponents({ name: 'DataTable' })
    .filter((table) => table.props('dataKey') === 'target_compound_id')

describe('DialogTargetCollectionOp add-compounds panel', () => {
  it('does not log duplicate keys when the compound source toggles', async () => {
    const warnings = []
    const wrapper = mount(DialogTargetCollectionOp, {
      props: { action: null },
      global: {
        plugins: [PrimeVue],
        stubs,
        directives: { tooltip: {} },
        config: { warnHandler: (msg) => warnings.push(msg) }
      }
    })
    // visible (and init()) are driven by the action watcher, so set it after mount.
    await wrapper.setProps({ action: 'create' })
    await flushPromises()

    const toggle = wrapper
      .findAllComponents({ name: 'SelectButton' })
      .find((c) => (c.props('options') ?? []).some((o) => o.value === 'input'))
    expect(toggle, 'no compound-source toggle on screen').toBeTruthy()

    // The counts keep the test from passing vacuously: the compounds table has
    // to actually come and go, which is what re-diffs the panel's fragment.
    expect(compoundTables(wrapper)).toHaveLength(1)
    toggle.vm.$emit('update:modelValue', 'input')
    await nextTick()
    expect(compoundTables(wrapper)).toHaveLength(0)
    toggle.vm.$emit('update:modelValue', 'collection')
    await nextTick()
    expect(compoundTables(wrapper)).toHaveLength(1)

    // Filtered rather than asserting no warnings at all - the stubs declare a
    // trimmed prop surface and may warn about unrelated things.
    expect(warnings.filter((message) => /Duplicate keys/.test(message))).toEqual([])
  })
})

const ETHANOL = {
  target_compound_id: 'tc-ethanol',
  target_compound_formula: 'C2H6O',
  target_compound_name: 'Ethanol',
  inchikey: 'LFQSCWFLJHTTHZ-UHFFFAOYSA-N'
}
const DIMETHYL_ETHER_KEY = 'LCGLNKUTAGEVQW-UHFFFAOYSA-N'
// A stored compound of ethanol's formula with no structure: most stored
// compounds have none.
const KEYLESS_C2H6O = {
  target_compound_id: 'tc-keyless',
  target_compound_formula: 'C2H6O',
  target_compound_name: 'Unknown alcohol'
}

// The select-all checkbox over the Add compounds table (#2605). Two stored
// isomers share a formula, so it has to tell them apart by their ids. The
// passthrough Column renders no header slot, so the tests read and set the
// checkbox's model as its v-model does.
describe('DialogTargetCollectionOp select-all of the loaded compounds', () => {
  const DIMETHYL_ETHER = {
    target_compound_id: 'tc-dimethyl-ether',
    target_compound_formula: 'C2H6O',
    target_compound_name: 'Dimethyl ether',
    cas_number: '115-10-6',
    inchikey: DIMETHYL_ETHER_KEY
  }
  // A compound typed in and not stored yet: it has no id.
  const PENDING = { target_compound_formula: 'C2H6O', target_compound_name: 'Typed in' }

  afterEach(() => {
    compoundList.splice(0)
  })

  async function open(extraStubs = {}) {
    compoundList.push({ ...ETHANOL }, { ...DIMETHYL_ETHER })
    const wrapper = mount(DialogTargetCollectionOp, {
      props: { action: null },
      global: {
        plugins: [PrimeVue],
        stubs: { ...stubs, ...extraStubs },
        directives: { tooltip: {} }
      }
    })
    await wrapper.setProps({ action: 'create' })
    await flushPromises()
    return wrapper
  }
  const table = (wrapper) => compoundTables(wrapper)[0]
  const tick = async (wrapper, ...rows) => {
    table(wrapper).vm.$emit('update:selection', rows)
    await nextTick()
  }
  const state = (wrapper) => wrapper.vm.$.setupState
  const selectedIds = (wrapper) =>
    table(wrapper)
      .props('selection')
      .map((c) => c.target_compound_id ?? c.target_compound_name)

  it('reads as unchecked with one of two stored isomers ticked', async () => {
    const wrapper = await open()
    await tick(wrapper, compoundList[0])
    expect(state(wrapper).allCompoundsSelected).toBe(false)

    await tick(wrapper, compoundList[0], compoundList[1])
    expect(state(wrapper).allCompoundsSelected).toBe(true)
  })

  it('selects the other isomer too when one is already ticked', async () => {
    const wrapper = await open()
    await tick(wrapper, compoundList[0])
    state(wrapper).allCompoundsSelected = true
    await nextTick()
    expect(selectedIds(wrapper)).toEqual(['tc-ethanol', 'tc-dimethyl-ether'])
  })

  it('deselects the loaded compounds and keeps a pending create of their formula', async () => {
    const wrapper = await open()
    await tick(wrapper, { ...PENDING }, compoundList[0], compoundList[1])
    state(wrapper).allCompoundsSelected = false
    await nextTick()
    expect(selectedIds(wrapper)).toEqual(['Typed in'])
  })

  // A search narrows the table, and the checkbox covers the rows it shows (#4232).
  describe('with a search active', () => {
    const search = async (wrapper, text) => {
      wrapper
        .findAllComponents({ name: 'InputText' })
        .find((input) => input.attributes('placeholder') === 'Search compounds')
        .vm.$emit('update:modelValue', text)
      await nextTick()
    }
    const shownIds = (wrapper) =>
      table(wrapper)
        .props('value')
        .map((c) => c.target_compound_id)

    it.each([
      ['name', 'Ethanol', ['tc-ethanol']],
      ['formula', 'C2H6O', ['tc-ethanol', 'tc-dimethyl-ether']],
      ['CAS number', '115-10-6', ['tc-dimethyl-ether']],
      ['InChIKey', DIMETHYL_ETHER_KEY, ['tc-dimethyl-ether']]
    ])('shows the compounds whose %s matches', async (_field, text, ids) => {
      const wrapper = await open()
      await search(wrapper, text)
      expect(shownIds(wrapper)).toEqual(ids)
    })

    it('selects only the compounds the search shows', async () => {
      const wrapper = await open()
      await search(wrapper, 'dimethyl')
      expect(shownIds(wrapper)).toEqual(['tc-dimethyl-ether'])

      state(wrapper).allCompoundsSelected = true
      await nextTick()
      expect(selectedIds(wrapper)).toEqual(['tc-dimethyl-ether'])
    })

    it('deselects only the compounds the search shows', async () => {
      const wrapper = await open()
      await tick(wrapper, compoundList[0], compoundList[1])
      await search(wrapper, 'dimethyl')
      state(wrapper).allCompoundsSelected = false
      await nextTick()
      expect(selectedIds(wrapper)).toEqual(['tc-ethanol'])
    })

    it('reads as checked when every compound shown is selected', async () => {
      const wrapper = await open()
      await tick(wrapper, compoundList[1])
      expect(state(wrapper).allCompoundsSelected).toBe(false)

      await search(wrapper, 'dimethyl')
      expect(state(wrapper).allCompoundsSelected).toBe(true)
    })

    it('is unchecked and disabled when the search matches nothing', async () => {
      // This Column renders its header, where the checkbox is.
      const Column = { name: 'Column', template: '<div><slot name="header" /></div>' }
      const wrapper = await open({ Column })
      const checkbox = () => table(wrapper).findComponent({ name: 'Checkbox' })
      expect(checkbox().attributes('disabled')).toBe('false')

      await search(wrapper, 'no such compound')
      expect(shownIds(wrapper)).toEqual([])
      expect(checkbox().props('modelValue')).toBe(false)
      expect(checkbox().attributes('disabled')).toBe('true')
    })
  })
})

const METHANE = {
  cas: '74-82-8',
  inchikey: 'VNWKTOKETHGBQD-UHFFFAOYSA-N',
  inchi: 'InChI=1S/CH4/h1H4',
  smiles: 'C'
}

// The changes table: the one whose dataKey is a function of the row.
const changesTable = (wrapper) =>
  wrapper
    .findAllComponents({ name: 'DataTable' })
    .find((table) => typeof table.props('dataKey') === 'function')

// The footer's primary: Create on a new collection, Save on an edit.
const saveButton = (wrapper) =>
  wrapper
    .findAllComponents({ name: 'Button' })
    .find((button) => ['Create', 'Save'].includes(button.attributes('label')))

// Saves a new collection and returns what it sends to the API.
async function saveCreated(wrapper) {
  saveButton(wrapper).vm.$emit('click')
  await nextTick()
  const [[{ accept }]] = confirmRequire.mock.calls
  accept()
  const [[sent]] = collectionApi.create.mock.calls
  return sent
}

describe('DialogTargetCollectionOp manual compound input', () => {
  afterEach(() => {
    compoundList.splice(0)
    confirmRequire.mockReset()
    collectionApi.create.mockReset()
  })

  const field = (wrapper, id) =>
    wrapper.findAllComponents({ name: 'InputText' }).find((input) => input.attributes('id') === id)

  async function openOnInput(action = 'create') {
    const wrapper = mount(DialogTargetCollectionOp, {
      props: { action: null },
      global: { plugins: [PrimeVue], stubs, directives: { tooltip: {} } }
    })
    await wrapper.setProps({ action })
    await flushPromises()
    wrapper
      .findAllComponents({ name: 'SelectButton' })
      .find((c) => (c.props('options') ?? []).some((o) => o.value === 'input'))
      .vm.$emit('update:modelValue', 'input')
    await nextTick()
    return wrapper
  }

  const type = async (wrapper, id, value) => {
    field(wrapper, id).vm.$emit('update:modelValue', value)
    await nextTick()
  }

  const typeStructure = async (wrapper, structure) => {
    for (const [name, value] of Object.entries(structure)) {
      await type(wrapper, `create-compound-${name}`, value)
    }
  }

  const addButton = (wrapper) =>
    wrapper
      .findAllComponents({ name: 'Button' })
      .find((button) => /compound$/.test(button.attributes('label') ?? ''))

  const structureGroup = (wrapper) =>
    wrapper
      .findAllComponents({ name: 'Panel' })
      .find((panel) => panel.props('header') === 'Structure')

  it('has a collapsed Structure group with CAS, InChIKey, InChI and SMILES', async () => {
    const wrapper = await openOnInput()

    expect(structureGroup(wrapper).props('collapsed')).toBe(true)
    for (const id of [
      'add-compound-formula',
      'add-compound-name',
      'create-compound-cas',
      'create-compound-inchikey',
      'create-compound-inchi',
      'create-compound-smiles'
    ]) {
      expect(field(wrapper, id), id).toBeDefined()
    }
  })

  it('creates the compound from its formula and name', async () => {
    const wrapper = await openOnInput()
    await type(wrapper, 'add-compound-formula', 'CH4')
    await type(wrapper, 'add-compound-name', 'Methane')

    addButton(wrapper).vm.$emit('click')
    await nextTick()

    expect(changesTable(wrapper).props('value')).toEqual([
      expect.objectContaining({
        target_compound_formula: 'CH4',
        target_compound_name: 'Methane',
        status: '1 create'
      })
    ])
  })

  it('finds a stored compound by the CAS number entered', async () => {
    compoundList.push({
      target_compound_id: 'tc1',
      target_compound_formula: 'CH4',
      target_compound_name: 'Methane',
      cas_number: METHANE.cas
    })
    const wrapper = await openOnInput()
    await type(wrapper, 'add-compound-formula', 'CH3D')
    expect(addButton(wrapper).attributes('label')).toBe('Create compound')

    await typeStructure(wrapper, { cas: METHANE.cas })
    expect(addButton(wrapper).attributes('label')).toBe('Add compound')
    expect(addButton(wrapper).attributes('severity')).toBe('info')
  })

  it('will not add a CAS number already in the selection twice', async () => {
    const wrapper = await openOnInput()
    await type(wrapper, 'add-compound-formula', 'CH4')
    await typeStructure(wrapper, { cas: METHANE.cas })
    addButton(wrapper).vm.$emit('click')
    await nextTick()

    await type(wrapper, 'add-compound-formula', 'CH3D')
    await typeStructure(wrapper, { cas: METHANE.cas })
    expect(addButton(wrapper).attributes('disabled')).toBe('true')
  })

  it('sends the structure entered with the created compound', async () => {
    const wrapper = await openOnInput()
    await type(wrapper, 'add-compound-formula', 'CH4')
    await type(wrapper, 'add-compound-name', 'Methane')
    await typeStructure(wrapper, METHANE)
    addButton(wrapper).vm.$emit('click')
    await nextTick()
    await type(wrapper, 'add-compound-formula', 'C2H6')
    await typeStructure(wrapper, { inchikey: 'OTMSDBZUPAUEDD-UHFFFAOYSA-N', smiles: '  ' })
    addButton(wrapper).vm.$emit('click')
    await nextTick()

    const { target_compounds_create } = await saveCreated(wrapper)
    expect(target_compounds_create).toEqual([
      {
        target_compound_formula: 'CH4',
        target_compound_name: 'Methane',
        cas_number: METHANE.cas,
        inchikey: METHANE.inchikey,
        inchi: METHANE.inchi,
        smiles: METHANE.smiles
      },
      {
        target_compound_formula: 'C2H6',
        target_compound_name: '',
        cas_number: '',
        inchikey: 'OTMSDBZUPAUEDD-UHFFFAOYSA-N',
        inchi: null,
        // a blank input is no SMILES: the API refuses an empty one
        smiles: null
      }
    ])
  })

  it('empties the form and collapses its Structure group after adding', async () => {
    const wrapper = await openOnInput()
    structureGroup(wrapper).vm.$emit('update:collapsed', false)
    await type(wrapper, 'add-compound-formula', 'CH4')
    await typeStructure(wrapper, METHANE)

    addButton(wrapper).vm.$emit('click')
    await nextTick()

    expect(structureGroup(wrapper).props('collapsed')).toBe(true)
    for (const name of Object.keys(METHANE)) {
      expect(field(wrapper, `create-compound-${name}`).props('modelValue'), name).toBe('')
    }
  })

  it('offers to create the isomer of a stored compound, and to add the same structure', async () => {
    compoundList.push({ ...ETHANOL })
    const wrapper = await openOnInput()
    await type(wrapper, 'add-compound-formula', 'C2H6O')
    await typeStructure(wrapper, { inchikey: DIMETHYL_ETHER_KEY })
    expect(addButton(wrapper).attributes('label')).toBe('Create compound')

    await typeStructure(wrapper, { inchikey: ETHANOL.inchikey })
    expect(addButton(wrapper).attributes('label')).toBe('Add compound')
    expect(addButton(wrapper).attributes('severity')).toBe('info')
  })

  it('adds the stored compound of the InChIKey, not a keyless one listed before it', async () => {
    compoundList.push({ ...KEYLESS_C2H6O }, { ...ETHANOL })
    const wrapper = await openOnInput()
    await type(wrapper, 'add-compound-formula', 'C2H6O')
    await typeStructure(wrapper, { inchikey: ETHANOL.inchikey })
    expect(addButton(wrapper).attributes('label')).toBe('Add compound')
    addButton(wrapper).vm.$emit('click')
    await nextTick()

    const { target_compound_ids, target_compounds_create } = await saveCreated(wrapper)
    expect(target_compound_ids).toEqual([ETHANOL.target_compound_id])
    expect(target_compounds_create).toEqual([])
  })

  it('adds the stored compound of the InChIKey when a keyless one is already selected', async () => {
    compoundList.push({ ...KEYLESS_C2H6O }, { ...ETHANOL })
    const wrapper = await openOnInput()
    await type(wrapper, 'add-compound-formula', 'C2H6O')
    addButton(wrapper).vm.$emit('click')
    await nextTick()

    await type(wrapper, 'add-compound-formula', 'C2H6O')
    await typeStructure(wrapper, { inchikey: ETHANOL.inchikey })
    expect(addButton(wrapper).attributes('disabled')).toBe('false')
    addButton(wrapper).vm.$emit('click')
    await nextTick()

    const { target_compound_ids, target_compounds_create } = await saveCreated(wrapper)
    expect(target_compound_ids).toEqual([
      KEYLESS_C2H6O.target_compound_id,
      ETHANOL.target_compound_id
    ])
    expect(target_compounds_create).toEqual([])
  })

  it('will not add a selected compound missing from the stored list twice', async () => {
    // the collection's compound is not among the stored ones listed
    opened.collection = {
      target_collection_id: 'c1',
      target_collection_name: 'Solvents',
      target_collection_type: 'TARGETS',
      workspace_id: 'w1',
      target_compounds: [{ ...KEYLESS_C2H6O }]
    }
    try {
      const wrapper = await openOnInput('update')
      await type(wrapper, 'add-compound-formula', 'C2H6O')
      expect(addButton(wrapper).attributes('disabled')).toBe('true')
    } finally {
      opened.collection = null
    }
  })

  it('will not add another stored compound of a formula already in the selection', async () => {
    compoundList.push({ ...ETHANOL }, { ...KEYLESS_C2H6O })
    opened.collection = {
      target_collection_id: 'c1',
      target_collection_name: 'Solvents',
      target_collection_type: 'TARGETS',
      workspace_id: 'w1',
      target_compounds: [{ ...KEYLESS_C2H6O }]
    }
    try {
      const wrapper = await openOnInput('update')
      // a formula alone matches as before structures: the selection has it
      await type(wrapper, 'add-compound-formula', 'C2H6O')
      expect(addButton(wrapper).attributes('disabled')).toBe('true')
    } finally {
      opened.collection = null
    }
  })

  it('will add an isomer of a compound already in the selection', async () => {
    const wrapper = await openOnInput()
    await type(wrapper, 'add-compound-formula', 'C2H6O')
    await typeStructure(wrapper, { inchikey: ETHANOL.inchikey })
    addButton(wrapper).vm.$emit('click')
    await nextTick()

    await type(wrapper, 'add-compound-formula', 'C2H6O')
    await typeStructure(wrapper, { inchikey: ETHANOL.inchikey })
    expect(addButton(wrapper).attributes('disabled')).toBe('true')
    await typeStructure(wrapper, { inchikey: DIMETHYL_ETHER_KEY })
    expect(addButton(wrapper).attributes('disabled')).toBe('false')
  })

  it.each([
    ['InChIKey', { inchikey: 'VNWKTOKETHGBQD' }, /InChIKey reads like/],
    ['InChI', { inchi: '1S/CH4/h1H4' }, /InChI starts with InChI=/]
  ])('will not add a malformed %s, by the button or by Enter', async (_, structure, tooltip) => {
    const wrapper = await openOnInput()
    await type(wrapper, 'add-compound-formula', 'CH4')
    await typeStructure(wrapper, structure)

    expect(addButton(wrapper).attributes('disabled')).toBe('true')
    expect(
      field(wrapper, `create-compound-${Object.keys(structure)[0]}`).attributes('invalid')
    ).toBe('true')
    window.dispatchEvent(new KeyboardEvent('keydown', { code: 'Enter' }))
    await nextTick()
    expect(changesTable(wrapper)).toBeUndefined()

    // the tooltip says why; the directive stub keeps its binding off the DOM,
    // so read the reason the button is given
    expect(wrapper.vm.$.setupState.addCompoundButtonConfig.tooltip).toMatch(tooltip)
  })

  it('will not add a compound with the CAS number of a stored one of another InChIKey', async () => {
    compoundList.push({ ...ETHANOL, cas_number: '64-17-5' })
    const wrapper = await openOnInput()
    await type(wrapper, 'add-compound-formula', 'C2H6O')
    await type(wrapper, 'add-compound-name', 'Methoxymethane')
    await typeStructure(wrapper, { cas: '64-17-5', inchikey: DIMETHYL_ETHER_KEY })

    expect(addButton(wrapper).attributes('disabled')).toBe('true')
    const { tooltip } = wrapper.vm.$.setupState.addCompoundButtonConfig
    expect(tooltip).toMatch(/'Methoxymethane' has the CAS number 64-17-5 of 'Ethanol'/)
    window.dispatchEvent(new KeyboardEvent('keydown', { code: 'Enter' }))
    await nextTick()
    expect(changesTable(wrapper)).toBeUndefined()

    // the stored compound's own InChIKey is no contradiction
    await typeStructure(wrapper, { inchikey: ETHANOL.inchikey })
    expect(addButton(wrapper).attributes('disabled')).toBe('false')
  })
})

// The changes table's rows, rendered: the table stub hands each row to the
// body slot of every column, so the status column's markup is on screen.
const RowTable = {
  name: 'DataTable',
  props: ['value', 'dataKey', 'selection'],
  provide() {
    return { table: this }
  },
  template: '<div><slot /></div>'
}
const RowColumn = {
  name: 'Column',
  props: ['field', 'header'],
  inject: ['table'],
  template:
    '<div><div v-for="(row, i) in table.value ?? []" :key="i" class="cell"><slot name="body" :data="row" /></div></div>'
}

describe('DialogTargetCollectionOp spreadsheet paste', () => {
  afterEach(() => {
    compoundList.splice(0)
    confirmRequire.mockReset()
    collectionApi.create.mockReset()
  })

  async function open(action = 'create') {
    const wrapper = mount(DialogTargetCollectionOp, {
      props: { action: null },
      global: {
        plugins: [PrimeVue],
        stubs: { ...stubs, DataTable: RowTable, Column: RowColumn },
        directives: { tooltip: {} }
      }
    })
    await wrapper.setProps({ action })
    await flushPromises()
    return wrapper
  }

  const paste = async (wrapper, text) => {
    wrapper
      .findComponent({ name: 'BaseClipboardContext' })
      .vm.$emit('validated', { data: parseCompoundPaste(text) })
    await nextTick()
  }

  const methaneRow = `Methane\tCH4\t${METHANE.cas}\t${METHANE.inchikey}\t${METHANE.inchi}\t${METHANE.smiles}`

  it('sends the pasted structure with each created compound, a blank cell as none', async () => {
    const wrapper = await open()
    await paste(wrapper, `${methaneRow}\nWater\tH2O\t\t\t\tO`)

    const { target_compounds_create } = await saveCreated(wrapper)
    expect(target_compounds_create).toEqual([
      {
        target_compound_name: 'Methane',
        target_compound_formula: 'CH4',
        cas_number: METHANE.cas,
        inchikey: METHANE.inchikey,
        inchi: METHANE.inchi,
        smiles: METHANE.smiles
      },
      {
        target_compound_name: 'Water',
        target_compound_formula: 'H2O',
        cas_number: '',
        inchikey: null,
        inchi: null,
        smiles: 'O'
      }
    ])
  })

  it('does not apply a pasted structure to a stored compound, and says so on its row', async () => {
    compoundList.push(
      {
        target_compound_id: 'tc1',
        target_compound_formula: 'CH4',
        target_compound_name: 'Methane'
      },
      { target_compound_id: 'tc2', target_compound_formula: 'H2O', target_compound_name: 'Water' }
    )
    const wrapper = await open()
    await paste(wrapper, `${methaneRow}\nWater\tH2O\t\t\t\t\nEthane\tC2H6\t\t\t\tCC`)

    const rows = Object.fromEntries(
      changesTable(wrapper)
        .props('value')
        .map((row) => [row.target_compound_formula, row])
    )
    expect(rows.CH4).toMatchObject({ status: '2 add', structureNotApplied: true })
    // a reused row without a structure, and a created one, have nothing to say
    expect(rows.H2O).toMatchObject({
      status: '2 add',
      structureNotApplied: false,
      structureMatched: false
    })
    expect(rows.C2H6).toMatchObject({ status: '1 create', structureNotApplied: false })
    expect(wrapper.findAll('.structure-not-applied')).toHaveLength(1)
    expect(wrapper.findAll('.structure-matched')).toHaveLength(0)

    // nothing of the structure is sent for the stored compound
    const sent = await saveCreated(wrapper)
    expect(sent.target_compound_ids).toEqual(['tc1', 'tc2'])
    expect(sent.target_compounds_create.map((c) => c.target_compound_formula)).toEqual(['C2H6'])
  })

  it('says so on a kept row too', async () => {
    const methane = {
      target_compound_id: 'tc1',
      target_compound_formula: 'CH4',
      target_compound_name: 'Methane'
    }
    compoundList.push(methane)
    opened.collection = {
      target_collection_id: 'c1',
      target_collection_name: 'Gases',
      target_collection_type: 'TARGETS',
      workspace_id: 'w1',
      target_compounds: [methane]
    }
    try {
      const wrapper = await open('update')
      await paste(wrapper, methaneRow)

      expect(changesTable(wrapper).props('value')).toEqual([
        expect.objectContaining({ status: '3 keep', structureNotApplied: true })
      ])
      expect(wrapper.findAll('.structure-not-applied')).toHaveLength(1)
    } finally {
      opened.collection = null
    }
  })

  it('forgets which rows had a structure not applied when the dialog opens again', async () => {
    compoundList.push({
      target_compound_id: 'tc1',
      target_compound_formula: 'CH4',
      target_compound_name: 'Methane'
    })
    const wrapper = await open()
    await paste(wrapper, methaneRow)
    expect(wrapper.findAll('.structure-not-applied')).toHaveLength(1)

    await wrapper.setProps({ action: null })
    await wrapper.setProps({ action: 'create' })
    await flushPromises()
    await paste(wrapper, 'Methane\tCH4')

    expect(changesTable(wrapper).props('value')).toEqual([
      expect.objectContaining({ target_compound_id: 'tc1', structureNotApplied: false })
    ])
  })

  // Rows by name: isomers share a formula.
  const rowsByName = (wrapper) =>
    Object.fromEntries(
      changesTable(wrapper)
        .props('value')
        .map((row) => [row.target_compound_name, row])
    )

  it('creates both isomers of one paste, each said to be an isomer', async () => {
    const wrapper = await open()
    await paste(
      wrapper,
      `Ethanol\tC2H6O\t\t${ETHANOL.inchikey}\nDimethyl ether\tC2H6O\t\t${DIMETHYL_ETHER_KEY}`
    )

    const rows = rowsByName(wrapper)
    expect(rows.Ethanol).toMatchObject({ status: '1 create', isomerOf: 'Dimethyl ether' })
    expect(rows['Dimethyl ether']).toMatchObject({ status: '1 create', isomerOf: 'Ethanol' })
    expect(wrapper.findAll('.structure-isomer')).toHaveLength(2)

    const { target_compounds_create } = await saveCreated(wrapper)
    expect(target_compounds_create.map((c) => c.inchikey)).toEqual([
      ETHANOL.inchikey,
      DIMETHYL_ETHER_KEY
    ])
  })

  it('keys two unnamed isomers apart in the changes table', async () => {
    const wrapper = await open()
    await paste(wrapper, `\tC2H6O\t\t${ETHANOL.inchikey}\n\tC2H6O\t\t${DIMETHYL_ETHER_KEY}`)

    const table = changesTable(wrapper)
    const keys = table.props('value').map(table.props('dataKey'))
    expect(new Set(keys).size).toBe(2)
  })

  it('removes one created isomer and keeps the other', async () => {
    const wrapper = await open()
    await paste(
      wrapper,
      `Ethanol\tC2H6O\t\t${ETHANOL.inchikey}\nDimethyl ether\tC2H6O\t\t${DIMETHYL_ETHER_KEY}`
    )
    wrapper.vm.$.setupState.remove(rowsByName(wrapper)['Dimethyl ether'])
    await nextTick()

    expect(changesTable(wrapper).props('value')).toEqual([
      expect.objectContaining({ target_compound_name: 'Ethanol', isomerOf: null })
    ])
  })

  it('creates the isomer of a stored compound instead of reusing it', async () => {
    compoundList.push({ ...ETHANOL })
    const wrapper = await open()
    await paste(wrapper, `Dimethyl ether\tC2H6O\t\t${DIMETHYL_ETHER_KEY}`)

    expect(changesTable(wrapper).props('value')).toEqual([
      expect.objectContaining({
        target_compound_name: 'Dimethyl ether',
        status: '1 create',
        isomerOf: 'Ethanol',
        structureNotApplied: false
      })
    ])
    expect(wrapper.findAll('.structure-isomer')).toHaveLength(1)
    expect(wrapper.findAll('.structure-not-applied')).toHaveLength(0)

    const sent = await saveCreated(wrapper)
    expect(sent.target_compound_ids).toEqual([])
    expect(sent.target_compounds_create).toEqual([
      expect.objectContaining({
        target_compound_name: 'Dimethyl ether',
        inchikey: DIMETHYL_ETHER_KEY
      })
    ])
  })

  it('reuses a stored compound of the same InChIKey, and says it matched', async () => {
    compoundList.push({ ...ETHANOL })
    const wrapper = await open()
    await paste(wrapper, `Ethanol\tC2H6O\t\t${ETHANOL.inchikey}\tInChI=1S/C2H6O/c1-2-3/h3H,2H2,1H3`)

    expect(changesTable(wrapper).props('value')).toEqual([
      expect.objectContaining({
        target_compound_id: ETHANOL.target_compound_id,
        status: '2 add',
        structureMatched: true,
        structureNotApplied: false
      })
    ])
    expect(wrapper.findAll('.structure-matched')).toHaveLength(1)
    expect(wrapper.findAll('.structure-not-applied')).toHaveLength(0)
  })

  it('reuses the stored compound of the InChIKey, not a keyless one listed before it', async () => {
    compoundList.push({ ...KEYLESS_C2H6O }, { ...ETHANOL })
    const wrapper = await open()
    await paste(wrapper, `Ethanol\tC2H6O\t\t${ETHANOL.inchikey}`)

    expect(changesTable(wrapper).props('value')).toEqual([
      expect.objectContaining({
        target_compound_id: ETHANOL.target_compound_id,
        status: '2 add',
        structureMatched: true,
        structureNotApplied: false
      })
    ])
  })

  it('adds the stored compound of the InChIKey when a keyless one is already selected', async () => {
    compoundList.push({ ...KEYLESS_C2H6O }, { ...ETHANOL })
    const wrapper = await open()
    await paste(wrapper, 'Unknown alcohol\tC2H6O')
    await paste(wrapper, `Ethanol\tC2H6O\t\t${ETHANOL.inchikey}`)

    expect(changesTable(wrapper).props('value')).toEqual([
      expect.objectContaining({
        target_compound_id: KEYLESS_C2H6O.target_compound_id,
        status: '2 add'
      }),
      expect.objectContaining({ target_compound_id: ETHANOL.target_compound_id, status: '2 add' })
    ])
  })

  it('adds no other stored compound of a formula already selected for a row without a structure', async () => {
    compoundList.push({ ...ETHANOL }, { ...KEYLESS_C2H6O })
    opened.collection = {
      target_collection_id: 'c1',
      target_collection_name: 'Solvents',
      target_collection_type: 'TARGETS',
      workspace_id: 'w1',
      target_compounds: [{ ...KEYLESS_C2H6O }]
    }
    try {
      const wrapper = await open('update')
      await paste(wrapper, 'Some alcohol\tC2H6O')

      expect(changesTable(wrapper).props('value')).toEqual([
        expect.objectContaining({
          target_compound_id: KEYLESS_C2H6O.target_compound_id,
          status: '3 keep'
        })
      ])
    } finally {
      opened.collection = null
    }
  })

  it('matches by formula against the selection a row whose InChIKey no stored compound has', async () => {
    const otherKeyless = { ...KEYLESS_C2H6O, target_compound_id: 'tc-keyless-2' }
    compoundList.push({ ...KEYLESS_C2H6O }, otherKeyless)
    opened.collection = {
      target_collection_id: 'c1',
      target_collection_name: 'Solvents',
      target_collection_type: 'TARGETS',
      workspace_id: 'w1',
      target_compounds: [{ ...otherKeyless }]
    }
    try {
      const wrapper = await open('update')
      // resolves to the first keyless compound by formula, not by structure
      await paste(wrapper, `Dimethyl ether\tC2H6O\t\t${DIMETHYL_ETHER_KEY}`)

      expect(changesTable(wrapper).props('value')).toEqual([
        expect.objectContaining({ target_compound_id: otherKeyless.target_compound_id })
      ])
    } finally {
      opened.collection = null
    }
  })

  it('removes the stored compound of the InChIKey and keeps the keyless one', async () => {
    compoundList.push({ ...KEYLESS_C2H6O }, { ...ETHANOL })
    const wrapper = await open()
    await paste(wrapper, `Unknown alcohol\tC2H6O\nEthanol\tC2H6O\t\t${ETHANOL.inchikey}`)
    const ethanol = changesTable(wrapper)
      .props('value')
      .find((row) => row.target_compound_id === ETHANOL.target_compound_id)
    wrapper.vm.$.setupState.remove(ethanol)
    await nextTick()

    expect(changesTable(wrapper).props('value')).toEqual([
      expect.objectContaining({
        target_compound_id: KEYLESS_C2H6O.target_compound_id,
        status: '2 add'
      })
    ])
  })

  it('says so on a kept row matched by its InChIKey too', async () => {
    compoundList.push({ ...ETHANOL })
    opened.collection = {
      target_collection_id: 'c1',
      target_collection_name: 'Solvents',
      target_collection_type: 'TARGETS',
      workspace_id: 'w1',
      target_compounds: [{ ...ETHANOL }]
    }
    try {
      const wrapper = await open('update')
      await paste(wrapper, `Ethanol\tC2H6O\t\t${ETHANOL.inchikey}`)

      expect(changesTable(wrapper).props('value')).toEqual([
        expect.objectContaining({ status: '3 keep', structureMatched: true })
      ])
      expect(wrapper.findAll('.structure-matched')).toHaveLength(1)
    } finally {
      opened.collection = null
    }
  })

  it('keeps the formula match for a row without a structure', async () => {
    compoundList.push({ ...ETHANOL })
    const wrapper = await open()
    await paste(wrapper, 'Alcohol\tC2H6O')

    expect(changesTable(wrapper).props('value')).toEqual([
      expect.objectContaining({
        target_compound_id: ETHANOL.target_compound_id,
        status: '2 add',
        structureMatched: false,
        structureNotApplied: false
      })
    ])
  })

  it('reuses a keyless stored compound of the CAS number, which keeps no structure', async () => {
    compoundList.push({ ...KEYLESS_C2H6O, cas_number: '64-17-5' })
    const wrapper = await open()
    await paste(wrapper, `Ethanol\tC2H6O\t64-17-5\t${ETHANOL.inchikey}`)

    expect(changesTable(wrapper).props('value')).toEqual([
      expect.objectContaining({
        target_compound_id: KEYLESS_C2H6O.target_compound_id,
        status: '2 add',
        structureMatched: false,
        structureNotApplied: true
      })
    ])
  })

  it('forgets which rows matched by structure when the dialog opens again', async () => {
    compoundList.push({ ...ETHANOL })
    const wrapper = await open()
    await paste(wrapper, `Ethanol\tC2H6O\t\t${ETHANOL.inchikey}`)
    expect(wrapper.findAll('.structure-matched')).toHaveLength(1)

    await wrapper.setProps({ action: null })
    await wrapper.setProps({ action: 'create' })
    await flushPromises()
    await paste(wrapper, 'Ethanol\tC2H6O')

    expect(changesTable(wrapper).props('value')).toEqual([
      expect.objectContaining({
        target_compound_id: ETHANOL.target_compound_id,
        structureMatched: false
      })
    ])
  })
})

// The rows of the brief that set the backend's match (MAS-480), each labelled
// as the save then treats it: the backend's tests of the same rows
// (test_target_compound_match.py) say "created" for a Create row and
// "reused" for an Add row, and refuse the CAS contradiction.
describe('DialogTargetCollectionOp labels a row as the save treats it', () => {
  afterEach(() => {
    compoundList.splice(0)
    confirmRequire.mockReset()
    collectionApi.create.mockReset()
  })

  async function open() {
    const wrapper = mount(DialogTargetCollectionOp, {
      props: { action: null },
      global: {
        plugins: [PrimeVue],
        stubs: { ...stubs, DataTable: RowTable, Column: RowColumn },
        directives: { tooltip: {} }
      }
    })
    await wrapper.setProps({ action: 'create' })
    await flushPromises()
    return wrapper
  }

  // A paste goes through the check the dialog gives the clipboard context, as
  // that context runs it, and loads only what the check lets through.
  const paste = async (wrapper, text) => {
    const context = wrapper.findComponent({ name: 'BaseClipboardContext' })
    const data = parseCompoundPaste(text)
    const result = context.vm.$attrs.validate(data)
    if (result.valid) {
      context.vm.$emit('validated', { data })
      await nextTick()
    }
    return result
  }

  const statuses = (wrapper) =>
    (changesTable(wrapper)?.props('value') ?? []).map((row) => [
      row.target_compound_id ?? row.inchikey,
      row.status
    ])

  it("asks the density for the changes table's row height, a default-size one", async () => {
    const wrapper = await open()
    density.rowHeight.mockClear()
    await paste(wrapper, `Ethanol\tC2H6O\t\t${DIMETHYL_ETHER_KEY}`)

    expect(changesTable(wrapper).props('value')).toHaveLength(1)
    expect(density.rowHeight).toHaveBeenCalledWith(49.69, 'default')
  })

  it('creates a row of a stored name and formula with another InChIKey', async () => {
    compoundList.push({ ...ETHANOL })
    const wrapper = await open()
    await paste(wrapper, `Ethanol\tC2H6O\t\t${DIMETHYL_ETHER_KEY}`)

    expect(changesTable(wrapper).props('value')).toEqual([
      expect.objectContaining({ status: '1 create', isomerOf: 'Ethanol' })
    ])
    const { target_compounds_create } = await saveCreated(wrapper)
    expect(target_compounds_create).toEqual([
      expect.objectContaining({ target_compound_name: 'Ethanol', inchikey: DIMETHYL_ETHER_KEY })
    ])
  })

  it('reuses that row once it is stored, and creates it once from one paste', async () => {
    const row = `Ethanol\tC2H6O\t\t${DIMETHYL_ETHER_KEY}`
    const wrapper = await open()
    await paste(wrapper, `${row}\n${row}`)
    expect(statuses(wrapper)).toEqual([[DIMETHYL_ETHER_KEY, '1 create']])

    compoundList.push(
      { ...ETHANOL },
      {
        target_compound_id: 'tc-ether',
        target_compound_formula: 'C2H6O',
        target_compound_name: 'Ethanol',
        inchikey: DIMETHYL_ETHER_KEY
      }
    )
    const again = await open()
    await paste(again, row)
    expect(changesTable(again).props('value')).toEqual([
      expect.objectContaining({
        target_compound_id: 'tc-ether',
        status: '2 add',
        structureMatched: true
      })
    ])
  })

  it('reuses the stored compound of its formula for a row without a key', async () => {
    compoundList.push({ ...ETHANOL })
    const wrapper = await open()
    await paste(wrapper, 'Ethanol\tC2H6O')

    expect(statuses(wrapper)).toEqual([[ETHANOL.target_compound_id, '2 add']])
  })

  it('refuses a row with the CAS number of a stored compound of another InChIKey', async () => {
    compoundList.push({ ...ETHANOL, cas_number: '64-17-5' })
    const wrapper = await open()
    const result = await paste(wrapper, `Methoxymethane\tC2H6O\t64-17-5\t${DIMETHYL_ETHER_KEY}`)

    expect(result).toEqual(expect.objectContaining({ valid: false, severity: 'warn' }))
    expect(result.message).toMatch(/'Methoxymethane'.*64-17-5.*'Ethanol'/)
    expect(result.message).toContain(ETHANOL.inchikey)
    expect(changesTable(wrapper)).toBeUndefined()
  })

  it('refuses two rows of one paste with one CAS number and two InChIKeys', async () => {
    const wrapper = await open()
    const result = await paste(
      wrapper,
      `Ethanol\tC2H6O\t64-17-5\t${ETHANOL.inchikey}\nMethoxymethane\tC2H6O\t64-17-5\t${DIMETHYL_ETHER_KEY}`
    )

    expect(result.valid).toBe(false)
    expect(result.message).toMatch(/'Methoxymethane'.*'Ethanol'/)
  })

  it('refuses a row with the CAS number of a row an earlier paste creates', async () => {
    const wrapper = await open()
    await paste(wrapper, `Ethanol\tC2H6O\t64-17-5\t${ETHANOL.inchikey}`)
    const result = await paste(wrapper, `Methoxymethane\tC2H6O\t64-17-5\t${DIMETHYL_ETHER_KEY}`)

    expect(result.valid).toBe(false)
    expect(statuses(wrapper)).toEqual([[ETHANOL.inchikey, '1 create']])
  })

  it('creates two isomers of one generic name from one paste', async () => {
    const wrapper = await open()
    await paste(
      wrapper,
      `Xylene\tC8H10\t\tCTQNGGLPUBDAKN-UHFFFAOYSA-N\nXylene\tC8H10\t\tURLKBWYHVLBVBO-UHFFFAOYSA-N`
    )

    expect(statuses(wrapper)).toEqual([
      ['CTQNGGLPUBDAKN-UHFFFAOYSA-N', '1 create'],
      ['URLKBWYHVLBVBO-UHFFFAOYSA-N', '1 create']
    ])
  })
})

describe('DialogTargetCollectionOp InChIKey', () => {
  afterEach(() => compoundList.splice(0))

  it('is no column of the compound tables, but can be searched for', async () => {
    compoundList.push(
      {
        target_compound_id: 'tc1',
        target_compound_formula: 'CH4',
        target_compound_name: 'Methane',
        inchikey: 'VNWKTOKETHGBQD-UHFFFAOYSA-N'
      },
      { target_compound_id: 'tc2', target_compound_formula: 'C2H6', target_compound_name: 'Ethane' }
    )
    const wrapper = mount(DialogTargetCollectionOp, {
      props: { action: null },
      global: { plugins: [PrimeVue], stubs, directives: { tooltip: {} } }
    })
    await wrapper.setProps({ action: 'create' })
    await flushPromises()

    const fields = wrapper
      .findAllComponents({ name: 'Column' })
      .map((column) => column.attributes('field'))
    expect(fields).toContain('cas_number')
    expect(fields).not.toContain('inchikey')

    wrapper
      .findAllComponents({ name: 'InputText' })
      .find((input) => input.attributes('placeholder') === 'Search compounds')
      .vm.$emit('update:modelValue', 'vnwktoket')
    await nextTick()

    const [table] = compoundTables(wrapper)
    expect(table.props('value').map(({ target_compound_id }) => target_compound_id)).toEqual([
      'tc1'
    ])
  })
})

describe('DialogTargetCollectionOp optional anchors', () => {
  const D3 = {
    target_compound_id: 'tc-d3',
    target_compound_formula: 'C6H18O3Si3',
    target_compound_name: 'D3'
  }
  const D4 = {
    target_compound_id: 'tc-d4',
    target_compound_formula: 'C8H24O4Si4',
    target_compound_name: 'D4'
  }
  const UREA = {
    target_compound_id: 'tc-urea',
    target_compound_formula: 'CH4N2O',
    target_compound_name: 'Urea'
  }

  afterEach(() => {
    compoundList.splice(0)
    opened.collection = null
    confirmRequire.mockReset()
    collectionApi.create.mockReset()
    collectionApi.update.mockReset()
  })

  // A tooltip directive that leaves its text on the element, so a test reads it.
  const tooltip = {
    mounted: (el, { value }) => (el.dataset.tip = value ?? ''),
    updated: (el, { value }) => (el.dataset.tip = value ?? '')
  }

  async function open(action, collection = null) {
    opened.collection = collection
    const wrapper = mount(DialogTargetCollectionOp, {
      props: { action: null },
      global: {
        plugins: [PrimeVue],
        stubs: { ...stubs, DataTable: RowTable, Column: RowColumn },
        directives: { tooltip }
      }
    })
    await wrapper.setProps({ action })
    await flushPromises()
    return wrapper
  }

  const calibration = (overrides = {}) => ({
    target_collection_id: 'c1',
    target_collection_name: 'Calibrants',
    target_collection_description: '',
    target_collection_type: 'CALIBRANTS',
    workspace_id: 'w1',
    target_compounds: [UREA, D3, D4],
    optional_anchor_compound_ids: ['tc-d3'],
    ...overrides
  })

  const setType = async (wrapper, type) => {
    wrapper
      .findAllComponents({ name: 'SelectButton' })
      .find((c) => c.props('options')?.includes('CALIBRANTS'))
      .vm.$emit('update:modelValue', type)
    await nextTick()
  }

  // The mark's checkbox of each row of the changes table, by compound name.
  const marks = (wrapper) =>
    Object.fromEntries(
      wrapper
        .findAllComponents({ name: 'Checkbox' })
        .filter((box) => /^Optional anchor: /.test(box.attributes('arialabel') ?? ''))
        .map((box) => [box.attributes('arialabel').replace('Optional anchor: ', ''), box])
    )
  const mark = async (wrapper, name, value) => {
    marks(wrapper)[name].vm.$emit('update:modelValue', value)
    await nextTick()
  }

  const paste = async (wrapper, text) => {
    wrapper
      .findComponent({ name: 'BaseClipboardContext' })
      .vm.$emit('validated', { data: parseCompoundPaste(text) })
    await nextTick()
  }

  async function saveUpdated(wrapper, { confirmed = true } = {}) {
    saveButton(wrapper).vm.$emit('click')
    await nextTick()
    if (confirmed) {
      const [[{ accept, message }]] = confirmRequire.mock.calls
      accept()
      const [[sent]] = collectionApi.update.mock.calls
      return { sent, message }
    }
    const [[sent]] = collectionApi.update.mock.calls
    return { sent }
  }

  it('shows the mark only for a calibration collection', async () => {
    const wrapper = await open('update', calibration())
    expect(Object.keys(marks(wrapper)).sort()).toEqual(['D3', 'D4', 'Urea'])
    expect(wrapper.find('.optional-anchor-hint').text()).toContain('only where the fit kept them')

    await setType(wrapper, 'TARGETS')
    expect(marks(wrapper)).toEqual({})
    expect(wrapper.find('.optional-anchor-hint').exists()).toBe(false)
  })

  it('loads the marks of the collection an edit opens on', async () => {
    const wrapper = await open('update', calibration({ optional_anchor_compound_ids: ['tc-d4'] }))
    const boxes = marks(wrapper)
    expect(boxes.D4.props('modelValue')).toBe(true)
    expect(boxes.D3.props('modelValue')).toBe(false)
    expect(boxes.Urea.props('modelValue')).toBe(false)
  })

  it('sends the marks on create, of the stored compounds the collection holds', async () => {
    compoundList.push(UREA, D3, D4)
    const wrapper = await open('create')
    await setType(wrapper, 'CALIBRANTS')
    await paste(wrapper, 'Urea\tCH4N2O\nD3\tC6H18O3Si3\nD4\tC8H24O4Si4')
    await mark(wrapper, 'D3', true)
    await mark(wrapper, 'D4', true)

    const sent = await saveCreated(wrapper)
    expect(sent.target_compound_ids).toEqual(['tc-urea', 'tc-d3', 'tc-d4'])
    expect(sent.optional_anchor_compound_ids).toEqual(['tc-d3', 'tc-d4'])
  })

  it('sends an empty list for a calibration collection created with no mark', async () => {
    compoundList.push(UREA)
    const wrapper = await open('create')
    await setType(wrapper, 'CALIBRANTS')
    await paste(wrapper, 'Urea\tCH4N2O')

    const sent = await saveCreated(wrapper)
    expect(sent.optional_anchor_compound_ids).toEqual([])
  })

  it('sends no marks for a collection of another type', async () => {
    compoundList.push(UREA, D3)
    const wrapper = await open('create')
    await setType(wrapper, 'CALIBRANTS')
    await paste(wrapper, 'Urea\tCH4N2O\nD3\tC6H18O3Si3')
    await mark(wrapper, 'D3', true)
    // a mark set while the collection was a calibration one is not sent
    await setType(wrapper, 'TARGETS')

    const sent = await saveCreated(wrapper)
    expect(sent).not.toHaveProperty('optional_anchor_compound_ids')
  })

  it('sends no marks when another type of collection is edited', async () => {
    const wrapper = await open(
      'update',
      calibration({ target_collection_type: 'TARGETS', optional_anchor_compound_ids: [] })
    )
    wrapper
      .findAllComponents({ name: 'InputText' })
      .find((input) => input.attributes('id') === 'target-collection-name')
      .vm.$emit('update:modelValue', 'Renamed')
    await nextTick()

    const { sent } = await saveUpdated(wrapper, { confirmed: false })
    expect(confirmRequire).not.toHaveBeenCalled()
    expect(sent).not.toHaveProperty('optional_anchor_compound_ids')
  })

  it('leaves a mark it cannot set off a compound created in the same save, and says why', async () => {
    const wrapper = await open('create')
    await setType(wrapper, 'CALIBRANTS')
    await paste(wrapper, 'Hexamethyl\tC6H18O3Si3')

    const box = marks(wrapper).Hexamethyl
    expect(box.attributes('disabled')).toBe('true')
    expect(box.element.closest('.optional-anchor').dataset.tip).toMatch(/save the collection/)
  })

  it('asks before a change of marks alone, and says the batches are flagged recalibrate', async () => {
    const wrapper = await open('update', calibration())
    expect(saveButton(wrapper).attributes('disabled')).toBe('true')

    await mark(wrapper, 'D3', false)
    await mark(wrapper, 'D4', true)
    expect(saveButton(wrapper).attributes('disabled')).toBe('false')

    const { sent, message } = await saveUpdated(wrapper)
    expect(message).toMatch(/marked for recalibration; nothing is recalibrated now/)
    expect(sent.target_compound_ids).toEqual(['tc-urea', 'tc-d3', 'tc-d4'])
    expect(sent.optional_anchor_compound_ids).toEqual(['tc-d4'])
  })

  it('has nothing to save when a mark changed and the type went back to one that sends none', async () => {
    const wrapper = await open('update', calibration({ target_collection_type: 'TARGETS' }))
    await setType(wrapper, 'CALIBRANTS')
    await mark(wrapper, 'D3', false)
    await setType(wrapper, 'TARGETS')

    expect(saveButton(wrapper).attributes('disabled')).toBe('true')
  })

  it('saves unasked, the marks as they were, when only the name changes', async () => {
    const wrapper = await open('update', calibration())
    wrapper
      .findAllComponents({ name: 'InputText' })
      .find((input) => input.attributes('id') === 'target-collection-name')
      .vm.$emit('update:modelValue', 'Renamed')
    await nextTick()

    const { sent } = await saveUpdated(wrapper, { confirmed: false })
    expect(confirmRequire).not.toHaveBeenCalled()
    expect(sent.optional_anchor_compound_ids).toEqual(['tc-d3'])
  })

  it('forgets the marks of the last collection when the dialog opens again', async () => {
    compoundList.push(D3)
    const wrapper = await open('update', calibration())
    await wrapper.setProps({ action: null })
    opened.collection = null
    await wrapper.setProps({ action: 'create' })
    await flushPromises()
    await setType(wrapper, 'CALIBRANTS')
    await paste(wrapper, 'D3\tC6H18O3Si3')

    expect(marks(wrapper).D3.props('modelValue')).toBe(false)
    const sent = await saveCreated(wrapper)
    expect(sent.optional_anchor_compound_ids).toEqual([])
  })

  it('leaves a removed compound out of the marks it sends', async () => {
    const wrapper = await open('update', calibration())
    const removeD3 = wrapper
      .findAllComponents({ name: 'Button' })
      .filter((button) => button.attributes('icon') === 'pi pi-times')
    // the changes rows are Urea, D3, D4, in the order the collection read lists them
    removeD3[1].vm.$emit('click')
    await nextTick()
    expect(marks(wrapper).D3.attributes('disabled')).toBe('true')

    const { sent } = await saveUpdated(wrapper)
    expect(sent.target_compound_ids).toEqual(['tc-urea', 'tc-d4'])
    expect(sent.optional_anchor_compound_ids).toEqual([])
  })

  describe('taken from another calibration collection', () => {
    const NEW = {
      target_compound_id: 'tc-new',
      target_compound_formula: 'C10H30O5Si5',
      target_compound_name: 'D5'
    }
    // A shipped calibration collection that marks D3 and D4.
    const SHIPPED = {
      target_collection_id: 'shipped',
      target_collection_name: 'Shipped calibrants',
      target_collection_type: 'CALIBRANTS',
      workspace_id: null,
      target_compounds: [UREA, D3, D4],
      optional_anchor_compound_ids: ['tc-d3', 'tc-d4']
    }

    afterEach(() => {
      sources.byId = {}
      sources.pending = {}
    })

    const pick = async (wrapper, id) => {
      wrapper
        .findAllComponents({ name: 'Select' })
        .find((select) => select.attributes('id') === 'target-collection-source')
        .vm.$emit('update:modelValue', id)
      await flushPromises()
    }
    const table = (wrapper) => compoundTables(wrapper)[0]
    // Takes the rows as a click on their row checkboxes does: the table emits
    // the selection with them added.
    const take = async (wrapper, ...rows) => {
      table(wrapper).vm.$emit('update:selection', [...table(wrapper).props('selection'), ...rows])
      await nextTick()
    }
    const untake = async (wrapper, row) => {
      table(wrapper).vm.$emit(
        'update:selection',
        table(wrapper)
          .props('selection')
          .filter((c) => c.target_compound_id !== row.target_compound_id)
      )
      await nextTick()
    }
    const line = (wrapper) => wrapper.find('.anchors-arrived')
    const ticks = (wrapper) =>
      Object.fromEntries(
        Object.entries(marks(wrapper)).map(([name, box]) => [name, box.props('modelValue')])
      )

    async function createCalibration() {
      const wrapper = await open('create')
      await setType(wrapper, 'CALIBRANTS')
      return wrapper
    }

    it('arrive marked where the source marks them, and the line says so', async () => {
      sources.byId.shipped = SHIPPED
      const wrapper = await createCalibration()
      await pick(wrapper, 'shipped')
      await take(wrapper, UREA, D3, D4)

      expect(ticks(wrapper)).toEqual({ Urea: false, D3: true, D4: true })
      expect(line(wrapper).text()).toMatch(
        /^2 arrived marked as optional anchors, as Shipped calibrants marks them\./
      )
      expect(line(wrapper).find('i').text()).toBe('Shipped calibrants')

      const sent = await saveCreated(wrapper)
      expect(sent.target_compound_ids).toEqual(['tc-urea', 'tc-d3', 'tc-d4'])
      expect(sent.optional_anchor_compound_ids).toEqual(['tc-d3', 'tc-d4'])
    })

    it('arrive marked when the header checkbox takes them all', async () => {
      sources.byId.shipped = SHIPPED
      const wrapper = await createCalibration()
      await pick(wrapper, 'shipped')
      // The stubbed column renders no header slot: set what its checkbox binds.
      wrapper.vm.allCompoundsSelected = true
      await nextTick()

      expect(ticks(wrapper)).toEqual({ Urea: false, D3: true, D4: true })
      expect(line(wrapper).text()).toMatch(/^2 arrived marked/)
    })

    it('sends no mark the user unticked before the save', async () => {
      sources.byId.shipped = SHIPPED
      const wrapper = await createCalibration()
      await pick(wrapper, 'shipped')
      await take(wrapper, D3, D4)
      await mark(wrapper, 'D4', false)

      const sent = await saveCreated(wrapper)
      expect(sent.optional_anchor_compound_ids).toEqual(['tc-d3'])
    })

    it('names one mark in the singular', async () => {
      sources.byId.shipped = SHIPPED
      const wrapper = await createCalibration()
      await pick(wrapper, 'shipped')
      await take(wrapper, D3)
      expect(line(wrapper).text()).toMatch(/^1 arrived marked as an optional anchor, as /)
      expect(line(wrapper).text()).toMatch(/ marks it\. /)
      expect(line(wrapper).text()).not.toMatch(/ marks them/)
    })

    it('leave a compound the collection already holds as it was', async () => {
      // The edited collection holds D3 marked and D4 not; the source marks D4
      // and D5 but not D3.
      sources.byId.shipped = {
        ...SHIPPED,
        target_compounds: [D3, D4, NEW],
        optional_anchor_compound_ids: ['tc-d4', 'tc-new']
      }
      const wrapper = await open('update', calibration())
      await pick(wrapper, 'shipped')
      await take(wrapper, NEW)

      expect(ticks(wrapper)).toEqual({ Urea: false, D3: true, D4: false, D5: true })
      expect(line(wrapper).text()).toMatch(/^1 arrived marked/)
      const { sent } = await saveUpdated(wrapper)
      expect(sent.optional_anchor_compound_ids).toEqual(['tc-d3', 'tc-new'])
    })

    it('leave a compound the collection opened with unmarked when it is removed and taken again', async () => {
      sources.byId.shipped = SHIPPED
      const wrapper = await open('update', calibration())
      // the changes rows are Urea, D3, D4: remove D4, then take it back
      wrapper
        .findAllComponents({ name: 'Button' })
        .filter((button) => button.attributes('icon') === 'pi pi-times')[2]
        .vm.$emit('click')
      await nextTick()
      await pick(wrapper, 'shipped')
      await take(wrapper, D4)

      expect(ticks(wrapper).D4).toBe(false)
      expect(line(wrapper).exists()).toBe(false)
    })

    it('take the mark with them when they are removed', async () => {
      compoundList.push(D3)
      sources.byId.shipped = SHIPPED
      const wrapper = await createCalibration()
      await pick(wrapper, 'shipped')
      await take(wrapper, D3, D4)
      await untake(wrapper, D3)
      expect(line(wrapper).text()).toMatch(/^1 arrived marked/)

      // D3 back from a paste, which carries no mark
      await paste(wrapper, 'D3\tC6H18O3Si3')
      expect(ticks(wrapper)).toEqual({ D3: false, D4: true })
      const sent = await saveCreated(wrapper)
      expect(sent.optional_anchor_compound_ids).toEqual(['tc-d4'])
    })

    it('arrive marked when the type is picked as CALIBRANTS after the take', async () => {
      sources.byId.shipped = SHIPPED
      const wrapper = await open('create')
      await pick(wrapper, 'shipped')
      await take(wrapper, D3, D4)
      expect(line(wrapper).exists()).toBe(false)

      await setType(wrapper, 'CALIBRANTS')
      expect(ticks(wrapper)).toEqual({ D3: true, D4: true })
      expect(line(wrapper).text()).toMatch(
        /^2 arrived marked as optional anchors, as Shipped calibrants marks them\./
      )
      const sent = await saveCreated(wrapper)
      expect(sent.optional_anchor_compound_ids).toEqual(['tc-d3', 'tc-d4'])
    })

    it('arrive marked when a collection of another type turns to CALIBRANTS', async () => {
      sources.byId.shipped = SHIPPED
      const wrapper = await open('create')
      await setType(wrapper, 'TARGETS')
      await pick(wrapper, 'shipped')
      await take(wrapper, D3, D4)
      expect(Object.keys(marks(wrapper))).toEqual([])
      expect(line(wrapper).exists()).toBe(false)

      await setType(wrapper, 'CALIBRANTS')
      expect(ticks(wrapper)).toEqual({ D3: true, D4: true })
      expect(line(wrapper).text()).toMatch(/^2 arrived marked as optional anchors/)
      const sent = await saveCreated(wrapper)
      expect(sent.optional_anchor_compound_ids).toEqual(['tc-d3', 'tc-d4'])
    })

    it('send no marks and say nothing when the collection is saved as another type', async () => {
      sources.byId.shipped = SHIPPED
      const wrapper = await open('create')
      await setType(wrapper, 'TARGETS')
      await pick(wrapper, 'shipped')
      await take(wrapper, D3, D4)

      expect(line(wrapper).exists()).toBe(false)
      const sent = await saveCreated(wrapper)
      expect(sent.target_compound_ids).toEqual(['tc-d3', 'tc-d4'])
      expect(sent).not.toHaveProperty('optional_anchor_compound_ids')
    })

    it('take the mark with them when removed before the type is picked', async () => {
      sources.byId.shipped = SHIPPED
      const wrapper = await open('create')
      await pick(wrapper, 'shipped')
      await take(wrapper, D3, D4)
      await untake(wrapper, D3)

      await setType(wrapper, 'CALIBRANTS')
      expect(ticks(wrapper)).toEqual({ D4: true })
      expect(line(wrapper).text()).toMatch(/^1 arrived marked/)
      const sent = await saveCreated(wrapper)
      expect(sent.optional_anchor_compound_ids).toEqual(['tc-d4'])
    })

    it('say nothing once the collection is no longer a calibration one', async () => {
      sources.byId.shipped = SHIPPED
      const wrapper = await createCalibration()
      await pick(wrapper, 'shipped')
      await take(wrapper, D3)
      expect(line(wrapper).exists()).toBe(true)

      await setType(wrapper, 'TARGETS')
      expect(line(wrapper).exists()).toBe(false)
    })

    it('count only the marks of the source the picker lists', async () => {
      sources.byId.shipped = SHIPPED
      sources.byId.other = {
        ...SHIPPED,
        target_collection_id: 'other',
        target_collection_name: 'Other calibrants',
        target_compounds: [NEW],
        optional_anchor_compound_ids: ['tc-new']
      }
      const wrapper = await createCalibration()
      await pick(wrapper, 'shipped')
      await take(wrapper, D3, D4)
      await pick(wrapper, 'other')
      await take(wrapper, NEW)

      expect(ticks(wrapper)).toEqual({ D3: true, D4: true, D5: true })
      expect(line(wrapper).text()).toMatch(/^1 arrived marked as an optional anchor, as Other/)
      await pick(wrapper, 'shipped')
      expect(line(wrapper).text()).toMatch(/^2 arrived marked as optional anchors, as Shipped/)
    })

    it('mark nothing and say nothing from All compounds', async () => {
      compoundList.push(D3, D4)
      const wrapper = await createCalibration()
      await take(wrapper, D3, D4)

      expect(ticks(wrapper)).toEqual({ D3: false, D4: false })
      expect(line(wrapper).exists()).toBe(false)
    })

    it('mark nothing and say nothing from a source that marks none of them', async () => {
      sources.byId.shipped = { ...SHIPPED, optional_anchor_compound_ids: ['tc-new'] }
      const wrapper = await createCalibration()
      await pick(wrapper, 'shipped')
      await take(wrapper, D3, D4)

      expect(ticks(wrapper)).toEqual({ D3: false, D4: false })
      expect(line(wrapper).exists()).toBe(false)
      const sent = await saveCreated(wrapper)
      expect(sent.optional_anchor_compound_ids).toEqual([])
    })

    it('say nothing once the picker lists All compounds, keeping the marks', async () => {
      compoundList.push(UREA)
      sources.byId.shipped = SHIPPED
      const wrapper = await createCalibration()
      await pick(wrapper, 'shipped')
      await take(wrapper, D3)
      await pick(wrapper, 'all-compounds')
      await take(wrapper, UREA)

      expect(line(wrapper).exists()).toBe(false)
      expect(ticks(wrapper)).toEqual({ D3: true, Urea: false })
    })

    it('read the marks of the last collection picked, not of a slower earlier read', async () => {
      let answer
      sources.pending.slow = new Promise((resolve) => (answer = resolve))
      sources.byId.shipped = SHIPPED
      const wrapper = await createCalibration()
      await pick(wrapper, 'slow')
      await pick(wrapper, 'shipped')
      answer({
        ...SHIPPED,
        target_collection_id: 'slow',
        target_collection_name: 'Slow',
        target_compounds: [UREA],
        optional_anchor_compound_ids: ['tc-urea']
      })
      await flushPromises()

      expect(
        table(wrapper)
          .props('value')
          .map((c) => c.target_compound_name)
      ).toEqual(['Urea', 'D3', 'D4'])
      await take(wrapper, UREA, D3)
      expect(ticks(wrapper)).toEqual({ Urea: false, D3: true })
      expect(line(wrapper).text()).toMatch(/as Shipped calibrants marks it/)
    })
  })
})

describe('DialogTargetCollectionOp workspace scope', () => {
  afterEach(() => {
    Object.assign(account, DEFAULT_ACCOUNT())
    opened.collection = null
  })

  const SCRATCH = {
    workspace_id: 'w1',
    workspace_name: 'Scratch',
    is_system: false,
    my_role: 'editor'
  }
  const lab = (my_role) => ({
    workspace_id: 'ws-lab',
    workspace_name: 'Lab',
    is_system: false,
    my_role
  })
  const instrument = (my_role) => ({
    workspace_id: 'ws-acq',
    workspace_name: 'Acquisitions instrument X',
    is_system: true,
    my_role
  })
  const DEFAULT_WS = {
    workspace_id: 'ws-default',
    workspace_name: 'Default',
    is_system: true,
    my_role: 'editor'
  }

  // The select renders its value slot and an option slot per option, the
  // way the real one shows the scope and its list.
  const ScopeSelect = {
    name: 'Select',
    props: ['modelValue', 'options', 'placeholder'],
    emits: ['update:modelValue'],
    template: `<div>
      <div class="scope-value"><slot name="value" :value="modelValue" :placeholder="placeholder" /></div>
      <div v-for="option in options" :key="option.value" class="scope-option">
        <slot name="option" :option="option" />
      </div>
      <slot />
    </div>`
  }

  async function open(
    action,
    { role_id = 200, is_superuser = false, focusedId = 'ws-acq', workspaces } = {}
  ) {
    account.user = { role_id, is_superuser }
    account.focusedId = focusedId
    account.workspaces = workspaces
    const wrapper = mount(DialogTargetCollectionOp, {
      props: { action: null },
      global: {
        plugins: [PrimeVue],
        stubs: { ...stubs, Select: ScopeSelect },
        directives: { tooltip: {} }
      }
    })
    await wrapper.setProps({ action })
    await flushPromises()
    return wrapper
  }

  const scopeSelect = (wrapper) =>
    wrapper
      .findAllComponents({ name: 'Select' })
      .find((select) => select.props('placeholder') === 'Select workspace scope')
  const offered = (wrapper) => scopeSelect(wrapper).props('options')
  const shown = (wrapper) => wrapper.find('[data-testid="collection-scope-value"]').text()
  // The icon class drawn beside a rendered scope, the value's or an option's.
  const iconOf = (el) => [...el.find('.ph').classes()].find((c) => c.startsWith('ph-'))
  const shownIcon = (wrapper) => iconOf(scopeSelect(wrapper).find('.scope-value'))
  const drawnOptions = (wrapper) =>
    scopeSelect(wrapper)
      .findAll('.scope-option')
      .map((el) => [el.text(), iconOf(el)])

  const nameIt = async (wrapper) => {
    wrapper
      .findAllComponents({ name: 'InputText' })
      .find((input) => input.attributes('id') === 'target-collection-name')
      .vm.$emit('update:modelValue', 'Lab targets')
    wrapper
      .findAllComponents({ name: 'SelectButton' })
      .find((c) => c.props('options')?.includes('TARGETS'))
      .vm.$emit('update:modelValue', 'TARGETS')
    await nextTick()
  }
  const saveDisabled = (wrapper) => saveButton(wrapper).attributes('disabled') === 'true'

  it('offers an instrument workspace to its editor, under its own icon', async () => {
    const wrapper = await open('create', {
      workspaces: [SCRATCH, instrument('editor'), DEFAULT_WS]
    })
    expect(offered(wrapper)).toEqual([
      { label: 'Scratch', value: 'w1', icon: 'ph-briefcase' },
      { label: 'Acquisitions instrument X', value: 'ws-acq', icon: 'ph-microscope' },
      { label: 'Default', value: 'ws-default', icon: 'ph-briefcase-metal' }
    ])
    expect(drawnOptions(wrapper)).toEqual([
      ['Scratch', 'ph-briefcase'],
      ['Acquisitions instrument X', 'ph-microscope'],
      ['Default', 'ph-briefcase-metal']
    ])
  })

  it('does not offer an instrument workspace to its guest', async () => {
    const wrapper = await open('create', { workspaces: [SCRATCH, instrument('guest')] })
    expect(offered(wrapper).map((o) => o.value)).toEqual(['w1'])
  })

  it('still offers Global to a global admin, and only to one', async () => {
    const workspaces = [SCRATCH, instrument('admin')]
    const admin = await open('create', { role_id: 300, workspaces })
    expect(offered(admin).map((o) => o.value)).toEqual(['__global__', 'w1', 'ws-acq'])
    expect(offered(admin)[0]).toMatchObject({ label: 'Global (all workspaces)', icon: 'ph-globe' })
    const editor = await open('create', { role_id: 200, workspaces })
    expect(offered(editor).map((o) => o.value)).toEqual(['w1', 'ws-acq'])
  })

  it('starts a new collection in the focused instrument workspace for its editor', async () => {
    const wrapper = await open('create', { workspaces: [SCRATCH, instrument('editor')] })
    expect(scopeSelect(wrapper).props('modelValue')).toBe('ws-acq')
    expect(shown(wrapper)).toBe('Acquisitions instrument X')
    expect(shownIcon(wrapper)).toBe('ph-microscope')
    await nameIt(wrapper)
    expect(saveDisabled(wrapper)).toBe(false)
  })

  it('starts a guest of the focused instrument workspace with no scope, and Save waits', async () => {
    const wrapper = await open('create', { workspaces: [SCRATCH, instrument('guest')] })
    expect(scopeSelect(wrapper).props('modelValue')).toBeNull()
    expect(shown(wrapper)).toBe('Select workspace scope')
    await nameIt(wrapper)
    expect(saveDisabled(wrapper)).toBe(true)
    scopeSelect(wrapper).vm.$emit('update:modelValue', 'w1')
    await nextTick()
    expect(saveDisabled(wrapper)).toBe(false)
  })

  it('starts with no scope when no workspace is focused, even for a global admin', async () => {
    const wrapper = await open('create', { role_id: 300, focusedId: null, workspaces: [SCRATCH] })
    expect(scopeSelect(wrapper).props('modelValue')).toBeNull()
  })

  it('shows the workspace of a collection one cannot edit by its name', async () => {
    opened.collection = {
      target_collection_id: 'c-acq',
      target_collection_name: 'Instrument targets',
      target_collection_description: '',
      target_collection_type: 'TARGETS',
      workspace_id: 'ws-acq',
      target_compounds: [],
      sample_batches: []
    }
    const wrapper = await open('update_batches', { workspaces: [SCRATCH, instrument('guest')] })
    expect(offered(wrapper).map((o) => o.value)).toEqual(['w1'])
    expect(scopeSelect(wrapper).props('modelValue')).toBe('ws-acq')
    expect(shown(wrapper)).toBe('Acquisitions instrument X')
  })

  it('offers an ordinary workspace to its editor but not to its guest', async () => {
    const editor = await open('create', { workspaces: [SCRATCH, lab('editor')] })
    expect(offered(editor).map((o) => o.value)).toEqual(['w1', 'ws-lab'])
    const guest = await open('create', { workspaces: [SCRATCH, lab('guest')] })
    expect(offered(guest).map((o) => o.value)).toEqual(['w1'])
  })

  it('starts a new collection in the focused ordinary workspace for its editor', async () => {
    const wrapper = await open('create', {
      focusedId: 'ws-lab',
      workspaces: [SCRATCH, lab('editor')]
    })
    expect(scopeSelect(wrapper).props('modelValue')).toBe('ws-lab')
    expect(shown(wrapper)).toBe('Lab')
    await nameIt(wrapper)
    expect(saveDisabled(wrapper)).toBe(false)
  })

  it('starts a guest of the focused ordinary workspace with no scope, and Save waits', async () => {
    const wrapper = await open('create', {
      focusedId: 'ws-lab',
      workspaces: [SCRATCH, lab('guest')]
    })
    expect(scopeSelect(wrapper).props('modelValue')).toBeNull()
    expect(shown(wrapper)).toBe('Select workspace scope')
    await nameIt(wrapper)
    expect(saveDisabled(wrapper)).toBe(true)
  })

  it('offers a superuser every workspace, whatever their role in it', async () => {
    const wrapper = await open('create', {
      role_id: 300,
      is_superuser: true,
      workspaces: [lab('guest'), instrument(undefined)]
    })
    expect(offered(wrapper).map((o) => o.value)).toEqual(['__global__', 'ws-lab', 'ws-acq'])
  })

  it.each(['update', 'update_batches'])(
    'shows the ordinary workspace of a collection one cannot edit by its name (%s)',
    async (action) => {
      opened.collection = {
        target_collection_id: 'c-lab',
        target_collection_name: 'Lab targets',
        target_collection_description: '',
        target_collection_type: 'TARGETS',
        workspace_id: 'ws-lab',
        target_compounds: [],
        sample_batches: []
      }
      const wrapper = await open(action, { workspaces: [SCRATCH, lab('guest')] })
      expect(offered(wrapper).map((o) => o.value)).toEqual(['w1'])
      expect(scopeSelect(wrapper).props('modelValue')).toBe('ws-lab')
      expect(shown(wrapper)).toBe('Lab')
    }
  )

  it('shows a global collection as Global to someone not offered it', async () => {
    opened.collection = {
      target_collection_id: 'c-g',
      target_collection_name: 'Shared targets',
      target_collection_description: '',
      target_collection_type: 'TARGETS',
      workspace_id: null,
      target_compounds: [],
      sample_batches: []
    }
    const wrapper = await open('update_batches', { workspaces: [SCRATCH] })
    expect(shown(wrapper)).toBe('Global (all workspaces)')
    expect(shownIcon(wrapper)).toBe('ph-globe')
  })

  // One dialog grammar (MAS-156): a BaseFormDialog whose primary verb names
  // the action, one header row of name, description, type and scope, and a
  // disabled primary that says what it still needs.
  const formDialog = (wrapper) => wrapper.findComponent({ name: 'BaseFormDialog' })
  const STORED = {
    target_collection_id: 'c-lab',
    target_collection_name: 'Lab targets',
    target_collection_description: '',
    target_collection_type: 'TARGETS',
    workspace_id: 'ws-lab',
    target_compounds: [],
    sample_batches: []
  }

  it('creates with Create, saves an edit with Save and deletes with a danger Delete', async () => {
    const created = formDialog(await open('create', { workspaces: [SCRATCH] }))
    expect(created.props('header')).toBe('Create target collection')
    expect(created.props('verb')).toBe('Create')
    expect(created.props('size')).toBe('lg')
    expect(created.props('danger')).toBe(false)

    opened.collection = STORED
    const edited = formDialog(await open('update', { workspaces: [SCRATCH, lab('editor')] }))
    expect(edited.props('header')).toBe('Edit target collection')
    expect(edited.props('verb')).toBe('Save')

    const batches = formDialog(
      await open('update_batches', { workspaces: [SCRATCH, lab('editor')] })
    )
    expect(batches.props('header')).toBe('Edit batches of target collection')
    expect(batches.props('verb')).toBe('Save')

    const removed = formDialog(await open('delete', { workspaces: [SCRATCH, lab('editor')] }))
    expect(removed.props('verb')).toBe('Delete')
    expect(removed.props('danger')).toBe(true)
  })

  it('keeps the scope in the header row beside the name', async () => {
    const wrapper = await open('create', { workspaces: [SCRATCH] })
    const row = wrapper.find('#target-collection-name').element.closest('.row')
    expect(row.contains(scopeSelect(wrapper).element)).toBe(true)
  })

  it('says what a new collection still needs, one field at a time', async () => {
    const wrapper = await open('create', {
      focusedId: 'ws-lab',
      workspaces: [SCRATCH, lab('guest')]
    })
    const reason = () => formDialog(wrapper).props('disabledReason')
    expect(reason()).toBe('Name the collection first')

    wrapper
      .findAllComponents({ name: 'InputText' })
      .find((input) => input.attributes('id') === 'target-collection-name')
      .vm.$emit('update:modelValue', 'Lab targets')
    await nextTick()
    expect(reason()).toBe('Choose a collection type first')

    wrapper
      .findAllComponents({ name: 'SelectButton' })
      .find((c) => c.props('options')?.includes('TARGETS'))
      .vm.$emit('update:modelValue', 'TARGETS')
    await nextTick()
    expect(reason()).toBe('Choose a workspace scope first')

    scopeSelect(wrapper).vm.$emit('update:modelValue', 'w1')
    await nextTick()
    expect(formDialog(wrapper).props('disabled')).toBe(false)
    expect(reason()).toBe(null)
  })

  it('says an unchanged edit has nothing to save', async () => {
    opened.collection = STORED
    const wrapper = await open('update', { workspaces: [SCRATCH, lab('editor')] })
    expect(formDialog(wrapper).props('disabled')).toBe(true)
    expect(formDialog(wrapper).props('disabledReason')).toBe('Nothing has changed yet')
  })
})

// The dialog's virtual tables are of PrimeVue's default size; compact takes
// them to the small size, so each asks the density for its row height as one.
describe('DialogTargetCollectionOp row heights', () => {
  it('asks the density for the row height of its default-size tables', async () => {
    density.rowHeight.mockClear()
    const wrapper = mount(DialogTargetCollectionOp, {
      props: { action: null },
      global: { plugins: [PrimeVue], stubs, directives: { tooltip: {} } }
    })
    await wrapper.setProps({ action: 'create' })
    await flushPromises()

    expect(density.rowHeight).toHaveBeenCalledWith(37.4, 'default')
    expect(density.rowHeight).toHaveBeenCalledWith(36.34, 'default')
    wrapper.unmount()
  })
})
