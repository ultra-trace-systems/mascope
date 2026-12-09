import { describe, it, expect, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import PrimeVue from 'primevue/config'

import {
  CALIBRATION_FIELDS,
  calibrationFields,
  calibrationFieldLabel,
  calibrationSettingsText
} from '@/lib/calibrationSettings'
import PaneSettingsCalibration from '@/lib/panes/PaneSettingsCalibration.vue'

// The base components' index reaches the app's runtime; the pane needs one
vi.mock('@/lib/base', async () => ({
  BaseParamField: (await import('@/lib/base/BaseParamField.vue')).default
}))

const PARAMS = {
  match_score_min: 0,
  refine_window: 50,
  isotope_abundance_min: 0.15,
  peak_intensity_min: 0,
  snr_threshold: 50
}

describe('calibrationSettingsText', () => {
  it('names every setting with its value and unit, in the order the pane shows them', () => {
    expect(calibrationSettingsText(PARAMS)).toBe(
      'Min. match score 0 · Refine window 50 ppm · Min. isotope abundance 0.15 · ' +
        'Min. peak intensity 0 · Min. signal-to-noise ratio 50'
    )
  })

  it('reads a setting not set yet as a dash', () => {
    expect(calibrationSettingsText({ ...PARAMS, refine_window: null })).toContain('Refine window –')
    expect(calibrationSettingsText(undefined).split(' · ')).toHaveLength(CALIBRATION_FIELDS.length)
  })
})

describe('calibrationFieldLabel', () => {
  it('puts a unit in brackets, as the pane always labelled it', () => {
    expect(CALIBRATION_FIELDS.map(calibrationFieldLabel)).toEqual([
      'Min. match score',
      'Refine window [ppm]',
      'Min. isotope abundance',
      'Min. peak intensity',
      'Min. signal-to-noise ratio'
    ])
  })
})

// A TOF fit reads neither the minimum match score nor the refine window: in
// their place the dialog shows the TOF node's search window and residual
// tolerance, read-only, as the backend's instrument defaults give them.
const TOF = { sample_item_id: 'si-t', instrument_type: 'tof' }
const ORBI = { sample_item_id: 'si-o', instrument_type: 'orbi' }
const TOF_PARAMS = {
  ...PARAMS,
  refine_window: 100,
  snr_threshold: 10,
  mz_error_tolerance: 15
}
// Values no restated constant would give, so a shown value can only be these
const TOF_DEFAULTS = { ...TOF_PARAMS, search_window_ppm: 432, mz_error_tolerance: 17 }

describe('calibrationFields', () => {
  it('gives an Orbitrap sample the five settings', () => {
    expect(calibrationFields(ORBI)).toEqual(CALIBRATION_FIELDS)
  })

  it('gives a sample of no known class the five settings, as before', () => {
    expect(calibrationFields(null)).toEqual(CALIBRATION_FIELDS)
    expect(calibrationFields({ instrument: 'unknown' })).toEqual(CALIBRATION_FIELDS)
  })

  it('gives a TOF sample three settings and two read-only lines', () => {
    const fields = calibrationFields(TOF)
    expect(fields.map(({ key }) => key)).toEqual([
      'isotope_abundance_min',
      'peak_intensity_min',
      'snr_threshold',
      'search_window_ppm',
      'mz_error_tolerance'
    ])
    expect(fields.filter((field) => field.readOnly).map(calibrationFieldLabel)).toEqual([
      'Search window [ppm]',
      'Residual tolerance [ppm]'
    ])
  })
})

describe('calibrationSettingsText for a TOF sample', () => {
  it('names the three settings and the two read-only values the backend gave', () => {
    expect(calibrationSettingsText(TOF_PARAMS, { sample: TOF, defaults: TOF_DEFAULTS })).toBe(
      'Min. isotope abundance 0.15 · Min. peak intensity 0 · Min. signal-to-noise ratio 10 · ' +
        'Search window 432 ppm · Residual tolerance 17 ppm'
    )
  })

  it('reads a read-only value as a dash until the defaults arrive', () => {
    expect(calibrationSettingsText(TOF_PARAMS, { sample: TOF })).toContain(
      'Search window – · Residual tolerance –'
    )
  })

  it('names the five settings for an Orbitrap sample', () => {
    expect(calibrationSettingsText(PARAMS, { sample: ORBI, defaults: TOF_DEFAULTS })).toBe(
      calibrationSettingsText(PARAMS)
    )
  })
})

const mountPane = (sample, defaults, params) =>
  mount(PaneSettingsCalibration, {
    props: { sample, defaults, mzCalibrationParams: { ...params } },
    global: { plugins: [PrimeVue] }
  })

// The labels the pane shows, in its order: an input's and a read-only line's
const shownLabels = (wrapper) => wrapper.findAll('label').map((label) => label.text())

describe('PaneSettingsCalibration', () => {
  it('shows an Orbitrap sample the five settings, none read-only', () => {
    const wrapper = mountPane(ORBI, null, PARAMS)

    expect(shownLabels(wrapper)).toEqual(CALIBRATION_FIELDS.map(calibrationFieldLabel))
    expect(wrapper.findAll('[data-testid^="calibration-read-only-"]')).toHaveLength(0)
  })

  it('shows a TOF sample neither the match score nor the refine window', () => {
    const wrapper = mountPane(TOF, TOF_DEFAULTS, TOF_PARAMS)

    expect(shownLabels(wrapper)).not.toContain('Min. match score')
    expect(shownLabels(wrapper)).not.toContain('Refine window [ppm]')
  })

  it("shows a TOF sample's search window and residual tolerance read-only, as the backend gave them", () => {
    const wrapper = mountPane(TOF, TOF_DEFAULTS, TOF_PARAMS)
    const line = (key) => wrapper.find(`[data-testid="calibration-read-only-${key}"] input`)

    expect(line('search_window_ppm').element.value).toBe('432')
    expect(line('search_window_ppm').attributes('readonly')).toBeDefined()
    expect(line('mz_error_tolerance').element.value).toBe('17')
    expect(line('mz_error_tolerance').attributes('readonly')).toBeDefined()
  })

  it('names in the summary line the settings it shows, for both kinds', () => {
    for (const [sample, defaults, params] of [
      [ORBI, null, PARAMS],
      [TOF, TOF_DEFAULTS, TOF_PARAMS]
    ]) {
      const named = calibrationSettingsText(params, { sample, defaults })
        .split(' · ')
        .map((part) => part.replace(/ [^ ]+( ppm)?$/, ''))
      const shown = shownLabels(mountPane(sample, defaults, params)).map((label) =>
        label.replace(/ \[ppm\]$/, '')
      )
      expect(named).toEqual(shown)
    }
  })
})
