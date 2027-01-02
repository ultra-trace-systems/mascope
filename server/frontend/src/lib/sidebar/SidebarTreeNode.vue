<script setup>
// One node of the sidebar's outline (docs/dev/frontend_design_system.md,
// section 9, "Tree node"): a caret where it has children, its icon and name,
// and at the row's end what the level shows (a batch's status, a count) and
// its actions. The node of the focused chain's deepest level is marked with
// the accent bar and weight 700, a focused level above it with the weight.
//
// A treeitem of the WAI-ARIA tree pattern, which the outline drives
// (SidebarOutline): the node itself takes the focus, one node of the tree at a
// time is a tab stop (`tabbable`), and the keys are the outline's. The caret
// and the name are for the pointer: a click on the caret opens the node, one
// on the name goes to it, and either focuses the node.
import { ref } from 'vue'

import BaseOverflowButton from '@/lib/base/BaseOverflowButton.vue'
import { menuEventAt } from '@/lib/menuEvent'

defineProps({
  // The node's key in the outline, which the outline's keys find it by.
  nodeKey: {
    type: String,
    required: true
  },
  // Whether the node is the tree's one tab stop.
  tabbable: {
    type: Boolean,
    default: false
  },
  // Levels below the outline's top, for the indent and `aria-level`.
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
  },
  // What the level's menu acts on, "batch Spring", for the name of the "..."
  // that opens it. A level with no menu (a month) has no button.
  menuSubject: {
    type: String,
    default: null
  },
  // Why that menu does not open now, or null.
  menuBlocked: {
    type: String,
    default: null
  }
})

const emit = defineEmits(['select', 'toggle', 'menu'])

// A right-click opens the level's menu under the pointer: the name's
// tooltip, up or about to show, would sit over the menu's first entries. The
// tooltip goes on the pointer leaving the name, and on nothing a right-click
// sends.
//
// The menu key and Shift+F10 send the contextmenu event to the focused node
// itself, at a point the browser picks, which on a node with children open
// can be far under its row: the menu opens under the row instead. A right
// click on the node's own row opens its menu; one anywhere else in it (a
// child's note) is left to go on up, as it did before the tree.
const item = ref()
const row = ref()
const name = ref()
const menu = (event) => {
  const own = event.target === item.value
  if (!own && !row.value?.contains(event.target)) return
  event.preventDefault()
  event.stopPropagation()
  name.value?.dispatchEvent(new MouseEvent('mouseleave'))
  if (!own) {
    emit('menu', event)
    return
  }
  const box = row.value.getBoundingClientRect()
  emit('menu', menuEventAt(box.left + 24, box.bottom))
}
</script>

<template>
  <li
    ref="item"
    role="treeitem"
    class="tree-node"
    :class="state ? `is-${state}` : null"
    :data-key="nodeKey"
    :tabindex="tabbable ? 0 : -1"
    :aria-label="fullLabel ?? label"
    :aria-level="depth + 1"
    :aria-expanded="expandable ? expanded : undefined"
    :aria-current="state === 'current' ? 'page' : state === 'chain' ? 'true' : undefined"
    @contextmenu="menu"
  >
    <div ref="row" class="node-row" :style="{ '--depth': depth }">
      <span
        :class="['caret', { toggles: expandable }]"
        aria-hidden="true"
        @click="expandable && $emit('toggle')"
      >
        <span
          v-if="expandable"
          :class="['pi', 'ph', expanded ? 'ph-caret-down' : 'ph-caret-right']"
        />
      </span>
      <div class="node-main" :class="{ 'end-yields': endYields }">
        <span class="name-cell">
          <span
            ref="name"
            class="name"
            v-tooltip.right="{
              value: tip ? `${fullLabel ?? label}\n${tip}` : (fullLabel ?? label),
              showDelay: 800
            }"
            @click="$emit('select')"
          >
            <span :class="['pi', 'ph', icon, 'node-icon']" aria-hidden="true" />
            <span class="node-label">{{ label }}</span>
          </span>
          <!-- Over the end of the name, not beside it: the row keeps its
               layout when the button shows, and a batch's status its place.
               The keys open the menu on the node (the menu key, Shift+F10),
               so the button is no tab stop of the tree. -->
          <BaseOverflowButton
            v-if="menuSubject"
            class="node-menu"
            :subject="menuSubject"
            :blocked="menuBlocked"
            :tabbable="false"
            @menu="(event) => $emit('menu', event)"
          />
        </span>
        <span v-if="$slots.end && endYields" class="node-end"><slot name="end" /></span>
      </div>
      <span v-if="$slots.actions" class="node-actions"><slot name="actions" /></span>
      <span v-if="$slots.end && !endYields" class="node-end"><slot name="end" /></span>
    </div>
    <ul v-if="expandable && expanded && $slots.default" role="group" class="node-children">
      <slot />
    </ul>
  </li>
</template>

<style scoped>
.tree-node {
  list-style: none;
  outline: none;
}

.node-children {
  margin: 0;
  padding: 0;
}

/* 16px per level, and the row's own 4px. */
.node-row {
  --row-ground: var(--sidebar-ground, var(--p-content-background));
  display: flex;
  align-items: center;
  gap: 0.3rem;
  min-height: 28px;
  padding: 0 var(--space-1) 0 calc(var(--depth) * 16px + var(--space-1));
  border-radius: 4px;
  font-size: var(--text-base);
}

.node-row:hover {
  --row-ground: var(--p-content-hover-background);
  background: var(--row-ground);
}

/* The deepest focused level: on the first surface, the accent bar inset at
   its left, at weight 700. A focused level above it takes the weight. */
.is-current > .node-row {
  --row-ground: var(--p-content-background);
  background: var(--row-ground);
  box-shadow: inset 3px 0 0 var(--p-primary-color);
}
.is-current > .node-row .name,
.is-chain > .node-row .name {
  font-weight: 700;
}

.caret.toggles,
.name {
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

.name-cell {
  position: relative;
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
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

/* The focus ring on the focused node's own row, not round its children. */
.tree-node:focus-visible > .node-row {
  outline: 2px solid var(--p-primary-color);
  outline-offset: -2px;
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
.tree-node:focus > .node-row .node-actions,
.is-current > .node-row .node-actions,
.is-chain > .node-row .node-actions {
  visibility: visible;
}

/* The "..." shows where the pointer or the focus is, on the row's own ground,
   so the name ends under it. */
.node-menu {
  --menu-button-size: 22px;
  position: absolute;
  top: 3px;
  right: 0;
  visibility: hidden;
  border-radius: 4px;
  background: var(--row-ground);
}
.node-row:hover .node-menu,
.node-row:focus-within .node-menu,
.tree-node:focus > .node-row .node-menu {
  visibility: visible;
}
</style>
