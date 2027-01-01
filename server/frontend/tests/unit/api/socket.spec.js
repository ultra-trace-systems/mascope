import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { Decoder } from 'socket.io-parser'
import { createPinia, setActivePinia } from 'pinia'
import { createApp, h, nextTick } from 'vue'
import { mount } from '@vue/test-utils'
import PrimeVue from 'primevue/config'
import Dialog from 'primevue/dialog'

import { initSocket } from '@/api/socket'
import { useStale } from '@/lib/stale'

// A payload failing to decode client-side (invalid JSON, attachment overflow)
// makes socket.io close the connection with reason "parse error". These tests
// pin down the two defenses: the decoder must not cap binary attachments for
// our own backend, and a decode failure must not trigger the reconnect page
// reload (which historically looped: reload -> auto-fired request -> same bad
// payload -> parse error -> reload).

const { pushSpy, uppy, ioState } = vi.hoisted(() => ({
  pushSpy: vi.fn(),
  uppy: { uploading: false },
  ioState: { lastOpts: null, socket: null }
}))

vi.mock('socket.io-client', () => ({
  io: (url, opts) => {
    ioState.lastOpts = opts
    return ioState.socket
  }
}))
vi.mock('@/stores', () => ({
  useApp: () => ({ ui: { notification: { push: pushSpy } }, uppy })
}))
vi.mock('@/lib/runtime.js', () => ({
  runtime: { mode: 'prod', meta: {} }
}))

function makeFakeSocket() {
  const handlers = new Map()
  // The manager (`socket.io`) emits the reconnection events on its own bus.
  const managerHandlers = new Map()
  const add = (event, fn) => {
    if (!handlers.has(event)) handlers.set(event, [])
    handlers.get(event).push(fn)
  }
  const addManager = (event, fn) => {
    if (!managerHandlers.has(event)) managerHandlers.set(event, [])
    managerHandlers.get(event).push(fn)
  }
  return {
    connected: true,
    on: add,
    once: add,
    off(event, fn) {
      handlers.set(
        event,
        (handlers.get(event) ?? []).filter((known) => known !== fn)
      )
    },
    connect: vi.fn(),
    disconnect: vi.fn(),
    onAny: () => {},
    emit: vi.fn(),
    io: { on: addManager },
    fire(event, ...args) {
      for (const fn of handlers.get(event) ?? []) fn(...args)
    },
    fireManager(event, ...args) {
      for (const fn of managerHandlers.get(event) ?? []) fn(...args)
    }
  }
}

describe('initSocket', () => {
  let socket
  let reloadSpy

  beforeEach(async () => {
    vi.clearAllMocks()
    setActivePinia(createPinia())
    uppy.uploading = false
    ioState.socket = makeFakeSocket()
    reloadSpy = vi.spyOn(window.location, 'reload').mockImplementation(() => {})
    ;({ socket } = await initSocket())
  })

  afterEach(() => {
    reloadSpy.mockRestore()
  })

  it('configures a decoder without a practical attachment limit', () => {
    // 500 attachments: a binary event header a large ion focus payload produces
    const bigBinaryHeader = '5500-["visualization_signal_sum_spectrum"]'

    const CustomDecoder = ioState.lastOpts.parser.Decoder
    expect(() => new CustomDecoder().add(bigBinaryHeader)).not.toThrow()

    // the stock decoder rejects it, which is why the override exists
    expect(() => new Decoder().add(bigBinaryHeader)).toThrow(/too many attachments/)
  })

  it('reloads the page on reconnect after a network-level drop', () => {
    socket.fire('disconnect', 'transport close')
    socket.fire('connect')

    expect(reloadSpy).toHaveBeenCalledTimes(1)
    expect(useStale().flagged).toBe(false)
  })

  // A reload would lose what the user is doing, so the page is marked as out
  // of date instead and BaseStaleBanner offers the reload.
  describe('while the user is busy', () => {
    const mountDialog = async (visible) => {
      const dialog = mount(Dialog, { props: { visible }, global: { plugins: [PrimeVue] } })
      await nextTick() // its portal renders a tick after it mounts
      return dialog
    }
    const drop = () => {
      socket.fire('disconnect', 'transport close')
      socket.fire('connect')
    }

    it('marks the page stale instead of reloading while an upload runs', () => {
      socket.addSubscription('user-1')
      socket.emit.mockClear()
      uppy.uploading = true
      drop()

      expect(reloadSpy).not.toHaveBeenCalled()
      expect(useStale().flagged).toBe(true)
      // the rest of the recovery is the same
      expect(socket.emit).toHaveBeenCalledWith('subscribe', 'user-1')
      expect(pushSpy).toHaveBeenCalledWith(expect.objectContaining({ status: 'success' }))
    })

    it('marks the page stale instead of reloading while a dialog is open', async () => {
      const dialog = await mountDialog(true)
      drop()
      dialog.unmount()

      expect(reloadSpy).not.toHaveBeenCalled()
      expect(useStale().flagged).toBe(true)
    })

    it('reloads when the dialog on the page is closed', async () => {
      const dialog = await mountDialog(false)
      drop()
      dialog.unmount()

      expect(reloadSpy).toHaveBeenCalledTimes(1)
      expect(useStale().flagged).toBe(false)
    })

    it('reloads on a later reconnect, once the user is done', () => {
      uppy.uploading = true
      drop()
      uppy.uploading = false
      drop()

      expect(reloadSpy).toHaveBeenCalledTimes(1)
    })
  })

  it('skips the reload when the disconnect was a payload decode failure', () => {
    socket.addSubscription('user-1')
    socket.fire('disconnect', 'parse error')
    socket.fire('connect')

    expect(reloadSpy).not.toHaveBeenCalled()
    expect(useStale().flagged).toBe(false)
    // the socket still recovers: rooms re-subscribed, reconnect reported
    expect(socket.emit).toHaveBeenCalledWith('subscribe', 'user-1')
    expect(pushSpy).toHaveBeenCalledWith(expect.objectContaining({ status: 'success' }))
  })

  it('reloads again on a later reconnect for a different reason', () => {
    socket.fire('disconnect', 'parse error')
    socket.fire('connect')
    socket.fire('disconnect', 'transport close')
    socket.fire('connect')

    expect(reloadSpy).toHaveBeenCalledTimes(1)
  })

  const reconnectNotices = () =>
    pushSpy.mock.calls.filter(([n]) => n.type === 'connection' && n.status === 'info')

  it('reports a disconnection once, not once per retry', () => {
    // Socket.IO retries forever with backoff (every 5 s at the default cap), so
    // a notification per attempt fills the log's 250-entry retention in about
    // twenty minutes offline and evicts every real notification.
    socket.fire('disconnect', 'transport close')
    socket.fireManager('reconnect_attempt', 1)
    socket.fireManager('reconnect_attempt', 2)
    socket.fireManager('reconnect_attempt', 3)

    expect(reconnectNotices()).toHaveLength(1)
  })

  it('reports the next disconnection again', () => {
    socket.fire('disconnect', 'transport close')
    socket.fireManager('reconnect_attempt', 1)
    socket.fireManager('reconnect_attempt', 2)
    socket.fire('connect')
    socket.fire('disconnect', 'ping timeout')
    socket.fireManager('reconnect_attempt', 1)

    expect(reconnectNotices()).toHaveLength(2)
  })

  describe('before the first connect', () => {
    const notice = 'No connection to the server. Retrying...'
    let container

    beforeEach(() => {
      container = document.createElement('div')
      container.id = 'app'
      document.body.append(container)
      ioState.socket = makeFakeSocket()
      ioState.socket.connected = false
    })

    afterEach(() => {
      container.remove()
    })

    it('says so on the page when the server is out of reach, and waits on', async () => {
      const settled = vi.fn()
      const pending = initSocket().then((result) => {
        settled()
        return result
      })
      ioState.socket.fire('connect_error', new Error('unreachable'))
      await new Promise((resolve) => setTimeout(resolve))

      expect(container.textContent).toBe(notice)
      expect(settled).not.toHaveBeenCalled()

      ioState.socket.fire('connect')
      const { socketConnected } = await pending
      expect(socketConnected.value).toBe(true)
    })

    it('leaves the mount with nothing to clean up', async () => {
      const pending = initSocket()
      ioState.socket.fire('connect_error', new Error('unreachable'))
      ioState.socket.fire('connect')
      await pending

      const app = createApp({ render: () => h('main', 'the app') })
      app.mount(container)
      expect(container.textContent).toBe('the app')
      app.unmount()
    })

    it('writes nothing on a clean first connect', async () => {
      const pending = initSocket()
      ioState.socket.fire('connect')
      await pending

      expect(container.textContent).toBe('')
    })

    it('leaves the page alone when a later connection fails', async () => {
      const pending = initSocket()
      ioState.socket.fire('connect')
      await pending
      container.textContent = 'the app'
      ioState.socket.fire('disconnect', 'transport close')
      ioState.socket.fire('connect_error', new Error('unreachable'))

      expect(container.textContent).toBe('the app')
    })
  })

  describe('renew', () => {
    it('replaces the connection', async () => {
      const renewed = socket.renew()
      expect(socket.disconnect).toHaveBeenCalledTimes(1)
      expect(socket.connect).toHaveBeenCalledTimes(1)
      socket.fire('disconnect', 'io client disconnect')
      socket.fire('connect')

      await renewed
    })

    it('neither reloads, reports nor re-subscribes on the new connection', async () => {
      socket.addSubscription('some-room')
      socket.emit.mockClear()

      const renewed = socket.renew()
      socket.fire('disconnect', 'io client disconnect')
      socket.fire('connect')
      await renewed

      expect(reloadSpy).not.toHaveBeenCalled()
      expect(pushSpy).not.toHaveBeenCalled()
      expect(socket.emit).not.toHaveBeenCalled()
    })

    it('settles when the new connection fails', async () => {
      const renewed = socket.renew()
      socket.fire('connect_error', new Error('unreachable'))

      await renewed
    })

    it('recovers from a later drop as before', async () => {
      const renewed = socket.renew()
      socket.fire('connect')
      await renewed

      socket.fire('disconnect', 'transport close')
      socket.fire('connect')

      expect(reloadSpy).toHaveBeenCalledTimes(1)
    })
  })

  it('asks again for every room the app wants', async () => {
    socket.addSubscription('room-a')
    socket.addSubscription('room-b')
    socket.removeSubscription('room-b')
    const renewed = socket.renew()
    socket.fire('connect')
    await renewed
    socket.emit.mockClear()

    socket.resubscribe()

    expect(socket.emit.mock.calls).toEqual([['subscribe', 'room-a']])
  })
})
