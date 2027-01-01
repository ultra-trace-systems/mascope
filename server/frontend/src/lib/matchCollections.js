/**
 * The target collection a match opens in, of the collections that hold its
 * ion: the focused collection where it is one of them, else the first.
 *
 * One rule for every way into the Match view that starts from a peak rather
 * than from a collection: the peak browser's formula buttons
 * (PaneBrowserPeak.vue), which read the collections off the peak's matches,
 * and *Open match* on a target row of the ledger (MAS-713, decided in
 * MAS-1772), which reads the batch's collections that hold the row's ion
 * (lib/panes/PaneBrowserMatch/stores/openMatch.js). A reader who has a
 * collection open stays in it.
 *
 * @param {string[]|null|undefined} collectionIds the collections that hold
 *   the ion, in the order their source lists them
 * @param {string|null|undefined} focusedId the focused target collection
 * @returns {string|null} the collection, or null where none holds the ion
 */
export function matchCollectionOf(collectionIds, focusedId) {
  const ids = collectionIds ?? []
  return ids.find((id) => id === focusedId) ?? ids[0] ?? null
}
