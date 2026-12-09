<script setup>
import { computed } from 'vue'

import Tag from 'primevue/tag'

import {
  ALARM_COLOR,
  ALARM_ICON,
  ALARM_TEXT,
  matchAlarm,
  matchSeverity
} from '@/lib/matchCategories'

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

// Probable green, possible amber, below neutral, all at full strength, alarm or
// not; an alarm is a mark of its own, a red siren on the chip, and only where the
// server flagged the match alarming (lib/matchCategories.js, which the help
// cards' legend also reads).
const severity = computed(() => matchSeverity(props.matchCategory))
const alarm = computed(() => matchAlarm(props.matchCategory, props.alarming))
const hover = computed(() =>
  alarm.value ? [ALARM_TEXT, props.tooltip].filter(Boolean).join('. ') : props.tooltip
)
</script>

<template>
  <Tag
    v-if="score"
    :key="score"
    v-tooltip.right="hover"
    :value="text ? `Match score: ${score}` : score"
    :severity="severity"
    :class="{ 'match-alarm': alarm }"
    :style="style"
  >
    <template v-if="alarm" #icon>
      <span
        :class="['pi', ALARM_ICON, 'match-alarm-icon']"
        :style="{ color: ALARM_COLOR }"
        role="img"
        aria-label="Alarm"
      />
    </template>
  </Tag>
</template>
