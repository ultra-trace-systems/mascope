<script setup>
import { watch } from 'vue'

import ConfirmDialog from 'primevue/confirmdialog'
import Message from 'primevue/message'
import Panel from 'primevue/panel'
import ProgressSpinner from 'primevue/progressspinner'
import Toast from 'primevue/toast'
import { useToast } from 'primevue/usetoast'

import { api } from '@/api'
import { downloadFromNotification } from '@/lib/tempDownload'
import { toastFor } from '@/lib/toastTitles'
import { BaseBrandLogo, BaseLegalFooter } from '@/lib/base'
import BaseStaleBanner from '@/lib/base/BaseStaleBanner.vue'
import BaseUpdateBanner from '@/lib/base/BaseUpdateBanner.vue'
import { useApp } from '@/stores'
import { useLocation } from '@/lib/location'
import { useUpdate } from '@/lib/update'
import { createToaster } from '@/lib/toaster'
import {
  PaneLogin,
  PaneOwnerSignup,
  PanePasswordChangeRequired,
  PaneMfaEnrollmentRequired
} from '@/lib/panes'

const { connected } = api

// The overlay below stops the pointer; letting go of the focused field stops
// the keyboard too.
watch(connected, (up) => {
  if (!up) document.activeElement?.blur()
})

const app = useApp()
const toaster = createToaster(useToast())

// Instantiate the location store so it registers its shared-link import hook,
// which runs once the user authenticates.
useLocation()

// Watch for a newer frontend build shipped while the tab is open.
useUpdate().start()

// toaster; lives as long as the app
app.ui.notification.on('*', (notification) => {
  if (notification === null) return
  const { status } = notification
  if (status !== 'pending') {
    const toast = toastFor(notification)
    if (toast) toaster.show(toast)

    downloadFromNotification(notification)
  }
})
</script>

<template>
  <!-- Mandatory password change - authenticated, but held out of the app.
       Must come before the authenticated branch, being a refinement of it, and
       cannot be folded into the anonymous branch below: that one waits on
       requiresOwner, which is only ever resolved for an anonymous visitor. -->
  <div v-if="app.auth.mustChangePassword" class="center" style="min-height: 80vh">
    <Panel style="width: 500px">
      <BaseBrandLogo />
      <div style="margin-top: 2rem" />
      <PanePasswordChangeRequired />
    </Panel>
  </div>
  <!-- Mandatory enrolment - authenticated, past the password gate, but the
       deployment requires a second factor this account does not have yet.
       Ordered after the password branch, matching the server: an account owing
       both replaces its password first. -->
  <div v-else-if="app.auth.mustEnrollMfa" class="center" style="min-height: 80vh">
    <Panel style="width: 500px">
      <BaseBrandLogo />
      <div style="margin-top: 2rem" />
      <PaneMfaEnrollmentRequired />
    </Panel>
  </div>
  <!-- App Routes - Authenticated user -->
  <RouterView v-else-if="app.auth.user" />
  <!-- Login / Owner Setup Screen - No authenticated user  -->
  <div
    v-else-if="app.auth.user == false && app.auth.requiresOwner !== null"
    class="center"
    style="min-height: 80vh"
  >
    <Panel style="width: 500px">
      <BaseBrandLogo />
      <div style="margin-top: 2rem" />
      <PaneOwnerSignup v-if="app.auth.requiresOwner" />
      <PaneLogin v-else />
      <BaseLegalFooter />
    </Panel>
  </div>

  <!-- Loading - Checking authentication and registration status -->
  <div v-else class="col" style="min-height: 80vh; justify-content: center">
    <BaseBrandLogo />
    <ProgressSpinner />
    <strong>Identifying user...</strong>
  </div>
  <Toast
    position="bottom-right"
    v-if="!app.ui.notification.drawer"
    @close="toaster.released"
    @life-end="toaster.released"
  />
  <ConfirmDialog />
  <BaseUpdateBanner />
  <BaseStaleBanner />

  <!-- Disconnected - Cover the page and show an error message. Not PrimeVue's
       BlockUI: it takes its mask away from a timer that the end of its own fade
       can cancel, which leaves the page covered by an invisible mask after the
       reconnect. -->
  <template v-if="!connected">
    <div class="connection-overlay" />
    <div class="connection-message">
      <Message size="large" severity="error" icon="pi pi-times-circle"
        >No connection to the server</Message
      >
    </div>
  </template>
</template>

<style>
@import './style.css';

#loading {
  width: 100vw;
  height: 100vh;
  display: grid;
  place-items: center;
}
.col {
  gap: 5rem;
}
strong {
  opacity: 0.5;
}
/* Above every PrimeVue dialog and menu, which count up from about 1000 */
.connection-overlay {
  position: fixed;
  inset: 0;
  z-index: 9997;
  background: var(--p-mask-background);
}
.connection-message {
  position: fixed;
  top: 2rem;
  left: 50%;
  transform: translateX(-50%);
  z-index: 9999;
}
</style>
