import { describe, it, expect, beforeEach, vi } from 'vitest'
import { nextTick, reactive } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

// The store behind Open match (MAS-713, decided in MAS-1772): it looks up the
// batch's collections that hold a row's ion, once per sample and ion, opens
// the match in the collection the peak browser's rule picks, and says whether
// the detail column shows the Match view.

let app
vi.mock('@/stores', () => ({ useApp: () => app }))

const { useOpenMatch } = await import('@/lib/panes/PaneBrowserMatch/stores/openMatch.js')

const COLLECTIONS = [
  { target_collection_id: 'tc-1', target_collection_name: 'Calibrants' },
  { target_collection_id: 'tc-2', target_collection_name: 'Nitrates' },
  { target_collection_id: 'tc-3', target_collection_name: 'Amines' }
]
// The collections that hold each ion; the match ion store answers each
// collection's ions from it.
let holding
const ionsOf = (collectionId) =>
  new Set(Object.keys(holding).filter((ion) => holding[ion].includes(collectionId)))

const makeApp = () =>
  reactive({
    data: {
      sample: { focusedId: 's-1' },
      peakAssignment: { peak: { list: [] } },
      match: {
        collection: {
          list: COLLECTIONS,
          focusedId: null,
          pending: false,
          focus: vi.fn(({ target_collection_id }) => {
            app.data.match.collection.focusedId = target_collection_id
          })
        },
        ion: { ionIdsIn: vi.fn(async ({ collectionId }) => ionsOf(collectionId)) },
        visualized: {
          ion: null,
          set: vi.fn(),
          clear: vi.fn(() => (app.data.match.visualized.ion = null))
        }
      }
    }
  })

const SAMPLE_ROW = { sample_peak_id: 'p-1', target_compound_id: 'tco-1', target_ion_id: 'ti-1' }
const BATCH_ROW = {
  batch_peak_id: 'bp-1',
  consensus_formula: 'HNO3',
  ionization_mechanism_id: 'mech-no3',
  target: { name: 'Nitric acid' }
}

let store
beforeEach(() => {
  setActivePinia(createPinia())
  holding = { 'ti-1': ['tc-2', 'tc-3'] }
  app = makeApp()
  store = useOpenMatch()
})

describe('looking up the collections that hold an ion', () => {
  it("reads each of the batch's collections in the sample, and keeps those that hold it", async () => {
    await store.resolve('s-1', 'ti-1')

    expect(app.data.match.ion.ionIdsIn.mock.calls.map(([ask]) => ask)).toEqual(
      COLLECTIONS.map(({ target_collection_id }) => ({
        sampleId: 's-1',
        collectionId: target_collection_id
      }))
    )
    expect(store.held.get('s-1|ti-1')).toEqual(['tc-2', 'tc-3'])
  })

  // A collection's ions answer every ion of the sample: the next row costs
  // no read.
  it("reads a collection's ions once for every ion asked in the sample", async () => {
    holding['ti-2'] = ['tc-1']
    await store.resolve('s-1', 'ti-1')
    await store.resolve('s-1', 'ti-2')
    expect(app.data.match.ion.ionIdsIn).toHaveBeenCalledTimes(COLLECTIONS.length)
    expect(store.held.get('s-1|ti-2')).toEqual(['tc-1'])
  })

  it('asks again for neither a known answer nor one on its way', async () => {
    const first = store.resolve('s-1', 'ti-1')
    store.resolve('s-1', 'ti-1')
    await first
    await store.resolve('s-1', 'ti-1')
    expect(app.data.match.ion.ionIdsIn).toHaveBeenCalledTimes(COLLECTIONS.length)
  })

  it('asks per sample: another sample may read other mechanisms', async () => {
    await store.resolve('s-1', 'ti-1')
    await store.resolve('s-2', 'ti-1')
    expect(app.data.match.ion.ionIdsIn).toHaveBeenCalledTimes(2 * COLLECTIONS.length)
  })

  it('keeps a failure, and asks again at the next request', async () => {
    app.data.match.ion.ionIdsIn.mockRejectedValueOnce(new Error('down'))
    await store.resolve('s-1', 'ti-1')
    expect(store.held.get('s-1|ti-1')).toBeInstanceOf(Error)

    // The failed collection is read again, the others are not.
    await store.resolve('s-1', 'ti-1')
    expect(store.held.get('s-1|ti-1')).toEqual(['tc-2', 'tc-3'])
    expect(app.data.match.ion.ionIdsIn).toHaveBeenCalledTimes(COLLECTIONS.length + 1)
  })

  // On a sample switch the list reloads; asking of the previous sample's
  // collections would answer for the wrong ones.
  it('waits for the collections to finish loading', async () => {
    app.data.match.collection.pending = true
    const asked = store.resolve('s-1', 'ti-1')
    await flushPromises()
    expect(app.data.match.ion.ionIdsIn).not.toHaveBeenCalled()

    app.data.match.collection.pending = false
    await asked
    expect(app.data.match.ion.ionIdsIn).toHaveBeenCalledTimes(COLLECTIONS.length)
  })

  it('forgets what it found and read once the collections read again', async () => {
    await store.resolve('s-1', 'ti-1')
    app.data.match.collection.list = [...COLLECTIONS]
    await nextTick()
    expect(store.held.size).toBe(0)

    await store.resolve('s-1', 'ti-1')
    expect(app.data.match.ion.ionIdsIn).toHaveBeenCalledTimes(2 * COLLECTIONS.length)
  })

  it('asks nothing without a sample or an ion', async () => {
    await store.resolve(null, 'ti-1')
    await store.resolve('s-1', null)
    expect(app.data.match.ion.ionIdsIn).not.toHaveBeenCalled()
  })
})

describe('the entry', () => {
  it("on This sample reads the row's own ion and names the collection it opens in", async () => {
    await store.request(SAMPLE_ROW, 'sample', true)
    const entry = store.entryFor(SAMPLE_ROW, 'sample', true)

    expect(entry).toMatchObject({
      disabled: false,
      sampleId: 's-1',
      ionId: 'ti-1',
      collectionId: 'tc-2'
    })
    expect(entry.why).toContain("'Nitrates'")
  })

  it('opens in the focused collection where it holds the ion', async () => {
    app.data.match.collection.focusedId = 'tc-3'
    await store.request(SAMPLE_ROW, 'sample', true)
    expect(store.entryFor(SAMPLE_ROW, 'sample', true).collectionId).toBe('tc-3')
  })

  it('is pending until the look up answers', () => {
    expect(store.entryFor(SAMPLE_ROW, 'sample', true)).toMatchObject({
      disabled: true,
      pending: true
    })
  })

  it('has none where no collection of the batch holds the ion', async () => {
    holding = {}
    await store.request(SAMPLE_ROW, 'sample', true)
    expect(store.entryFor(SAMPLE_ROW, 'sample', true)).toBeNull()
  })

  it('looks up nothing for a row no target names', async () => {
    await store.request(SAMPLE_ROW, 'sample', false)
    expect(app.data.match.ion.ionIdsIn).not.toHaveBeenCalled()
    expect(store.entryFor(SAMPLE_ROW, 'sample', false)).toBeNull()
  })

  // On Whole batch the match opens on the sample focused in the strip, and the
  // ion is that sample's own row of the batch peak.
  it("on Whole batch reads the focused sample's row of the batch peak", async () => {
    app.data.peakAssignment.peak.list = [
      {
        assigned_formula: 'HNO3',
        ionization_mechanism_id: 'mech-no3',
        target_ion_id: 'ti-1'
      }
    ]
    await store.request(BATCH_ROW, 'batch', true)
    expect(app.data.match.ion.ionIdsIn).toHaveBeenCalledWith(
      expect.objectContaining({ sampleId: 's-1' })
    )
    expect(store.entryFor(BATCH_ROW, 'batch', true)).toMatchObject({
      disabled: false,
      sampleId: 's-1',
      ionId: 'ti-1',
      collectionId: 'tc-2'
    })
  })

  it('on Whole batch is off with no sample focused, and asks nothing', async () => {
    app.data.sample.focusedId = null
    await store.request(BATCH_ROW, 'batch', true)
    expect(app.data.match.ion.ionIdsIn).not.toHaveBeenCalled()
    expect(store.entryFor(BATCH_ROW, 'batch', true)).toMatchObject({
      disabled: true,
      why: expect.stringContaining('Pick a sample in the strip')
    })
  })
})

// What a view that keeps an entry on screen follows, to ask again when the
// entry waits for a look up nobody started.
describe('the look up an entry waits for', () => {
  it('is due until a request starts it, and again once the collections read again', async () => {
    expect(store.lookupDue(SAMPLE_ROW, 'sample', true)).toBe('s-1|ti-1')

    const asked = store.request(SAMPLE_ROW, 'sample', true)
    // On its way counts as started.
    expect(store.lookupDue(SAMPLE_ROW, 'sample', true)).toBeNull()
    await asked
    expect(store.lookupDue(SAMPLE_ROW, 'sample', true)).toBeNull()

    app.data.match.collection.list = [...COLLECTIONS]
    await nextTick()
    expect(store.lookupDue(SAMPLE_ROW, 'sample', true)).toBe('s-1|ti-1')
  })

  // Asked again on a failure would ask for good while the reads fail.
  it('is not due again after a look up that failed', async () => {
    app.data.match.ion.ionIdsIn.mockRejectedValueOnce(new Error('down'))
    await store.request(SAMPLE_ROW, 'sample', true)
    expect(store.held.get('s-1|ti-1')).toBeInstanceOf(Error)
    expect(store.lookupDue(SAMPLE_ROW, 'sample', true)).toBeNull()
  })

  it('is per sample', async () => {
    await store.request(SAMPLE_ROW, 'sample', true)
    app.data.sample.focusedId = 's-2'
    expect(store.lookupDue(SAMPLE_ROW, 'sample', true)).toBe('s-2|ti-1')
  })

  it('is none for a row no target names, with no sample, or with no ion', () => {
    expect(store.lookupDue(SAMPLE_ROW, 'sample', false)).toBeNull()
    expect(store.lookupDue({ ...SAMPLE_ROW, target_ion_id: null }, 'sample', true)).toBeNull()
    // On Whole batch the ion is the focused sample's row, which it has none of.
    expect(store.lookupDue(BATCH_ROW, 'batch', true)).toBeNull()
    app.data.sample.focusedId = null
    expect(store.lookupDue(SAMPLE_ROW, 'sample', true)).toBeNull()
  })

  it("on Whole batch is due once the focused sample's rows name the ion", () => {
    app.data.peakAssignment.peak.list = [
      { assigned_formula: 'HNO3', ionization_mechanism_id: 'mech-no3', target_ion_id: 'ti-1' }
    ]
    expect(store.lookupDue(BATCH_ROW, 'batch', true)).toBe('s-1|ti-1')
  })
})

describe('opening and closing the match', () => {
  const ENTRY = { disabled: false, sampleId: 's-1', ionId: 'ti-1', collectionId: 'tc-2' }

  it('focuses the collection and visualizes the ion in the sample', () => {
    store.open(ENTRY)

    expect(app.data.match.collection.focus).toHaveBeenCalledWith({ target_collection_id: 'tc-2' })
    expect(app.data.match.visualized.set).toHaveBeenCalledWith({
      sampleId: 's-1',
      ionId: 'ti-1',
      collectionId: 'tc-2'
    })
  })

  it('focuses nothing again where the collection is the focused one', () => {
    app.data.match.collection.focusedId = 'tc-2'
    store.open(ENTRY)
    expect(app.data.match.collection.focus).not.toHaveBeenCalled()
    expect(app.data.match.visualized.set).toHaveBeenCalledOnce()
  })

  it('opens nothing from an entry that is off', () => {
    store.open({ disabled: true, why: 'no' })
    store.open(null)
    expect(app.data.match.visualized.set).not.toHaveBeenCalled()
    expect(store.viewOpen).toBe(false)
  })

  it('shows the view from the click, and keeps it while the match is open', async () => {
    expect(store.viewOpen).toBe(false)
    store.open(ENTRY)
    expect(store.viewOpen).toBe(true)

    app.data.match.visualized.ion = { target_ion_id: 'ti-1' }
    await nextTick()
    expect(store.requested).toBe(false)
    expect(store.viewOpen).toBe(true)
  })

  // A shared link that names the ion opens the match without a click.
  it('shows the view for a match opened otherwise', () => {
    app.data.match.visualized.ion = { target_ion_id: 'ti-1' }
    expect(store.viewOpen).toBe(true)
  })

  it('closes the match and the view', () => {
    store.open(ENTRY)
    app.data.match.visualized.ion = { target_ion_id: 'ti-1' }
    store.close()
    expect(app.data.match.visualized.clear).toHaveBeenCalledOnce()
    expect(store.viewOpen).toBe(false)
  })

  // The ledger's m/z asks on every click.
  it('closes nothing while no view is open', () => {
    store.close()
    expect(app.data.match.visualized.clear).not.toHaveBeenCalled()
  })

  it('closes the view from the click, before the match arrives', () => {
    store.open(ENTRY)
    store.close()
    expect(store.viewOpen).toBe(false)
  })

  it('stops waiting for a match once no sample is focused', async () => {
    store.open(ENTRY)
    app.data.sample.focusedId = null
    await nextTick()
    expect(store.viewOpen).toBe(false)
  })
})

// `visualized.set` is debounced and the match loads after it, and
// `visualized.clear` has nothing to clear until the match is there. So a match
// asked for before a close still arrives, as `arrive` has it arrive.
describe('a match that arrives after its open was cut short', () => {
  const ENTRY = { disabled: false, sampleId: 's-1', ionId: 'ti-1', collectionId: 'tc-2' }
  const OTHER = { disabled: false, sampleId: 's-1', ionId: 'ti-2', collectionId: 'tc-1' }
  const matchOf = ({ sampleId, ionId }) => ({
    target_ion_id: ionId,
    match: { sample_item_id: sampleId }
  })
  const arrive = async (ion) => {
    app.data.match.visualized.ion = ion
    await nextTick()
  }
  const clear = () => app.data.match.visualized.clear

  // Back to the assignment, or an m/z, while the view says Opening the match.
  it('is dropped, so the view stays closed', async () => {
    store.open(ENTRY)
    store.close()
    expect(store.viewOpen).toBe(false)

    await arrive(matchOf(ENTRY))
    expect(app.data.match.visualized.ion).toBeNull()
    expect(store.viewOpen).toBe(false)
  })

  // Another match already open: the close clears that one at once, and the
  // one still on its way is dropped when it lands.
  it('is dropped where another match was open at the close', async () => {
    store.open(OTHER)
    await arrive(matchOf(OTHER))
    store.open(ENTRY)
    store.close()
    expect(app.data.match.visualized.ion).toBeNull()

    await arrive(matchOf(ENTRY))
    expect(app.data.match.visualized.ion).toBeNull()
    expect(store.viewOpen).toBe(false)
  })

  it('is dropped once no sample is focused', async () => {
    store.open(ENTRY)
    app.data.sample.focusedId = null
    await nextTick()

    await arrive(matchOf(ENTRY))
    expect(app.data.match.visualized.ion).toBeNull()
  })

  // The match asked for is the previous sample's: the view closes on the
  // card of the sample now focused, and that match does not cover it.
  it('is dropped once the strip moves to another sample', async () => {
    store.open(ENTRY)
    app.data.sample.focusedId = 's-2'
    await nextTick()
    expect(store.viewOpen).toBe(false)

    await arrive(matchOf(ENTRY))
    expect(app.data.match.visualized.ion).toBeNull()
    expect(store.viewOpen).toBe(false)
  })

  // A match cleared by another view is no match arriving: the one asked for
  // is still waited for.
  it('is still waited for where the match open before it is cleared', async () => {
    store.open(OTHER)
    await arrive(matchOf(OTHER))
    store.open(ENTRY)
    await arrive(null)
    expect(store.viewOpen).toBe(true)

    await arrive(matchOf(ENTRY))
    expect(store.viewOpen).toBe(true)
  })

  it('is kept when Open match is clicked again before it arrives', async () => {
    store.open(ENTRY)
    store.close()
    store.open(ENTRY)

    await arrive(matchOf(ENTRY))
    expect(clear()).toHaveBeenCalledOnce()
    expect(store.viewOpen).toBe(true)
  })

  // Only the match the open asked for is dropped, and only once: another
  // match arriving first is another view's (a shared link, the peak browser),
  // and after it nothing of the cut-short open is waited for.
  it('drops no other match, and none after the first to arrive', async () => {
    store.open(ENTRY)
    store.close()

    await arrive(matchOf(OTHER))
    expect(store.viewOpen).toBe(true)
    await arrive(matchOf(ENTRY))
    expect(app.data.match.visualized.ion).toEqual(matchOf(ENTRY))
    expect(clear()).toHaveBeenCalledOnce()
  })

  it('drops no match of the same ion in another sample', async () => {
    store.open(ENTRY)
    store.close()

    await arrive(matchOf({ ...ENTRY, sampleId: 's-2' }))
    expect(store.viewOpen).toBe(true)
  })

  // A close after the match arrived cut nothing short: the same match opened
  // again later, by another view, stays.
  it('is none after a close of a match that had arrived', async () => {
    store.open(ENTRY)
    await arrive(matchOf(ENTRY))
    store.close()

    await arrive(matchOf(ENTRY))
    expect(store.viewOpen).toBe(true)
  })

  it('is none after a sample left unfocused once the match had arrived', async () => {
    store.open(ENTRY)
    await arrive(matchOf(ENTRY))
    app.data.sample.focusedId = null
    await nextTick()
    await arrive(null)
    app.data.sample.focusedId = 's-1'

    await arrive(matchOf(ENTRY))
    expect(store.viewOpen).toBe(true)
  })
})
