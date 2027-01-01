/**
 * What a notification is headed, with which severity, as a toast and in the
 * log, and which notifications earn a toast at all.
 *
 * A notification's `type` names the operation it reports, in the snake case
 * the API knows it by: `shared_link`, `match_compositions_by_mz`,
 * `calibration_mz_fit`. The common events get a heading written for the
 * reader; anything else is headed by that name beautified, with the status
 * word after it, so a new operation is never headed by nothing. The toast, the
 * notification log and the progress bar all read from here, so they name an
 * event alike.
 */

import { beautifySnakeCase, messageSeverity } from '@/lib/utils'

/** Headings by notification type, for the events a user meets every day. */
export const TOAST_TITLES = {
  shared_link: 'Share link',
  open_samples: 'Open samples',
  match_compositions_by_mz: 'Composition search',
  match_compositions_result: 'Composition search',
  calibration_mz_fit: 'Calibration fit',
  calibration_mz_apply: 'Calibration',
  calibration_mz_calibrate_sample: 'Calibration',
  calibration_mz_calibrate_samples: 'Calibration',
  mz_calibration: 'Calibration',
  recalibrate_batch: 'Recalibration',
  rematch_batch: 'Match refresh',
  rematch_batches: 'Match refresh',
  rematch_sample: 'Match refresh',
  rematch_dataset: 'Match refresh',
  match_compute_batch: 'Match refresh',
  match_compute_sample: 'Match refresh',
  match_aggregate_batch: 'Match refresh',
  // The finder, and the batches made from its filter.
  find_samples: 'Find samples',
  copy_found_samples: 'Samples copied',
  create_batch_from_filter: 'Batch from filter',
  append_from_recipe: 'Batch from filter',
  refresh_batch: 'Batch from filter',
  update_batch_recipe: 'Batch from filter',
  preview_batch_refresh: 'Batch from filter',
  sample_file_upload: 'Upload',
  download_sample_files: 'Download',
  export_dataset_package: 'Deposit package',
  file_processing: 'Processing',
  auto_process_sample_file: 'Processing',
  compute_sample_file_peaks: 'Processing',
  process_sample_item: 'Processing',
  reprocess_sample_files: 'Processing',
  import_sample_items: 'Processing',
  // A pass of the batch stages, and the one message the Assign batch control
  // sends when it ends (stores/batchAssign.js).
  assign_batch: 'Batch assignment',
  batch_assignment: 'Batch assignment'
}

// What follows a mapped heading. A success or an info needs no word for it:
// the heading names the event, and the detail says what came of it.
const STATUS_WORDS = { success: '', info: '', warning: 'warning', error: 'failed' }

// How long a toast stays, by status. An error long enough to read twice;
// anything else is good news or a progress note.
const LIFE_MS = { error: 10000, warning: 7000 }
const DEFAULT_LIFE_MS = 3000

/**
 * The name of the operation a notification type reports, for a reader.
 *
 * @param {string} type The notification type.
 * @returns {string}
 */
export function notificationTitle(type) {
  return TOAST_TITLES[type] ?? beautifySnakeCase(type ?? 'notification')
}

/**
 * The heading of a notification, with its outcome where that is the news.
 *
 * @param {string} type The notification type.
 * @param {string} status The notification status: success, info, warning or error.
 * @returns {string}
 */
export function toastTitle(type, status) {
  const title = TOAST_TITLES[type]
  if (!title) return `${notificationTitle(type)} ${status}`
  const word = STATUS_WORDS[status] ?? status
  return word ? `${title} ${word}` : title
}

// Severity by notification type, where the status alone says too much. A hook
// returns the severity for the notification it is handed, or nothing to keep
// the status's own.
const SEVERITY_HOOKS = {
  // A composition search that found nothing completes as a success with no
  // results: nothing went wrong, but nothing is there to be pleased about.
  match_compositions_by_mz: ({ status, data }) =>
    status === 'success' && data?.results === 0 ? 'info' : undefined
}

/**
 * The severity a notification is shown with, as a toast and in the log.
 *
 * @param {object} notification The notification, as the store hands it on.
 * @returns {string} A PrimeVue severity: success, info, warn or error.
 */
export function notificationSeverity(notification) {
  const { type, status } = notification ?? {}
  return SEVERITY_HOOKS[type]?.(notification) ?? messageSeverity(status)
}

/**
 * Whether a notification earns a toast at all.
 *
 * A pane that launched the process and renders its result where the user is
 * looking claims it (`claim` in the notification store), which stamps the
 * notification `claimed`: a toast on top of the result says the same thing
 * twice. The notification is still logged. A failure is toasted whoever
 * claimed it, so it is never missed.
 *
 * A composition search that found nothing is left out even unclaimed. The
 * search pane claims its search once the launch is acknowledged, and an empty
 * search can finish before that: the pane says "No results found" all the
 * same, and an info toast on top of it would be the same news twice.
 *
 * A pass of the batch stages that the Assign batch control claimed is left
 * out whatever its outcome, a failure included: the control reports every
 * end of it itself, a stop as a warning naming the stage, so the server's
 * own outcome would be the same news twice.
 *
 * Anything else is shown.
 *
 * @param {object} notification The notification, as the store hands it on.
 * @returns {boolean}
 */
export function toastWanted({ type, status, data, claimed } = {}) {
  if (type === 'assign_batch' && claimed) return false
  if (status === 'error') return true
  if (type === 'match_compositions_by_mz' && status === 'success' && data?.results === 0) {
    return false
  }
  return !claimed
}

/**
 * The toast a notification gets: what the toaster is handed, or null for one
 * that shows no toast - a pending progress report, which the progress bar
 * carries, or a notification `toastWanted` leaves out.
 *
 * @param {object} notification The notification, as the store hands it on.
 * @returns {{severity: string, summary: string, detail: string, life: number}|null}
 */
export function toastFor(notification) {
  const { type, status, message } = notification ?? {}
  if (!status || status === 'pending' || !toastWanted(notification)) return null
  return {
    severity: notificationSeverity(notification),
    summary: toastTitle(type, status),
    detail: message,
    life: LIFE_MS[status] ?? DEFAULT_LIFE_MS
  }
}
