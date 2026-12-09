import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { reactive } from 'vue'

import PrimeVue from 'primevue/config'

// A stitched sample is calibrated scan range by scan range, and the fit the
// dialog previews says how each range came by its calibration. The dialog
// lists the ranges above the calibrants, and the calibrants say which range
// each was found in. The record the sample carries lists its ranges too, and
// where they read otherwise than the fit's - an applied fit made at other
// settings - the dialog lists both. A sample that is not stitched shows none.

const mocks = vi.hoisted(() => ({ fit: null, confirm: null, app: null }))

vi.mock('@/api', () => ({ api: { http: { get: vi.fn(), post: vi.fn() } } }))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/lib/mzFit', () => ({ useMzFit: () => mocks.fit }))
vi.mock('@/lib/panes', () => ({
  PaneSettingsCalibration: {
    name: 'PaneSettingsCalibration',
    props: ['sample', 'defaults'],
    template: '<div />'
  }
}))
vi.mock('@/lib/permissions', () => ({ canCalibrateInstruments: () => true }))
vi.mock('primevue/useconfirm', () => ({
  useConfirm: () => ({ require: (options) => (mocks.confirm = options) })
}))

import { api } from '@/api'
import DialogCalibration from '@/lib/dialogs/DialogCalibration.vue'

// Only the dialog's own logic is under test; PrimeVue's pieces are reduced to
// passthroughs that still render their slots and keep what they are given.
const passthrough = (name) => ({
  name,
  props: ['visible', 'header', 'field', 'label', 'value', 'severity', 'disabled'],
  template: '<div><slot /></div>'
})
// The table hands its rows to its columns, and a column renders its cell for
// each: enough of a table to read what the dialog puts in one.
const DataTable = {
  name: 'DataTable',
  props: ['value'],
  provide() {
    return { rows: () => this.value }
  },
  template: '<div><slot /></div>'
}
const Column = {
  name: 'Column',
  props: ['field', 'header'],
  inject: ['rows'],
  template:
    '<div><span v-for="(row, index) in rows()" :key="index"><slot name="body" :data="row" /></span></div>'
}
const stubs = {
  ...Object.fromEntries(
    ['Dialog', 'Message', 'Button', 'Listbox', 'ProgressSpinner'].map((name) => [
      name,
      passthrough(name)
    ])
  ),
  DataTable,
  Column
}

const SAMPLE = { sample_item_id: 'si-1', sample_item_name: 'composite', instrument: 'Orbi' }

const SEGMENTS = [
  {
    key: 'FTMS - p NSI Full ms [40.0000-138.0000] R=120000',
    label: 'm/z 40-138',
    source: 'anchors',
    origin: null,
    calibration_factor: 1 - 11.934e-6,
    quality: { n_points: 2 }
  },
  {
    key: 'FTMS - p NSI Full ms [66.0000-124.0000] R=120000',
    label: 'm/z 66-124',
    source: 'overlap',
    origin: 'm/z 40-138',
    calibration_factor: 1 - 11.517e-6,
    shared_ions: 26,
    note: 'No calibration peaks found',
    quality: null
  },
  {
    key: 'FTMS - p NSI Full ms [132.0000-460.0000] R=120000',
    label: 'm/z 132-460',
    source: 'borrowed',
    origin: 'm/z 40-138',
    calibration_factor: 1 - 11.934e-6,
    quality: null
  }
]

const point = (extra = {}) => ({
  mz: 62.9854,
  sample_peak_mz: 62.9861,
  match_mz_error: 11.3,
  calibration_mz: 62.9854,
  calibration_mz_error: -0.6,
  mz_error_diff: -10.7,
  calibrant_to_tic: 0.01,
  ...extra
})
const SUMMARY = { match_mz_error: 11.3, calibration_mz_error: 0.6, calibrant_to_tic: 0.01 }

const fitted = (quality, stats) => {
  const fit = reactive({
    current: { mode: 'one-point', quality, quality_issues: [], quality_gate: 'warn' },
    stats,
    status: 'success',
    error: null,
    mzCalibrationParams: {},
    affectedBatches: [],
    affectedSamples: [],
    compute: vi.fn(),
    loadInstrumentDefaults: vi.fn()
  })
  // What `useMzFit`'s does: the fit and what came with it are let go
  fit.unload = vi.fn(() => {
    Object.assign(fit, { status: null, current: null, error: null, stats: null })
  })
  return fit
}
// A fit as it arrives for a sample, once the dialog has asked for it
const arrives = (fit, quality, stats) =>
  Object.assign(fit, {
    current: { mode: 'one-point', quality, quality_issues: [], quality_gate: 'warn' },
    stats,
    status: 'success'
  })
// Defaults that are still being fetched, so that the refit has not started
const fetching = () => new Promise(() => {})

const mountDialog = (context = SAMPLE) =>
  mount(DialogCalibration, {
    props: { visible: true, context },
    global: { plugins: [PrimeVue], stubs }
  })

// The record a sample carries once a fit is applied
const record = (segments) => ({ status: 'ok', verified: true, quality: { n_points: 2, segments } })

const ranges = (wrapper) => wrapper.findAll('[data-testid="calibration-segments"] li')
const lists = (wrapper) =>
  wrapper.findAll('[data-testid="calibration-segments"] ul').map((list) => ({
    heading: list.element.previousElementSibling?.classList.contains('segment-heading')
      ? list.element.previousElementSibling.textContent
      : null,
    ranges: list.findAll('li').map((item) => item.text())
  }))
const headers = (wrapper) =>
  wrapper.findAllComponents({ name: 'Column' }).map((column) => column.props('header'))

describe('DialogCalibration', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.app = reactive({
      data: { sample: { focused: null }, workspace: { list: [] } },
      auth: { user: null },
      ui: { help: { set: vi.fn() } }
    })
  })

  it('lists the scan ranges of a stitched sample with how each was calibrated', () => {
    mocks.fit = fitted({ n_points: 2, segments: SEGMENTS }, [
      point({ segment: 0, segment_label: 'm/z 40-138' }),
      SUMMARY
    ])

    const wrapper = mountDialog()
    const listed = ranges(wrapper)

    expect(listed.map((item) => item.text())).toEqual([
      'm/z 40-138: fitted on 2 calibrants (-11.93 ppm).',
      'm/z 66-124: not fitted on calibrants of its own (no calibration peaks found); ' +
        'takes the calibration of m/z 40-138 across the 26 ions both ranges measure (-11.52 ppm).',
      'm/z 132-460: not fitted on calibrants of its own; takes the calibration of ' +
        'm/z 40-138 unchanged (-11.93 ppm).'
    ])
    // The range that took another's calibration unchanged stands out; the one
    // that took it across an overlap was checked against the ions it measures
    expect(listed.map((item) => item.classes('flagged'))).toEqual([false, false, true])
    // A sample with no record of its ranges shows the fit's alone, unheaded
    expect(lists(wrapper).map((list) => list.heading)).toEqual([null])
  })

  it('lists the ranges once where the fit repeats the one applied', () => {
    mocks.fit = fitted({ n_points: 2, segments: SEGMENTS }, [point(), SUMMARY])

    const wrapper = mountDialog({ ...SAMPLE, mz_calibration: record(SEGMENTS) })

    expect(lists(wrapper)).toHaveLength(1)
    expect(lists(wrapper)[0].heading).toBe(null)
    expect(lists(wrapper)[0].ranges).toHaveLength(3)
  })

  it('lists the ranges applied beside those of a fit that reads them otherwise', () => {
    // The pipeline fitted the reagent scan at a wider tolerance than the
    // dialog fits at, and found more calibrants there
    const applied = [{ ...SEGMENTS[0], quality: { n_points: 5 } }, ...SEGMENTS.slice(1)]
    mocks.fit = fitted({ n_points: 2, segments: SEGMENTS }, [point(), SUMMARY])

    const shown = lists(mountDialog({ ...SAMPLE, mz_calibration: record(applied) }))

    expect(shown.map((list) => list.heading)).toEqual(['Applied:', 'This fit:'])
    expect(shown[0].ranges[0]).toBe('m/z 40-138: fitted on 5 calibrants (-11.93 ppm).')
    expect(shown[1].ranges[0]).toBe('m/z 40-138: fitted on 2 calibrants (-11.93 ppm).')
  })

  it('lists the ranges applied where the fit here finds none', () => {
    // No range found calibrants at the dialog's settings: the fit ends in a
    // warning and lists no ranges, while the sample runs on a fit made at
    // wider ones, whose carried ranges its badge names
    mocks.fit = fitted({ n_points: 0 }, null)
    mocks.fit.status = 'warning'
    mocks.fit.error = 'No calibration peaks found'

    const shown = lists(mountDialog({ ...SAMPLE, mz_calibration: record(SEGMENTS) }))

    expect(shown).toHaveLength(1)
    expect(shown[0].heading).toBe('Applied:')
    expect(shown[0].ranges[1]).toContain('m/z 66-124: not fitted on calibrants of its own')
  })

  it('lists the ranges of the sample picked in a batch beside the batch list', async () => {
    const picked = { ...SAMPLE, mz_calibration: record(SEGMENTS) }
    api.http.get.mockResolvedValueOnce([picked])
    mocks.fit = fitted(null, null)
    mocks.fit.current = null

    const wrapper = mountDialog({ sample_batch_id: 'sb-1', sample_batch_name: 'composite' })
    await flushPromises()

    // In the column of the picked sample's results, not above the batch list
    expect(wrapper.find('.table-wrapper [data-testid="calibration-segments"]').exists()).toBe(true)
    expect(wrapper.find('.list-wrapper').exists()).toBe(true)
    // While the fit is under way, the ranges the sample runs on
    expect(lists(wrapper).map((list) => list.heading)).toEqual(['Applied:'])
    expect(lists(wrapper)[0].ranges).toHaveLength(3)
  })

  it('says which scan range each calibrant was found in', () => {
    mocks.fit = fitted({ n_points: 2, segments: SEGMENTS }, [
      point({ segment: 0, segment_label: 'm/z 40-138' }),
      SUMMARY
    ])

    const wrapper = mountDialog()

    expect(headers(wrapper)[0]).toBe('Scan range [m/z]')
    expect(headers(wrapper)).toHaveLength(8)
    // The range is shown by its name, and the summary row has none
    const table = wrapper.findComponent({ name: 'DataTable' }).text()
    // without the unit the header carries, on one line
    expect(table).toContain('40-138')
    expect(table).not.toContain('m/z 40-138')
    expect(wrapper.find('.range-cell').text()).toBe('40-138')
    expect(table).not.toContain('NaN')
  })

  it('names a scan range below the quality bar once, on its own line', () => {
    mocks.fit = fitted({ n_points: 2, segments: SEGMENTS }, [point(), SUMMARY])
    mocks.fit.current.quality_issues = [
      {
        code: 'points',
        message:
          'm/z 40-138: Fitted on 1 calibration point but moves the m/z axis 11.93 ppm from ' +
          'the acquisition axis; a fit nothing corroborates is trusted with a correction of ' +
          'at most 10 ppm.',
        segment: SEGMENTS[0].key
      },
      { code: 'residual', message: 'Mean m/z error after calibration is 1.20 ppm (limit 1 ppm).' }
    ]

    const wrapper = mountDialog()
    const warning = wrapper.find('[data-testid="calibration-quality-issues"]').text()
    const listed = ranges(wrapper)

    // The range's reason is its line, named once, and the line stands out
    expect(listed[0].text()).toBe(
      'm/z 40-138: fitted on 1 calibration point but moves the m/z axis 11.93 ppm from the ' +
        'acquisition axis; a fit nothing corroborates is trusted with a correction of at most ' +
        '10 ppm.'
    )
    expect(listed.map((item) => item.classes('flagged'))).toEqual([true, false, true])
    // The warning keeps what is the fit's own, and points to the list
    expect(warning).toContain('Mean m/z error after calibration is 1.20 ppm (limit 1 ppm).')
    expect(warning).toContain('One scan range misses it, marked below.')
    expect(warning).not.toContain('m/z 40-138')
  })

  it('folds the settings, named in one line, until they are asked for', async () => {
    mocks.fit = fitted({ n_points: 1 }, [point(), SUMMARY])
    mocks.fit.mzCalibrationParams = { match_score_min: 0, refine_window: 50 }

    const wrapper = mountDialog()
    const toggle = wrapper.find('[data-testid="calibration-settings-toggle"]')
    const pane = () => wrapper.findComponent({ name: 'PaneSettingsCalibration' })
    const summary = () => wrapper.find('[data-testid="calibration-settings-summary"]')

    expect(toggle.attributes('aria-expanded')).toBe('false')
    expect(pane().element.style.display).toBe('none')
    expect(summary().text()).toContain('Min. match score 0 · Refine window 50 ppm')

    await toggle.trigger('click')

    expect(toggle.attributes('aria-expanded')).toBe('true')
    expect(pane().element.style.display).toBe('')
    expect(summary().exists()).toBe(false)
  })

  // A TOF fit reads neither the match score nor the refine window: the
  // settings follow the sample the fit is made for, and show the TOF node's
  // search window and residual tolerance read-only, as the backend gave them
  const TOF_DEFAULTS = { search_window_ppm: 432, mz_error_tolerance: 17 }
  const TOF_PARAMS = {
    match_score_min: 0,
    refine_window: 100,
    isotope_abundance_min: 0.15,
    peak_intensity_min: 0,
    snr_threshold: 10,
    mz_error_tolerance: 17
  }

  it('names the settings a TOF sample is fitted with, and the read-only values', () => {
    mocks.fit = fitted({ n_points: 1 }, [point(), SUMMARY])
    mocks.fit.mzCalibrationParams = TOF_PARAMS
    mocks.fit.instrumentDefaults = TOF_DEFAULTS

    const wrapper = mountDialog({ ...SAMPLE, instrument_type: 'tof' })
    const summary = wrapper.find('[data-testid="calibration-settings-summary"]').text()
    const pane = wrapper.findComponent({ name: 'PaneSettingsCalibration' })

    expect(summary).not.toContain('Min. match score')
    expect(summary).not.toContain('Refine window')
    expect(summary).toContain('Search window 432 ppm · Residual tolerance 17 ppm')
    expect(pane.props('sample')).toMatchObject({ instrument_type: 'tof' })
    expect(pane.props('defaults')).toEqual(TOF_DEFAULTS)
  })

  it('names the five settings for an Orbitrap sample', () => {
    mocks.fit = fitted({ n_points: 1 }, [point(), SUMMARY])
    mocks.fit.mzCalibrationParams = { ...TOF_PARAMS, refine_window: 50 }
    mocks.fit.instrumentDefaults = { mz_error_tolerance: 5 }

    const wrapper = mountDialog({ ...SAMPLE, instrument_type: 'orbi' })
    const summary = wrapper.find('[data-testid="calibration-settings-summary"]').text()

    expect(summary).toContain('Min. match score 0 · Refine window 50 ppm')
    expect(summary).not.toContain('Search window')
    expect(
      wrapper.findComponent({ name: 'PaneSettingsCalibration' }).props('sample')
    ).toMatchObject({ instrument_type: 'orbi' })
  })

  it('shows the settings of the sample previewed in a batch', async () => {
    api.http.get.mockResolvedValueOnce([{ ...SAMPLE, instrument_type: 'tof' }])
    mocks.fit = fitted({ n_points: 1 }, [point(), SUMMARY])
    mocks.fit.mzCalibrationParams = TOF_PARAMS
    mocks.fit.instrumentDefaults = TOF_DEFAULTS

    const wrapper = mountDialog({ sample_batch_id: 'sb-1', sample_batch_name: 'ambient' })
    await flushPromises()

    const summary = wrapper.find('[data-testid="calibration-settings-summary"]').text()
    expect(summary).toContain('Search window 432 ppm')
    expect(summary).not.toContain('Min. match score')
    expect(
      wrapper.findComponent({ name: 'PaneSettingsCalibration' }).props('sample')
    ).toMatchObject({ instrument_type: 'tof' })
  })

  // A record transferred from two neighbouring fitted files
  const TRANSFERRED = {
    mode: 0,
    par: [2830.0, -9000.0],
    status: 'transferred',
    verified: true,
    transfer: {
      sources: [
        { sample_file_id: 'sf-a', gap_s: -360, weight: 0.4 },
        { sample_file_id: 'sf-b', gap_s: 240, weight: 0.6 }
      ],
      gap_s: 240,
      window_s: 1800
    }
  }

  it('says the calibration applied was transferred from neighbouring files', () => {
    mocks.fit = fitted({ n_points: 1 }, [point(), SUMMARY])

    const wrapper = mountDialog({ ...SAMPLE, mz_calibration: TRANSFERRED })

    const message = wrapper.find('[data-testid="calibration-transferred"]')
    expect(message.exists()).toBe(true)
    expect(message.text()).toContain(
      'Applied: m/z calibration transferred from the two nearest fitted files of the ' +
        'instrument, interpolated in time (the nearer 4 min away).'
    )
    expect(message.text()).toContain('a fit saved here replaces the transfer.')
  })

  it('says the calibration applied came from a fit that extrapolates', () => {
    mocks.fit = fitted({ n_points: 1 }, [point(), SUMMARY])
    const extrapolates =
      'Both its sources, the fitted files 6 min before it and 4 min after it, ' +
      "extrapolate: they were calibrated on 62\u2013188 Th, and this file's m/z " +
      'axis outside that span is not checked.'
    const record = {
      ...TRANSFERRED,
      transfer: {
        ...TRANSFERRED.transfer,
        sources: TRANSFERRED.transfer.sources.map((source) => ({
          ...source,
          issues: ['extrapolated'],
          span: [62, 188]
        }))
      },
      quality_issues: [{ code: 'extrapolated', message: extrapolates, sources: ['sf-a', 'sf-b'] }]
    }

    const wrapper = mountDialog({ ...SAMPLE, mz_calibration: record })

    const message = wrapper.find('[data-testid="calibration-transferred"]')
    expect(message.text()).toContain(
      'interpolated in time (the nearer 4 min away). ' +
        extrapolates +
        ' Its ionization mode has no calibrants of its own'
    )
  })

  it('says the sample picked in a batch runs on a transferred calibration', async () => {
    // The batch carries no record of its own: the message follows the
    // previewed sample.
    api.http.get.mockResolvedValueOnce([{ ...SAMPLE, mz_calibration: TRANSFERRED }])
    mocks.fit = fitted({ n_points: 1 }, [point(), SUMMARY])

    const wrapper = mountDialog({ sample_batch_id: 'sb-1', sample_batch_name: 'ambient' })
    await flushPromises()

    const message = wrapper.find('[data-testid="calibration-transferred"]')
    expect(message.exists()).toBe(true)
    expect(message.text()).toContain(
      'Applied: m/z calibration transferred from the two nearest fitted files'
    )
  })

  it('says nothing of a transfer for the sample picked in a batch fitted on its own', async () => {
    api.http.get.mockResolvedValueOnce([{ ...SAMPLE, mz_calibration: record(undefined) }])
    mocks.fit = fitted({ n_points: 1 }, [point(), SUMMARY])

    const wrapper = mountDialog({
      sample_batch_id: 'sb-1',
      sample_batch_name: 'ambient',
      mz_calibration: TRANSFERRED
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="calibration-transferred"]').exists()).toBe(false)
  })

  it('says nothing of a transfer for a sample fitted on its own', () => {
    mocks.fit = fitted({ n_points: 1 }, [point(), SUMMARY])

    const wrapper = mountDialog({ ...SAMPLE, mz_calibration: record(undefined) })

    expect(wrapper.find('[data-testid="calibration-transferred"]').exists()).toBe(false)
  })

  it('shows a sample that is not stitched as before', () => {
    mocks.fit = fitted({ n_points: 1 }, [point(), SUMMARY])

    const wrapper = mountDialog()

    expect(wrapper.find('[data-testid="calibration-segments"]').exists()).toBe(false)
    expect(headers(wrapper)).toHaveLength(7)
    expect(headers(wrapper)[0]).toBe('Isotope m/z')
  })

  it('lists every line a TOF fit chose from, the ones it left out included', () => {
    // The fit kept two lines and left the third out; its own rows are the
    // two it kept and its summary
    const points = [
      {
        ion: 'NO3-',
        target_mz: 61.98837,
        observed_mz: 61.98394,
        residual_ppm: 0.4,
        snr: 310.2,
        retained: true
      },
      {
        ion: 'HN2O6-',
        target_mz: 124.9887,
        observed_mz: 124.97953,
        residual_ppm: -0.3,
        snr: 64.0,
        retained: true
      },
      {
        ion: 'H2N3O9-',
        target_mz: 187.98402,
        observed_mz: 187.97716,
        residual_ppm: 38.6,
        snr: 21.4,
        retained: false
      }
    ]
    mocks.fit = fitted({ n_points: 2, points, span: [61.98837, 124.9887] }, [
      point({ mz: 61.98837, sample_peak_mz: 61.98394, calibrant_to_tic: 0.0712 }),
      point({ mz: 124.9887, sample_peak_mz: 124.97953, calibrant_to_tic: 0.0034 }),
      SUMMARY
    ])

    const wrapper = mountDialog()
    const rows = wrapper.findComponent({ name: 'DataTable' }).props('value')
    const column = (header) =>
      wrapper
        .findAllComponents({ name: 'Column' })
        .find((found) => found.props('header') === header)
        .findAll('span > span')
        .map((cell) => cell.text())

    expect(headers(wrapper)).toEqual([
      'Ion',
      'Isotope m/z',
      'Observed m/z',
      'Pre-calibration error [ppm]',
      'Calibrated m/z',
      'Post-calibration error [ppm]',
      'Error Δ [ppm]',
      'SNR',
      'Fraction of TIC',
      'Nearest peak [FWHM]',
      'Nearest peak / line',
      '¹³C below [FWHM]',
      '¹³C below: shift [ppm]',
      'In fit'
    ])
    expect(rows.map((row) => row.type)).toEqual(['point', 'point', 'point', 'summary'])
    expect(column('Ion')).toEqual(['NO3-', 'HN2O6-', 'H2N3O9-', '-'])
    // An ion's formula stays on one line
    expect(wrapper.findAll('.ion-cell').map((cell) => cell.text())).toEqual([
      'NO3-',
      'HN2O6-',
      'H2N3O9-'
    ])
    expect(column('Post-calibration error [ppm]')).toEqual(['0.40', '-0.30', '38.60', '0.60'])
    expect(column('SNR')).toEqual(['310', '64', '21', '-'])
    expect(column('In fit')).toEqual(['yes', 'yes', 'left out', '-'])
    // A kept line's share of the TIC is the fit's own row's, and a line left
    // out has none
    expect(column('Fraction of TIC')).toEqual(['7.12%', '0.34%', '-', '1.00%'])
    // The line left out reads as such, every cell of it
    expect(wrapper.findAll('.left-out-cell').map((cell) => cell.text())).toContain('H2N3O9-')
    expect(wrapper.findAll('.left-out-cell')).toHaveLength(9)
    expect(wrapper.find('.summary-cell').exists()).toBe(true)
    expect(wrapper.findComponent({ name: 'DataTable' }).text()).not.toContain('NaN')
  })

  it('lists the lines a TOF fit did not get, and what sits beside each point', () => {
    const points = [
      {
        ion: 'NO3-',
        target_mz: 61.98837,
        observed_mz: 61.98394,
        residual_ppm: 0.4,
        snr: 310.2,
        retained: true,
        neighbour: { mz: 62.0, offset_mz: 0.016, distance_fwhm: 0.5, ratio: 0.333 },
        c13_below: { mz: 60.98, distance_fwhm: 0.15, ratio: 5, shift_ppm: 3.24, bound: true }
      },
      {
        ion: 'HN2O6-',
        target_mz: 124.9887,
        observed_mz: 124.97953,
        residual_ppm: -0.3,
        snr: 64.0,
        retained: true,
        neighbour: { mz: 126.0, offset_mz: 1.0, distance_fwhm: 24.0, ratio: 0.02 },
        c13_below: { mz: 123.98, distance_fwhm: 1.2, ratio: 0.1, shift_ppm: -0.04, bound: false }
      }
    ]
    const missing = [
      { ion: 'Br-', target_mz: 78.91834, capped: true },
      { ion: 'H2N3O9-', target_mz: 187.98402, capped: false }
    ]
    mocks.fit = fitted({ n_points: 2, points, missing, span: [61.98837, 124.9887] }, [
      point({ mz: 61.98837, sample_peak_mz: 61.98394, calibrant_to_tic: 0.0712 }),
      point({ mz: 124.9887, sample_peak_mz: 124.97953, calibrant_to_tic: 0.0034 }),
      SUMMARY
    ])

    const wrapper = mountDialog()
    const column = (header) =>
      wrapper
        .findAllComponents({ name: 'Column' })
        .find((found) => found.props('header') === header)
        .findAll('span > span')
        .map((cell) => cell.text())

    // By m/z: the capped bromide line between the two points, the trimer last
    expect(column('Ion')).toEqual(['NO3-', 'Br-', 'HN2O6-', 'H2N3O9-', '-'])
    expect(column('In fit')).toEqual(['yes', 'left out by the cap', 'yes', 'not matched', '-'])
    expect(column('Nearest peak [FWHM]')).toEqual(['0.50', '-', '24.00', '-', '-'])
    expect(column('Nearest peak / line')).toEqual(['0.33', '-', '0.020', '-', '-'])
    // The 13C line's distance beside its shift: the shift is an unresolved
    // line's, and overstates for a resolved one
    expect(column('¹³C below [FWHM]')).toEqual(['0.15', '-', '1.20', '-', '-'])
    expect(column('¹³C below: shift [ppm]')).toEqual(['up to +3.2', '-', '-0.0', '-', '-'])
    expect(column('Observed m/z')[1]).toBe('-')
    // A missing line reads as no part of the fit, column by column; no
    // reading marks a row
    expect(wrapper.findAll('.left-out-cell').map((cell) => cell.text())).toEqual([
      'Br-',
      'H2N3O9-',
      '78.9183',
      '187.9840',
      'left out by the cap',
      'not matched'
    ])
    expect(wrapper.findComponent({ name: 'DataTable' }).text()).not.toContain('NaN')
  })

  it('shows a fit that lists no points by the rows it sent, as before', () => {
    // An Orbitrap fit, or a TOF fit from a server older than the points
    mocks.fit = fitted({ n_points: 2 }, [point(), point({ mz: 80.0 }), SUMMARY])

    const wrapper = mountDialog()
    const rows = wrapper.findComponent({ name: 'DataTable' }).props('value')

    expect(headers(wrapper)).not.toContain('Ion')
    expect(headers(wrapper)).not.toContain('In fit')
    expect(rows.map((row) => row.type)).toEqual(['stat', 'stat', 'summary'])
    expect(wrapper.findAll('.summary-cell').length).toBeGreaterThan(0)
    expect(wrapper.find('.left-out-cell').exists()).toBe(false)
  })

  it('waits on a fit under way, and on none that warned before it had calibrants', () => {
    mocks.fit = fitted(null, null)
    mocks.fit.current = null
    const shown = () => {
      const wrapper = mountDialog()
      return {
        spinner: wrapper.findComponent({ name: 'ProgressSpinner' }).exists(),
        errors: wrapper
          .findAllComponents({ name: 'Message' })
          .filter((message) => message.props('severity') === 'error').length
      }
    }

    for (const status of [null, 'pending']) {
      mocks.fit.status = status
      expect(shown()).toEqual({ spinner: true, errors: 0 })
    }
    // A fit that found no calibrants ends in a warning with no rows: it is
    // done, and the warning says why, alone
    mocks.fit.status = 'warning'
    mocks.fit.error = 'No calibration peaks found'
    expect(shown()).toEqual({ spinner: false, errors: 0 })
    mocks.fit.status = 'error'
    expect(shown()).toEqual({ spinner: false, errors: 1 })
  })

  it('shows no fit of the sample before beside a sample it is opened on again', async () => {
    // The dialog stays mounted between openings, and the refit waits on the
    // next sample's defaults: until it starts, the fit is the last sample's
    mocks.fit = fitted({ n_points: 2, segments: SEGMENTS }, [point(), SUMMARY])
    mocks.fit.loadInstrumentDefaults = vi.fn(fetching)
    const applied = [{ ...SEGMENTS[0], quality: { n_points: 5 } }, ...SEGMENTS.slice(1)]
    const next = { ...SAMPLE, sample_item_id: 'si-2', mz_calibration: record(applied) }
    const wrapper = mount(DialogCalibration, {
      props: { visible: false, context: next },
      global: { plugins: [PrimeVue], stubs }
    })

    await wrapper.setProps({ visible: true })
    await flushPromises()

    // The sample's own record, and no fit until its own is made
    expect(lists(wrapper).map((list) => list.heading)).toEqual(['Applied:'])
    expect(wrapper.findComponent({ name: 'DataTable' }).exists()).toBe(false)
  })

  it('shows no fit of the sample picked before beside the one picked next', async () => {
    const applied = [{ ...SEGMENTS[0], quality: { n_points: 5 } }, ...SEGMENTS.slice(1)]
    const first = { ...SAMPLE, mz_calibration: record(SEGMENTS) }
    const second = { ...SAMPLE, sample_item_id: 'si-2', mz_calibration: record(applied) }
    api.http.get.mockResolvedValueOnce([first, second])
    mocks.fit = fitted(null, null)
    mocks.fit.current = null
    const wrapper = mountDialog({ sample_batch_id: 'sb-1', sample_batch_name: 'composite' })
    await flushPromises()
    arrives(mocks.fit, { n_points: 2, segments: SEGMENTS }, [point(), SUMMARY])
    await flushPromises()
    // The first sample's fit repeats its record
    expect(lists(wrapper).map((list) => list.heading)).toEqual([null])

    mocks.fit.loadInstrumentDefaults = vi.fn(fetching)
    wrapper.findComponent({ name: 'Listbox' }).vm.$emit('update:modelValue', second)
    await flushPromises()

    expect(lists(wrapper).map((list) => list.heading)).toEqual(['Applied:'])
    expect(lists(wrapper)[0].ranges[0]).toBe('m/z 40-138: fitted on 5 calibrants (-11.93 ppm).')
  })

  it('lists nothing while there is no fit', () => {
    mocks.fit = fitted(null, null)
    mocks.fit.current = null

    const wrapper = mountDialog()

    expect(wrapper.find('[data-testid="calibration-segments"]').exists()).toBe(false)
  })

  // The dialog is not modal: the sample table under it stays usable, and the
  // sample it is open on can change while it is open. It then follows the new
  // sample as it does on opening: the fit shown goes, the sample's instrument
  // defaults are loaded, then one fit of it starts.
  const OTHER = { ...SAMPLE, sample_item_id: 'si-2', sample_item_name: 'ambient' }
  // What the dialog asks of the fit, in order, and what it shows when it asks
  // for the defaults
  const following = (fit) => {
    const calls = []
    fit.unload.mockImplementation(() => {
      calls.push('unload')
      Object.assign(fit, { status: null, current: null, error: null, stats: null })
    })
    fit.loadInstrumentDefaults = vi.fn(async (sample) => {
      calls.push(['defaults', sample.sample_item_id, { current: fit.current, stats: fit.stats }])
      // Defaults that move a setting, as an instrument's do: not a user's edit
      fit.mzCalibrationParams.refine_window = (fit.mzCalibrationParams.refine_window ?? 0) + 1
    })
    fit.compute = vi.fn(async (sample) => calls.push(['fit', sample.sample_item_id]))
    return calls
  }
  // Opened on a sample, as the app opens it, with that sample's fit landed
  const openOn = async (context = SAMPLE) => {
    const wrapper = mount(DialogCalibration, {
      props: { visible: false, context },
      global: { plugins: [PrimeVue], stubs }
    })
    await wrapper.setProps({ visible: true })
    await flushPromises()
    arrives(mocks.fit, { n_points: 2 }, [point(), SUMMARY])
    await flushPromises()
    return wrapper
  }
  const asked = (calls) => calls.map((call) => (Array.isArray(call) ? call.slice(0, 2) : call))
  const NOTHING_SHOWN = { current: null, stats: null }

  it('follows another sample given while it is open', async () => {
    mocks.fit = fitted({ n_points: 2 }, [point(), SUMMARY])
    const calls = following(mocks.fit)
    const wrapper = await openOn()
    calls.length = 0

    await wrapper.setProps({ context: OTHER })
    await flushPromises()

    // The first sample's fit is gone before the next one's defaults are
    // fetched, and one fit of it starts
    expect(asked(calls)).toEqual(['unload', ['defaults', 'si-2'], ['fit', 'si-2']])
    expect(calls[1][2]).toEqual(NOTHING_SHOWN)
    expect(wrapper.findComponent({ name: 'DataTable' }).exists()).toBe(false)
  })

  it('follows the focused sample once it is given no sample', async () => {
    mocks.fit = fitted({ n_points: 2 }, [point(), SUMMARY])
    const calls = following(mocks.fit)
    const wrapper = await openOn()
    calls.length = 0
    mocks.app.data.sample.focused = OTHER

    await wrapper.setProps({ context: null })
    await flushPromises()

    expect(asked(calls)).toEqual(['unload', ['defaults', 'si-2'], ['fit', 'si-2']])
    expect(calls[1][2]).toEqual(NOTHING_SHOWN)
  })

  it('keeps its fit for a reloaded row of the same sample', async () => {
    mocks.fit = fitted({ n_points: 2 }, [point(), SUMMARY])
    const calls = following(mocks.fit)
    const wrapper = await openOn()
    calls.length = 0

    await wrapper.setProps({ context: { ...SAMPLE, sample_item_name: 'renamed' } })
    await flushPromises()

    expect(calls).toEqual([])
    expect(wrapper.findComponent({ name: 'DataTable' }).exists()).toBe(true)
  })

  it('lets the fit go once it is closed, and starts none', async () => {
    mocks.fit = fitted({ n_points: 2 }, [point(), SUMMARY])
    const calls = following(mocks.fit)
    const wrapper = await openOn()
    calls.length = 0

    await wrapper.setProps({ visible: false })
    await wrapper.setProps({ context: OTHER })
    await flushPromises()

    expect(calls).toEqual([])
  })

  it("lets a sample's fit go when it is given a batch", async () => {
    let samples
    api.http.get.mockReturnValueOnce(new Promise((resolve) => (samples = resolve)))
    mocks.fit = fitted({ n_points: 2 }, [point(), SUMMARY])
    const calls = following(mocks.fit)
    const wrapper = await openOn()
    calls.length = 0

    await wrapper.setProps({ context: { sample_batch_id: 'sb-1', sample_batch_name: 'composite' } })
    await flushPromises()
    // The batch's samples are still loading: no fit is shown beside its name
    expect(calls).toEqual(['unload'])
    expect(wrapper.findComponent({ name: 'DataTable' }).exists()).toBe(false)

    samples([OTHER])
    await flushPromises()
    expect(asked(calls)).toEqual(['unload', 'unload', ['defaults', 'si-2'], ['fit', 'si-2']])
  })

  it('fits a sample given in place of a batch on its own defaults', async () => {
    api.http.get.mockResolvedValueOnce([{ ...SAMPLE, sample_item_id: 'si-9' }])
    mocks.fit = fitted({ n_points: 2 }, [point(), SUMMARY])
    const calls = following(mocks.fit)
    const wrapper = await openOn({ sample_batch_id: 'sb-1', sample_batch_name: 'composite' })
    calls.length = 0

    await wrapper.setProps({ context: OTHER })
    await flushPromises()

    expect(asked(calls)).toEqual(['unload', ['defaults', 'si-2'], ['fit', 'si-2']])
  })

  it("fits again on a user's edit of the settings once it follows a sample", async () => {
    mocks.fit = fitted({ n_points: 2 }, [point(), SUMMARY])
    const calls = following(mocks.fit)
    const wrapper = await openOn()
    await wrapper.setProps({ context: OTHER })
    await flushPromises()
    calls.length = 0

    mocks.fit.mzCalibrationParams.refine_window = 99
    await flushPromises()

    expect(asked(calls)).toEqual([['fit', 'si-2']])
  })

  it('fits only the sample given last while defaults are fetched', async () => {
    mocks.fit = fitted({ n_points: 2 }, [point(), SUMMARY])
    following(mocks.fit)
    const wrapper = await openOn()
    mocks.fit.compute.mockClear()
    const loading = []
    const defaults = mocks.fit.loadInstrumentDefaults
    mocks.fit.loadInstrumentDefaults = vi.fn(
      (sample) => new Promise((resolve) => loading.push(() => resolve(defaults(sample))))
    )

    await wrapper.setProps({ context: OTHER })
    await flushPromises()
    await wrapper.setProps({ context: { ...SAMPLE, sample_item_id: 'si-3' } })
    await flushPromises()
    // One at a time: the superseded start's load ends first, while the newer
    // one still waits for its defaults, which must not read as a user's edit.
    loading[0]()
    await flushPromises()
    loading[1]()
    await flushPromises()

    expect(mocks.fit.compute).toHaveBeenCalledTimes(1)
    expect(mocks.fit.compute).toHaveBeenCalledWith(
      expect.objectContaining({ sample_item_id: 'si-3' })
    )
  })

  // Applying a single sample's fit: `apply` refuses a fit made for another
  // sample, and then the dialog stays open on this one, says why, and fits it.
  const refusal = (wrapper) => wrapper.find('[data-testid="calibration-refused"]')
  for (const [applied, closes] of [
    [true, true],
    [false, false]
  ]) {
    it(`${closes ? 'closes' : 'stays open'} when the fit is ${applied ? '' : 'not '}applied`, async () => {
      mocks.fit = fitted({ n_points: 2 }, [point(), SUMMARY])
      mocks.fit.apply = vi.fn(async () => applied)
      mocks.confirm = null
      const wrapper = mountDialog()
      await flushPromises()

      wrapper.findAllComponents({ name: 'Button' }).at(-1).trigger('click')
      await mocks.confirm.accept()
      await flushPromises()

      expect(mocks.fit.apply).toHaveBeenCalledWith(SAMPLE, { acceptQualityIssues: false })
      expect(wrapper.emitted('update:visible') ?? []).toEqual(closes ? [[false]] : [])
      expect(refusal(wrapper).exists()).toBe(!applied)
      // A refused fit is let go, and this sample's own is started
      expect(mocks.fit.compute).toHaveBeenCalledTimes(applied ? 0 : 1)
      if (!applied) {
        expect(mocks.fit.unload).toHaveBeenCalled()
        expect(mocks.fit.compute).toHaveBeenCalledWith(SAMPLE)
        expect(refusal(wrapper).text()).toContain('the fit shown was not made for this sample')
      }
    })
  }

  it('says why an Apply was refused until the next fit lands', async () => {
    mocks.fit = fitted({ n_points: 2 }, [point(), SUMMARY])
    mocks.fit.apply = vi.fn(async () => false)
    mocks.confirm = null
    const wrapper = mountDialog()
    wrapper.findAllComponents({ name: 'Button' }).at(-1).trigger('click')
    await mocks.confirm.accept()
    await flushPromises()

    mocks.fit.status = 'pending'
    await flushPromises()
    expect(refusal(wrapper).exists()).toBe(true)

    arrives(mocks.fit, { n_points: 2 }, [point(), SUMMARY])
    await flushPromises()
    expect(refusal(wrapper).exists()).toBe(false)
  })

  it('starts no second fit when an Apply is refused while one is under way', async () => {
    mocks.fit = fitted({ n_points: 2 }, [point(), SUMMARY])
    // The fit under way let the one shown go after the confirmation opened
    mocks.fit.apply = vi.fn(async () => {
      mocks.fit.unload()
      return false
    })
    mocks.confirm = null
    const wrapper = mountDialog()
    wrapper.findAllComponents({ name: 'Button' }).at(-1).trigger('click')
    await mocks.confirm.accept()
    await flushPromises()

    expect(refusal(wrapper).exists()).toBe(true)
    expect(mocks.fit.compute).not.toHaveBeenCalled()
  })
})
