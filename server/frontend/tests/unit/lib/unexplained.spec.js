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
  unexplainedSentence,
  withChosenReason
} from '@/lib/unexplained'

// Why a peak has no formula, in the views' words (MAS-1656): one sentence per
// reason, the refused formulas as refused readings, the next step, and a run
// made before the record saying it did not record why.

const RUN = {
  config: {
    run_untargeted: true,
    peak_intensity_threshold: 1000,
    max_untargeted_peaks: 300,
    search_scope: { ceiling: 5000 },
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
    ['search_off', {}, /^Not searched: this run's untargeted search was on, but no ionization/],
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
    expect(searchedWith(null)).toEqual({
      elements: null,
      ppm: null,
      threshold: null,
      limit: null,
      untargeted: null,
      ceiling: null,
      atCeiling: false
    })
  })

  it("says which of the two left a peak unsearched, where the run's config says", () => {
    const off = searchedWith({ config: { ...RUN.config, run_untargeted: false } })
    expect(unexplainedSentence({ reason: 'search_off' }, off)).toBe(
      'Not searched: this run searched no formula. Its untargeted search was off, as on an ' +
        'arriving sample.'
    )
    expect(unexplainedSentence({ reason: 'search_off' }, searched)).toBe(
      "Not searched: this run's untargeted search was on, but no ionization of the sample's " +
        'polarity was open, so it searched no formula.'
    )
    // A run with no config names both.
    expect(unexplainedSentence({ reason: 'search_off' })).toMatch(
      /was off, as on an arriving sample, or no ionization/
    )
  })

  it('names the ceiling where it, not a limit the user set, left the peak out', () => {
    const unset = searchedWith({ config: { ...RUN.config, max_untargeted_peaks: null } })
    expect(unset.atCeiling).toBe(true)
    expect(unexplainedSentence({ reason: 'past_peak_limit' }, unset)).toBe(
      "Not searched: the peak is above the run's intensity threshold, but the ceiling on the " +
        'untargeted peaks a run searches, 5000, left it out.'
    )
    const atCap = searchedWith({ config: { ...RUN.config, max_untargeted_peaks: 5000 } })
    expect(atCap.atCeiling).toBe(true)
    expect(searchedWith(RUN).atCeiling).toBe(false)
    // A config that holds no limit at all (an import's) says nothing of one.
    expect(searchedWith({ config: { resolved_profile: {} } }).atCeiling).toBe(false)
    // Unset with no search scope recorded: the ceiling all the same, unnamed.
    const noScope = searchedWith({
      config: { ...RUN.config, search_scope: undefined, max_untargeted_peaks: null }
    })
    expect(unexplainedSentence({ reason: 'past_peak_limit' }, noScope)).toMatch(
      /the ceiling on the untargeted peaks a run searches left it out\.$/
    )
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
    expect(text(nextStep({ reason: 'past_peak_limit' }, 'sample', searchedWith(RUN)))).toBe(
      'Raise Max untargeted peaks in Assign sample, then assign the sample again.'
    )
    const off = searchedWith({ config: { ...RUN.config, run_untargeted: false } })
    expect(text(nextStep({ reason: 'search_off' }, 'sample', off))).toBe(
      'Turn on Untargeted search in Assign sample, then assign the sample again.'
    )
  })

  it('offers no switch that is already on, and none the batch has', () => {
    // On, and no ionization of the polarity open: the switch is no remedy.
    expect(nextStep({ reason: 'search_off' }, 'sample', searchedWith(RUN))).toBe(null)
    // A run whose config does not say.
    expect(nextStep({ reason: 'search_off' })).toBe(null)
    const off = searchedWith({ config: { ...RUN.config, run_untargeted: false } })
    expect(nextStep({ reason: 'search_off' }, 'batch', off)).toBe(null)
  })

  it('offers no limit to raise past the ceiling, or one it cannot read', () => {
    for (const limit of [null, 5000]) {
      const run = { config: { ...RUN.config, max_untargeted_peaks: limit } }
      expect(nextStep({ reason: 'past_peak_limit' }, 'sample', searchedWith(run))).toBe(null)
    }
    expect(nextStep({ reason: 'past_peak_limit' })).toBe(null)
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
      unexplained: {
        reason: 'below_height_limit',
        from: 'samples',
        samples: { below_height_limit: 3 }
      }
    })
    expect(notes[0]).toMatch(/its samples' reason that says the most about what was tried\.$/)
    expect(notes.at(-1)).toBe(
      'Lower Peak intensity threshold in Assignment settings… under Assign batch, then re-assign the batch.'
    )
  })

  it('offers no step it cannot stand behind: the peak limit, the search switch', () => {
    for (const reason of ['past_peak_limit', 'search_off']) {
      const notes = batchUnexplainedNotes({
        unexplained: { reason, from: 'samples', samples: { [reason]: 3 } }
      })
      expect(notes).toHaveLength(2)
      expect(notes.join(' ')).not.toMatch(/Raise|Turn on/)
    }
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

describe('withChosenReason', () => {
  const OPTIONS = reasonFilterOptions(['below_height_limit', 'search_off'])

  it('leaves the chips alone where none is on, or the one on is offered', () => {
    expect(withChosenReason(OPTIONS, null)).toBe(OPTIONS)
    expect(withChosenReason(OPTIONS, [])).toBe(OPTIONS)
    expect(withChosenReason(OPTIONS, ['search_off'])).toBe(OPTIONS)
  })

  it('keeps the chip that is on in its place once no row holds its reason', () => {
    expect(withChosenReason(OPTIONS, ['past_peak_limit']).map((o) => o.value)).toEqual([
      'past_peak_limit',
      'below_height_limit',
      'search_off'
    ])
    const searched = withChosenReason(OPTIONS, ['no_formula_in_window', 'every_candidate_refused'])
    expect(searched.map((o) => [o.value, o.reasons])).toEqual([
      ['searched', ['no_formula_in_window', 'every_candidate_refused']],
      ['below_height_limit', ['below_height_limit']],
      ['search_off', ['search_off']]
    ])
  })

  it('makes up no chip for reasons it does not know', () => {
    expect(withChosenReason(OPTIONS, ['nonsense'])).toBe(OPTIONS)
    expect(withChosenReason(OPTIONS, ['search_off', 'past_peak_limit'])).toBe(OPTIONS)
  })
})
