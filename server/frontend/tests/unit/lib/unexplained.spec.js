import { describe, it, expect } from 'vitest'

import {
  NOT_RECORDED,
  UNEXPLAINED_REASONS,
  batchUnexplainedNotes,
  nextStep,
  reasonFilterOptions,
  reasonOf,
  refusedRows,
  searchedWith,
  unexplainedRecord,
  unexplainedSentence
} from '@/lib/unexplained'

// Why a peak has no formula, in the views' words (MAS-1656): one sentence per
// reason, the refused formulas as refused readings, the next step, and a run
// made before the record saying it did not record why.

const RUN = {
  config: {
    peak_intensity_threshold: 1000,
    max_untargeted_peaks: 300,
    resolved_profile: {
      profile: 'bromide',
      element_ranges: 'C1-20 H0-40 O0-10',
      mz_precision_ppm: 2.5
    }
  }
}

describe('unexplainedSentence', () => {
  const searched = searchedWith(RUN)

  it.each([
    ['search_off', {}, /^Not searched: this run searched no formula\./],
    [
      'below_height_limit',
      {},
      /^Not searched: the peak is under the run's peak intensity threshold of /
    ],
    ['past_peak_limit', {}, /its limit of 300 on untargeted peaks left it out\.$/],
    [
      'no_formula_in_window',
      {},
      /^Searched over C1-20 H0-40 O0-10 within 2\.5 ppm: no formula of the opened elements/
    ],
    [
      'every_candidate_refused',
      { refused: 1 },
      /^Searched over C1-20 H0-40 O0-10 within 2\.5 ppm: 1 formula was found, and a test refused it\.$/
    ],
    [
      'reading_taken_away',
      { rule: 'envelope_claim' },
      /took it away: its compound's main peak was read as a neighbour's isotope line/
    ],
    ['cleared_by_hand', {}, /^A person's edit of another row/]
  ])('says %s in one sentence', (reason, extra, pattern) => {
    expect(unexplainedSentence({ reason, ...extra }, searched)).toMatch(pattern)
  })

  it('covers every reason of the closed list', () => {
    for (const reason of UNEXPLAINED_REASONS) {
      expect(unexplainedSentence({ reason }, searched)).not.toBe('')
    }
  })

  it('names no grid, window or limit a run did not record', () => {
    expect(unexplainedSentence({ reason: 'no_formula_in_window' })).toBe(
      'Searched: no formula of the opened elements has an ion within the window.'
    )
    expect(unexplainedSentence({ reason: 'past_peak_limit' })).not.toMatch(/limit of/)
    expect(unexplainedSentence({ reason: 'every_candidate_refused' })).toBe(
      'Searched: formulas were found, and a test refused every one.'
    )
    expect(searchedWith(null)).toEqual({ elements: null, ppm: null, threshold: null, limit: null })
  })
})

describe('unexplainedRecord', () => {
  it("reads the detail's record first, then the slim row's columns", () => {
    const stored = { reason: 'every_candidate_refused', refused: 3 }
    expect(unexplainedRecord({ unexplained: 'past_peak_limit' }, { unexplained: stored })).toBe(
      stored
    )
    expect(
      unexplainedRecord({
        unexplained: 'reading_taken_away',
        unexplained_rule: 'election',
        unexplained_refused: null,
        refused_candidates: null
      })
    ).toMatchObject({ reason: 'reading_taken_away', rule: 'election' })
  })

  it("reads a batch peak's record", () => {
    const record = { reason: 'search_off', from: 'samples', samples: { search_off: 2 } }
    expect(unexplainedRecord({ unexplained: record })).toBe(record)
    expect(reasonOf({ unexplained: record })).toBe('search_off')
  })

  it('reads none on an older run, and none from a reason off the list', () => {
    expect(unexplainedRecord({ unexplained: null }, {})).toBe(null)
    expect(unexplainedRecord({}, null)).toBe(null)
    expect(unexplainedRecord({ unexplained: 'a guess' })).toBe(null)
    expect(reasonOf({ unexplained: 'a guess' })).toBe(null)
    expect(NOT_RECORDED).toMatch(/did not record why/)
  })
})

describe('refusedRows', () => {
  it('lists each refused formula with its mass error and the test, nothing else', () => {
    const rows = refusedRows({
      reason: 'every_candidate_refused',
      refused_candidates: [
        { formula: 'C5H10O2', mz_error_ppm: 0.04, score: 0.9, refused_by: 'valence' },
        { formula: 'C6H4O', mz_error_ppm: null, refused_by: 'a new test' },
        { formula: null, refused_by: 'senior' }
      ]
    })
    expect(rows.map(({ formula, error, test }) => [formula, error, test])).toEqual([
      ['C5H10O2', '+0.0 ppm', 'valence'],
      ['C6H4O', '', 'a new test']
    ])
    // No tier, no level, no score: they are refused readings.
    expect(Object.keys(rows[0]).sort()).toEqual(['error', 'formula', 'test', 'testTooltip'])
    expect(refusedRows(null)).toEqual([])
  })
})

describe('nextStep', () => {
  const text = (step) => step.parts.map((part) => part.text).join('')

  it("leads a peak not searched to the run's limits", () => {
    expect(nextStep({ reason: 'below_height_limit' }).kind).toBe('limits')
    expect(text(nextStep({ reason: 'past_peak_limit' }))).toBe(
      'Raise Max untargeted peaks in Assign sample, then assign the sample again.'
    )
    expect(nextStep({ reason: 'search_off' }).kind).toBe('search')
  })

  it('leads no formula of the opened elements to the chemistry settings', () => {
    const step = nextStep({ reason: 'no_formula_in_window' }, 'batch')
    expect(step.kind).toBe('chemistry')
    expect(step.parts.filter((part) => part.bold).map((part) => part.text)).toEqual([
      'Formula range',
      'Chemistry profile',
      'Assignment settings…',
      'Assign batch'
    ])
  })

  it('offers none where a setting would not reach the peak', () => {
    for (const reason of ['every_candidate_refused', 'reading_taken_away', 'cleared_by_hand']) {
      expect(nextStep({ reason })).toBe(null)
    }
    expect(nextStep(null)).toBe(null)
  })
})

describe('batchUnexplainedNotes', () => {
  it("says whose result it is, its samples' reasons, the refused and the step", () => {
    const notes = batchUnexplainedNotes({
      unexplained: {
        reason: 'every_candidate_refused',
        from: 'batch_search',
        samples: { no_formula_in_window: 2, below_height_limit: 1 },
        refused: 2,
        refused_candidates: [{ formula: 'C4H4O4', mz_error_ppm: -1.26, refused_by: 'senior' }]
      }
    })
    expect(notes).toEqual([
      "Searched: 2 formulas were found, and a test refused every one. That is what the batch's own untargeted search found here.",
      "Its samples' runs: 2 no formula in the window, 1 under the threshold.",
      "Refused, not suggestions: C4H4O4 (-1.3 ppm, Senior's rules)."
    ])
  })

  it("names its samples' reason as theirs, with the next step", () => {
    const notes = batchUnexplainedNotes({
      unexplained: { reason: 'past_peak_limit', from: 'samples', samples: { past_peak_limit: 3 } }
    })
    expect(notes[0]).toMatch(/its samples' reason that says the most about what was tried\.$/)
    expect(notes.at(-1)).toBe(
      'Raise Max untargeted peaks in Assignment settings… under Assign batch, then re-assign the batch.'
    )
  })

  it('says nothing where the batch peak records nothing', () => {
    expect(batchUnexplainedNotes({ unexplained: null })).toEqual([])
  })
})

describe('reasonFilterOptions', () => {
  it('offers the searched peaks first, then each reason a row holds', () => {
    const options = reasonFilterOptions(['past_peak_limit', null, 'every_candidate_refused'])
    expect(options.map((option) => [option.value, option.reasons])).toEqual([
      ['searched', ['no_formula_in_window', 'every_candidate_refused']],
      ['every_candidate_refused', ['every_candidate_refused']],
      ['past_peak_limit', ['past_peak_limit']]
    ])
  })

  it('offers no searched chip where no row was searched, and nothing on an older run', () => {
    expect(reasonFilterOptions(['search_off']).map((option) => option.value)).toEqual([
      'search_off'
    ])
    expect(reasonFilterOptions([null, null])).toEqual([])
  })
})
