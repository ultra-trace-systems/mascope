<script setup>
import Button from 'primevue/button'

import { api } from '@/api'
import { useStale } from '@/lib/stale'
import { useUpdate } from '@/lib/update'

// The notice of a reconnect that did not reload the page, because a dialog was
// open or an upload was running. It cannot be dismissed: what the page shows
// stays out of date until the reload. It takes the place of BaseUpdateBanner,
// so it reloads the way that one does, onto a new build when there is one.
// It steps aside while the connection is down again: a reload then would lose
// the user's work and bring back nothing.
const { connected } = api
const stale = useStale()
const update = useUpdate()
</script>

<template>
  <div v-if="stale.flagged && connected" class="stale-banner" role="status">
    <span class="ph ph-warning" />
    <span class="text">Reconnected. What you see may be out of date.</span>
    <Button size="small" label="Reload" @click="update.reload()" />
  </div>
</template>

<style scoped>
.stale-banner {
  position: fixed;
  top: var(--space-3);
  left: 50%;
  transform: translateX(-50%);
  z-index: 9998;
  display: flex;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-2) var(--space-2) var(--space-2) var(--space-3);
  border-radius: 999px;
  background: var(--p-primary-color, #10b981);
  color: var(--p-primary-contrast-color, #fff);
  box-shadow: 0 4px 16px rgba(0, 0, 0, 0.2);
}
.stale-banner .text {
  font-size: var(--text-sm);
}
</style>
