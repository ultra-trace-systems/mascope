import { describe, it, expect, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

import PrimeVue from 'primevue/config'

const WORKSPACE = { workspace_id: 'ws-1', workspace_name: 'Winter', is_system: false }

const collection = vi.hoisted(() => ({ list: [] }))

vi.mock('@/stores', () => ({
  useApp: () => ({
    data: {
      workspace: { focused: null, list: [] },
      target: { collection }
    }
  })
}))

import DialogWorkspaceOp from '@/lib/dialogs/DialogWorkspaceOp.vue'

// Only the dialog's own text is under test.
const stubs = Object.fromEntries(
  ['Dialog', 'FloatLabel', 'InputText', 'Textarea', 'Button'].map((name) => [
    name,
    { name, template: '<div><slot /></div>' }
  ])
)

async function deleteText(workspaceIds) {
  collection.list = workspaceIds.map((workspace_id, i) => ({
    target_collection_id: `tc-${i}`,
    workspace_id
  }))
  const wrapper = mount(DialogWorkspaceOp, {
    props: { action: null, workspace: WORKSPACE },
    global: { plugins: [PrimeVue], stubs }
  })
  // The dialog reads the workspace when its action changes, so set it after mount.
  await wrapper.setProps({ action: 'delete' })
  await flushPromises()
  return wrapper.text()
}

describe('DialogWorkspaceOp delete text', () => {
  it('counts the collections of the workspace alone', async () => {
    const text = await deleteText(['ws-1', null, 'ws-2', 'ws-1'])
    expect(text).toContain("delete the 'Winter' workspace?")
    expect(text).toContain(
      '2 target collections of this workspace will be deleted with it. Their compounds stay in Mascope.'
    )
  })

  it('says one collection in the singular', async () => {
    expect(await deleteText(['ws-1', null])).toContain(
      '1 target collection of this workspace will be deleted with it. Its compounds stay in Mascope.'
    )
  })

  it('says nothing of collections when the workspace has none', async () => {
    expect(await deleteText([null, 'ws-2'])).not.toContain('collection')
  })
})
