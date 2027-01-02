import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

// Creating or saving a user and resetting a password may be refused until the
// administrator enters a current two-factor code. The http layer shows no toast
// for that refusal, so the dialog has to open the prompt and run the action
// again, or the click would do nothing and say nothing.

const { users, push } = vi.hoisted(() => ({
  users: { create: vi.fn(), update: vi.fn(), resetPassword: vi.fn(), list: [] },
  push: vi.fn()
}))

vi.mock('@/api', () => ({ api: { http: { get: vi.fn().mockResolvedValue(null) } } }))
vi.mock('@/stores', () => ({
  useApp: () => ({
    auth: { user: { id: 1, role_name: 'owner', role_id: 400 } },
    data: { user: users },
    ui: { notification: { push } }
  })
}))
vi.mock('@/lib/runtime', () => ({ runtime: { meta: {}, config: {}, version: null } }))
vi.mock('@/lib/base', () => ({
  BaseCopyableField: { props: ['field'], template: '<output>{{ field }}</output>' }
}))
vi.mock('primevue/useconfirm', () => ({ useConfirm: () => ({ require: vi.fn() }) }))

import DialogUserManagement from '@/lib/dialogs/DialogUserManagement.vue'

const reauthRefusal = {
  response: { status: 403, data: { detail: { code: 'mfa_reauth_required' } } }
}
const forbidden = { response: { status: 403, data: { detail: { error: 'Forbidden.' } } } }

const stub = (tag) => ({ template: `<${tag}><slot /></${tag}>` })
const DataTable = {
  props: ['value'],
  provide() {
    return { rows: () => this.value }
  },
  template: '<div><slot /></div>'
}
const Column = {
  inject: ['rows'],
  template:
    '<div><div v-for="row in rows()" :key="row.id"><slot name="body" :data="row" /></div></div>'
}
const InputText = {
  props: ['modelValue'],
  emits: ['update:modelValue'],
  template:
    '<input :value="modelValue" @input="$emit(\'update:modelValue\', $event.target.value)" />'
}
const tooltip = (el, { value }) => {
  el.dataset.tooltip = value
}
const DialogMfaReauth = {
  name: 'DialogMfaReauth',
  props: ['visible'],
  emits: ['verified', 'update:visible'],
  template: '<div />'
}

let wrapper
const button = (name) => wrapper.find(`[data-tooltip="${name}"]`)
const prompt = () => wrapper.findComponent(DialogMfaReauth)
const click = async (name) => {
  await button(name).trigger('click')
  await flushPromises()
}
const enterCode = async () => {
  prompt().vm.$emit('update:visible', false)
  prompt().vm.$emit('verified')
  await flushPromises()
}

beforeEach(async () => {
  vi.resetAllMocks()
  users.list = [
    { id: 2, username: 'person', email: 'person@example.org', role_name: 'guest', role_id: 100 }
  ]
  wrapper = mount(DialogUserManagement, {
    props: { visible: true },
    global: {
      directives: { tooltip },
      stubs: {
        Dialog: stub('div'),
        DataTable,
        Column,
        InputText,
        DialogMfaReauth,
        Select: stub('div'),
        Button: { props: ['label'], template: '<button>{{ label }}</button>' },
        FloatLabel: stub('div'),
        Message: stub('div')
      }
    }
  })
  await flushPromises()
})

const openCreate = async () => {
  await wrapper
    .findAll('button')
    .find((b) => b.text() === 'Add user')
    .trigger('click')
  await wrapper.find('#created-username').setValue('newcomer')
  await wrapper.find('#created-email').setValue('newcomer@example.org')
}
const openEdit = () => click('Edit user')

// What each action is called with, and what the dialog shows once it is through.
const ACTIONS = [
  {
    name: 'create',
    open: openCreate,
    button: 'Create user',
    call: users.create,
    answer: { temporary_password: 'temporary-1' },
    payload: { username: 'newcomer', email: 'newcomer@example.org', role_id: 100 },
    done: () => wrapper.find('output').exists() && wrapper.find('output').text() === 'temporary-1'
  },
  {
    name: 'save',
    open: openEdit,
    button: 'Save',
    call: users.update,
    answer: {},
    payload: { id: 2, username: 'person', email: 'person@example.org', role_id: 100 },
    done: () => !button('Save').exists()
  },
  {
    name: 'reset password',
    open: openEdit,
    button: 'Reset password (issues a temporary one)',
    call: users.resetPassword,
    answer: { new_password: 'temporary-2' },
    payload: expect.objectContaining({ id: 2 }),
    done: () => wrapper.find('output').exists() && wrapper.find('output').text() === 'temporary-2'
  }
]

describe.each(ACTIONS)('DialogUserManagement: $name', (action) => {
  // Copied at the call: the dialog clears its form afterwards.
  let sent
  const answers = (...results) => {
    sent = []
    for (const result of results) {
      action.call.mockImplementationOnce(async (payload) => {
        sent.push({ ...payload })
        if (result.response) throw result
        return result
      })
    }
  }

  it('goes through without a prompt when no code is asked for', async () => {
    answers(action.answer)
    await action.open()
    await click(action.button)
    expect(prompt().props('visible')).toBe(false)
    expect(action.done()).toBe(true)
  })

  it('asks for a code when refused, and runs again once it is accepted', async () => {
    answers(reauthRefusal, action.answer)
    await action.open()
    await click(action.button)
    expect(prompt().props('visible')).toBe(true)
    // Still open on what was typed: nothing has happened yet.
    expect(action.done()).toBe(false)

    await enterCode()
    expect(sent).toEqual([action.payload, action.payload])
    expect(action.done()).toBe(true)
    expect(push).not.toHaveBeenCalled()
  })

  it('says so when the second try is refused for a code again', async () => {
    answers(reauthRefusal, reauthRefusal)
    await action.open()
    await click(action.button)
    await enterCode()
    expect(action.done()).toBe(false)
    expect(push).toHaveBeenCalledTimes(1)
    expect(push.mock.calls[0][0].status).toBe('error')
  })

  it('leaves any other failure of the second try to the http layer', async () => {
    answers(reauthRefusal, forbidden)
    await action.open()
    await click(action.button)
    await enterCode()
    expect(action.done()).toBe(false)
    expect(push).not.toHaveBeenCalled()
  })
})
