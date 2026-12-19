/**
 * The navigation sidebar's destinations: global lists that take the main
 * area, beside the outline's batches. Each one's name and icon are said once
 * here, for the sidebar and the breadcrumb, which is what names the page.
 * Explore, Dashboards and the finder (MAS-338) are entries of this list when
 * their projects bring them.
 */
export const DESTINATIONS = [
  { key: 'raw-files', label: 'Raw files', icon: 'ph-files' },
  { key: 'recent', label: 'Recent', icon: 'ph-clock-counter-clockwise' }
]

/** A destination by its key, or null for the open batch. */
export const destinationOf = (key) => DESTINATIONS.find((d) => d.key === key) ?? null
