/**
 * URL <-> Location codec. A location is carried as query parameters so a link
 * is human-inspectable and works with the app's single history route. Only the
 * semantic chain, the window inside the batch, the tab, and the sidebar's
 * destination with the finder's filter travel in the URL; personal
 * presentation (splits, theme) is deliberately left out.
 */
import { filterParam, parseFilterParam } from '@/lib/finder/filter'

import { normalizeLocation, isEmptyLocation, LOCATION_VERSION } from './schema'

// Short query keys keep shared links compact.
const QUERY_KEYS = {
  v: 'v',
  workspace: 'w',
  dataset: 'd',
  batch: 'b',
  samples: 's',
  peak: 'p',
  collection: 'c',
  ions: 'i',
  visualizedIon: 'vi',
  isotope: 'iso',
  // The window inside the batch: its two instants, `t0/t1`, as ISO 8601
  // writes an interval.
  window: 'win',
  batchPeak: 'bp',
  tab: 'tab',
  destination: 'to',
  // The finder's filter, as the JSON the server reads it from.
  filter: 'f'
}

const splitIds = (value) => (value ? value.split(',').filter(Boolean) : [])

const windowParam = (span) => (span ? `${span.t0}/${span.t1}` : null)
const parseWindow = (value) => {
  const [t0, t1, ...rest] = (value ?? '').split('/')
  return t0 && t1 && rest.length === 0 ? { t0, t1 } : null
}

/** True when a query carries any location parameter. */
export const hasLocationQuery = (params) => {
  const p = params instanceof URLSearchParams ? params : new URLSearchParams(params ?? '')
  return Object.values(QUERY_KEYS).some((key) => key !== QUERY_KEYS.v && p.has(key))
}

/** Serialize a Location into a URLSearchParams (empty when the location is). */
export const locationToQuery = (loc) => {
  const n = normalizeLocation(loc)
  const params = new URLSearchParams()
  if (isEmptyLocation(n)) return params

  const setId = (field, value) => value && params.set(QUERY_KEYS[field], value)
  const setIds = (field, ids) => ids.length && params.set(QUERY_KEYS[field], ids.join(','))

  setId('workspace', n.workspace)
  setId('dataset', n.dataset)
  setId('batch', n.batch)
  setIds('samples', n.samples)
  setId('peak', n.peak)
  setId('collection', n.collection)
  setIds('ions', n.ions)
  setId('visualizedIon', n.visualizedIon)
  setId('isotope', n.isotope)
  setId('window', windowParam(n.window))
  setId('batchPeak', n.batchPeak)
  if (n.tab) params.set(QUERY_KEYS.tab, n.tab)
  if (n.destination) params.set(QUERY_KEYS.destination, n.destination)
  setId('filter', n.filter && filterParam(n.filter))
  params.set(QUERY_KEYS.v, String(LOCATION_VERSION))
  return params
}

/** Parse a query (string or URLSearchParams) back into a normalized Location. */
export const locationFromQuery = (params) => {
  const p = params instanceof URLSearchParams ? params : new URLSearchParams(params ?? '')
  return normalizeLocation({
    v: Number(p.get(QUERY_KEYS.v)) || undefined,
    workspace: p.get(QUERY_KEYS.workspace),
    dataset: p.get(QUERY_KEYS.dataset),
    batch: p.get(QUERY_KEYS.batch),
    samples: splitIds(p.get(QUERY_KEYS.samples)),
    peak: p.get(QUERY_KEYS.peak),
    collection: p.get(QUERY_KEYS.collection),
    ions: splitIds(p.get(QUERY_KEYS.ions)),
    visualizedIon: p.get(QUERY_KEYS.visualizedIon),
    isotope: p.get(QUERY_KEYS.isotope),
    window: parseWindow(p.get(QUERY_KEYS.window)),
    batchPeak: p.get(QUERY_KEYS.batchPeak),
    tab: p.get(QUERY_KEYS.tab),
    destination: p.get(QUERY_KEYS.destination),
    filter: parseFilterParam(p.get(QUERY_KEYS.filter))
  })
}

/** Build a full shareable URL for a location against a base origin+path. */
export const locationToUrl = (loc, { origin, pathname } = {}) => {
  const base = `${origin ?? ''}${pathname ?? '/'}`
  const query = locationToQuery(loc).toString()
  return query ? `${base}?${query}` : base
}
