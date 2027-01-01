import { nextTick, ref } from 'vue'

import { rowIdentity } from '@/lib/referenceListings'

/**
 * Add to collection from a ledger row: one popover for the whole table
 * (PopoverTargetCompoundAdd with its trigger off), filled from the row that
 * opened it - the row's neutral formula and, where a list names it, the first
 * identity's name and InChIKey (`rowIdentity`).
 *
 * Bind `popover` as the popover's ref and `offer` to its `formula`, `name`
 * and `inchikey` props; a row's button calls `open`.
 *
 * @returns {{popover: import('vue').Ref, offer: import('vue').Ref, open: Function}}
 */
export function useCollectionAdd() {
  const popover = ref(null)
  const offer = ref({ formula: null, name: null, inchikey: null })

  /**
   * @param {Event} event - the button's click
   * @param {string} formula - the row's neutral formula
   * @param {object|null} listing - the row's `reference_listing`
   */
  async function open(event, formula, listing) {
    // Read now: the event's currentTarget is gone once the handler returns.
    const anchor = event?.currentTarget ?? null
    const identity = rowIdentity(listing)
    offer.value = {
      formula: formula ?? null,
      name: identity?.name ?? null,
      inchikey: identity?.inchikey ?? null
    }
    // The popover fills itself from its props as they are when it opens.
    await nextTick()
    popover.value?.show(event, anchor)
  }

  return { popover, offer, open }
}
