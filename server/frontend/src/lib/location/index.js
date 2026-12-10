import { onScopeDispose, ref, watch } from 'vue'
import { defineStore } from 'pinia'

import { copyText } from '@/lib/clipboard'
import { makeLogger } from '@/lib/logging'
import { useApp } from '@/stores'
import { useAuth } from '@/stores/auth'

import { LOCATION_LEVELS, normalizeLocation, levelIds, locationsEqual } from './schema'
import { hasLocationQuery, locationFromQuery, locationToQuery, locationToUrl } from './url'
import { isNewPlace, writeEntry } from './history'

export * from './schema'
export * from './url'
export * from './history'

const logger = makeLogger({ prefix: 'location', icon: '🧭' })

// How long to wait for a restored chain to converge before giving up on the
// deferred visualization restore.
const CONVERGE_TIMEOUT_MS = 30000

// Poll interval and overall budget for confirming a shared location resolved.
// The chain converges asynchronously (one API round trip per level) and can
// take well over a few seconds on a cold backend, so we poll until it settles
// rather than snapshotting once - otherwise a slow-but-successful restore looks
// like a failure. A genuinely inaccessible level is detected sooner (see below);
// reaching the budget just stops the poll, it does not warn.
const VERIFY_POLL_MS = 700
const VERIFY_TIMEOUT_MS = 20000

// How long to hold the tab store's automatic switches off while the chain
// converges, so a late data-driven tab switch (samples loading forces 'batch')
// cannot move the restored tab. Equal to the tab store's own hydrate cap.
const TAB_SETTLE_TIMEOUT_MS = 20000

// How long the chain has to hold still before the address bar follows it, so
// a run of clicks, or a chain converging level by level, writes once.
const MIRROR_DEBOUNCE_MS = 300

// Friendly singular labels for the warning message, keyed by location field.
const LEVEL_LABELS = {
  workspace: 'workspace',
  dataset: 'dataset',
  batch: 'batch',
  samples: 'sample',
  peak: 'peak',
  collection: 'collection',
  ions: 'ion'
}

// Resolve a dotted store path (e.g. 'match.collection') against app.data.
const resolveStore = (data, path) => path.split('.').reduce((node, part) => node?.[part], data)

// Ids currently focused/selected at a chain level, as strings. Ids from a URL
// are strings while store ids may be numeric (e.g. peak_id), so coerce to keep
// comparisons type-safe.
const currentLevelIds = (data, level) => {
  const store = resolveStore(data, level.path)
  if (!store) return []
  const ids = level.multi ? store.selectedIds : store.focusedId != null ? [store.focusedId] : []
  return ids.map(String)
}

// The shallowest requested level whose target ids are not all resolved yet.
const firstUnresolved = (data, requested) =>
  LOCATION_LEVELS.find((level) => {
    const want = levelIds(requested, level)
    if (want.length === 0) return false
    const have = currentLevelIds(data, level)
    return want.some((id) => !have.includes(String(id)))
  })

/**
 * Drive a single chain level toward its target ids. Levels whose target
 * records are already resident are applied immediately; otherwise the target is
 * queued (lazyFocus / lazySelect) so it applies as the data streams in behind
 * the parent's focus.
 */
const applyLevel = (store, level, loc) => {
  const ids = levelIds(loc, level)
  const { key, multi } = level

  if (ids.length === 0) {
    store.unfocus?.()
    return
  }

  const present = store.list.filter((record) => ids.includes(record[key]))
  const allPresent = present.length === ids.length

  if (multi) {
    if (allPresent) {
      store.unfocus?.()
      store.select?.(...ids.map((id) => ({ [key]: id })))
    } else {
      store.lazySelect?.(ids)
    }
  } else if (allPresent) {
    store.focus?.({ [key]: ids[0] })
  } else {
    store.lazyFocus?.({ [key]: ids[0] })
  }
}

/**
 * The match visualization is imperative state, not a data store, so it is
 * restored last: once the sample, collection and ion it needs have loaded, fire
 * a single set(). It is driven by the explicitly visualized ion, never by the
 * ion table selection - selecting ions does not open the visualization. Only a
 * single-sample context is restorable (the visualization query is per sample).
 */
const restoreVisualization = (data, loc) => {
  if (!loc.collection || !loc.visualizedIon || loc.samples.length !== 1) return

  const sampleId = loc.samples[0]
  const collectionId = loc.collection
  const ionId = loc.visualizedIon
  const isotopeId = loc.isotope

  const ready = () =>
    data.sample.focusedId === sampleId &&
    data.match.collection.focusedId === collectionId &&
    data.match.ion.list.some((ion) => ion.target_ion_id === ionId)

  const restore = () => {
    logger.debug('restoring visualization', { data: { sampleId, collectionId, ionId } })
    data.match.visualized.set({ sampleId, collectionId, ionId, isotopeId })
  }

  // Already resident and focused (in-session apply): restore now.
  if (ready()) {
    restore()
    return
  }

  // Otherwise wait for the chain to converge, then fire once.
  const stop = watch(ready, (isReady) => {
    if (!isReady) return
    restore()
    stop()
  })

  // Give up watching if the context never resolves (e.g. no access to the ion).
  setTimeout(stop, CONVERGE_TIMEOUT_MS)
}

export const useLocation = defineStore('app.location', () => {
  const auth = useAuth()

  /**
   * Set while an applied location converges: from apply() until the chain
   * resolves it, stops short of it, or leaves it. The address bar does not
   * follow the stores meanwhile, so a restore does not write the half-built
   * chain it is reading toward; once the hold ends, the mirror writes where
   * the chain is.
   */
  const hydrating = ref(false)
  let holdToken = 0

  // The address-bar mirror's state (see "The address bar follows the
  // location" below).
  let mirroring = false
  let timer = null
  // The location the current entry shows, and the entry's position, as the
  // mirror last wrote or landed on it. A position that moved since means
  // another writer pushed an entry: it is the new step, and is filled in.
  let mirrored = null
  let entryPosition = null
  // The next write fills the current entry rather than pushing one: the first
  // after a sign-in (the entry the tab opened on), and the one after a hold
  // the chain settled.
  let replaceNext = true

  // A level of the chain is still loading: the location is in motion, and
  // what it settles on is the one to write.
  const chainLoading = () => {
    const { data } = useApp()
    return LOCATION_LEVELS.some((level) => resolveStore(data, level.path)?.pending)
  }

  /**
   * Hold the mirror while the stores converge on `loc`. The hold ends:
   * - when every level resolves: the chain got there, and the entry is filled
   *   with where it is;
   * - when nothing has been loading for two polls in a row: the chain got as
   *   far as it will (a record gone, or out of reach), and the entry is
   *   filled with where it stopped;
   * - when a level that had reached its target leaves it: the reader went
   *   elsewhere before the chain got there. The entry keeps the address it
   *   was applied for, and the new place is the step after it;
   * - at the verify budget, as a backstop, as the second case.
   */
  const holdUntilSettled = (loc) => {
    hydrating.value = true
    const token = ++holdToken
    const deadline = Date.now() + VERIFY_TIMEOUT_MS
    const reached = new Set()
    let idlePolls = 0
    const end = ({ inPlace }) => {
      hydrating.value = false
      replaceNext = inPlace
      flush()
    }
    const settle = () => {
      // A newer apply took the hold over (a second Back while this converged).
      if (token !== holdToken) return
      const { data } = useApp()
      let left = false
      for (const level of LOCATION_LEVELS) {
        const want = levelIds(loc, level)
        if (want.length === 0) continue
        const have = currentLevelIds(data, level)
        if (want.every((id) => have.includes(String(id)))) reached.add(level.field)
        else if (reached.has(level.field)) left = true
      }
      if (left) {
        end({ inPlace: false })
        return
      }
      idlePolls = chainLoading() ? 0 : idlePolls + 1
      if (!firstUnresolved(data, loc) || idlePolls >= 2 || Date.now() >= deadline) {
        end({ inPlace: true })
        return
      }
      setTimeout(settle, VERIFY_POLL_MS)
    }
    setTimeout(settle, VERIFY_POLL_MS)
  }

  /**
   * Derive the current Location from the live stores.
   */
  const read = () => {
    const { data, ui } = useApp()
    const raw = {}
    for (const level of LOCATION_LEVELS) {
      const store = resolveStore(data, level.path)
      if (!store) continue
      raw[level.field] = level.multi ? [...store.selectedIds] : store.focusedId
    }
    raw.visualizedIon = data.match.visualized.ion?.target_ion_id ?? null
    raw.isotope = data.match.visualized.isotopeSelected?.target_isotope_id ?? null
    raw.tab = ui.tab.active
    return normalizeLocation(raw)
  }

  /**
   * Drive the stores to converge on a target location: the chain, then the
   * visualization, then the active tab.
   */
  const apply = (input) => {
    const loc = normalizeLocation(input)
    const { data } = useApp()
    logger.debug('applying location', { data: { loc } })
    holdUntilSettled(loc)

    for (const level of LOCATION_LEVELS) {
      const store = resolveStore(data, level.path)
      if (store) applyLevel(store, level, loc)
    }

    restoreVisualization(data, loc)
    restoreTab(loc)
  }

  /**
   * Restore the active tab. 'match' follows the visualization (the tab store's
   * own guard drives it there once an ion is visualized). Other tabs are set
   * now through hydrate(), which holds the tab store's automatic switches off,
   * and the hold ends once the chain settles - so a late data-driven switch,
   * e.g. samples loading forces 'batch', cannot move the restored tab while the
   * chain converges slower than the data streams in.
   *
   * settle() only ends the hold; it never sets the tab again. While the hold is
   * on, the watchers stand down, so the only thing that can move the tab is the
   * user - a click on a tab, Open match, Enter on an ion row - and that pick
   * wins (#3456). When the hold ends, the tab store applies its rules once:
   * a tab whose condition went away during the hold is left (#3551), any other
   * tab stays, so an untouched tab is the link's tab unless what it shows is
   * gone.
   */
  const restoreTab = (loc) => {
    const { ui } = useApp()
    if (!loc.tab || loc.tab === 'match') return

    ui.tab.hydrate(loc.tab)

    const deadline = Date.now() + TAB_SETTLE_TIMEOUT_MS
    const settle = () => {
      const { data } = useApp()
      if (!firstUnresolved(data, loc) || Date.now() >= deadline) {
        ui.tab.endHydrate()
        return
      }
      setTimeout(settle, VERIFY_POLL_MS)
    }
    setTimeout(settle, VERIFY_POLL_MS)
  }

  /**
   * Confirm a shared location actually resolved, and warn only if it genuinely
   * could not - typically because the viewer lacks access to a workspace/dataset
   * or the record was deleted. The chain converges asynchronously, so we poll
   * until it settles (no warning) instead of snapshotting once. A level is
   * reported as soon as it is provably inaccessible (its records have loaded yet
   * still lack the target), or, failing that, after the overall timeout; only
   * the shallowest unresolved level - the chain-break point - is named.
   */
  const verifyApplied = (requested) => {
    const deadline = Date.now() + VERIFY_TIMEOUT_MS

    const warn = (level) => {
      const label = LEVEL_LABELS[level.field] ?? level.field
      logger.warn('shared location unresolved', { data: { level: level.field } })
      useApp().ui.notification.push({
        type: 'shared_link',
        status: 'warning',
        message: `Could not open the shared ${label}; you may not have access to it.`
      })
    }

    const poll = () => {
      const { data } = useApp()
      const level = firstUnresolved(data, requested)
      if (!level) return // chain settled - nothing to warn about

      // Warn only when a level is provably inaccessible: its records have
      // finished loading yet still lack the target, so waiting longer will not
      // help. A slow-but-successful load keeps polling and never warns; reaching
      // the deadline just stops the poll quietly.
      const store = resolveStore(data, level.path)
      const want = levelIds(requested, level)
      const confirmedAbsent =
        store &&
        !store.pending &&
        store.list.length > 0 &&
        want.every((id) => !store.list.some((r) => String(r[level.key]) === String(id)))

      if (confirmedAbsent) {
        warn(level)
        return
      }
      if (Date.now() >= deadline) {
        logger.debug('shared location still converging at verify deadline', {
          data: { level: level.field }
        })
        return
      }
      setTimeout(poll, VERIFY_POLL_MS)
    }

    setTimeout(poll, VERIFY_POLL_MS)
  }

  /** Full shareable URL for the current location. */
  const shareUrl = () =>
    locationToUrl(read(), {
      origin: window.location.origin,
      pathname: window.location.pathname
    })

  /**
   * The link to the current view: the address bar itself when the mirror has
   * caught up with the stores, else one built from them (the mirror is still
   * waiting out its debounce, or a restore holds it).
   */
  const currentUrl = () =>
    window.location.search.replace(/^\?/, '') === locationToQuery(read()).toString()
      ? window.location.href
      : shareUrl()

  /** Copy a link to the current view to the clipboard, notifying the user. */
  const copyShareLink = async () => {
    const url = currentUrl()
    const { ui } = useApp()
    if (await copyText(url)) {
      ui.notification.push({
        type: 'shared_link',
        status: 'success',
        message: 'Link to this view copied to clipboard'
      })
    } else {
      // The link is shown for copying by hand: the address bar may not carry
      // it yet.
      logger.warn('clipboard write failed', {
        data: {
          secureContext: window.isSecureContext,
          clipboardApi: Boolean(navigator.clipboard?.writeText)
        }
      })
      ui.notification.push({
        type: 'shared_link',
        status: 'warning',
        message: `Could not copy the link to this view. Copy it from here:\n${url}`
      })
    }
    return url
  }

  /**
   * If the current URL carries a shared location, apply it (winning over the
   * personal snapshot) and schedule an access check. The query stays in the
   * address bar: the mirror keeps it, and writes what the chain settles on
   * into the same entry. The applied location is also written to the personal
   * snapshot as the chain focuses, which a tab opened without a query reads.
   */
  const importFromUrl = () => {
    const search = window.location.search
    if (!hasLocationQuery(search)) return false

    const loc = locationFromQuery(search)
    logger.log('opening shared location from URL')
    apply(loc)
    verifyApplied(loc)
    return true
  }

  // --- The address bar follows the location ---------------------------------
  //
  // Each change of the location is written to the URL once the chain has held
  // still for MIRROR_DEBOUNCE_MS: a new history entry when the place changes
  // (isNewPlace: another batch, or samples opened or closed on it), the
  // current entry rewritten otherwise: a peak, the collection and its ions,
  // the tab or another sample in place. The browser's Back and Forward apply
  // the entry's location as a shared link is applied. The writes go through
  // the History API, keeping vue-router's fields, as the ledger's way back
  // does (batchLedgerReturn.js): that store pushes entries of its own beside
  // the router, which leaves the router's copy of the entry's position stale,
  // and router.replace would write that stale position back.

  const remember = (loc) => {
    mirrored = loc
    entryPosition = window.history.state?.position
  }

  const schedule = () => {
    clearTimeout(timer)
    timer = setTimeout(flush, MIRROR_DEBOUNCE_MS)
  }

  function flush() {
    clearTimeout(timer)
    timer = null
    if (!mirroring || hydrating.value || !auth.user) return
    if (chainLoading()) {
      schedule()
      return
    }
    const next = read()
    const query = locationToQuery(next).toString()
    const inPlace = replaceNext
    replaceNext = false
    // Already there. The entry stays as it was remembered: one another store
    // pushed since is still the next step's to fill.
    if (query === window.location.search.replace(/^\?/, '')) return
    const push =
      !inPlace && window.history.state?.position === entryPosition && isNewPlace(mirrored, next)
    const { pathname, hash } = window.location
    writeEntry(`${pathname}${query ? `?${query}` : ''}${hash}`, { push })
    remember(next)
  }

  // Back or Forward onto an entry: go where its address says, as a shared
  // link goes, unless the stores are there already. A write still waiting
  // was for the entry left behind, and is dropped.
  const onPopState = () => {
    if (!mirroring) return
    clearTimeout(timer)
    timer = null
    const loc = locationFromQuery(window.location.search)
    remember(loc)
    if (!hasLocationQuery(window.location.search)) return
    if (locationsEqual(loc, read())) return
    logger.log('applying the location of a history entry')
    apply(loc)
  }

  /**
   * Start the mirror on the entry the tab is on, at each sign-in: its first
   * write fills that entry with where the stores are.
   */
  const startMirror = () => {
    remember(locationFromQuery(window.location.search))
    replaceNext = true
    mirroring = true
    schedule()
  }

  /**
   * Stop the mirror at a sign-out, and take the location out of the address.
   * The sign-in screen keeps the address, and the next sign-in in the tab
   * applies a location it finds there as a shared link: for another account,
   * a link to places it never opened, which it may not reach.
   */
  const stopMirror = () => {
    mirroring = false
    clearTimeout(timer)
    timer = null
    // End a hold still running: there is nothing left to converge for.
    holdToken += 1
    hydrating.value = false
    if (hasLocationQuery(window.location.search)) {
      const { pathname, hash } = window.location
      writeEntry(`${pathname}${hash}`)
    }
  }

  watch(() => locationToQuery(read()).toString(), schedule)
  watch(
    () => Boolean(auth.user),
    (signedIn) => {
      if (!signedIn) stopMirror()
    }
  )
  window.addEventListener('popstate', onPopState)
  onScopeDispose(() => {
    clearTimeout(timer)
    window.removeEventListener('popstate', onPopState)
  })

  // Import a shared location once the user is authenticated and the stores
  // start loading; the lazy targets set by apply() win the ensuing refocus.
  auth.onLogin(() => {
    startMirror()
    importFromUrl()
  })

  return {
    hydrating,
    read,
    apply,
    shareUrl,
    currentUrl,
    copyShareLink,
    importFromUrl
  }
})
