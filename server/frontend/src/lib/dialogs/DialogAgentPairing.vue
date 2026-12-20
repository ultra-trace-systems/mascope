<script setup>
import { ref, computed, watch } from 'vue'

import FloatLabel from 'primevue/floatlabel'
import Dialog from 'primevue/dialog'
import InputText from 'primevue/inputtext'
import Button from 'primevue/button'
import Message from 'primevue/message'

import { api } from '@/api'
import { getApiErrorMessage, needsMfaReauth } from '@/api/utils'
import { pairingStartedLabel } from '@/lib/devices'

import DialogMfaReauth from './DialogMfaReauth.vue'
import { useMfaReauth } from './useMfaReauth'

const SERVICE_LABELS = {
  'tof-agent': 'TOF Agent',
  'file-agent': 'File Agent',
  'export-agent': 'CSV Export Agent',
  'instrument-agent': 'Instrument Agent'
}

const visible = defineModel('visible')

// Two steps before the credential exists: the editor enters the code, the
// dialog reads the pending pairing and shows who is asking, and only then is
// Approve offered. Whoever started the pairing chose what the machine reports
// about itself; the address and the time are the server's own record.
const code = ref(null)
const busy = ref(false)
const error = ref(null)
// The pending pairing as read, and the code it was read with: Approve posts
// that code, so what is approved is what was shown.
const pending = ref(null)
const readCode = ref(null)
const approved = ref(null)
// Reading and approving both sit behind a recent second factor. The read is
// now the first call that can be refused that way, so the prompt usually
// opens there; runWithReauth replays whichever call was refused once a code
// is accepted.
const { reauthVisible, runWithReauth, onVerified } = useMfaReauth()

watch(visible, () => {
  code.value = null
  busy.value = false
  error.value = null
  pending.value = null
  readCode.value = null
  approved.value = null
  reauthVisible.value = false
})

// Codes look like ABC-123; accept letters/digits with optional dash
const invalidCode = computed(
  () => !code.value || code.value.replace(/[^a-zA-Z0-9]/g, '').length < 6
)

const serviceLabel = (name) => SERVICE_LABELS[name] || name

const reported = computed(() => [
  { label: 'Machine', value: pending.value?.machine_name },
  { label: 'Instrument', value: pending.value?.instrument },
  { label: 'Agent version', value: pending.value?.agent_version }
])

const seen = computed(() => [
  { label: 'Address', value: pending.value?.requested_from || 'unknown' },
  { label: 'Started', value: pairingStartedLabel(pending.value?.started_at) }
])

const showError = (fallback) => (e) => {
  error.value = getApiErrorMessage(e, fallback)
}
const showReadError = showError('Could not read the pairing.')
const showApprovalError = showError('Approval failed.')

// The dialog shows a refusal itself, so the request asks for no toast.
const INLINE = { errors: 'inline' }

const doRead = async () => {
  busy.value = true
  error.value = null
  const userCode = code.value
  try {
    const response = await api.http.get(
      `/auth/pairing/${encodeURIComponent(userCode.trim())}`,
      INLINE
    )
    pending.value = response?.data
    readCode.value = userCode
  } catch (e) {
    if (needsMfaReauth(e)) throw e
    showReadError(e)
  } finally {
    busy.value = false
  }
}

const doApprove = async () => {
  busy.value = true
  error.value = null
  try {
    const response = await api.http.post(
      '/auth/pairing/approve',
      { user_code: readCode.value },
      INLINE
    )
    approved.value = response?.data
  } catch (e) {
    if (needsMfaReauth(e)) throw e
    showApprovalError(e)
  } finally {
    busy.value = false
  }
}

const read = () => runWithReauth(doRead)
const approve = () => runWithReauth(doApprove)
const back = () => {
  pending.value = null
  readCode.value = null
  error.value = null
}
// The retry surfaces a refusal as an error rather than another prompt: the code
// was just accepted, so a second refusal is a real failure.
const onReauthVerified = onVerified(showError('The request failed.'))
</script>

<template>
  <Dialog v-model:visible="visible" header="Pair an agent" modal style="width: 440px">
    <section v-if="approved">
      <Message icon="pi pi-check-circle" severity="success">
        Paired {{ serviceLabel(approved.service_name)
        }}<template v-if="approved.machine_name"> on {{ approved.machine_name }}</template
        ><template v-if="approved.instrument">, watching {{ approved.instrument }}</template
        >. The agent will receive its token within a few seconds.
      </Message>
    </section>
    <section v-else-if="pending" class="pairing-request" data-testid="pairing-request">
      <p>
        <strong>{{ serviceLabel(pending.service_name) }}</strong> asks to pair. Check that this is
        the machine in front of you before you approve.
      </p>
      <h4>Reported by the machine itself</h4>
      <dl>
        <template v-for="field in reported" :key="field.label">
          <dt>{{ field.label }}</dt>
          <dd>{{ field.value || 'not reported' }}</dd>
        </template>
      </dl>
      <h4>Seen by the server</h4>
      <dl>
        <template v-for="field in seen" :key="field.label">
          <dt>{{ field.label }}</dt>
          <dd>{{ field.value }}</dd>
        </template>
      </dl>
      <p class="pairing-note">
        Approving creates an access token for the agent, without affecting existing tokens.
      </p>
    </section>
    <section v-else>
      <p>
        Enter the pairing code shown in the agent's console window. You will see what the machine
        reports about itself before you approve.
      </p>
      <FloatLabel style="margin-top: 1.5rem">
        <InputText
          id="pairing-code"
          v-model="code"
          fluid
          style="text-transform: uppercase"
          @keyup.enter="!invalidCode && !busy && read()"
        />
        <label for="pairing-code">Pairing code (e.g. ABC-123)</label>
      </FloatLabel>
    </section>
    <menu style="margin-top: 2rem">
      <Message v-if="error" icon="pi pi-exclamation-triangle" severity="secondary">
        {{ error }}
      </Message>
      <Button v-if="approved" label="Done" @click="visible = false" />
      <template v-else-if="pending">
        <Button label="Back" @click="back" severity="secondary" :disabled="busy" />
        <Button label="Cancel" @click="visible = false" severity="secondary" />
        <Button label="Approve" @click="approve" :loading="busy" />
      </template>
      <template v-else>
        <Button label="Cancel" @click="visible = false" severity="secondary" />
        <Button label="Continue" @click="read" :disabled="invalidCode" :loading="busy" />
      </template>
    </menu>
  </Dialog>
  <DialogMfaReauth v-model:visible="reauthVisible" @verified="onReauthVerified" />
</template>

<style scoped>
.pairing-request h4 {
  margin: 1.25rem 0 0.5rem;
}

.pairing-request dl {
  display: grid;
  grid-template-columns: 7.5rem 1fr;
  gap: 0.25rem 1rem;
  margin: 0;
}

.pairing-request dt {
  color: var(--p-text-muted-color);
}

.pairing-request dd {
  margin: 0;
  overflow-wrap: anywhere;
}

.pairing-note {
  margin-top: 1.25rem;
  color: var(--p-text-muted-color);
}
</style>
