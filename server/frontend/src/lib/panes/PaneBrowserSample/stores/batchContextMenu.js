import { ref, reactive, computed } from 'vue'
import { defineStore } from 'pinia'

import { useConfirm } from 'primevue/useconfirm'

import { api } from '@/api'
import { useApp } from '@/stores'
import { useBatchDeleteDialog } from '@/lib/dialogs'
import { generateCopyName } from '@/api/utils'
import { batchInstruments, canCalibrateInstruments, canEditWorkspace } from '@/lib/permissions'
import { ROLES } from '@/lib/roles'

import { useSampleContextMenu } from './sampleContextMenu.js'
import { useCustomizerPopover } from './customizerPopover.js'
import { useClipboard } from './clipboard.js'
import { usePasteIntoNew } from './pasteIntoNew.js'

export const useBatchContextMenu = defineStore('browser.sample.batchCtxMenu', () => {
  const app = useApp()
  const confirm = useConfirm()

  // local deps
  const sampleContextMenu = useSampleContextMenu()
  const customizerPopover = useCustomizerPopover()
  const clipboard = useClipboard()
  const pasteIntoNew = usePasteIntoNew()

  // state
  const menu = ref()
  const row = ref()
  const selection = ref()
  const dialog = reactive({
    op: null,
    delete: useBatchDeleteDialog(),
    calibration: false,
    refresh: false
  })

  // actions
  // A row's event carries its batch. One whose `data` is null is a dataset's
  // empty space, its "+" in the sidebar's outline, where the menu offers the
  // pastes that make a batch; any other event, the breadcrumb's or the sample
  // table's empty space, is the open batch's.
  async function onClick(event) {
    const targetBatch =
      event?.data === null ? null : (event?.data ?? app.data.batch.focused ?? null)

    // Don't open context menu if target batch is processing
    if (targetBatch?.status === 'processing') {
      return
    }

    await clipboard.read()
    row.value = targetBatch
    if (row.value || pasteBatchValid.value || pasteSamplesNewValid.value) {
      show(event)
    } else {
      hide()
    }
  }
  function show(event) {
    sampleContextMenu.hide()
    customizerPopover.hide()
    menu.value?.show(event?.originalEvent ?? event)
  }
  function hide() {
    menu.value?.hide()
    row.value = null
  }
  function clear() {
    selection.value = null
  }

  const pasteSamplesValid = computed(
    () =>
      row.value !== null &&
      clipboard.samples !== null &&
      (clipboard.op === 'copy' ||
        (clipboard.op === 'cut' &&
          clipboard.samples.every(
            ({ sample_batch_id }) => sample_batch_id !== row.value?.sample_batch_id
          )))
  )

  // Samples belong in a batch; on the empty space of a dataset they are
  // offered a new batch to go into.
  const pasteSamplesNewValid = computed(() => row.value === null && pasteIntoNew.batchValid)

  // Moving a batch takes the editor role on both datasets' workspaces. A locked
  // batch, or one in a locked dataset, moves only for a global admin; nothing
  // moves into a locked dataset, and an ACQUISITION batch or dataset - filled
  // by the ingest - never takes part. As for the other checks here, an account
  // still loading counts as allowed and the backend decides.
  const canEdit = computed(() => canEditWorkspace(app.data.workspace.focused, app.auth.user))
  const isAdmin = computed(() => !app.auth.user || (app.auth.user.role_id ?? 0) >= ROLES.admin)
  // The row's own dataset: the sidebar's outline lists the batches of a
  // dataset that is not the focused one too.
  const rowDataset = computed(() =>
    app.data.dataset.list?.find(({ dataset_id }) => dataset_id === row.value?.dataset_id)
  )
  const cutValid = computed(
    () =>
      row.value != null &&
      row.value.sample_batch_type !== 'ACQUISITION' &&
      canEdit.value &&
      (isAdmin.value || (!row.value.locked && !rowDataset.value?.locked))
  )
  const pasteCutValid = computed(
    () =>
      row.value === null &&
      clipboard.op === 'cut' &&
      clipboard.batch !== null &&
      app.data.dataset.focusedId != null &&
      clipboard.batch.dataset_id !== app.data.dataset.focusedId &&
      app.data.dataset.focused?.dataset_type !== 'ACQUISITION' &&
      !app.data.dataset.focused?.locked &&
      !app.data.workspace.focused?.is_system &&
      canEdit.value
  )
  const pasteBatchValid = computed(
    () =>
      (row.value === null && clipboard.batch !== null && clipboard.op === 'copy') ||
      pasteCutValid.value
  )

  // The backend checks every instrument the batch draws on, so this does too.
  // The instruments come from the samples currently loaded for the batch; when
  // none are, the list is empty and the helper leaves the entry enabled rather
  // than hiding a capability it cannot rule out.
  const canCalibrate = computed(() =>
    canCalibrateInstruments(
      app.data.workspace.list,
      app.auth.user,
      batchInstruments(app.data.sample.list, row.value?.sample_batch_id)
    )
  )

  // context menu entries
  const entries = computed(() => [
    {
      label: 'Paste batch',
      icon: 'pi pi-clipboard',
      command: async () => {
        if (pasteBatchValid.value) {
          if (clipboard.op === 'copy') {
            await app.data.batch.copy({
              sample_batch_id: clipboard.batch.sample_batch_id,
              dataset_id: app.data.dataset.focusedId,
              sample_batch_name: generateCopyName(clipboard.batch.sample_batch_name),
              sample_batch_description: clipboard.batch.sample_batch_description
            })
          } else if (clipboard.op === 'cut') {
            await app.data.batch.move({
              sample_batch_id: clipboard.batch.sample_batch_id,
              dataset_id: app.data.dataset.focusedId
            })
            clipboard.clear()
          }
        }
      },
      visible: pasteBatchValid.value
    },
    {
      label: `Paste sample${clipboard.samples?.length > 1 ? 's' : ''}`,
      icon: 'pi pi-clipboard',
      visible: pasteSamplesValid.value,
      command: async () => {
        if (clipboard.samples.length > 0) {
          if (clipboard.op === 'copy') {
            await app.data.sample.copy({
              sample_item_ids: clipboard.samples.map((s) => s.sample_item_id),
              sample_batch_id: row.value.sample_batch_id
            })
          } else if (clipboard.op === 'cut') {
            await app.data.sample.move({
              sample_item_ids: clipboard.samples.map((s) => s.sample_item_id),
              sample_batch_id: row.value.sample_batch_id
            })
            clipboard.clear()
          }
        }
      }
    },
    {
      label: `Paste sample${clipboard.samples?.length > 1 ? 's' : ''} into a new batch`,
      icon: 'pi pi-clipboard',
      visible: pasteSamplesNewValid.value,
      command: () => pasteIntoNew.open({ dataset: false })
    },
    {
      separator: true,
      visible: pasteSamplesValid.value
    },
    {
      label: 'Edit batch',
      icon: 'pi pi-pen-to-square',
      command: () => {
        dialog.op = 'update'
      },
      visible: row.value !== null
    },
    {
      label: 'Edit batch targets',
      icon: 'pi pi-bullseye',
      command: () => {
        dialog.op = 'update_targets'
      },
      visible: row.value !== null
    },
    {
      // A batch made from a filter keeps it (`source_filter`), and takes in
      // the samples the filter has come to find since.
      label: 'Refresh from its filter',
      icon: 'pi ph ph-arrows-clockwise',
      command: () => {
        dialog.refresh = true
      },
      disabled: !canEdit.value || Boolean(row.value?.locked),
      visible: Boolean(row.value?.source_filter)
    },
    {
      label: 'Cut batch',
      icon: 'pi ph ph-scissors',
      command: () => {
        clipboard.cut(row.value)
      },
      visible: cutValid.value
    },
    {
      label: 'Copy batch',
      icon: 'pi pi-copy',
      command: () => {
        clipboard.copy(row.value)
      },
      visible: row.value !== null
    },
    {
      label: 'Delete batch',
      icon: 'pi pi-trash',
      command: () => dialog.delete(row.value),

      visible: row.value !== null
    },
    { separator: true, visible: row.value !== null },
    {
      label: `Download`,
      icon: 'pi pi-file-export',
      visible: row.value !== null,
      items: [
        {
          label: 'Batch data',

          icon: 'pi ph ph-table',
          command: async () => {
            await app.data.batch.exportSpreadsheet(row.value)
          },
          visible: row.value !== null
        },
        {
          // The server finds the batch's raw files itself: the sample table
          // may not hold every sample of the batch.
          label: 'Raw files',
          icon: 'pi ph ph-test-tube',
          command: () => {
            api.http.post(
              `/file/download/batch`,
              { sample_batch_id: row.value.sample_batch_id },
              {
                use: 'process',
                type: 'download_sample_files'
              }
            )
          },
          visible: row.value !== null
        },
        {
          label: 'Peak data',
          icon: 'pi pi-wave-pulse',
          command: () => {
            confirm.require({
              icon: 'pi pi-info-circle',
              header: 'Export batch peak data',
              message: `Export peak data for batch "${row.value.sample_batch_name}"?`,
              accept: () => {
                app.data.batch.exportPeaks(row.value)
              },
              acceptProps: {
                icon: 'pi pi-file-export',
                label: 'Export'
              },
              rejectProps: {
                icon: 'pi pi-times',
                label: 'Cancel',
                severity: 'secondary'
              }
            })
          },
          visible: row.value !== null
        }
      ]
    },
    {
      label: 'Process',
      icon: 'pi ph ph-hourglass-medium',
      visible: row.value !== null,
      items: [
        {
          label: `Recalibrate`,
          icon: 'pi ph ph-scales',
          command: () => {
            dialog.calibration = true
          },
          disabled: !canCalibrate.value,
          visible: row.value !== null
        },
        {
          label: `Refresh matches`,
          icon: 'pi ph ph-arrow-counter-clockwise',
          command: () => app.data.batch.rematch(row.value),
          visible: row.value !== null
        },
        {
          label: `Rematch`,
          icon: 'pi ph ph-list-magnifying-glass',
          command: async () => {
            await app.data.batch.rematch({
              sample_batch_id: row.value.sample_batch_id,
              full_remove: true,
              force: true
            })
          },
          visible: row.value !== null
        }
      ]
    }
  ])

  return {
    ref: menu,
    onClick,
    row,
    show,
    hide,
    selection,
    clear,
    entries,
    dialog
  }
})
