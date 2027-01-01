// Client-side answers to "may I do this?", derived from the same two layers
// the backend enforces: the account's global role and its per-workspace role.
//
// These exist to keep the UI from offering an action that will come back 403,
// not to enforce anything - the backend remains the only authority. That
// asymmetry decides how the uncertain cases resolve: when the data needed to
// answer is not loaded, these return `true` and let the request be the judge.
// Showing a control that turns out to be refused is the status quo; hiding one
// that would have worked is a worse bug, because the user has no way to
// discover the capability they actually have.
//
// That rule only holds if "not loaded" and "loaded, and the answer is no" stay
// distinguishable. Both arrive here as a missing workspace record, so the
// not-loaded cases are tested for up front rather than left to fall through
// into a level comparison that would read them as a refusal.
//
// Workspace roles arrive as `my_role` on each record from `GET /api/workspaces`.

import { ROLES, roleLevel } from '@/lib/roles'

// Instrument workspaces are system workspaces carrying the instrument they hold
// the raw files for. Older payloads report only the name the backend builds
// from ACQUISITION_NAME_PREFIX, so that spelling stays a fallback.
const ACQUISITION_PREFIX = 'Acquisitions'

const matchesInstrument = (workspace, instrument) => {
  if (workspace?.instrument) return workspace.instrument.toLowerCase() === instrument.toLowerCase()
  const target = `${ACQUISITION_PREFIX} ${instrument}`.toLowerCase()
  return workspace?.workspace_name?.toLowerCase() === target
}

/**
 * The system workspace holding raw files for `instrument`, if it is loaded.
 *
 * Matches on the record's own `instrument` field, falling back to the
 * `Acquisitions <instrument>` name the backend derives it from. Files record
 * one instrument with inconsistent case and stray whitespace, and one workspace
 * serves every variant, so the name is trimmed and compared case-insensitively,
 * as the backend's lookup does.
 */
export const instrumentWorkspace = (workspaces, instrument) => {
  if (!instrument) return undefined
  const name = instrument.trim()
  return (workspaces ?? []).find((ws) => ws?.is_system && matchesInstrument(ws, name))
}

/** The caller's own level in a workspace record; 0 when not a member. */
export const myLevel = (workspace) => roleLevel(workspace?.my_role)

/**
 * Whether `user` may write to the contents of `workspace`.
 *
 * The bar for anything that changes a dataset, batch or sample is the editor
 * role in the workspace holding it. Superusers are allowed because that is the
 * only bypass the backend's workspace ACL has - deliberately narrower than the
 * instrument helpers below, whose backend checks also let a global admin
 * through. A global admin who is not a member of this workspace is refused
 * there, so offering them the control here would only earn a 403.
 *
 * Returns `true` while the account or the workspace is still loading, for the
 * reason at the top of this file: a control that is briefly offered and then
 * refused is recoverable, one that never appears is not.
 */
export const canEditWorkspace = (workspace, user) => {
  if (!user) return true
  if (user.is_superuser) return true
  if (!workspace) return true
  return myLevel(workspace) >= ROLES.editor
}

/**
 * Whether `user` may write an m/z calibration onto files from `instrument`.
 *
 * A calibration is written onto the raw file, so every workspace referencing
 * that file sees it; the instrument workspace is what bounds that, and admin
 * there is the bar. Global admins are allowed because the backend's
 * instrument-workspace checks bypass for them - including on workspaces created
 * before they were promoted, where they hold no membership at all.
 *
 * Returns `true` while the account or the workspace list is still loading: an
 * empty list is not evidence of a missing membership, and treating it as one
 * would disable the control for exactly the instrument admin it exists for.
 */
export const canCalibrateInstrument = (workspaces, user, instrument) => {
  if (!user) return true
  if ((user.role_id ?? 0) >= ROLES.admin) return true
  if (!instrument) return true
  if (!workspaces?.length) return true
  return myLevel(instrumentWorkspace(workspaces, instrument)) >= ROLES.admin
}

/**
 * The batch-wide variant: every instrument the batch draws on must pass, since
 * the backend checks each one.
 *
 * An empty list means the batch's samples are not loaded, so the answer is
 * unknown and the control stays enabled.
 */
export const canCalibrateInstruments = (workspaces, user, instruments) => {
  if (!instruments?.length) return true
  return instruments.every((instrument) => canCalibrateInstrument(workspaces, user, instrument))
}

/**
 * Why `user` may not delete, re-process or re-detect raw files from
 * `instruments`, or null when they may.
 *
 * The bar is the calibration one, for the same reason: every sample of the
 * file sees the change. A file the user reaches only through a sample is
 * theirs to read, so the reason names the workspace whose role is missing. A
 * non-member has no record of it, and is given the name the backend derives.
 */
export const rawFileBlockedReason = (workspaces, user, instruments) => {
  const blocked = (instruments ?? []).filter(
    (instrument) => !canCalibrateInstrument(workspaces, user, instrument)
  )
  if (!blocked.length) return null
  const names = new Set(
    blocked.map(
      (instrument) =>
        instrumentWorkspace(workspaces, instrument)?.workspace_name ??
        `${ACQUISITION_PREFIX} ${instrument.trim()}`
    )
  )
  return `This changes the raw file for every sample made from it, so it needs the admin role in the workspace${names.size > 1 ? 's' : ''} ${[...names].join(', ')}.`
}

/** The distinct instruments among `samples` belonging to `sample_batch_id`. */
export const batchInstruments = (samples, sample_batch_id) => [
  ...new Set(
    (samples ?? [])
      .filter((s) => s?.sample_batch_id === sample_batch_id && s?.instrument)
      .map((s) => s.instrument)
  )
]
