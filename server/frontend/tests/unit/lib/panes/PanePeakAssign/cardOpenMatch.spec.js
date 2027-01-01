import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, h, reactive, ref } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

// Open match on the inspector card (MAS-713, decided in MAS-1772): the card of
// a target row offers the row's entry. On This sample the row is the focused
// peak's; on Whole batch the card is the batch peak's and the match opens on
// the sample focused in the strip.

let app
vi.mock('@/stores', () => ({ useApp: () => app }))

const { default: CardOpenMatch } = await import('@/lib/panes/PanePeakAssign/card/CardOpenMatch.vue')
const { provideCard } = await import('@/lib/panes/PanePeakAssign/card/useCard.js')

let holding
const makeApp = ({ sampleId = 's-1' } = {}) =>
  reactive({
    data: {
      sample: { focusedId: sampleId },
      peakAssignment: {
        peak: {
          list: [
            { assigned_formula: 'HNO3', ionization_mechanism_id: 'm-1', target_ion_id: 'ti-1' }
          ]
        }
      },
      match: {
        collection: {
          list: [
            { target_collection_id: 'tc-1', target_collection_name: 'Calibrants' },
            { target_collection_id: 'tc-2', target_collection_name: 'Nitrates' }
          ],
          focusedId: null,
          pending: false,
          focus: vi.fn()
        },
        ion: {
          ionIdsIn: vi.fn(
            async ({ collectionId }) =>
              new Set(Object.keys(holding).filter((ion) => holding[ion].includes(collectionId)))
          )
        },
        visualized: { ion: null, set: vi.fn(), clear: vi.fn() }
      }
    }
  })

const TARGET = { sample_peak_id: 'p-1', target_compound_id: 'tco-1', target_ion_id: 'ti-1' }
const PLAIN = { sample_peak_id: 'p-2', target_compound_id: null, target_ion_id: null }
const BATCH_ROW = {
  batch_peak_id: 'bp-1',
  consensus_formula: 'HNO3',
  ionization_mechanism_id: 'm-1'
}

// The card's model, as far as the entry reads it.
let focusedAssignment, batchRow, targetAs
let wrapper
const mountEntry = ({ scope = 'sample', sampleId = 's-1' } = {}) => {
  app = makeApp({ sampleId })
  const Card = defineComponent({
    setup() {
      provideCard({ app, focusedAssignment, row: batchRow, targetAs })
      return () => h(CardOpenMatch, { scope })
    }
  })
  wrapper = mount(Card, {
    global: {
      stubs: {
        Button: {
          props: ['label', 'icon', 'disabled'],
          emits: ['click'],
          template:
            '<button :disabled="disabled" :data-icon="icon" @click="$emit(\'click\')">{{ label }}</button>'
        }
      },
      directives: { tooltip: (el, { value }) => (el.dataset.tip = value ?? '') }
    }
  })
  return wrapper
}
const button = () => wrapper.find('[data-testid="card-open-match"]')
const tip = () => wrapper.get('[data-testid="card-open-match-wrap"]').attributes('data-tip')

beforeEach(() => {
  setActivePinia(createPinia())
  holding = { 'ti-1': ['tc-2'] }
  focusedAssignment = ref(TARGET)
  batchRow = ref(null)
  targetAs = ref(null)
})
afterEach(() => wrapper?.unmount())

describe("the card's Open match on This sample", () => {
  it('offers the entry on a target row, and opens the match in the collection that holds it', async () => {
    mountEntry()
    await flushPromises()

    expect(button().text()).toBe('Open match')
    expect(button().attributes('disabled')).toBeUndefined()
    expect(tip()).toContain("'Nitrates'")

    await button().trigger('click')
    expect(app.data.match.visualized.set).toHaveBeenCalledWith({
      sampleId: 's-1',
      ionId: 'ti-1',
      collectionId: 'tc-2'
    })
  })

  it('is off with a spinner while the collections are looked up', () => {
    mountEntry()
    expect(button().attributes('disabled')).toBeDefined()
    expect(button().attributes('data-icon')).toContain('pi-spinner')
  })

  it('is absent on a row no target names', async () => {
    focusedAssignment = ref(PLAIN)
    mountEntry()
    await flushPromises()
    expect(button().exists()).toBe(false)
    expect(app.data.match.ion.ionIdsIn).not.toHaveBeenCalled()
  })

  it('is absent for an ion in no collection of the batch', async () => {
    holding = {}
    mountEntry()
    await flushPromises()
    expect(button().exists()).toBe(false)
  })

  // A match or calibration job on a sample of the batch, or a collection added
  // or removed, reads the batch's collections again, and the store forgets
  // what they held. The card stays open through it.
  it("looks up again once the batch's collections read again", async () => {
    mountEntry()
    await flushPromises()
    expect(app.data.match.ion.ionIdsIn).toHaveBeenCalledTimes(2)

    app.data.match.collection.list = [...app.data.match.collection.list]
    await flushPromises()
    expect(app.data.match.ion.ionIdsIn).toHaveBeenCalledTimes(4)
    expect(button().attributes('disabled')).toBeUndefined()
    expect(button().attributes('data-icon')).not.toContain('pi-spinner')
  })

  // The entry says to try again; moving the card away and back does.
  it('looks up again after a failure once the card comes back to the row', async () => {
    holding['ti-2'] = ['tc-1']
    mountEntry()
    app.data.match.ion.ionIdsIn.mockRejectedValueOnce(new Error('down'))
    await flushPromises()
    expect(tip()).toContain('Could not look up')

    focusedAssignment.value = { ...TARGET, sample_peak_id: 'p-3', target_ion_id: 'ti-2' }
    await flushPromises()
    focusedAssignment.value = TARGET
    await flushPromises()
    expect(button().attributes('disabled')).toBeUndefined()
    expect(tip()).toContain("'Nitrates'")
  })

  it('follows the card to another row', async () => {
    holding['ti-2'] = ['tc-1']
    mountEntry()
    await flushPromises()
    focusedAssignment.value = { ...TARGET, sample_peak_id: 'p-3', target_ion_id: 'ti-2' }
    await flushPromises()
    await button().trigger('click')
    expect(app.data.match.visualized.set).toHaveBeenCalledWith(
      expect.objectContaining({ ionId: 'ti-2', collectionId: 'tc-1' })
    )
  })
})

describe("the card's Open match on Whole batch", () => {
  beforeEach(() => {
    focusedAssignment = ref(null)
    batchRow = ref(BATCH_ROW)
    targetAs = ref({ name: 'Nitric acid' })
  })

  it('opens the match on the sample focused in the strip', async () => {
    mountEntry({ scope: 'batch' })
    await flushPromises()
    await button().trigger('click')
    expect(app.data.match.visualized.set).toHaveBeenCalledWith({
      sampleId: 's-1',
      ionId: 'ti-1',
      collectionId: 'tc-2'
    })
  })

  it('is off with the reason while no sample is focused', async () => {
    mountEntry({ scope: 'batch', sampleId: null })
    await flushPromises()
    expect(button().attributes('disabled')).toBeDefined()
    expect(tip()).toContain('Pick a sample in the strip first')
    // Said to a reader the tooltip never reaches, too.
    const reason = wrapper.get(`#${button().attributes('aria-describedby')}`)
    expect(reason.text()).toContain('Pick a sample in the strip first')
  })

  it('looks up again for a sample focused later', async () => {
    mountEntry({ scope: 'batch', sampleId: null })
    await flushPromises()
    app.data.sample.focusedId = 's-2'
    await flushPromises()
    expect(app.data.match.ion.ionIdsIn).toHaveBeenCalledWith(
      expect.objectContaining({ sampleId: 's-2' })
    )
    expect(button().attributes('disabled')).toBeUndefined()
  })

  // The sample's rows, which name the ion, arrive after the focus: the
  // peak assignment store reads the new sample's run only once the run store
  // has focused it, and until then its list is empty.
  it("looks up once the focused sample's rows arrive after the focus", async () => {
    mountEntry({ scope: 'batch', sampleId: null })
    await flushPromises()
    const rows = app.data.peakAssignment.peak.list
    app.data.peakAssignment.peak.list = []
    app.data.sample.focusedId = 's-2'
    await flushPromises()
    expect(app.data.match.ion.ionIdsIn).not.toHaveBeenCalled()
    expect(tip()).toContain('The focused sample has no row of this target')

    app.data.peakAssignment.peak.list = rows
    await flushPromises()
    expect(app.data.match.ion.ionIdsIn).toHaveBeenCalledWith(
      expect.objectContaining({ sampleId: 's-2' })
    )
    expect(button().attributes('disabled')).toBeUndefined()
    expect(button().attributes('data-icon')).not.toContain('pi-spinner')
  })

  it('looks up again after a failure once its sample is focused again', async () => {
    mountEntry({ scope: 'batch' })
    app.data.match.ion.ionIdsIn.mockRejectedValueOnce(new Error('down'))
    await flushPromises()
    expect(tip()).toContain('Could not look up')

    app.data.sample.focusedId = 's-2'
    await flushPromises()
    app.data.sample.focusedId = 's-1'
    await flushPromises()
    expect(button().attributes('disabled')).toBeUndefined()
    await button().trigger('click')
    expect(app.data.match.visualized.set).toHaveBeenCalledWith(
      expect.objectContaining({ sampleId: 's-1', collectionId: 'tc-2' })
    )
  })

  it('is absent on a batch peak no target names', async () => {
    targetAs = ref(null)
    mountEntry({ scope: 'batch' })
    await flushPromises()
    expect(button().exists()).toBe(false)
  })
})
