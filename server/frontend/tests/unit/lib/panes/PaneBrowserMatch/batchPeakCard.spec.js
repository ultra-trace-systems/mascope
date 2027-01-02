import { describe, it, expect, vi, beforeEach } from 'vitest'
import { reactive } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

let app
vi.mock('@/stores', () => ({ useApp: () => app }))

const back = vi.fn()
let available
vi.mock('@/lib/panes/PaneBrowserMatch/stores/batchLedgerReturn.js', () => ({
  useBatchLedgerReturn: () => ({
    get available() {
      return available
    },
    back
  })
}))

const { useBatchPeakCard } = await import('@/lib/panes/PaneBrowserMatch/stores/batchPeakCard.js')

let card
beforeEach(() => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  available = true
  app = reactive({
    data: { batch: { focusedId: 'b-1' } },
    ui: { tab: { active: 'sample' } }
  })
  card = useBatchPeakCard()
})

// What the batch chart draws of it (MAS-2016).
describe('useBatchPeakCard: the batch peak the chart draws', () => {
  const ORBI = { batch_peak_id: 'bp-1', instrument_type: 'orbi' }
  const TOF = { batch_peak_id: 'bp-2', instrument_type: 'tof' }
  const ledger = (extra = {}) => ({ list: [ORBI, TOF], selected: [], ...extra })

  it('is the open one once the ledger holds it, a restored card included', () => {
    app.data.batchPeak = ledger({ list: [] })
    card.restore('bp-1')
    expect(card.plottedId).toBeNull()
    app.data.batchPeak.list = [ORBI]
    expect(card.plottedId).toBe('bp-1')
    card.close()
    expect(card.plottedId).toBeNull()
  })

  it('leaves out one the ledger does not hold', () => {
    app.data.batchPeak = ledger()
    card.open('bp-gone')
    expect(card.plottedId).toBeNull()
  })

  // Heights and areas cannot share an axis.
  it("gives way to ticked rows of the batch's other instrument type alone", () => {
    app.data.batchPeak = ledger({ inPartition: (bp) => bp.instrument_type === 'orbi' })
    card.open('bp-2')
    expect(card.plottedId).toBe('bp-2')
    app.data.batchPeak.selected = [ORBI]
    expect(card.plottedId).toBeNull()
    // Ticked rows of its own type are not on the chart either.
    app.data.batchPeak.selected = [TOF]
    expect(card.plottedId).toBe('bp-2')
    app.data.batchPeak.selected = [ORBI]
    card.open('bp-1')
    expect(card.plottedId).toBe('bp-1')
  })
})

describe('useBatchPeakCard', () => {
  // The card is drawn on Whole batch, the scope the tab store's `active`
  // holds (lib/ledger/scope.js).
  it('opens a batch peak, switches the ledger to Whole batch and asks for the focus', () => {
    card.open('bp-1')

    expect(card.openId).toBe('bp-1')
    expect(card.focusHeading).toBe(true)
    expect(app.ui.tab.active).toBe('batch')
    expect(back).not.toHaveBeenCalled()
  })

  it('opens nothing without a batch or a batch peak', () => {
    card.open(null)
    expect(card.openId).toBeNull()
    app.data.batch.focusedId = null
    card.open('bp-1')
    expect(app.ui.tab.active).toBe('sample')
  })

  it('shows its batch peak only while its batch is the focused one', () => {
    card.open('bp-1')
    app.data.batch.focusedId = 'b-2'
    expect(card.openId).toBeNull()
    app.data.batch.focusedId = 'b-1'
    expect(card.openId).toBe('bp-1')
  })

  it("comes up from a sample by the ledger's own way back, where there is one", () => {
    // The way back is offered only while the sample's ledger is on screen,
    // so it is taken before the card switches the scope.
    back.mockImplementationOnce(() => expect(app.ui.tab.active).toBe('sample'))
    card.openFromSample('bp-1')
    expect(card.openId).toBe('bp-1')
    expect(back).toHaveBeenCalledTimes(1)

    available = false
    card.openFromSample('bp-2')
    expect(card.openId).toBe('bp-2')
    expect(back).toHaveBeenCalledTimes(1)
  })

  it('gives the focus back to its row, on its own and as it closes', () => {
    const focusRow = vi.fn(() => true)
    card.registerLedger(focusRow)
    card.open('bp-1')
    expect(card.returnToRow()).toBe(true)
    expect(focusRow).toHaveBeenLastCalledWith('bp-1')
    expect(card.openId).toBe('bp-1')

    expect(card.close()).toBe(true)
    expect(focusRow).toHaveBeenCalledTimes(2)
    expect(card.openId).toBeNull()
    expect(card.focusHeading).toBe(false)

    // Closed, it has no row.
    expect(card.returnToRow()).toBe(false)
    expect(focusRow).toHaveBeenCalledTimes(2)
  })

  it('says where no row takes the focus, and closes all the same', () => {
    card.open('bp-1')
    expect(card.returnToRow()).toBe(false)
    const gone = card.registerLedger(() => true)
    card.registerLedger(() => false)
    expect(card.returnToRow()).toBe(false)
    expect(card.close()).toBe(false)
    expect(card.openId).toBeNull()

    // A ledger that leaves late takes off no newer one's way, only its own.
    const newer = card.registerLedger(() => true)
    card.open('bp-1')
    gone()
    expect(card.returnToRow()).toBe(true)
    newer()
    expect(card.returnToRow()).toBe(false)
  })
})
