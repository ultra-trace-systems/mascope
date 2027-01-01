import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

// nginx picks one location by longest prefix, and a location does not inherit
// another's limits: an API location that does not restate them has none.
// nginx-config-drift.spec.js keeps the two configs alike, which limits missing
// from both satisfy; this holds that every API location has its own.

const FRONTEND_DIR = join(import.meta.dirname, '..', '..')
const API_LIMITS = ['limit_req zone=mascope_api burst=200 nodelay;', 'limit_conn mascope_conn 64;']
const AUTH_LIMITS = ['limit_req zone=mascope_auth burst=20 nodelay;', 'limit_conn mascope_conn 64;']
const EXPECTED = {
  '/api/': API_LIMITS,
  '/api/peak-assignments/': API_LIMITS,
  '/api/auth/': AUTH_LIMITS,
  '/api/sample/files/upload': API_LIMITS,
  '/api/sample/files/upload/tus': API_LIMITS
}

// The limit directives of each location under /api/, by the location's path.
function apiLimits(name) {
  const config = readFileSync(join(FRONTEND_DIR, name), 'utf8')
  const limits = {}
  for (const [, path, body] of config.matchAll(
    /^ {2}location ([^{]*\/api\/[^{]*) \{\r?\n(.*?)^ {2}\}/gms
  )) {
    limits[path] = body
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter((line) => /^limit_(req|conn) /.test(line))
  }
  return limits
}

describe('the request and connection limits of the API', () => {
  it.each(['nginx.conf', 'nginx.http.conf'])('%s sets them on every API location', (name) => {
    expect(apiLimits(name)).toEqual(EXPECTED)
  })
})
