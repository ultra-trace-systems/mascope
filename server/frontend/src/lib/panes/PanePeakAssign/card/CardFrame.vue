<script setup>
// The card's frame: its border, its ground and its type, one for the card of
// a sample's peak (PanePeakAssign) and of a batch peak (PaneBatchPeak). Its
// width is the container the sections fold their columns by.
</script>

<template>
  <section class="inspector"><slot /></section>
</template>

<style scoped>
/* The card's type: the app's three type tokens on :root
   (frontend_design_system.md section 1), under the names every section under
   card/ sets its sizes from, and nothing else. */
.inspector {
  --card-text-lg: var(--text-lg);
  --card-text-base: var(--text-base);
  --card-text-sm: var(--text-sm);
  container: card / inline-size;
  display: flex;
  flex-direction: column;
  gap: 0.7rem;
  width: 100%;
  padding: 0.9rem 1rem;
  border: 1px solid var(--p-content-border-color);
  border-radius: 8px;
  background: var(--p-content-background);
  font-size: var(--card-text-base);
}
</style>
