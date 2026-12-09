<script setup>
import { computed } from 'vue'

import Tag from 'primevue/tag'

import { matchEmphasised, matchSeverity } from '@/lib/matchCategories'

const props = defineProps({
  matchScore: {
    type: Number,
    default: null
  },
  matchCategory: {
    type: Number,
    default: 0
  },
  alarming: {
    type: Boolean,
    default: false
  },
  tooltip: {
    type: String
  },
  text: {
    type: Boolean,
    default: false
  },
  style: {
    type: String,
    default: 'font-size: var(--text-sm)'
  }
})

const formatter = new Intl.NumberFormat('en-US', {
  style: 'percent',
  minimumIntegerDigits: 2,
  minimumFractionDigits: 2,
  maximumFractionDigits: 2
})

const score = computed(() => {
  const notNull = props.matchScore !== null
  const notNaN = !Number.isNaN(props.matchScore)
  return notNull && notNaN ? formatter.format(props.matchScore) : null
})

// Probable green, possible amber, below neutral, all at full strength; a match
// of an alarming collection is drawn bold, the one emphasis there is
// (lib/matchCategories.js, which the help cards' legend also reads).
const severity = computed(() => matchSeverity(props.matchCategory))
const emphasised = computed(() => matchEmphasised(props.alarming))
</script>

<template>
  <Tag
    v-if="score"
    :key="score"
    v-tooltip.right="tooltip"
    :value="text ? `Match score: ${score}` : score"
    :severity="severity"
    :class="{ 'match-alarming': emphasised }"
    :style="style"
  />
</template>

<style scoped>
.match-alarming :deep(.p-tag-label),
.match-alarming.p-tag {
  font-weight: 700;
}
</style>
