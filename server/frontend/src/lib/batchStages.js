/**
 * The batch stages in the order every pass runs them, with their labels, as
 * the backend's `batch_stages.STAGES` names them. A pass's summary and the
 * status read carry the labels themselves; this is what a run that carries
 * none (a pass still running, a run from before the passes) is named by.
 */
export const STAGE_LABELS = Object.freeze({
  water_ladders: 'Measure water ladders',
  known_species: 'Decide known species',
  search: 'Search untargeted',
  isotope_lines: 'Isotope lines',
  series: 'Detect series',
  co_variation: 'Read co-variation',
  continuity: 'Ratio stability',
  batch_checks: 'Read batch checks',
  blends: 'Probable blends',
  level: 'Identification level'
})
