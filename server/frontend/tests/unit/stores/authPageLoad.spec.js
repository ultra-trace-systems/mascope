import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { createApp } from 'vue'
import { createPinia } from 'pinia'

// The profile read a page makes as it opens, while the server cannot check web
// sessions. Same stubs as the sibling auth specs, but the store is set up by a
// mounted component, as the app does it: the read is an onMounted hook.
const { socket, http } = vi.hoisted(() => ({
  socket: {
    on: vi.fn(),
    addSubscription: vi.fn(),
    removeSubscription: vi.fn(),
    resubscribe: vi.fn(),
    renew: vi.fn()
  },
  http: { get: vi.fn(), post: vi.fn() }
}))

vi.mock('@/api', () => ({ api: { socket, http } }))

import { useAuth } from '@/stores/auth'

const refusal = (status) => Object.assign(new Error(`HTTP ${status}`), { response: { status } })

describe('auth store: a page opened while sessions cannot be checked', () => {
  let app, auth, uncaught

  const open = async () => {
    app = createApp({
      setup() {
        auth = useAuth()
        return () => null
      }
    })
    app.config.errorHandler = (error) => uncaught.push(error)
    app.use(createPinia())
    app.mount(document.createElement('div'))
    await vi.advanceTimersByTimeAsync(0)
  }
  const profileReads = () => http.get.mock.calls.filter(([url]) => url === '/users/me')

  beforeEach(() => {
    vi.useFakeTimers()
    vi.resetAllMocks()
    uncaught = []
  })

  afterEach(() => {
    app.unmount()
    vi.useRealTimers()
  })

  it('asks again until it is answered, then stops', async () => {
    http.get
      .mockRejectedValueOnce(refusal(503))
      .mockRejectedValueOnce(refusal(503))
      .mockResolvedValue({ id: 7 })
    await open()
    expect(auth.user).toBe(null)
    expect(profileReads()).toHaveLength(1)

    await vi.advanceTimersByTimeAsync(5_000)
    expect(auth.user).toBe(null)
    await vi.advanceTimersByTimeAsync(5_000)
    expect(auth.user).toEqual({ id: 7 })

    await vi.advanceTimersByTimeAsync(60_000)
    expect(profileReads()).toHaveLength(3)
    expect(uncaught).toEqual([])
  })

  it('notifies of the first refusal only', async () => {
    http.get.mockRejectedValueOnce(refusal(503)).mockRejectedValueOnce(refusal(503))
    http.get.mockResolvedValue({ id: 7 })
    await open()
    await vi.advanceTimersByTimeAsync(10_000)

    expect(profileReads().map(([, config]) => config.errors)).toEqual([
      undefined,
      'inline',
      'inline'
    ])
  })

  it('shows the sign-in screen when the answer is that nobody is signed in', async () => {
    http.get.mockRejectedValueOnce(refusal(503)).mockResolvedValue(undefined)
    await open()
    await vi.advanceTimersByTimeAsync(5_000)

    expect(auth.user).toBe(false)
    expect(socket.renew).not.toHaveBeenCalled()
  })

  it('gives the page a signed-in socket once it knows the account', async () => {
    http.get.mockRejectedValueOnce(refusal(503)).mockResolvedValue({ id: 7 })
    await open()
    expect(socket.renew).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(5_000)

    // The account's room is asked for on the old connection, so all are asked
    // for again on the new one.
    expect(socket.addSubscription).toHaveBeenCalledWith('user-7')
    expect(socket.renew).toHaveBeenCalledTimes(1)
    const [renewed] = socket.renew.mock.invocationCallOrder
    expect(socket.resubscribe.mock.invocationCallOrder[0]).toBeGreaterThan(renewed)
  })

  it('keeps the socket of a page answered at once', async () => {
    http.get.mockResolvedValue({ id: 7 })
    await open()

    expect(auth.user).toEqual({ id: 7 })
    expect(socket.renew).not.toHaveBeenCalled()
  })

  it('reads the profile afresh on an update event, whatever it carries', async () => {
    http.get.mockResolvedValue({ id: 7 })
    await open()
    socket.on.mock.calls.find(([event]) => event === 'user_me_updated')[1](null)
    await vi.advanceTimersByTimeAsync(0)

    expect(profileReads()).toHaveLength(2)
  })

  it('stops asking once something else has identified the user', async () => {
    http.get.mockRejectedValueOnce(refusal(503)).mockResolvedValue({ id: 7 })
    await open()
    await auth.identify()
    await vi.advanceTimersByTimeAsync(60_000)

    expect(profileReads()).toHaveLength(2)
  })

  it('does not ask again after any other failure', async () => {
    http.get.mockRejectedValue(refusal(500))
    await open()
    await vi.advanceTimersByTimeAsync(60_000)

    expect(profileReads()).toHaveLength(1)
    expect(uncaught).toHaveLength(1)
  })
})
