import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { h, nextTick, reactive, ref } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

import { LEDGER_COUNT_HOST } from '@/lib/ledger/scope.js'
import { ledgerTierChips } from '@/lib/ledger/useLedgerFilters.js'
import { ledgerListing } from '@/lib/referenceListings'

import { keysReachingRow } from '../menuKeys'

// The one ledger component, mounted as each scope configures it: the shared
// columns in sentence case, the scope's own columns where its slots put them,
// the tier strip, and the states that stand where the table would.

const mocks = vi.hoisted(() => ({ destination: { active: null } }))
vi.mock('@/stores', () => ({
  useApp: () => ({
    ui: {
      help: { docUrl: (path = '') => `/docs/${path}` },
      destination: mocks.destination
    }
  })
}))
vi.mock('@/lib/base', () => ({
  BaseEmptyState: { props: ['title'], template: '<div class="empty-state">{{ title }}</div>' },
  BaseLoadError: {
    props: ['error', 'fallback', 'onRetry'],
    template: '<div class="load-error">{{ fallback }}</div>'
  },
  BaseProvisionalMark: {
    props: { collapsible: Boolean },
    template: '<span class="provisional" :data-collapsible="String(collapsible)" />'
  },
  BaseTierTag: {
    props: { tier: String, tooltip: String, outlined: Boolean, cap: Object },
    template:
      '<span class="tier-tag" :data-tier="tier" :data-outlined="String(outlined)" ' +
      ':data-cap="cap?.label" />'
  },
  BaseVerdictBadge: {
    props: { record: Object, inherited: Boolean, conflict: Object, compact: Boolean },
    template:
      '<span class="verdict-badge" :data-verdict="record?.verdict" ' +
      ':data-inherited="String(Boolean(inherited))" :data-conflict="conflict?.verdict" />'
  }
}))

// The table renders each column's header and a body cell per row, in the
// order the columns are declared - the order PrimeVue draws them in.
const DataTable = {
  name: 'DataTable',
  props: {
    value: Array,
    sortField: String,
    sortOrder: Number,
    lazy: Boolean,
    removableSort: Boolean,
    scrollable: Boolean,
    scrollHeight: String,
    virtualScrollerOptions: Object,
    filterDisplay: String,
    size: String,
    rowClass: Function
  },
  template: '<div class="table"><slot /><div class="empty"><slot name="empty" /></div></div>'
}
const Column = {
  name: 'Column',
  props: {
    field: String,
    sortField: String,
    sortable: Boolean,
    selectionMode: String,
    headerClass: String,
    bodyClass: String
  },
  inject: ['ledgerRows'],
  template:
    '<div class="column" :data-field="field ?? selectionMode ?? \'\'">' +
    '<div class="head" :class="headerClass"><slot name="header" /></div>' +
    '<div v-for="(row, i) in ledgerRows.list" :key="i" class="cell" :class="bodyClass" ' +
    ':data-row="row.id"><slot name="body" :data="row" /></div></div>'
}
const STUBS = {
  DataTable,
  Column,
  Button: { template: '<button class="cog" />' },
  Popover: { template: '<div class="popover"><slot /></div>' },
  ProgressSpinner: { template: '<div class="spinner" />' },
  Select: true,
  IconField: { template: '<span class="icon-field"><slot /></span>' },
  InputIcon: { template: '<span class="input-icon"><slot /></span>' },
  InputText: {
    props: ['modelValue'],
    emits: ['update:modelValue'],
    template:
      '<input class="search-input" :value="modelValue" ' +
      '@input="$emit(\'update:modelValue\', $event.target.value)" />'
  },
  ToggleSwitch: {
    props: ['modelValue', 'inputId'],
    emits: ['update:modelValue'],
    template:
      '<button class="toggle" :id="inputId" ' +
      '@click="$emit(\'update:modelValue\', !modelValue)">{{ modelValue }}</button>'
  }
}

const { default: AssignmentLedger } = await import('@/lib/ledger/AssignmentLedger.vue')
const { rulesOn, seenAt, shownAt } = await import('./narrowRules.js')
// The real chip, by its own path (the mock above stands in for the barrel's),
// where a test needs what it draws: its dot, its word, its marks.
const { default: TierChip } = await import('@/lib/base/BaseTierTag.vue')

const SCOPES = {
  sample: {
    fields: {
      mz: 'sample_peak_mz',
      intensity: 'sample_peak_intensity',
      formula: 'assigned_formula',
      ion: 'mech',
      level: 'level',
      levelSort: 'levelRank'
    },
    rows: [
      {
        id: 'a',
        sample_peak_mz: 100.05,
        sample_peak_intensity: 500,
        assigned_formula: 'C2H6',
        mech: '[M+H]+'
      },
      { id: 'b', sample_peak_mz: 200.1, sample_peak_intensity: null, assigned_formula: null }
    ],
    // A family's line: the sample's rows mark it `isChild`.
    line: { isChild: true },
    // The scope's own columns, where its slots put them.
    slots: {
      'lead-column': () => h(Column, { field: 'chart' }),
      'end-columns': () => h(Column, { field: 'queueRank' })
    },
    // Plot, m/z, Compound, Ion, Intensity, Tier, the scope's, the verdict.
    columns: [
      'chart',
      'sample_peak_mz',
      'assigned_formula',
      'mech',
      'sample_peak_intensity',
      'tierRank',
      'queueRank',
      'verdictRank'
    ]
  },
  batch: {
    fields: {
      mz: 'mz',
      intensity: 'max_intensity',
      formula: 'consensus_formula',
      ion: 'consensus_ion_formula',
      level: 'member_level',
      levelSort: 'memberLevelRank'
    },
    rows: [
      {
        id: 'a',
        mz: 100.05,
        max_intensity: 500,
        consensus_formula: 'C2H6',
        consensus_ion_formula: 'C2H7+'
      },
      { id: 'b', mz: 200.1, max_intensity: null, consensus_formula: null }
    ],
    // A family's line: the batch's rows carry the family they fold under.
    line: { parentId: 'a' },
    slots: {
      'lead-column': () => h(Column, { selectionMode: 'multiple' }),
      'end-columns': () => [h(Column, { field: 'n_present' }), h(Column, { field: 'acrossRank' })]
    },
    columns: [
      'multiple',
      'mz',
      'consensus_formula',
      'consensus_ion_formula',
      'max_intensity',
      'tierRank',
      'n_present',
      'acrossRank',
      'verdictRank'
    ]
  }
}

function mountLedger(
  scope,
  { props = {}, slots = {}, stubs = {}, directives = {}, provide = {}, attachTo } = {}
) {
  const config = SCOPES[scope]
  const rows = props.rows ?? config.rows
  return mount(AssignmentLedger, {
    attachTo,
    props: {
      scope,
      label: scope === 'sample' ? 'Assignments' : 'Batch peaks',
      count: `${rows.length} rows`,
      rows,
      fields: config.fields,
      chips: ledgerTierChips({ assigned: 1, candidate: 3, reagent: 2 }),
      activeTiers: reactive(new Set()),
      verdictCell: (row) => ({
        record: row.verdict ?? null,
        overlay: row.overlay ?? null,
        conflict: row.conflict ?? null,
        stale: Boolean(row.stale),
        disabled: Boolean(row.history),
        label: 'Verdict'
      }),
      verdictHelp: { title: 'Verdicts' },
      ...props
    },
    slots: {
      ...config.slots,
      formula: ({ data }) => h('span', { class: 'formula' }, data[config.fields.formula] ?? ''),
      ...slots
    },
    global: {
      stubs: { ...STUBS, ...stubs },
      directives: { tooltip: {}, help: {}, ...directives },
      provide: { ledgerRows: { list: rows }, ...provide }
    }
  })
}

// A row of the scope, its shared fields named as the scope names them.
const row = (scope, { formula = null, intensity = null, mz = 100.05 } = {}) => {
  const f = SCOPES[scope].fields
  return { [f.mz]: mz, [f.intensity]: intensity, [f.formula]: formula }
}

const fields = (wrapper) =>
  wrapper.findAll('.column').map((column) => column.attributes('data-field'))
const column = (wrapper, field) =>
  wrapper.findAll('.column').find((col) => col.attributes('data-field') === field)
const cell = (wrapper, field, id) => column(wrapper, field).find(`.cell[data-row="${id}"]`)

beforeEach(() => {
  localStorage.clear()
  setActivePinia(createPinia())
})

describe.each(Object.keys(SCOPES))('AssignmentLedger, %s scope', (scope) => {
  it("renders the scope's columns, the shared ones in place", () => {
    const wrapper = mountLedger(scope)
    expect(fields(wrapper)).toEqual(SCOPES[scope].columns)
  })

  it('heads the shared columns in sentence case', () => {
    const wrapper = mountLedger(scope)
    // The Intensity header holds its short label too, out of sight but at
    // the narrowest widths: its full label is the one read here.
    const heads = wrapper
      .findAll('.column .head')
      .map((head) =>
        (head.find('.intensity-label').exists() ? head.find('.intensity-label') : head).text()
      )
    expect(heads).toEqual(expect.arrayContaining(['m/z', 'Compound', 'Ion', 'Intensity', 'Tier']))
    expect(heads).not.toContain('Formula')
    expect(heads).not.toContain('Listed')
  })

  // The engine's own tier is a chip in the Tier cell, never a column of its
  // own (owner's decision of 2026-11-22); the level is a column where any row
  // has one, the first column dropped at a narrow width (its chips then show
  // in the Tier cell).
  it('adds the level only where a row carries one, and no engine column', () => {
    expect(fields(mountLedger(scope))).not.toContain(SCOPES[scope].fields.level)
    const wrapper = mountLedger(scope, { props: { engineReadings: true, hasLevels: true } })
    expect(fields(wrapper)).not.toContain('engineTierRank')
    expect(fields(wrapper)).toContain(SCOPES[scope].fields.level)
    const level = wrapper
      .findAllComponents(Column)
      .find((c) => c.props('field') === SCOPES[scope].fields.level)
    expect(level.props('sortField')).toBe(SCOPES[scope].fields.levelSort)
    expect(level.props('headerClass')).toBe('col-level')
    expect(level.props('bodyClass')).toBe('col-level')
  })

  // The column sorts and filters on this server's level alone, so where it is
  // drawn for the importing engine's levels alone (`levelControls` false) it
  // offers neither, in its header or in Show, and its hover says why. A
  // level of this server's brings both back.
  it("offers no sort or filter where the column shows the engine's levels alone", async () => {
    const f = SCOPES[scope].fields
    const record = (el, binding) => el.setAttribute('data-tooltip', binding.value ?? '')
    const wrapper = mountLedger(scope, {
      props: {
        engineReadings: true,
        hasLevels: true,
        levelControls: false,
        headers: { level: 'Identification level' }
      },
      directives: { tooltip: { mounted: record, updated: record } }
    })
    const level = () => wrapper.findAllComponents(Column).find((c) => c.props('field') === f.level)
    const tooltip = () => wrapper.find('[data-testid="level-header"]').attributes('data-tooltip')

    expect(level()).toBeDefined()
    expect(level().props('sortable')).toBe(false)
    expect(level().vm.$slots.filter).toBeUndefined()
    expect(wrapper.find('.level-menu').exists()).toBe(false)
    expect(tooltip()).toMatch(/^Identification level\n\n/)
    expect(tooltip()).toContain("This column shows the engine's own levels")
    expect(tooltip()).toContain('offers no sort or filter')

    await wrapper.setProps({ levelControls: true })
    expect(level().props('sortable')).toBe(true)
    expect(level().vm.$slots.filter).toBeTypeOf('function')
    expect(wrapper.find('.level-menu').exists()).toBe(true)
    expect(tooltip()).toBe('Identification level')
  })

  // The two columns that narrow at a width carry their minimum width as a
  // class the narrow rules reach, never as an inline style.
  it.each([
    ['tierRank', 'col-tier'],
    [SCOPES[scope].fields.intensity, 'col-intensity']
  ])('gives the %s column its class, header and cells', (field, cls) => {
    const wrapper = mountLedger(scope)
    const col = wrapper.findAllComponents(Column).find((c) => c.props('field') === field)
    expect(col.props('headerClass')).toBe(cls)
    expect(col.props('bodyClass')).toBe(cls)
    expect(col.attributes('style')).toBeUndefined()
  })

  // The Tier header's provisional mark carries its short form, which the
  // narrow rules show in place of its word (BaseProvisionalMark.spec.js).
  it('marks the Tier header provisional, in a form that collapses', () => {
    const head = column(mountLedger(scope), 'tierRank').find('.head')
    expect(head.find('.provisional').attributes('data-collapsible')).toBe('true')
  })

  // At 680 px and below the Intensity header shows its short label, the full
  // one kept for its name and its hover; above, the full label alone.
  it.each([
    [300, 'Int.'],
    [680, 'Int.'],
    [681, 'Intensity'],
    [1200, 'Intensity']
  ])('at %i px heads the Intensity column %j', (width, seen) => {
    const wrapper = mountLedger(scope, { props: { intensityLabel: 'Intensity' } })
    const head = column(wrapper, SCOPES[scope].fields.intensity).find('.head')
    const full = head.find('.intensity-label')
    const short = head.find('.intensity-label-short')
    expect(full.text()).toBe('Intensity')
    expect(full.attributes('aria-hidden')).toBeUndefined()
    expect(short.attributes('aria-hidden')).toBe('true')
    const inSight = [full, short].filter((label) => seenAt(label.element, width))
    expect(inSight.map((label) => label.text())).toEqual([seen])
  })

  // The hover names the full label first: the scope's own tooltip where it
  // gives one (the batch's opens "Max intensity: ..."), else the label itself,
  // so the short label always has the full one a hover away.
  it.each([
    [{}, 'Intensity'],
    [{ intensity: 'Max intensity: the brightest sample' }, 'Max intensity: the brightest sample']
  ])('names the Intensity header in full on hover, given %j', (headers, tip) => {
    const wrapper = mountLedger(scope, {
      props: { intensityLabel: 'Intensity', headers },
      directives: {
        tooltip: { mounted: (el, binding) => el.setAttribute('data-tooltip', binding.value ?? '') }
      }
    })
    const head = column(wrapper, SCOPES[scope].fields.intensity).find('.head')
    expect(head.find('[data-tooltip]').attributes('data-tooltip')).toBe(tip)
  })

  // At 720 px and below the tier chip shows its dot alone: its word goes from
  // sight but stays on the page, the chip's accessible name. Its cap mark
  // stays, and a role chip, which has no dot, keeps its word.
  describe('the tier chip at a width', () => {
    const mountChips = () =>
      mountLedger(scope, {
        props: { rows: [{ id: 'a', ...row(scope, { formula: 'C2H6', intensity: 500 }) }] },
        slots: {
          tier: () => [
            h(TierChip, { tier: 'assigned', cap: { label: 'one peak only', tooltip: 'Held' } }),
            h(TierChip, { tier: 'unassigned', role: 'reagent' })
          ]
        },
        stubs: {
          // As PrimeVue's Tag: a default slot stands in for its label.
          Tag: {
            props: ['value'],
            template: '<span class="tag"><slot name="icon" /><slot>{{ value }}</slot></span>'
          }
        }
      })
    const within = (wrapper, selector) => cell(wrapper, 'tierRank', 'a').find(selector)

    it.each([300, 560, 600, 720])('at %i px shows the dot alone, the word kept', (width) => {
      const wrapper = mountChips()
      const word = within(wrapper, '.tier .tier-word')
      expect(word.text()).toBe('assigned')
      expect(word.attributes('aria-hidden')).toBeUndefined()
      expect(shownAt(word.element, width)).toBe(true)
      expect(seenAt(word.element, width)).toBe(false)
      expect(seenAt(within(wrapper, '[data-testid="tier-dot"]').element, width)).toBe(true)
      expect(seenAt(within(wrapper, '[data-testid="tier-reason-mark"]').element, width)).toBe(true)
      const role = within(wrapper, '[data-testid="role-chip"]')
      expect(role.text()).toBe('reagent')
      expect(seenAt(role.element, width)).toBe(true)
    })

    it.each([721, 900, 1200])('at %i px shows the word', (width) => {
      const word = within(mountChips(), '.tier .tier-word')
      expect(seenAt(word.element, width)).toBe(true)
    })
  })

  // The level stays at every width (the owner, 2026-11-24): where the Level
  // column drops, its chips show in the Tier cell, and nowhere twice. The
  // narrow rules are applied to the mounted ledger, as a browser would at
  // that ledger width.
  describe('the level at a width', () => {
    const levelRows = () => [
      { id: 'a', ...row(scope, { formula: 'C2H6', intensity: 500 }), engine_tier: 'assigned' }
    ]
    const mountLevels = (props = {}) =>
      mountLedger(scope, {
        props: { rows: levelRows(), hasLevels: true, ...props },
        slots: {
          tier: () => h('span', { class: 'own-tier' }),
          level: () => [
            h('span', { class: 'own-level' }),
            props.engineReadings ? h('span', { class: 'engine-level' }) : null
          ],
          'row-mark': () => h('span', { class: 'row-mark' })
        }
      })
    // Where a chip shows at `width`: the Tier cell, the Level column, both.
    const placesAt = (wrapper, selector, width) => {
      const f = SCOPES[scope].fields
      return [
        ['tier', cell(wrapper, 'tierRank', 'a')],
        ['level', cell(wrapper, f.level, 'a')]
      ]
        .filter(([, at]) => at.findAll(selector).some((chip) => shownAt(chip.element, width)))
        .map(([place]) => place)
    }

    it.each([
      [600, ['tier']],
      [800, ['tier']],
      [1060, ['tier']],
      [1061, ['level']],
      [1200, ['level']]
    ])('at %i px shows the level in %j', (width, places) => {
      const wrapper = mountLevels()
      expect(placesAt(wrapper, '.own-level', width)).toEqual(places)
      // The tier stays at every width, in its own cell.
      expect(placesAt(wrapper, '.own-tier', width)).toEqual(['tier'])
    })

    // Show > Engine readings: the engine's level goes where the engine's tier
    // does at a narrow width, beside its own in the Tier cell.
    it.each([
      [600, ['tier']],
      [1100, ['level']]
    ])("at %i px shows the engine's level in %j", (width, places) => {
      const wrapper = mountLevels({ engineReadings: true })
      expect(placesAt(wrapper, '.engine-level', width)).toEqual(places)
      expect(
        cell(wrapper, 'tierRank', 'a')
          .findAll('[data-testid="engine-tier-chip"]')
          .some((chip) => shownAt(chip.element, width))
      ).toBe(true)
    })

    // The row's mark follows the tier and the level both (the owner,
    // 2026-11-30): after the level wherever the level shows.
    it.each([
      [600, 'tier'],
      [1060, 'tier'],
      [1061, 'level'],
      [1200, 'level']
    ])("at %i px shows the row's mark once, last, in the %s cell", (width, place) => {
      const wrapper = mountLevels({ engineReadings: true })
      expect(placesAt(wrapper, '.row-mark', width)).toEqual([place])
      const f = SCOPES[scope].fields
      const at = cell(wrapper, place === 'tier' ? 'tierRank' : f.level, 'a')
      expect(at.findAll('.row-mark')).toHaveLength(1)
      expect(
        at.findAll('.own-tier, .tier-tag, .own-level, .engine-level, .row-mark').at(-1).classes()
      ).toContain('row-mark')
    })

    it("shows the row's mark after the tier where no row has a level", () => {
      const wrapper = mountLevels({ hasLevels: false })
      const marks = cell(wrapper, 'tierRank', 'a').findAll('.own-tier, .row-mark')
      expect(marks.map((mark) => mark.classes()[0])).toEqual(['own-tier', 'row-mark'])
      expect(wrapper.findAll('.row-mark')).toHaveLength(levelRows().length)
    })

    it('puts no level in the Tier cell where no row has one', () => {
      const wrapper = mountLevels({ hasLevels: false })
      expect(cell(wrapper, 'tierRank', 'a').find('.tier-level').exists()).toBe(false)
      expect(cell(wrapper, 'tierRank', 'a').find('.own-level').exists()).toBe(false)
    })
  })

  // With the column dropped, its header - the filter menu and the sort - goes
  // with it, so Show carries both, writing the same filter and sort.
  describe("the level's filter and sort in Show", () => {
    const f = SCOPES[scope].fields
    const filtersWith = (value) => ({
      [f.level]: { operator: 'and', constraints: [{ value, matchMode: 'equals' }] }
    })
    const menu = (wrapper) => wrapper.find('.level-menu')

    it('is offered only where the ledger has levels', () => {
      expect(menu(mountLedger(scope)).exists()).toBe(false)
      expect(menu(mountLedger(scope, { props: { hasLevels: true } })).exists()).toBe(true)
    })

    it("writes the Level column's own filter, and reads it back", async () => {
      const updates = []
      const wrapper = mountLedger(scope, {
        props: {
          hasLevels: true,
          filters: filtersWith(null),
          'onUpdate:filters': (next) => updates.push(next)
        }
      })
      await menu(wrapper).find('.level-filter [data-value="4a"]').trigger('click')
      expect(updates.at(-1)[f.level].constraints[0]).toEqual({ value: '4a', matchMode: 'equals' })

      await wrapper.setProps({ filters: filtersWith('4a') })
      const chip = menu(wrapper).find('.level-filter [data-value="4a"]')
      expect(chip.attributes('aria-pressed')).toBe('true')
      // Clicking the chip that is on clears the filter.
      await chip.trigger('click')
      expect(updates.at(-1)[f.level].constraints[0].value).toBe(null)
    })

    it("sorts on the level's rank, and turns the sort off", async () => {
      const wrapper = mountLedger(scope, { props: { hasLevels: true } })
      await menu(wrapper).find('.level-sort [data-value="1"]').trigger('click')
      expect(wrapper.emitted('update:sortField').at(-1)).toEqual([f.levelSort])
      expect(wrapper.emitted('update:sortOrder').at(-1)).toEqual([1])

      await wrapper.setProps({ sortField: f.levelSort, sortOrder: -1 })
      const weakest = menu(wrapper).find('.level-sort [data-value="-1"]')
      expect(weakest.attributes('aria-pressed')).toBe('true')
      await weakest.trigger('click')
      expect(wrapper.emitted('update:sortField').at(-1)).toEqual([null])
      expect(wrapper.emitted('update:sortOrder').at(-1)).toEqual([null])
    })

    it('shows no sort as on while another column sorts', () => {
      const wrapper = mountLedger(scope, {
        props: { hasLevels: true, sortField: f.mz, sortOrder: 1 }
      })
      expect(menu(wrapper).findAll('.level-sort [aria-pressed="true"]')).toHaveLength(0)
    })
  })

  it('shows the compact intensity and its bar, the exact number on hover', () => {
    const rows = [
      { id: 'a', ...row(scope, { intensity: 19 }) },
      { id: 'b', ...row(scope, { intensity: 8310 }) },
      { id: 'c', ...row(scope, { intensity: 1_200_000 }) }
    ]
    const wrapper = mountLedger(scope, { props: { rows } })
    const text = (id) => cell(wrapper, SCOPES[scope].fields.intensity, id).find('.intensity').text()
    expect(['a', 'b', 'c'].map(text)).toEqual(['19', '8.31k', '1.20M'])
    const width = (id) =>
      cell(wrapper, SCOPES[scope].fields.intensity, id).find('.intensity-fill').element.style.width
    // On a log scale over the rows: the faintest a sliver, the brightest whole.
    expect(width('a')).toBe('4.0%')
    expect(width('c')).toBe('100.0%')
    // 8,310 sits 55 % of the way up the decades from 19 to 1.2M.
    expect(width('b')).toBe('56.8%')
  })

  // A bar keeps its length as filters narrow the rows: it is drawn over the
  // scope's every row when the scope gives them.
  it('draws the bars over the intensities the scope gives', () => {
    const rows = [{ id: 'a', ...row(scope, { intensity: 1000 }) }]
    const wrapper = mountLedger(scope, { props: { rows, intensities: [10, 1000, 100000] } })
    expect(
      cell(wrapper, SCOPES[scope].fields.intensity, 'a').find('.intensity-fill').element.style.width
    ).toBe('52.0%')
  })

  it('opens the peak from its m/z', async () => {
    const wrapper = mountLedger(scope, { props: { mzAction: 'Open it' } })
    const mz = cell(wrapper, SCOPES[scope].fields.mz, 'a').find('[data-testid="ledger-mz"]')
    expect(mz.attributes('aria-label')).toBe('100.0500: Open it')
    await mz.trigger('click')
    expect(wrapper.emitted('open-mz')[0][0].id).toBe('a')
  })

  // The table reads Enter and Space on a row as a selection, and cancels the
  // key, so a key that reached it would never click the m/z.
  it('keeps the keys that press an m/z from the table', async () => {
    const wrapper = mountLedger(scope)
    const mz = cell(wrapper, SCOPES[scope].fields.mz, 'a').find('[data-testid="ledger-mz"]')
    const seen = vi.fn()
    wrapper.element.addEventListener('keydown', (event) => seen(event.key))
    await mz.trigger('keydown', { key: 'Enter' })
    await mz.trigger('keydown', { key: ' ' })
    expect(seen).not.toHaveBeenCalled()
    await mz.trigger('keydown', { key: 'Tab' })
    expect(seen).toHaveBeenCalledWith('Tab')
  })

  it('keeps the menu keys from the row, which would cancel them', () => {
    const table = mountLedger(scope).findComponent(DataTable).element
    expect(keysReachingRow(table)).toEqual(['F10', 'ArrowDown'])
  })

  // The last column, which style.css holds at the right edge by its class.
  it("ends the row in the scope's menu button, but for a quiet row", () => {
    const rows = [
      { ...row(scope), id: 'a' },
      { ...row(scope), id: 'b', isChild: true }
    ]
    const wrapper = mountLedger(scope, {
      props: { rows },
      slots: { menu: ({ data }) => h('button', { class: 'menu' }, data.id) }
    })
    const last = wrapper.findAll('.column').at(-1)
    expect(last.classes()).toContain('actions-column')
    expect(last.findAll('.menu').map((button) => button.text())).toEqual(['a'])
  })

  it("puts the focus on a drawn row's m/z, and says when it is not drawn", () => {
    const wrapper = mountLedger(scope, { props: { dataKey: 'id' }, attachTo: document.body })
    expect(wrapper.vm.focusMz('b')).toBe(true)
    expect(document.activeElement).toBe(
      cell(wrapper, SCOPES[scope].fields.mz, 'b').find('[data-testid="ledger-mz"]').element
    )
    expect(wrapper.vm.focusMz('gone')).toBe(false)
    wrapper.unmount()
  })

  it("shows the Compound cell's formula, and a listed name under it only where one is", () => {
    const listing = ledgerListing({ name: 'ethane', source: 'list' })
    const rows = [
      { id: 'a', ...row(scope, { formula: 'C2H6' }), listing },
      { id: 'c', ...row(scope, { formula: 'C3H8' }) }
    ]
    const wrapper = mountLedger(scope, { props: { rows } })
    const compound = (id) =>
      cell(wrapper, SCOPES[scope].fields.formula, id).find('[data-testid="compound-cell"]')
    expect(compound('a').find('.formula').text()).toBe('C2H6')
    expect(compound('a').find('[data-testid="listed-as"]').text()).toContain('ethane')
    expect(compound('c').find('.formula').text()).toBe('C3H8')
    expect(compound('c').find('[data-testid="listed-as"]').exists()).toBe(false)
  })

  it("draws the scope's Ion cell, or the ion field where the scope draws none", () => {
    const own = mountLedger(scope)
    expect(cell(own, SCOPES[scope].fields.ion, 'a').text()).toBe(
      SCOPES[scope].rows[0][SCOPES[scope].fields.ion]
    )
    const drawn = mountLedger(scope, {
      slots: { ion: ({ data }) => h('span', { class: 'pill' }, `x${data.id}`) }
    })
    expect(cell(drawn, SCOPES[scope].fields.ion, 'a').find('.pill').text()).toBe('xa')
  })

  // A line shows its label, its m/z and its intensity, and nothing it would
  // only repeat of its family's row.
  it('draws a line as a sub-row: no ion, tier, level, verdict or action', () => {
    // Both rows carry an ion, so the line's empty Ion cell is the line's own.
    const ion = { [SCOPES[scope].fields.ion]: '[M+H]+' }
    const rows = [
      {
        id: 'a',
        ...row(scope, { formula: 'C2H6', intensity: 500 }),
        ...ion,
        engine_tier: 'assigned'
      },
      {
        id: 'l',
        ...row(scope, { formula: 'C2H6', intensity: 20 }),
        ...ion,
        engine_tier: 'assigned',
        ...SCOPES[scope].line
      }
    ]
    const wrapper = mountLedger(scope, {
      props: { rows, hasLevels: true, engineReadings: true },
      slots: {
        'line-label': () => h('span', { class: 'label' }, '[13C]'),
        tier: () => h('span', { class: 'own-tier' }),
        level: () => h('span', { class: 'own-level' }),
        actions: () => h('button', { class: 'act' })
      }
    })
    const f = SCOPES[scope].fields
    expect(cell(wrapper, f.formula, 'l').find('.label').text()).toBe('[13C]')
    expect(cell(wrapper, f.formula, 'l').find('[data-testid="compound-cell"]').exists()).toBe(false)
    expect(cell(wrapper, f.mz, 'l').text()).not.toBe('')
    expect(cell(wrapper, f.intensity, 'l').find('.intensity').text()).toBe('20')
    expect(cell(wrapper, f.ion, 'l').text()).toBe('')
    expect(cell(wrapper, f.ion, 'a').text()).toBe('[M+H]+')
    for (const field of ['tierRank', f.level, 'verdictRank']) {
      expect(cell(wrapper, field, 'l').element.children).toHaveLength(0)
      expect(cell(wrapper, field, 'a').element.children.length).toBeGreaterThan(0)
    }
    expect(cell(wrapper, '', 'l').find('.act').exists()).toBe(false)
    expect(cell(wrapper, '', 'a').find('.act').exists()).toBe(true)
    // And the table marks it a sub-row, beside the scope's own class.
    const table = wrapper.findComponent({ name: 'DataTable' })
    expect(table.props('rowClass')(rows[1])).toContain('ledger-line')
    expect(table.props('rowClass')(rows[0])).not.toContain('ledger-line')
  })

  it("keeps the scope's row class beside the sub-row's", () => {
    const wrapper = mountLedger(scope, {
      props: { rowClass: (r) => (r.id === 'a' ? 'stale-peak' : null) }
    })
    const rowClass = wrapper.findComponent({ name: 'DataTable' }).props('rowClass')
    expect(rowClass({ id: 'a' })).toEqual(['stale-peak'])
    expect(rowClass({ id: 'a', ...SCOPES[scope].line })).toEqual(['stale-peak', 'ledger-line'])
  })

  it("draws a family's caret with its line count, and says when it is open", async () => {
    const wrapper = mountLedger(scope, {
      props: { familySize: (r) => (r.id === 'a' ? 3 : 0), familyOpen: () => true }
    })
    const caret = cell(wrapper, SCOPES[scope].fields.formula, 'a').find(
      '[data-testid="family-caret"]'
    )
    expect(caret.text()).toBe('3')
    expect(caret.attributes('aria-expanded')).toBe('true')
    expect(caret.attributes('aria-label')).toBe('Fold 3 isotopologue lines')
    expect(
      cell(wrapper, SCOPES[scope].fields.formula, 'b').find('[data-testid="family-caret"]').exists()
    ).toBe(false)
    await caret.trigger('click')
    expect(wrapper.emitted('toggle-family')[0][0].id).toBe('a')
  })

  it("draws the engine's tier as a second, outlined chip only with Show's engine readings", () => {
    const rows = [{ id: 'a', ...row(scope, { formula: 'C2H6' }), engine_tier: 'candidate' }]
    const tier = { tier: () => h('span', { class: 'own-tier' }) }
    const off = mountLedger(scope, { props: { rows }, slots: tier })
    expect(cell(off, 'tierRank', 'a').find('[data-testid="engine-tier-chip"]').exists()).toBe(false)
    const on = mountLedger(scope, {
      props: { rows, engineReadings: true, engineTierTooltip: () => 'the engine says so' },
      slots: tier
    })
    const chip = cell(on, 'tierRank', 'a').find('[data-testid="engine-tier-chip"]')
    expect(chip.attributes('data-tier')).toBe('candidate')
    expect(chip.attributes('data-outlined')).toBe('true')
    expect(cell(on, 'tierRank', 'a').find('.own-tier').exists()).toBe(true)
  })

  it("hands the scope's tier cell the cap mark it reads", () => {
    const wrapper = mountLedger(scope, {
      props: { tierCap: (r) => (r.id === 'a' ? { label: 'one peak only' } : null) },
      slots: { tier: ({ cap }) => h('span', { class: 'own-tier' }, cap?.label ?? '') }
    })
    expect(cell(wrapper, 'tierRank', 'a').text()).toBe('one peak only')
    expect(cell(wrapper, 'tierRank', 'b').text()).toBe('')
  })

  it('adds the actions column only where the scope has actions', () => {
    expect(fields(mountLedger(scope))).not.toContain('')
    const wrapper = mountLedger(scope, { slots: { actions: () => h('button', { class: 'act' }) } })
    expect(fields(wrapper).at(-1)).toBe('')
  })

  // The scope switch above shows the ledger's name, so no row of its own does:
  // the name is the region's, for a screen reader.
  it('spends no row on a title, and is a region named for the scope', () => {
    const wrapper = mountLedger(scope)
    const name = scope === 'sample' ? 'Assignments' : 'Batch peaks'
    expect(wrapper.element.tagName).toBe('SECTION')
    expect(wrapper.attributes('aria-label')).toBe(name)
    expect(wrapper.text()).not.toContain(name)
  })

  // Off that title's panel, the ledger keeps what the panel gave it: the data
  // panes' class, which style.css draws the row menus' column by, help mode's
  // card, and no browser menu under a right-click.
  it("keeps the panes' class, its help card and the browser's own menu off", () => {
    const cards = []
    const help = { message: 'What the ledger is', doc: '/docs/ledger/' }
    const wrapper = mountLedger(scope, {
      props: { help },
      directives: { help: { mounted: (el, { value }) => cards.push([el, value]) } }
    })
    expect(wrapper.classes()).toContain('browser')
    expect(cards).toContainEqual([wrapper.element, help])
    const click = new MouseEvent('contextmenu', { bubbles: true, cancelable: true })
    wrapper.element.dispatchEvent(click)
    expect(click.defaultPrevented).toBe(true)
  })

  // The bar above hands the ledger a place beside the scope switch. It has none
  // until it has mounted, which is after the ledger has.
  it('draws its count in the bar above, once that has a place for it', async () => {
    const bar = document.createElement('span')
    const host = ref(null)
    const wrapper = mountLedger(scope, { provide: { [LEDGER_COUNT_HOST]: host } })
    expect(wrapper.element.querySelector('[data-testid="ledger-count"]')).not.toBeNull()

    host.value = bar
    await nextTick()
    expect(bar.textContent).toBe('2 rows')
    expect(wrapper.element.querySelector('[data-testid="ledger-count"]')).toBeNull()

    await wrapper.setProps({ count: '1,670 peaks' })
    expect(bar.textContent).toBe('1,670 peaks')
    await wrapper.setProps({ error: new Error('boom') })
    expect(bar.textContent).toBe('')
    await wrapper.setProps({ error: null })
    wrapper.unmount()
    expect(bar.textContent).toBe('')
  })

  // A narrow column takes the noun from sight (PaneBrowserMatch.vue): the hover
  // says it, or what the scope has to say of the count.
  it('sets what it counts apart from the number, and says both on hover', async () => {
    const tooltip = (el, { value }) => (el.dataset.tooltip = value ?? '')
    const wrapper = mountLedger(scope, {
      props: { count: '1,670 batch peaks' },
      directives: { tooltip: { mounted: tooltip, updated: tooltip } }
    })
    const count = wrapper.find('[data-testid="ledger-count"]')
    expect(count.find('.count-noun').element.textContent).toBe(' batch peaks')
    expect(count.element.textContent).toBe('1,670 batch peaks')
    expect(count.attributes('data-tooltip')).toBe('1,670 batch peaks')
    await wrapper.setProps({ countTooltip: '1,670 species; 2 isotopologue peaks' })
    expect(count.attributes('data-tooltip')).toBe('1,670 species; 2 isotopologue peaks')
  })

  // The filter bar's controls, every one, in the one order Tab takes: the order
  // they read in, on one row and with the chips wrapped to a second.
  it('draws the search, the menus and the chips in reading order, in one bar', () => {
    const wrapper = mountLedger(scope, {
      props: { targets: { count: 4, active: false } },
      slots: { strip: () => h('button', { class: 'queue-chip' }, '5 to verify') }
    })
    const controls = [...wrapper.find('.filter-bar').element.querySelectorAll('input, button')]
      .filter((el) => !el.closest('.popover'))
      .map((el) => el.getAttribute('aria-label') ?? (el.textContent.trim() || el.className))
    expect(controls).toEqual([
      'Search the ledger: a formula, a listed name or an m/z',
      'cog view-menu-button',
      'More ledger actions',
      '1 assigned',
      '3 candidate',
      '2 reagent',
      '4 Targets',
      '5 to verify'
    ])
    // Positive tab stops would take Tab out of that order.
    expect(wrapper.findAll('.filter-bar [tabindex]')).toHaveLength(0)
  })

  it('sorts the verdict column on its rank', () => {
    const wrapper = mountLedger(scope)
    const verdict = wrapper
      .findAllComponents(Column)
      .find((c) => c.props('field') === 'verdictRank')
    expect(verdict.props('sortable')).toBe(true)
  })

  it('leaves an empty intensity blank', () => {
    const wrapper = mountLedger(scope)
    expect(cell(wrapper, SCOPES[scope].fields.intensity, 'b').text()).toBe('')
    expect(cell(wrapper, SCOPES[scope].fields.intensity, 'a').text()).not.toBe('')
  })

  it('counts its rows', () => {
    const wrapper = mountLedger(scope)
    expect(wrapper.find('[data-testid="ledger-count"]').text()).toBe('2 rows')
  })

  it('draws a chip per bucket with rows, the roles apart, and says which are on', async () => {
    const active = reactive(new Set(['assigned', 'candidate']))
    const wrapper = mountLedger(scope, { props: { activeTiers: active } })
    const chips = wrapper.findAll('.tier-stat')
    expect(chips.map((chip) => chip.text())).toEqual(['1 assigned', '3 candidate', '2 reagent'])
    // The roles sit in a group of their own after the tiers.
    expect(wrapper.findAll('[data-testid="role-chips"] .tier-stat').map((c) => c.text())).toEqual([
      '2 reagent'
    ])
    expect(chips[0].classes()).toContain('active')
    expect(chips[1].classes()).toContain('active')
    expect(chips[2].classes()).toContain('dim')
    await chips[2].trigger('click')
    expect(wrapper.emitted('toggle-tier')).toEqual([['reagent']])
  })

  // The Targets chip (MAS-713): the rows a target compound names, in place of
  // the Targets/Assignments switch. No tier, so after the roles, apart.
  it('draws the Targets chip after the role chips, with its count, and reports a click', async () => {
    const wrapper = mountLedger(scope, { props: { targets: { count: 4, active: false } } })
    const chip = wrapper.find('[data-testid="targets-chip"]')
    expect(chip.text()).toBe('4 Targets')
    expect(chip.attributes('aria-pressed')).toBe('false')
    expect(chip.classes()).not.toContain('active')
    const order = [...wrapper.find('.tier-chips').element.children].map(
      (el) => el.dataset.testid ?? el.className
    )
    expect(order.indexOf('targets-chip')).toBe(order.indexOf('role-chips') + 1)
    await chip.trigger('click')
    expect(wrapper.emitted('toggle-targets')).toEqual([[]])
    expect(wrapper.emitted('toggle-tier')).toBeUndefined()
  })

  it('says the Targets chip is on', () => {
    const wrapper = mountLedger(scope, { props: { targets: { count: 4, active: true } } })
    const chip = wrapper.find('[data-testid="targets-chip"]')
    expect(chip.attributes('aria-pressed')).toBe('true')
    expect(chip.classes()).toContain('active')
  })

  // As a tier chip with nothing in it: hidden, unless it is on, so the filter
  // it holds can be seen and turned off.
  it('hides the Targets chip with no target row, unless it is on, and without one at all', () => {
    expect(
      mountLedger(scope, { props: { targets: { count: 0, active: false } } })
        .find('[data-testid="targets-chip"]')
        .exists()
    ).toBe(false)
    expect(
      mountLedger(scope, { props: { targets: { count: 0, active: true } } })
        .find('[data-testid="targets-chip"]')
        .text()
    ).toBe('0 Targets')
    expect(mountLedger(scope).find('[data-testid="targets-chip"]').exists()).toBe(false)
  })

  it('shows no count on the Targets chip while the rows failed to load', () => {
    const wrapper = mountLedger(scope, {
      props: { targets: { count: 4, active: false }, error: new Error('boom') }
    })
    expect(wrapper.find('[data-testid="targets-chip"]').text()).toBe('Targets')
  })

  // The bar draws the tiers' shares, in their order; the roles are no
  // confidence and stay out of it.
  it('draws the tier bar over the chips, the tiers only, by share', () => {
    const wrapper = mountLedger(scope)
    const segments = wrapper.findAll('[data-testid="tier-bar"] .tier-segment')
    expect(segments.map((segment) => segment.classes()[1])).toEqual(['assigned', 'candidate'])
    expect(segments.map((segment) => segment.attributes('data-share'))).toEqual([
      '0.2500',
      '0.7500'
    ])
    expect(wrapper.find('[data-testid="tier-bar"]').attributes('aria-label')).toBe(
      'Tiers: 25 % assigned, 75 % candidate'
    )
    // Above the chips.
    const strip = wrapper.find('.tier-strip').element
    expect(strip.firstElementChild.dataset.testid).toBe('tier-bar')
  })

  it('draws no bar while nothing is tiered', () => {
    const wrapper = mountLedger(scope, { props: { chips: ledgerTierChips({ reagent: 2 }) } })
    expect(wrapper.find('[data-testid="tier-bar"]').exists()).toBe(false)
  })

  it('hands the search box its query and reports what is typed', async () => {
    const wrapper = mountLedger(scope, { props: { search: 'C6H' } })
    const input = wrapper.find('[data-testid="ledger-search"]')
    expect(input.element.value).toBe('C6H')
    await input.setValue('181.07')
    expect(wrapper.emitted('update:search')).toEqual([['181.07']])
  })

  // Show takes the cog's place; the overflow holds the scope's actions and the
  // listing switch both scopes share.
  it('puts Show and the overflow in the filter bar, the listing switch in the overflow', async () => {
    const wrapper = mountLedger(scope, {
      slots: {
        'view-menu': () => h('div', { class: 'show-item' }),
        overflow: () => h('button', { class: 'export-item' })
      }
    })
    const popovers = wrapper.findAll('.filter-bar .popover')
    expect(popovers).toHaveLength(2)
    expect(popovers[0].find('.show-item').exists()).toBe(true)
    expect(popovers[1].find('.export-item').exists()).toBe(true)
    const listing = popovers[1].find(`#${scope}-listing-full`)
    expect(listing.exists()).toBe(true)
    await listing.trigger('click')
    expect(JSON.parse(localStorage.getItem('mascope.browser.match.ledgerView')).listingFull).toBe(
      true
    )
  })

  it('opens the verdict form from the verdict cell', async () => {
    const wrapper = mountLedger(scope)
    await cell(wrapper, 'verdictRank', 'a').find('button').trigger('click')
    const [event, row] = wrapper.emitted('open-verdict')[0]
    expect(event).toBeInstanceOf(Event)
    expect(row.id).toBe('a')
  })

  it('stands one empty state in for a table with no rows', () => {
    const wrapper = mountLedger(scope, {
      props: { rows: [], emptyTitle: 'No rows match these filters' }
    })
    expect(wrapper.find('.empty .empty-state').text()).toBe('No rows match these filters')
  })

  // Inline, so the strip and its view menu stay usable while only the rows
  // are unavailable.
  it('reports a load error inline, the strip kept', () => {
    const wrapper = mountLedger(scope, {
      props: { error: new Error('boom'), errorFallback: 'Could not load.' }
    })
    expect(wrapper.find('.load-error').text()).toBe('Could not load.')
    expect(wrapper.find('.table').exists()).toBe(false)
    expect(wrapper.findAll('.tier-stat')).toHaveLength(3)
    expect(wrapper.find('[data-testid="ledger-search"]').exists()).toBe(true)
    expect(wrapper.find('.cog').exists()).toBe(true)
  })

  // The scope may still hold the last good load's rows: their count, in the
  // bar above or on a chip, would read as this load's.
  it('shows no count and no chip counts while the rows failed to load', async () => {
    const wrapper = mountLedger(scope, { props: { error: new Error('boom') } })
    expect(wrapper.find('[data-testid="ledger-count"]').exists()).toBe(false)
    expect(wrapper.findAll('.tier-stat').map((chip) => chip.text())).toEqual([
      'assigned',
      'candidate',
      'reagent'
    ])
    // Nor the bar, whose shares are those counts.
    expect(wrapper.find('[data-testid="tier-bar"]').exists()).toBe(false)
    await wrapper.setProps({ error: null })
    expect(wrapper.find('[data-testid="ledger-count"]').text()).toBe('2 rows')
    expect(wrapper.findAll('.tier-stat')[0].text()).toBe('1 assigned')
  })

  // A scope that draws no strip for an empty ledger (the batch scope) still
  // gets it on a failed first load, so the chips and the view menu stay.
  it('draws the strip on a failed load where the scope would leave it out', () => {
    expect(
      mountLedger(scope, { props: { strip: false } })
        .find('.tier-strip')
        .exists()
    ).toBe(false)
    const wrapper = mountLedger(scope, { props: { strip: false, error: new Error('boom') } })
    expect(wrapper.find('.tier-strip').exists()).toBe(true)
    expect(wrapper.find('.filter-bar').exists()).toBe(true)
    expect(wrapper.find('.cog').exists()).toBe(true)
  })

  it('shows a spinner in place of the table while the rows load', () => {
    const wrapper = mountLedger(scope, { props: { pending: true } })
    expect(wrapper.find('.spinner').exists()).toBe(true)
    expect(wrapper.find('.table').exists()).toBe(false)
  })

  it("gives the scope's own state the place of the whole ledger", () => {
    const wrapper = mountLedger(scope, {
      slots: { state: () => h('div', { class: 'no-runs' }, 'No assignment runs') }
    })
    expect(wrapper.find('.no-runs').exists()).toBe(true)
    expect(wrapper.find('.tier-strip').exists()).toBe(false)
    expect(wrapper.find('.table').exists()).toBe(false)
  })
})

describe('AssignmentLedger, the shared cells', () => {
  it("hands the verdict cell the scope's record and label", () => {
    const rows = [
      { id: 'a', mz: 100, verdict: { verdict: 'confirmed' } },
      { id: 'b', mz: 101 }
    ]
    const wrapper = mountLedger('batch', { props: { rows } })
    expect(
      cell(wrapper, 'verdictRank', 'a').find('.verdict-badge').attributes('data-verdict')
    ).toBe('confirmed')
    expect(cell(wrapper, 'verdictRank', 'b').find('.verdict-badge').exists()).toBe(false)
    expect(cell(wrapper, 'verdictRank', 'b').find('button').classes()).toContain('unjudged')
  })

  // A row's own verdict, a batch-level one reaching it (borrowed), a stale
  // one outlined, and history read-only: one cell for both scopes.
  it('draws the verdict a row carries, borrowed or its own, and its state', async () => {
    const rows = [
      { id: 'own', mz: 100, verdict: { verdict: 'rejected' }, conflict: { verdict: 'confirmed' } },
      { id: 'borrowed', mz: 101, overlay: { verdict: 'confirmed' } },
      { id: 'stale', mz: 102, verdict: { verdict: 'unsure' }, stale: true },
      { id: 'history', mz: 103, history: true }
    ]
    const wrapper = mountLedger('sample', { props: { rows } })
    const button = (id) => cell(wrapper, 'verdictRank', id).find('button')
    const badge = (id) => cell(wrapper, 'verdictRank', id).find('.verdict-badge')

    expect(badge('own').attributes('data-inherited')).toBe('false')
    expect(badge('own').attributes('data-conflict')).toBe('confirmed')
    expect(badge('borrowed').attributes('data-inherited')).toBe('true')
    expect(badge('borrowed').attributes('data-verdict')).toBe('confirmed')
    expect(button('borrowed').classes()).not.toContain('unjudged')
    expect(button('stale').classes()).toContain('stale')
    expect(button('own').classes()).not.toContain('stale')
    expect(button('history').attributes('disabled')).toBeDefined()
    expect(button('own').attributes('disabled')).toBeUndefined()
  })
})

// The lens and Group by (MAS-1069): the bar over the narrowed rows, its label
// column, and the rows that stand for no peak of the scope.
describe('AssignmentLedger, groups', () => {
  const LENS = { title: 'CH2 series from C5H8O4, 4 batch peaks', column: 'Step', plot: true }
  const rows = [
    { id: 'a', mz: 100.05, consensus_formula: 'C5H8O4', lensLabel: 'root', verdict: null },
    {
      id: 'gap',
      ledgerKind: 'gap',
      lensLabel: '+1 CH2',
      pseudoFormula: 'C6H10O4',
      pseudoNote: 'no batch peak'
    },
    {
      id: 'absent',
      ledgerKind: 'absent',
      lensLabel: '+2 CH2',
      pseudoMz: 222.1,
      pseudoFormula: 'C7H12O4',
      pseudoIon: 'C7H12NO7-',
      pseudoNote: 'not in this sample'
    }
  ]

  it('names the group in a bar, labels each row and offers to plot it', async () => {
    const wrapper = mountLedger('batch', { props: { rows, lens: LENS } })
    expect(wrapper.find('[data-testid="lens-title"]').text()).toBe(LENS.title)
    // The label column comes after the scope's Plot column.
    expect(fields(wrapper).slice(0, 2)).toEqual(['multiple', 'lensLabel'])
    expect(column(wrapper, 'lensLabel').find('.head').text()).toBe('Step')
    expect(cell(wrapper, 'lensLabel', 'gap').text()).toBe('+1 CH2')

    await wrapper.find('[data-testid="lens-plot"]').trigger('click')
    await wrapper.find('[data-testid="lens-close"]').trigger('click')
    expect(wrapper.emitted('plot-lens')).toHaveLength(1)
    expect(wrapper.emitted('close-lens')).toHaveLength(1)
  })

  it('says under its label where a row differs from its member', () => {
    const differs = { note: 'differs: batch reads C5H8O4', tooltip: 'The batch reads' }
    const listed = [
      { ...rows[0], lensDiffers: differs },
      { ...rows[0], id: 'b', lensLabel: '+1 CH2', lensDiffers: null }
    ]
    const wrapper = mountLedger('batch', {
      props: { rows: listed, lens: LENS },
      directives: {
        tooltip: { mounted: (el, binding) => el.setAttribute('data-tooltip', binding.value ?? '') }
      }
    })
    const own = cell(wrapper, 'lensLabel', 'a')
    expect(own.find('[data-testid="lens-label"]').text()).toBe('root')
    const note = own.find('[data-testid="lens-differs"]')
    expect(note.text()).toBe(differs.note)
    expect(note.attributes('data-tooltip')).toBe(differs.tooltip)
    expect(cell(wrapper, 'lensLabel', 'b').find('[data-testid="lens-differs"]').exists()).toBe(
      false
    )
  })

  // The narrow rules know the lens (MAS-1498): the ledger carries
  // `under-lens` while one is open, and the lens column its class, which they
  // read for its minimum width.
  it('marks the ledger and its label column under a lens, and only then', async () => {
    const wrapper = mountLedger('batch', { props: { rows, lens: LENS } })
    expect(wrapper.find('.ledger').classes()).toContain('under-lens')
    expect(cell(wrapper, 'lensLabel', 'a').classes()).toContain('col-lens')
    expect(column(wrapper, 'lensLabel').find('.head').classes()).toContain('col-lens')
    await wrapper.setProps({ lens: null })
    expect(wrapper.find('.ledger').classes()).not.toContain('under-lens')
  })

  // A narrow ledger cuts the label: its hover holds it whole.
  it('names the label in full on hover', () => {
    const wrapper = mountLedger('batch', {
      props: { rows, lens: LENS },
      directives: {
        tooltip: { mounted: (el, binding) => el.setAttribute('data-tooltip', binding.value ?? '') }
      }
    })
    const label = cell(wrapper, 'lensLabel', 'gap').find('[data-testid="lens-label"]')
    expect(label.attributes('data-tooltip')).toBe('+1 CH2')
  })

  // A narrow ledger cuts the Ion cell's text (MAS-1537, MAS-1791): the
  // ledger's own text carries the full ion as its hover, as a scope's does.
  it.each(['sample', 'batch'])('names the ion in full on hover, %s scope', (scope) => {
    const wrapper = mountLedger(scope, {
      props: { lens: LENS },
      directives: {
        tooltip: { mounted: (el, binding) => el.setAttribute('data-tooltip', binding.value ?? '') }
      }
    })
    const ion = SCOPES[scope].fields.ion
    const text = cell(wrapper, ion, 'a').find('.ion-cell .ion-text')
    expect(text.text()).toBe(SCOPES[scope].rows[0][ion])
    expect(text.attributes('data-tooltip')).toBe(SCOPES[scope].rows[0][ion])
  })

  // The cut takes the text and no more: the xN pill beside it, a button that
  // opens the channel lens, is in sight, whole and clickable at every width,
  // and no narrow rule styles it. The text is cut at the step's width and
  // below, which comes sooner under a lens.
  describe('the Ion cell at a width', () => {
    const ionStep = (lens) => (lens ? 726 : 630)
    const opened = vi.fn()
    const mountIon = (lens) =>
      mountLedger('sample', {
        props: {
          rows: [{ id: 'a', ...row('sample', { formula: 'C10H12', intensity: 500 }) }],
          lens
        },
        slots: {
          ion: () => [
            h('span', { class: 'mech ion-text' }, '[M+C2H5OH+H]+'),
            h('button', { class: 'channel-pill', onClick: opened }, '×2')
          ]
        }
      })
    const cutBy = (text, width) =>
      rulesOn(text.element, width).filter((rule) => rule.declarations['text-overflow'])

    it.each([[LENS], [null]])(
      'cuts the text at the step and below, the pill never, lens %j',
      async (lens) => {
        opened.mockClear()
        const wrapper = mountIon(lens)
        const ionCell = cell(wrapper, 'mech', 'a')
        const text = ionCell.find('.ion-text')
        const pill = ionCell.find('.channel-pill')
        for (let width = 300; width <= 1600; width += 0.5) {
          const at = `at ${width} px`
          const cut = cutBy(text, width)
          expect(cut.length > 0, at).toBe(width <= ionStep(lens))
          for (const rule of cut)
            expect(rule.declarations, at).toMatchObject({ overflow: 'hidden' })
          expect(rulesOn(pill.element, width), at).toEqual([])
          expect(seenAt(pill.element, width), at).toBe(true)
        }
        await pill.trigger('click')
        expect(opened).toHaveBeenCalledTimes(1)
      }
    )

    // A lens's own row for an absent channel holds its ion too, and one
    // uncut ion would keep the whole column at its width: it is cut as a
    // member's is, with the full ion on hover.
    it.each([
      ['sample', LENS],
      ['batch', LENS],
      ['sample', null],
      ['batch', null]
    ])("cuts an absent channel's ion, %s scope, lens %j", (scope, lens) => {
      const ion = SCOPES[scope].fields.ion
      const absent = {
        id: 'absent',
        ledgerKind: 'absent',
        lensLabel: '+H',
        pseudoMz: 222.1,
        pseudoFormula: 'C7H12O4',
        pseudoIon: '[M+CH4N2O+H]+',
        pseudoNote: 'not in this sample'
      }
      const wrapper = mountLedger(scope, {
        props: { rows: [absent], lens },
        directives: {
          tooltip: {
            mounted: (el, binding) => el.setAttribute('data-tooltip', binding.value ?? '')
          }
        }
      })
      const text = cell(wrapper, ion, 'absent').find('.ion-cell .ion-text')
      expect(text.text()).toBe('[M+CH4N2O+H]+')
      expect(text.attributes('data-tooltip')).toBe('[M+CH4N2O+H]+')
      for (let width = 300; width <= 1600; width += 0.5) {
        const at = `at ${width} px`
        const cut = cutBy(text, width)
        expect(cut.length > 0, at).toBe(width <= ionStep(lens))
        for (const rule of cut) expect(rule.declarations, at).toMatchObject({ overflow: 'hidden' })
        const capped = rulesOn(text.element.parentElement, width).filter(
          (rule) => rule.declarations['max-width']
        )
        expect(capped.length > 0, at).toBe(width <= ionStep(lens))
      }
    })
  })

  // Under a lens the Level column drops 96 px sooner, and the level moves to
  // the Tier cell with it, so the level stays in view and shows once.
  it.each([
    [LENS, 1156, ['tier']],
    [LENS, 1157, ['level']],
    [null, 1060, ['tier']],
    [null, 1061, ['level']]
  ])('under the lens %j at %i px shows the level in %j', (lens, width, places) => {
    const levelled = [{ id: 'a', ...row('batch', { formula: 'C2H6', intensity: 500 }) }]
    const wrapper = mountLedger('batch', {
      props: { rows: levelled, lens, hasLevels: true },
      slots: {
        tier: () => h('span', { class: 'own-tier' }),
        level: () => h('span', { class: 'own-level' })
      }
    })
    const found = [
      ['tier', cell(wrapper, 'tierRank', 'a')],
      ['level', cell(wrapper, SCOPES.batch.fields.level, 'a')]
    ]
      .filter(([, at]) => at.findAll('.own-level').some((chip) => shownAt(chip.element, width)))
      .map(([place]) => place)
    expect(found).toEqual(places)
  })

  it('draws neither the bar nor the column without a lens, nor Plot where it is not offered', () => {
    const wrapper = mountLedger('batch', { props: { rows: rows.slice(0, 1) } })
    expect(wrapper.find('[data-testid="lens-bar"]').exists()).toBe(false)
    expect(fields(wrapper)).not.toContain('lensLabel')
    const sample = mountLedger('sample', { props: { rows, lens: { ...LENS, plot: false } } })
    expect(sample.find('[data-testid="lens-plot"]').exists()).toBe(false)
  })

  it('closes on Escape, but not while a menu over it takes the key', async () => {
    const wrapper = mountLedger('batch', { props: { rows, lens: LENS }, attachTo: document.body })
    const popover = document.createElement('div')
    popover.className = 'p-popover'
    const inside = document.createElement('button')
    popover.appendChild(inside)
    document.body.appendChild(popover)
    inside.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    expect(wrapper.emitted('close-lens')).toBeUndefined()
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(wrapper.emitted('close-lens')).toHaveLength(1)
    popover.remove()

    // Closed, it listens no more.
    const removed = vi.spyOn(window, 'removeEventListener')
    await wrapper.setProps({ lens: null })
    expect(removed).toHaveBeenCalledWith('keydown', expect.any(Function))
    removed.mockRestore()
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(wrapper.emitted('close-lens')).toHaveLength(1)
    wrapper.unmount()
  })

  // A destination hides the ledger but leaves it mounted. The sidebar leaves an
  // Escape in a text field alone, such as Raw files' Search filenames.
  it('stays open on Escape in a text field of a destination over it', () => {
    const wrapper = mountLedger('batch', { props: { rows, lens: LENS }, attachTo: document.body })
    const search = document.createElement('input')
    document.body.appendChild(search)
    const escape = () =>
      search.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))

    mocks.destination.active = 'raw-files'
    escape()
    expect(wrapper.emitted('close-lens')).toBeUndefined()

    mocks.destination.active = null
    escape()
    expect(wrapper.emitted('close-lens')).toHaveLength(1)
    search.remove()
    wrapper.unmount()
  })

  it('draws a gap and an absent member greyed, with what each is and no tier or verdict', () => {
    const wrapper = mountLedger('batch', { props: { rows, lens: LENS } })
    const rowClass = wrapper.findComponent(DataTable).props('rowClass')
    expect(rowClass(rows[1])).toEqual(['ledger-pseudo ledger-gap'])
    expect(rowClass(rows[0])).toEqual([])

    const gap = cell(wrapper, 'consensus_formula', 'gap')
    const parts = (el) => el.findAll('span').map((span) => span.text())
    expect(parts(gap.find('[data-testid="pseudo-gap"]'))).toEqual(['C6H10O4', 'no batch peak'])
    const absent = cell(wrapper, 'consensus_formula', 'absent')
    expect(parts(absent.find('[data-testid="pseudo-absent"]'))).toEqual([
      'C7H12O4',
      'not in this sample'
    ])
    // The absent member's m/z is no link: there is no row to open.
    expect(cell(wrapper, 'mz', 'absent').find('[data-testid="ledger-mz"]').exists()).toBe(false)
    expect(cell(wrapper, 'mz', 'absent').text()).toBe('222.1000')
    expect(cell(wrapper, 'consensus_ion_formula', 'absent').text()).toBe('C7H12NO7-')
    for (const id of ['gap', 'absent']) {
      expect(cell(wrapper, 'tierRank', id).find('.tier-tag').exists()).toBe(false)
      expect(cell(wrapper, 'verdictRank', id).find('button').exists()).toBe(false)
    }
    expect(cell(wrapper, 'mz', 'a').find('[data-testid="ledger-mz"]').exists()).toBe(true)
  })

  it('gives a row that stands for no peak no tier, level or action', () => {
    const wrapper = mountLedger('batch', {
      props: { rows, lens: LENS, hasLevels: true },
      slots: {
        actions: () => h('button', { class: 'act' }),
        tier: () => h('span', { class: 'tier-slot' })
      }
    })
    expect(cell(wrapper, 'tierRank', 'a').find('.tier-slot').exists()).toBe(true)
    expect(cell(wrapper, 'tierRank', 'gap').find('.tier-slot').exists()).toBe(false)
    const actions = wrapper.findAll('.column').at(-1)
    expect(actions.find('.cell[data-row="a"] .act').exists()).toBe(true)
    expect(actions.find('.cell[data-row="gap"] .act').exists()).toBe(false)
    expect(cell(wrapper, 'member_level', 'a').find('.level-cell').exists()).toBe(true)
    expect(cell(wrapper, 'member_level', 'absent').find('.level-cell').exists()).toBe(false)
  })

  it('draws a group line: its name and its count, folded by a button', async () => {
    const line = {
      id: 'g',
      ledgerKind: 'group',
      groupKey: 'k',
      groupName: 'C6H10O4',
      groupCount: '2 batch peaks',
      collapsed: false
    }
    const wrapper = mountLedger('batch', { props: { rows: [line] } })
    const button = cell(wrapper, 'consensus_formula', 'g').find('[data-testid="group-line"]')
    expect(button.element.tagName).toBe('BUTTON')
    expect(button.find('.group-name').text()).toBe('C6H10O4')
    expect(button.find('.group-count').text()).toBe('2 batch peaks')
    expect(button.attributes('aria-label')).toBe('Fold C6H10O4, 2 batch peaks')
    expect(button.attributes('aria-expanded')).toBe('true')
    await button.trigger('click')
    expect(wrapper.emitted('toggle-group')).toEqual([[line]])
    // Enter and Space stop at the button: the table would read them as a
    // selection of the row.
    const outer = vi.fn()
    wrapper.element.addEventListener('keydown', outer)
    await button.trigger('keydown', { key: 'Enter' })
    await button.trigger('keydown', { key: ' ' })
    expect(outer).not.toHaveBeenCalled()
  })

  // A group has no tier of its own: its header's Tier, Level and verdict
  // cells stay empty, in either scope, whatever its members carry.
  it.each(['sample', 'batch'])('draws no tier, level or verdict on a group line (%s)', (scope) => {
    const f = SCOPES[scope].fields
    const line = {
      id: 'g',
      ledgerKind: 'group',
      groupName: 'C6H10O4',
      groupCount: '2 peaks',
      // What an older pane put on the line: drawn nowhere now.
      groupTier: 'assigned',
      groupRole: 'reagent',
      engine_tier: 'assigned',
      verdict: { verdict: 'confirmed' },
      collapsed: false
    }
    const member = { id: 'a', [f.mz]: 100.05, [f.formula]: 'C6H10O4' }
    const wrapper = mountLedger(scope, {
      props: { rows: [line, member], engineReadings: true, hasLevels: true },
      slots: {
        tier: () => h('span', { class: 'tier-slot' }),
        level: () => h('span', { class: 'level-slot' })
      }
    })
    const tier = cell(wrapper, 'tierRank', 'g')
    expect(tier.find('.tier-tag').exists()).toBe(false)
    expect(tier.find('.tier-slot').exists()).toBe(false)
    expect(tier.find('.level-slot').exists()).toBe(false)
    expect(cell(wrapper, f.level, 'g').find('.level-slot').exists()).toBe(false)
    expect(cell(wrapper, 'verdictRank', 'g').find('button').exists()).toBe(false)
    // Its member draws all three.
    expect(cell(wrapper, 'tierRank', 'a').find('.tier-slot').exists()).toBe(true)
    expect(cell(wrapper, f.level, 'a').find('.level-slot').exists()).toBe(true)
    expect(cell(wrapper, 'verdictRank', 'a').find('button').exists()).toBe(true)
  })

  // The rows under a group line carry its guide, up to the next group line;
  // the header itself, a row before any group line and a lens's rows do not.
  it('marks every row under a group line, its lines and references included', () => {
    const rows = [
      { id: 'g1', ledgerKind: 'group', groupName: 'C6H10O4', groupCount: '2 batch peaks' },
      { id: 'a', mz: 100 },
      { id: 'a-line', mz: 101, parentId: 'a' },
      { id: 'ref', ledgerKind: 'reference', pseudoNote: 'listed under C5H8O4' },
      { id: 'g2', ledgerKind: 'group', groupName: 'Ungrouped', groupCount: '1 batch peak' },
      { id: 'b', mz: 200 }
    ]
    const wrapper = mountLedger('batch', { props: { rows } })
    const rowClass = wrapper.findComponent(DataTable).props('rowClass')
    const marked = rows.filter((r) => rowClass(r).includes('ledger-in-group')).map((r) => r.id)
    expect(marked).toEqual(['a', 'a-line', 'ref', 'b'])
    // A line under a group keeps its own quiet class beside the guide.
    expect(rowClass(rows[2])).toEqual(['ledger-line', 'ledger-in-group'])
    expect(rowClass(rows[0])).toEqual(['ledger-pseudo ledger-group'])
  })

  it('marks no row where no group line is drawn, as under the lens', () => {
    const rows = [
      { id: 'a', mz: 100, lensLabel: 'root' },
      { id: 'gap', ledgerKind: 'gap', lensLabel: '+1 CH2', pseudoNote: 'no batch peak' }
    ]
    const wrapper = mountLedger('batch', {
      props: { rows, lens: { title: 'A series', column: 'Step' } }
    })
    const rowClass = wrapper.findComponent(DataTable).props('rowClass')
    expect(rows.some((r) => rowClass(r).includes('ledger-in-group'))).toBe(false)
  })
})

// The header's menus are kept inside the window as the row popovers are
// (lib/popoverFit.js), next to the listeners that track whether they are open.
describe('AssignmentLedger, header menus fit the window', () => {
  it.each(['sample', 'batch'])('binds the fit to the Show and More menus (%s)', (scope) => {
    const wrapper = mountLedger(scope)
    const menus = wrapper
      .findAllComponents(STUBS.Popover)
      .filter((menu) => ['Show', 'More ledger actions'].includes(menu.attributes('aria-label')))
    expect(menus).toHaveLength(2)
    for (const menu of menus) {
      const { onShow, onHide } = menu.vm.$.vnode.props
      // Its own open flag and the fit, both.
      expect(Array.isArray(onShow) && onShow.length).toBe(2)
      expect(Array.isArray(onHide) && onHide.length).toBe(2)
    }
  })
})
