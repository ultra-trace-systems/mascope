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
import { ref } from 'vue'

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
  // The record's whole name, for the tooltip, where the label shortens it.
  fullLabel: {
    type: String,
    default: null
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
  },
  // Whether what the row ends in (a batch's status) gives way to the name
  // when both do not fit: it is left out rather than the name cut shorter.
  endYields: {
    type: Boolean,
    default: false
  }
})

const emit = defineEmits(['select', 'toggle', 'menu'])

// A right-click opens the level's menu under the pointer: the name's
// tooltip, up or about to show, would sit over the menu's first entries. The
// tooltip goes on the pointer leaving the name, and on nothing a right-click
// sends.
const name = ref()
const menu = (event) => {
  name.value?.dispatchEvent(new MouseEvent('mouseleave'))
  emit('menu', event)
}
</script>

<template>
  <li class="tree-node" :class="state ? `is-${state}` : null">
    <div class="node-row" :style="{ '--depth': depth }" @contextmenu.prevent.stop="menu">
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
      <div class="node-main" :class="{ 'end-yields': endYields }">
        <button
          ref="name"
          type="button"
          class="name"
          :aria-current="state === 'current' ? 'page' : undefined"
          v-tooltip.right="{
            value: tip ? `${fullLabel ?? label}\n${tip}` : (fullLabel ?? label),
            showDelay: 800
          }"
          @click="$emit('select')"
        >
          <span :class="['pi', 'ph', icon, 'node-icon']" aria-hidden="true" />
          <span class="node-label">{{ label }}</span>
        </button>
        <span v-if="$slots.end && endYields" class="node-end"><slot name="end" /></span>
      </div>
      <span v-if="$slots.actions" class="node-actions"><slot name="actions" /></span>
      <span v-if="$slots.end && !endYields" class="node-end"><slot name="end" /></span>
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

/* The name and, where it yields, what the row ends in. That end wraps to a
   second line, out of sight, when the whole name and it do not fit on one:
   it is all there or not at all, and the name takes the room. Clipped, not
   hidden: a box that hides its overflow still scrolls, and a focus on the
   wrapped end would scroll the name out of the row for good. */
.node-main {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  align-items: center;
}
.node-main.end-yields {
  flex-wrap: wrap;
  align-content: flex-start;
  column-gap: 0.3rem;
  height: 28px;
  overflow: clip;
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
