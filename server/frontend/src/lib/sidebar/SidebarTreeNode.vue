<script setup>
// One node of the sidebar's outline (docs/dev/frontend_design_system.md,
// section 9, "Tree node"): a caret where it has children, its icon and name,
// and at the row's end what the level shows (a batch's status, a count) and
// its actions. The node of the focused chain's deepest level is marked with
// the accent bar and weight 700, a focused level above it with the weight.
//
// Not an ARIA tree: the outline is navigation, a list of buttons nested as
// the levels are, which the keyboard walks with Tab. The caret is a button of
// its own, so opening a node and going to it are two things.
defineProps({
  // Levels below the outline's top, for the indent.
  depth: {
    type: Number,
    default: 0
  },
  // A Phosphor icon class, `ph-folder`.
  icon: {
    type: String,
    required: true
  },
  label: {
    type: String,
    required: true
  },
  // 'current' for the deepest focused level, 'chain' for one above it.
  state: {
    type: String,
    default: null
  },
  expandable: {
    type: Boolean,
    default: false
  },
  expanded: {
    type: Boolean,
    default: false
  },
  // The record's description, under its full name in the name's tooltip:
  // a long name is cut short at the sidebar's width.
  tip: {
    type: String,
    default: null
  }
})

defineEmits(['select', 'toggle', 'menu'])
</script>

<template>
  <li class="tree-node" :class="state ? `is-${state}` : null">
    <div
      class="node-row"
      :style="{ '--depth': depth }"
      @contextmenu.prevent.stop="(event) => $emit('menu', event)"
    >
      <button
        v-if="expandable"
        type="button"
        class="caret"
        :aria-label="`${expanded ? 'Collapse' : 'Expand'} ${label}`"
        :aria-expanded="expanded"
        @click="$emit('toggle')"
      >
        <span :class="['pi', 'ph', expanded ? 'ph-caret-down' : 'ph-caret-right']" />
      </button>
      <span v-else class="caret" aria-hidden="true" />
      <button
        type="button"
        class="name"
        :aria-current="state === 'current' ? 'page' : undefined"
        v-tooltip.right="{ value: tip ? `${label}\n${tip}` : label, showDelay: 800 }"
        @click="$emit('select')"
      >
        <span :class="['pi', 'ph', icon, 'node-icon']" aria-hidden="true" />
        <span class="node-label">{{ label }}</span>
      </button>
      <span v-if="$slots.actions" class="node-actions"><slot name="actions" /></span>
      <span v-if="$slots.end" class="node-end"><slot name="end" /></span>
    </div>
    <ul v-if="expandable && expanded && $slots.default" class="node-children">
      <slot />
    </ul>
  </li>
</template>

<style scoped>
.tree-node {
  list-style: none;
}

.node-children {
  margin: 0;
  padding: 0;
}

/* 16px per level, and the row's own 4px. */
.node-row {
  display: flex;
  align-items: center;
  gap: 0.3rem;
  min-height: 28px;
  padding: 0 var(--space-1) 0 calc(var(--depth) * 16px + var(--space-1));
  border-radius: 4px;
  font-size: var(--text-base);
}

.node-row:hover {
  background: var(--p-content-hover-background);
}

/* The deepest focused level: on the first surface, the accent bar inset at
   its left, at weight 700. A focused level above it takes the weight. */
.is-current > .node-row {
  background: var(--p-content-background);
  box-shadow: inset 3px 0 0 var(--p-primary-color);
}
.is-current > .node-row .name,
.is-chain > .node-row .name {
  font-weight: 700;
}

.caret,
.name {
  border: none;
  background: none;
  color: inherit;
  font: inherit;
  padding: 0;
  cursor: pointer;
}

.caret {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 16px;
  color: var(--p-text-muted-color);
}
span.caret {
  cursor: default;
}

.name {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 0.3rem;
  text-align: left;
  min-height: 28px;
}

.node-icon {
  flex: 0 0 auto;
  color: var(--p-text-muted-color);
}

.node-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.caret:focus-visible,
.name:focus-visible {
  outline: 2px solid var(--p-primary-color);
  outline-offset: -2px;
  border-radius: 3px;
}

.node-end,
.node-actions {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
}

/* A node's actions show where the pointer or the focus is, and on the
   node of the focused chain. */
.node-actions {
  visibility: hidden;
}
.node-row:hover .node-actions,
.node-row:focus-within .node-actions,
.is-current > .node-row .node-actions,
.is-chain > .node-row .node-actions {
  visibility: visible;
}
</style>
