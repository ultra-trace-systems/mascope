import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

import PrimeVue from 'primevue/config'

// The rename request is the whole subject here: the backend refuses a name the
// workspace already uses with a 409, and the dialog used to fire the request
// without awaiting it - so it closed as if the rename had gone through.
const dataset = vi.hoisted(() => ({
  create: vi.fn(),
  update: vi.fn(),
  delete: vi.fn(),
  focusWhenPresent: vi.fn()
}))

vi.mock('@/stores', () => ({
  useApp: () => ({
    data: {
      dataset: { focused: null, ...dataset }
    }
  })
}))

// The context selector loads the server's presets through the API; its own
// spec covers that, and here it only has to hand the dialog a value.
vi.mock('@/lib/dialogs/ChemistryContextSelect.vue', () => ({
  default: {
    name: 'ChemistryContextSelect',
    props: ['modelValue', 'id', 'owner', 'disabled'],
    emits: ['update:modelValue'],
    template: '<div />'
  }
}))

import DialogDatasetOp from '@/lib/dialogs/DialogDatasetOp.vue'

// Only the dialog's own logic is under test; PrimeVue's pieces are reduced to
// passthroughs that still render their default slot and forward clicks.
// The metadata section is stubbed the same way: its own spec covers it, and
// here it only has to hand the dialog a form.
const PRIMEVUE = ['Dialog', 'FloatLabel', 'InputText', 'Textarea', 'Button']
const stubs = Object.fromEntries(
  [...PRIMEVUE, 'DatasetMetadataSection'].map((name) => [
    name,
    {
      name,
      props: ['modelValue', 'visible', 'label', 'disabled'],
      emits: ['update:modelValue', 'update:visible'],
      template: '<div><slot /><slot name="footer" /></div>'
    }
  ])
)

const DATASET = {
  dataset_id: 'ds-1',
  dataset_name: 'Winter run',
  dataset_description: 'Original description',
  license: 'CC-BY-4.0',
  authors: [{ name: 'Author One', orcid: null, affiliation: 'Lab A' }],
  keywords: ['aerosol'],
  related_identifiers: null,
  funding: null
}

const section = (wrapper) => wrapper.findComponent({ name: 'DatasetMetadataSection' })
const contextSelect = (wrapper) => wrapper.findComponent({ name: 'ChemistryContextSelect' })

async function openEditDialog() {
  const wrapper = mount(DialogDatasetOp, {
    props: { action: null, dataset: DATASET },
    global: { plugins: [PrimeVue], stubs }
  })
  // visible (and init()) are driven by the action watcher, so set it after mount.
  await wrapper.setProps({ action: 'edit' })
  await flushPromises()
  return wrapper
}

const saveButton = (wrapper) =>
  wrapper.findAllComponents({ name: 'Button' }).find((c) => c.props('label') === 'Save')

// The dialog closes by writing null to its `action` model.
const closed = (wrapper) =>
  (wrapper.emitted('update:action') ?? []).some(([value]) => value === null)

describe('DialogDatasetOp', () => {
  beforeEach(() => {
    dataset.update.mockReset()
    dataset.create.mockReset()
  })

  it('stays open when the rename is refused', async () => {
    dataset.update.mockRejectedValue(new Error('A dataset named X already exists'))
    const wrapper = await openEditDialog()

    await saveButton(wrapper).trigger('click')
    await flushPromises()

    expect(dataset.update).toHaveBeenCalledOnce()
    expect(closed(wrapper), 'dialog closed on a failed rename').toBe(false)
  })

  it('closes once the rename succeeds', async () => {
    dataset.update.mockResolvedValue({ data: DATASET })
    const wrapper = await openEditDialog()

    await saveButton(wrapper).trigger('click')
    await flushPromises()

    expect(dataset.update).toHaveBeenCalledOnce()
    expect(closed(wrapper)).toBe(true)
  })

  // The new dataset reaches the list through a socket creation event, which
  // resolves no lazy focus, so the dialog has to ask for it to be opened once
  // it is there.
  it('opens the dataset it created', async () => {
    dataset.create.mockResolvedValue({ data: { dataset_id: 'ds-new' } })
    const wrapper = mount(DialogDatasetOp, {
      props: { action: null },
      global: { plugins: [PrimeVue], stubs }
    })
    await wrapper.setProps({ action: 'create' })
    await flushPromises()
    await wrapper
      .findAllComponents({ name: 'InputText' })[0]
      .vm.$emit('update:modelValue', 'Spring run')
    await flushPromises()

    const create = wrapper
      .findAllComponents({ name: 'Button' })
      .find((c) => c.props('label') === 'Create')
    await create.trigger('click')
    await flushPromises()

    expect(dataset.create).toHaveBeenCalledWith(
      expect.objectContaining({ dataset_name: 'Spring run' })
    )
    expect(dataset.focusWhenPresent).toHaveBeenCalledWith({ dataset_id: 'ds-new' })
    expect(closed(wrapper)).toBe(true)
  })

  it('saves the metadata as it stands, clearing what was emptied', async () => {
    dataset.update.mockResolvedValue({ data: DATASET })
    const wrapper = await openEditDialog()

    const form = section(wrapper).props('modelValue')
    expect(form.license).toBe('CC-BY-4.0')
    await section(wrapper).vm.$emit('update:modelValue', {
      ...form,
      license: '',
      keywords: [...form.keywords, 'CI-MS']
    })
    await saveButton(wrapper).trigger('click')
    await flushPromises()

    expect(dataset.update).toHaveBeenCalledWith({
      dataset_id: 'ds-1',
      dataset_name: 'Winter run',
      dataset_description: 'Original description',
      license: null,
      authors: [{ name: 'Author One', orcid: null, affiliation: 'Lab A' }],
      keywords: ['aerosol', 'CI-MS'],
      related_identifiers: null,
      funding: null,
      chemistry_context: null
    })
  })

  // Step 3.6: a dataset names the chemistry context its samples were drawn
  // from, which a peak assignment run on Auto takes.
  it('shows the context the dataset names and saves a changed one', async () => {
    dataset.update.mockResolvedValue({ data: DATASET })
    const wrapper = mount(DialogDatasetOp, {
      props: { action: null, dataset: { ...DATASET, chemistry_context: 'chamber' } },
      global: { plugins: [PrimeVue], stubs }
    })
    await wrapper.setProps({ action: 'edit' })
    await flushPromises()

    expect(contextSelect(wrapper).props('modelValue')).toBe('chamber')
    await contextSelect(wrapper).vm.$emit('update:modelValue', 'indoor-air')
    await saveButton(wrapper).trigger('click')
    await flushPromises()

    expect(dataset.update.mock.calls[0][0].chemistry_context).toBe('indoor-air')
  })

  it('clears the context when it is set back to none', async () => {
    dataset.update.mockResolvedValue({ data: DATASET })
    const wrapper = mount(DialogDatasetOp, {
      props: { action: null, dataset: { ...DATASET, chemistry_context: 'chamber' } },
      global: { plugins: [PrimeVue], stubs }
    })
    await wrapper.setProps({ action: 'edit' })
    await flushPromises()

    await contextSelect(wrapper).vm.$emit('update:modelValue', null)
    await saveButton(wrapper).trigger('click')
    await flushPromises()

    expect(dataset.update.mock.calls[0][0]).toHaveProperty('chemistry_context', null)
  })

  it('leaves the name out when it saves an acquisition dataset', async () => {
    dataset.update.mockResolvedValue({ data: DATASET })
    const wrapper = mount(DialogDatasetOp, {
      props: { action: null, dataset: { ...DATASET, dataset_type: 'ACQUISITION' } },
      global: { plugins: [PrimeVue], stubs }
    })
    await wrapper.setProps({ action: 'edit' })
    await flushPromises()

    await saveButton(wrapper).trigger('click')
    await flushPromises()

    const sent = dataset.update.mock.calls[0][0]
    expect(sent).not.toHaveProperty('dataset_name')
    expect(sent.license).toBe('CC-BY-4.0')
    expect(closed(wrapper)).toBe(true)
  })

  it('holds the save back while an ORCID is malformed', async () => {
    const wrapper = await openEditDialog()
    const form = section(wrapper).props('modelValue')

    await section(wrapper).vm.$emit('update:modelValue', {
      ...form,
      authors: [{ name: 'Author One', orcid: '1234', affiliation: '' }]
    })
    expect(saveButton(wrapper).props('disabled')).toBe(true)
  })

  it('creates a dataset with the metadata filled in', async () => {
    dataset.create.mockResolvedValue({ data: { dataset_id: 'ds-new' } })
    const wrapper = mount(DialogDatasetOp, {
      props: { action: null },
      global: { plugins: [PrimeVue], stubs }
    })
    await wrapper.setProps({ action: 'create' })
    await flushPromises()
    await wrapper
      .findAllComponents({ name: 'InputText' })[0]
      .vm.$emit('update:modelValue', 'Spring run')
    await section(wrapper).vm.$emit('update:modelValue', {
      ...section(wrapper).props('modelValue'),
      license: 'CC0-1.0',
      funding: [{ funder: 'Funder A', award: '' }]
    })

    const create = wrapper
      .findAllComponents({ name: 'Button' })
      .find((c) => c.props('label') === 'Create')
    await create.trigger('click')
    await flushPromises()

    expect(dataset.create).toHaveBeenCalledWith(
      expect.objectContaining({
        dataset_name: 'Spring run',
        license: 'CC0-1.0',
        authors: null,
        funding: [{ funder: 'Funder A', award: null }],
        chemistry_context: null
      })
    )
  })

  it('creates a dataset with the context it names', async () => {
    dataset.create.mockResolvedValue({ data: { dataset_id: 'ds-new' } })
    const wrapper = mount(DialogDatasetOp, {
      props: { action: null },
      global: { plugins: [PrimeVue], stubs }
    })
    await wrapper.setProps({ action: 'create' })
    await flushPromises()
    expect(contextSelect(wrapper).props('modelValue')).toBe(null)
    await wrapper
      .findAllComponents({ name: 'InputText' })[0]
      .vm.$emit('update:modelValue', 'Chamber run')
    await contextSelect(wrapper).vm.$emit('update:modelValue', 'chamber')

    const create = wrapper
      .findAllComponents({ name: 'Button' })
      .find((c) => c.props('label') === 'Create')
    await create.trigger('click')
    await flushPromises()

    expect(dataset.create.mock.calls[0][0].chemistry_context).toBe('chamber')
  })
})

// One dialog grammar (MAS-156): the dialog is a BaseFormDialog whose primary
// verb names the action, and a disabled primary says why.
describe('DialogDatasetOp footer', () => {
  const formDialog = (wrapper) => wrapper.findComponent({ name: 'BaseFormDialog' })

  async function openOn(action) {
    const wrapper = mount(DialogDatasetOp, {
      props: { action: null, dataset: DATASET },
      global: { plugins: [PrimeVue], stubs }
    })
    await wrapper.setProps({ action })
    await flushPromises()
    return wrapper
  }

  it('creates with Create, edits with Save and deletes with a danger Delete', async () => {
    const create = formDialog(await openOn('create'))
    expect(create.props('header')).toBe('Create dataset')
    expect(create.props('verb')).toBe('Create')
    expect(create.props('danger')).toBe(false)

    const edit = formDialog(await openOn('edit'))
    expect(edit.props('verb')).toBe('Save')
    expect(edit.props('danger')).toBe(false)

    const remove = formDialog(await openOn('delete'))
    expect(remove.props('verb')).toBe('Delete')
    expect(remove.props('danger')).toBe(true)
  })

  it('opens as a modal', async () => {
    expect(formDialog(await openOn('create')).attributes('modal')).toBeDefined()
  })

  it('says a new dataset needs a name, until it has one', async () => {
    const wrapper = await openOn('create')
    expect(formDialog(wrapper).props('disabled')).toBe(true)
    expect(formDialog(wrapper).props('disabledReason')).toBe('Name the dataset first')

    await wrapper
      .findAllComponents({ name: 'InputText' })[0]
      .vm.$emit('update:modelValue', 'Spring run')
    expect(formDialog(wrapper).props('disabled')).toBe(false)
    expect(formDialog(wrapper).props('disabledReason')).toBe(null)
  })

  it('says the metadata needs correcting when it does not hold', async () => {
    const wrapper = await openOn('edit')
    const form = section(wrapper).props('modelValue')
    await section(wrapper).vm.$emit('update:modelValue', {
      ...form,
      authors: [{ name: 'Author One', orcid: 'not an orcid', affiliation: '' }]
    })

    expect(formDialog(wrapper).props('disabled')).toBe(true)
    expect(formDialog(wrapper).props('disabledReason')).toBe('Correct the metadata fields first')
  })
})
