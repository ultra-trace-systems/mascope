/**
 * Canonical description of "where the app is": the chain of focused/selected
 * record ids, the window inside the open batch, the active tab, and the
 * sidebar's destination with the finder's filter. This is the single source of
 * truth for the navigation shape, shared by every reader and writer
 * (localStorage snapshot, URL codec, store applier). It is deliberately free
 * of Vue/Pinia so it can be unit tested and reused anywhere.
 */

import { isEmptyFilter, normalizeFilter } from '@/lib/finder/filter'
import { normalizeWindow } from '@/lib/scope/window'

// 2: the window inside the open batch (MAS-1025). A version 1 location has
// none, and reads as the whole batch.
// 3: the finder's filter (MAS-338). An earlier location has none.
export const LOCATION_VERSION = 3

/**
 * The ordered navigation chain. Each level maps a location field to the store
 * that owns it (dotted path resolved against `app.data`), the record key used
 * to identify a selection, and whether the level is multi-select.
 */
export const LOCATION_LEVELS = [
  { field: 'workspace', path: 'workspace', key: 'workspace_id', multi: false },
  { field: 'dataset', path: 'dataset', key: 'dataset_id', multi: false },
  { field: 'batch', path: 'batch', key: 'sample_batch_id', multi: false },
  { field: 'samples', path: 'sample', key: 'sample_item_id', multi: true },
  { field: 'peak', path: 'peak', key: 'peak_id', multi: false },
  { field: 'collection', path: 'match.collection', key: 'target_collection_id', multi: false },
  { field: 'ions', path: 'match.ion', key: 'target_ion_id', multi: true }
]

export const VALID_TABS = ['batch', 'sample', 'match']

/**
 * The sidebar's destinations that take the main area in place of the open
 * batch (stores/ui/destination.js). No destination is the batch itself.
 */
export const VALID_DESTINATIONS = ['raw-files', 'find-samples', 'recent']

// Raw files was a chart tab before it was a destination: a link or a history
// entry written then says `tab=raw files`, and opens on Raw files still.
const LEGACY_TAB_DESTINATIONS = { 'raw files': 'raw-files' }

export const emptyLocation = () => ({
  v: LOCATION_VERSION,
  workspace: null,
  dataset: null,
  batch: null,
  samples: [],
  peak: null,
  collection: null,
  ions: [],
  // The ion whose match visualization is open, if any. Distinct from `ions`
  // (the multi-select table selection): selecting ions does not open the
  // visualization, so only this drives the visualization restore.
  visualizedIon: null,
  isotope: null,
  // The window inside the open batch, `{t0, t1}` (lib/scope/window.js), or
  // null for the whole batch. It belongs to the batch of the same location.
  window: null,
  // The batch peak whose inspector card is open over the batch, if any
  // (PaneBrowserMatch/stores/batchPeakCard.js). It belongs to the batch, not
  // to a data store of the chain, so it is restored once the batch's Batch
  // peaks ledger lists it. No field is no card open.
  batchPeak: null,
  tab: null,
  destination: null,
  // The finder's filter (lib/finder/filter.js), or null for none. It belongs
  // to the *Find samples* destination of the same location.
  filter: null
})

const asId = (value) => (typeof value === 'string' && value ? value : null)
const asIds = (value) =>
  Array.isArray(value) ? value.filter((v) => typeof v === 'string' && v) : []

/**
 * Coerce an arbitrary parsed object (from storage or a URL) into a valid
 * Location, dropping unknown keys and normalizing types. Always stamps the
 * current version; callers decide how to treat a version mismatch on the raw
 * input before normalizing.
 */
export const normalizeLocation = (raw) => {
  if (!raw || typeof raw !== 'object') return emptyLocation()
  const destination = VALID_DESTINATIONS.includes(raw.destination)
    ? raw.destination
    : (LEGACY_TAB_DESTINATIONS[raw.tab] ?? null)
  return {
    v: LOCATION_VERSION,
    workspace: asId(raw.workspace),
    dataset: asId(raw.dataset),
    batch: asId(raw.batch),
    samples: asIds(raw.samples),
    peak: asId(raw.peak),
    collection: asId(raw.collection),
    ions: asIds(raw.ions),
    visualizedIon: asId(raw.visualizedIon),
    isotope: asId(raw.isotope),
    // A window is a span of the open batch: with no batch there is none.
    window: asId(raw.batch) ? normalizeWindow(raw.window) : null,
    batchPeak: asId(raw.batchPeak),
    tab: VALID_TABS.includes(raw.tab) ? raw.tab : null,
    destination,
    // A filter is the finder's: anywhere else there is none.
    filter:
      destination === 'find-samples' && !isEmptyFilter(raw.filter)
        ? normalizeFilter(raw.filter)
        : null
  }
}

/** True when a location carries no navigational information. */
export const isEmptyLocation = (loc) => {
  const n = normalizeLocation(loc)
  return (
    !n.workspace &&
    !n.dataset &&
    !n.batch &&
    n.samples.length === 0 &&
    !n.peak &&
    !n.collection &&
    n.ions.length === 0 &&
    !n.visualizedIon &&
    !n.isotope &&
    !n.batchPeak &&
    !n.tab &&
    !n.destination
  )
}

/** Value-equality of two locations, ignoring key order and version noise. */
export const locationsEqual = (a, b) =>
  JSON.stringify(normalizeLocation(a)) === JSON.stringify(normalizeLocation(b))

/** Ids for a chain level, always as an array (0/1 for single-select levels). */
export const levelIds = (loc, level) => {
  const value = loc?.[level.field]
  if (level.multi) return asIds(value)
  const id = asId(value)
  return id ? [id] : []
}
