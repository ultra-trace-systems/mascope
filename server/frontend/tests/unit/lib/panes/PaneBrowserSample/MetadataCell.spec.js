import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { reactive } from 'vue'

// A shared acquisition metadata cell: the sample's effective value of one
// registry field, typed, and an editor only for someone who may write the
// sample's file, on a field that is not retired.

const mocks = vi.hoisted(() => ({ app: null, metadata: null }))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/lib/panes/PaneBrowserSample/stores', () => ({
  useAcquisitionMetadata: () => mocks.metadata
}))

import MetadataCell from '@/lib/panes/PaneBrowserSample/MetadataCell.vue'

const FIELDS = [
  { key: 'site', label: 'Site', type: 'text' },
  { key: 'depth', label: 'Depth', type: 'number' },
  { key: 'sampled', label: 'Sampled', type: 'datetime' },
  { key: 'kind', label: 'Kind', type: 'enum', allowed_values: ['sample', 'blank'] },
  { key: 'env', label: 'Environment', type: 'tags', allowed_values: ['forest', 'coast'] },
  { key: 'old', label: 'Old', type: 'text', retired: true }
]

const SAMPLE = {
  sample_item_id: 's-1',
  sample_file_id: 'f-1',
  acquisition_metadata: {
    site: 'Station 1',
    depth: 2.5,
    sampled: '2026-06-01T09:00:00+00:00',
    env: ['forest'],
    old: 'kept'
  }
}

const InputTextStub = {
  props: ['modelValue', 'placeholder', 'invalid'],
  emits: ['update:modelValue', 'keydown', 'blur'],
  template:
    '<input class="editor" :value="modelValue" :placeholder="placeholder" :data-invalid="invalid"' +
    ' @input="$emit(\'update:modelValue\', $event.target.value)" />'
}
const SelectStub = {
  props: ['modelValue', 'options'],
  emits: ['update:modelValue', 'change'],
  template: '<div class="select">{{ options.join("|") }}</div>'
}
const MultiSelectStub = {
  props: ['modelValue', 'options'],
  emits: ['update:modelValue', 'show', 'hide'],
  template: '<div class="multiselect">{{ options.join("|") }}</div>'
}

function mountCell(fieldKey, { writable = true, sample = SAMPLE, type } = {}) {
  mocks.metadata.canWrite = vi.fn(() => writable)
  return mount(MetadataCell, {
    props: { sample, fieldKey, ...(type ? { type } : {}) },
    global: {
      directives: { tooltip: () => {} },
      stubs: { InputText: InputTextStub, Select: SelectStub, MultiSelect: MultiSelectStub }
    }
  })
}

beforeEach(() => {
  mocks.app = reactive({ data: { metadataField: { list: FIELDS } } })
  mocks.metadata = { canWrite: vi.fn(() => true), write: vi.fn(async () => null) }
})

describe('the value', () => {
  it('is shown as its type reads', () => {
    expect(mountCell('site').find('.metadata-value').text()).toBe('Station 1')
    expect(mountCell('depth').find('.metadata-value').text()).toBe('2.5')
    expect(mountCell('sampled').find('.metadata-value').text()).toBe('2026-06-01 09:00 UTC')
    expect(mountCell('env').find('.metadata-value').text()).toBe('forest')
    expect(mountCell('kind').find('.metadata-value').text()).toBe('')
  })

  it('of a key the registry lacks is shown as the column types it', () => {
    const sample = { ...SAMPLE, acquisition_metadata: { stray: ['a', 'b'] } }
    const wrapper = mountCell('stray', { sample, type: 'tags' })
    expect(wrapper.find('.metadata-value').text()).toBe('a, b')
    // No field, no editor.
    expect(wrapper.find('.metadata-edit').exists()).toBe(false)
  })
})

describe('the editor', () => {
  it('is offered to someone who may write the file', () => {
    const wrapper = mountCell('site')
    expect(mocks.metadata.canWrite).toHaveBeenCalledWith(SAMPLE)
    expect(wrapper.find('.metadata-edit').exists()).toBe(true)
  })

  it('is not offered to someone who may only read it', async () => {
    const wrapper = mountCell('site', { writable: false })
    expect(wrapper.find('.metadata-edit').exists()).toBe(false)
    await wrapper.find('.metadata-cell').trigger('dblclick')
    expect(wrapper.find('.editor').exists()).toBe(false)
  })

  it('is not offered on a retired field', async () => {
    const wrapper = mountCell('old')
    expect(wrapper.find('.metadata-value').text()).toBe('kept')
    expect(wrapper.find('.metadata-edit').exists()).toBe(false)
  })

  it('opens on the value, and Enter writes it on the file', async () => {
    const wrapper = mountCell('site')
    await wrapper.find('.metadata-edit').trigger('click')
    const input = wrapper.find('.editor')
    expect(input.element.value).toBe('Station 1')
    await input.setValue('Station 2')
    wrapper
      .findComponent(InputTextStub)
      .vm.$emit('keydown', new KeyboardEvent('keydown', { key: 'Enter' }))
    await flushPromises()
    expect(mocks.metadata.write).toHaveBeenCalledWith(SAMPLE, FIELDS[0], 'Station 2')
    expect(wrapper.find('.editor').exists()).toBe(false)
  })

  it('opens on a double click too', async () => {
    const wrapper = mountCell('depth')
    await wrapper.find('.metadata-cell').trigger('dblclick')
    expect(wrapper.find('.editor').exists()).toBe(true)
  })

  it('stays open and says why when the input is no value', async () => {
    mocks.metadata.write = vi.fn(async () => 'Depth takes a number.')
    const wrapper = mountCell('depth')
    await wrapper.find('.metadata-edit').trigger('click')
    await wrapper.find('.editor').setValue('deep')
    await wrapper.vm.save()
    await flushPromises()
    expect(wrapper.find('.editor').exists()).toBe(true)
    expect(wrapper.vm.problem).toBe('Depth takes a number.')
    expect(wrapper.find('.editor').attributes('data-invalid')).toBe('true')
  })

  it('closes without writing on Escape', async () => {
    const wrapper = mountCell('site')
    await wrapper.find('.metadata-edit').trigger('click')
    wrapper
      .findComponent(InputTextStub)
      .vm.$emit('keydown', new KeyboardEvent('keydown', { key: 'Escape' }))
    await flushPromises()
    expect(wrapper.find('.editor').exists()).toBe(false)
    expect(mocks.metadata.write).not.toHaveBeenCalled()
  })

  it('picks one of an enum, and writes on the choice', async () => {
    const wrapper = mountCell('kind')
    await wrapper.find('.metadata-edit').trigger('click')
    expect(wrapper.find('.select').text()).toBe('sample|blank')
    const select = wrapper.findComponent(SelectStub)
    await select.vm.$emit('update:modelValue', 'blank')
    await select.vm.$emit('change')
    await flushPromises()
    expect(mocks.metadata.write).toHaveBeenCalledWith(SAMPLE, FIELDS[3], 'blank')
  })

  it('picks tags of the allowed ones, and writes when the list closes', async () => {
    const wrapper = mountCell('env')
    await wrapper.find('.metadata-edit').trigger('click')
    const picker = wrapper.findComponent(MultiSelectStub)
    expect(picker.props('modelValue')).toEqual(['forest'])
    await picker.vm.$emit('update:modelValue', ['forest', 'coast'])
    await picker.vm.$emit('hide')
    await flushPromises()
    expect(mocks.metadata.write).toHaveBeenCalledWith(SAMPLE, FIELDS[4], ['forest', 'coast'])
  })

  it('writes nothing when Enter saves what it opened with', async () => {
    const wrapper = mountCell('site')
    await wrapper.find('.metadata-edit').trigger('click')
    wrapper
      .findComponent(InputTextStub)
      .vm.$emit('keydown', new KeyboardEvent('keydown', { key: 'Enter' }))
    await flushPromises()
    expect(mocks.metadata.write).not.toHaveBeenCalled()
    expect(wrapper.find('.editor').exists()).toBe(false)
  })

  it('keeps the sub-second part of a datetime it opened on and left alone', async () => {
    // The editor shows minutes; writing it back would drop the 250 ms.
    const sample = {
      ...SAMPLE,
      acquisition_metadata: { sampled: '2026-06-01T12:00:00.250+00:00' }
    }
    const wrapper = mountCell('sampled', { sample })
    await wrapper.find('.metadata-edit').trigger('click')
    expect(wrapper.find('.editor').element.value).toBe('2026-06-01 12:00')
    await wrapper.vm.save()
    await flushPromises()
    expect(mocks.metadata.write).not.toHaveBeenCalled()
    expect(wrapper.find('.editor').exists()).toBe(false)

    // An edit is written.
    await wrapper.find('.metadata-edit').trigger('click')
    await wrapper.find('.editor').setValue('2026-06-01 12:30')
    await wrapper.vm.save()
    await flushPromises()
    expect(mocks.metadata.write).toHaveBeenCalledWith(sample, FIELDS[2], '2026-06-01 12:30')
  })

  it('writes nothing when the tags list closes unchanged', async () => {
    const wrapper = mountCell('env')
    await wrapper.find('.metadata-edit').trigger('click')
    const picker = wrapper.findComponent(MultiSelectStub)
    await picker.vm.$emit('show')
    await picker.vm.$emit('hide')
    await flushPromises()
    expect(mocks.metadata.write).not.toHaveBeenCalled()
    expect(wrapper.find('.multiselect').exists()).toBe(false)
  })

  it('leaves the tags as they were when Escape closes the list', async () => {
    const wrapper = mountCell('env')
    await wrapper.find('.metadata-edit').trigger('click')
    const picker = wrapper.findComponent(MultiSelectStub)
    await picker.vm.$emit('show')
    await picker.vm.$emit('update:modelValue', ['forest', 'coast'])
    // The picker stops Escape where it lands, as PrimeVue's does.
    const target = document.createElement('input')
    target.addEventListener('keydown', (event) => event.stopPropagation())
    document.body.appendChild(target)
    target.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    target.remove()
    await picker.vm.$emit('hide')
    await flushPromises()
    expect(mocks.metadata.write).not.toHaveBeenCalled()
    expect(wrapper.find('.multiselect').exists()).toBe(false)

    // The next time, closing the list on a change writes it.
    await wrapper.find('.metadata-edit').trigger('click')
    const again = wrapper.findComponent(MultiSelectStub)
    await again.vm.$emit('show')
    await again.vm.$emit('update:modelValue', ['coast'])
    await again.vm.$emit('hide')
    await flushPromises()
    expect(mocks.metadata.write).toHaveBeenCalledWith(SAMPLE, FIELDS[4], ['coast'])
  })

  it('takes a date and time in UTC, as the cell shows it', async () => {
    const wrapper = mountCell('sampled')
    await wrapper.find('.metadata-edit').trigger('click')
    const input = wrapper.find('.editor')
    expect(input.element.value).toBe('2026-06-01 09:00')
    expect(input.attributes('placeholder')).toBe('YYYY-MM-DD HH:MM (UTC)')
  })

  it('closes without writing when it loses focus', async () => {
    const wrapper = mountCell('site')
    await wrapper.find('.metadata-edit').trigger('click')
    await wrapper.find('.editor').setValue('Station 2')
    wrapper.findComponent(InputTextStub).vm.$emit('blur')
    await flushPromises()
    expect(wrapper.find('.editor').exists()).toBe(false)
    expect(mocks.metadata.write).not.toHaveBeenCalled()
  })
})
