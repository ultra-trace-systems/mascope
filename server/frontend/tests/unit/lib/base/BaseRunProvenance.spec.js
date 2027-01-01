import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'

import BaseRunProvenance from '@/lib/base/BaseRunProvenance.vue'

// The badge that makes an imported assignment run distinguishable from one this
// deployment computed. It is load-bearing rather than decorative: the ledger
// defaults to the newest completed run whatever engine produced it, and an
// imported run bypasses the m/z verification gate an in-app run must pass. If
// this renders the same for both, neither of those is visible to a reader.

// PrimeVue's Tag stands in as a plain span carrying its value and severity, so
// assertions read the text and the severity the component chose.
const TagStub = {
  props: ['value', 'severity', 'icon'],
  template: '<span class="tag" :data-severity="severity" :data-icon="icon">{{ value }}</span>'
}

const mountBadge = (run, props = {}) =>
  mount(BaseRunProvenance, {
    props: { run, ...props },
    global: {
      stubs: { Tag: TagStub },
      directives: { tooltip: {} }
    }
  })

const IN_APP_RUN = {
  peak_assignment_run_id: 'run-1',
  engine: 'mascope',
  engine_version: '0.2.0',
  status: 'completed',
  tier_bands: { assigned: 0.8, candidate: 0.5 },
  calibration: null
}

const IMPORTED_RUN = {
  peak_assignment_run_id: 'run-2',
  engine: 'peaky',
  engine_version: '0.6.0',
  status: 'completed',
  tier_bands: { assigned: 0.6, candidate: 0.3 },
  calibration: { method: 'offset-aware', mascope_mz_verified: false }
}

// A run this deployment produced by copying another sample's assignments. It
// reaches the ledger through the import channel, so it carries a disclosure
// and no calibrated P(correct) - but it is this deployment's own work, and
// badging it as a foreign engine would misattribute it.
const COPIED_RUN = {
  peak_assignment_run_id: 'run-3',
  engine: 'mascope-copy',
  engine_version: '0.1.0',
  status: 'completed',
  tier_bands: { assigned: 0.8, candidate: 0.5 },
  calibration: {
    copy: {
      source_sample_item_id: 'si-source',
      source_sample_item_name: 'Curated Sample',
      mode: 'seeded_rescore',
      mapping: { mapped: 42, dropped_no_destination_peak: 3 }
    }
  }
}

describe('BaseRunProvenance', () => {
  it('renders nothing without a run', () => {
    expect(mountBadge(null).find('.tag').exists()).toBe(false)
  })

  it('names the in-app engine and shows no calibration chip', () => {
    const wrapper = mountBadge(IN_APP_RUN)
    const tags = wrapper.findAll('.tag')

    // One chip only: an in-app run's calibration state is the sample's own, and
    // the engine already refuses a sample whose m/z calibration is unverified.
    expect(tags).toHaveLength(1)
    expect(tags[0].text()).toBe('Mascope 0.2.0')
    expect(tags[0].attributes('data-severity')).toBe('secondary')
  })

  it('names the external engine and shows its calibration disclosure', () => {
    const wrapper = mountBadge(IMPORTED_RUN)
    const tags = wrapper.findAll('.tag')

    expect(tags).toHaveLength(2)
    expect(tags[0].text()).toBe('peaky 0.6.0')
    // Visually distinct from in-app: the whole point is that a reader can tell.
    expect(tags[0].attributes('data-severity')).toBe('info')
    expect(tags[1].text()).toBe('calibration · offset-aware')
  })

  it('reads the reserved in-app name case-insensitively, as the server reserves it', () => {
    // The server rejects 'Mascope' from an import for exactly this reason, so a
    // stored value in any casing is the in-app engine, never a foreign one.
    const wrapper = mountBadge({ ...IN_APP_RUN, engine: 'Mascope' })

    expect(wrapper.findAll('.tag')).toHaveLength(1)
    expect(wrapper.text()).toContain('Mascope')
  })

  it('treats a run with no engine as in-app, not as foreign', () => {
    // Rows predating the engine column were backfilled to the in-app identity;
    // a missing value means an old row, so badging it as external would be a lie.
    const wrapper = mountBadge({ ...IN_APP_RUN, engine: null })

    expect(wrapper.findAll('.tag')).toHaveLength(1)
    expect(wrapper.text()).toContain('Mascope')
  })

  it('warns when an imported run disclosed no calibration', () => {
    const wrapper = mountBadge({ ...IMPORTED_RUN, calibration: null })
    const tags = wrapper.findAll('.tag')

    expect(tags[1].text()).toBe('no calibration')
    expect(tags[1].attributes('data-severity')).toBe('warn')
  })

  it('says only that a disclosure exists when it names no method', () => {
    // `calibration` is stored verbatim and the server never reads into it, so
    // nothing guarantees a `method` key. Claiming one would be a wrong label.
    const wrapper = mountBadge({
      ...IMPORTED_RUN,
      calibration: { drift_ppm: 1.4, reference: 'internal standards' }
    })

    expect(wrapper.findAll('.tag')[1].text()).toBe('calibration disclosed')
  })

  it('ignores a calibration that is not an object', () => {
    const wrapper = mountBadge({ ...IMPORTED_RUN, calibration: 'yes' })

    expect(wrapper.findAll('.tag')[1].text()).toBe('no calibration')
  })

  it('treats an empty disclosure as no disclosure', () => {
    // The server accepts {} - it only refuses null - but it says nothing about
    // what was calibrated, so badging it "disclosed" would reassure falsely.
    const wrapper = mountBadge({ ...IMPORTED_RUN, calibration: {} })
    const chip = wrapper.findAll('.tag')[1]

    expect(chip.text()).toBe('no calibration')
    expect(chip.attributes('data-severity')).toBe('warn')
  })

  it('drops the version in compact mode, keeping the engine and calibration', () => {
    const wrapper = mountBadge(IMPORTED_RUN, { compact: true })
    const tags = wrapper.findAll('.tag')

    expect(tags[0].text()).toBe('peaky')
    expect(tags[1].text()).toBe('calibration')
  })

  it('puts the run tier bands on the engine tooltip, as percentages', () => {
    // A tier is only comparable across engines under the thresholds that
    // produced it, so the bands travel with the engine name - and named as
    // EVIDENCE bands, because the same 60% means one thing against a fit and
    // another against fit x plausibility.
    const wrapper = mountBadge(IMPORTED_RUN)

    expect(wrapper.vm.tierBandsText).toBe('Tier bands (evidence): assigned ≥ 60% · candidate ≥ 30%')
  })

  it('omits the bands rather than inventing them when the run carries none', () => {
    const wrapper = mountBadge({ ...IMPORTED_RUN, tier_bands: null })

    expect(wrapper.vm.tierBandsText).toBeNull()
  })

  // The app shows no calibrated probability while its curve is provisional
  // (step 3.4d), so no chip says which runs lack one.
  it('names no calibrated probability, for any run', () => {
    for (const run of [IMPORTED_RUN, IN_APP_RUN, COPIED_RUN]) {
      expect(mountBadge(run).vm.engineTooltip).not.toContain('P(correct)')
    }
  })

  it('survives a calibration blob it cannot serialize', () => {
    const circular = { method: 'loopy' }
    circular.self = circular

    const wrapper = mountBadge({ ...IMPORTED_RUN, calibration: circular })

    // The chip still names the method; the dump degrades rather than throwing
    // or rendering "[object Object]" as though it were the disclosure.
    expect(wrapper.findAll('.tag')[1].text()).toBe('calibration · loopy')
    expect(wrapper.vm.calibrationDump).toBe('(could not be displayed)')
  })

  it('bounds a very large disclosure', () => {
    const wrapper = mountBadge({
      ...IMPORTED_RUN,
      calibration: { method: 'big', blob: 'x'.repeat(5000) }
    })

    expect(wrapper.vm.calibrationDump.length).toBeLessThanOrEqual(1001)
    expect(wrapper.vm.calibrationDump.endsWith('…')).toBe(true)
  })

  describe('a copied run', () => {
    it('is presented as first-party, not as a foreign engine', () => {
      // The copy engine is reserved server-side exactly as the in-app name is,
      // so a run carrying it really was produced here. Rendering the raw
      // 'mascope-copy' with the "published by an external engine" chip would
      // misattribute this deployment's own work to an outside party.
      const wrapper = mountBadge(COPIED_RUN)
      const tags = wrapper.findAll('.tag')

      expect(tags[0].text()).toBe('Copy 0.1.0')
      expect(tags[0].attributes('data-severity')).toBe('secondary')
      expect(wrapper.vm.isExternal).toBe(false)
    })

    it('names the sample it was copied from', () => {
      expect(mountBadge(COPIED_RUN).vm.engineTooltip).toContain('Copied from sample Curated Sample')
    })

    it('says the formulas were copied but the evidence re-measured', () => {
      // The distinction the whole feature turns on: a copied tier is this
      // sample's own verdict, not the source's inherited one.
      const tooltip = mountBadge(COPIED_RUN).vm.engineTooltip

      expect(tooltip).toContain('re-measured against this sample')
    })

    it('shows its copy manifest where an import shows its calibration', () => {
      const wrapper = mountBadge(COPIED_RUN)
      const tags = wrapper.findAll('.tag')

      expect(tags).toHaveLength(2)
      expect(tags[1].text()).toBe('copy details')
      expect(wrapper.vm.calibrationTooltip).toContain('How this copy was made')
      // The manifest itself, not an import's calibration wording.
      expect(wrapper.vm.calibrationTooltip).toContain('source_sample_item_name')
      expect(wrapper.vm.calibrationTooltip).not.toContain('m/z calibration to be verified')
    })

    it('falls back to naming no sample rather than "undefined"', () => {
      // A future manifest reshape must degrade to the general statement.
      const wrapper = mountBadge({ ...COPIED_RUN, calibration: { copy: {} } })

      expect(wrapper.vm.engineTooltip).toContain('Copied from another sample of this batch')
      expect(wrapper.vm.engineTooltip).not.toContain('undefined')
    })

    it('keeps both chips distinct in compact mode', () => {
      const tags = mountBadge(COPIED_RUN, { compact: true }).findAll('.tag')

      expect(tags[0].text()).toBe('Copy')
      expect(tags[1].text()).toBe('details')
    })
  })
})

// A ledger derived from the batch peaks for a sample that has no run of its own
// (backend fold_view.py). The fold ran on this deployment, so it is first-party
// work, and it carries none of an import's disclosures - so none of an import's
// badges or warnings apply to it.
describe('BaseRunProvenance: a batch-derived ledger', () => {
  const DERIVED_RUN = {
    peak_assignment_run_id: 'fold-si-1',
    engine: 'batch',
    engine_version: '0.3.0',
    status: 'completed',
    tier_bands: null,
    calibration: null
  }

  it('is named for what it is and presented as first-party', () => {
    const wrapper = mountBadge(DERIVED_RUN)
    const tags = wrapper.findAll('.tag')
    expect(tags).toHaveLength(1)
    expect(tags[0].text()).toContain('Batch ledger')
    expect(tags[0].attributes('data-severity')).not.toBe('info')
  })

  it('carries none of the import warnings', () => {
    const wrapper = mountBadge(DERIVED_RUN)
    expect(wrapper.text()).not.toContain('calibration')
    expect(wrapper.text()).not.toContain('batch 0.3.0')
  })
})

// The chemistry an in-app run searched under, as it recorded it when it started
// (`config.resolved_profile`). A tier is read against the grid and window that
// chemistry set, so the chip travels with the run like the engine does.
describe('BaseRunProvenance: the chemistry', () => {
  const RESOLVED = {
    profile: 'BR',
    profile_label: 'Bromide CIMS',
    requested_profile: 'auto',
    context: 'ambient-air',
    context_label: 'Ambient air',
    requested_context: 'auto',
    element_ranges: 'C1-40 H0-80 N0-3 O0-18 S0-1 Cl0-2 Br0-2',
    element_ranges_source: 'profile',
    mz_precision_ppm: 3,
    mz_precision_source: 'profile',
    secondary_channels: ['[M+CO3]-'],
    unavailable_channels: []
  }
  const withChemistry = (resolved) => ({
    ...IN_APP_RUN,
    config: { run_untargeted: true, profile: 'auto', resolved_profile: resolved }
  })

  // Writes the tooltip's text onto the element, so a test can read it.
  const mountRecording = (run, props = {}) =>
    mount(BaseRunProvenance, {
      props: { run, ...props },
      global: {
        stubs: { Tag: TagStub },
        directives: {
          tooltip: {
            mounted: (el, binding) => el.setAttribute('data-tooltip', binding.value ?? ''),
            updated: (el, binding) => el.setAttribute('data-tooltip', binding.value ?? '')
          }
        }
      }
    })

  it('names the profile beside the engine, by its key where the row is dense', () => {
    const tags = mountBadge(withChemistry(RESOLVED)).findAll('.tag')
    expect(tags.map((tag) => tag.text())).toEqual(['Mascope 0.2.0', 'Bromide CIMS'])

    const compact = mountBadge(withChemistry(RESOLVED), { compact: true }).findAll('.tag')
    expect(compact.map((tag) => tag.text())).toEqual(['Mascope', 'BR'])
  })

  it('says what auto meant and what the chemistry set', () => {
    const chip = mountRecording(withChemistry(RESOLVED)).findAll('.tag')[1]
    expect(chip.attributes('data-tooltip')).toBe(
      [
        "Chemistry profile: Bromide CIMS, chosen from the sample's ionization mechanisms",
        "Chemistry context: Ambient air, the profile's default",
        'Element grid: C1-40 H0-80 N0-3 O0-18 S0-1 Cl0-2 Br0-2',
        'm/z window: 3 ppm',
        'Also searched through: [M+CO3]-'
      ].join('\n')
    )
  })

  // Step 3.6: on Auto the context is the one the sample's batch or dataset
  // names, where either names one.
  it.each([
    ['batch', 'Chemistry context: Chamber, the one set for the batch'],
    ['dataset', 'Chemistry context: Chamber, the one set for the dataset'],
    ['environment', "Chemistry context: Chamber, the one set by the sample's environments"],
    ['profile', "Chemistry context: Chamber, the profile's default"]
  ])('says where auto found a context the %s gave', (source, line) => {
    const chip = mountRecording(
      withChemistry({
        ...RESOLVED,
        context: 'chamber',
        context_label: 'Chamber',
        context_source: source
      })
    ).findAll('.tag')[1]
    expect(chip.attributes('data-tooltip').split('\n')).toContain(line)
  })

  // A run under environments read only the lists they select; one under none
  // (regimes null, or a run from before environments) read every list.
  it('names the lists a run read under its environments', () => {
    const tooltip = (record) =>
      mountRecording(withChemistry({ ...RESOLVED, ...record }))
        .findAll('.tag')[1]
        .attributes('data-tooltip')
        .split('\n')
    expect(
      tooltip({
        regimes: ['monoterpene_ox'],
        lists_read: [{ name: 'Contaminants' }, { name: 'Monoterpene oxidation' }]
      })
    ).toContain('Reference lists its environments select: Contaminants, Monoterpene oxidation')
    expect(tooltip({ regimes: null, lists_read: [{ name: 'Contaminants' }] }).join()).not.toContain(
      'Reference lists'
    )
  })

  it("says when a TOF's window was bounded by the sample's fitted width", () => {
    const chip = mountRecording(
      withChemistry({
        ...RESOLVED,
        mz_precision_ppm: 6.708,
        mz_precision_source: 'fitted_width',
        fitted_window: { class_mz_precision_ppm: 10, sigma_ppm: 1.118, mu_ppm: 0, sigmas: 6 }
      })
    ).findAll('.tag')[1]
    expect(chip.attributes('data-tooltip').split('\n')).toContain(
      "m/z window: 6.708 ppm (narrowed from 10 ppm by the scatter of the sample's own mass errors)"
    )
  })

  it('shows the channels of a run recorded in the legacy notation in the standard one', () => {
    const chip = mountRecording(
      withChemistry({ ...RESOLVED, secondary_channels: ['+CO3-'], unavailable_channels: ['-H+'] })
    ).findAll('.tag')[1]
    const lines = chip.attributes('data-tooltip').split('\n')
    expect(lines).toContain('Also searched through: [M+CO3]-')
    expect(lines).toContain(
      'Seen in the spectrum, but no ionization mechanism is set up for them, so not searched: [M-H]-'
    )
  })

  it('says which names and values the run was given rather than resolved', () => {
    const chip = mountRecording(
      withChemistry({
        ...RESOLVED,
        requested_profile: 'BR',
        requested_context: 'chamber',
        context: 'chamber',
        context_label: 'Chamber',
        element_ranges: 'C0-20 H0-40',
        element_ranges_source: 'config',
        mz_precision_ppm: 5,
        mz_precision_source: 'config',
        secondary_channels: [],
        unavailable_channels: ['[M+Br2]-']
      })
    ).findAll('.tag')[1]
    expect(chip.attributes('data-tooltip')).toBe(
      [
        'Chemistry profile: Bromide CIMS, chosen for this run',
        'Chemistry context: Chamber, chosen for this run',
        'Element grid: C0-20 H0-40 (set for this run)',
        'm/z window: 5 ppm (set for this run)',
        'Seen in the spectrum, but no ionization mechanism is set up for them, so not searched: [M+Br2]-'
      ].join('\n')
    )
  })

  it('names the identity profile as the absence it is', () => {
    const identity = {
      ...RESOLVED,
      profile: 'none',
      profile_label: 'None',
      requested_profile: 'none',
      context: 'none',
      context_label: 'None'
    }
    expect(mountBadge(withChemistry(identity)).findAll('.tag')[1].text()).toBe('No profile')
    expect(mountBadge(withChemistry(identity), { compact: true }).findAll('.tag')[1].text()).toBe(
      'no profile'
    )
    const chip = mountRecording(withChemistry(identity)).findAll('.tag')[1]
    expect(chip.attributes('data-tooltip')).toContain('Chemistry context: No context')
  })

  it('shows none for a run that recorded no chemistry', () => {
    // An import, a run from before profiles, and a config whose record is not one.
    for (const run of [
      IMPORTED_RUN,
      { ...IN_APP_RUN, config: { run_untargeted: true } },
      { ...IN_APP_RUN, config: { resolved_profile: ['BR'] } },
      { ...IN_APP_RUN, config: { resolved_profile: { profile: '' } } }
    ]) {
      expect(mountBadge(run).find('.chemistry').exists()).toBe(false)
    }
  })
})
