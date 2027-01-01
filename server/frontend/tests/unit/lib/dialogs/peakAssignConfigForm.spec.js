import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { reactive } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

// The run configuration form, bound to the model its caller hands it (a
// batch's settings, or a launch seeded from them): the fields show and write
// that model, the reset control clears exactly the fields this form shows, and
// the chemistry says what `auto` resolves to. A form that reset fields it does
// not render would silently discard a setting the caller decided, from a button
// whose label promises nothing of the kind.

const SERVED = {
  run_untargeted: true,
  profile: 'auto',
  context: 'auto',
  mz_precision_ppm: 3,
  formula_ranges: 'C0-80 H0-160 O0-50 N0-20',
  max_untargeted_peaks: 300,
  peak_intensity_threshold: 0,
  max_alternatives: 5
}

const PRESETS = {
  profiles: [
    { name: 'BR', label: 'Bromide CIMS', polarity: '-', default_context: 'ambient-air' },
    { name: 'UR', label: 'Uronium (urea) CIMS', polarity: '+', default_context: 'uronium' },
    { name: 'none', label: 'None', polarity: '', default_context: 'none' }
  ],
  contexts: [
    { name: 'ambient-air', label: 'Ambient air', description: 'Outdoor air.' },
    { name: 'uronium', label: 'Uronium', description: 'Urea CIMS matrix.' },
    { name: 'none', label: 'None', description: 'No matrix prior.' }
  ]
}

const PARAMS_RESPONSE = {
  data: {
    data: {
      params: {
        peak_assignment: SERVED,
        peak_assignment_limits: {
          max_untargeted_peaks_ceiling: 2000,
          max_mz_precision_ppm: 50,
          max_alternatives_ceiling: 20
        },
        peak_assignment_presets: PRESETS,
        cheminfo_config: { DEBOUNCE_DELAY_MS: 800 }
      }
    }
  }
}

// Every request the form makes other than /params is a profile preview. What
// it answers is the test's to set: a list of records, or a function of the
// request for an answer that depends on it, arrives late or fails.
let previewAnswer
// What the batch's environments make of the lists, sent beside the records;
// undefined sends none, as a server from before environments.
let previewEnvironments
const previewCalls = []
const get = vi.fn((url, config) => {
  if (url === '/params') return Promise.resolve(PARAMS_RESPONSE)
  previewCalls.push({ url, params: config?.params, errors: config?.errors })
  const answer = typeof previewAnswer === 'function' ? previewAnswer(url, config) : previewAnswer
  return Promise.resolve(answer).then((records) => ({
    data: { data: records, environments: previewEnvironments }
  }))
})
vi.mock('@/api', () => ({ api: { http: { get: (...args) => get(...args) } } }))

// The help layer the form registers its cards on; none of it is under test here.
const help = {
  directive: () => ({ mounted() {}, unmounted() {} }),
  docUrl: (path = '') => `/docs/${path}`,
  right: () => ({})
}
vi.mock('@/stores', () => ({ useApp: () => ({ ui: { help } }) }))

const PeakAssignConfigForm = (await import('@/lib/dialogs/PeakAssignConfigForm.vue')).default
const { usePeakAssignParams } = await import('@/lib/peakAssignParams')

// Plain controls so the form can be driven without installing the PrimeVue
// plugin, keeping the props the assertions read observable.
const stubs = {
  Button: {
    props: ['label', 'disabled'],
    template: '<button :disabled="disabled">{{ label }}</button>'
  },
  ToggleSwitch: {
    props: ['modelValue'],
    emits: ['update:modelValue'],
    template: '<input type="checkbox" class="toggle" :checked="modelValue" />'
  },
  InputNumber: {
    props: ['modelValue', 'inputId', 'placeholder'],
    emits: ['update:modelValue'],
    template: '<input type="number" :id="inputId" :placeholder="placeholder" :value="modelValue" />'
  },
  InputText: {
    props: ['modelValue', 'invalid', 'placeholder'],
    emits: ['update:modelValue'],
    template:
      '<input class="text" :data-invalid="invalid" :placeholder="placeholder" :value="modelValue" @input="$emit(\'update:modelValue\', $event.target.value)" @blur="$emit(\'blur\')" />'
  },
  Select: {
    props: ['modelValue', 'options', 'inputId'],
    emits: ['update:modelValue'],
    template:
      '<select :id="inputId" :value="modelValue" @change="$emit(\'update:modelValue\', $event.target.value)"><option v-for="o in options" :key="o.value" :value="o.value">{{ o.label }}</option></select>'
  },
  Message: { template: '<div class="message"><slot /></div>' },
  FloatLabel: { template: '<div><slot /></div>' }
}

// The model the last form mounted without one of its own was bound to: the
// served defaults, as a caller seeds it.
let bound

// The tooltip a control carries, kept on its element where a test can read it.
const tooltip = {
  mounted(el, { value }) {
    el.dataset.tooltip = typeof value === 'string' ? value : (value?.value ?? '')
  },
  updated(el, { value }) {
    el.dataset.tooltip = typeof value === 'string' ? value : (value?.value ?? '')
  }
}

async function mountForm(props = {}) {
  bound = props.model ?? reactive({ ...SERVED })
  const wrapper = mount(PeakAssignConfigForm, {
    props: { ...props, model: bound },
    global: { stubs, directives: { tooltip } }
  })
  await flushPromises()
  return wrapper
}

const resetButton = (wrapper) =>
  wrapper.findAll('button').find((b) => b.text() === 'Reset to defaults')
const gridButton = (wrapper) =>
  wrapper.findAll('button').find((b) => b.text() === 'Use profile grid')
const gridReason = (wrapper) =>
  wrapper.find('[data-testid="profile-grid"]').attributes('data-tooltip')

beforeEach(() => {
  localStorage.clear()
  setActivePinia(createPinia())
  get.mockClear()
  previewCalls.length = 0
  previewAnswer = []
  previewEnvironments = undefined
})

describe('PeakAssignConfigForm', () => {
  it('loads the served defaults and bounds it offers', async () => {
    const store = usePeakAssignParams()
    await mountForm()

    expect(store.loaded).toBe(true)
    expect(store.defaults).toEqual(SERVED)
  })

  it('hides the switch the caller decides for itself', async () => {
    const shown = await mountForm()
    expect(shown.find('.toggle').exists()).toBe(true)

    const hidden = await mountForm({ hidden: ['run_untargeted'] })
    expect(hidden.find('.toggle').exists()).toBe(false)
  })
})

describe('PeakAssignConfigForm reset control', () => {
  it('is offered but inert while everything is still at the default', async () => {
    const wrapper = await mountForm()
    expect(resetButton(wrapper).attributes('disabled')).toBeDefined()
  })

  it('wakes up once a field is overridden, and puts it back', async () => {
    const wrapper = await mountForm()

    bound.max_alternatives = 9
    await wrapper.vm.$nextTick()
    expect(resetButton(wrapper).attributes('disabled')).toBeUndefined()

    await resetButton(wrapper).trigger('click')
    expect(bound.max_alternatives).toBe(SERVED.max_alternatives)
    await wrapper.vm.$nextTick()
    expect(resetButton(wrapper).attributes('disabled')).toBeDefined()
  })

  it('leaves a hidden field alone - it was never this form to set', async () => {
    // The batch's dialog hides the untargeted switch because its pass IS the
    // stage. Its reset must not reach a field the caller decided.
    const model = reactive({ ...SERVED, run_untargeted: false, mz_precision_ppm: 8 })

    const wrapper = await mountForm({ model, hidden: ['run_untargeted'] })
    await resetButton(wrapper).trigger('click')

    expect(model.mz_precision_ppm).toBe(SERVED.mz_precision_ppm)
    expect(model.run_untargeted).toBe(false)
  })

  it('stays inert when only a hidden field is overridden', async () => {
    const model = reactive({ ...SERVED, run_untargeted: false })

    const wrapper = await mountForm({ model, hidden: ['run_untargeted'] })
    expect(resetButton(wrapper).attributes('disabled')).toBeDefined()
  })
})

describe('PeakAssignConfigForm formula range', () => {
  it('marks a half-typed range invalid and keeps it out of the model', async () => {
    const wrapper = await mountForm()
    const field = wrapper.find('input.text')

    await field.setValue('C0-80 H0-')
    await field.trigger('blur')

    expect(wrapper.find('input.text').attributes('data-invalid')).toBe('true')
    expect(bound.formula_ranges).toBe(SERVED.formula_ranges)
  })

  it('commits a range that parses', async () => {
    const wrapper = await mountForm()
    const field = wrapper.find('input.text')

    await field.setValue('C0-40 H0-80 [15N]0-1')
    await field.trigger('blur')

    expect(bound.formula_ranges).toBe('C0-40 H0-80 [15N]0-1')
  })
})

// --- The chemistry ---------------------------------------------------------------

/** A preview record as the server serves it. */
function resolution(overrides = {}) {
  return {
    profile: 'BR',
    profile_label: 'Bromide CIMS',
    profile_polarity: '-',
    requested_profile: 'auto',
    context: 'ambient-air',
    context_label: 'Ambient air',
    requested_context: 'auto',
    element_ranges: 'C1-40 H0-80 N0-3 O0-18 S0-1 Cl0-2 Br0-2',
    polarity: '-',
    samples: 1,
    ...overrides
  }
}

const optionTexts = (wrapper, id) =>
  wrapper.findAll(`select#${id} option`).map((option) => option.text())
const resolvedText = (wrapper) => wrapper.find('[data-testid="chemistry-resolved"]')
const polarityWarning = (wrapper) => wrapper.find('[data-testid="chemistry-polarity"]')

describe('PeakAssignConfigForm chemistry', () => {
  it('offers auto and every served preset, the identity entries by their own names', async () => {
    const wrapper = await mountForm()

    expect(optionTexts(wrapper, 'assign_profile')).toEqual([
      'Auto',
      'Bromide CIMS',
      'Uronium (urea) CIMS',
      'No profile'
    ])
    expect(optionTexts(wrapper, 'assign_context')).toEqual([
      'Auto',
      'Ambient air',
      'Uronium',
      'No context'
    ])
  })

  it('asks nothing when the launch names no sample or batch', async () => {
    const wrapper = await mountForm()
    expect(previewCalls).toEqual([])
    expect(resolvedText(wrapper).exists()).toBe(false)
  })

  it("names what auto resolves to on the sample, asked with the launch's own names", async () => {
    previewAnswer = [resolution()]
    const wrapper = await mountForm({ sampleItemId: 'si-1' })

    // Asked once: /params landing turns an unknown value into auto, which is
    // what the question already assumed.
    expect(previewCalls).toEqual([
      {
        url: '/peak-assignments/sample/si-1/profile-preview',
        params: { profile: 'auto', context: 'auto' },
        // A failed lookup is said beside the form, not toasted.
        errors: 'inline'
      }
    ])
    expect(optionTexts(wrapper, 'assign_profile')[0]).toBe('Auto (Bromide CIMS)')
    expect(optionTexts(wrapper, 'assign_context')[0]).toBe('Auto (Ambient air)')
    const text = resolvedText(wrapper).text()
    expect(text).toContain('Searches as')
    expect(text).toContain('Bromide CIMS · Ambient air')
    expect(text).toContain("Chosen from the sample's ionization mechanisms.")
  })

  it('binds a chosen profile to the model and asks again', async () => {
    previewAnswer = (url, config) => [
      config.params.profile === 'UR'
        ? resolution({
            profile: 'UR',
            profile_label: 'Uronium (urea) CIMS',
            profile_polarity: '+',
            requested_profile: 'UR',
            context: 'uronium',
            context_label: 'Uronium',
            polarity: '+'
          })
        : resolution({ polarity: '+', profile: 'ESI_POS', profile_label: 'Positive ESI / APCI' })
    ]
    const wrapper = await mountForm({ sampleItemId: 'si-1' })

    await wrapper.find('select#assign_profile').setValue('UR')
    await flushPromises()

    expect(bound.profile).toBe('UR')
    expect(previewCalls.at(-1).params).toEqual({ profile: 'UR', context: 'auto' })
    // Auto is no longer the choice, so its option stops naming an answer...
    expect(optionTexts(wrapper, 'assign_profile')[0]).toBe('Auto')
    // ...while the context, still auto, names the profile's own.
    expect(optionTexts(wrapper, 'assign_context')[0]).toBe('Auto (Uronium)')
    expect(resolvedText(wrapper).text()).toContain("The context is the profile's default.")
  })

  // Step 3.6: on auto the context is the one the samples' batch or dataset
  // names, and the form says which named it.
  it.each([
    ['batch', 'The context is the one set for the batch.'],
    ['dataset', 'The context is the one set for the dataset.']
  ])('says the context on auto is the one the %s names', async (source, said) => {
    previewAnswer = [
      resolution({ context: 'chamber', context_label: 'Chamber', context_source: source })
    ]
    const wrapper = await mountForm({ sampleItemId: 'si-1' })

    expect(optionTexts(wrapper, 'assign_context')[0]).toBe('Auto (Chamber)')
    const text = resolvedText(wrapper).text()
    expect(text).toContain("Chosen from the sample's ionization mechanisms.")
    expect(text).toContain(said)
  })

  it('says nothing of the data where the context is named for the run', async () => {
    previewAnswer = [
      resolution({
        context: 'water',
        context_label: 'Water',
        requested_context: 'water',
        context_source: 'config'
      })
    ]
    const wrapper = await mountForm({ sampleItemId: 'si-1' })
    bound.context = 'none'
    await flushPromises()

    expect(resolvedText(wrapper).text()).not.toContain('set for')
  })

  it('puts a named chemistry back on auto with the other fields', async () => {
    const wrapper = await mountForm()
    bound.profile = 'BR'
    bound.context = 'none'
    await wrapper.vm.$nextTick()

    await resetButton(wrapper).trigger('click')
    expect(bound.profile).toBe('auto')
    expect(bound.context).toBe('auto')
  })

  it('shows the grid the run would search where the formula range is left empty', async () => {
    previewAnswer = [resolution()]
    const wrapper = await mountForm({ sampleItemId: 'si-1' })

    expect(wrapper.find('input.text').attributes('placeholder')).toBe(
      'C1-40 H0-80 N0-3 O0-18 S0-1 Cl0-2 Br0-2'
    )
  })

  it("lists each of a batch's answers with the samples it covers", async () => {
    previewAnswer = [
      resolution({ samples: 4 }),
      resolution({
        profile: 'ESI_NEG',
        profile_label: 'Negative ESI / APCI',
        context: 'none',
        context_label: 'None',
        element_ranges: 'C0-40 H0-80 N0-5 O0-20',
        samples: 1
      })
    ]
    const wrapper = await mountForm({ sampleBatchId: 'sb-1', hidden: ['run_untargeted'] })

    expect(previewCalls.at(-1).url).toBe('/peak-assignments/batch/sb-1/profile-preview')
    expect(optionTexts(wrapper, 'assign_profile')[0]).toBe('Auto (per sample)')
    const items = resolvedText(wrapper)
      .findAll('li')
      .map((item) => item.text())
    expect(items).toEqual([
      'Bromide CIMS · Ambient air · 4 samples',
      'Negative ESI / APCI · No context · 1 sample'
    ])
    expect(resolvedText(wrapper).text()).toContain(
      "Chosen from each sample's ionization mechanisms."
    )
    // No one grid to show when the samples search different ones.
    expect(wrapper.find('input.text').attributes('placeholder')).toBe(
      "From each sample's chemistry profile"
    )
  })

  it('shows the window the run would search at where the m/z precision is left empty', async () => {
    previewAnswer = [resolution({ mz_precision_ppm: 3 })]
    const wrapper = await mountForm({ sampleItemId: 'si-1' })

    expect(wrapper.find('input#mz_precision_ppm').attributes('placeholder')).toBe('3')
  })

  // One profile over two instrument classes: one grid, searched in two windows.
  it("names each answer's window where a batch's samples search at two", async () => {
    previewAnswer = [
      resolution({ samples: 4, mz_precision_ppm: 3 }),
      resolution({ samples: 1, mz_precision_ppm: 10 })
    ]
    const wrapper = await mountForm({ sampleBatchId: 'sb-1' })

    const items = resolvedText(wrapper)
      .findAll('li')
      .map((item) => item.text().replace(/\s+/g, ' '))
    expect(items).toEqual([
      'Bromide CIMS · Ambient air · 3 ppm · 4 samples',
      'Bromide CIMS · Ambient air · 10 ppm · 1 sample'
    ])
    expect(optionTexts(wrapper, 'assign_profile')[0]).toBe('Auto (Bromide CIMS)')
    expect(wrapper.find('input.text').attributes('placeholder')).toBe(
      'C1-40 H0-80 N0-3 O0-18 S0-1 Cl0-2 Br0-2'
    )
    expect(wrapper.find('input#mz_precision_ppm').attributes('placeholder')).toBe(
      "From each sample's chemistry profile"
    )
  })

  it('counts a batch that resolves alike as one answer', async () => {
    previewAnswer = [resolution({ samples: 6 })]
    const wrapper = await mountForm({ sampleBatchId: 'sb-1' })

    expect(resolvedText(wrapper).text()).toContain('All 6 samples search as')
    expect(optionTexts(wrapper, 'assign_profile')[0]).toBe('Auto (Bromide CIMS)')
  })

  it('warns when a named profile belongs to the other polarity from the sample', async () => {
    previewAnswer = [resolution({ requested_profile: 'BR', polarity: '+' })]
    const wrapper = await mountForm({ sampleItemId: 'si-1' })

    expect(polarityWarning(wrapper).text()).toBe(
      'Bromide CIMS is a negative-mode profile, and this sample is positive.'
    )
  })

  it("counts a batch's samples of the other polarity", async () => {
    previewAnswer = [
      resolution({ requested_profile: 'BR', polarity: '+', samples: 3 }),
      resolution({ requested_profile: 'BR', polarity: '-', samples: 2 })
    ]
    const wrapper = await mountForm({ sampleBatchId: 'sb-1' })

    expect(polarityWarning(wrapper).text()).toBe(
      'Bromide CIMS is a negative-mode profile, and 3 samples of this batch are positive.'
    )
  })

  it('does not warn for a profile of the same polarity, or for the identity profile', async () => {
    previewAnswer = [resolution()]
    const matching = await mountForm({ sampleItemId: 'si-1' })
    expect(polarityWarning(matching).exists()).toBe(false)

    previewAnswer = [
      resolution({
        profile: 'none',
        profile_label: 'None',
        profile_polarity: '',
        context: 'none',
        context_label: 'None',
        polarity: '+'
      })
    ]
    const identity = await mountForm({ sampleItemId: 'si-1' })
    expect(polarityWarning(identity).exists()).toBe(false)
    expect(resolvedText(identity).text()).toContain('No profile · No context')
  })

  it('keeps the later answer when an earlier one arrives last', async () => {
    let releaseFirst
    previewAnswer = (url, config) =>
      config.params.profile === 'UR'
        ? [
            resolution({
              profile: 'UR',
              profile_label: 'Uronium (urea) CIMS',
              profile_polarity: '+'
            })
          ]
        : new Promise((resolve) => {
            releaseFirst = () => resolve([resolution()])
          })
    const wrapper = await mountForm({ sampleItemId: 'si-1' })

    bound.profile = 'UR'
    await flushPromises()
    releaseFirst()
    await flushPromises()

    expect(resolvedText(wrapper).text()).toContain('Uronium (urea) CIMS')
    expect(resolvedText(wrapper).text()).not.toContain('Bromide CIMS')
  })

  describe('environments', () => {
    const LISTS = [
      { reference_source_id: 1, name: 'Contaminants', version: 'v1', read: true },
      { reference_source_id: 2, name: 'Isoprene oxidation', version: 'v1', read: false },
      { reference_source_id: 3, name: 'Monoterpene oxidation', version: 'v1', read: true }
    ]
    const environments = (values = {}) => ({
      environments: [
        { key: 'boreal-forest', label: 'Boreal forest', samples: 62 },
        { key: 'seaside', label: 'Seaside', samples: 3 }
      ],
      untagged: 0,
      regimes: ['biogenic_soa', 'monoterpene_ox'],
      lists: LISTS,
      stale: false,
      stale_samples: 0,
      ...values
    })

    it("shows the batch's environments and the lists they leave out", async () => {
      previewAnswer = [resolution({ samples: 65 })]
      previewEnvironments = environments()
      const wrapper = await mountForm({ sampleBatchId: 'sb-1' })

      expect(wrapper.find('[data-testid="chemistry-environments"]').text()).toBe(
        'Environments: Boreal forest (62 samples), Seaside (3 samples)'
      )
      expect(wrapper.find('[data-testid="chemistry-lists"]').text()).toBe(
        'Reads 2 of 3 reference lists. Leaves out Isoprene oxidation.'
      )
      expect(wrapper.find('[data-testid="chemistry-stale"]').exists()).toBe(false)
    })

    it('says every list is read where one sample has no environment', async () => {
      previewAnswer = [resolution({ samples: 66 })]
      previewEnvironments = environments({
        untagged: 1,
        regimes: null,
        lists: LISTS.map((entry) => ({ ...entry, read: true }))
      })
      const wrapper = await mountForm({ sampleBatchId: 'sb-1' })

      expect(wrapper.find('[data-testid="chemistry-environments"]').text()).toBe(
        'Environments: Boreal forest (62 samples), Seaside (3 samples), no environment (1 sample)'
      )
      expect(wrapper.find('[data-testid="chemistry-lists"]').text()).toBe(
        'Reads every reference list these samples can use: a sample has no environment.'
      )
    })

    it('says a sample reads every list it can where none is left out', async () => {
      previewAnswer = [resolution()]
      previewEnvironments = environments({
        lists: LISTS.map((entry) => ({ ...entry, read: true }))
      })
      const wrapper = await mountForm({ sampleItemId: 'si-1' })

      expect(wrapper.find('[data-testid="chemistry-lists"]').text()).toBe(
        'Reads every reference list this sample can use.'
      )
    })

    it('says nothing of environments where no sample carries one', async () => {
      previewAnswer = [resolution({ samples: 4 })]
      previewEnvironments = environments({ environments: [], untagged: 4, regimes: null })
      const wrapper = await mountForm({ sampleBatchId: 'sb-1' })

      expect(wrapper.find('[data-testid="chemistry-environments"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="chemistry-lists"]').exists()).toBe(false)
    })

    // Only the batch's regimes may have moved, so no sample is said to have
    // other environments; and the batch's pass leaves a sample with a run of
    // its own as that run read it.
    it.each([
      [
        { stale_samples: 3, stale_runs: 0 },
        "The batch's environments changed since 3 samples were last assigned. " +
          'Re-assign the batch to read the lists they select now.'
      ],
      [
        { stale_samples: 3, stale_runs: 1 },
        "The batch's environments changed since 3 samples were last assigned. " +
          'Re-assign the batch to read the lists they select now. ' +
          '1 sample has a run of its own: assign it again from the sample.'
      ],
      [
        { stale_samples: 2, stale_runs: 2 },
        "The batch's environments changed since 2 samples were last assigned. " +
          '2 samples have a run of their own: assign each again from the sample.'
      ]
    ])('warns when the environments changed since the assignment: %o', async (counts, said) => {
      previewAnswer = [resolution({ samples: 65 })]
      previewEnvironments = environments({ stale: true, ...counts })
      const wrapper = await mountForm({ sampleBatchId: 'sb-1' })

      expect(wrapper.find('[data-testid="chemistry-stale"]').text()).toBe(said)
    })

    it('warns of one sample in its own words', async () => {
      previewAnswer = [resolution()]
      previewEnvironments = environments({ stale: true, stale_samples: 1, stale_runs: 1 })
      const wrapper = await mountForm({ sampleItemId: 'si-1' })

      expect(wrapper.find('[data-testid="chemistry-stale"]').text()).toBe(
        "The batch's environments changed since this sample was last assigned. " +
          'Assign it again to read the lists they select now.'
      )
    })

    // A batch of tagged and untagged samples: each record counts where its
    // samples took the context from.
    it.each([
      ['a named profile', 'UR'],
      ['an auto profile', 'auto']
    ])('says a mixed batch takes its contexts two ways, under %s', async (_, profile) => {
      previewAnswer = [
        resolution({
          context: 'chamber',
          context_label: 'Chamber',
          context_source: 'environment',
          context_sources: { environment: 2 },
          environment_contexts: { one: 2 },
          samples: 2
        }),
        resolution({
          context_source: 'profile',
          context_sources: { profile: 1 },
          environment_contexts: { untagged: 1 }
        })
      ]
      const model = reactive({ ...SERVED, profile })
      const wrapper = await mountForm({ sampleBatchId: 'sb-1', model })

      const text = resolvedText(wrapper).text()
      expect(text).toContain(
        "Some samples take the context their environments name, the others their profile's default."
      )
      expect(text).not.toContain("The context is the profile's default.")
      expect(text).not.toContain('name different contexts')
    })

    it('says it of one answer its samples reach two ways, and of ones that disagree', async () => {
      previewAnswer = [
        resolution({
          context_source: 'environment',
          context_sources: { environment: 40, profile: 20 },
          environment_contexts: { one: 40, disagree: 20 },
          samples: 60
        })
      ]
      const wrapper = await mountForm({ sampleBatchId: 'sb-1' })

      const text = resolvedText(wrapper).text()
      expect(text).toContain('All 60 samples search as')
      expect(text).toContain(
        "the others their profile's default. Some samples' environments name different contexts."
      )
    })

    it("says an auto profile's default is used where the environments name no context", async () => {
      previewAnswer = [
        resolution({ context_sources: { profile: 1 }, environment_contexts: { none: 1 } })
      ]
      const wrapper = await mountForm({ sampleItemId: 'si-1' })

      expect(resolvedText(wrapper).text()).toContain("The context is the profile's default.")
    })

    it('names the environments as where the context came from', async () => {
      previewAnswer = [
        resolution({ context_source: 'environment', environment_contexts: { one: 1 } })
      ]
      const wrapper = await mountForm({ sampleItemId: 'si-1' })

      expect(resolvedText(wrapper).text()).toContain(
        "The context is the one set by the sample's environments."
      )
    })

    it("names auto's contexts per sample where environments named them", async () => {
      previewAnswer = [
        resolution({
          context_source: 'environment',
          environment_contexts: { one: 1 },
          samples: 61
        }),
        resolution({
          context: 'chamber',
          context_label: 'Chamber',
          context_source: 'environment',
          environment_contexts: { one: 1 },
          samples: 20
        })
      ]
      const wrapper = await mountForm({ sampleBatchId: 'sb-1' })

      expect(optionTexts(wrapper, 'assign_context')[0]).toBe('Auto (per sample)')
      expect(resolvedText(wrapper).text()).toContain(
        "The context is the one set by each sample's environments."
      )
    })

    it('says so when the environments name different contexts', async () => {
      previewAnswer = [
        resolution({ context_source: 'profile', environment_contexts: { disagree: 1 } })
      ]
      const wrapper = await mountForm({ sampleItemId: 'si-1' })

      expect(resolvedText(wrapper).text()).toContain(
        "The sample's environments name different contexts, so the profile's default is used."
      )
    })
  })

  it('says so when the chemistry could not be looked up', async () => {
    previewAnswer = () => Promise.reject(new Error('offline'))
    const wrapper = await mountForm({ sampleItemId: 'si-1' })

    expect(resolvedText(wrapper).text()).toBe(
      'Could not look up the chemistry. The run works it out when it starts.'
    )
    expect(optionTexts(wrapper, 'assign_profile')[0]).toBe('Auto')
  })
})

// --- A caller's model: the batch's settings, or a launch seeded from them ------

describe('PeakAssignConfigForm bound to a model', () => {
  const model = (values = {}) => reactive({ ...SERVED, ...values })

  it('shows and writes the model, not the per-user store', async () => {
    const store = usePeakAssignParams()
    await store.ensureLoaded()
    store.params.mz_precision_ppm = 8
    const values = model({ max_untargeted_peaks: 120 })

    const wrapper = await mountForm({ model: values })
    const field = wrapper.find('#max_untargeted_peaks')
    expect(field.element.value).toBe('120')
    expect(wrapper.find('#mz_precision_ppm').element.value).toBe('3')

    await wrapper.find('select#assign_profile').setValue('BR')
    expect(values.profile).toBe('BR')
    expect(store.params.mz_precision_ppm).toBe(8)
  })

  it('resets the model to the defaults and leaves the store alone', async () => {
    const store = usePeakAssignParams()
    await store.ensureLoaded()
    store.params.mz_precision_ppm = 8
    const values = model({ mz_precision_ppm: 5, max_alternatives: 1 })

    const wrapper = await mountForm({ model: values, hidden: ['run_untargeted'] })
    expect(resetButton(wrapper).attributes('disabled')).toBeUndefined()
    await resetButton(wrapper).trigger('click')

    expect(values.mz_precision_ppm).toBe(SERVED.mz_precision_ppm)
    expect(values.max_alternatives).toBe(SERVED.max_alternatives)
    expect(store.params.mz_precision_ppm).toBe(8)
    await wrapper.vm.$nextTick()
    expect(resetButton(wrapper).attributes('disabled')).toBeDefined()
  })

  it('keeps the untargeted fields live where the switch is hidden', async () => {
    // A batch's pass is the untargeted search: whatever run_untargeted holds,
    // its fields are the batch's to set.
    const hidden = await mountForm({
      model: model({ run_untargeted: false }),
      hidden: ['run_untargeted']
    })
    expect(hidden.find('#mz_precision_ppm').attributes('disabled')).toBeUndefined()

    const shown = await mountForm({ model: model({ run_untargeted: false }) })
    expect(shown.find('#mz_precision_ppm').attributes('disabled')).toBeDefined()
  })

  it('clears the range back to empty, and commit() says whether it parses', async () => {
    const wrapper = await mountForm({ model: model({ formula_ranges: 'C0-10' }) })
    const field = wrapper.find('input.text')

    await field.setValue('C0-')
    expect(wrapper.vm.commit()).toBe(false)
    expect(bound.formula_ranges).toBe('C0-10')

    await field.setValue('')
    expect(wrapper.vm.commit()).toBe(true)
    expect(bound.formula_ranges).toBeNull()

    // Reseeded by its caller, the field follows.
    bound.formula_ranges = 'C0-20 H0-40'
    await wrapper.vm.$nextTick()
    expect(wrapper.find('input.text').element.value).toBe('C0-20 H0-40')
    bound.formula_ranges = null
    await wrapper.vm.$nextTick()
    expect(wrapper.find('input.text').element.value).toBe('')
  })

  it('is read-only with the reason, and offers no reset', async () => {
    const wrapper = await mountForm({
      model: model(),
      readonly: true,
      readonlyReason: 'Ask an editor of this workspace to change these settings.'
    })
    expect(wrapper.find('[data-testid="config-readonly"]').text()).toContain('Ask an editor')
    for (const id of [
      '#assign_profile',
      '#assign_context',
      '#mz_precision_ppm',
      '#max_untargeted_peaks',
      '#peak_intensity_threshold',
      '#max_alternatives'
    ]) {
      expect(wrapper.find(id).attributes('disabled'), id).toBeDefined()
    }
    expect(wrapper.find('input.text').attributes('disabled')).toBeDefined()
    expect(wrapper.find('.toggle').attributes('disabled')).toBeDefined()
    expect(resetButton(wrapper)).toBeUndefined()
  })
})

// The profile's grid as a value to start from (MAS-859): a user who wants the
// default grid plus one element should not have to type the whole of it.
describe('PeakAssignConfigForm profile grid', () => {
  const GRID = 'C1-40 H0-80 N0-3 O0-18 S0-1 Cl0-2 Br0-2'
  // A launch whose range is left to the profile, as a batch saved none.
  const unset = () => reactive({ ...SERVED, formula_ranges: null })

  it('fills the field with the shared grid and commits it', async () => {
    previewAnswer = [resolution()]
    const wrapper = await mountForm({ sampleItemId: 'si-1', model: unset() })
    expect(gridButton(wrapper).attributes('disabled')).toBeUndefined()

    await gridButton(wrapper).trigger('click')

    expect(wrapper.find('input.text').element.value).toBe(GRID)
    expect(bound.formula_ranges).toBe(GRID)
  })

  it("fills a batch's grid where every sample shares it", async () => {
    previewAnswer = [
      resolution({ samples: 3 }),
      resolution({ context: 'none', context_label: 'None', samples: 2 })
    ]
    const wrapper = await mountForm({
      sampleBatchId: 'sb-1',
      hidden: ['run_untargeted'],
      model: unset()
    })

    await gridButton(wrapper).trigger('click')
    expect(bound.formula_ranges).toBe(GRID)
  })

  it("is disabled, and says why, where the samples' grids differ", async () => {
    previewAnswer = [
      resolution({ samples: 3 }),
      resolution({ element_ranges: 'C0-40 H0-80 N0-5 O0-20', samples: 1 })
    ]
    const wrapper = await mountForm({ sampleBatchId: 'sb-1', hidden: ['run_untargeted'] })

    expect(gridButton(wrapper).attributes('disabled')).toBeDefined()
    expect(gridReason(wrapper)).toBe("The samples' chemistry profiles give different grids.")
  })

  it('is disabled, and says why, while the profile is not read', async () => {
    previewAnswer = () => Promise.reject(new Error('offline'))
    const failed = await mountForm({ sampleItemId: 'si-1' })
    expect(gridButton(failed).attributes('disabled')).toBeDefined()
    expect(gridReason(failed)).toBe('The chemistry profile has not loaded yet.')

    const unasked = await mountForm()
    expect(gridButton(unasked).attributes('disabled')).toBeDefined()
    expect(gridReason(unasked)).toBe('The chemistry profile has not loaded yet.')
  })

  it('is disabled, and says why, while the untargeted stage is off', async () => {
    previewAnswer = [resolution()]
    const wrapper = await mountForm({
      sampleItemId: 'si-1',
      model: reactive({ ...SERVED, formula_ranges: null, run_untargeted: false })
    })

    expect(gridButton(wrapper).attributes('disabled')).toBeDefined()
    expect(gridReason(wrapper)).toBe('Turn on Untargeted search to set a formula range.')
  })

  it('leaves an untouched empty field sending no range', async () => {
    previewAnswer = [resolution()]
    const wrapper = await mountForm({ sampleItemId: 'si-1', model: unset() })

    expect(wrapper.vm.commit()).toBe(true)
    expect(bound.formula_ranges).toBeNull()
  })

  it('sends no range again once the filled field is emptied', async () => {
    previewAnswer = [resolution()]
    const wrapper = await mountForm({ sampleItemId: 'si-1', model: unset() })
    await gridButton(wrapper).trigger('click')
    expect(bound.formula_ranges).toBe(GRID)

    const field = wrapper.find('input.text')
    await field.setValue('')
    await field.trigger('blur')

    expect(bound.formula_ranges).toBeNull()
  })

  it('offers no button on a read-only form', async () => {
    previewAnswer = [resolution()]
    const wrapper = await mountForm({ sampleItemId: 'si-1', readonly: true })

    expect(gridButton(wrapper)).toBeUndefined()
    expect(wrapper.find('[data-testid="profile-grid"]').exists()).toBe(false)
  })
})
