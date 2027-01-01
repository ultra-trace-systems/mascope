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
      uppy: { clearInvalid: vi.fn(), blockedReason: null, blockedReasonFor: () => null },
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

  describe('files the account may not upload', () => {
    const ROLE =
      'Uploading files of Orbi-1 needs the editor role in the workspace Acquisitions Orbi-1.'

    beforeEach(() => {
      mocks.server.tokenless = true
      mocks.app.uppy.blockedReasonFor = (name) => (name === 'Orbi-1' ? ROLE : null)
    })

    it('tells a guest why, and offers nothing to send', () => {
      mocks.app.uppy.blockedReason = 'Guests cannot upload files.'
      const wrapper = mountDialog([file('Orbi-1_a.raw'), file('ambient_b.raw')])

      expect(wrapper.text()).toContain('Guests cannot upload files.')
      expect(wrapper.text()).toContain('ambient_b.raw')
      expect(wrapper.text()).not.toContain('Invalid OrbiTrap Files')
      expect(button(wrapper, 'Save')).toBeUndefined()
      expect(button(wrapper, 'Close')).toBeDefined()
    })

    it('names the role an instrument named by the file asks for', () => {
      mocks.server.tokenless = false
      const wrapper = mountDialog([file('Orbi-1_a.raw')])

      expect(wrapper.text()).toContain(ROLE)
      expect(wrapper.text()).not.toContain('Files missing ionization mode')
      expect(button(wrapper, 'Save')).toBeUndefined()
    })

    it('asks for the instrument of a file whose name places none', () => {
      // What a guest who edits one instrument is told of any other name.
      mocks.app.uppy.blockedReasonFor = (name) => (name === 'ambient' ? 'only an editor' : null)
      const wrapper = mountDialog([file('ambient_b.raw')])

      expect(wrapper.text()).toContain('Invalid OrbiTrap Files')
      expect(wrapper.text()).not.toContain('Files you cannot upload')
    })

    it('sends the other files without them', async () => {
      const wrapper = mountDialog([file('Orbi-1_a.raw'), file('ambient_b.raw')])
      await wrapper.findComponent({ name: 'Select' }).vm.$emit('update:modelValue', 'Lab-2')
      await nextTick()
      await wrapper.findComponent({ name: 'Checkbox' }).vm.$emit('update:modelValue', true)
      await nextTick()
      await button(wrapper, 'Save').vm.$emit('click')

      const [[uploaded]] = wrapper.emitted('upload')
      expect(uploaded.map(({ name }) => name)).toEqual(['ambient_b.raw'])
    })

    it.each(['ambient_b.raw', 'ambient_b.h5'])(
      'refuses a chosen instrument the account may not upload %s to',
      async (name) => {
        const wrapper = mountDialog([file(name)])
        expect(wrapper.text()).not.toContain(ROLE)
        await wrapper.findComponent({ name: 'Select' }).vm.$emit('update:modelValue', 'Orbi-1')
        await nextTick()

        expect(wrapper.text()).toContain(ROLE)
        expect(button(wrapper, 'Save').props('disabled')).toBe(true)
      }
    )

    it('does not offer to create an instrument the account may not add', async () => {
      mocks.app.uppy.blockedReasonFor = () => 'only an account with the editor role can add one.'
      const wrapper = mountDialog([file('ambient_b.raw')])
      await wrapper.findComponent({ name: 'Select' }).vm.$emit('update:modelValue', 'Lab-2')
      await nextTick()

      expect(wrapper.text()).toContain('can add one')
      expect(wrapper.text()).not.toContain('creates it')
    })
  })
})
