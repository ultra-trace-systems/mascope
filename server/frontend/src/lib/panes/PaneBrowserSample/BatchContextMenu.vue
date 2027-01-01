<script setup>
import { ref, onMounted } from 'vue'

import BaseContextMenu from '@/lib/base/BaseContextMenu.vue'
import { DialogBatchOp, DialogBatchRefresh, DialogCalibration } from '@/lib/dialogs'

import { useBatchContextMenu } from './stores'

const contextMenu = useBatchContextMenu()

const contextMenuRef = ref()
onMounted(() => {
  contextMenu.ref = contextMenuRef.value
})
</script>

<template>
  <BaseContextMenu ref="contextMenuRef" :model="contextMenu.entries" @hide="contextMenu.clear" />
  <DialogBatchOp v-model:action="contextMenu.dialog.op" :batch="contextMenu.row" />
  <DialogCalibration v-model:visible="contextMenu.dialog.calibration" :context="contextMenu.row" />
  <DialogBatchRefresh v-model:visible="contextMenu.dialog.refresh" :batch="contextMenu.row" />
</template>
