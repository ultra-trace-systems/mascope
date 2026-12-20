import { describe, it, expect, beforeEach, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

// The environment store reads the registry through the shared data loader,
// the retired environments included, under the `environment` record type the
// server's reload events name; it reads the regime vocabulary, and writes
// through the registry's routes. Every failure is left to the pane, which
// shows the server's sentence in place.

vi.mock('@/api', () => ({
  api: { http: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() } }
}))

// The fetcher and options the store gives useData are captured, so the read
// it describes can be run here.
const captured = vi.hoisted(() => ({ name: null, fetcher: null, options: null }))
vi.mock('@/lib/store', () => ({
  useData: (name, fetcher, options) => {
    Object.assign(captured, { name, fetcher, options })
    return {}
  }
}))

import { api } from '@/api'
import { useEnvironment } from '@/stores/data/modules/environment'

beforeEach(() => {
  setActivePinia(createPinia())
  for (const method of ['get', 'post', 'patch', 'delete']) api.http[method].mockReset()
})

describe('environment store', () => {
  it('lists the registry with the retired ones, failures shown inline', async () => {
    useEnvironment()
    expect(captured.name).toBe('environment')

    api.http.get.mockResolvedValue({ data: { data: [] } })
    await captured.fetcher()
    expect(api.http.get).toHaveBeenCalledWith('/environments', {
      params: { include_retired: true },
      use: 'read',
      type: 'load_environments',
      errors: 'inline'
    })
  })

  it('reads the regimes, each with its description', async () => {
    const regimes = [{ key: 'monoterpene_ox', description: 'Oxidation of monoterpenes' }]
    api.http.get.mockResolvedValue({ data: { data: regimes, results: 1 } })

    expect(await useEnvironment().regimes()).toEqual(regimes)
    // The raw response, as no `use` handler unwraps it.
    expect(api.http.get).toHaveBeenCalledWith('/environments/regimes', {
      type: 'load_environment_regimes',
      errors: 'inline'
    })
  })

  it('creates, changes and deletes through the registry routes, failures inline', async () => {
    const store = useEnvironment()
    const body = { key: 'k', label: 'K', chemistry_context: null, regimes: [] }

    await store.create(body)
    expect(api.http.post).toHaveBeenCalledWith('/environments', body, {
      use: 'create',
      type: 'create_environment',
      errors: 'inline'
    })
    await store.update('env1', { retired: true })
    expect(api.http.patch).toHaveBeenCalledWith(
      '/environments/env1',
      { retired: true },
      { use: 'update', type: 'update_environment', errors: 'inline' }
    )
    await store.delete('env1')
    expect(api.http.delete).toHaveBeenCalledWith('/environments/env1', {
      use: 'delete',
      type: 'delete_environment',
      errors: 'inline'
    })
  })
})
