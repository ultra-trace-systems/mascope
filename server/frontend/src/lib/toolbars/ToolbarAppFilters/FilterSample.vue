<script setup>
import { computed, inject } from 'vue'

import { useApp } from '@/stores'

// The sample selection as a filter of the open batch's views. It draws no chip
// of its own: the top bar's breadcrumb names the open sample, or counts the
// selected ones, and its batch crumb closes them (MAS-155). The selection
// still counts for "clear all", which closes it with the rest.
const app = useApp()

const active = computed(() => app.data.sample.selected.length > 0)

const register = inject('register-filter')
register({
  clear: () => app.data.sample.unfocus(),
  active
})
</script>

<template>
  <template v-if="false" />
</template>
