import { describe, it, expect, vi } from 'vitest'
import { shallowMount } from '@vue/test-utils'
import { reactive } from 'vue'

// The target collections a batch is made with: a workspace's own, and the
// global ones. Another workspace's are listed greyed out, after the rest.

const mocks = vi.hoisted(() => ({ app: null }))
vi.mock('@/api', () => ({ api: { http: { get: vi.fn(() => Promise.resolve({})) } } }))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/stores/data/modules/instrument', () => ({
  useInstrument: () => ({ typeOf: () => null })
}))

import PaneSelectTargets from '@/lib/dialogs/DialogBatchOp/PaneSelectTargets.vue'

const collection = (id, workspace_id) => ({
  target_collection_id: id,
  target_collection_name: id,
  target_collection_type: 'TARGETS',
  workspace_id
})

const scopes = (props = {}) => {
  mocks.app = reactive({
    data: {
      workspace: { focusedId: 'w1' },
      batch: { focused: null },
      target: {
        collection: {
          list: [collection('a', 'w1'), collection('b', 'w2'), collection('c', null)]
        }
      }
    }
  })
  const wrapper = shallowMount(PaneSelectTargets, {
    props: { mode: 'targets', selected: [], batch: { type: 'ANALYSIS' }, ...props },
    global: {
      renderStubDefaultSlot: true,
      directives: { tooltip: {} },
      stubs: { DataTable: { name: 'DataTable', props: ['value'], template: '<div />' } }
    }
  })
  return wrapper
    .findComponent({ name: 'DataTable' })
    .props('value')
    .map((c) => [c.target_collection_id, c._outOfScope])
}

describe('the collections in scope', () => {
  it("are the open workspace's, where the batch is made in it", () => {
    expect(scopes()).toEqual([
      ['a', false],
      ['c', false],
      ['b', true]
    ])
  })

  it('are those of the workspace the batch is made in, where that is another', () => {
    expect(scopes({ workspaceId: 'w2' })).toEqual([
      ['b', false],
      ['c', false],
      ['a', true]
    ])
  })
})
