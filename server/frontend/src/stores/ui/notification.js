import { reactive, computed, getCurrentScope, onScopeDispose } from 'vue'
import { defineStore } from 'pinia'
import { api } from '@/api'
import { genId } from '@/lib/utils'
import { notificationSeverity } from '@/lib/toastTitles'

// The live notification types of auto-processing's own outcomes: the pipeline
// run and its calibration summary. The inbox store keeps and counts them.
const KEPT_ELSEWHERE = new Set(['auto_process_sample_file', 'mz_calibration'])

// Claims outstanding at once. A claim is released by its process's outcome;
// one whose outcome never arrives (a dropped socket, a server restart) would
// otherwise stay for the life of the tab, so the oldest goes first.
const MAX_CLAIMS = 100

export const useNotification = defineStore('app.ui.notification', () => {
  const retentionLimit = 250
  const state = reactive({
    latest: null, // The most recent notification displayed; watchers are not driven by it
    log: [], // A history of all non-pending notifications, up to the retention limit
    watchers: [], // Registered callbacks that trigger on specific notification types
    progress: [], // Active processes being tracked for ongoing notifications
    recentWarnings: 0, // Track the number of recent warnings
    recentErrors: 0 // Track the number of recent errors
  })

  // Process ids whose outcome a pane renders where the user is looking: see
  // `claim`. Not reactive: read and released as each notification arrives.
  const claims = new Set()

  // Notifications waiting for their fan-out, in arrival order: see `dispatch`.
  const undelivered = []
  let dispatching = false

  // Socket listener for incoming notifications
  api.socket.on('user_notification', handleNotification)

  /**
   * Central handler for incoming notifications. Decides whether to display, log, or track a notification based on its properties.
   * A `silent` notification only ends the progress of the process it belongs to.
   * @param {Object} notification - The notification object received from the server
   */
  function handleNotification(notification) {
    const id = genId()
    const newNotification = {
      id,
      timestamp: new Date(),
      ...notification
    }

    // A claim covers its process's outcome, once: the notification carries it
    // as `claimed` for the toaster to read, and the claim is released here,
    // since nothing follows an outcome. Progress reports leave it standing.
    const processId = notification.process_id
    if (processId && claims.has(processId)) {
      newNotification.claimed = true
      if (notification.status !== 'pending') claims.delete(processId)
    }

    // A `silent` packet carries nothing for the user to read: the server
    // suppressed the user-facing copy of this warning because a parent handler
    // reports it, and sends this one only so the progress entry the process
    // already opened ends now instead of waiting out its fallback timeout.
    // It is never logged, counted on the badge, or displayed.
    if (notification.silent) {
      const tracked = state.progress.find((proc) => proc.process_id === notification.process_id)
      if (tracked) {
        updateProcess(tracked, newNotification)
      }
      return
    }

    // Increments recentWarnings or recentErrors counters based on notification
    // status. Auto-processing's own outcomes are kept for the people answerable
    // for the instrument and counted by the inbox store instead: counted here as
    // well, one file would count twice.
    if (!KEPT_ELSEWHERE.has(notification.type)) {
      if (notification.status === 'warning') {
        state.recentWarnings++
      } else if (notification.status === 'error') {
        state.recentErrors++
      }
    }

    if (notification.process_id) {
      handleProcessNotification(newNotification)
    } else {
      logNotification(newNotification)
      displayNotification(newNotification)
    }
  }

  /**
   * Handles notifications that are part of a process (identified by `process_id`).
   * - Main process notifications (with `process_id` but no `parent_id`) are shown and logged.
   * - Child notifications (with both `process_id` and `parent_id`) are logged but not shown.
   * - Notifications with a status of 'pending' are not logged but tracked for progress.
   * @param {Object} notification - The notification object to process
   */
  function handleProcessNotification(notification) {
    const root_id = findRoot(notification.process_id)
    const existingProcess = state.progress.find(
      (proc) => proc.process_id === notification.process_id
    )

    if (!existingProcess) {
      if (notification.status === 'pending') {
        trackProcess(notification, root_id)
      }
    } else {
      updateProcess(existingProcess, notification)
    }

    if (notification.status !== 'pending') {
      logNotification(notification)
    }

    if (!notification.parent_id) {
      displayNotification(notification)
    }
  }

  /**
   * Initiates tracking of a new process or sub-process and sets a timeout for automatic removal.
   * @param {Object} notification - The notification representing the process
   * @param {string} root_id - The ID of the root process
   */
  function trackProcess(notification, root_id) {
    state.progress.push({
      ...notification,
      root_id,
      timeout: setTimeout(() => {
        removeProcess(notification.process_id)
      }, 30 * 1000)
    })
  }

  /**
   * Updates an existing tracked process with new information, and extends the tracking timeout.
   * Cleans up completed or errored processes.
   * @param {Object} process - The existing process being tracked
   * @param {Object} notification - The new notification data to update the process with
   */
  function updateProcess(process, notification) {
    clearTimeout(process.timeout)
    process.timeout = setTimeout(() => {
      removeProcess(notification.process_id)
    }, 30 * 1000)
    process.progress = notification.progress
    process.message = notification.message

    if (notification.status !== 'pending') {
      removeProcess(notification.process_id)
      if (notification.status === 'error') {
        removeChildProcesses(process.root_id)
      }
    }
  }

  /**
   * Removes a process from tracking.
   * @param {string} process_id - The ID of the process to remove
   */
  function removeProcess(process_id) {
    state.progress = state.progress.filter((proc) => proc.process_id !== process_id)
  }

  /**
   * Removes all child processes associated with a root process.
   * @param {string} root_id - The ID of the root process
   */
  function removeChildProcesses(root_id) {
    state.progress = state.progress.filter((proc) => proc.root_id !== root_id)
  }

  /**
   * Projects a notification onto the fields the log renders.
   *
   * `data` and `error` carry the operation's full result -- match results,
   * calibration fits, affected-id lists -- and are unbounded in size. The log
   * holds up to the retention limit for the lifetime of the tab, so keeping
   * those payloads pins them long after the watchers have read them. The
   * result is a new object: the notification passed in is the same one handed
   * to `displayNotification`, which must keep the full payload.
   *
   * @param {Object} notification - The notification to project
   * @returns {Object} - The entry to retain
   */
  function toLogEntry(notification) {
    const { id, timestamp, type, status, message, process_id, parent_id } = notification
    // The severity is read off the full notification here, while its payload
    // is still at hand: an empty search is an info, not a success.
    const severity = notificationSeverity(notification)
    return { id, timestamp, type, status, severity, message, process_id, parent_id }
  }

  /**
   * Logs a notification to the log, respecting the retention limit.
   * @param {Object} notification - The notification to log
   */
  function logNotification(notification) {
    state.log.unshift(toLogEntry(notification))
    if (state.log.length > retentionLimit) {
      state.log.pop()
    }
  }

  /**
   * Displays a notification as the latest notification, and hands it to the
   * registered watchers.
   * @param {Object} notification - The notification to display
   */
  function displayNotification(notification) {
    // Only display if it's a new notification
    if (state.latest?.id === notification.id) return
    state.latest = notification
    dispatch(notification)
  }

  /**
   * Hands a notification to the watchers as it arrives, so that each one of a
   * same-tick burst reaches them. A watcher registered later never sees it.
   *
   * A notification pushed from inside a watcher waits until the fan-out in
   * progress has reached every watcher, so all of them see the same order.
   *
   * @param {Object} notification - The notification to hand on
   */
  function dispatch(notification) {
    undelivered.push(notification)
    if (dispatching) return
    dispatching = true
    while (undelivered.length) fanOut(undelivered.shift())
    dispatching = false
  }

  /**
   * Calls every watcher of a notification's type with that notification. One
   * that throws is logged and does not keep it from the others.
   * @param {Object} notification - The notification to fan out
   */
  function fanOut(notification) {
    state.watchers.forEach(({ type, callback }) => {
      if (type !== notification.type && type !== '*') return
      try {
        callback(notification)
      } catch (error) {
        console.error(
          `❌ [notification] a '${type}' watcher failed on a '${notification.type}' notification`,
          error
        )
      }
    })
  }

  /**
   * Finds the root process ID for a given process ID by recursively checking parent IDs.
   * @param {string} process_id - The ID of the process to find the root for
   * @returns {string} - The root process ID
   */
  function findRoot(process_id) {
    const process = state.progress.find((proc) => proc.process_id === process_id)
    if (process?.parent_id) {
      return findRoot(process.parent_id)
    }
    return process_id
  }

  /**
   * Clears the latest notification.
   *
   * This method is used to reset the latest notification in the state to `null`.
   */
  function clearLatest() {
    state.latest = null
  }

  /**
   * Empties the notification log, and the unread badge with it.
   *
   * The badge counts warnings and errors from the rows this call just
   * deleted, so it goes with them: the drawer's own reset only fires when the
   * notifications tab is opened, not while it stays open, which is exactly
   * when this button is reachable.
   *
   * Nothing beyond those two. `progress` tracks live processes whose removal
   * timeouts are still pending, and `latest` is the notification displayed
   * last -- emptying the feed is not a request to drop either. Toasts already
   * on screen keep their own dismissal timers and go on their own.
   */
  function clearLog() {
    state.log = []
    clearRecentBadge()
  }

  /**
   * Resets the recentWarnings and recentErrors counters to zero.
   *
   * Called from two places: the watchEffect that fires when the drawer is
   * opened onto the notifications tab (the user has seen them), and
   * `clearLog`, which deletes the rows the counters were counting.
   */
  function clearRecentBadge() {
    state.recentWarnings = 0
    state.recentErrors = 0
  }

  /**
   * Claims the outcome of a process for the pane that launched it.
   *
   * A pane that renders a process's result where the user is looking - the
   * composition search's table, the calibration dialog's preview fit - claims
   * its process id once the launch has been acknowledged. The outcome is then
   * logged as any other but not toasted, since the pane already shows it; an
   * error is toasted regardless (`toastWanted`). The claim covers that one
   * outcome and is released with it.
   *
   * @param {string} processId - The id of the process, from the launch's
   *   `Process-ID` response header. Nothing is claimed for an empty one.
   */
  function claim(processId) {
    if (!processId) return
    claims.delete(processId)
    claims.add(processId)
    if (claims.size > MAX_CLAIMS) {
      claims.delete(claims.values().next().value)
    }
  }

  /**
   * Registers a watcher for notifications.
   * The callback will be triggered for the specified notification type(s).
   *
   * Registering from a component or effect scope binds the watcher to it: the
   * callback is dropped when that scope is disposed, so a pane that is opened
   * and closed repeatedly leaves nothing behind. A caller outside any scope
   * owns the returned `remove` and must call it itself.
   *
   * @param {String|Array} trigger - The notification type(s) to watch for
   * @param {Function} callback - The function to call when the notification is received
   * @returns {Object} - An object containing a `remove` method to unregister the watcher
   */
  function on(trigger, callback) {
    const id = genId()
    const types = Array.isArray(trigger) ? trigger : [trigger]
    types.forEach((type) => {
      state.watchers.push({ id, type, callback })
    })

    const remove = () => {
      state.watchers = state.watchers.filter((watcher) => watcher.id !== id)
    }

    if (getCurrentScope()) {
      onScopeDispose(remove)
    }

    return { remove }
  }

  return {
    on,
    push: handleNotification,
    claim,
    clearLatest,
    clearLog,
    clearRecentBadge,
    latest: computed(() => state.latest),
    log: computed(() => state.log),
    progress: computed(() => state.progress),
    recentWarnings: computed(() => state.recentWarnings),
    recentErrors: computed(() => state.recentErrors)
  }
})
