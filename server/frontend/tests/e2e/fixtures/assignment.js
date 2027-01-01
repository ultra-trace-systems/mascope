import { expect, skipUnlessRequired } from './index'

/**
 * What the specs of the assignment views share: finding a demo sample with a
 * completed assignment run, and making one where the stack has none. The demo
 * bundle ships no runs, so a spec that reads one copies demo samples into a
 * batch of a scratch workspace and assigns the copies: the demo data stays as
 * shipped, and the runs go with the workspace.
 */

/** How long one sample's run may take on the CI stack; about a minute there. */
export const RUN_TIMEOUT = 360_000

/**
 * Whether the page shows the assignment views: the ledger's scope switch,
 * This sample or Whole batch, of the chemistry-first main area. It is drawn
 * with the ledger column, which every stack draws (the target browser where
 * the views are off), so the answer is known once that column is: seconds,
 * not a wait for a switch that never comes on a stack with the views off. The
 * column is in the page from the start but shows only once the batch the page
 * opens on is focused (the main area says what comes next until then), so it
 * is waited for on screen.
 */
export async function assignmentViewsShown(page) {
  await page.locator('.browser-switch').first().waitFor({ state: 'visible', timeout: 30_000 })
  return (await page.getByRole('group', { name: 'Ledger scope' }).count()) > 0
}

/** Every demo batch, with where it is, in the order the API lists them. */
export async function* demoBatches(api) {
  for (const workspace of (await api.get('/workspaces')).data) {
    const datasets = (await api.get(`/workspaces/${workspace.workspace_id}/datasets`)).data
    for (const dataset of datasets) {
      const batches = (await api.get(`/sample/batches?dataset_id=${dataset.dataset_id}`)).data
      for (const batch of batches) yield { workspace, dataset, batch }
    }
  }
}

/** The batch's samples, in the order the API lists them. */
const samplesOf = async (api, batchId) =>
  (await api.get(`/samples?sample_batch_id=${batchId}`)).data

/** The sample's runs, newest first. */
export async function runsOf(api, sampleId) {
  const runs = await api.get(`/peak-assignments/sample/${sampleId}/runs`)
  return Array.isArray(runs) ? runs : (runs?.data ?? [])
}

/** The first sample on the stack with a completed assignment run, or null. */
export async function findAssignedSample(api) {
  for await (const place of demoBatches(api)) {
    const samples = await samplesOf(api, place.batch.sample_batch_id)
    for (const sample of samples.slice(0, 5)) {
      if ((await runsOf(api, sample.sample_item_id)).some((run) => run.status === 'completed')) {
        return { ...place, sample }
      }
    }
  }
  return null
}

/**
 * The first sample of the first demo batch that holds at least `batchSize`
 * samples, with where it is, and that batch's first `batchSize` samples.
 */
export async function findDemoSample(api, { batchSize = 1 } = {}) {
  for await (const place of demoBatches(api)) {
    const samples = await samplesOf(api, place.batch.sample_batch_id)
    if (samples.length >= batchSize) {
      return { ...place, sample: samples[0], samples: samples.slice(0, batchSize) }
    }
  }
  throw new Error(`The demo data has no batch of ${batchSize} samples`)
}

/** Whether the batch's ledger holds members of the sample: its run has folded. */
async function hasFolded(api, batchId, sampleId) {
  const page = await api.get(
    `/batch-peaks/batch/${batchId}/members?sample_item_id=${sampleId}&limit=1`
  )
  return (page?.total ?? 0) > 0
}

/**
 * A target collection of the scratch workspace that holds the compounds of the
 * first of `sourceBatchId`'s collections that has any, attached to `batchId`.
 * A copy's run then names targets, and a target row's Open match has a
 * collection to open in (MAS-713). The copy takes the default collection type,
 * so a calibrant list does not recalibrate the copies. None where the source
 * batch has no collection with compounds.
 */
async function copyTargets(api, scratch, sourceBatchId, batchId) {
  const collections =
    (await api.get(`/match/records/collection?sample_batch_id=${sourceBatchId}`)).data ?? []
  for (const { target_collection_id: id } of collections) {
    const detail = (await api.get(`/target/collections/${id}`)).data
    const compounds = (detail?.target_compounds ?? []).map((c) => c.target_compound_id)
    if (!compounds.length) continue
    await api.post('/target/collections', {
      target_collection_name: `e2e-targets-${scratch.id}`,
      workspace_id: scratch.workspace.workspace_id,
      target_compound_ids: compounds,
      sample_batch_ids: [batchId]
    })
    return
  }
}

/**
 * Copies of demo samples in a batch of the scratch workspace, assigned: each
 * copy's run launched and waited for until it completed. `source` is a place
 * from findDemoSample: its `samples` are copied where it has them, else its
 * one `sample`. With `folded`, it waits on until every copy's run has also
 * folded into the batch's batch peaks, which a run reads completed before.
 * With `targets`, the batch gets a copy of the source batch's target compounds
 * first (copyTargets). Skips where the backend refuses to assign (403): a
 * stack whose frontend shows the views while its backend has assignment off.
 *
 * Returns the place of the first copy, with every copy under `samples`.
 */
export async function assignedCopy(api, scratch, source, { folded = false, targets = false } = {}) {
  const sources = source.samples ?? [source.sample]
  const batch = await scratch.createBatch(`e2e-assigned-${scratch.id}`)
  await api.post('/sample/items/copy', {
    sample_item_ids: sources.map((s) => s.sample_item_id),
    sample_batch_id: batch.sample_batch_id
  })
  // The copy is a background task.
  let samples = []
  await expect
    .poll(
      async () => {
        samples = await samplesOf(api, batch.sample_batch_id)
        return samples.length
      },
      { timeout: 60_000 }
    )
    .toBe(sources.length)
  if (targets) await copyTargets(api, scratch, source.batch.sample_batch_id, batch.sample_batch_id)

  const runIds = {}
  for (const sample of samples) {
    const launch = await api.attempt(
      'POST',
      `/peak-assignments/sample/${sample.sample_item_id}/assign`
    )
    skipUnlessRequired(
      launch.status === 403,
      'Peak assignment is switched off in the backend of this stack'
    )
    expect(launch.status, `assign -> ${launch.status}: ${JSON.stringify(launch.body)}`).toBe(202)
    // The run exists before the 202 does, so its id is the one to follow.
    runIds[sample.sample_item_id] = launch.body.data[0].peak_assignment_run_id
  }

  for (const sample of samples) {
    await expect
      .poll(
        async () => {
          const run = (await runsOf(api, sample.sample_item_id)).find(
            (r) => r.peak_assignment_run_id === runIds[sample.sample_item_id]
          )
          if (run?.status === 'failed') throw new Error(`The copy's run failed: ${run.error}`)
          return run?.status
        },
        { timeout: RUN_TIMEOUT, intervals: [3_000] }
      )
      .toBe('completed')
  }

  if (folded) {
    for (const sample of samples) {
      await expect
        .poll(() => hasFolded(api, batch.sample_batch_id, sample.sample_item_id), {
          timeout: 120_000,
          intervals: [2_000]
        })
        .toBe(true)
    }
  }
  return {
    workspace: scratch.workspace,
    dataset: scratch.dataset,
    batch,
    sample: samples[0],
    samples
  }
}
