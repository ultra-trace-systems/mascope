import { describe, it, expect } from 'vitest'

import {
  batchInstruments,
  canCalibrateInstrument,
  canCalibrateInstruments,
  canEditWorkspace,
  instrumentUploadBlockedReason,
  instrumentWorkspace,
  myLevel,
  rawFileBlockedReason,
  uploadBlockedReason
} from '@/lib/permissions'

// Shape of a record from GET /api/workspaces: the backend names the instrument
// on the record, and the workspace name it derived that from is still there.
const acq = (instrument, my_role) => ({
  workspace_id: `ws-${instrument}`,
  workspace_name: `Acquisitions ${instrument}`,
  instrument,
  is_system: true,
  my_role
})

// A record from a backend that predates the `instrument` field.
const legacyAcq = (instrument, my_role) => {
  const { instrument: _dropped, ...rest } = acq(instrument, my_role)
  return rest
}

const guest = { role_id: 100 }
const editor = { role_id: 200 }
const admin = { role_id: 300 }

describe('instrumentWorkspace', () => {
  it('finds the system workspace for an instrument', () => {
    const workspaces = [acq('orbion', 'admin')]
    expect(instrumentWorkspace(workspaces, 'orbion')?.workspace_id).toBe('ws-orbion')
  })

  it('matches case-insensitively, as the backend lookup does', () => {
    const workspaces = [acq('OrbiHel', 'admin')]
    expect(instrumentWorkspace(workspaces, 'orbihel')?.workspace_id).toBe('ws-OrbiHel')
  })

  it('ignores stray whitespace around the name a file records', () => {
    expect(instrumentWorkspace([acq('orbion', 'admin')], ' orbion ')?.workspace_id).toBe(
      'ws-orbion'
    )
    expect(instrumentWorkspace([legacyAcq('orbion', 'admin')], ' orbion ')?.workspace_id).toBe(
      'ws-orbion'
    )
  })

  it('falls back to the workspace name when no instrument field is present', () => {
    const workspaces = [legacyAcq('OrbiHel', 'admin')]
    expect(instrumentWorkspace(workspaces, 'orbihel')?.workspace_id).toBe('ws-OrbiHel')
  })

  it('prefers the instrument field over the derived name', () => {
    // A renamed workspace still governs the instrument it holds files for.
    const renamed = { ...acq('orbion', 'admin'), workspace_name: 'Lab 2 intake' }
    expect(instrumentWorkspace([renamed], 'orbion')?.workspace_id).toBe('ws-orbion')
  })

  it('ignores a non-system workspace with a colliding name', () => {
    const workspaces = [
      { workspace_id: 'decoy', workspace_name: 'Acquisitions orbion', is_system: false }
    ]
    expect(instrumentWorkspace(workspaces, 'orbion')).toBeUndefined()
  })

  it('returns undefined for an unknown instrument or missing input', () => {
    expect(instrumentWorkspace([acq('orbion', 'admin')], 'other')).toBeUndefined()
    expect(instrumentWorkspace(undefined, 'orbion')).toBeUndefined()
    expect(instrumentWorkspace([acq('orbion', 'admin')], undefined)).toBeUndefined()
  })
})

describe('myLevel', () => {
  it('reads my_role as a numeric level', () => {
    expect(myLevel({ my_role: 'admin' })).toBe(300)
    expect(myLevel({ my_role: 'editor' })).toBe(200)
  })

  it('is zero when not a member or the workspace is missing', () => {
    expect(myLevel({ my_role: null })).toBe(0)
    expect(myLevel(undefined)).toBe(0)
  })
})

describe('canEditWorkspace', () => {
  const ws = (my_role) => ({ workspace_id: 'ws-1', workspace_name: 'Project', my_role })

  it('allows an editor and above', () => {
    expect(canEditWorkspace(ws('editor'), guest)).toBe(true)
    expect(canEditWorkspace(ws('admin'), guest)).toBe(true)
    expect(canEditWorkspace(ws('owner'), guest)).toBe(true)
  })

  it('refuses a guest, and a non-member', () => {
    expect(canEditWorkspace(ws('guest'), admin)).toBe(false)
    expect(canEditWorkspace(ws(null), admin)).toBe(false)
  })

  it('refuses a global admin who is not a member, as the backend does', () => {
    // Deliberately unlike the instrument helpers: the workspace ACL bypasses
    // for superusers only, so offering an admin the control here would earn a
    // 403 rather than the action.
    expect(canEditWorkspace(ws('guest'), { role_id: 300 })).toBe(false)
  })

  it('allows a superuser with no membership at all', () => {
    expect(canEditWorkspace(ws(null), { role_id: 400, is_superuser: true })).toBe(true)
  })

  it('stays enabled while the account or the workspace is still loading', () => {
    expect(canEditWorkspace(ws('guest'), undefined)).toBe(true)
    expect(canEditWorkspace(null, guest)).toBe(true)
  })
})

describe('canCalibrateInstrument', () => {
  it('allows an instrument-workspace admin who is only a global editor', () => {
    // The whole point of moving calibration off the global role.
    expect(canCalibrateInstrument([acq('orbion', 'admin')], editor, 'orbion')).toBe(true)
  })

  it('refuses an instrument-workspace editor', () => {
    expect(canCalibrateInstrument([acq('orbion', 'editor')], editor, 'orbion')).toBe(false)
  })

  it('refuses a non-member of the instrument workspace', () => {
    expect(canCalibrateInstrument([acq('other', 'owner')], editor, 'orbion')).toBe(false)
  })

  it('allows a global admin with no membership at all', () => {
    // Backend bypasses the instrument checks for global admins, including on
    // workspaces created before they were promoted.
    expect(canCalibrateInstrument([], admin, 'orbion')).toBe(true)
  })

  it('refuses a global guest who is not an instrument-workspace admin', () => {
    expect(canCalibrateInstrument([acq('orbion', 'guest')], guest, 'orbion')).toBe(false)
  })

  it('allows a global guest who IS an instrument-workspace admin', () => {
    // The layers are independent; the global role does not cap workspace roles.
    expect(canCalibrateInstrument([acq('orbion', 'admin')], guest, 'orbion')).toBe(true)
  })

  it('stays enabled when the instrument is unknown', () => {
    expect(canCalibrateInstrument([], editor, undefined)).toBe(true)
  })

  it('stays enabled while the workspace list is still loading', () => {
    // The store starts at [], which is not evidence of a missing membership.
    // Reading it as one would disable the control for the instrument admin the
    // whole feature exists for, in the window before the first sync lands.
    expect(canCalibrateInstrument([], editor, 'orbion')).toBe(true)
    expect(canCalibrateInstrument(undefined, editor, 'orbion')).toBe(true)
  })

  it('stays enabled while the account is still loading', () => {
    expect(canCalibrateInstrument([acq('orbion', 'editor')], undefined, 'orbion')).toBe(true)
  })
})

describe('canCalibrateInstruments', () => {
  const workspaces = [acq('orbion', 'admin'), acq('tofwerk', 'editor')]

  it('requires every instrument to pass', () => {
    expect(canCalibrateInstruments(workspaces, editor, ['orbion'])).toBe(true)
    expect(canCalibrateInstruments(workspaces, editor, ['orbion', 'tofwerk'])).toBe(false)
  })

  it('stays enabled while the workspace list is still loading', () => {
    expect(canCalibrateInstruments([], editor, ['orbion', 'tofwerk'])).toBe(true)
  })

  it('stays enabled when no instruments are known', () => {
    expect(canCalibrateInstruments(workspaces, editor, [])).toBe(true)
    expect(canCalibrateInstruments(workspaces, editor, undefined)).toBe(true)
  })
})

describe('rawFileBlockedReason', () => {
  const reason = (where) =>
    `This changes the raw file for every sample made from it, so it needs the admin role in the ${where}.`
  // A workspace of the user's own, holding a sample of an orbion file.
  const own = {
    workspace_id: 'ws-1',
    workspace_name: 'Project',
    is_system: false,
    my_role: 'owner'
  }

  it('names the instrument workspace to a user who only holds a sample of the file', () => {
    expect(rawFileBlockedReason([own], editor, ['orbion'])).toBe(
      reason('workspace Acquisitions orbion')
    )
  })

  it('refuses a member below admin, under the name the workspace has', () => {
    const renamed = { ...acq('orbion', 'editor'), workspace_name: 'Lab 2 intake' }
    expect(rawFileBlockedReason([renamed], editor, ['orbion'])).toBe(
      reason('workspace Lab 2 intake')
    )
  })

  it('names each missing workspace once, and none the user administers', () => {
    const workspaces = [acq('orbion', 'admin'), acq('tofwerk', 'guest')]
    expect(
      rawFileBlockedReason(workspaces, editor, ['tofwerk', 'orbion', 'tofwerk', 'other'])
    ).toBe(reason('workspaces Acquisitions tofwerk, Acquisitions other'))
  })

  it('is null for an instrument admin and for a global admin', () => {
    expect(rawFileBlockedReason([acq('orbion', 'admin')], editor, ['orbion'])).toBe(null)
    expect(rawFileBlockedReason([own], admin, ['orbion'])).toBe(null)
  })

  it('reads a name with stray whitespace as the same instrument', () => {
    expect(rawFileBlockedReason([acq('orbion', 'admin')], editor, ['orbion '])).toBe(null)
    expect(rawFileBlockedReason([own], editor, ['orbion', 'orbion '])).toBe(
      reason('workspace Acquisitions orbion')
    )
  })

  it('is null while the answer is not known', () => {
    expect(rawFileBlockedReason([], editor, ['orbion'])).toBe(null)
    expect(rawFileBlockedReason([own], undefined, ['orbion'])).toBe(null)
    expect(rawFileBlockedReason([own], editor, [undefined])).toBe(null)
    expect(rawFileBlockedReason([own], editor, undefined)).toBe(null)
  })
})

describe('batchInstruments', () => {
  const samples = [
    { sample_batch_id: 'b1', instrument: 'orbion' },
    { sample_batch_id: 'b1', instrument: 'orbion' },
    { sample_batch_id: 'b1', instrument: 'tofwerk' },
    { sample_batch_id: 'b2', instrument: 'other' }
  ]

  it('returns the distinct instruments for one batch', () => {
    expect(batchInstruments(samples, 'b1').sort()).toEqual(['orbion', 'tofwerk'])
  })

  it('returns an empty list when nothing is loaded for the batch', () => {
    expect(batchInstruments(samples, 'b3')).toEqual([])
    expect(batchInstruments(undefined, 'b1')).toEqual([])
  })
})

describe('uploadBlockedReason', () => {
  it('tells a guest why they cannot upload, one in no workspace included', () => {
    expect(uploadBlockedReason([], guest)).toContain('Guests cannot upload files')
    expect(uploadBlockedReason([acq('orbion', 'guest')], guest)).toContain('Ask an administrator')
  })

  it('lets a guest who edits an instrument upload', () => {
    expect(uploadBlockedReason([acq('orbion', 'editor')], guest)).toBeNull()
    expect(uploadBlockedReason([legacyAcq('orbion', 'editor')], guest)).toBeNull()
  })

  it('takes no other workspace for an instrument', () => {
    const own = { workspace_name: 'Mine', is_system: false, my_role: 'owner' }
    const fallback = { workspace_name: 'Default', is_system: true, my_role: 'owner' }
    expect(uploadBlockedReason([own, fallback], guest)).not.toBeNull()
  })

  it('lets editors, admins and superusers upload', () => {
    expect(uploadBlockedReason([], editor)).toBeNull()
    expect(uploadBlockedReason([], admin)).toBeNull()
    expect(uploadBlockedReason([], { ...guest, is_superuser: true })).toBeNull()
  })

  it('says nothing while the account or the workspaces are unknown', () => {
    expect(uploadBlockedReason(null, guest)).toBeNull()
    expect(uploadBlockedReason([], null)).toBeNull()
  })
})

describe('instrumentUploadBlockedReason', () => {
  const instruments = [{ instrument: 'orbion' }]
  const reason = (workspaces, user, name = 'orbion') =>
    instrumentUploadBlockedReason(workspaces, user, name, instruments)

  it('names the role and the workspace to a guest of it', () => {
    expect(reason([acq('orbion', 'guest')], editor)).toBe(
      'Uploading files of orbion needs the editor role in the workspace Acquisitions orbion.'
    )
  })

  it('says the same to a global editor outside it, whatever the case', () => {
    expect(reason([], editor, 'Orbion')).toContain('the workspace Acquisitions Orbion')
  })

  it('lets an editor of the instrument upload, a global guest too', () => {
    expect(reason([acq('orbion', 'editor')], guest)).toBeNull()
  })

  it('leaves a new instrument to global editors', () => {
    expect(reason([], editor, 'new-1')).toBeNull()
    expect(reason([acq('orbion', 'editor')], guest, 'new-1')).toContain(
      'new-1 is not an instrument'
    )
  })

  it('knows an instrument by its workspace when no file is listed', () => {
    expect(instrumentUploadBlockedReason([acq('new-1', 'guest')], editor, 'new-1', [])).toContain(
      'Acquisitions new-1'
    )
  })

  it('lets admins and superusers upload to any', () => {
    expect(reason([], admin)).toBeNull()
    expect(reason([], { ...guest, is_superuser: true })).toBeNull()
  })

  it('says nothing while the account, the workspaces or the name are unknown', () => {
    expect(reason(null, guest)).toBeNull()
    expect(reason([], null)).toBeNull()
    expect(reason([], guest, '')).toBeNull()
  })
})
