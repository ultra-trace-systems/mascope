import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'

import PrimeVue from 'primevue/config'

import BaseFormDialog from '@/lib/dialogs/BaseFormDialog.vue'

// The one grammar of a form dialog (docs/dev/frontend_design_system.md,
// section 6). Pinned: the footer is a secondary text Cancel and the one
// primary verb the dialog names, neither with an icon; a disabled primary
// says why; the width comes from the size and nothing sets a minimum height.
// PrimeVue's Dialog is reduced to a passthrough of its slots that keeps the
// style it is given; the buttons are PrimeVue's own.

const DialogStub = {
  name: 'Dialog',
  props: ['visible', 'header', 'style'],
  emits: ['update:visible'],
  template: '<div class="dialog"><slot /><footer><slot name="footer" /></footer></div>'
}

// Records what the tooltip directive is bound to, per element.
const tooltips = new Map()
const tooltip = {
  mounted: (el, binding) => tooltips.set(el, binding.value),
  updated: (el, binding) => tooltips.set(el, binding.value)
}

function mountDialog(props = {}, slots = {}) {
  tooltips.clear()
  return mount(BaseFormDialog, {
    props: { visible: true, header: 'Create batch', verb: 'Create', ...props },
    slots: { default: '<p class="form">the form</p>', ...slots },
    global: { plugins: [PrimeVue], stubs: { Dialog: DialogStub }, directives: { tooltip } }
  })
}

const footerButtons = (wrapper) => wrapper.findAll('footer button')
const primary = (wrapper) => wrapper.find('[data-testid="form-dialog-primary"] button')

describe('BaseFormDialog', () => {
  it('renders the header, the form and a footer of Cancel and the verb', () => {
    const wrapper = mountDialog()
    const dialog = wrapper.findComponent(DialogStub)

    expect(dialog.props('header')).toBe('Create batch')
    expect(wrapper.find('.form').exists()).toBe(true)
    expect(footerButtons(wrapper).map((b) => b.text())).toEqual(['Cancel', 'Create'])
  })

  it('draws Cancel as a secondary text button and neither button with an icon', () => {
    const wrapper = mountDialog()
    const [cancel, create] = footerButtons(wrapper)

    expect(cancel.classes()).toEqual(
      expect.arrayContaining(['p-button-secondary', 'p-button-text'])
    )
    expect(create.classes()).not.toContain('p-button-secondary')
    expect(create.classes()).not.toContain('p-button-text')
    expect(wrapper.find('footer .p-button-icon').exists()).toBe(false)
  })

  it('names the primary from its verb', () => {
    expect(primary(mountDialog({ verb: 'Save' })).text()).toBe('Save')
    expect(primary(mountDialog({ verb: 'Apply' })).text()).toBe('Apply')
  })

  it('leaves Cancel alone when there is no verb', () => {
    const wrapper = mountDialog({ verb: null })
    expect(footerButtons(wrapper).map((b) => b.text())).toEqual(['Cancel'])
  })

  it('submits on the primary and closes on Cancel', async () => {
    const wrapper = mountDialog()

    await primary(wrapper).trigger('click')
    expect(wrapper.emitted('submit')).toHaveLength(1)
    expect(wrapper.emitted('update:visible')).toBeUndefined()

    await footerButtons(wrapper)[0].trigger('click')
    expect(wrapper.emitted('update:visible')).toEqual([[false]])
    expect(wrapper.emitted('submit')).toHaveLength(1)
  })

  it('disables the primary and says why over it', () => {
    const wrapper = mountDialog({ disabled: true, disabledReason: 'Name the batch first' })
    const wrap = wrapper.find('[data-testid="form-dialog-primary"]')

    expect(primary(wrapper).attributes('disabled')).toBeDefined()
    expect(tooltips.get(wrap.element)).toBe('Name the batch first')
    // Reachable from the keyboard, since the disabled button is not.
    expect(wrap.attributes('tabindex')).toBe('0')
  })

  it('says nothing over an enabled primary, whatever reason it was given', () => {
    const wrapper = mountDialog({ disabled: false, disabledReason: 'Name the batch first' })
    const wrap = wrapper.find('[data-testid="form-dialog-primary"]')

    expect(primary(wrapper).attributes('disabled')).toBeUndefined()
    expect(tooltips.get(wrap.element)).toBe(null)
    expect(wrap.attributes('tabindex')).toBeUndefined()
  })

  it('draws a destructive verb as danger', () => {
    expect(primary(mountDialog({ verb: 'Delete', danger: true })).classes()).toContain(
      'p-button-danger'
    )
    expect(primary(mountDialog({ verb: 'Delete' })).classes()).not.toContain('p-button-danger')
  })

  it('takes its width from the size and sets no minimum height', () => {
    const style = (size) =>
      mountDialog(size ? { size } : {})
        .findComponent(DialogStub)
        .props('style')

    expect(style('sm')).toEqual({ width: '480px', maxWidth: '95vw' })
    expect(style('md')).toEqual({ width: '720px', maxWidth: '95vw' })
    expect(style()).toEqual({ width: '720px', maxWidth: '95vw' })
    expect(style('lg')).toEqual({ width: 'auto', maxWidth: '95vw' })
  })

  it('passes the other Dialog attributes through', () => {
    const wrapper = mountDialog({ modal: true, contentStyle: { overflow: 'auto' } })
    const attrs = wrapper.findComponent(DialogStub).vm.$attrs

    expect(attrs.modal).toBe(true)
    expect(attrs.contentStyle).toEqual({ overflow: 'auto' })
  })
})
