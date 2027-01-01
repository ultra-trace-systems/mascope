import { describe, it, expect, beforeEach, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { reactive } from 'vue'

// `get` answers with the rows a read serves; the mock wraps them in the
// envelope the read sends, with the groups served beside them.
const get = vi.fn()
let servedGroups = []
// Each partition's N, served beside them too; undefined is a server that
// predates it.
let servedPartitions
const envelope = async (answer) => {
  const rows = await answer
  return {
    data: { data: rows, batch_groups: servedGroups, partition_samples: servedPartitions }
  }
}
vi.mock('@/api', () => ({
  api: {
    http: { get: (...args) => envelope(get(...args)), post: vi.fn() },
    socket: { on: vi.fn(), off: vi.fn(), addSubscription: vi.fn(), removeSubscription: vi.fn() }
  }
}))
// The focused batch, as the batch store reports it; a test switches batch by
// setting it. A new one per test, so an earlier test's store, still watching
// its own, does not load along.
let batchState = reactive({ focusedId: 'sb-1' })
vi.mock('@/stores/data/modules/batch', () => ({
  useBatch: () => batchState
}))
// The run the ledger is reading, as the run store reports it: null is the
// live ledger, an id is an earlier run's snapshot.
let runState = reactive({ viewingId: null })
vi.mock('@/stores/data/modules/batchPeak/run', () => ({
  useBatchPeakRun: () => runState
}))
vi.mock('@/stores/auth', () => ({ useAuth: () => ({ user: {}, onLogin: vi.fn() }) }))

let useBatchPeakLedger
let api
beforeEach(async () => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  vi.resetModules()
  runState = reactive({ viewingId: null })
  servedGroups = []
  servedPartitions = undefined
  batchState = reactive({ focusedId: 'sb-1' })
  get.mockResolvedValue([])
  ;({ useBatchPeakLedger } = await import('@/stores/data/modules/batchPeak/ledger'))
  ;({ api } = await import('@/api'))
})

describe('batchPeak ledger store and the run it reads', () => {
  it('reads the live ledger with no run named', async () => {
    const store = useBatchPeakLedger()
    await store.load('test')
    expect(get).toHaveBeenCalledWith(
      '/batch-peaks/batch/sb-1',
      expect.objectContaining({ params: { min_n_present: 1 } })
    )
  })

  it("names the run on the read when an earlier run's snapshot is on screen", async () => {
    const store = useBatchPeakLedger()
    runState.viewingId = 'r-old'
    await store.load('switch')
    expect(get).toHaveBeenLastCalledWith(
      '/batch-peaks/batch/sb-1',
      expect.objectContaining({ params: { min_n_present: 1, batch_peak_run_id: 'r-old' } })
    )
  })
})

describe('batchPeak ledger store: the run its rows are of', () => {
  const flush = () => new Promise((resolve) => setTimeout(resolve, 0))
  const ROWS = [{ batch_peak_id: 'bp-1' }]

  it('is the one read, and not the one on view, until that one loads', async () => {
    get.mockResolvedValue([...ROWS])
    const store = useBatchPeakLedger()
    await store.load('test')
    expect(store.rowsRun).toBeNull()

    let settle
    get.mockImplementationOnce(() => new Promise((resolve) => (settle = resolve)))
    runState.viewingId = 'r-old'
    await flush()
    expect(store.list).toHaveLength(1)
    expect(store.pending).toBe(true)
    expect(store.rowsRun).toBeNull()
    settle([...ROWS])
    await flush()
    expect(store.rowsRun).toBe('r-old')

    const [, onUpdated] = api.socket.on.mock.calls.find(([event]) => event === 'batch_peak_updated')
    onUpdated({
      event_id: 'e-1',
      operation: 'updated',
      record_id: 'bp-1',
      record: { formula: 'C2H4O2' },
      changed_fields: ['formula']
    })
    expect(store.rowsRun).toBe('r-old')

    runState.viewingId = null
    await flush()
    expect(store.rowsRun).toBeNull()
  })

  it('stays what it was after a load that fails', async () => {
    get.mockResolvedValue([...ROWS])
    const store = useBatchPeakLedger()
    await store.load('test')
    get.mockRejectedValueOnce(new Error('offline'))
    runState.viewingId = 'r-old'
    await flush()
    expect(store.error).toBeTruthy()
    expect(store.list).toHaveLength(1)
    expect(store.rowsRun).toBeNull()
  })
})

describe('batchPeak ledger store: the batch its rows are of', () => {
  const flush = () => new Promise((resolve) => setTimeout(resolve, 0))

  // The location restores a batch peak's card against it (lib/location).
  it('is the one read, and not the focused one, until that one loads', async () => {
    get.mockResolvedValue([{ batch_peak_id: 'bp-1' }])
    const store = useBatchPeakLedger()
    await store.load('test')
    expect(store.rowsBatch).toBe('sb-1')

    let settle
    get.mockImplementationOnce(() => new Promise((resolve) => (settle = resolve)))
    batchState.focusedId = 'sb-2'
    await flush()
    expect(store.pending).toBe(true)
    expect(store.rowsBatch).toBe('sb-1')
    settle([{ batch_peak_id: 'bp-2' }])
    await flush()
    expect(store.rowsBatch).toBe('sb-2')
  })
})

describe('batchPeak ledger store: the groups served beside the rows', () => {
  const GROUP = {
    group_id: 'channels:C6H10O4',
    kind: 'channels',
    members: [{ batch_peak_id: 'bp-1' }, { batch_peak_id: 'bp-2' }]
  }

  it("keeps the read's batch_groups with the rows it came with", async () => {
    servedGroups = [GROUP]
    get.mockResolvedValue([{ batch_peak_id: 'bp-1' }, { batch_peak_id: 'bp-2' }])
    const store = useBatchPeakLedger()
    await store.load('test')
    expect(store.list.map((bp) => bp.batch_peak_id)).toEqual(['bp-1', 'bp-2'])
    expect(store.groups).toEqual([GROUP])
  })

  it('keeps the groups when a record event patches the rows, and drops them with the rows', async () => {
    servedGroups = [GROUP]
    get.mockResolvedValue([{ batch_peak_id: 'bp-1' }, { batch_peak_id: 'bp-2' }])
    const store = useBatchPeakLedger()
    await store.load('test')
    const [, onUpdated] = api.socket.on.mock.calls.find(([event]) => event === 'batch_peak_updated')
    onUpdated({
      event_id: 'e-1',
      operation: 'updated',
      record_id: 'bp-1',
      record: { formula: 'C2H4O2' },
      changed_fields: ['formula']
    })
    expect(store.groups).toEqual([GROUP])

    servedGroups = []
    get.mockResolvedValue([])
    await store.load('test')
    expect(store.groups).toEqual([])
  })

  it('drops the groups with the rows when no batch is focused', async () => {
    servedGroups = [GROUP]
    get.mockResolvedValue([{ batch_peak_id: 'bp-1' }, { batch_peak_id: 'bp-2' }])
    const store = useBatchPeakLedger()
    await store.load('test')
    expect(store.groups).toEqual([GROUP])
    batchState.focusedId = null
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(store.list).toEqual([])
    expect(store.groups).toEqual([])
  })
})

describe("batchPeak ledger store: each partition's folded samples", () => {
  const PARTITIONS = [
    { ionization_mode_id: 'mode-1', intensity_variable: 'sum_peak_heights', n_samples: 10 }
  ]

  it("keeps the read's partition_samples with the rows it came with", async () => {
    servedPartitions = PARTITIONS
    get.mockResolvedValue([{ batch_peak_id: 'bp-1' }])
    const store = useBatchPeakLedger()
    await store.load('test')
    expect(store.partitionSamples).toEqual(PARTITIONS)

    // A record event patches the rows and keeps them.
    const [, onUpdated] = api.socket.on.mock.calls.find(([event]) => event === 'batch_peak_updated')
    onUpdated({
      event_id: 'e-1',
      operation: 'updated',
      record_id: 'bp-1',
      record: { formula: 'C2H4O2' },
      changed_fields: ['formula']
    })
    expect(store.partitionSamples).toEqual(PARTITIONS)
  })

  it('holds none from a server that serves none, and drops them with the rows', async () => {
    get.mockResolvedValue([{ batch_peak_id: 'bp-1' }])
    const store = useBatchPeakLedger()
    await store.load('test')
    expect(store.partitionSamples).toBeNull()

    servedPartitions = PARTITIONS
    get.mockResolvedValue([{ batch_peak_id: 'bp-2' }])
    await store.load('test')
    expect(store.partitionSamples).toEqual(PARTITIONS)
    batchState.focusedId = null
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(store.list).toEqual([])
    expect(store.partitionSamples).toBeNull()
  })
})

describe('batchPeak ledger store: the instrument partition', () => {
  const row = (batch_peak_id, instrument_type) => ({ batch_peak_id, instrument_type })

  it('has no partition to choose on a batch of one instrument type', async () => {
    get.mockResolvedValue([row('bp-1', 'tof'), row('bp-2', 'tof')])
    const store = useBatchPeakLedger()
    await store.load('test')
    expect(store.instrumentTypes).toEqual(['tof'])
    expect(store.instrumentType).toBeNull()
    expect(store.list.every(store.inPartition)).toBe(true)
  })

  it('shows Orbitrap first on a batch of both, and keeps the selection to the shown type', async () => {
    get.mockResolvedValue([row('bp-t', 'tof'), row('bp-o', 'orbi'), row('bp-o2', 'orbi')])
    const store = useBatchPeakLedger()
    await store.load('test')
    expect(store.instrumentTypes).toEqual(['orbi', 'tof'])
    expect(store.instrumentType).toBe('orbi')
    expect(store.list.filter(store.inPartition).map((bp) => bp.batch_peak_id)).toEqual([
      'bp-o',
      'bp-o2'
    ])

    store.select({ batch_peak_id: 'bp-o' })
    expect(store.showInstrument('tof')).toBe(1)
    expect(store.instrumentType).toBe('tof')
    expect(store.selectedIds).toEqual([])
    store.select({ batch_peak_id: 'bp-t' })
    expect(store.selectedIds).toEqual(['bp-t'])
    // Nothing of the other type left to drop.
    expect(store.showInstrument('tof')).toBe(0)
  })

  it('keeps showing the selected type when a batch of one type gains the other', async () => {
    get.mockResolvedValue([row('bp-t', 'tof'), row('bp-t2', 'tof')])
    const store = useBatchPeakLedger()
    await store.load('test')
    store.select({ batch_peak_id: 'bp-t' })
    expect(store.instrumentType).toBeNull()

    // An Orbitrap sample folds in, and the ledger reloads with both types.
    get.mockResolvedValue([row('bp-t', 'tof'), row('bp-t2', 'tof'), row('bp-o', 'orbi')])
    await store.load('test')
    expect(store.instrumentTypes).toEqual(['orbi', 'tof'])
    expect(store.selectedIds).toEqual(['bp-t'])
    expect(store.instrumentType).toBe('tof')
    expect(store.selected.every(store.inPartition)).toBe(true)

    // The type was taken from the selection once: unticking its last row, or
    // clearing the selection, keeps the ledger on it.
    store.unselect({ batch_peak_id: 'bp-t' })
    expect(store.selectedIds).toEqual([])
    expect(store.instrumentType).toBe('tof')
    store.select({ batch_peak_id: 'bp-t2' })
    store.unfocus()
    expect(store.instrumentType).toBe('tof')
  })

  it('shows Orbitrap first when a batch gains a second type with nothing selected', async () => {
    get.mockResolvedValue([row('bp-t', 'tof')])
    const store = useBatchPeakLedger()
    await store.load('test')
    // A row ticked and unticked while the batch held one type leaves no trace.
    store.select({ batch_peak_id: 'bp-t' })
    get.mockResolvedValue([row('bp-t', 'tof'), row('bp-t2', 'tof')])
    await store.load('test')
    store.unselect({ batch_peak_id: 'bp-t' })
    get.mockResolvedValue([row('bp-t', 'tof'), row('bp-t2', 'tof'), row('bp-o', 'orbi')])
    await store.load('test')
    expect(store.instrumentType).toBe('orbi')
    // A row ticked later does not move the ledger off the type shown.
    store.select({ batch_peak_id: 'bp-t' })
    expect(store.instrumentType).toBe('orbi')
    // Nor does a reload of a batch that already held both.
    get.mockResolvedValue([
      row('bp-t', 'tof'),
      row('bp-t2', 'tof'),
      row('bp-o', 'orbi'),
      row('bp-o2', 'orbi')
    ])
    await store.load('test')
    expect(store.instrumentType).toBe('orbi')
  })

  it("keeps the user's choice over the selection when the second type returns", async () => {
    get.mockResolvedValue([row('bp-t', 'tof'), row('bp-o', 'orbi')])
    const store = useBatchPeakLedger()
    await store.load('test')
    store.showInstrument('orbi')
    get.mockResolvedValue([row('bp-t', 'tof')])
    await store.load('test')
    store.select({ batch_peak_id: 'bp-t' })
    get.mockResolvedValue([row('bp-t', 'tof'), row('bp-o', 'orbi')])
    await store.load('test')
    expect(store.instrumentType).toBe('orbi')
  })

  it('opens another batch of both types on Orbitrap, whatever the last one showed', async () => {
    get.mockResolvedValue([row('bp-t', 'tof'), row('bp-o', 'orbi')])
    const store = useBatchPeakLedger()
    await store.load('test')
    store.showInstrument('tof')
    expect(store.instrumentType).toBe('tof')

    batchState.focusedId = 'sb-2'
    get.mockResolvedValue([row('bp-t2', 'tof'), row('bp-o2', 'orbi')])
    await store.load('test')
    expect(get).toHaveBeenLastCalledWith('/batch-peaks/batch/sb-2', expect.anything())
    expect(store.instrumentType).toBe('orbi')
  })

  it("does not take the previous batch's selection as the choice", async () => {
    get.mockResolvedValue([row('bp-t', 'tof')])
    const store = useBatchPeakLedger()
    await store.load('test')
    store.select({ batch_peak_id: 'bp-t' })

    batchState.focusedId = 'sb-2'
    get.mockResolvedValue([row('bp-t2', 'tof'), row('bp-o2', 'orbi')])
    await store.load('test')
    expect(store.selectedIds).toEqual([])
    expect(store.instrumentType).toBe('orbi')
  })

  // A batch switch the loader has not finished: the old batch's rows and
  // selection stay on screen, so its choice must stay with them.
  const pendingLoad = () => {
    let settle
    get.mockImplementationOnce(
      () => new Promise((resolve, reject) => (settle = { resolve, reject }))
    )
    return () => settle
  }
  const flush = () => new Promise((resolve) => setTimeout(resolve, 0))

  it("keeps a batch's choice with its rows while another batch loads and when the focus returns", async () => {
    const rowsA = [row('bp-t', 'tof'), row('bp-o', 'orbi')]
    get.mockResolvedValue(rowsA)
    const store = useBatchPeakLedger()
    await store.load('test')
    store.showInstrument('tof')
    store.select({ batch_peak_id: 'bp-t' })

    const loadB = pendingLoad()
    batchState.focusedId = 'sb-2'
    await flush()
    expect(get).toHaveBeenLastCalledWith('/batch-peaks/batch/sb-2', expect.anything())
    // B is still loading: A's rows, A's selection, A's choice.
    expect(store.instrumentType).toBe('tof')
    expect(store.selectedIds).toEqual(['bp-t'])

    // Back to A before B lands; A reloads with the same rows, then B's load,
    // superseded, lands and is discarded.
    batchState.focusedId = 'sb-1'
    await flush()
    expect(get).toHaveBeenLastCalledWith('/batch-peaks/batch/sb-1', expect.anything())
    loadB().resolve([row('bp-t2', 'tof'), row('bp-o2', 'orbi')])
    await flush()
    expect(store.selectedIds).toEqual(['bp-t'])
    expect(store.instrumentType).toBe('tof')
    expect(store.selected.every(store.inPartition)).toBe(true)
  })

  it("keeps a batch's choice with its rows when another batch's load fails", async () => {
    get.mockResolvedValue([row('bp-t', 'tof'), row('bp-o', 'orbi')])
    const store = useBatchPeakLedger()
    await store.load('test')
    store.showInstrument('tof')
    store.select({ batch_peak_id: 'bp-t' })

    const loadB = pendingLoad()
    batchState.focusedId = 'sb-2'
    await flush()
    loadB().reject(new Error('offline'))
    await flush()
    expect(store.error).toBeTruthy()
    expect(store.selectedIds).toEqual(['bp-t'])
    expect(store.instrumentType).toBe('tof')
  })

  it("keeps a batch's choice when a record event patches its rows", async () => {
    get.mockResolvedValue([row('bp-t', 'tof'), row('bp-o', 'orbi')])
    const store = useBatchPeakLedger()
    await store.load('test')
    store.showInstrument('tof')

    const [, onUpdated] = api.socket.on.mock.calls.find(([event]) => event === 'batch_peak_updated')
    onUpdated({
      event_id: 'e-1',
      operation: 'updated',
      record_id: 'bp-o',
      record: { formula: 'C2H4O2' },
      changed_fields: ['formula']
    })
    expect(store.list.find((bp) => bp.batch_peak_id === 'bp-o').formula).toBe('C2H4O2')
    expect(store.instrumentType).toBe('tof')
  })
})
