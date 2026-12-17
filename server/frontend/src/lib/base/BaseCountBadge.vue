<script setup>
// A count badge is a number (docs/dev/frontend_design_system.md, section 8):
// a pill in Plex Mono at the small size. Muted with a hairline border, unless
// it says something changed since the person looked, which fills it with the
// accent and the theme's contrast colour on it.
defineProps({
  value: {
    type: [Number, String],
    required: true
  },
  // Something changed since the person looked: new samples matching a batch's
  // filter, notifications not yet read.
  fresh: {
    type: Boolean,
    default: false
  },
  // What the number counts, for assistive technology ("3 batches").
  label: {
    type: String,
    default: null
  }
})
</script>

<template>
  <span class="count-badge" :class="{ fresh }" :aria-label="label ?? undefined">{{ value }}</span>
</template>

<style scoped>
.count-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 1.6em;
  padding: 0 0.4em;
  border-radius: 999px;
  border: 1px solid var(--p-content-border-color);
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  font-variant-numeric: tabular-nums;
  line-height: 1.45;
  color: var(--p-text-muted-color);
  white-space: nowrap;
}

.count-badge.fresh {
  border-color: transparent;
  background: var(--p-primary-color);
  color: var(--p-primary-contrast-color);
}
</style>
