import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

// The calibration dialog's preview fit is rendered in the dialog, so its
// outcome is claimed and not toasted on top. Applying the fit is not claimed:
// that is news the user waits for in a toast.
//
// The dialog stays mounted and starts a new preview for every sample it is
// opened on, or picked in a batch, without cancelling the one before: only the
// latest preview's outcome is shown, and a fit is applied only to the sample
// it was made for. The outcomes reach the fit through the real notification
// store, as they do in the app.
const { post, get } = vi.hoisted(() => ({ post: vi.fn(), get: vi.fn() }))

vi.mock('@/api', () => ({
  api: { http: { post, get }, socket: { on: vi.fn(), id: 'test-sid' } }
}))
vi.mock('@/stores', async () => {
  const { useNotification } = await import('@/stores/ui/notification')
  return { useApp: () => ({ ui: { notification: useNotification() } }) }
})

import { useNotification } from '@/stores/ui/notification'
import { useMzFit } from '@/lib/mzFit'

const A = { sample_item_id: 'si-a', filename: 'f-a' }
const B = { sample_item_id: 'si-b', filename: 'f-b' }

const acknowledged = (processId) => ({ status: 202, headers: { 'process-id': processId } })

// Lets a launch reach its request: `compute` lets the previous preview go first.
const flush = async () => {
  for (let i = 0; i < 5; i++) await Promise.resolve()
}

// A launch the test answers when it chooses: the window before the 202.
function deferredLaunch() {
  let answer
  post.mockImplementationOnce(() => new Promise((resolve) => (answer = resolve)))
  return (processId) => answer(acknowledged(processId))
}

const packet = (status, sample, processId, extra = {}) => ({
  type: 'calibration_mz_fit',
  status,
  process_id: processId,
  ...extra,
  data:
    'data' in extra
      ? extra.data
      : { sample_item_id: sample.sample_item_id, filename: sample.filename }
})
const pending = (sample, processId) => packet('pending', sample, processId)
const success = (sample, processId, tag = sample.sample_item_id) =>
  packet('success', sample, processId, {
    message: `fitted ${tag}`,
    data: {
      sample_item_id: sample.sample_item_id,
      filename: sample.filename,
      fit: { tag },
      stats: [{ tag }],
      affected_sample_batch_ids: [`batch-${tag}`],
      affected_sample_item_ids: [`item-${tag}`]
    }
  })
// A warning and an error the fit raises carry the sample in the exception's
// technical message, not in the packet's data.
const raised = (status, sample, processId, tag = sample.sample_item_id) =>
  packet(status, sample, processId, {
    message: `${status} for ${tag}`,
    data: null,
    error: {
      detail: {
        data: { fit: { tag }, stats: [{ tag }] },
        _notification_data: {
          sample_item_id: sample.sample_item_id,
          filename: sample.filename
        }
      }
    }
  })

const shown = (fit) => ({
  status: fit.status,
  current: fit.current,
  stats: fit.stats,
  error: fit.error,
  affectedBatches: fit.affectedBatches,
  affectedSamples: fit.affectedSamples
})

describe('the m/z fit', () => {
  let store

  beforeEach(() => {
    vi.clearAllMocks()
    post.mockReset()
    get.mockReset()
    vi.useFakeTimers()
    setActivePinia(createPinia())
    store = useNotification()
  })

  afterEach(() => vi.useRealTimers())

  it('claims the preview fit by the process id the launch was acknowledged as', async () => {
    const claim = vi.spyOn(store, 'claim')
    post.mockResolvedValue(acknowledged('p-fit'))

    await useMzFit().compute(A)

    expect(post).toHaveBeenCalledWith(
      '/calibration/mz_fit',
      expect.any(Object),
      expect.objectContaining({ params: { sample_item_id: 'si-a' } })
    )
    expect(claim).toHaveBeenCalledWith('p-fit')
    // The `process` handler would throw the response, and its header, away.
    expect(post.mock.calls[0][2]).not.toHaveProperty('use')
  })

  it('claims nothing for an acknowledgement that names no process', async () => {
    const claim = vi.spyOn(store, 'claim')
    post.mockResolvedValue({ status: 202, headers: {} })

    await useMzFit().compute(A)

    expect(claim).toHaveBeenCalledWith(undefined)
  })

  it('does not claim applying the fit', async () => {
    const fit = useMzFit()
    post.mockResolvedValue(acknowledged('p-a'))
    await fit.compute(A)
    store.push(success(A, 'p-a'))
    const claim = vi.spyOn(store, 'claim')
    post.mockResolvedValue(acknowledged('p-apply'))

    expect(await fit.apply(A)).toBe(true)

    expect(claim).not.toHaveBeenCalled()
    expect(post).toHaveBeenLastCalledWith(
      '/calibration/mz_apply',
      { fit: { tag: 'si-a' }, accept_quality_issues: false },
      expect.objectContaining({ params: { filename: 'f-a' } })
    )
  })

  it("shows B's fit and not A's when A's lands after B's preview was launched", async () => {
    const fit = useMzFit()
    post.mockResolvedValueOnce(acknowledged('p-a'))
    await fit.compute(A)
    post.mockResolvedValueOnce(acknowledged('p-b'))
    await fit.compute(B)

    store.push(success(A, 'p-a'))
    expect(shown(fit)).toEqual({
      status: null,
      current: null,
      stats: null,
      error: null,
      affectedBatches: [],
      affectedSamples: []
    })

    store.push(success(B, 'p-b'))
    expect(shown(fit)).toEqual({
      status: 'success',
      current: { tag: 'si-b' },
      stats: [{ tag: 'si-b' }],
      error: null,
      affectedBatches: ['batch-si-b'],
      affectedSamples: ['item-si-b']
    })

    // And A's, landing after B's, does not replace it
    store.push(success(A, 'p-a', 'late'))
    expect(fit.current).toEqual({ tag: 'si-b' })
  })

  it('drops an outcome that lands after the dialog let the preview go', async () => {
    const fit = useMzFit()
    post.mockResolvedValueOnce(acknowledged('p-a'))
    await fit.compute(A)

    await fit.unload()
    store.push(pending(A, 'p-a'))
    store.push(success(A, 'p-a'))

    expect(fit.status).toBeNull()
    expect(fit.current).toBeNull()
    expect(fit.stats).toBeNull()
  })

  it("takes B's outcome before B's 202 by its sample, and not A's in the same window", async () => {
    const fit = useMzFit()
    // A's launch has not answered either: its id is not known to be an earlier one
    const answerA = deferredLaunch()
    const launchA = fit.compute(A)
    await flush()
    const answerB = deferredLaunch()
    const launchB = fit.compute(B)
    await flush()

    store.push(success(A, 'p-a'))
    expect(fit.current).toBeNull()
    expect(fit.status).toBeNull()

    store.push(success(B, 'p-b'))
    expect(fit.current).toEqual({ tag: 'si-b' })

    answerA('p-a')
    answerB('p-b')
    await Promise.all([launchA, launchB])
    expect(fit.current).toEqual({ tag: 'si-b' })
  })

  it("does not take an earlier preview of the same sample for the latest before the latest's 202", async () => {
    const fit = useMzFit()
    post.mockResolvedValueOnce(acknowledged('p-1'))
    await fit.compute(A)
    const answer = deferredLaunch()
    const launch = fit.compute(A)
    await flush()

    // The same sample, so only the process id tells them apart
    store.push(success(A, 'p-1', 'first'))
    expect(fit.current).toBeNull()

    answer('p-2')
    await launch
    store.push(success(A, 'p-2', 'second'))
    expect(fit.current).toEqual({ tag: 'second' })
  })

  it("drops a preview's id when its launch answers after the next one began", async () => {
    const fit = useMzFit()
    const answerFirst = deferredLaunch()
    const first = fit.compute(A)
    await flush()
    const answerSecond = deferredLaunch()
    const second = fit.compute(A)
    await flush()
    answerFirst('p-1')
    await first

    // The second launch has not answered: its outcome is told apart by its id
    store.push(success(A, 'p-1', 'first'))
    expect(fit.current).toBeNull()

    answerSecond('p-2')
    await second
    store.push(success(A, 'p-2', 'second'))
    expect(fit.current).toEqual({ tag: 'second' })
  })

  it("changes nothing on A's pending, warning or error while B's preview is the latest", async () => {
    const fit = useMzFit()
    post.mockResolvedValueOnce(acknowledged('p-a'))
    await fit.compute(A)
    post.mockResolvedValueOnce(acknowledged('p-b'))
    await fit.compute(B)
    store.push(success(B, 'p-b'))
    const before = shown(fit)

    store.push(pending(A, 'p-a'))
    expect(shown(fit)).toEqual(before)
    store.push(raised('warning', A, 'p-a'))
    expect(shown(fit)).toEqual(before)
    store.push(raised('error', A, 'p-a'))
    expect(shown(fit)).toEqual(before)
  })

  it("changes nothing on A's pending, warning or error before B's 202 either", async () => {
    const fit = useMzFit()
    const answerA = deferredLaunch()
    const launchA = fit.compute(A)
    await flush()
    deferredLaunch()
    fit.compute(B)
    await flush()
    answerA('p-a')
    await launchA

    for (const outcome of [
      pending(A, 'p-x'),
      raised('warning', A, 'p-x'),
      raised('error', A, 'p-x')
    ]) {
      store.push(outcome)
      expect(fit.status).toBeNull()
      expect(fit.error).toBeNull()
      expect(fit.current).toBeNull()
    }
  })

  it("takes the latest preview's pending, warning and error", async () => {
    const fit = useMzFit()
    post.mockResolvedValueOnce(acknowledged('p-b'))
    await fit.compute(B)

    store.push(pending(B, 'p-b'))
    expect(fit.status).toBe('pending')

    store.push(raised('warning', B, 'p-b'))
    expect(fit.status).toBe('warning')
    expect(fit.error).toBe('warning for si-b')
    expect(fit.current).toEqual({ tag: 'si-b' })
    expect(fit.stats).toEqual([{ tag: 'si-b' }])
    // A warning's fit may be applied, to the sample it was made for
    post.mockResolvedValueOnce(acknowledged('p-apply'))
    expect(await fit.apply(B)).toBe(true)
  })

  it("takes the latest preview's error, which names no sample when the fit did not raise it", async () => {
    const fit = useMzFit()
    post.mockResolvedValueOnce(acknowledged('p-b'))
    await fit.compute(B)

    store.push(packet('error', B, 'p-b', { message: 'Failed', data: null, error: { detail: 'x' } }))

    expect(fit.status).toBe('error')
    expect(fit.error).toBe('Failed')
  })

  it('drops an outcome under the latest id that names another sample', async () => {
    const fit = useMzFit()
    post.mockResolvedValueOnce(acknowledged('p-b'))
    await fit.compute(B)

    store.push(success(A, 'p-b'))

    expect(fit.current).toBeNull()
    expect(fit.status).toBeNull()
  })

  it('shows the error of a launch that failed only while that launch is the latest', async () => {
    const fit = useMzFit()
    post.mockRejectedValueOnce({ response: { data: { error: 'refused A' } } })
    await fit.compute(A)
    expect(fit.status).toBe('error')
    expect(fit.error).toBe('refused A')

    let refuse
    post.mockImplementationOnce(() => new Promise((_, reject) => (refuse = reject)))
    const launchA = fit.compute(A)
    await flush()
    post.mockResolvedValueOnce(acknowledged('p-b'))
    await fit.compute(B)
    refuse({ response: { data: { error: 'refused A again' } } })
    await launchA

    expect(fit.status).toBeNull()
    expect(fit.error).toBeNull()
  })

  it('applies no fit that was made for another sample', async () => {
    const fit = useMzFit()
    post.mockResolvedValueOnce(acknowledged('p-a'))
    await fit.compute(A)
    store.push(success(A, 'p-a'))
    post.mockClear()

    expect(await fit.apply(B)).toBe(false)

    expect(post).not.toHaveBeenCalled()
  })

  it('applies no fit after the preview was let go', async () => {
    const fit = useMzFit()
    post.mockResolvedValueOnce(acknowledged('p-a'))
    await fit.compute(A)
    store.push(success(A, 'p-a'))
    await fit.unload()
    post.mockClear()

    expect(await fit.apply(A)).toBe(false)

    expect(post).not.toHaveBeenCalled()
  })

  it('applies the stored calibration it loaded to that sample, and to no other', async () => {
    const fit = useMzFit()
    get.mockImplementation((url) =>
      Promise.resolve(url === '/calibration/mz_calibration' ? { tag: 'stored' } : null)
    )
    await fit.load(A)
    post.mockResolvedValue(acknowledged('p-apply'))

    expect(await fit.apply(B)).toBe(false)
    expect(post).not.toHaveBeenCalled()
    expect(await fit.apply(A)).toBe(true)
    expect(post).toHaveBeenCalledWith(
      '/calibration/mz_apply',
      { fit: { tag: 'stored' }, accept_quality_issues: false },
      expect.objectContaining({ params: { filename: 'f-a' } })
    )
  })

  it('shows the second fit of one sample fitted twice in a row', async () => {
    const fit = useMzFit()
    post.mockResolvedValueOnce(acknowledged('p-1'))
    await fit.compute(A)
    store.push(success(A, 'p-1', 'first'))
    expect(fit.current).toEqual({ tag: 'first' })

    post.mockResolvedValueOnce(acknowledged('p-2'))
    await fit.compute(A)
    store.push(success(A, 'p-2', 'second'))

    expect(fit.current).toEqual({ tag: 'second' })
    expect(fit.status).toBe('success')
  })

  it('drops an outcome that names no process', async () => {
    const fit = useMzFit()
    deferredLaunch()
    fit.compute(B)
    await flush()

    store.push(success(B, undefined))

    expect(fit.current).toBeNull()
    expect(fit.status).toBeNull()
  })

  it("drops B's outcome under a process that is not the latest preview's", async () => {
    const fit = useMzFit()
    post.mockResolvedValueOnce(acknowledged('p-b'))
    await fit.compute(B)

    // Another tab's fit of the same sample, say
    store.push(success(B, 'p-other'))

    expect(fit.current).toBeNull()
    expect(fit.status).toBeNull()
  })

  it("takes B's warning before B's 202 by the sample its exception names", async () => {
    const fit = useMzFit()
    deferredLaunch()
    fit.compute(B)
    await flush()

    store.push(raised('warning', B, 'p-b'))

    expect(fit.status).toBe('warning')
    expect(fit.current).toEqual({ tag: 'si-b' })
  })

  it('drops an outcome of a preview let go before its launch answered', async () => {
    const fit = useMzFit()
    const answer = deferredLaunch()
    const launch = fit.compute(A)
    await flush()

    await fit.unload()
    store.push(success(A, 'p-a'))
    answer('p-a')
    await launch
    store.push(success(A, 'p-a'))

    expect(fit.current).toBeNull()
    expect(fit.status).toBeNull()
  })

  it('applies nothing after the latest preview failed', async () => {
    const fit = useMzFit()
    post.mockResolvedValueOnce(acknowledged('p-b'))
    await fit.compute(B)
    store.push(raised('error', B, 'p-b'))
    post.mockClear()

    expect(await fit.apply(B)).toBe(false)

    expect(post).not.toHaveBeenCalled()
  })

  it('remembers the latest hundred earlier previews, and lets the oldest go', async () => {
    const fit = useMzFit()
    for (let i = 0; i <= 100; i++) {
      post.mockResolvedValueOnce(acknowledged(`p-${i}`))
      await fit.compute(A)
    }
    deferredLaunch()
    fit.compute(A)
    await flush()

    store.push(success(A, 'p-1', 'kept'))
    expect(fit.current).toBeNull()
    // The cap: one whose outcome never came does not stay for the life of the tab
    store.push(success(A, 'p-0', 'evicted'))
    expect(fit.current).toEqual({ tag: 'evicted' })
  })

  it('keeps the TOF search window the defaults name apart from the parameters it sends', async () => {
    get.mockResolvedValueOnce({
      params: { refine_window: 100, mz_error_tolerance: 15, search_window_ppm: 500 }
    })
    const fit = useMzFit()

    await fit.loadInstrumentDefaults(A)

    expect(fit.instrumentDefaults).toEqual({
      refine_window: 100,
      mz_error_tolerance: 15,
      search_window_ppm: 500
    })
    expect(fit.mzCalibrationParams.mz_error_tolerance).toBe(15)
    expect('search_window_ppm' in fit.mzCalibrationParams).toBe(false)
  })
})
