import { describe, it, expect, beforeEach, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import PrimeVue from 'primevue/config'

// Refresh a batch from the filter it keeps (docs/dev/sample_filters_and_metadata.md,
// section 4.3): what it would add, what was deleted from the batch and can be
// taken back, and what was corrected since and stays as it is.

const mocks = vi.hoisted(() => ({ app: null }))
vi.mock('@/api', () => ({ api: {} }))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/lib/base', async () => ({
  BaseLoadError: (await import('@/lib/base/BaseLoadError.vue')).default
}))

import DialogBatchRefresh from '@/lib/dialogs/DialogBatchRefresh.vue'

const Dialog = {
  props: ['visible', 'header'],
  template: '<div v-if="visible"><h2>{{ header }}</h2><slot /><slot name="footer" /></div>'
}
const BATCH = { sample_batch_id: 'b1', sample_batch_name: 'Night' }
const sample = (key, overrides = {}) => ({
  origin_key: key,
  sample_item_id: `id-${key}`,
  sample_item_name: `sample ${key}`,
  datetime_utc: '2026-01-05T10:00:00+00:00',
  ...overrides
})
const part = (samples, count = samples.length) => ({
  count,
  samples,
  datetime_utc_from: samples.length ? '2026-01-05T10:00:00+00:00' : null,
  datetime_utc_to: samples.length ? '2026-01-07T10:00:00+00:00' : null
})
const FILTER = { v: 1, polarity: ['+'] }
const preview = (overrides = {}) => ({
  new: part([]),
  excluded: part([]),
  changed: [],
  recipe: { filter: FILTER },
  ...overrides
})

let answer
beforeEach(() => {
  answer = preview()
  mocks.app = reactive({
    data: {
      batch: {
        previewRefresh: vi.fn(() => Promise.resolve(answer)),
        refresh: vi.fn(() => Promise.resolve())
      },
      finder: { setFilter: vi.fn() },
      instrument: { list: [] },
      ionization: { mode: { list: [] } }
    },
    ui: { destination: { go: vi.fn() } }
  })
})

const open = async () => {
  const wrapper = mount(DialogBatchRefresh, {
    props: {
      batch: BATCH,
      visible: false,
      'onUpdate:visible': (visible) => wrapper.setProps({ visible })
    },
    attachTo: document.body,
    global: { plugins: [PrimeVue], stubs: { Dialog }, directives: { tooltip: {} } }
  })
  await wrapper.setProps({ visible: true })
  await flushPromises()
  return wrapper
}
const shown = (wrapper, name) => wrapper.find(`[data-testid="refresh-${name}"]`)
const primary = (wrapper) => wrapper.find('[data-testid="form-dialog-primary"] button')
const reason = (wrapper) =>
  wrapper.findComponent({ name: 'BaseFormDialog' }).props('disabledReason')
const tick = (wrapper, id) => wrapper.find(`#refresh-${id}`).setValue(true)
const untick = (wrapper, id) => wrapper.find(`#refresh-${id}`).setValue(false)
const submit = async (wrapper) => {
  await primary(wrapper).trigger('click')
  await flushPromises()
}

describe('the preview', () => {
  it('asks the server as the dialog opens, and waits for it', async () => {
    let land
    mocks.app.data.batch.previewRefresh.mockReturnValue(new Promise((resolve) => (land = resolve)))
    const wrapper = await open()

    expect(mocks.app.data.batch.previewRefresh).toHaveBeenCalledWith(BATCH)
    expect(wrapper.find('h2').text()).toBe('Refresh "Night" from its filter')
    expect(wrapper.find('[aria-label="Looking for new samples"]').exists()).toBe(true)
    expect(reason(wrapper)).toBe('Looking for new samples')

    land(answer)
    await flushPromises()
    expect(wrapper.find('[aria-label="Looking for new samples"]').exists()).toBe(false)
    expect(wrapper.find('.filter-chip').text()).toBe('Polarity:Positive')
  })

  it('says when there is nothing new, and has nothing to do', async () => {
    const wrapper = await open()
    expect(shown(wrapper, 'new').find('h4').text()).toBe('No new samples')
    expect(shown(wrapper, 'new').text()).toContain('The batch has every sample its filter finds.')
    expect(shown(wrapper, 'excluded').exists()).toBe(false)
    expect(shown(wrapper, 'changed').exists()).toBe(false)
    expect(primary(wrapper).element.disabled).toBe(true)
    expect(reason(wrapper)).toBe('There is nothing new to add')
  })

  it('lists the new samples with their days, and counts the ones it does not list', async () => {
    answer = preview({ new: part([sample('a'), sample('b')], 120) })
    const wrapper = await open()

    const added = shown(wrapper, 'new')
    expect(added.find('h4').text()).toBe('120 samples to add 2026-01-05 to 2026-01-07')
    expect(added.findAll('li').map((li) => li.text())).toEqual([
      'sample a2026-01-05 10:00:00 UTC',
      'sample b2026-01-05 10:00:00 UTC',
      'and 118 more'
    ])
    expect(primary(wrapper).text()).toBe('Add 120 samples')
  })

  it('names one day once', async () => {
    const one = { ...part([sample('a')]), datetime_utc_to: '2026-01-05T12:00:00+00:00' }
    answer = preview({ new: one })
    expect((await open()).find('h4 small').text()).toBe('2026-01-05')
  })

  it('shows the copies whose chemistry was corrected, and that they stay', async () => {
    answer = preview({
      changed: [
        sample('a', {
          ionization_mode_name: 'Bromide',
          acquisition_ionization_mode_name: 'Iodide'
        }),
        sample('b', { ionization_mode_name: null, acquisition_ionization_mode_name: null })
      ]
    })
    const changed = shown(await open(), 'changed')
    expect(changed.find('h4').text()).toBe('2 samples copied under another chemistry')
    expect(changed.findAll('.when').map((when) => when.text().replace(/\s+/g, ' '))).toEqual([
      'Bromide → Iodide',
      'No chemistry → No chemistry'
    ])
  })

  it('says why it did not load, with a retry', async () => {
    mocks.app.data.batch.previewRefresh.mockRejectedValueOnce({})
    const wrapper = await open()
    expect(wrapper.text()).toContain('Could not look for new samples.')
    expect(reason(wrapper)).toBe('The preview did not load')

    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Try again')
      .trigger('click')
    await flushPromises()
    expect(shown(wrapper, 'new').exists()).toBe(true)
  })

  it.each(['resolve', 'reject'])(
    'looks again each time it opens, past a late %s of the last',
    async (late) => {
      const wrapper = await open()
      const lands = []
      mocks.app.data.batch.previewRefresh.mockImplementation(
        () => new Promise((resolve, reject) => lands.push({ resolve, reject }))
      )
      const reopen = async () => {
        await wrapper.setProps({ visible: false })
        await wrapper.setProps({ visible: true })
      }
      // What it showed last is not what it finds now.
      await reopen()
      expect(shown(wrapper, 'new').exists()).toBe(false)
      expect(wrapper.find('[aria-label="Looking for new samples"]').exists()).toBe(true)

      await reopen()
      lands[0][late](late === 'resolve' ? preview({ new: part([sample('old')]) }) : {})
      await flushPromises()
      expect(wrapper.find('[aria-label="Looking for new samples"]').exists()).toBe(true)

      lands[1].resolve(preview())
      await flushPromises()
      expect(shown(wrapper, 'new').text()).toContain('No new samples')
    }
  )
})

describe('the samples left out', () => {
  beforeEach(() => {
    answer = preview({ excluded: part([sample('x'), sample('y')], 5) })
  })

  it('stay out unless they are ticked', async () => {
    const wrapper = await open()
    expect(shown(wrapper, 'new').text()).toContain('The batch has the other samples')
    expect(shown(wrapper, 'excluded').find('h4').text()).toBe('5 samples left out')
    expect(shown(wrapper, 'excluded').text()).toContain('and 3 more')
    expect(reason(wrapper)).toBe('There is nothing new to add')

    await tick(wrapper, 'y')
    expect(primary(wrapper).text()).toBe('Add 1 sample')
    await submit(wrapper)
    expect(mocks.app.data.batch.refresh).toHaveBeenCalledWith({
      sample_batch_id: 'b1',
      re_include: ['y']
    })
  })

  it('are ticked and unticked all at once', async () => {
    const wrapper = await open()
    const all = () => wrapper.find('#refresh-all').element.checked
    await tick(wrapper, 'all')
    expect(primary(wrapper).text()).toBe('Add 2 samples')
    expect(wrapper.find('#refresh-x').element.checked).toBe(true)
    expect(all()).toBe(true)

    await untick(wrapper, 'x')
    expect(all()).toBe(false)
    expect(primary(wrapper).text()).toBe('Add 1 sample')
    await tick(wrapper, 'all')
    await untick(wrapper, 'all')
    expect(primary(wrapper).text()).toBe('Add samples')
  })

  it('are forgotten when the dialog opens again', async () => {
    const wrapper = await open()
    await tick(wrapper, 'x')
    await wrapper.setProps({ visible: false })
    await wrapper.setProps({ visible: true })
    await flushPromises()
    expect(wrapper.find('#refresh-x').element.checked).toBe(false)
  })
})

describe('the refresh', () => {
  beforeEach(() => {
    answer = preview({ new: part([sample('a')]) })
  })

  it('starts, and leaves the rest to the notifications', async () => {
    const wrapper = await open()
    await submit(wrapper)
    expect(mocks.app.data.batch.refresh).toHaveBeenCalledWith({
      sample_batch_id: 'b1',
      re_include: []
    })
    expect(wrapper.props('visible')).toBe(false)
  })

  it('stays open on a refusal and says it, until it opens again', async () => {
    mocks.app.data.batch.refresh.mockRejectedValueOnce({})
    const wrapper = await open()
    await submit(wrapper)
    expect(wrapper.props('visible')).toBe(true)
    expect(shown(wrapper, 'error').text()).toBe('Could not refresh the batch.')
    expect(primary(wrapper).element.disabled).toBe(false)

    await wrapper.setProps({ visible: false })
    await wrapper.setProps({ visible: true })
    await flushPromises()
    expect(shown(wrapper, 'error').exists()).toBe(false)
  })

  it('starts once, however often it is clicked', async () => {
    let done
    mocks.app.data.batch.refresh.mockReturnValue(new Promise((resolve) => (done = resolve)))
    const wrapper = await open()
    await submit(wrapper)
    expect(primary(wrapper).element.disabled).toBe(true)
    expect(reason(wrapper)).toBe('Starting the refresh')
    done()
    await flushPromises()
    expect(wrapper.props('visible')).toBe(false)
  })

  it('opens the filter in the finder, to see its samples or change it', async () => {
    const wrapper = await open()
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Open in Find samples')
      .trigger('click')
    expect(mocks.app.data.finder.setFilter).toHaveBeenCalledWith(FILTER)
    expect(mocks.app.ui.destination.go).toHaveBeenCalledWith('find-samples')
    expect(wrapper.props('visible')).toBe(false)
    expect(mocks.app.data.batch.refresh).not.toHaveBeenCalled()
  })
})
