<script setup>
// The upper-left pane: the open batch's samples. Workspaces, datasets and
// batches are the navigation sidebar's outline (lib/sidebar), not tables here.
import SampleTable from './SampleTable.vue'

import { useApp } from '@/stores'

const app = useApp()
</script>

<template>
  <SampleTable v-if="app.data.batch.focused" />
</template>
