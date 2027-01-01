import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

// Which files the browser lets through to the upload. A name must start with
// an instrument the server can place; it must also carry an ionization mode
// token, unless the server announces that it keeps a file without one for
// someone to choose its chemistry.

const state = vi.hoisted(() => ({
  tokenless: false,
  pending: false,
  push: vi.fn(),
  user: null,
  workspaces: { list: [], pending: false, error: null }
}))

vi.mock('@/api', () => ({ api: { socket: { id: 'sid' } } }))
vi.mock('@/lib/runtime.js', () => ({ runtime: { api_path: '' } }))
vi.mock('@/lib/features', () => ({ maxUploadBytes: 10 * 1024 ** 3 }))
vi.mock('@/stores/auth', () => ({
  useAuth: () => ({ requirePasswordChange: vi.fn(), user: state.user })
}))
vi.mock('@/stores/data/modules/instrument', () => ({
  useInstrument: () => ({
    typeOf: (name) => (name === 'Orbi-1' ? 'orbi' : null),
    list: [{ instrument: 'Orbi-1' }]
  })
}))
vi.mock('@/stores/data/modules/workspace', () => ({ useWorkspace: () => state.workspaces }))
vi.mock('@/stores/data/modules/ionization', () => ({
  useIonizationMode: () => ({ list: [{ ionization_mode_token: 'NO3' }], pending: state.pending })
}))
vi.mock('@/stores/server', () => ({
  TOKENLESS_UPLOADS: 'files_uploads_without_ionization_token',
  useServer: () => ({
    can: (name) => state.tokenless && name === 'files_uploads_without_ionization_token'
  })
}))
vi.mock('@/stores/ui', () => ({ useUi: () => ({ notification: { push: state.push } }) }))

import { useUppy } from '@/stores/uppy'

const add = (store, name, meta) => {
  try {
    store.get().addFile({ name, type: 'application/octet-stream', data: new Blob(['x']), meta })
    return true
  } catch {
    return false
  }
}

describe('upload store: which names go through', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    state.tokenless = false
    state.pending = false
  })

  it('refuses a name without a token when the server cannot keep it', () => {
    const store = useUppy()

    expect(add(store, 'Orbi-1_2026.09.21_001.raw')).toBe(false)
    expect(store.invalidFiles.map(({ name }) => name)).toEqual(['Orbi-1_2026.09.21_001.raw'])
  })

  it('lets a name without a token through when the server keeps such a file', () => {
    state.tokenless = true
    const store = useUppy()

    expect(add(store, 'Orbi-1_2026.09.21_001.raw')).toBe(true)
    expect(store.invalidFiles).toEqual([])
    expect(state.push).toHaveBeenCalledWith(
      expect.objectContaining({
        status: 'info',
        message: expect.stringContaining('Orbi-1_2026.09.21_001.raw carries no ionization mode')
      })
    )
  })

  it('says nothing about a name that carries a token', () => {
    state.tokenless = true
    const store = useUppy()

    expect(add(store, 'Orbi-1_2026.09.21_NO3_001.raw')).toBe(true)
    expect(state.push).not.toHaveBeenCalled()
  })

  it('still refuses a name that places no instrument', () => {
    state.tokenless = true
    const store = useUppy()

    expect(add(store, 'Nowhere_2026.09.21_NO3_001.raw')).toBe(false)
    expect(store.invalidFiles).toHaveLength(1)
  })

  it('lets a file through when the dialog reports the instrument with it', () => {
    state.tokenless = true
    const store = useUppy()

    // The name places no instrument, and says nothing of its class either.
    // The server files a reported instrument under any valid name.
    expect(add(store, 'Nowhere_2026.09.21_NO3_001.raw', { instrument: 'Lab-2' })).toBe(true)
    expect(store.invalidFiles).toEqual([])
  })

  it('refuses a reported instrument the server would not accept', () => {
    state.tokenless = true
    const store = useUppy()

    // An underscore separates the instrument from the rest of a name, so it
    // cannot be part of the instrument.
    expect(add(store, 'Nowhere_2026.09.21_NO3_001.raw', { instrument: 'Lab_2' })).toBe(false)
    expect(store.invalidFiles).toHaveLength(1)
  })
})

describe('upload store: the note about names without a token', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    state.tokenless = true
    state.pending = false
  })

  const files = (...names) =>
    names.map((name) => ({ name, type: 'application/octet-stream', data: new Blob([name]) }))

  it('notes a drop once, whatever its size', () => {
    const store = useUppy()

    store.get().addFiles(files('Orbi-1_a.raw', 'Orbi-1_b.raw', 'Orbi-1_c.raw', 'Orbi-1_NO3_d.raw'))

    expect(state.push).toHaveBeenCalledTimes(1)
    expect(state.push.mock.calls[0][0].message).toContain('3 files carry no ionization mode token')
  })

  it('says nothing about a file Uppy turns away', () => {
    const store = useUppy()
    store.get().addFiles(files('Orbi-1_a.raw'))

    // The same file again is a duplicate Uppy refuses after this store has
    // let it through.
    try {
      store.get().addFiles(files('Orbi-1_a.raw'))
    } catch {
      // Refused, as it should be.
    }

    expect(state.push).toHaveBeenCalledTimes(1)
  })

  it('notes the files the upload dialog hands back once, too', () => {
    const store = useUppy()

    store.addFromDialog(files('Orbi-1_a.raw', 'Orbi-1_b.raw', 'Orbi-1_c.raw'))

    expect(state.push).toHaveBeenCalledTimes(1)
    expect(state.push.mock.calls[0][0].message).toContain('3 files carry no ionization mode token')
    expect(store.get().getFiles()).toHaveLength(3)
  })

  it('leaves it to Uppy to report a file it refuses from the dialog', () => {
    const store = useUppy()
    store.addFromDialog(files('Orbi-1_a.raw'))

    expect(() => store.addFromDialog(files('Orbi-1_a.raw', 'Orbi-1_b.raw'))).not.toThrow()
    expect(store.get().getFiles()).toHaveLength(2)
  })

  it('says nothing while the ionization modes are still loading', () => {
    state.pending = true
    const store = useUppy()

    store.get().addFiles(files('Orbi-1_a.raw'))

    expect(state.push).not.toHaveBeenCalled()
  })
})

describe('upload store: the zone an acquisition time is read in', () => {
  // A raw file records its acquisition time as the instrument PC's wall
  // clock, with no offset. The server reads it in the zone the upload
  // reports: an agent's for the instrument PC, else the browser's, which it
  // ranks below and records under its own name, since the browser is
  // wherever the person uploading sits. With none reported it reads it in
  // its own zone, UTC in production, and a file uploaded from a browser east
  // of UTC was stored hours late.
  //
  // What matters is what reaches the server, so these tests read the tus
  // request itself, through a request stack of their own: the metadata
  // travels base64-encoded in the Upload-Metadata header of the POST that
  // creates the upload.
  let zone
  let requests

  const stack = {
    getName: () => 'test',
    createRequest(method, url) {
      const headers = {}
      return {
        getMethod: () => method,
        getURL: () => url,
        setHeader: (name, value) => {
          headers[name] = value
        },
        getHeader: (name) => headers[name],
        setProgressHandler() {},
        send() {
          requests.push({ method, url, headers })
          return new Promise(() => {}) // the request is read, never answered
        },
        abort: () => Promise.resolve(),
        getUnderlyingObject: () => null
      }
    }
  }

  const decode = (request) =>
    Object.fromEntries(
      request.headers['Upload-Metadata'].split(',').map((pair) => {
        const [key, value] = pair.split(' ')
        return [key, value ? atob(value) : '']
      })
    )

  // The POSTs that create uploads, in order; a cancelled upload may send
  // other requests through the same stack.
  const creations = () => requests.filter((request) => request.method === 'POST')

  const metadataSent = async () => {
    await vi.waitFor(() => expect(creations()).toHaveLength(1))
    return decode(creations()[0])
  }

  // Under Vitest the tus client is its Node build, whose file reader takes
  // a Buffer, not a Blob; a reader of the test's own keeps the files as the
  // other tests make them. The request is read before any byte is sent.
  const fileReader = {
    openFile: async (input) => ({
      size: input.size,
      slice: async () => ({ value: null, done: true }),
      close() {}
    })
  }

  const storeOnTestStack = () => {
    const store = useUppy()
    store.get().getPlugin('Tus').setOptions({ httpStack: stack, fileReader })
    return store
  }

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    state.tokenless = true
    state.pending = false
    requests = []
    zone = vi.spyOn(Intl.DateTimeFormat.prototype, 'resolvedOptions')
    zone.mockReturnValue({ timeZone: 'Europe/Vienna' })
  })

  afterEach(() => {
    zone.mockRestore()
  })

  it('sends the browser zone under its own name, next to the instrument the dialog reports', async () => {
    const store = storeOnTestStack()
    store.addFromDialog([
      {
        name: 'Nowhere_2026.09.21_NO3_001.raw',
        data: new Blob(['x']),
        meta: { instrument: 'Lab-2' }
      }
    ])

    store.get().upload()

    expect(await metadataSent()).toMatchObject({
      filename: 'Nowhere_2026.09.21_NO3_001.raw',
      instrument: 'Lab-2',
      browser_timezone: 'Europe/Vienna'
    })
    // Not as the agent's zone: the server ranks and labels the two apart.
    expect(requests[0].headers['Upload-Metadata']).not.toMatch(/(^|,)timezone /)
  })

  it('reads the zone as the upload starts, not when the app did', async () => {
    const store = storeOnTestStack()
    zone.mockReturnValue({ timeZone: 'America/Denver' })
    add(store, 'Orbi-1_2026.09.21_NO3_001.raw')

    store.get().upload()

    expect((await metadataSent()).browser_timezone).toBe('America/Denver')
  })

  it('sends no zone when the browser names only a placeholder', async () => {
    const store = storeOnTestStack()
    zone.mockReturnValue({ timeZone: 'UTC' })
    add(store, 'Orbi-1_2026.09.21_NO3_001.raw')

    store.get().upload()

    const metadata = await metadataSent()
    expect(metadata.filename).toBe('Orbi-1_2026.09.21_NO3_001.raw')
    expect(metadata).not.toHaveProperty('browser_timezone')
  })

  it('stops sending a zone the browser stopped naming', async () => {
    // Set on each file as its upload starts, never in the global meta: a
    // zone sent once must not ride on every later file of the session.
    const store = storeOnTestStack()
    add(store, 'Orbi-1_2026.09.21_NO3_001.raw')
    store.get().upload()
    expect((await metadataSent()).browser_timezone).toBe('Europe/Vienna')

    store.get().cancelAll()
    zone.mockReturnValue({ timeZone: 'UTC' })
    add(store, 'Orbi-1_2026.09.21_NO3_002.raw')
    store.get().upload()

    await vi.waitFor(() => expect(creations()).toHaveLength(2))
    const metadata = decode(creations()[1])
    expect(metadata.filename).toBe('Orbi-1_2026.09.21_NO3_002.raw')
    expect(metadata).not.toHaveProperty('browser_timezone')
    expect(store.get().getState().meta).not.toHaveProperty('browser_timezone')
  })

  it('lets every meta field a file carries through to the server', () => {
    // The default, pinned: a list of names would send each name whether the
    // file carries it or not, an absent one as the string "undefined", and
    // the server reads a reported instrument off that field.
    const store = useUppy()

    expect(store.get().getPlugin('Tus').opts.allowedMetaFields).toBe(true)
  })
})

describe('upload store: whether an upload is running', () => {
  // Read when the socket reconnects, to hold back a reload that would abort it.
  // The uploader is a stand-in that starts its files and leaves them there, so
  // each test says how they end.
  const start = async (...names) => {
    const store = useUppy()
    const uppy = store.get()
    uppy.removePlugin(uppy.getPlugin('Tus'))
    uppy.addUploader(async (ids) => {
      uppy.emit('upload-start', uppy.getFilesByIds(ids))
      await new Promise(() => {})
    })
    names.forEach((name) => add(store, name))
    expect(store.uploading).toBe(false) // picked, not started
    uppy.upload()
    await vi.waitFor(() => expect(store.uploading).toBe(true))
    return { store, uppy, files: uppy.getFiles() }
  }

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    state.tokenless = true
    state.pending = false
  })

  it('runs until the last file is up', async () => {
    const { store, uppy, files } = await start('Orbi-1_a.raw', 'Orbi-1_b.raw')

    uppy.emit('upload-success', files[0], { uploadURL: '' })
    expect(store.uploading).toBe(true)
    uppy.emit('upload-success', files[1], { uploadURL: '' })
    expect(store.uploading).toBe(false)
  })

  it('is over when the file fails', async () => {
    const { store, uppy, files } = await start('Orbi-1_a.raw')

    uppy.emit('upload-error', files[0], new Error('refused'))

    expect(store.uploading).toBe(false)
  })

  it('still runs while paused', async () => {
    const { store, uppy } = await start('Orbi-1_a.raw')

    uppy.pauseAll()

    expect(store.uploading).toBe(true)
  })

  it('is over when cancelled', async () => {
    const { store, uppy } = await start('Orbi-1_a.raw')

    uppy.cancelAll()

    expect(store.uploading).toBe(false)
  })
})

describe('upload store: what the account may upload', () => {
  const NAME = 'Orbi-1_NO3_001.raw'

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    state.tokenless = false
    state.user = { role_id: 200 }
    state.workspaces = { list: [], pending: false, error: null }
  })
  afterEach(() => {
    state.user = null
  })

  const member = (my_role) => [
    { workspace_name: 'Acquisitions Orbi-1', instrument: 'Orbi-1', is_system: true, my_role }
  ]

  it('hands a file the account may not upload to the dialog', () => {
    state.workspaces.list = member('guest')
    const store = useUppy()

    expect(add(store, NAME)).toBe(false)
    expect(store.invalidFiles.map(({ name }) => name)).toEqual([NAME])
    expect(store.blockedReasonFor('Orbi-1')).toContain('editor role')
  })

  it('goes by the instrument a file reports over its name', () => {
    state.tokenless = true
    const store = useUppy()

    expect(add(store, 'ambient_001.raw', { instrument: 'Orbi-1' })).toBe(false)
    expect(add(store, NAME, { instrument: 'Lab-2' })).toBe(true)
  })

  it('lets an editor of the instrument through', () => {
    state.workspaces.list = member('editor')
    expect(add(useUppy(), NAME)).toBe(true)
  })

  it('says why a guest in no workspace cannot upload, once that is known', () => {
    state.user = { role_id: 100 }
    expect(useUppy().blockedReason).toContain('Guests cannot upload files')

    for (const unknown of [{ pending: true }, { error: new Error('down') }]) {
      setActivePinia(createPinia())
      state.workspaces = { list: [], pending: false, error: null, ...unknown }
      const store = useUppy()
      expect(store.blockedReason).toBeNull()
      expect(add(store, NAME)).toBe(true)
    }
  })
})
