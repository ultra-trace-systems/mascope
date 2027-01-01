import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { reactive } from 'vue'
import PrimeVue from 'primevue/config'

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
function mountCell(fieldKey, { writable = true, sample = SAMPLE, type } = {}) {
  mocks.metadata.canWrite = vi.fn(() => writable)
  return mount(MetadataCell, {
    props: { sample, fieldKey, ...(type ? { type } : {}) },
    global: {
      directives: { tooltip: () => {} },
      stubs: { InputText: InputTextStub }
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

  it('opens on a double click too, ready to type in', async () => {
    const wrapper = mountCell('depth')
    document.body.appendChild(wrapper.element)
    await wrapper.find('.metadata-cell').trigger('dblclick')
    expect(wrapper.find('.editor').exists()).toBe(true)
    expect(document.activeElement).toBe(wrapper.find('.editor').element)
    wrapper.element.remove()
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

    // Leaving the field keeps both: the input and why it was refused.
    wrapper.findComponent(InputTextStub).vm.$emit('blur')
    await flushPromises()
    expect(wrapper.find('.editor').element.value).toBe('deep')
    expect(wrapper.vm.problem).toBe('Depth takes a number.')
  })

  it('stays open when the request fails', async () => {
    mocks.metadata.write = vi.fn(async () => {
      throw new Error('offline')
    })
    const wrapper = mountCell('site')
    await wrapper.find('.metadata-edit').trigger('click')
    await wrapper.find('.editor').setValue('Station 2')
    await wrapper.vm.save()
    await flushPromises()
    expect(wrapper.find('.editor').element.value).toBe('Station 2')
  })

  it('keeps its keys from the table, where Ctrl+A selects every sample', async () => {
    const onKeydown = vi.fn()
    const wrapper = mount(
      {
        components: { MetadataCell },
        template:
          '<div @keydown="onKeydown"><MetadataCell :sample="sample" fieldKey="site" /></div>',
        setup: () => ({ onKeydown, sample: SAMPLE })
      },
      { global: { directives: { tooltip: () => {} }, stubs: { InputText: InputTextStub } } }
    )
    await wrapper.find('.metadata-edit').trigger('click')
    await wrapper.find('.editor').trigger('keydown', { key: 'a', ctrlKey: true })
    expect(onKeydown).not.toHaveBeenCalled()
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

// The pickers are PrimeVue's own here: they stop Escape themselves, and say
// when their list closes, which a stub would only claim.
describe('a picker', () => {
  let wrapper
  let outside

  beforeEach(() => {
    outside = document.createElement('button')
    document.body.appendChild(outside)
  })
  afterEach(() => {
    wrapper?.unmount()
    document.body.innerHTML = ''
  })

  const list = () => document.querySelector('[role="listbox"]')
  const option = (label) =>
    [...document.querySelectorAll('[role="option"]')].find((el) => el.textContent.trim() === label)
  // A Select takes an option as the mouse goes down on it.
  const choose = (label) =>
    option(label).dispatchEvent(new MouseEvent('mousedown', { bubbles: true, button: 0 }))
  const editorOpen = () => wrapper.find('[role="combobox"]').exists()

  function mountPicker(fieldKey, sample = SAMPLE) {
    wrapper = mount(MetadataCell, {
      attachTo: document.body,
      props: { sample, fieldKey },
      global: {
        plugins: [PrimeVue],
        directives: { tooltip: () => {} },
        // The list tells the picker it is open from its transition's hooks.
        stubs: { transition: false }
      }
    })
  }
  async function openPicker() {
    await wrapper.find('.metadata-edit').trigger('click')
    await vi.waitFor(() => expect(list()).not.toBeNull())
    // A click elsewhere is heard once the list has opened in full.
    const picker = wrapper.findComponent({ name: fieldPicker() })
    await vi.waitFor(() => expect(picker.emitted('show')).toBeTruthy())
  }
  const fieldPicker = () => (wrapper.props('fieldKey') === 'env' ? 'MultiSelect' : 'Select')
  function pressEscape() {
    const event = new KeyboardEvent('keydown', {
      key: 'Escape',
      code: 'Escape',
      bubbles: true,
      cancelable: true
    })
    document.activeElement.dispatchEvent(event)
  }
  // Past the picker's own timeout for closing its list.
  const settle = async () => {
    await new Promise((resolve) => setTimeout(resolve, 20))
    await flushPromises()
  }

  describe.each([
    ['of one value', 'kind'],
    ['of tags', 'env']
  ])('%s', (_, fieldKey) => {
    it('opens its list with the editor, and takes the focus without scrolling', async () => {
      const focus = vi.spyOn(HTMLElement.prototype, 'focus')
      mountPicker(fieldKey)
      await openPicker()
      expect(wrapper.element.contains(document.activeElement)).toBe(true)
      expect(document.activeElement.getAttribute('role')).toBe('combobox')
      expect(focus.mock.calls[0]).toEqual([{ preventScroll: true }])
      focus.mockRestore()
    })

    it('closes without writing on Escape, which goes no further', async () => {
      const heard = vi.fn()
      document.body.addEventListener('keydown', heard)
      mountPicker(fieldKey)
      await openPicker()
      pressEscape()
      await settle()
      expect(editorOpen()).toBe(false)
      expect(mocks.metadata.write).not.toHaveBeenCalled()
      expect(heard).not.toHaveBeenCalled()

      // Closed, it leaves the key to the page again.
      pressEscape()
      expect(heard).toHaveBeenCalledTimes(1)
      document.body.removeEventListener('keydown', heard)
    })

    it('closes on Escape with the focus elsewhere, and keeps the key', async () => {
      const heard = vi.fn()
      document.body.addEventListener('keydown', heard)
      mountPicker(fieldKey)
      await openPicker()
      document.activeElement.blur()
      pressEscape()
      await settle()
      expect(editorOpen()).toBe(false)
      expect(heard).not.toHaveBeenCalled()
      document.body.removeEventListener('keydown', heard)
    })

    it('hears other keys and lets them through', async () => {
      const heard = vi.fn()
      mountPicker(fieldKey)
      await openPicker()
      document.activeElement.addEventListener('keydown', heard)
      document.activeElement.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'ArrowDown', code: 'ArrowDown', bubbles: true })
      )
      await settle()
      expect(heard).toHaveBeenCalledTimes(1)
      expect(editorOpen()).toBe(true)
    })

    it('closes without writing on a click elsewhere', async () => {
      mountPicker(fieldKey)
      await openPicker()
      outside.click()
      await settle()
      expect(editorOpen()).toBe(false)
      expect(mocks.metadata.write).not.toHaveBeenCalled()
    })

    it('leaves Escape to the page when its row goes away', async () => {
      const heard = vi.fn()
      document.body.addEventListener('keydown', heard)
      mountPicker(fieldKey)
      await openPicker()
      wrapper.unmount()
      wrapper = null
      outside.focus()
      pressEscape()
      expect(heard).toHaveBeenCalledTimes(1)
      document.body.removeEventListener('keydown', heard)
    })
  })

  it('of one value writes on the choice, and stays until it is written', async () => {
    let written
    mocks.metadata.write = vi.fn(() => new Promise((resolve) => (written = resolve)))
    mountPicker('kind')
    await openPicker()
    choose('blank')
    await settle()
    expect(mocks.metadata.write).toHaveBeenCalledTimes(1)
    expect(mocks.metadata.write).toHaveBeenCalledWith(SAMPLE, FIELDS[3], 'blank')
    expect(editorOpen()).toBe(true)
    written(null)
    await flushPromises()
    expect(editorOpen()).toBe(false)
  })

  it('of tags writes when its list closes', async () => {
    mountPicker('env')
    await openPicker()
    option('coast').click()
    await settle()
    expect(mocks.metadata.write).not.toHaveBeenCalled()
    outside.click()
    await settle()
    expect(mocks.metadata.write).toHaveBeenCalledTimes(1)
    expect(mocks.metadata.write).toHaveBeenCalledWith(SAMPLE, FIELDS[4], ['forest', 'coast'])
    expect(editorOpen()).toBe(false)
  })

  it('of tags leaves them as they were when Escape follows a pick', async () => {
    mountPicker('env')
    await openPicker()
    option('coast').click()
    await settle()
    pressEscape()
    await settle()
    expect(editorOpen()).toBe(false)
    expect(mocks.metadata.write).not.toHaveBeenCalled()

    // The next time, it starts from the sample's value.
    await openPicker()
    option('coast').click()
    outside.click()
    await settle()
    expect(mocks.metadata.write).toHaveBeenCalledWith(SAMPLE, FIELDS[4], ['forest', 'coast'])
  })

  it('closes when the request fails, its list being closed by then', async () => {
    let fail
    mocks.metadata.write = vi.fn(() => new Promise((_, reject) => (fail = reject)))
    mountPicker('kind')
    await openPicker()
    choose('sample')
    await settle()
    expect(editorOpen()).toBe(true)
    fail(new Error('offline'))
    await flushPromises()
    expect(mocks.metadata.write).toHaveBeenCalledTimes(1)
    expect(editorOpen()).toBe(false)
  })
})
