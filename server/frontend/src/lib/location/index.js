import { getCurrentScope, nextTick, onScopeDispose, ref, watch } from 'vue'
import { defineStore } from 'pinia'

import { copyText } from '@/lib/clipboard'
import { peakAssignmentEnabled } from '@/lib/features'
import { SCOPE_BATCH, scopeOf } from '@/lib/ledger/scope.js'
import { makeLogger } from '@/lib/logging'
import { useBatchPeakCard } from '@/lib/panes/PaneBrowserMatch/stores/batchPeakCard.js'
import { useApp } from '@/stores'
import { useAuth } from '@/stores/auth'

import { LOCATION_LEVELS, normalizeLocation, levelIds, locationsEqual } from './schema'
import { hasLocationQuery, locationFromQuery, locationToQuery, locationToUrl } from './url'
import { isNewPlace, loadedPart, writeEntry } from './history'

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

// What a shared link that does not resolve says, by the level it broke at.
const SHARED_LINK_MESSAGE = (label) =>
  `Could not open the shared ${label}; you may not have access to it.`

// What a location opened from inside the app (open) says when it does not
// resolve: it was listed a moment ago, so the likely reason is that it went.
export const OPEN_MESSAGE = 'Could not open the sample; it may have been deleted or re-processed'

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

  // A target an earlier apply queued would land on the store's next load,
  // over this one's: two quick Backs would end on the first one's place.
  store.lazyFocus?.(null)
  store.lazySelect?.(null)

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
  // The store's own scope: a watcher made later, in a tick, is stopped with it.
  const scope = getCurrentScope()

  /**
   * Set while an applied location converges: from apply() until the chain
   * resolves it, stops short of it, or leaves it. The address bar does not
   * follow the stores meanwhile, so a restore does not write the half-built
   * chain it is reading toward; once the hold ends, the mirror writes where
   * the chain is.
   */
  const hydrating = ref(false)
  let holdToken = 0
  // Set while an applied location's batch peak card waits for its ledger
  // (restoreBatchPeak): the hold waits for it as for a level still loading,
  // so the entry is written once, with the card.
  const cardRestoring = ref(false)
  // Ends the newest apply's card restore: a newer apply ends the one before,
  // and so does the reader leaving the place before the chain got there.
  let stopCardRestore = () => {}
  // The tab store's hold for the newest apply that set one (see restoreTab).
  let tabToken = 0

  // The address-bar mirror's state (see "The address bar follows the
  // location" below).
  let mirroring = false
  let timer = null
  // The location the current entry shows, and the entry's position, as the
  // mirror last wrote or landed on it. A position that moved since means
  // another writer pushed an entry: it is the new step, and is filled in.
  let mirrored = null
  let entryPosition = null
  // The levels of `mirrored` from this index down were still loading when it
  // was written: what they hold now fills that entry in, and is no step.
  let mirroredLoaded = LOCATION_LEVELS.length
  // The next write fills the current entry rather than pushing one: the first
  // after a sign-in (the entry the tab opened on), and the one after a hold
  // the chain settled.
  let replaceNext = true

  // The index of the shallowest level of the chain still loading, or the
  // chain's length when none is. The levels from it down still hold the
  // place being left.
  const loadingFrom = () => {
    const { data } = useApp()
    const index = LOCATION_LEVELS.findIndex((level) => resolveStore(data, level.path)?.pending)
    return index === -1 ? LOCATION_LEVELS.length : index
  }

  // The batch peak card's store, without the peak-assignment feature none:
  // there is no card. Made at its first use, after this store's popstate
  // handler is added, so that handler still runs before the ledger's way
  // back (batchLedgerReturn.js), which the card's store makes.
  const batchPeakCard = () => (peakAssignmentEnabled ? useBatchPeakCard() : null)

  // What the hold watches: each level's ids, and whether it is loading, and
  // whether the card still waits.
  const chainState = () => {
    const { data } = useApp()
    return JSON.stringify([
      ...LOCATION_LEVELS.map((level) => [
        currentLevelIds(data, level),
        Boolean(resolveStore(data, level.path)?.pending)
      ]),
      cardRestoring.value
    ])
  }

  // Drop the targets a restore queued for levels still loading: the reader
  // went elsewhere, and they would pull the view back when the lists land.
  const dropQueuedTargets = () => {
    const { data } = useApp()
    for (const level of LOCATION_LEVELS) {
      const store = resolveStore(data, level.path)
      store?.lazyFocus?.(null)
      store?.lazySelect?.(null)
    }
  }

  // End the tab store's hold for the place a restore was going to.
  const endTabHold = () => {
    tabToken += 1
    useApp().ui.tab.endHydrate?.()
  }

  /**
   * Hold the mirror while the stores converge on `loc`. The hold ends:
   * - when every level resolves: the chain got there, and the entry is filled
   *   with where it is;
   * - when nothing has been loading for two polls in a row: the chain got as
   *   far as it will (a record gone, or out of reach), and the entry is
   *   filled with where it stopped;
   * - when a level that had reached its target leaves it, an empty target
   *   included: the reader went elsewhere before the chain got there. The
   *   entry keeps the address it was applied for, the new place is the step
   *   after it, and what the restore still had queued is dropped;
   * - at the verify budget, as a backstop, as the second case.
   *
   * Whether a level reached its target is read at each change of the chain,
   * not at the polls, so a reader who moves on at once is seen leaving. Only
   * the levels above the shallowest one loading are read: one still loading
   * holds the place being left.
   */
  const holdUntilSettled = (loc) => {
    hydrating.value = true
    const token = ++holdToken
    const deadline = Date.now() + VERIFY_TIMEOUT_MS
    const reached = new Set()
    let idlePolls = 0
    let done = false
    let stopWatching = () => {}
    const end = ({ inPlace }) => {
      done = true
      stopWatching()
      hydrating.value = false
      if (!inPlace) {
        dropQueuedTargets()
        stopCardRestore()
        endTabHold()
      }
      replaceNext = inPlace
      flush()
    }
    // A newer apply took the hold over (a second Back while this converged),
    // or a sign-out ended it.
    const over = () => done || token !== holdToken
    const check = () => {
      if (over()) {
        stopWatching()
        return
      }
      const { data } = useApp()
      let left = false
      for (const level of LOCATION_LEVELS.slice(0, loadingFrom())) {
        const want = levelIds(loc, level)
        const have = currentLevelIds(data, level)
        const there =
          want.length === 0 ? have.length === 0 : want.every((id) => have.includes(String(id)))
        if (there) reached.add(level.field)
        else if (reached.has(level.field)) left = true
      }
      if (left) end({ inPlace: false })
      else if (!firstUnresolved(data, loc) && !cardRestoring.value) end({ inPlace: true })
    }
    const poll = () => {
      if (over()) return
      check()
      if (over()) return
      const waiting = loadingFrom() < LOCATION_LEVELS.length || cardRestoring.value
      idlePolls = waiting ? 0 : idlePolls + 1
      if (idlePolls >= 2 || Date.now() >= deadline) {
        end({ inPlace: true })
        return
      }
      setTimeout(poll, VERIFY_POLL_MS)
    }
    // First read once the stores' own watchers have started the loads the
    // apply sets off, then at each change.
    nextTick(() => {
      check()
      if (over()) return
      stopWatching = scope?.run(() => watch(chainState, check)) ?? (() => {})
    })
    setTimeout(poll, VERIFY_POLL_MS)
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
    raw.window = ui.scope.active
    // The card only while it is on screen: on This sample the detail column
    // shows the sample's card, the batch peak's stays open but hidden
    // (MAS-713), and an address naming it would bring Whole batch back. The
    // store is made here in either scope (the first read makes it, after the
    // popstate handler).
    const openCard = batchPeakCard()?.openId ?? null
    raw.batchPeak = scopeOf(ui.tab.active) === SCOPE_BATCH ? openCard : null
    raw.tab = ui.tab.active
    raw.destination = ui.destination.active
    // The finder's filter only while the finder is open: a link to a batch
    // says nothing of what was looked for before.
    if (raw.destination === 'find-samples') raw.filter = data.finder.filter
    return normalizeLocation(raw)
  }

  /**
   * The batch peak's card is not a data store either: restore it once the
   * batch's Batch peaks ledger has loaded, and only when the ledger lists it.
   * An address that names no card closes the one open, and so does one that
   * names another, while the ledger it is looked up in loads. A card the
   * ledger does not list is dropped: it stays closed, and the mirror writes
   * the entry without it. The hold waits for it (`cardRestoring`), and ends
   * it when the reader leaves the place first (holdUntilSettled). A ledger
   * that fails to load drops the card at once; one that never lands ends the
   * restore at CONVERGE_TIMEOUT_MS. On This sample the card is hidden, not
   * closed: the address leaves it out (`read`), and an address of This sample
   * that names no card leaves it be.
   */
  const restoreBatchPeak = (loc) => {
    stopCardRestore()
    stopCardRestore = () => {}
    const card = batchPeakCard()
    if (!card) return
    const id = loc.batchPeak
    // A card hidden on This sample is not in the address, and an address of
    // This sample that names none leaves it be: it shows again when the
    // reader switches back to Whole batch.
    const { data } = useApp()
    const hidden = !id && scopeOf(loc.tab) !== SCOPE_BATCH
    if (card.openId !== id && !hidden) card.restore(null)
    if (!id || !loc.batch) return

    // Null while the ledger does not hold the batch's rows yet, else whether
    // it lists the card. A load that failed lists nothing: the card is
    // dropped at once rather than held until the deadline. The error is
    // the latest load's, for the focused batch: the next attempt clears it.
    const listed = () => {
      const ledger = data.batchPeak
      if (data.batch.focusedId !== loc.batch || !ledger) return null
      if (ledger.pending) return null
      if (ledger.rowsBatch === loc.batch) return ledger.list.some((bp) => bp.batch_peak_id === id)
      return ledger.error ? false : null
    }
    let timeout = null
    let stop = () => {}
    const check = () => {
      const result = listed()
      if (result == null) return
      if (result) logger.debug('restoring batch peak card', { data: { id } })
      card.restore(result ? id : null)
      end()
    }
    let ended = false
    const end = () => {
      if (ended) return
      ended = true
      cardRestoring.value = false
      stop()
      clearTimeout(timeout)
    }
    cardRestoring.value = true
    timeout = setTimeout(end, CONVERGE_TIMEOUT_MS)
    stopCardRestore = end
    // First read once the stores' own watchers have started the loads the
    // apply sets off: before that, a ledger that emptied as its batch closed
    // still names that batch, and reads as loaded. Then at each change, so at
    // once when the ledger is there already (an in-session Back), else as it
    // lands.
    nextTick(() => {
      if (ended) return
      stop = scope?.run(() => watch(listed, check)) ?? (() => {})
      check()
    })
  }

  /**
   * Drive the stores to converge on a target location: the sidebar's
   * destination and the window, the chain, then the visualization and the
   * batch peak's card, then the active tab. The destination is set at once:
   * it needs nothing loaded, and a link to Raw files opens on it while the
   * chain behind it converges. So is the finder's filter, where the location
   * is the finder's; any other leaves it as it was. So is the window, held
   * with the batch the location names, so it is the scope as soon as that
   * batch is open.
   */
  const apply = (input) => {
    const loc = normalizeLocation(input)
    const { data, ui } = useApp()
    logger.debug('applying location', { data: { loc } })
    holdUntilSettled(loc)
    ui.destination.go(loc.destination)
    if (loc.destination === 'find-samples') data.finder.setFilter(loc.filter)
    ui.scope.apply(loc.window, loc.batch)

    for (const level of LOCATION_LEVELS) {
      const store = resolveStore(data, level.path)
      if (store) applyLevel(store, level, loc)
    }

    restoreVisualization(data, loc)
    restoreBatchPeak(loc)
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
   *
   * The hold belongs to this apply's place. A newer apply takes it over: it
   * holds its own tab, or ends the hold when it has none to restore. The
   * reader leaving the place before the chain got there ends it too
   * (holdUntilSettled), or it would keep the automatic switches off for the
   * place they went to.
   */
  const restoreTab = (loc) => {
    const { ui } = useApp()
    const token = ++tabToken
    if (!loc.tab || loc.tab === 'match') {
      // A tab picked just before would keep the visualization from opening
      // Match: this place is the newer choice.
      ui.tab.forgetPick?.()
      ui.tab.endHydrate?.()
      return
    }

    ui.tab.hydrate(loc.tab)

    const deadline = Date.now() + TAB_SETTLE_TIMEOUT_MS
    const settle = () => {
      if (token !== tabToken) return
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
   * Confirm an applied location actually resolved, and warn only if it
   * genuinely could not - typically because the viewer lacks access to a
   * workspace/dataset or the record was deleted. The chain converges
   * asynchronously, so we poll until it settles (no warning) instead of
   * snapshotting once. A level is reported as soon as it is provably
   * inaccessible (its records have loaded yet still lack the target), or,
   * failing that, after the overall timeout.
   *
   * The warning is a shared link's unless the caller words it: `message` is
   * the text, or a function of the shallowest unresolved level's label (the
   * chain-break point), and `type` the notification type it is filed under.
   */
  const verifyApplied = (
    requested,
    { message = SHARED_LINK_MESSAGE, type = 'shared_link' } = {}
  ) => {
    const deadline = Date.now() + VERIFY_TIMEOUT_MS

    const warn = (level) => {
      const label = LEVEL_LABELS[level.field] ?? level.field
      logger.warn('applied location unresolved', { data: { level: level.field, type } })
      useApp().ui.notification.push({
        type,
        status: 'warning',
        message: typeof message === 'function' ? message(label) : message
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

  /**
   * Go to a location from inside the app - a raw file's samples, say - as a
   * shared link goes there, and say so in the app's own words if it cannot
   * be reached: the sample was deleted or re-processed since it was listed.
   *
   * @param {object} input The location.
   */
  const open = (input) => {
    const loc = normalizeLocation(input)
    apply(loc)
    verifyApplied(loc, { message: OPEN_MESSAGE, type: 'open_samples' })
  }

  // --- The address bar follows the location ---------------------------------
  //
  // Each change of the location is written to the URL once the chain has held
  // still for MIRROR_DEBOUNCE_MS: a new history entry when the place changes
  // (isNewPlace: another of the sidebar's destinations, another workspace,
  // dataset, batch or match collection, samples opened or closed, or another
  // peak in place of the focused one in the same samples), the current entry rewritten otherwise: the first peak
  // focused or the peak cleared, the ion selection, the tab or another sample
  // in place, with the peak the focus follow carries into it. A write does not
  // wait for the chain to load, or Back pressed meanwhile would skip the
  // place: it carries the levels loaded so far, and the rest fill the same
  // entry in as they land. The browser's Back and Forward apply the entry's
  // location as a shared link is applied. The writes go through
  // the History API, keeping vue-router's fields, as the ledger's way back
  // does (batchLedgerReturn.js): that store pushes entries of its own beside
  // the router, which leaves the router's copy of the entry's position stale,
  // and router.replace would write that stale position back.

  const remember = (loc, loaded = LOCATION_LEVELS.length) => {
    mirrored = loc
    mirroredLoaded = loaded
    entryPosition = window.history.state?.position
  }

  // Write as soon as the chain has loaded: a level that settles is written
  // into the entry it was loading for before a click can follow it.
  const scheduleNow = () => {
    clearTimeout(timer)
    timer = setTimeout(flush, 0)
  }

  const schedule = () => {
    clearTimeout(timer)
    timer = setTimeout(flush, MIRROR_DEBOUNCE_MS)
  }

  function flush() {
    clearTimeout(timer)
    timer = null
    if (!mirroring || hydrating.value || !auth.user) return
    const loaded = loadingFrom()
    const next = loadedPart(read(), loaded)
    const query = locationToQuery(next).toString()
    const inPlace = replaceNext
    replaceNext = false
    const sameEntry = window.history.state?.position === entryPosition
    if (query === window.location.search.replace(/^\?/, '')) {
      // Already there, and loaded that far. An entry another store pushed
      // since stays as it was remembered: it is still the next step's to fill.
      if (sameEntry) remember(next, loaded)
      return
    }
    // A step is read from the levels loaded at both writes: the ones below
    // were the place being left, and fill this entry in as they land.
    const push =
      !inPlace &&
      sameEntry &&
      isNewPlace(mirrored, next, { depth: Math.min(mirroredLoaded, loaded) })
    const { pathname, hash } = window.location
    writeEntry(`${pathname}${query ? `?${query}` : ''}${hash}`, { push })
    remember(next, loaded)
  }

  // Back or Forward onto an entry: go where its address says, as a shared
  // link goes, unless the stores are there already and no restore is under
  // way (one would still take them to the entry left: two quick Backs). A
  // write still waiting was for the entry left behind, and is dropped.
  //
  // A sample card's *Open the batch peak* opens the card, then takes this
  // Back to the batch ledger's entry (batchPeakCard.js, `openFromSample`).
  // That entry names the card open when the reader left the ledger, or none:
  // the card asked for stays open in its place, and the entry is rewritten
  // to name it.
  const onPopState = () => {
    const carried = batchPeakCard()?.takeCarried() ?? null
    if (!mirroring) return
    clearTimeout(timer)
    timer = null
    let loc = locationFromQuery(window.location.search)
    remember(loc)
    if (!hasLocationQuery(window.location.search)) return
    // The card carried is applied whatever the stores show: the apply's hold
    // then rewrites the entry to name it.
    if (carried) loc = { ...loc, batchPeak: carried }
    else if (!hydrating.value && locationsEqual(loc, read())) return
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
    stopCardRestore()
    if (hasLocationQuery(window.location.search)) {
      const { pathname, hash } = window.location
      writeEntry(`${pathname}${hash}`)
    }
  }

  // Added before the first read below, which makes the card's store, and
  // with it the ledger's way back and its own popstate handler.
  window.addEventListener('popstate', onPopState)
  watch(() => locationToQuery(read()).toString(), schedule)
  watch(
    () => loadingFrom() < LOCATION_LEVELS.length,
    (loading) => {
      if (!loading && mirroring) scheduleNow()
    }
  )
  watch(
    () => Boolean(auth.user),
    (signedIn) => {
      if (!signedIn) stopMirror()
    }
  )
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
    open,
    shareUrl,
    currentUrl,
    copyShareLink,
    importFromUrl
  }
})
