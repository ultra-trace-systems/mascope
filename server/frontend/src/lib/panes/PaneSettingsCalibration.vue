<script setup>
import { computed } from 'vue'
import FloatLabel from 'primevue/floatlabel'
import InputText from 'primevue/inputtext'

import { BaseParamField } from '@/lib/base'
import {
  calibrationFields,
  calibrationFieldLabel,
  calibrationFieldValue
} from '@/lib/calibrationSettings'

const props = defineProps({
  // The sample the fit is made for: its instrument class decides the fields
  sample: { type: Object, default: null },
  // Its instrument defaults, which the read-only fields show
  defaults: { type: Object, default: null }
})

const mzCalibrationParams = defineModel('mzCalibrationParams')

const fields = computed(() => calibrationFields(props.sample))

function readOnlyText(field) {
  const value = calibrationFieldValue(field, mzCalibrationParams.value, props.defaults)
  return value === null || value === undefined ? '–' : String(value)
}

const fieldId = (field) => `calibration-${field.key}`
</script>

<template>
  <div class="calibration-fields">
    <template v-for="field in fields" :key="field.key">
      <fieldset
        v-if="field.readOnly"
        class="read-only-field"
        :data-testid="`calibration-read-only-${field.key}`"
        title="Set by the TOF calibration, not a setting of this fit"
      >
        <FloatLabel>
          <InputText :id="fieldId(field)" :value="readOnlyText(field)" readonly size="small" />
          <label :for="fieldId(field)">{{ calibrationFieldLabel(field) }}</label>
        </FloatLabel>
      </fieldset>
      <BaseParamField
        v-else
        :label="calibrationFieldLabel(field)"
        v-model:param="mzCalibrationParams[field.key]"
        :range="field.range"
        hideSlider
        :small="true"
      />
    </template>
  </div>
</template>

<style scoped>
.calibration-fields {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  column-gap: 1rem;
  row-gap: 0.3rem;
}

.calibration-fields > * {
  min-width: 0;
  max-width: 100%;
  margin-block: 0 !important;
  padding-block: 0 !important;
}

.calibration-fields :deep(fieldset) {
  width: 100%;
  margin: 0.2rem 0;
  gap: 0.5rem;
  justify-content: flex-start;
}

.calibration-fields :deep(.p-floatlabel) {
  width: 100%;
}

.calibration-fields :deep(.p-field),
.calibration-fields :deep(.field),
.calibration-fields :deep(.form-row),
.calibration-fields :deep(.param-field),
.calibration-fields :deep(.p-formgrid) {
  margin-block: 0 !important;
  padding-block: 0 !important;
}

.calibration-fields :deep(label) {
  margin-bottom: 0rem !important;
}

.calibration-fields :deep(.p-inputnumber),
.calibration-fields :deep(.p-inputnumber-input) {
  width: 100%;
}

.read-only-field {
  border: 0;
  padding: 0;
}

.read-only-field :deep(.p-inputtext) {
  width: 100%;
  color: var(--p-text-muted-color);
}

@media (max-width: 1050px) {
  .calibration-fields {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 520px) {
  .calibration-fields {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
