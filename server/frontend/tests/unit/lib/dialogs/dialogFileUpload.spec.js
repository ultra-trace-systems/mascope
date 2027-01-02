import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick, reactive } from 'vue'

import PrimeVue from 'primevue/config'

// The dialog for files the upload refused. It asks for what their names lack
// - an instrument, an ionization mode token - and hands the renamed files back.
// Whether a name needs a token depends on the server, whose answer can arrive
// after the drop: a file refused for want of one is then fine as it is, and
// must still be uploaded rather than dropped.

const mocks = vi.hoisted(() => ({ app: null, server: null }))

vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/stores/data/modules/instrument', () => ({
  useInstrument: () => ({ typeOf: (name) => (name === 'Orbi-1' ? 'orbi' : null) })
}))
vi.mock('@/stores/server', () => ({
  TOKENLESS_UPLOADS: 'files_uploads_without_ionization_token'
}))

import DialogFileUpload from '@/lib/dialogs/DialogFileUpload.vue'

const passthrough = (name) => ({
  name,
  props: ['visible', 'label', 'disabled', 'modelValue', 'options'],
  emits: ['click', 'update:modelValue', 'update:visible'],
  template: '<div><slot /><slot name="footer" /></div>'
})
const stubs = Object.fromEntries(
  [
    'Dialog',
    'Button',
    'Checkbox',
    'Select',
    'MultiSelect',
    'FloatLabel',
    'Message',
    'DialogIonizationOp'
  ].map((name) => [name, passthrough(name)])
)

const file = (name) => ({ id: name, name, type: 'application/octet-stream', data: {} })

const mountDialog = (files) =>
  mount(DialogFileUpload, {
    props: { files, active: true },
    global: { plugins: [PrimeVue], stubs }
  })

const button = (wrapper, label) =>
  wrapper.findAllComponents({ name: 'Button' }).find((b) => b.props('label') === label)

describe('DialogFileUpload', () => {
  beforeEach(() => {
    mocks.server = reactive({ tokenless: false })
    mocks.app = {
      data: {
        ionization: {
          mode: { list: [{ ionization_mode_name: 'Nitrate', ionization_mode_token: 'NO3' }] }
        },
        instrument: { list: [{ instrument: 'Orbi-1', type: 'orbi' }] }
      },
      uppy: { clearInvalid: vi.fn() },
      server: {
        can: (name) => mocks.server.tokenless && name === 'files_uploads_without_ionization_token'
      }
    }
  })

  it('asks for a token while the server needs one', () => {
    const wrapper = mountDialog([file('Orbi-1_a.raw')])

    expect(wrapper.text()).toContain('Files missing ionization mode')
    expect(wrapper.text()).not.toContain('Ready to upload')
  })

  it('uploads a file the server turned out to accept, as it is', async () => {
    const wrapper = mountDialog([file('Orbi-1_a.raw')])

    mocks.server.tokenless = true
    await nextTick()
    expect(wrapper.text()).toContain('Ready to upload')
    await button(wrapper, 'Save').vm.$emit('click')

    const [[uploaded]] = wrapper.emitted('upload')
    expect(uploaded.map(({ name }) => name)).toEqual(['Orbi-1_a.raw'])
    expect(mocks.app.uppy.clearInvalid).toHaveBeenCalled()
  })

  describe('a file whose name places no instrument', () => {
    // The chosen instrument is reported with the upload rather than written
    // into the file name, so the name need not say which instrument - or
    // which class - the file belongs to.
    beforeEach(() => {
      mocks.server.tokenless = true
    })

    const chooseInstrument = async (wrapper, name) => {
      await wrapper.findComponent({ name: 'Select' }).vm.$emit('update:modelValue', name)
      await nextTick()
    }

    it('reports the chosen instrument and leaves the name alone', async () => {
      const wrapper = mountDialog([file('ambient_a.raw')])
      await chooseInstrument(wrapper, 'Orbi-1')

      expect(button(wrapper, 'Save').props('disabled')).toBe(false)
      await button(wrapper, 'Save').vm.$emit('click')

      const [[uploaded]] = wrapper.emitted('upload')
      expect(uploaded).toHaveLength(1)
      expect(uploaded[0].name).toBe('ambient_a.raw')
      expect(uploaded[0].meta.instrument).toBe('Orbi-1')
    })

    it('says an .h5 file can be a Tofwerk TOF or an Ionicon PTR-TOF', async () => {
      // IoniTOF's own file names start with no instrument.
      const wrapper = mountDialog([file('Data_14_05_33.h5')])
      expect(wrapper.text()).toContain('.h5 files (Tofwerk TOF or Ionicon PTR-TOF)')
      await chooseInstrument(wrapper, 'PTR-Lab2')
      await wrapper.findComponent({ name: 'Checkbox' }).vm.$emit('update:modelValue', true)
      await nextTick()
      await button(wrapper, 'Save').vm.$emit('click')

      const [[uploaded]] = wrapper.emitted('upload')
      expect(uploaded[0].name).toBe('Data_14_05_33.h5')
      expect(uploaded[0].meta.instrument).toBe('PTR-Lab2')
    })

    it('has a name the server does not know confirmed first', async () => {
      const wrapper = mountDialog([file('ambient_a.raw')])
      await chooseInstrument(wrapper, 'Lab-2')

      expect(wrapper.text()).toContain('Lab-2')
      expect(wrapper.text()).toContain('creates it')
      expect(button(wrapper, 'Save').props('disabled')).toBe(true)

      await wrapper.findComponent({ name: 'Checkbox' }).vm.$emit('update:modelValue', true)
      await nextTick()
      expect(button(wrapper, 'Save').props('disabled')).toBe(false)
    })

    it('asks nothing more for an instrument the server already has', async () => {
      const wrapper = mountDialog([file('ambient_a.raw')])
      await chooseInstrument(wrapper, 'Orbi-1')

      expect(wrapper.findComponent({ name: 'Checkbox' }).exists()).toBe(false)
    })

    it('refuses a name the server would reject', async () => {
      const wrapper = mountDialog([file('ambient_a.raw')])
      await chooseInstrument(wrapper, 'Lab_2')

      expect(button(wrapper, 'Save').props('disabled')).toBe(true)
    })
  })
})
