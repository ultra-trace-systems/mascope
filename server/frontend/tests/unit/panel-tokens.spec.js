import { describe, it, expect } from 'vitest'
import { readdirSync, readFileSync } from 'node:fs'
import { join, relative } from 'node:path'

// PrimeVue defines a component's tokens once a component of that kind has
// mounted. The form fields, the charts' text and the page's ground once took
// their colours from Panel's, and a page with no Panel on it drew its search
// boxes and checkboxes without a border, silently. Panel's tokens are the
// content ones under another name, and those are always defined: use
// --p-content-background, --p-content-border-color and --p-content-color.

const SRC = join(import.meta.dirname, '..', '..', 'src')

/** Every file under src/ that can carry CSS or a token's name. */
function sources(dir) {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name)
    if (entry.isDirectory()) return sources(path)
    return /\.(vue|css|js)$/.test(entry.name) ? [path] : []
  })
}

describe("PrimeVue's Panel tokens", () => {
  it('are read nowhere: they are undefined until a Panel has mounted', () => {
    const files = sources(SRC)
    expect(files.length).toBeGreaterThan(100)
    const found = files.flatMap((path) =>
      readFileSync(path, 'utf8')
        .split('\n')
        .flatMap((line, i) =>
          line.includes('--p-panel-') ? [`${relative(SRC, path)}:${i + 1}`] : []
        )
    )
    expect(found).toEqual([])
  })
})
