import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import PrimeVue from 'primevue/config'

// The environment registry pane: the environments with their key, chemistry
// context and regimes, the shipped ones marked, the retired ones behind a
// switch, and for the global editor role or higher the writes - add, edit,
// retire and restore, delete in two clicks, but never a shipped one. When the
// server refuses, its sentence is shown.

const store = vi.hoisted(() => ({ value: null }))
const auth = vi.hoisted(() => ({ value: { user: { role_id: 200 } } }))
const params = vi.hoisted(() => ({
  value: {
    presets: {
      profiles: [],
      contexts: [
        { name: 'ambient-air', label: 'Ambient air', description: 'Outdoor air' },
        { name: 'chamber', label: 'Chamber', description: 'A chamber experiment' }
      ]
    },
    ensureLoaded: () => Promise.resolve()
  }
}))
vi.mock('@/stores/data/modules/environment', () => ({ useEnvironment: () => store.value }))
vi.mock('@/stores/auth', () => ({ useAuth: () => auth.value }))
vi.mock('@/lib/peakAssignParams', () => ({ usePeakAssignParams: () => params.value }))

import PaneEnvironments from '@/lib/panes/PaneEnvironments.vue'

const REGIMES = [
  { key: 'biogenic_soa', description: 'Secondary organic aerosol from biogenic precursors' },
  { key: 'isoprene_ox', description: 'Oxidation of isoprene' },
  { key: 'monoterpene_ox', description: 'Oxidation of monoterpenes' }
]

const environment = (extra = {}) => ({
  environment_id: `id-${extra.key ?? 'urban-roadside'}`,
  key: 'urban-roadside',
  label: 'Urban roadside',
  chemistry_context: null,
  regimes: [],
  system: false,
  retired: false,
  ...extra
})

const shipped = () =>
  environment({
    key: 'boreal-forest',
    label: 'Boreal forest',
    chemistry_context: 'ambient-air',
    regimes: ['monoterpene_ox', 'biogenic_soa'],
    system: true
  })

const makeStore = (list) => {
  const fake = reactive({ list, pending: false, error: null })
  fake.load = vi.fn()
  fake.regimes = vi.fn(async () => REGIMES)
  fake.create = vi.fn(async () => ({}))
  fake.update = vi.fn(async () => null)
  fake.delete = vi.fn(async () => null)
  return fake
}

const STUBS = {
  BaseEmptyState: { props: ['title'], template: '<p class="empty">{{ title }}</p>' },
  BaseLoadError: { props: ['fallback'], template: '<p class="load-error">{{ fallback }}</p>' }
}

const mountPane = async () => {
  const wrapper = mount(PaneEnvironments, {
    global: { plugins: [PrimeVue], stubs: STUBS, directives: { tooltip: {} } }
  })
  await flushPromises()
  return wrapper
}

const rows = (wrapper) => wrapper.findAll('tbody tr')
const labels = (wrapper) => rows(wrapper).map((row) => row.find('.label').text())
const button = (wrapper, label) => wrapper.find(`button[aria-label="${label}"]`)
const buttonByText = (wrapper, text) =>
  wrapper.findAll('button').find((b) => b.text().trim() === text)
const regime = (wrapper, key) => wrapper.find(`#environment-regime-${key}`)

beforeEach(() => {
  auth.value = { user: { role_id: 200 } }
  store.value = makeStore([
    shipped(),
    environment(),
    environment({ key: 'old-campaign', label: 'Old campaign', retired: true })
  ])
})

afterEach(() => {
  document.body.innerHTML = ''
})

describe('PaneEnvironments', () => {
  it('lists the active environments, with their key, context, regimes and marks', async () => {
    const wrapper = await mountPane()
    expect(labels(wrapper)).toEqual(['Boreal forest', 'Urban roadside'])
    const [boreal, urban] = rows(wrapper)
    expect(boreal.find('.key').text()).toBe('boreal-forest')
    expect(boreal.text()).toContain('Ambient air')
    expect(boreal.findAll('li.regime').map((li) => li.text())).toEqual([
      'monoterpene_ox',
      'biogenic_soa'
    ])
    expect(boreal.text()).toContain('Mascope')
    expect(urban.text()).not.toContain('Mascope')
    expect(urban.findAll('li.regime')).toHaveLength(0)
  })

  it('shows the retired environments when asked', async () => {
    const wrapper = await mountPane()
    expect(wrapper.text()).toContain('Show retired (1)')
    await wrapper.find('#environments-show-retired').setValue(true)
    expect(labels(wrapper)).toContain('Old campaign')
    expect(rows(wrapper).at(-1).text()).toContain('Retired')
  })

  it('offers no write to a viewer', async () => {
    auth.value = { user: { role_id: 100 } }
    const wrapper = await mountPane()
    expect(labels(wrapper)).toEqual(['Boreal forest', 'Urban roadside'])
    expect(buttonByText(wrapper, 'Add environment')).toBeUndefined()
    expect(button(wrapper, 'Edit Urban roadside').exists()).toBe(false)
    expect(button(wrapper, 'Retire Urban roadside').exists()).toBe(false)
    expect(button(wrapper, 'Delete Urban roadside').exists()).toBe(false)
  })

  it('offers no delete for a shipped environment, but retires it', async () => {
    const wrapper = await mountPane()
    expect(button(wrapper, 'Delete Boreal forest').exists()).toBe(false)
    expect(button(wrapper, 'Delete Urban roadside').exists()).toBe(true)
    await button(wrapper, 'Retire Boreal forest').trigger('click')
    await flushPromises()
    expect(store.value.update).toHaveBeenCalledWith('id-boreal-forest', { retired: true })
  })

  it('deletes on the second click', async () => {
    const wrapper = await mountPane()
    await button(wrapper, 'Delete Urban roadside').trigger('click')
    expect(store.value.delete).not.toHaveBeenCalled()
    await button(wrapper, 'Confirm delete Urban roadside').trigger('click')
    await flushPromises()
    expect(store.value.delete).toHaveBeenCalledWith('id-urban-roadside')
    expect(store.value.load).toHaveBeenCalledWith('deleted')
  })

  it('retires and restores an environment', async () => {
    const wrapper = await mountPane()
    await button(wrapper, 'Retire Urban roadside').trigger('click')
    await flushPromises()
    expect(store.value.update).toHaveBeenCalledWith('id-urban-roadside', { retired: true })
    expect(store.value.load).toHaveBeenCalledWith('retired')

    await wrapper.find('#environments-show-retired').setValue(true)
    await button(wrapper, 'Restore Old campaign').trigger('click')
    await flushPromises()
    expect(store.value.update).toHaveBeenCalledWith('id-old-campaign', { retired: false })
    expect(store.value.load).toHaveBeenCalledWith('restored')
  })

  it('adds an environment: key from the label, context and regimes picked', async () => {
    const wrapper = await mountPane()
    await buttonByText(wrapper, 'Add environment').trigger('click')
    await wrapper.find('#environment-label').setValue('Coastal site, 2026')
    expect(wrapper.find('#environment-key').element.value).toBe('coastal-site-2026')
    // Each regime is offered with its description.
    const form = wrapper.find('form')
    for (const { key, description } of REGIMES) {
      expect(regime(wrapper, key).exists()).toBe(true)
      expect(form.text()).toContain(description)
    }
    // Ticked out of the vocabulary's order, sent in it.
    await regime(wrapper, 'monoterpene_ox').setValue(true)
    await regime(wrapper, 'biogenic_soa').setValue(true)
    wrapper.findComponent({ name: 'Select' }).vm.$emit('update:modelValue', 'ambient-air')
    await form.trigger('submit')
    await flushPromises()
    expect(store.value.create).toHaveBeenCalledWith({
      key: 'coastal-site-2026',
      label: 'Coastal site, 2026',
      chemistry_context: 'ambient-air',
      regimes: ['biogenic_soa', 'monoterpene_ox']
    })
    expect(store.value.load).toHaveBeenCalledWith('saved')
    expect(wrapper.find('form').exists()).toBe(false)
  })

  it('offers the shipped chemistry contexts, or none named', async () => {
    const wrapper = await mountPane()
    await buttonByText(wrapper, 'Add environment').trigger('click')
    const select = wrapper.findComponent({ name: 'Select' })
    // Not named is null, which the Select shows as its placeholder.
    expect(select.props('placeholder')).toBe('Not named')
    const options = select.props('options')
    expect(options).toEqual([
      { value: null, label: 'Not named' },
      { value: 'ambient-air', label: 'Ambient air' },
      { value: 'chamber', label: 'Chamber' }
    ])
  })

  it('keeps a key typed by hand, and holds back one the server would refuse', async () => {
    const wrapper = await mountPane()
    await buttonByText(wrapper, 'Add environment').trigger('click')
    await wrapper.find('#environment-key').setValue('Bad key')
    await wrapper.find('#environment-label').setValue('Coastal')
    expect(wrapper.find('#environment-key').element.value).toBe('Bad key')
    expect(wrapper.find('form').text()).toContain('joined by hyphens')
    await wrapper.find('form').trigger('submit')
    expect(store.value.create).not.toHaveBeenCalled()
  })

  it('edits one: the key fixed, only the change sent', async () => {
    const wrapper = await mountPane()
    await button(wrapper, 'Edit Boreal forest').trigger('click')
    expect(wrapper.find('#environment-key').attributes('disabled')).toBeDefined()
    expect(regime(wrapper, 'monoterpene_ox').element.checked).toBe(true)
    expect(regime(wrapper, 'isoprene_ox').element.checked).toBe(false)
    await regime(wrapper, 'biogenic_soa').setValue(false)
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(store.value.update).toHaveBeenCalledWith('id-boreal-forest', {
      regimes: ['monoterpene_ox']
    })
  })

  it('clears the chemistry context to not named', async () => {
    const wrapper = await mountPane()
    await button(wrapper, 'Edit Boreal forest').trigger('click')
    wrapper.findComponent({ name: 'Select' }).vm.$emit('update:modelValue', null)
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(store.value.update).toHaveBeenCalledWith('id-boreal-forest', {
      chemistry_context: null
    })
  })

  it('sends nothing for an edit that changes nothing', async () => {
    const wrapper = await mountPane()
    await button(wrapper, 'Edit Boreal forest').trigger('click')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(store.value.update).not.toHaveBeenCalled()
    expect(wrapper.find('form').exists()).toBe(false)
  })

  it("shows the server's sentence when it refuses a write", async () => {
    store.value.create = vi.fn(async () => {
      throw {
        response: {
          status: 409,
          data: { error: "An environment with the key 'urban-roadside' already exists." }
        }
      }
    })
    const wrapper = await mountPane()
    await buttonByText(wrapper, 'Add environment').trigger('click')
    await wrapper.find('#environment-label').setValue('Urban roadside')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(wrapper.find('form').text()).toContain(
      "An environment with the key 'urban-roadside' already exists."
    )
    expect(wrapper.find('form').exists()).toBe(true)
  })

  it('shows a refused delete above the table', async () => {
    store.value.delete = vi.fn(async () => {
      throw {
        response: {
          status: 409,
          data: { error: "'urban-roadside' is shipped with Mascope. Retire it instead." }
        }
      }
    })
    const wrapper = await mountPane()
    await button(wrapper, 'Delete Urban roadside').trigger('click')
    await button(wrapper, 'Confirm delete Urban roadside').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain("'urban-roadside' is shipped with Mascope. Retire it instead.")
    expect(store.value.load).not.toHaveBeenCalledWith('deleted')
  })

  it('says so when the regimes cannot be read', async () => {
    store.value.regimes = vi.fn(async () => {
      throw { response: { status: 500, data: { error: 'The server failed.' } } }
    })
    const wrapper = await mountPane()
    await buttonByText(wrapper, 'Add environment').trigger('click')
    expect(wrapper.find('form').text()).toContain('The server failed.')
  })
})
