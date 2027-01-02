import { describe, it, expect } from 'vitest'

import { foldCrumbs, locationCrumbs } from '@/lib/location/crumbs'

// The top bar's breadcrumb, from the records at the levels the location
// serialises (MAS-155): the one spelling of where the app is.

const WORKSPACE = { workspace_id: 'w1', workspace_name: 'Workspace 1' }
const DATASET = { dataset_id: 'd1', dataset_name: 'Dataset 1', dataset_description: 'Spring' }
const batch = (id, name) => ({ sample_batch_id: id, sample_batch_name: name, dataset_id: 'd1' })
const sample = (id, name) => ({ sample_item_id: id, sample_item_name: name })
const BATCHES = [batch('b1', 'Batch 1'), batch('b2', 'Batch 2'), batch('b3', 'Batch 3')]
const SAMPLES = [sample('s1', 'Sample 1'), sample('s2', 'Sample 2'), sample('s3', 'Sample 3')]
const COLLECTION = {
  target_collection_id: 'tc1',
  target_collection_name: 'Calibrants',
  target_collection_type: 'Calibrant',
  target_collection_description: 'Daily check'
}
const ION = {
  target_ion_id: 'ti1',
  target_ion_formula: 'HNO3NO3-',
  target_compound_name: 'Nitric acid',
  ionization_mechanism: '[M+NO3]-'
}
const PEAK = { peak_id: 7, mz: 124.98366 }

const toSample = {
  workspace: WORKSPACE,
  dataset: DATASET,
  batch: BATCHES[1],
  batchOrder: BATCHES,
  samples: [SAMPLES[1]],
  sampleOrder: SAMPLES
}

const levels = (crumbs) => crumbs.map((crumb) => crumb.level)
const labels = (crumbs) => crumbs.map((crumb) => crumb.label)

describe('locationCrumbs', () => {
  it('is empty with no workspace open', () => {
    expect(locationCrumbs({})).toEqual([])
    expect(locationCrumbs(undefined)).toEqual([])
    // A dataset without its workspace names nothing it hangs from.
    expect(locationCrumbs({ dataset: DATASET })).toEqual([])
  })

  it('names the workspace alone, as the current level', () => {
    const crumbs = locationCrumbs({ workspace: WORKSPACE })

    expect(levels(crumbs)).toEqual(['workspace'])
    expect(crumbs[0]).toMatchObject({
      label: 'Workspace 1',
      record: WORKSPACE,
      current: true,
      tooltip: 'Workspace 1\nNo description (right click for options)'
    })
  })

  it('goes down to the batch, which steps in the outline order', () => {
    const crumbs = locationCrumbs({
      workspace: WORKSPACE,
      dataset: DATASET,
      batch: BATCHES[1],
      batchOrder: BATCHES
    })

    expect(levels(crumbs)).toEqual(['workspace', 'dataset', 'batch'])
    expect(crumbs[1].tooltip).toBe('Dataset 1\nSpring (right click for options)')
    expect(crumbs[2].tooltip).toBe('Batch 2\nNo description (right click for options)')
    expect(crumbs[2]).toMatchObject({
      label: 'Batch 2',
      previous: BATCHES[0],
      next: BATCHES[2],
      current: true
    })
    expect(crumbs.filter((crumb) => crumb.current)).toHaveLength(1)
  })

  it('steps into the outline from a batch it does not hold yet', () => {
    // The list is still the previous dataset's while the next one loads.
    const crumb = locationCrumbs({
      workspace: WORKSPACE,
      dataset: DATASET,
      batch: { sample_batch_id: 'b9', sample_batch_name: 'Batch 9' },
      batchOrder: BATCHES
    })[2]

    expect(crumb).toMatchObject({ previous: null, next: BATCHES[0], outside: true })
  })

  it('names no sample without its batch', () => {
    expect(levels(locationCrumbs({ ...toSample, batch: null, collection: COLLECTION }))).toEqual([
      'workspace',
      'dataset'
    ])
  })

  it('names no batch without its dataset', () => {
    expect(levels(locationCrumbs({ workspace: WORKSPACE, batch: BATCHES[0] }))).toEqual([
      'workspace'
    ])
  })

  describe('the sample', () => {
    it('follows the batch when one sample is open', () => {
      const crumbs = locationCrumbs(toSample)

      expect(levels(crumbs)).toEqual(['workspace', 'dataset', 'batch', 'samples'])
      expect(crumbs[3]).toMatchObject({
        label: 'Sample 2',
        icon: 'pi pi-tag',
        record: SAMPLES[1],
        current: true
      })
      expect(crumbs[2].current).toBeUndefined()
    })

    it('ends the chain at the batch with no sample open', () => {
      const crumbs = locationCrumbs({ ...toSample, samples: [] })

      expect(levels(crumbs)).toEqual(['workspace', 'dataset', 'batch'])
      expect(crumbs[2].current).toBe(true)
    })

    it('counts several selected samples, with no arrows', () => {
      const crumbs = locationCrumbs({ ...toSample, samples: SAMPLES })

      expect(crumbs[3]).toMatchObject({ level: 'samples', label: '3 samples', record: SAMPLES })
      expect('previous' in crumbs[3]).toBe(false)
      expect('next' in crumbs[3]).toBe(false)
    })

    it("steps to its neighbours in the sample list's order", () => {
      expect(locationCrumbs(toSample)[3]).toMatchObject({
        previous: SAMPLES[0],
        next: SAMPLES[2]
      })
    })

    it.each([
      ['first', SAMPLES[0], null, SAMPLES[1]],
      ['last', SAMPLES[2], SAMPLES[1], null]
    ])('has no step past the %s sample', (_, open, previous, next) => {
      const crumb = locationCrumbs({ ...toSample, samples: [open] })[3]

      expect(crumb.previous).toBe(previous)
      expect(crumb.next).toBe(next)
    })

    it('steps into the list from a sample the list does not show', () => {
      // A search hides it, or the list is the last batch's while it loads.
      const crumb = locationCrumbs({ ...toSample, samples: [sample('s9', 'Sample 9')] })[3]

      expect(crumb.previous).toBeNull()
      expect(crumb.next).toBe(SAMPLES[0])
      expect(crumb.outside).toBe(true)
    })

    it('has no step at all when the list shows no sample', () => {
      // The sample table's search matches nothing.
      const crumb = locationCrumbs({ ...toSample, sampleOrder: [] })[3]

      expect([crumb.previous, crumb.next]).toEqual([null, null])
      expect(crumb.outside).toBe(true)
    })

    it('is not outside the list it is in', () => {
      expect(locationCrumbs(toSample)[3].outside).toBeUndefined()
    })

    it("has no step either way for the list's only sample", () => {
      const crumb = locationCrumbs({
        ...toSample,
        samples: [SAMPLES[0]],
        sampleOrder: [SAMPLES[0]]
      })[3]

      expect([crumb.previous, crumb.next]).toEqual([null, null])
    })
  })

  describe('in the Targets view', () => {
    it('goes down through the collection to the ion whose match is open', () => {
      const crumbs = locationCrumbs({ ...toSample, collection: COLLECTION, ion: ION })

      expect(levels(crumbs)).toEqual([
        'workspace',
        'dataset',
        'batch',
        'samples',
        'collection',
        'ions'
      ])
      expect(labels(crumbs).slice(4)).toEqual(['Calibrants', 'HNO3NO3-'])
      expect(crumbs[4]).toMatchObject({
        record: COLLECTION,
        tooltip: 'Calibrants\nDaily check (calibrant; right click for options)'
      })
      expect(crumbs[5]).toMatchObject({
        record: ION,
        current: true,
        tooltip: 'HNO3NO3- Nitric acid [M+NO3]- (right click for options)'
      })
    })

    it('names the collection with no sample open', () => {
      const crumbs = locationCrumbs({ ...toSample, samples: [], collection: COLLECTION })

      expect(levels(crumbs)).toEqual(['workspace', 'dataset', 'batch', 'collection'])
      expect(crumbs[3].current).toBe(true)
    })

    it('names an ion only under its collection', () => {
      expect(levels(locationCrumbs({ ...toSample, ion: ION }))).not.toContain('ions')
    })

    it('says what a collection without a description is', () => {
      const crumb = locationCrumbs({
        ...toSample,
        collection: { ...COLLECTION, target_collection_description: null }
      })[4]

      expect(crumb.tooltip).toBe(
        'Calibrants\nTarget collection (calibrant) (right click for options)'
      )
    })

    it('leaves the ledger row out', () => {
      expect(levels(locationCrumbs({ ...toSample, peak: PEAK }))).not.toContain('peak')
    })
  })

  describe('in the Assignments view', () => {
    const assignments = { ...toSample, mode: 'assignments', collection: COLLECTION, ion: ION }

    it("goes down to the sample ledger's focused row", () => {
      const crumbs = locationCrumbs({ ...assignments, peak: PEAK, peakFormula: 'HNO3NO3-' })

      expect(levels(crumbs)).toEqual(['workspace', 'dataset', 'batch', 'samples', 'peak'])
      expect(crumbs[4]).toMatchObject({
        label: 'HNO3NO3- · m/z 124.9837',
        record: PEAK,
        current: true
      })
    })

    it('names a row with no formula by its m/z', () => {
      const crumb = locationCrumbs({ ...assignments, peak: PEAK })[4]

      expect(crumb.label).toBe('m/z 124.9837')
      expect(crumb.tooltip).toBe("The ledger's row of the peak at m/z 124.9837")
    })

    it('ends at the sample with no row focused, the collection left out', () => {
      const crumbs = locationCrumbs(assignments)

      expect(levels(crumbs)).toEqual(['workspace', 'dataset', 'batch', 'samples'])
      expect(crumbs[3].current).toBe(true)
    })

    it('names no row without a sample', () => {
      expect(levels(locationCrumbs({ ...assignments, samples: [], peak: PEAK }))).toEqual([
        'workspace',
        'dataset',
        'batch'
      ])
    })
  })

  it('stops at the batch behind a destination', () => {
    const crumbs = locationCrumbs({ ...toSample, collection: COLLECTION, ion: ION, behind: true })

    expect(levels(crumbs)).toEqual(['workspace', 'dataset', 'batch'])
    expect(crumbs[2].current).toBe(true)
  })
})

// Which crumbs fold in the room the breadcrumb has (MAS-2021). The chain below
// takes 620px with every cut name at its floor of 50: workspace 70, dataset
// 80, batch 160, sample 120, ion 130 (its name whole), and 60 beside them.
describe('foldCrumbs', () => {
  const SIZES = {
    fixed: 60,
    floor: 50,
    button: 20,
    separator: 10,
    levels: [
      { level: 'workspace', name: 120, beside: 0 },
      { level: 'dataset', name: 90, beside: 10 },
      { level: 'batch', name: 260, beside: 90 },
      { level: 'samples', name: 30, beside: 70 },
      { level: 'ions', name: 100, beside: 10 }
    ]
  }
  const fold = (room, sizes = {}) => foldCrumbs({ ...SIZES, room, ...sizes })

  it.each([
    [620, false, []],
    [619, true, []],
    [570, true, []],
    [569, true, ['dataset']],
    // The crumb that opens the menu takes 30 of the dataset's 80.
    [520, true, ['dataset']],
    [519, true, ['dataset', 'batch']],
    [360, true, ['dataset', 'batch']],
    [359, true, ['dataset', 'batch', 'samples']],
    [100, true, ['dataset', 'batch', 'samples']]
  ])('in %ipx: the icon %s, folded %j', (room, icon, folded) => {
    expect(fold(room)).toMatchObject({ icon, folded })
  })

  it('cuts no name under the floor, a shorter one not at all, and the deepest never', () => {
    expect(fold(620).names).toEqual({
      workspace: 50,
      dataset: 50,
      batch: 50,
      samples: 30,
      ions: 100
    })
  })

  it('lets the deepest name be cut too where it need not be whole', () => {
    expect(fold(570, { whole: false })).toMatchObject({ icon: false, names: { ions: 50 } })
    expect(fold(569, { whole: false }).icon).toBe(true)
  })

  it('never folds the workspace when it is the deepest level', () => {
    expect(fold(10, { levels: SIZES.levels.slice(0, 1) })).toEqual({
      icon: false,
      folded: [],
      names: { workspace: 120 }
    })
  })
})
