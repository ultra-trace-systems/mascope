import { describe, expect, it } from 'vitest'

import {
  knownSpeciesSummary,
  knownSpeciesTooltip,
  knownSpeciesVerdict
} from '@/lib/batchKnownSpecies'

const record = (extra = {}) => ({
  species: { kind: 'library', label: '[(CH4N2O)3+H]+', ion_formula: 'C3H13N6O3+' },
  verdict: 'present',
  files: 6,
  present: 5,
  test_held: 1,
  held: null,
  members_rewritten: 4,
  files_by_reason: {},
  ...extra
})

describe('batchKnownSpecies', () => {
  it('reads the verdict off a batch peak, null where none stands', () => {
    expect(knownSpeciesVerdict({ known_species: record() })).toBe('present')
    expect(knownSpeciesVerdict({ known_species: null })).toBeNull()
    expect(knownSpeciesVerdict(null)).toBeNull()
  })

  it('names the species and the verdict', () => {
    expect(knownSpeciesSummary(record())).toBe('[(CH4N2O)3+H]+: present across the batch')
    expect(knownSpeciesSummary(record({ verdict: 'absent' }))).toBe(
      '[(CH4N2O)3+H]+: not confirmed for the batch'
    )
    expect(knownSpeciesSummary(record({ verdict: 'unpooled' }))).toBe(
      '[(CH4N2O)3+H]+: in too few samples to decide for the batch'
    )
    const listed = record({ species: { kind: 'listed', formula: 'C8H24O4Si4' } })
    expect(knownSpeciesSummary(listed)).toBe('C8H24O4Si4: present across the batch')
    expect(knownSpeciesSummary(null)).toBe('')
  })

  it('says what the claim wrote and which samples it kept, and why', () => {
    const text = knownSpeciesTooltip(
      record({ files_by_reason: { hand_assigned: 1, carries_lines: 2 } })
    )
    expect(text).toBe(
      '[(CH4N2O)3+H]+: present across the batch (a source ion). ' +
        "Its peak is in 5 of 6 samples, and the samples' own runs identified it as this species in 1 of them. " +
        'The batch assigned it as this species in 4 more samples. ' +
        'Left unchanged: 1 sample assigned by hand, 2 samples assigned a formula with isotope lines of its own.'
    )
  })

  it('says why a present species was not claimed', () => {
    expect(knownSpeciesTooltip(record({ held: 'vote_holds', members_rewritten: 0 }))).toMatch(
      /Not assigned in the other samples: the samples it could change are too few to change the batch peak's consensus\.$/
    )
  })

  it('says each sample keeps its own claim where the batch did not decide it', () => {
    const text = knownSpeciesTooltip(
      record({
        verdict: 'unpooled',
        present: 1,
        files_by_reason: { own_claim: 1 },
        species: { kind: 'listed', formula: 'C8H24O4Si4' }
      })
    )
    expect(text).toMatch(/\(listed as background\)\./)
    expect(text).toMatch(
      /Each sample keeps its own assignment: 1 sample identified it as this species\.$/
    )
    expect(text).not.toMatch(/The batch assigned it/)
  })

  it('says which samples an earlier batch decision claimed against the verdict', () => {
    const text = knownSpeciesTooltip(
      record({ verdict: 'absent', test_held: 0, files_by_reason: { batch_claim: 4 } })
    )
    expect(text).toMatch(/the samples' own runs identified it as this species in 0 of them\./)
    expect(text).toMatch(
      /Still assigned as this species from an earlier batch decision: 4 samples\.$/
    )
    expect(text).not.toMatch(/its own assignment/)
  })

  it('says apart the samples on their own claim and on an earlier decision', () => {
    const text = knownSpeciesTooltip(
      record({ verdict: 'absent', files_by_reason: { batch_claim: 2, own_claim: 1 } })
    )
    expect(text).toMatch(
      /Each sample keeps its own assignment: 1 sample identified it as this species\. Still assigned as this species from an earlier batch decision: 2 samples\.$/
    )
  })

  it('names a twin batch peak that claims the species, and samples it reads in', () => {
    const text = knownSpeciesTooltip(
      record({ held: 'twin', twin_of_mz: 193.1044, members_rewritten: 0, files_by_reason: {} })
    )
    expect(text).toMatch(
      /Not assigned in the other samples: another batch peak at this species' mass, at m\/z 193\.1044, carries the assignment\.$/
    )
    // A record without the m/z still says another batch peak claims.
    expect(
      knownSpeciesTooltip(record({ held: 'twin', members_rewritten: 0, files_by_reason: {} }))
    ).toMatch(
      /Not assigned in the other samples: another batch peak at this species' mass carries the assignment\.$/
    )
    expect(knownSpeciesTooltip(record({ files_by_reason: { reads_on_twin: 2 } }))).toMatch(
      /Left unchanged: 2 samples with this species on another batch peak at its mass\.$/
    )
  })

  it('is empty for no record', () => {
    expect(knownSpeciesTooltip(undefined)).toBe('')
  })
})
