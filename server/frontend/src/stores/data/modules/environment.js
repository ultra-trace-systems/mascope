import { defineStore } from 'pinia'

import { api } from '@/api'
import { useData } from '@/lib/store'

// The environment registry: what a sample was drawn from, each environment
// joining the key a sample is tagged with to a chemistry context and to the
// regimes whose reference lists it reads (docs/dev/
// sample_filters_and_metadata.md, section 4.6). One registry per deployment:
// it depends on no workspace, any signed-in user reads it, and the global
// editor role or higher writes it. The list holds the retired environments
// too, each marked `retired`: the registry pane shows them behind a switch.
// A change reloads every open client through the `environment` record event.
export const useEnvironment = defineStore('app.data.environment', () => {
  const name = 'environment'

  const data = useData(name, () =>
    api.http.get(`/environments`, {
      params: { include_retired: true },
      use: 'read',
      type: 'load_environments',
      // The registry pane shows a failed read in place of the list.
      errors: 'inline'
    })
  )

  // Writes leave their failures to the caller: the pane shows the server's
  // reason (a key taken, a shipped environment kept) beside what asked.
  return {
    ...data,
    /**
     * The regimes an environment may name, each `{key, description}`, as the
     * reference lists declare theirs. Failures are left to the caller.
     *
     * @returns {Promise<object[]>}
     */
    regimes: async () => {
      // No `use`: the read handler would unwrap the answer to its data.
      const { data: answer } = await api.http.get(`/environments/regimes`, {
        type: 'load_environment_regimes',
        errors: 'inline'
      })
      return answer?.data ?? []
    },
    create: (environment) =>
      api.http.post(`/environments`, environment, {
        use: 'create',
        type: 'create_environment',
        errors: 'inline'
      }),
    update: (environment_id, changes) =>
      api.http.patch(`/environments/${environment_id}`, changes, {
        use: 'update',
        type: 'update_environment',
        errors: 'inline'
      }),
    delete: (environment_id) =>
      api.http.delete(`/environments/${environment_id}`, {
        use: 'delete',
        type: 'delete_environment',
        errors: 'inline'
      })
  }
})
