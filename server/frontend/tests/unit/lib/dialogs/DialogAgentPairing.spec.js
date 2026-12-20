import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

// The pairing dialog reads a pending pairing before it offers Approve, so the
// editor sees who is asking: what the machine reports about itself, kept apart
// from what the server saw. Approving mints a year-long credential; offering it
// before the read would put the dialog back where it was.

vi.mock('@/api', () => ({
  api: { http: { get: vi.fn(), post: vi.fn() } }
}))

import { api } from '@/api'
import DialogAgentPairing from '@/lib/dialogs/DialogAgentPairing.vue'
import { pairingStartedLabel } from '@/lib/devices'

const PENDING = {
  service_name: 'instrument-agent',
  machine_name: 'LAB-PC-3',
  instrument: 'Orbi-7',
  agent_version: '2.4.1',
  requested_from: '203.0.113.7',
  started_at: '2026-12-20T10:00:00+00:00'
}

const DialogStub = {
  name: 'Dialog',
  props: ['visible', 'modal', 'header'],
  template: '<div class="dialog"><slot /></div>'
}

const mountDialog = () =>
  mount(DialogAgentPairing, {
    props: { visible: true },
    global: {
      stubs: {
        Dialog: DialogStub,
        // The second-factor prompt has its own spec; here only whether it opens.
        DialogMfaReauth: {
          name: 'DialogMfaReauth',
          props: ['visible'],
          template: '<div class="reauth" v-if="visible" />'
        },
        Button: {
          props: ['label', 'disabled', 'loading'],
          template: '<button :disabled="disabled">{{ label }}</button>'
        },
        InputText: {
          props: ['modelValue'],
          emits: ['update:modelValue'],
          template:
            '<input :value="modelValue" @input="$emit(\'update:modelValue\', $event.target.value)" />'
        },
        FloatLabel: { template: '<div><slot /></div>' },
        Message: { template: '<div class="message"><slot /></div>' }
      }
    }
  })

const labels = (wrapper) => wrapper.findAll('button').map((b) => b.text())

const clickButton = async (wrapper, label) => {
  const button = wrapper.findAll('button').find((b) => b.text() === label)
  expect(button, `no "${label}" button on screen`).toBeTruthy()
  await button.trigger('click')
  await flushPromises()
}

// What a <dt> labels, read off the <dd> beside it.
const field = (wrapper, label) => {
  const dt = wrapper.findAll('dt').find((d) => d.text() === label)
  expect(dt, `no "${label}" field on screen`).toBeTruthy()
  return dt.element.nextElementSibling.textContent.trim()
}

const enterCode = async (wrapper, code = 'bcd-fgh') => {
  await wrapper.find('#pairing-code').setValue(code)
}

const readPairing = async (pending = PENDING) => {
  api.http.get.mockResolvedValueOnce({ data: pending })
  const wrapper = mountDialog()
  await enterCode(wrapper)
  await clickButton(wrapper, 'Continue')
  return wrapper
}

describe('DialogAgentPairing', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('offers no Approve before the pairing is read', async () => {
    const wrapper = mountDialog()
    expect(labels(wrapper)).not.toContain('Approve')

    await enterCode(wrapper)
    expect(labels(wrapper)).not.toContain('Approve')
    expect(api.http.post).not.toHaveBeenCalled()
  })

  it('reads the pairing by the code typed and only then offers Approve', async () => {
    const wrapper = await readPairing()

    expect(api.http.get).toHaveBeenCalledTimes(1)
    expect(api.http.get.mock.calls[0][0]).toBe('/auth/pairing/bcd-fgh')
    expect(labels(wrapper)).toContain('Approve')
    expect(api.http.post).not.toHaveBeenCalled()
  })

  it('shows what the machine reports and what the server saw, under their headings', async () => {
    const wrapper = await readPairing()
    const text = wrapper.text()

    expect(text).toContain('Instrument Agent')
    const headings = wrapper.findAll('h4').map((h) => h.text())
    expect(headings).toEqual(['Reported by the machine itself', 'Seen by the server'])

    // Each group holds its own fields: the reported three under the first
    // heading, the server's two under the second.
    const [reported, seen] = wrapper.findAll('dl')
    expect(reported.findAll('dt').map((d) => d.text())).toEqual([
      'Machine',
      'Instrument',
      'Agent version'
    ])
    expect(seen.findAll('dt').map((d) => d.text())).toEqual(['Address', 'Started'])

    expect(field(wrapper, 'Machine')).toBe('LAB-PC-3')
    expect(field(wrapper, 'Instrument')).toBe('Orbi-7')
    expect(field(wrapper, 'Agent version')).toBe('2.4.1')
    expect(field(wrapper, 'Address')).toBe('203.0.113.7')
    expect(field(wrapper, 'Started')).toContain('ago')
  })

  it('says "unknown" for a missing address or time, not blank', async () => {
    const wrapper = await readPairing({ ...PENDING, requested_from: null, started_at: null })

    expect(field(wrapper, 'Address')).toBe('unknown')
    expect(field(wrapper, 'Started')).toBe('unknown')
  })

  it('shows a refused read and offers no Approve', async () => {
    api.http.get.mockRejectedValueOnce({
      response: {
        status: 404,
        data: {
          error: 'Pairing code not found or expired.',
          detail: { error_id: 'abc' }
        }
      }
    })
    const wrapper = mountDialog()
    await enterCode(wrapper)
    await clickButton(wrapper, 'Continue')

    expect(wrapper.find('.message').text()).toBe('Pairing code not found or expired.')
    expect(labels(wrapper)).not.toContain('Approve')
    // The dialog shows the refusal itself, so it asks for no toast.
    expect(api.http.get.mock.calls[0][1]).toEqual({ errors: 'inline' })
  })

  it('approves the code it read, not one typed since', async () => {
    const wrapper = await readPairing()
    api.http.post.mockResolvedValueOnce({
      data: { service_name: 'instrument-agent', machine_name: 'LAB-PC-3', instrument: 'Orbi-7' }
    })

    await clickButton(wrapper, 'Approve')

    expect(api.http.post).toHaveBeenCalledTimes(1)
    expect(api.http.post.mock.calls[0][0]).toBe('/auth/pairing/approve')
    expect(api.http.post.mock.calls[0][1]).toEqual({ user_code: 'bcd-fgh' })
    expect(wrapper.text()).toContain('Paired Instrument Agent on LAB-PC-3, watching Orbi-7')
  })

  it('approves the code it read even when the field changed during the read', async () => {
    let answer
    api.http.get.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)))
    api.http.post.mockResolvedValueOnce({ data: { service_name: 'instrument-agent' } })
    const wrapper = mountDialog()
    await enterCode(wrapper)
    await clickButton(wrapper, 'Continue')
    // Typed while the read was on its way: the request shown is still bcd-fgh's.
    await enterCode(wrapper, 'xyz-234')
    answer({ data: PENDING })
    await flushPromises()

    await clickButton(wrapper, 'Approve')

    expect(api.http.post.mock.calls[0][1]).toEqual({ user_code: 'bcd-fgh' })
  })

  it('goes back to the code from the request', async () => {
    const wrapper = await readPairing()
    await clickButton(wrapper, 'Back')

    expect(labels(wrapper)).not.toContain('Approve')
    expect(wrapper.find('#pairing-code').exists()).toBe(true)
  })

  it('asks for a second factor at the read and replays it once a code is accepted', async () => {
    api.http.get
      .mockRejectedValueOnce({
        response: { status: 403, data: { detail: { code: 'mfa_reauth_required' } } }
      })
      .mockResolvedValueOnce({ data: PENDING })
    const wrapper = mountDialog()
    await enterCode(wrapper)
    await clickButton(wrapper, 'Continue')

    expect(wrapper.find('.reauth').exists()).toBe(true)
    expect(labels(wrapper)).not.toContain('Approve')

    wrapper.findComponent({ name: 'DialogMfaReauth' }).vm.$emit('verified')
    await flushPromises()

    expect(api.http.get).toHaveBeenCalledTimes(2)
    expect(labels(wrapper)).toContain('Approve')
    expect(field(wrapper, 'Machine')).toBe('LAB-PC-3')
  })
})

describe('pairingStartedLabel', () => {
  const NOW = new Date('2026-12-20T10:03:00Z')

  it('says the time and how long ago', () => {
    const label = pairingStartedLabel('2026-12-20T10:00:00+00:00', NOW)
    const when = new Date('2026-12-20T10:00:00Z').toLocaleString(undefined, {
      timeZoneName: 'short'
    })
    expect(label).toBe(`${when} (3 minutes ago)`)
  })

  it('counts in the largest whole unit', () => {
    expect(pairingStartedLabel('2026-12-20T10:02:15Z', NOW)).toMatch(/\(45 seconds ago\)$/)
    expect(pairingStartedLabel('2026-12-20T08:00:00Z', NOW)).toMatch(/\(2 hours ago\)$/)
  })

  it('reads "unknown" for no time or one that does not parse', () => {
    expect(pairingStartedLabel(null, NOW)).toBe('unknown')
    expect(pairingStartedLabel(undefined, NOW)).toBe('unknown')
    expect(pairingStartedLabel('not a time', NOW)).toBe('unknown')
  })
})
