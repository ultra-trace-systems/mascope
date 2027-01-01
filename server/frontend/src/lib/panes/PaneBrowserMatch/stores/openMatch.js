import { computed, ref, shallowRef, watch } from 'vue'
import { defineStore } from 'pinia'

import { batchPeakIonIn, openMatchEntry } from '@/lib/ledger/openMatch.js'
import { SCOPE_BATCH } from '@/lib/ledger/scope.js'
import { untilStoreSettled } from '@/lib/store/settle'
import { useApp } from '@/stores'

/**
 * *Open match* on a target row of the ledger, and the Match view it opens in
 * the detail column (MAS-713, decided in MAS-1772). The entry's rules are in
 * lib/ledger/openMatch.js; this store looks up the collections that hold a
 * row's ion, opens the match, and says whether the Match view is open.
 *
 * A legacy match is read as a collection's, and the ledger's rows name an ion,
 * not a collection: a collection holds compounds, and the ion is one of them
 * through one mechanism. So the collections of the batch that hold the ion
 * are looked up: each collection's ions, as the sample reads them, are read
 * once (the match ion store's `ionIdsIn`, the ion table's read; it takes a
 * collection or ions, never both), and kept with what they answered until the
 * batch's collections read again. A batch has few collections, so the first
 * row costs a read per collection and the next rows none. It is per sample
 * because the read keeps to the sample's mechanisms: an ion of the other
 * polarity is in no collection of that sample.
 *
 * The Match view shows while a match is open (`app.data.match.visualized`
 * holds an ion: this entry's, or a shared link's), and from the click until
 * that match arrives. *Back to the assignment* closes it, and so does the
 * ledger's m/z, which opens a card in the view's place: a match still on its
 * way then does not open it again.
 */
export const useOpenMatch = defineStore('openMatch', () => {
  const app = useApp()

  // `${sampleId}|${ionId}` -> the collections that hold the ion, in the
  // batch's order: null while they are looked up, an Error where that failed.
  // Replaced on every write, so whatever reads an entry follows it.
  const held = shallowRef(new Map())
  const keyOf = (sampleId, ionId) => `${sampleId}|${ionId}`
  const write = (key, value) => {
    const next = new Map(held.value)
    next.set(key, value)
    held.value = next
  }

  // `${sampleId}|${collectionId}` -> the read of the collection's ions in the
  // sample, a promise, shared by every ion asked of it. A read that failed is
  // dropped, so the next ask reads again.
  const ionReads = new Map()
  const ionsIn = (sampleId, collectionId) => {
    const key = `${sampleId}|${collectionId}`
    if (!ionReads.has(key)) {
      const read = app.data.match.ion.ionIdsIn({ sampleId, collectionId })
      read.catch(() => ionReads.get(key) === read && ionReads.delete(key))
      ionReads.set(key, read)
    }
    return ionReads.get(key)
  }

  // The batch's collections read again (another sample, another batch, a
  // collection added or removed): what they were found to hold may be stale.
  watch(
    () => app.data.match?.collection?.list,
    () => {
      held.value = new Map()
      ionReads.clear()
    }
  )

  /**
   * Look up the batch's collections that hold `ionId`, as `sampleId` reads
   * them, unless they are known or being looked up. One that failed is looked
   * up again.
   */
  async function resolve(sampleId, ionId) {
    if (!sampleId || !ionId) return
    const key = keyOf(sampleId, ionId)
    const known = held.value.get(key)
    if (known === null || Array.isArray(known)) return
    write(key, null)
    try {
      // The list reloads on a sample switch, and a lookup against the
      // previous sample's collections would be answered for the wrong ones.
      await untilStoreSettled(() => app.data.match.collection.pending)
      const ids = (app.data.match.collection.list ?? []).map((c) => c.target_collection_id)
      const ions = await Promise.all(ids.map((collectionId) => ionsIn(sampleId, collectionId)))
      write(
        key,
        ids.filter((_, i) => ions[i].has(ionId))
      )
    } catch (error) {
      write(key, error instanceof Error ? error : new Error(String(error)))
    }
  }

  /**
   * The sample a row's match opens on and the ion the row names in it: the
   * sample's own row on This sample; on Whole batch the sample focused in the
   * strip, and its row of the batch peak.
   */
  const targetOf = (row, scope) => {
    const sampleId = app.data.sample?.focusedId ?? null
    const ionId =
      scope === SCOPE_BATCH
        ? batchPeakIonIn(row, app.data.peakAssignment?.peak?.list)
        : (row?.target_ion_id ?? null)
    return { sampleId, ionId }
  }

  const collectionName = (id) =>
    app.data.match?.collection?.list?.find((c) => c.target_collection_id === id)
      ?.target_collection_name ?? null

  /**
   * What *Open match* offers for `row` (lib/ledger/openMatch.js), with its
   * tooltip. Reads what is known; `request` starts the look up.
   *
   * @param {Object} row the ledger's row
   * @param {'sample'|'batch'} scope the ledger's scope
   * @param {boolean} target whether a target compound names the row
   */
  function entryFor(row, scope, target) {
    const { sampleId, ionId } = targetOf(row, scope)
    const entry = openMatchEntry({
      scope,
      target,
      sampleId,
      ionId,
      held: sampleId && ionId ? held.value.get(keyOf(sampleId, ionId)) : undefined,
      focusedCollectionId: app.data.match?.collection?.focusedId ?? null
    })
    if (!entry || entry.disabled) return entry
    const name = collectionName(entry.collectionId)
    return {
      ...entry,
      why: name
        ? `Show this target's match in '${name}': its isotopes, the match parameters and Rate Match`
        : "Show this target's match: its isotopes, the match parameters and Rate Match"
    }
  }

  /** Start looking up what `row`'s entry needs, where a target names it. */
  function request(row, scope, target) {
    if (!target) return
    const { sampleId, ionId } = targetOf(row, scope)
    return resolve(sampleId, ionId)
  }

  /**
   * The look up `row`'s entry waits for and that nobody has started, as a key
   * that changes with it, or null. A view that keeps the entry on screen
   * follows it and calls `request` when it turns up. It turns up after the
   * request that showed the entry, too: on Whole batch once the focused
   * sample's rows arrive, which name the ion, and in either scope once the
   * batch's collections read again, which forgets what they held.
   */
  function lookupDue(row, scope, target) {
    if (!target) return null
    const { sampleId, ionId } = targetOf(row, scope)
    if (!sampleId || !ionId) return null
    const key = keyOf(sampleId, ionId)
    return held.value.has(key) ? null : key
  }

  // From the click until the match arrives: `set` is debounced, and the
  // match loads after it.
  const requested = ref(false)
  // The match the last `open` asked for, and the one a `close` (or the strip
  // moving to another sample) cut short before it arrived. Nothing cancels
  // the debounced `set` or the load after it, and `visualized.clear` has
  // nothing to clear while no ion is there, so that match still arrives and
  // would cover the card again: the one *Back* returned to, or the one the
  // m/z opened. It is dropped when it arrives. The next `open` forgets it,
  // and so does the first match to arrive, so a match another view opens
  // later is not dropped for it.
  let asked = null
  let cutShort = null
  // The match names its sample (the aggregate route's `match.sample_item_id`).
  const isCutShort = (ion) =>
    cutShort !== null &&
    ion.target_ion_id === cutShort.ionId &&
    ion.match?.sample_item_id === cutShort.sampleId
  watch(
    () => app.data.match?.visualized?.ion,
    (ion) => {
      if (!ion) return
      requested.value = false
      const drop = isCutShort(ion)
      cutShort = null
      if (drop) app.data.match.visualized.clear()
    }
  )
  // A match is one sample's: once the strip moves to another sample, or to
  // none, the one still on its way is the previous sample's. Nothing is waited
  // for, and it is dropped when it arrives. (An open match follows the strip
  // by itself: the visualized store sets it again on the sample focused.)
  watch(
    () => app.data.sample?.focusedId,
    () => {
      if (requested.value) cutShort = asked
      requested.value = false
    }
  )

  /**
   * Open the match an entry names: focus its collection, as the collection
   * tables did, so the location carries it and a reload reopens the match
   * (lib/location/index.js, restoreVisualization), then visualize the ion in
   * the sample.
   */
  function open(entry) {
    if (!entry || entry.disabled) return
    requested.value = true
    asked = { sampleId: entry.sampleId, ionId: entry.ionId }
    cutShort = null
    if (app.data.match.collection.focusedId !== entry.collectionId) {
      app.data.match.collection.focus({ target_collection_id: entry.collectionId })
    }
    app.data.match.visualized.set({
      sampleId: entry.sampleId,
      ionId: entry.ionId,
      collectionId: entry.collectionId
    })
  }

  const viewOpen = computed(() => requested.value || Boolean(app.data.match?.visualized?.ion))

  /**
   * *Back to the assignment*, or an m/z the ledger opens: close the match, and
   * the Match view with it. The m/z asks on every click, and with no view open
   * there is nothing to close. A match still on its way is dropped when it
   * arrives.
   */
  function close() {
    if (!viewOpen.value) return
    if (requested.value) cutShort = asked
    requested.value = false
    app.data.match.visualized.clear()
  }

  return { held, resolve, entryFor, request, lookupDue, open, close, requested, viewOpen }
})
