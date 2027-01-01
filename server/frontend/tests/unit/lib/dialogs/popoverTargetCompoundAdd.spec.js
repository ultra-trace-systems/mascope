import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'

// The add popover is a quick path: it asks for a formula and a name. The CAS
// number and the structure identity are set afterwards in Edit compound. A
// compound that already exists is added as it is.

const update = vi.fn().mockResolvedValue(undefined)
const read = vi.fn()
const get = vi.fn()
const compounds = []

const confirmRequire = vi.fn()
const matchCollection = { focused: null }

vi.mock('primevue/useconfirm', () => ({ useConfirm: () => ({ require: confirmRequire }) }))

vi.mock('@/api', () => ({ api: { http: { get: (...args) => get(...args) } } }))

vi.mock('@/stores', () => ({
  useApp: () => ({
    data: {
      sample: { focusedId: null },
      match: { collection: matchCollection },
      target: {
        compound: { list: compounds },
        collection: { detailed: null, update, read }
      }
    }
  })
}))

import PopoverTargetCompoundAdd from '@/lib/dialogs/PopoverTargetCompoundAdd.vue'

const collection = {
  target_collection_id: 'col1',
  target_collection_name: 'Targets',
  target_collection_type: 'TARGETS'
}

const InputText = {
  props: ['modelValue', 'id', 'disabled'],
  emits: ['update:modelValue'],
  template:
    '<input :id="id" :value="modelValue" :disabled="disabled" @input="$emit(\'update:modelValue\', $event.target.value)" />'
}
const Select = {
  props: ['modelValue', 'options', 'optionLabel', 'optionValue', 'inputId'],
  emits: ['update:modelValue'],
  template:
    '<select :id="inputId" :value="modelValue" @change="$emit(\'update:modelValue\', $event.target.value)">' +
    '<option v-for="o in options" :key="o[optionValue]" :value="o[optionValue]">{{ o[optionLabel] }}</option>' +
    '</select>'
}
const Button = {
  props: ['label', 'disabled', 'icon'],
  emits: ['click'],
  template:
    '<button :data-icon="icon" :disabled="disabled" @click="$emit(\'click\', $event)">{{ label }}</button>'
}

function open(props = { collection }) {
  return mount(PopoverTargetCompoundAdd, {
    props,
    global: {
      stubs: {
        Popover: {
          template: '<div><slot /></div>',
          methods: { hide() {}, toggle() {}, show() {} }
        },
        FloatLabel: { template: '<div><slot /></div>' },
        InputText,
        Select,
        Button
      },
      directives: { tooltip: {} }
    }
  })
}

const addButton = (wrapper) =>
  wrapper.findAll('button').find((button) => ['Add', 'Create'].includes(button.text()))

beforeEach(() => {
  update.mockClear()
  read.mockReset()
  get.mockReset()
  confirmRequire.mockClear()
  matchCollection.focused = null
  compounds.splice(0)
})

describe('PopoverTargetCompoundAdd', () => {
  it('asks for a formula and a name only', () => {
    const wrapper = open()

    expect(wrapper.findAll('input').map((input) => input.attributes('id'))).toEqual([
      'add-compound-formula',
      'add-compound-name'
    ])
  })

  it('creates a new compound from its formula and name alone', async () => {
    const wrapper = open()
    await wrapper.find('#add-compound-formula').setValue('CH4')
    await wrapper.find('#add-compound-name').setValue(' Methane ')

    await addButton(wrapper).trigger('click')
    await flushPromises()

    const [sent] = update.mock.calls[0]
    expect(sent.target_compounds_create).toEqual([
      { target_compound_formula: 'CH4', target_compound_name: 'Methane' }
    ])
  })

  it('adds an existing compound of the formula as it is', async () => {
    compounds.push({ target_compound_id: 'tc1', target_compound_formula: 'CH4' })
    const wrapper = open()
    await wrapper.find('#add-compound-formula').setValue('CH4')
    await nextTick()

    await addButton(wrapper).trigger('click')
    await flushPromises()

    const [sent] = update.mock.calls[0]
    expect(sent.target_compound_ids).toEqual(['tc1'])
    expect(sent.target_compounds_create).toBeUndefined()
  })
})

// From a ledger row: the row's formula, and where a list names it, the first
// identity's name and InChIKey, added to one of the batch's collections.
describe('PopoverTargetCompoundAdd from a ledger row', () => {
  const KEY = 'UHOVQNZJYSORNB-UHFFFAOYSA-N'
  const ISOMER_KEY = 'XLYOFNOQVPJJNP-UHFFFAOYSA-N'
  const mine = { ...collection, target_compound_ids: undefined }
  const listBacked = {
    target_collection_id: 'col2',
    target_collection_name: 'A list',
    target_collection_type: 'TARGETS',
    reference_source_name: 'some-list',
    reference_source_version: '1'
  }
  const other = {
    target_collection_id: 'col3',
    target_collection_name: 'Other',
    target_collection_type: 'TARGETS'
  }

  const fromRow = async (props, batches = 1) => {
    get.mockResolvedValue({ target_collections: [listBacked, mine, other] })
    read.mockImplementation(async (id) => ({
      ...[mine, other].find((each) => each.target_collection_id === id),
      target_compounds: [{ target_compound_id: 'kept' }],
      sample_batches_count: batches
    }))
    const wrapper = open({ trigger: false, batchId: 'b1', formulaEditable: false, ...props })
    wrapper.vm.show({ currentTarget: null })
    await flushPromises()
    return wrapper
  }

  it('draws no + button of its own', () => {
    const wrapper = open({ trigger: false, batchId: 'b1' })

    // The popover's own Add button is the only one.
    expect(wrapper.findAll('button').map((button) => button.text())).toEqual(['Add'])
  })

  it('prefills the formula, the name and the InChIKey a listed row offers', async () => {
    const wrapper = await fromRow({ formula: 'C6H6', name: 'Benzene', inchikey: KEY })

    expect(wrapper.find('#add-compound-formula').element.value).toBe('C6H6')
    expect(wrapper.find('#add-compound-name').element.value).toBe('Benzene')
    expect(wrapper.find('#add-compound-inchikey').element.value).toBe(KEY)
  })

  it('leaves the name and the InChIKey empty for an unlisted row', async () => {
    const wrapper = await fromRow({ formula: 'C6H6' })

    expect(wrapper.find('#add-compound-formula').element.value).toBe('C6H6')
    expect(wrapper.find('#add-compound-name').element.value).toBe('')
    expect(wrapper.find('#add-compound-inchikey').exists()).toBe(false)
  })

  it('refills from the row that opens it next', async () => {
    const wrapper = await fromRow({ formula: 'C6H6', name: 'Benzene', inchikey: KEY })
    await wrapper.setProps({ formula: 'C7H8', name: null, inchikey: null })
    wrapper.vm.show({ currentTarget: null })
    await flushPromises()

    expect(wrapper.find('#add-compound-formula').element.value).toBe('C7H8')
    expect(wrapper.find('#add-compound-name').element.value).toBe('')
    expect(wrapper.find('#add-compound-inchikey').exists()).toBe(false)
  })

  it("offers the batch's collections but the list-backed, whose membership is the list's", async () => {
    const wrapper = await fromRow({ formula: 'C6H6' })

    expect(get).toHaveBeenCalledWith('/sample/batches/b1/targets', expect.anything())
    expect(wrapper.findAll('option').map((option) => option.text())).toEqual(['Targets', 'Other'])
  })

  it('creates the compound with its InChIKey in the collection picked, keeping its compounds', async () => {
    const wrapper = await fromRow({ formula: 'C6H6', name: 'Benzene', inchikey: KEY })
    await wrapper.find('#add-compound-collection').setValue('col3')
    await flushPromises()

    await addButton(wrapper).trigger('click')
    await flushPromises()

    const [sent] = update.mock.calls[0]
    expect(sent.target_collection_id).toBe('col3')
    expect(sent.target_compound_ids).toEqual(['kept'])
    expect(sent.target_compounds_create).toEqual([
      { target_compound_formula: 'C6H6', target_compound_name: 'Benzene', inchikey: KEY }
    ])
  })

  it('adds the stored compound of the InChIKey, not an isomer of the formula', async () => {
    compounds.push(
      {
        target_compound_id: 'isomer',
        target_compound_formula: 'C6H6',
        target_compound_name: 'Fulvene',
        inchikey: ISOMER_KEY
      },
      {
        target_compound_id: 'benzene',
        target_compound_formula: 'C6H6',
        target_compound_name: 'Benzene',
        inchikey: KEY
      }
    )
    const wrapper = await fromRow({ formula: 'C6H6', name: null, inchikey: KEY })
    // The compound found keeps its own name, not the isomer's.
    expect(wrapper.find('#add-compound-name').element.value).toBe('Benzene')

    await addButton(wrapper).trigger('click')
    await flushPromises()

    const [sent] = update.mock.calls[0]
    expect(sent.target_compound_ids).toEqual(['kept', 'benzene'])
    expect(sent.target_compounds_create).toBeUndefined()
  })

  it('creates a new compound when only an isomer of the formula is stored', async () => {
    compounds.push({
      target_compound_id: 'isomer',
      target_compound_formula: 'C6H6',
      target_compound_name: 'Fulvene',
      inchikey: ISOMER_KEY
    })
    const wrapper = await fromRow({ formula: 'C6H6', name: 'Benzene', inchikey: KEY })

    expect(wrapper.find('#add-compound-name').element.value).toBe('Benzene')
    await addButton(wrapper).trigger('click')
    await flushPromises()

    const [sent] = update.mock.calls[0]
    expect(sent.target_compound_ids).toEqual(['kept'])
    expect(sent.target_compounds_create).toEqual([
      { target_compound_formula: 'C6H6', target_compound_name: 'Benzene', inchikey: KEY }
    ])
  })

  it('adds nothing while the batch offers no collection to add to', async () => {
    get.mockResolvedValue({ target_collections: [listBacked] })
    const wrapper = open({ trigger: false, batchId: 'b1', formula: 'C6H6' })
    wrapper.vm.show({ currentTarget: null })
    await flushPromises()

    expect(wrapper.findAll('option')).toHaveLength(0)
    expect(addButton(wrapper).attributes('disabled')).toBeDefined()
  })

  it('creates the compound with its key beside a keyless one of the formula under another name', async () => {
    compounds.push({
      target_compound_id: 'keyless',
      target_compound_formula: 'C6H6',
      target_compound_name: 'Some mixture'
    })
    const wrapper = await fromRow({ formula: 'C6H6', name: 'Benzene', inchikey: KEY })

    await addButton(wrapper).trigger('click')
    await flushPromises()

    const [sent] = update.mock.calls[0]
    expect(sent.target_compound_ids).toEqual(['kept'])
    expect(sent.target_compounds_create).toEqual([
      { target_compound_formula: 'C6H6', target_compound_name: 'Benzene', inchikey: KEY }
    ])
  })

  it('adds a keyless compound of the same name and formula, as the backend would reuse it', async () => {
    compounds.push({
      target_compound_id: 'keyless',
      target_compound_formula: 'C6H6',
      target_compound_name: 'benzene'
    })
    const wrapper = await fromRow({ formula: 'C6H6', name: 'Benzene', inchikey: KEY })

    await addButton(wrapper).trigger('click')
    await flushPromises()

    const [sent] = update.mock.calls[0]
    expect(sent.target_compound_ids).toEqual(['kept', 'keyless'])
    expect(sent.target_compounds_create).toBeUndefined()
  })

  it('picks the collection open in the match tables first', async () => {
    matchCollection.focused = { target_collection_id: 'col3' }
    const wrapper = await fromRow({ formula: 'C6H6' })

    expect(wrapper.find('#add-compound-collection').element.value).toBe('col3')
    expect(read).toHaveBeenCalledWith('col3')
  })

  it('asks first when the collection picked is used in several batches', async () => {
    const wrapper = await fromRow({ formula: 'C6H6' }, 3)

    await addButton(wrapper).trigger('click')
    await flushPromises()

    expect(update).not.toHaveBeenCalled()
    expect(confirmRequire).toHaveBeenCalledWith(
      expect.objectContaining({ header: 'Add compound to 3 batches' })
    )
  })
})
