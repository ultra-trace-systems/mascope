<script setup>
import { ref, reactive, computed, watch, watchEffect, onMounted, onBeforeUnmount } from 'vue'

import ConfirmDialog from 'primevue/confirmdialog'
import FloatLabel from 'primevue/floatlabel'
import SelectButton from 'primevue/selectbutton'
import Tabs from 'primevue/tabs'
import TabList from 'primevue/tablist'
import Tab from 'primevue/tab'
import TabPanels from 'primevue/tabpanels'
import TabPanel from 'primevue/tabpanel'
import RadioButton from 'primevue/radiobutton'
import InputText from 'primevue/inputtext'
import Panel from 'primevue/panel'
import Button from 'primevue/button'
import Checkbox from 'primevue/checkbox'
import DataTable from 'primevue/datatable'
import Column from 'primevue/column'
import Message from 'primevue/message'
import Listbox from 'primevue/listbox'
import Select from 'primevue/select'
import IconField from 'primevue/iconfield'
import InputIcon from 'primevue/inputicon'
import { useConfirm } from 'primevue/useconfirm'

import { api } from '@/api'
import { useApp } from '@/stores'
import { equals } from '@/lib/table'
import { BaseClipboardContext } from '@/lib/base'
import {
  isValidChemicalFormula,
  isSameCompound,
  isIsomer,
  inchikeyOf,
  findExistingCompound,
  findCasConflict,
  casConflictMessage,
  parseCompoundPaste,
  validateCompoundPaste,
  compoundIdentity,
  isValidInchi,
  isValidInchikey
} from '@/lib/chem'
import { clone } from '@/lib/utils'
import { collectionTypes, getAllowedDatasetTypes, getAllowedBatchTypes } from '@/lib/constants'
import { ROLES } from '@/lib/roles'
import { canEditWorkspace } from '@/lib/permissions'
import { workspaceIcon } from '@/stores/data/modules/workspace'

import BaseFormDialog from './BaseFormDialog.vue'

const confirm = useConfirm()

const app = useApp()
const layer = 'dialog_target_op' // Help-mode layer for dialog

const action = defineModel('action')

// Use detailed collection
const original = computed(() => app.data.target.collection.detailed)

// dialog visibility reactivity
const visible = ref(false)

// Prevents watchers from interfering during initialization
const initializing = ref(false)

// Collection info
const GLOBAL_SENTINEL = '__global__'

// Collection info
const info = reactive({
  id: null,
  name: '',
  desc: '',
  type: 'TARGETS',
  // null = no scope picked yet (Save waits for one); GLOBAL_SENTINEL = global
  workspace_id: null
})

// Compounds state
const compounds = reactive({
  loaded: [], // Loaded from selected collection
  selected: [], // Currently selected compounds
  initial: [], // Initial selection snapshot for change tracking
  created: [] // New compounds created in this dialog
})

// Batches state - spans multiple datasets
const batches = reactive({
  loaded: [], // Batches from current dataset only
  selected: [], // Selected batches across ALL datasets
  initial: [] // Initial selection snapshot for change tracking
})

// UI selection state
const selected = reactive({
  dataset: null,
  source: 'collection',
  collection: 'all-compounds', // for adding compounds
  search: '',
  tab: 'compounds'
})
const add = reactive({
  formula: null,
  name: null,
  cas: null,
  inchikey: null,
  inchi: null,
  smiles: null
})
// The Create new form's Structure group, collapsed until the user opens it.
const addStructureCollapsed = ref(true)
// Stored compounds a pasted or entered row reused while carrying a structure.
// The stored compound keeps its own: a structure is changed in Edit compound,
// so the row says the one given was not applied.
const structureNotApplied = ref(new Set())
// Inside the row's Add or Keep badge: the paste panel lays its badges out
// absolutely, so an icon beside one would sit on top of it.
const structureNotAppliedTip =
  'This row reuses a stored compound, which keeps its own structure. ' +
  'The InChIKey, InChI or SMILES given was not applied: change it in Edit compound.'
// Stored compounds a pasted or entered row matched by its InChIKey: the same
// structure, so nothing of it is left out.
const structureMatched = ref(new Set())
const structureMatchedTip = "This row has the stored compound's InChIKey: it is the same compound."
// A created row of a formula another compound has, told apart by its InChIKey.
const isomerTip = (other) =>
  `Created as another compound: its InChIKey differs from that of ${other}, ` +
  'which has the same formula.'
const deleteOrphans = ref(true)

// The optional anchors of a CALIBRANTS collection, by compound id: anchors a
// file need not hold, such as a calibration's background. A TOF fit's share of
// the collection's lines counts their lines only where the fit kept them.
// `initial` is the marks the collection was read with.
// `taken` is the compounds a take from another calibration collection marked,
// by compound id, each with the id of the collection it came from.
const anchors = reactive({ marked: new Set(), initial: new Set(), taken: new Map() })
const isCalibration = computed(() => info.type === 'CALIBRANTS')
const anchorHint =
  "An optional anchor's lines count toward a TOF fit's share of the collection's lines " +
  'only where the fit kept them.'
const createdAnchorTip =
  'A compound created in this save has no id yet: save the collection, then mark it here.'
// The ids of the compounds the collection holds after the save.
const heldIds = computed(() => new Set(compounds.selected.map((c) => c.target_compound_id)))
// The marks a save sends: the held compounds checked, a removed one left out.
const anchorIds = computed(() => [...heldIds.value].filter((id) => anchors.marked.has(id)).sort())
// Whether the marks a save sends differ from those the collection was read
// with. A compound added or removed changes them only with the compounds.
const anchorsChanged = computed(
  () => [...anchors.initial].sort().join('\n') !== anchorIds.value.join('\n')
)
function setAnchor(row, marked) {
  const next = new Set(anchors.marked)
  if (marked) {
    next.add(row.target_compound_id)
  } else {
    next.delete(row.target_compound_id)
  }
  anchors.marked = next
}

// The collection the Add compounds panel lists, when it is one and not All
// compounds: its id, its name and the compounds it marks as optional anchors.
const source = reactive({ id: null, name: '', anchors: new Set() })
const resetSource = () => Object.assign(source, { id: null, name: '', anchors: new Set() })

/**
 * Take compounds from the Add compounds panel: `next` is the selection after
 * the take. A compound taken from a source that marks it as an optional
 * anchor arrives marked too, whatever the type of the collection is at the
 * take: the marks show, and a save sends them, once it is a calibration
 * collection, so a type picked after the take still finds them. A compound
 * the collection already holds, or held when the dialog opened, keeps its own
 * mark.
 */
function take(next) {
  const held = new Set([
    ...heldIds.value,
    ...(action.value?.startsWith('update')
      ? (original.value?.target_compounds ?? []).map((c) => c.target_compound_id)
      : [])
  ])
  const arrived = next
    .map((c) => c.target_compound_id)
    .filter((id) => !held.has(id) && source.anchors.has(id))
  if (arrived.length) {
    const marked = new Set(anchors.marked)
    const taken = new Map(anchors.taken)
    for (const id of arrived) {
      marked.add(id)
      taken.set(id, source.id)
    }
    anchors.marked = marked
    anchors.taken = taken
  }
  compounds.selected = next
}

// A compound taken with its mark and then removed takes the mark with it.
watch(heldIds, (held) => {
  const gone = [...anchors.taken.keys()].filter((id) => !held.has(id))
  if (!gone.length) return
  const marked = new Set(anchors.marked)
  const taken = new Map(anchors.taken)
  for (const id of gone) {
    marked.delete(id)
    taken.delete(id)
  }
  anchors.marked = marked
  anchors.taken = taken
})

// How many of the compounds taken from the listed source arrived marked, for
// the line under the picker; none says nothing. A removed one has left
// `taken` already.
const arrivedMarked = computed(() =>
  isCalibration.value && source.id
    ? [...anchors.taken.values()].filter((from) => from === source.id).length
    : 0
)

const key = reactive({
  targets: 0
})

const columns = [
  { field: 'target_compound_name', label: 'Name' },
  { field: 'target_compound_formula', label: 'Formula' },
  { field: 'cas_number', label: 'CAS' },
  { field: 'status', label: 'Status' }
]

const title = computed(() => {
  // Define the modal title based on the action
  let title = ''
  switch (action.value) {
    case 'create':
      title = 'Create target collection'
      break
    case 'update':
      title = 'Edit target collection'
      break
    case 'update_batches':
      title = 'Edit batches of target collection'
      break
    case 'delete':
      title = 'Delete target collection'
      break
  }
  return title
})

const changes = computed(() =>
  [
    ...compounds.selected,
    ...compounds.created,
    ...compounds.initial.filter(
      (initial) =>
        !compounds.selected.find(
          (selected) => selected.target_compound_id == initial.target_compound_id
        )
    )
  ].map((comp) => {
    const selected = compounds.selected.some(
      (selected) => selected.target_compound_id == comp.target_compound_id
    )
    const prexisting = compounds.initial.some(
      (init) => init.target_compound_id == comp.target_compound_id
    )
    const created = compounds.created.some((created) => isSameCompound(created, comp))
    const added = comp.target_compound_id && !prexisting
    const removed = prexisting && !selected
    let status
    if (created) {
      status = '1 create'
    }
    if (selected) {
      if (added) {
        status = '2 add'
      } else if (prexisting) {
        status = '3 keep'
      }
    } else {
      if (removed) {
        status = '4 remove'
      }
    }
    // The compound of the same formula a created row was told apart from.
    const isomer = created
      ? [...app.data.target.compound.list, ...compounds.created].find((other) =>
          isIsomer(other, comp)
        )
      : null
    return {
      ...comp,
      status,
      structureNotApplied: structureNotApplied.value.has(comp.target_compound_id),
      structureMatched: structureMatched.value.has(comp.target_compound_id),
      isomerOf: isomer ? isomer.target_compound_name || isomer.target_compound_formula : null
    }
  })
)

const filteredDatasets = computed(() => {
  if (!info.type) return app.data.dataset.list

  const allowedDatasetTypes = getAllowedDatasetTypes(info.type)
  return app.data.dataset.list
    .filter((dataset) => allowedDatasetTypes.includes(dataset.dataset_type))
    .sort((a, b) => {
      // ensure the current dataset comes first if it's allowed
      if (a.dataset_id == app.data.dataset.focusedId) return -1
      if (b.dataset_id == app.data.dataset.focusedId) return 1
      return 0
    })
    .map((dataset) => ({
      // create labels, demarcating the current one
      ...dataset,
      label:
        dataset.dataset_id === app.data.dataset.focusedId
          ? `${dataset.dataset_name} (current)`
          : dataset.dataset_name
    }))
})

const allowedBatchTypes = computed(() => getAllowedBatchTypes(info.type))

/**
 * Writable boolean tracking whether all currently-loaded batches (for the
 * selected dataset) are present in the global batches.selected.
 *
 * Getter: derives from batches.loaded + batches.selected, so the checkbox
 * stays in sync with individual row toggles, programmatic selection changes
 * (auto-add on type pick, init for update_batches), and dataset switches.
 *
 * Setter:
 *   - true  -> append every loaded batch missing from batches.selected
 *   - false -> remove every loaded batch from batches.selected
 *
 * batches.selected spans all datasets; this only affects the loaded subset
 * (current dataset), leaving selections in other datasets untouched.
 */
const allBatchesSelected = computed({
  get() {
    return (
      batches.loaded.length > 0 &&
      batches.loaded.every((b) =>
        batches.selected.some((s) => s.sample_batch_id === b.sample_batch_id)
      )
    )
  },
  set(select) {
    if (select) {
      const ids = new Set(batches.selected.map((b) => b.sample_batch_id))
      batches.selected = [
        ...batches.selected,
        ...batches.loaded.filter((l) => !ids.has(l.sample_batch_id))
      ]
    } else {
      const ids = new Set(batches.loaded.map((b) => b.sample_batch_id))
      batches.selected = batches.selected.filter((s) => !ids.has(s.sample_batch_id))
    }
  }
})

/**
 * Writable boolean tracking whether all currently-loaded compounds are
 * present in compounds.selected.
 *
 * Getter: derives from compounds.loaded + compounds.selected, so the
 * checkbox stays in sync with row-level toggles, programmatic changes,
 * and source/collection switches.
 *
 * Setter:
 *   - true  -> append every loaded compound missing from compounds.selected
 *   - false -> remove every loaded compound from compounds.selected
 *
 * Compounds are matched by target_compound_id, as the row handlers match
 * them: every row of compounds.loaded is a stored compound and has one, and
 * two stored isomers share a formula. A pending create in compounds.selected
 * has no id, matches no loaded row, and is left as it is.
 */
const allCompoundsSelected = computed({
  get() {
    return (
      compounds.loaded.length > 0 &&
      compounds.loaded.every((c) =>
        compounds.selected.some((s) => s.target_compound_id === c.target_compound_id)
      )
    )
  },
  set(select) {
    if (select) {
      const ids = new Set(compounds.selected.map((c) => c.target_compound_id))
      take([
        ...compounds.selected,
        ...compounds.loaded.filter((l) => !ids.has(l.target_compound_id))
      ])
    } else {
      const ids = new Set(compounds.loaded.map((c) => c.target_compound_id))
      compounds.selected = compounds.selected.filter((s) => !ids.has(s.target_compound_id))
    }
  }
})

/**
 * Compact badge styling for status Message components in the changes DataTable.
 * Targets PrimeVue Message's internal sections (root/content/text/icon) via pt.
 */

const statusBadgePt = {
  root: { style: 'width: fit-content; margin: 0;' },
  content: { style: 'padding: 0.3rem 0.6rem; align-items: center;' },
  text: { style: 'font-size: 13px; line-height: 1.3;' },
  icon: { style: 'font-size: 13px;' }
}
const removeBadgePt = {
  ...statusBadgePt,
  text: { style: 'font-size: 13px; line-height: 1.3; font-weight: 600;' }
}

function remove(compound) {
  if (compound.status == '1 create') {
    compounds.created = compounds.created.filter((selected) => !isSameCompound(selected, compound))
  } else {
    // Selected compounds are stored ones: compare by id, as a formula match
    // would take a same-formula isomer along.
    compounds.selected = compounds.selected.filter(
      (selected) => selected.target_compound_id !== compound.target_compound_id
    )
  }
}
function restore(compound) {
  compounds.selected.push(compound)
}

// Whether the stored compound a row resolved to is in the selection already.
// A row matched by its InChIKey is that compound, so it is checked by id: a
// keyless compound of the formula in the selection is not it. Any other row
// is checked by identity against the selection, as it was before structures,
// so a formula-only row does not add a second compound of its formula.
function inSelection(row, record) {
  const key = inchikeyOf(row)
  if (record && key && key === inchikeyOf(record)) {
    return compounds.selected.some((comp) => comp.target_compound_id === record.target_compound_id)
  }
  return compounds.selected.some((comp) => isSameCompound(comp, row))
}

// The compounds a row's CAS number is checked against: the library and the
// rows this dialog creates.
const casCheckedAgainst = () => [...app.data.target.compound.list, ...compounds.created]

/**
 * A paste is checked as `validateCompoundPaste` does, and then refused when
 * one of its rows has the CAS number of a compound with another InChIKey:
 * the stored ones, the rows created already, or a row above it in the paste.
 * The save would be refused for it, naming both.
 */
function validatePaste(data) {
  const result = validateCompoundPaste(data)
  if (!result.valid) return result
  const seen = casCheckedAgainst()
  for (const pasted of data) {
    const row = { ...pasted, ...compoundIdentity(pasted) }
    const other = findCasConflict(seen, row)
    if (other) {
      return { valid: false, severity: 'warn', message: casConflictMessage(row, other) }
    }
    seen.push(row)
  }
  return result
}

function loadSpreadsheet({ rows }) {
  let prexisting = []
  // the pasted row behind each entry of prexisting
  const prexistingRows = []
  rows.forEach((compound) => {
    const identity = compoundIdentity(compound)
    const record = findExistingCompound(app.data.target.compound.list, compound)
    if (record) {
      prexisting.push(record)
      prexistingRows.push(compound)
      if (identity.inchikey && inchikeyOf(identity) === inchikeyOf(record)) {
        structureMatched.value = new Set(structureMatched.value).add(record.target_compound_id)
      } else if (Object.values(identity).some(Boolean)) {
        structureNotApplied.value = new Set(structureNotApplied.value).add(
          record.target_compound_id
        )
      }
    } else {
      const created = findExistingCompound(compounds.created, compound)
      if (!created) {
        // A blank identity cell is no identity: the API refuses an empty one.
        compounds.created.push({ ...compound, ...identity })
      }
    }
  })
  const index = new Map(
    [...compounds.selected, ...prexisting].map((compound) => [
      compound.target_compound_id ?? compound.target_compound_formula,
      compound
    ])
  )
  const reconciled = prexisting.map((compound) => {
    // Use object from compounds.loaded if available (for proper DataTable selection)
    const loadedCompound = compounds.loaded.find(
      (loaded) => loaded.target_compound_id === compound.target_compound_id
    )

    return (
      loadedCompound ||
      index.get(compound.target_compound_id ?? compound.target_compound_formula) ||
      compound
    )
  })
  const unselected = (added, i) => !inSelection(prexistingRows[i], added)
  compounds.selected.push(...reconciled.filter(unselected))
  // force DataTable re-render
  key.targets += 1
}

function execute() {
  const common = {
    target_collection_name: info.name,
    target_collection_description: info.desc,
    target_collection_type: info.type,
    workspace_id: info.workspace_id === GLOBAL_SENTINEL ? null : info.workspace_id
  }
  const target_collection_id = original.value?.target_collection_id
  const target_compound_ids = [
    ...new Set(compounds.selected?.map(({ target_compound_id }) => target_compound_id) ?? [])
  ]
  const sample_batch_ids = batches.selected.map(({ sample_batch_id }) => sample_batch_id)
  const target_compounds_create = compounds.created
  // Only a calibration collection sends its marks, the whole list: every
  // other type's request stays as it was.
  const optionalAnchors = isCalibration.value
    ? { optional_anchor_compound_ids: anchorIds.value }
    : {}

  switch (action.value) {
    case 'create': {
      const existing = target_compound_ids.length
      const created = target_compounds_create.length
      const totalCompounds = existing + created
      const focusedBatchId = app.data.batch.focusedId
      const focusedIncluded = focusedBatchId
        ? batches.selected.some((b) => b.sample_batch_id === focusedBatchId)
        : false
      const otherCount = batches.selected.length - (focusedIncluded ? 1 : 0)

      let batchSummary
      if (batches.selected.length === 0) {
        batchSummary = focusedBatchId
          ? 'Not assigned to current batch or any other batch.'
          : 'Not assigned to any batch.'
      } else if (!focusedBatchId) {
        batchSummary = `Assigned to ${batches.selected.length} batch${batches.selected.length === 1 ? '' : 'es'}.`
      } else if (focusedIncluded && otherCount === 0) {
        batchSummary = 'Assigned to current batch.'
      } else if (focusedIncluded) {
        batchSummary = `Assigned to current batch and ${otherCount} other${otherCount === 1 ? '' : 's'}.`
      } else {
        batchSummary = `Not assigned to current batch, but assigned to ${otherCount} other${otherCount === 1 ? '' : 's'}.`
      }

      const compoundSummary =
        totalCompounds === 0
          ? 'No compounds yet - assign peaks or update this collection later.'
          : `Total ${totalCompounds} compounds (${created} new, ${existing} existing from other collections).`
      const scopeSummary =
        info.workspace_id === GLOBAL_SENTINEL
          ? 'Scope: Global (shared across all workspaces).'
          : `Scope: ${workspaceScopeOptions.value.find((o) => o.value === info.workspace_id)?.label ?? 'Unknown workspace'}.`
      confirm.require({
        group: 'target-collection-create',
        icon: 'pi pi-info-circle',
        header: `Creating ${info.name} (${info.type})`,
        message: {
          intro: 'Please review collection parameters before creating:',
          items: [scopeSummary, batchSummary, compoundSummary]
        },
        accept: () => {
          app.data.target.collection.create({
            ...common,
            target_compound_ids,
            sample_batch_ids,
            target_compounds_create,
            ...optionalAnchors
          })
          action.value = null
        },
        acceptProps: { label: 'Create', icon: 'pi pi-check' },
        rejectProps: { label: 'Cancel', severity: 'secondary' }
      })

      return
    }
    case 'update': {
      const doUpdate = () => {
        app.data.target.collection.update({
          ...common,
          target_collection_id,
          target_compound_ids,
          target_compounds_create,
          ...optionalAnchors
        })
        action.value = null
      }
      if (info.type === 'CALIBRANTS') {
        const compoundsChanged = !equals(
          compounds.initial,
          compounds.selected,
          'target_compound_id'
        )
        const compoundsCreated = compounds.created.length > 0
        if (compoundsChanged || compoundsCreated || anchorsChanged.value) {
          confirm.require({
            icon: 'pi pi-exclamation-triangle',
            header: 'Edit calibration collection',
            message:
              'Editing a calibration collection affects how associated samples are calibrated. ' +
              'Its calibrated batches are flagged recalibrate; nothing is re-run now. ' +
              'Are you sure you want to proceed?',
            accept: doUpdate,
            acceptProps: {
              icon: 'pi pi-check',
              label: 'Save',
              severity: 'warn'
            },
            rejectProps: {
              label: 'Cancel',
              severity: 'secondary'
            }
          })
          return
        }
      }
      doUpdate()
      return
    }
    case 'update_batches': {
      // Only batch associations change here - sending the basic fields
      // (in particular workspace_id) would needlessly trigger scope checks
      app.data.target.collection.update({
        target_collection_id,
        sample_batch_ids
      })
      break
    }
    case 'delete': {
      confirm.require({
        icon: 'pi pi-exclamation-triangle',
        header: 'Delete collection',
        message: `Are you sure you want to delete '${info.name}' target collection?`,
        accept: () => {
          app.data.target.collection.delete({
            collectionId: info.id,
            collectionName: info.name,
            deleteOrphanCompounds: deleteOrphans.value
          })
          action.value = null
        },
        acceptProps: {
          icon: 'pi pi-trash',
          label: 'Delete',
          severity: 'danger'
        },
        rejectProps: {
          icon: 'pi pi-times',
          label: 'Cancel',
          severity: 'secondary'
        }
      })
      break
    }
  }
  action.value = null
}
const executeLabel = computed(
  () =>
    ({ create: 'Create', update: 'Save', update_batches: 'Save', delete: 'Delete' })[action.value]
)
const invalidated = computed(() => {
  switch (action.value) {
    case 'create':
      return !info.name || !info.type || !info.workspace_id

    case 'update': {
      const infoChanged =
        info.name !== original.value.target_collection_name ||
        info.desc !== original.value.target_collection_description ||
        info.type !== original.value.target_collection_type ||
        (info.workspace_id === GLOBAL_SENTINEL ? null : info.workspace_id) !==
          (original.value.workspace_id ?? null)
      const compoundsChanged = !equals(compounds.initial, compounds.selected, 'target_compound_id')
      const compoundsCreated = compounds.created.length > 0 // Check if new compounds were added
      const marksChanged = isCalibration.value && anchorsChanged.value
      return !(infoChanged || compoundsChanged || compoundsCreated || marksChanged)
    }
    case 'update_batches':
      return equals(batches.initial, batches.selected, 'sample_batch_id')
    default:
      return false
  }
})
// What the disabled primary says when hovered.
const invalidReason = computed(() => {
  if (!invalidated.value) return null
  if (action.value !== 'create') return 'Nothing has changed yet'
  if (!info.name) return 'Name the collection first'
  if (!info.type) return 'Choose a collection type first'
  return 'Choose a workspace scope first'
})

const invalidFormula = computed(
  () => add.formula.length > 0 && !isValidChemicalFormula(add.formula)
)
const invalidAddInchikey = computed(() => !isValidInchikey(add.inchikey))
const invalidAddInchi = computed(() => !isValidInchi(add.inchi))

// Workspace scope options for the scope selector: only the workspaces the
// person may edit, ordinary and instrument (system) ones alike. The create
// route asks for the editor level in a workspace scope, so a workspace where
// the person is a guest would only come back 403 on Save.
const workspaceScopeOptions = computed(() => {
  const options = app.data.workspace.list
    .filter((w) => canEditWorkspace(w, app.auth.user))
    .map((w) => ({
      label: w.workspace_name,
      value: w.workspace_id,
      icon: workspaceIcon(w)
    }))
  // Only admins+ can create/edit global collections
  if (app.auth.user.role_id >= ROLES.admin) {
    options.unshift({ label: 'Global (all workspaces)', value: GLOBAL_SENTINEL, icon: 'ph-globe' })
  }
  return options
})

// The scope as the select shows it. A collection being managed may be scoped
// to a workspace the list does not offer (one the person cannot edit): it is
// shown under that workspace's own name, not the placeholder.
const shownScope = computed(() => {
  const value = info.workspace_id
  // Non-admins have no Global option in the list but can still view global
  // collections (e.g. managing their batches)
  if (value === GLOBAL_SENTINEL) return { label: 'Global (all workspaces)', icon: 'ph-globe' }
  const workspace = value && app.data.workspace.list.find((w) => w.workspace_id === value)
  if (workspace) return { label: workspace.workspace_name, icon: workspaceIcon(workspace) }
  return { label: 'Select workspace scope', icon: 'ph-briefcase' }
})

// Whether the scope selector should be disabled (only editable on create, not update_batches)
const scopeDisabled = computed(() => action.value === 'update_batches')

// Check for existing compound in db for manual input
const existingInputCompound = computed(() =>
  findExistingCompound(app.data.target.compound.list, {
    target_compound_formula: add.formula,
    target_compound_name: add.name,
    cas_number: add.cas,
    inchikey: add.inchikey
  })
)

// The compound whose CAS number the entered one has, with another InChIKey.
const inputCasConflict = computed(() =>
  findCasConflict(casCheckedAgainst(), {
    target_compound_formula: add.formula,
    cas_number: add.cas,
    inchikey: add.inchikey
  })
)

// Check if compound would be duplicate in current selection
const alreadyInSelection = computed(() => {
  if (!add.formula.trim()) return false

  const searchCompound = {
    target_compound_formula: add.formula,
    target_compound_name: add.name,
    cas_number: add.cas,
    inchikey: add.inchikey
  }

  return (
    inSelection(searchCompound, existingInputCompound.value) ||
    compounds.created.some((comp) => isSameCompound(comp, searchCompound))
  )
})

// Button configuration for manual input
const addCompoundButtonConfig = computed(() => {
  if (!add.formula.trim()) {
    return {
      label: 'Add compound',
      tooltip: 'Enter formula to add compound'
    }
  }
  if (invalidFormula.value) {
    return {
      label: 'Add compound',
      tooltip: 'Invalid chemical formula'
    }
  }
  if (invalidAddInchikey.value) {
    return {
      label: 'Add compound',
      tooltip: 'An InChIKey reads like WQZGKKKJIJFFOK-GASJEMHNSA-N'
    }
  }
  if (invalidAddInchi.value) {
    return {
      label: 'Add compound',
      tooltip: 'An InChI starts with InChI='
    }
  }
  if (inputCasConflict.value) {
    return {
      label: 'Add compound',
      tooltip: casConflictMessage(
        {
          target_compound_name: add.name,
          target_compound_formula: add.formula,
          cas_number: add.cas
        },
        inputCasConflict.value
      )
    }
  }
  if (alreadyInSelection.value) {
    return {
      label: 'Add compound',
      tooltip: 'Compound already in selection'
    }
  }
  if (existingInputCompound.value) {
    return {
      label: 'Add compound',
      severity: 'info',
      tooltip: 'Add existing compound'
    }
  }
  return {
    label: 'Create compound',
    severity: 'primary',
    tooltip: 'Create new compound'
  }
})

const addCompoundButtonDisabled = computed(
  () =>
    !add.formula.trim() ||
    invalidFormula.value ||
    invalidAddInchikey.value ||
    invalidAddInchi.value ||
    !!inputCasConflict.value ||
    alreadyInSelection.value
)

// Empties the Create new form, its Structure group collapsed again.
function resetAddInput() {
  add.formula = ''
  add.name = ''
  add.cas = ''
  add.inchikey = ''
  add.inchi = ''
  add.smiles = ''
  addStructureCollapsed.value = true
}

/**
 * Computed property that filters global batch selection to current dataset.
 * This allows batches.selected to track selections across all datasets,
 * while the DataTable only shows/modifies batches from the current dataset.
 */
const datasetBatchSelection = computed({
  get() {
    if (!selected.dataset) return []
    // Filter global selection to only show batches from current dataset
    return batches.selected.filter((batch) => batch.dataset_id === selected.dataset.dataset_id)
  },
  set(newSelection) {
    if (!selected.dataset) return

    // Remove batches from current dataset, keep batches from other datasets
    const otherDatasetBatches = batches.selected.filter(
      (batch) => batch.dataset_id !== selected.dataset.dataset_id
    )

    // Combine with new selection from current dataset
    batches.selected = [...otherDatasetBatches, ...newSelection]
  }
})

/**
 * Load batches for a specific dataset and collection type.
 * Only loads batches for the given dataset - doesn't modify selection state.
 */
async function loadBatches(dataset, collectionType) {
  if (!dataset || !collectionType) {
    batches.loaded = []
    return
  }
  const allowed = getAllowedBatchTypes(collectionType)

  const latest = await api.http.get(`/sample/batches`, {
    params: {
      dataset_id: dataset.dataset_id,
      sample_batch_type: allowed
    },
    use: 'read',
    type: 'load_batches'
  })
  batches.loaded = latest
}

/**
 * Initialize dialog state based on action mode.
 * Sets initializing flag to prevent watchers from interfering.
 */
async function init(mode) {
  if (!mode) {
    return
  }
  initializing.value = true

  // Reset to defaults
  selected.tab = 'compounds'
  selected.collection = 'all-compounds'
  selected.source = 'collection'
  selected.search = ''
  compounds.loaded = []
  compounds.selected = []
  compounds.initial = []
  compounds.created = []
  structureNotApplied.value = new Set()
  structureMatched.value = new Set()
  resetAddInput()
  batches.loaded = []
  batches.selected = []
  anchors.marked = new Set()
  anchors.initial = new Set()

  // Load collection data for update actions
  if (mode.startsWith('update')) {
    info.id = original.value?.target_collection_id
    info.name = original.value?.target_collection_name
    info.desc = original.value?.target_collection_description
    info.type = original.value?.target_collection_type
    info.workspace_id = original.value?.workspace_id ?? GLOBAL_SENTINEL
    compounds.selected = original.value?.target_compounds ?? []
    anchors.initial = new Set(original.value?.optional_anchor_compound_ids ?? [])
    anchors.marked = new Set(anchors.initial)
  }

  switch (mode) {
    case 'create': {
      info.id = ''
      info.name = ''
      info.desc = ''
      info.type = null
      // Start from the focused workspace only when the list offers it: the
      // dialog never holds a scope it does not show, and with none Save
      // waits for one to be picked.
      info.workspace_id = workspaceScopeOptions.value.some(
        (o) => o.value === app.data.workspace.focusedId
      )
        ? app.data.workspace.focusedId
        : null
      selected.dataset = app.data.dataset.focused
      break
    }
    case 'update_batches': {
      selected.tab = 'batches'

      // Snapshot all batches where collection is already assigned to (spans datasets).
      // Clone to avoid mutating the original detailed collection record.
      batches.selected = clone(original.value?.sample_batches ?? [])

      // Pick dataset to display in the listbox, prioritizing user's current context:
      //   1. focused dataset, if compatible with collection type (not ACQUISITION,
      //      and its dataset_type is allowed for the collection)
      //   2. dataset owning the focused batch, as fallback when (1) fails - covers
      //      the case where user is in an ACQUISITION dataset editing an ANALYSIS-
      //      only collection
      //   3. null - leaves listbox unselected, user picks manually
      const focusedDataset = app.data.dataset.focused
      const focusedDatasetCompatible =
        focusedDataset?.dataset_type !== 'ACQUISITION' &&
        getAllowedDatasetTypes(info.type).includes(focusedDataset?.dataset_type)

      if (focusedDatasetCompatible) {
        selected.dataset = focusedDataset
      } else {
        const focusedBatchDatasetId = app.data.batch.focused?.dataset_id
        selected.dataset = focusedBatchDatasetId
          ? (app.data.dataset.list.find((d) => d.dataset_id === focusedBatchDatasetId) ?? null)
          : null
      }

      if (selected.dataset) {
        await loadBatches(selected.dataset, info.type)
      }
      break
    }
    case 'delete': {
      info.id = original.value?.target_collection_id
      info.name = original.value?.target_collection_name
      deleteOrphans.value = true
    }
  }
  // Take snapshots for change tracking
  compounds.initial = clone(compounds.selected)
  batches.initial = clone(batches.selected)

  initializing.value = false
}

/**
 * Adds a new compound to the list.
 * This function first checks if the 'Formula' input is not empty and the
 * structure has the shape the API takes, then it adds the compound, and
 * finally, it resets the input fields.
 */
const addCompound = () => {
  if (!add.formula.trim()) {
    return // Prevent adding if formula is empty
  }
  // Enter adds too, past the disabled button: a malformed InChIKey or InChI
  // would fail the whole save.
  if (invalidAddInchikey.value || invalidAddInchi.value || inputCasConflict.value) {
    return
  }
  loadSpreadsheet({
    rows: [
      {
        target_compound_formula: add.formula,
        target_compound_name: add.name,
        cas_number: add.cas,
        inchikey: add.inchikey,
        inchi: add.inchi,
        smiles: add.smiles
      }
    ]
  })
  resetAddInput()
}
const onEnter = (event) => {
  if (visible.value && event.code == 'Enter') {
    addCompound()
  }
}
onMounted(() => window.addEventListener('keydown', onEnter))
onBeforeUnmount(() => window.removeEventListener('keydown', onEnter))

// Initialize dialog when action changes
watch(action, async (value) => {
  visible.value = !!value
  if (value) {
    await init(value)
  }
})

// Close dialog when visibility changes to false
watch(visible, (value) => {
  if (!value) {
    app.ui.help.set(null)
    action.value = null
    // Reset all state for fresh data on next open
    selected.dataset = null
    selected.tab = 'compounds'
    selected.collection = 'all-compounds'
    selected.source = 'collection'
    selected.search = ''
    info.type = null
    compounds.loaded = []
    compounds.selected = []
    compounds.initial = []
    compounds.created = []
    batches.loaded = []
    batches.selected = []
    batches.initial = []
    resetAddInput()
  } else {
    app.ui.help.set(layer)
  }
})

/**
 * Handle collection type changes.
 * Only active during create/update_batches modes.
 * Resets dataset if it becomes incompatible with new type.
 * Auto-add focused batch only on first type pick in create mode if it's compatible with collection type.
 * Removes batch selections that are incompatible with new collection type.
 */
watch(
  () => info.type,
  (newType, oldType) => {
    // Skip during initialization to avoid clearing initial batch selections
    if (initializing.value) return
    if (newType === oldType) return
    if (!['create', 'update_batches'].includes(action.value)) return

    // Reset dataset if incompatible with new collection type
    if (
      selected.dataset &&
      !getAllowedDatasetTypes(newType).includes(selected.dataset.dataset_type)
    ) {
      selected.dataset = null
    }

    // Drop only batches whose type is no longer allowed
    const allowed = allowedBatchTypes.value
    batches.selected = batches.selected.filter((b) => allowed.includes(b.sample_batch_type))

    // Auto-add focused batch only on first type pick (null -> type) in create mode
    if (action.value === 'create' && !oldType && newType) {
      const batch = app.data.batch.focused
      if (batch && allowedBatchTypes.value.includes(batch.sample_batch_type)) {
        batches.selected = [clone(batch)]
        // sync selected.dataset so it's visible in the batches tab listbox
        if (selected.dataset?.dataset_id !== batch.dataset_id) {
          selected.dataset =
            app.data.dataset.list.find((d) => d.dataset_id === batch.dataset_id) ?? null
        }
      }
    }
  }
)

/**
 * Load batches when dataset or collection type changes.
 * Updates checkbox state to reflect current dataset selection.
 */
watch([() => selected.dataset, () => info.type], async ([newDataset, newType]) => {
  // Skip during initialization - init handles the first load
  if (initializing.value) return

  // Skip if no dataset or type (invalid state)
  if (!newDataset || !newType) {
    batches.loaded = []
    return
  }

  // Load batches for the new dataset
  await loadBatches(newDataset, newType)
})

// Auto-clear search when switching to manual input mode
watchEffect(() => {
  if (selected.source == 'input') {
    selected.search = ''
  }
})

/**
 * Load compounds whenever the source collection changes or the dialog opens.
 * Watching `visible` ensures compounds.loaded is repopulated after init()
 * clears it on each open, even when selected.collection resets to the same
 * value ('all-compounds') and wouldn't otherwise trigger a re-fetch.
 */
watch(
  [() => selected.collection, visible],
  async () => {
    if (!visible.value) return
    const id = selected.collection
    resetSource()
    if (id === 'all-compounds') {
      compounds.loaded = app.data.target.compound.list
      return
    }
    const read = await app.data.target.collection.read(id)
    // A later pick answered first: this read is stale.
    if (selected.collection !== id) return
    compounds.loaded = read?.target_compounds ?? []
    Object.assign(source, {
      id,
      name: read?.target_collection_name ?? '',
      anchors: new Set(read?.optional_anchor_compound_ids ?? [])
    })
  },
  { immediate: true }
)
</script>

<template>
  <ConfirmDialog group="target-collection-create">
    <template #message="slotProps">
      <div style="display: flex; flex-direction: column; gap: 0.5rem">
        <p style="margin: 0">{{ slotProps.message.message.intro }}</p>
        <ul style="margin: 0; padding-left: 1.25rem">
          <li v-for="(item, i) in slotProps.message.message.items" :key="i">
            {{ item }}
          </li>
        </ul>
      </div>
    </template>
  </ConfirmDialog>
  <BaseFormDialog
    v-model:visible="visible"
    :header="title"
    :verb="executeLabel"
    size="lg"
    :disabled="invalidated"
    :disabledReason="invalidReason"
    :danger="action == 'delete'"
    :contentStyle="{ overflow: 'auto' }"
    @submit="execute"
  >
    <!-- create or update -->
    <template v-if="['create', 'update', 'update_batches'].includes(action)">
      <div class="row">
        <FloatLabel>
          <InputText
            v-model="info.name"
            id="target-collection-name"
            :disabled="action == 'update_batches'"
            required
          />
          <label for="target-collection-name">Name</label>
        </FloatLabel>
        <FloatLabel style="flex-grow: 1">
          <InputText
            v-model="info.desc"
            id="target-collection-desc"
            :disabled="action == 'update_batches'"
            style="width: 100%"
          />
          <label for="target-collection-desc">Description</label>
        </FloatLabel>
        <SelectButton
          v-model="info.type"
          :options="collectionTypes"
          :allowEmpty="false"
          :disabled="action == 'update_batches'"
          :pt="
            app.ui.help.bottom(
              `
                <h1>Collection type</h1>
                <p>
                  <b>TARGETS</b> are compounds of interest to match in samples.
                  <b>SCREENING</b> lists compounds that should not be present: a
                  match at the possible threshold or above is an alarm, marked on
                  its chip with a red siren.
                  <b>DIAGNOSTICS</b> are used to monitor instrument performance.
                  <b>CALIBRANTS</b> are used for mass calibration.
                </p>
                <p>The type determines which batches the collection can be assigned to.</p>
              `,
              { layer, doc: app.ui.help.docUrl('concepts/#targeted-analysis') }
            )
          "
        />
        <Select
          v-model="info.workspace_id"
          :options="workspaceScopeOptions"
          optionLabel="label"
          optionValue="value"
          placeholder="Select workspace scope"
          :disabled="scopeDisabled"
          v-tooltip.top="{
            value:
              'Choose which workspace this collection belongs to, or make it global for all workspaces',
            showDelay: 500
          }"
          style="min-width: 14rem"
        >
          <template #value>
            <div class="row" style="align-items: center; gap: 0.5rem">
              <span :class="['pi', 'ph', shownScope.icon]" style="font-size: 1rem; opacity: 0.7" />
              <span data-testid="collection-scope-value">{{ shownScope.label }}</span>
            </div>
          </template>
          <template #option="{ option }">
            <div class="row" style="align-items: center; gap: 0.5rem">
              <span :class="['pi', 'ph', option.icon]" style="font-size: 1rem; opacity: 0.7" />
              <span>{{ option.label }}</span>
            </div>
          </template>
        </Select>
      </div>
      <Tabs v-model:value="selected.tab" lazy>
        <TabList>
          <Tab value="compounds" :disabled="action == 'update_batches'">Compounds</Tab>
          <Tab
            value="batches"
            :disabled="action == 'update' || (action === 'create' && !info.type)"
          >
            <span
              v-tooltip.top="
                action === 'create' && !info.type ? 'Please select a collection type first' : null
              "
              style="pointer-events: auto; display: inline-block"
              tabindex="0"
            >
              Batches
            </span>
          </Tab>
        </TabList>
        <TabPanels>
          <!-- compounds -->
          <TabPanel value="compounds">
            <div class="selector">
              <div
                class="row"
                style="align-items: stretch; height: 450px; gap: 0.5rem; min-width: 1072px"
              >
                <Panel
                  :pt="
                    app.ui.help.right(
                      `
                        <h1>Paste compounds</h1>
                        <p>Copy cells from a spreadsheet and paste them anywhere in this panel:</p>
                        <ul>
                          <li><b>1 column:</b> formula</li>
                          <li><b>2 columns:</b> name, formula</li>
                          <li><b>3 columns:</b> name, formula, CAS number</li>
                          <li>
                            <b>4 to 6 columns:</b> name, formula, CAS number, then InChIKey,
                            InChI and SMILES
                          </li>
                        </ul>
                        <p>
                          Only the formula is required. Rows matching an existing compound by
                          formula or CAS number reuse it instead of creating a duplicate, and
                          each row shows whether it will be created, added, kept or removed
                          when you save.
                        </p>
                        <p>
                          A row whose InChIKey differs from that of a compound with the same
                          formula is an isomer: it is created, and its row says so. A row with
                          the stored compound's InChIKey reuses it.
                        </p>
                        <p>
                          A row with the CAS number of a compound whose InChIKey differs is
                          refused: one CAS number names one substance, so one of the two is
                          wrong.
                        </p>
                        <p>
                          A reused compound keeps its own structure: a pasted InChIKey, InChI
                          or SMILES is not applied to it, and its row says so. Change it in
                          <b>Edit compound</b>.
                        </p>
                      `,
                      { layer, doc: app.ui.help.docUrl('guides/target-collections/#add-compounds') }
                    )
                  "
                >
                  <div
                    class="row"
                    style="margin-bottom: 1rem; align-items: flex-start; min-width: 500px"
                  >
                    <h4 style="margin: 0" v-if="action == 'update'">Collection changes</h4>
                    <h4 style="margin: 0" v-else-if="action == 'create'">Collection</h4>
                    <span
                      :style="`
                        opacity: 0.5;
                        font-style: italic;
                        max-width: 250px;
                        font-size: smaller;
                        text-align: right;
                      `"
                    >
                      Add compounds by pasting spreadsheet cells here (a formula column alone, or
                      name + formula + optional CAS, InChIKey, InChI and SMILES) or by using the
                      panel to the right.
                    </span>
                  </div>
                  <p v-if="isCalibration" class="optional-anchor-hint">
                    <b>Optional anchor</b>: {{ anchorHint }}
                  </p>
                  <BaseClipboardContext
                    hideInitMessage
                    @validated="({ data }) => loadSpreadsheet({ rows: data })"
                    :parse="parseCompoundPaste"
                    :validate="validatePaste"
                    :persistMessage="changes.length == 0"
                  >
                    <DataTable
                      :dataKey="
                        (item) =>
                          item.target_compound_id ||
                          `create_${item.target_compound_formula}_${item.target_compound_name || ''}_${item.cas_number || ''}_${item.inchikey || ''}`
                      "
                      v-if="changes.length"
                      :value="changes"
                      sortMode="multiple"
                      :multiSortMeta="[
                        { field: 'status', order: 1 },
                        { field: 'target_compound_formula', order: 1 }
                      ]"
                      scrollable
                      scrollHeight="360px"
                      :virtualScrollerOptions="{
                        itemSize: app.ui.density.rowHeight(49.69, 'default')
                      }"
                      style="height: 360px; min-width: 500px"
                    >
                      <Column
                        header="Status"
                        field="status"
                        key="status"
                        columnKey="status"
                        sortable
                      >
                        <template #body="slotProps">
                          <div style="display: flex; align-items: center; height: 100%">
                            <Message
                              v-if="slotProps.data.status == '1 create'"
                              severity="success"
                              icon="pi pi-check"
                              :closable="false"
                              :pt="statusBadgePt"
                            >
                              Create
                              <i
                                v-if="slotProps.data.isomerOf"
                                class="pi pi-clone structure-isomer"
                                role="img"
                                aria-label="Created as an isomer"
                                v-tooltip.top="isomerTip(slotProps.data.isomerOf)"
                                style="margin-left: 0.4rem; font-size: 13px"
                              />
                            </Message>
                            <Message
                              v-else-if="slotProps.data.status == '2 add'"
                              severity="info"
                              icon="pi pi-plus"
                              :closable="false"
                              :pt="statusBadgePt"
                            >
                              Add
                              <i
                                v-if="slotProps.data.structureNotApplied"
                                class="pi pi-info-circle structure-not-applied"
                                role="img"
                                aria-label="Structure not applied"
                                v-tooltip.top="structureNotAppliedTip"
                                style="margin-left: 0.4rem; font-size: 13px"
                              />
                              <i
                                v-if="slotProps.data.structureMatched"
                                class="pi pi-link structure-matched"
                                role="img"
                                aria-label="Same structure as the stored compound"
                                v-tooltip.top="structureMatchedTip"
                                style="margin-left: 0.4rem; font-size: 13px"
                              />
                            </Message>
                            <Message
                              v-else-if="slotProps.data.status == '3 keep'"
                              severity="secondary"
                              icon="pi pi-thumbtack"
                              :closable="false"
                              :pt="statusBadgePt"
                            >
                              Keep
                              <i
                                v-if="slotProps.data.structureNotApplied"
                                class="pi pi-info-circle structure-not-applied"
                                role="img"
                                aria-label="Structure not applied"
                                v-tooltip.top="structureNotAppliedTip"
                                style="margin-left: 0.4rem; font-size: 13px"
                              />
                              <i
                                v-if="slotProps.data.structureMatched"
                                class="pi pi-link structure-matched"
                                role="img"
                                aria-label="Same structure as the stored compound"
                                v-tooltip.top="structureMatchedTip"
                                style="margin-left: 0.4rem; font-size: 13px"
                              />
                            </Message>
                            <Message
                              v-else-if="slotProps.data.status == '4 remove'"
                              severity="warn"
                              icon="pi pi-exclamation-triangle"
                              :closable="false"
                              :pt="removeBadgePt"
                            >
                              Remove
                            </Message>
                          </div>
                        </template>
                      </Column>
                      <Column
                        v-for="{ field, label } of columns.filter(
                          ({ field }) => field !== 'status'
                        )"
                        :key="field"
                        :field="field"
                        :header="label"
                        sortable
                      >
                        <template #body="{ data }">
                          <div
                            v-tooltip="data[field]"
                            style="
                              max-width: 100px;
                              white-space: nowrap;
                              overflow: hidden;
                              text-overflow: ellipsis;
                            "
                          >
                            {{ data[field] }}
                          </div>
                        </template>
                      </Column>
                      <Column
                        v-if="isCalibration"
                        header="Optional anchor"
                        key="optional_anchor"
                        columnKey="optional_anchor"
                      >
                        <template #body="{ data }">
                          <span
                            class="optional-anchor"
                            v-tooltip.top="data.status == '1 create' ? createdAnchorTip : null"
                          >
                            <Checkbox
                              binary
                              :modelValue="anchors.marked.has(data.target_compound_id)"
                              @update:modelValue="(marked) => setAnchor(data, marked)"
                              :disabled="data.status == '1 create' || data.status == '4 remove'"
                              :ariaLabel="`Optional anchor: ${data.target_compound_name || data.target_compound_formula}`"
                            />
                          </span>
                        </template>
                      </Column>
                      <Column headerStyle="width: 3rem">
                        <template #body="slotProps">
                          <Button
                            v-if="slotProps.data.status == '4 remove'"
                            @click="restore(slotProps.data)"
                            icon="pi pi-plus"
                            severity="secondary"
                            text
                          />
                          <Button
                            v-else
                            @click="remove(slotProps.data)"
                            icon="pi pi-times"
                            severity="secondary"
                            text
                          />
                        </template>
                      </Column>
                    </DataTable>
                    <div
                      v-else
                      style="
                        width: 100%;
                        min-width: 500px;
                        min-height: 360px;
                        display: flex;
                        align-items: center;
                        justify-content: center;
                      "
                    >
                      <i style="margin-bottom: 5rem">No compounds added yet</i>
                    </div>
                  </BaseClipboardContext>
                </Panel>
                <Panel
                  style="flex: 1; min-width: 500px"
                  :pt="
                    app.ui.help.left(
                      `
                        <h1>Add compounds</h1>
                        <p>
                          <b>Import existing</b> selects compounds from another collection or
                          from all known compounds.
                        </p>
                        <p>
                          <b>Create new</b> adds a single compound manually. The formula is
                          required. The name and, under <b>Structure</b>, the CAS number,
                          InChIKey, InChI and SMILES are optional.
                        </p>
                      `,
                      { layer, doc: app.ui.help.docUrl('guides/target-collections/#add-compounds') }
                    )
                  "
                >
                  <div class="row" style="align-items: flex-start">
                    <h4 style="margin-bottom: 0.5rem">Add compounds</h4>
                    <SelectButton
                      v-model="selected.source"
                      :allowEmpty="false"
                      :options="[
                        {
                          label: 'Import existing',
                          value: 'collection'
                        },
                        { label: 'Create new', value: 'input' }
                      ]"
                      optionLabel="label"
                      optionValue="value"
                    />
                  </div>
                  <div
                    class="row"
                    style="align-items: flex-end"
                    v-if="selected.source == 'collection'"
                  >
                    <FloatLabel>
                      <label>Collection</label>
                      <Select
                        v-model:modelValue="selected.collection"
                        :options="[
                          {
                            target_collection_id: 'all-compounds',
                            target_collection_name: 'All compounds'
                          },
                          ...app.data.target.collection.list.filter((coll) =>
                            action !== 'create'
                              ? coll.target_collection_id !== original.target_collection_id
                              : true
                          )
                        ]"
                        optionLabel="target_collection_name"
                        optionValue="target_collection_id"
                        dataKey="target_collection_id"
                        id="target-collection-source"
                        style="min-width: 200px"
                        filter
                        resetFilterOnHide
                      >
                        <template #option="{ option }">
                          <div style="display: flex; align-items: center; gap: 0.4rem">
                            <span
                              v-if="option.target_collection_id !== 'all-compounds'"
                              :class="
                                !option.workspace_id ? 'pi ph ph-globe' : 'pi ph ph-briefcase'
                              "
                              style="font-size: 0.85rem; opacity: 0.6"
                            />
                            <span>{{ option.target_collection_name }}</span>
                          </div>
                        </template>
                      </Select>
                    </FloatLabel>
                    <FloatLabel style="flex-grow: 1">
                      <IconField class="full">
                        <InputIcon>
                          <i class="pi pi-search" />
                        </InputIcon>
                        <InputText
                          v-model="selected.search"
                          placeholder="Search compounds"
                          style="width: 100%"
                        />
                      </IconField>
                    </FloatLabel>
                  </div>
                  <p
                    v-if="selected.source == 'collection' && arrivedMarked"
                    class="anchors-arrived"
                  >
                    {{ arrivedMarked }} arrived marked as
                    {{ arrivedMarked === 1 ? 'an optional anchor' : 'optional anchors' }}, as
                    <i>{{ source.name }}</i> marks {{ arrivedMarked === 1 ? 'it' : 'them' }}. Untick
                    in the <b>Optional anchor</b> column what you do not want.
                  </p>
                  <!--
                    The branches in this panel share one fragment and Vue keys
                    the ones it compiles itself by number (0 for the row above,
                    2 for the manual-input div below). Keep this remount key
                    non-numeric so it cannot collide with them - a bare
                    `key.targets` starts at 0 and makes every source toggle warn
                    about duplicate keys.
                  -->
                  <DataTable
                    v-if="selected.source == 'collection'"
                    :key="`targets-${key.targets}`"
                    dataKey="target_compound_id"
                    :selection="compounds.selected"
                    @update:selection="take"
                    :value="
                      compounds.loaded.filter((comp) => {
                        const query = selected.search.toLowerCase()
                        const nameMatch = comp.target_compound_name?.toLowerCase().includes(query)
                        const formulaMatch = comp.target_compound_formula
                          ?.toLowerCase()
                          .includes(query)
                        const casMatch = comp.cas_number?.toLowerCase().includes(query)
                        const inchikeyMatch = comp.inchikey?.toLowerCase().includes(query)
                        return nameMatch || formulaMatch || casMatch || inchikeyMatch
                      })
                    "
                    sortField="mz"
                    scrollable
                    scrollHeight="310px"
                    :virtualScrollerOptions="{
                      itemSize: app.ui.density.rowHeight(37.4, 'default')
                    }"
                    style="height: 310px; min-width: 500px"
                  >
                    <Column selectionMode="multiple" header="" headerStyle="width: 3rem">
                      <template #header>
                        <Checkbox
                          :binary="true"
                          v-model="allCompoundsSelected"
                          :disabled="compounds.loaded.length == 0"
                          inputClass="custom"
                        />
                      </template>
                    </Column>
                    <Column
                      v-for="{ field, label } of columns.filter(({ field }) => field !== 'status')"
                      :key="field"
                      :field="field"
                      :header="label"
                      sortable
                    >
                      <template #body="{ data }">
                        <div
                          v-tooltip="data[field]"
                          style="
                            max-width: 100px;
                            white-space: nowrap;
                            overflow: hidden;
                            text-overflow: ellipsis;
                          "
                        >
                          {{ data[field] }}
                        </div>
                      </template>
                    </Column>
                  </DataTable>
                  <!--
                    Scrolls from the top when the Structure group is open: a
                    grid that centres its content would clip the formula input
                    above where it can be scrolled to.
                  -->
                  <div
                    v-if="selected.source == 'input'"
                    style="
                      min-width: 500px;
                      max-height: 390px;
                      overflow-y: auto;
                      display: flex;
                      justify-content: center;
                    "
                  >
                    <div
                      class="col"
                      style="flex-direction: column; width: 26rem; margin-top: 1.75rem"
                    >
                      <div class="compound-fields">
                        <FloatLabel>
                          <InputText v-model="add.formula" id="add-compound-formula" />
                          <label for="add-compound-formula">Formula</label>
                        </FloatLabel>
                        <FloatLabel>
                          <InputText v-model="add.name" id="add-compound-name" />
                          <label for="add-compound-name">Name</label>
                        </FloatLabel>
                      </div>
                      <Panel
                        header="Structure"
                        toggleable
                        v-model:collapsed="addStructureCollapsed"
                        style="width: 100%"
                      >
                        <p style="margin: 0; font-size: 0.875rem">
                          What this target stands for. A match on its formula does not confirm the
                          structure.
                        </p>
                        <div class="compound-fields" style="margin-top: 1.75rem">
                          <FloatLabel>
                            <InputText v-model="add.cas" id="create-compound-cas" />
                            <label for="create-compound-cas">CAS</label>
                          </FloatLabel>
                          <FloatLabel>
                            <InputText
                              v-model="add.inchikey"
                              id="create-compound-inchikey"
                              :invalid="invalidAddInchikey"
                            />
                            <label for="create-compound-inchikey">InChIKey</label>
                          </FloatLabel>
                          <FloatLabel>
                            <InputText
                              v-model="add.inchi"
                              id="create-compound-inchi"
                              :invalid="invalidAddInchi"
                            />
                            <label for="create-compound-inchi">InChI</label>
                          </FloatLabel>
                          <FloatLabel>
                            <InputText v-model="add.smiles" id="create-compound-smiles" />
                            <label for="create-compound-smiles">SMILES</label>
                          </FloatLabel>
                        </div>
                      </Panel>
                      <Button
                        :label="addCompoundButtonConfig?.label ?? 'Add compound'"
                        icon="pi pi-plus"
                        @click="addCompound"
                        :disabled="addCompoundButtonDisabled"
                        :severity="addCompoundButtonConfig?.severity ?? 'primary'"
                        v-tooltip="addCompoundButtonConfig?.tooltip ?? 'Add compound'"
                        style="width: 210px; margin: 0.5rem auto 0 auto"
                      />
                    </div>
                  </div>
                </Panel>
              </div>
            </div>
          </TabPanel>
          <!-- batches -->
          <TabPanel value="batches">
            <div
              class="row"
              style="height: 450px; align-items: stretch; gap: 0.5rem; min-width: 1072px"
            >
              <Panel style="flex: 1; min-width: 500px">
                <div class="row" style="margin-bottom: 1rem; align-items: flex-start">
                  <h4 style="margin: 0">Datasets</h4>
                  <span
                    :style="{
                      opacity: 0.5,
                      fontStyle: 'italic',
                      maxWidth: '250px',
                      fontSize: 'smaller',
                      textAlign: 'right'
                    }"
                  >
                    Pick a dataset to browse and assign its batches.
                  </span>
                </div>
                <Listbox
                  v-model="selected.dataset"
                  dataKey="dataset_id"
                  optionLabel="label"
                  :options="filteredDatasets"
                  scrollHeight="350px"
                  :virtualScrollerOptions="{ itemSize: 28.41 }"
                  style="width: 100%; min-height: 350px"
                  :pt="{ root: { style: 'border: 0' } }"
                />
              </Panel>
              <!-- batches -->
              <Panel style="flex: 1; min-width: 500px">
                <div
                  class="row"
                  style="margin-bottom: 1rem; align-items: flex-start; min-width: 500px"
                >
                  <h4 style="margin: 0">Batches</h4>
                  <span
                    :style="{
                      opacity: 0.5,
                      fontStyle: 'italic',
                      maxWidth: '250px',
                      fontSize: 'smaller',
                      textAlign: 'right'
                    }"
                  >
                    Toggle to which batches this collection will be assigned.
                  </span>
                </div>
                <DataTable
                  dataKey="sample_batch_id"
                  v-model:selection="datasetBatchSelection"
                  :value="batches.loaded"
                  scrollable
                  scrollHeight="350px"
                  :virtualScrollerOptions="{ itemSize: app.ui.density.rowHeight(36.34, 'default') }"
                  style="width: 100%; min-width: 500px"
                  sortField="sample_batch_utc_created"
                  :sortOrder="-1"
                >
                  <Column selectionMode="multiple" header="" headerStyle="width: 3rem">
                    <template #header>
                      <Checkbox
                        :binary="true"
                        v-model="allBatchesSelected"
                        :disabled="batches.loaded.length == 0"
                        inputClass="custom"
                      />
                    </template>
                  </Column>
                  <Column header="Batch" field="sample_batch_name">
                    <template #body="{ data }">
                      <div
                        v-tooltip="data.sample_batch_name"
                        style="
                          max-width: 350px;
                          white-space: nowrap;
                          overflow: hidden;
                          text-overflow: ellipsis;
                        "
                      >
                        {{ data.sample_batch_name }}
                      </div>
                    </template>
                  </Column>
                </DataTable>
              </Panel>
            </div>
          </TabPanel>
        </TabPanels>
      </Tabs>
    </template>
    <!-- delete -->
    <template v-else-if="action == 'delete'">
      <Message
        severity="warn"
        icon="pi pi-exclamation-triangle"
        :closable="false"
        style="margin-bottom: 1rem"
      >
        <b>This will permanently delete the collection itself.</b> <br />
        To remove a collection from a batch without deleting it, right-click the batch and select
        "Edit batch targets" instead.
      </Message>
      <p style="max-width: 50ch">
        Would you like to keep or remove compounds from {{ info.name }}
        that are not part of any other collection?
      </p>
      <div class="col" style="align-items: flex-start; margin: 2rem; gap: 1rem">
        <div class="row">
          <RadioButton
            v-model="deleteOrphans"
            :value="true"
            name="orphans"
            inputId="keep-orphans"
          />
          <label for="keep-orphans"> Delete the collection and its unique compounds </label>
        </div>
        <div class="row">
          <RadioButton
            v-model="deleteOrphans"
            :value="false"
            name="orphans"
            inputId="delete-orphans"
          />
          <label for="delete-orphans"> Delete the collection but keep the unique compounds </label>
        </div>
      </div>
    </template>
  </BaseFormDialog>
</template>

<style scoped>
.row {
  align-items: flex-end;
}
.row > * {
  margin-bottom: 0.5rem;
}

.col {
  display: flex;
  gap: 0.5rem;
}

/* Create new's inputs, two to a row so the open Structure group fits. */
.compound-fields {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 1.75rem 0.5rem;
}
.compound-fields :deep(.p-floatlabel) {
  margin: 0;
}
.compound-fields :deep(input) {
  width: 100%;
}

/* The line under the collection picker that says how many taken compounds arrived marked. */
.anchors-arrived {
  margin: 0.25rem 0 0;
  max-width: 500px;
  font-size: smaller;
}
/* The one line under the changes heading that says what the mark does. */
.optional-anchor-hint {
  margin: -0.5rem 0 0.5rem;
  max-width: 500px;
  font-size: smaller;
  opacity: 0.7;
}

:deep(.p-panel-header) {
  padding-top: 0;
}
:deep(.p-datatable-column-header-content :not(.custom) + .p-checkbox-box) {
  display: none;
}
</style>
