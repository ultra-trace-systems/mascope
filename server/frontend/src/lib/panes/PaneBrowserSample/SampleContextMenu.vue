<script setup>
import { ref, onMounted } from 'vue'

import BaseContextMenu from '@/lib/base/BaseContextMenu.vue'

import { useSampleContextMenu } from './stores'

const contextMenu = useSampleContextMenu()

const contextMenuRef = ref()
onMounted(() => {
  contextMenu.ref = contextMenuRef.value
})
</script>

<template>
  <BaseContextMenu ref="contextMenuRef" :model="contextMenu.entries" @hide="contextMenu.clear" />
</template>
