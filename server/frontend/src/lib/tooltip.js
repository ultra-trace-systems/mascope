// PrimeVue's tooltip directive, with a tooltip that cannot outlive its text.
//
// Covers the behaviour of primevue 4.5.4 (primevue/tooltip/index.mjs). Its
// `updated` hook unbinds the target's hover events and, when the new value is
// empty, returns there. A show that `mouseenter` already queued (a timer,
// zero delay by default) is not cancelled: it then draws the old text, and no
// `mouseleave` handler is left to take it away. Any `v-tooltip` bound to
// `cond ? text : null` can leave such a tooltip on screen when `cond` turns
// false between the pointer entering and the show running, as a click on the
// element itself does.
//
// The wrapper runs the directive's own `updated`, then, when the value no
// longer gives a tooltip, calls the directive's `hide` on the target: it
// clears the timer, clears the pending-show flag the queued show checks, and
// removes a tooltip already drawn. Every other hook is the directive's own.
//
// On a PrimeVue upgrade, read the new `updated` hook: when it cancels a
// pending show for an empty value by itself, drop this module and register
// `primevue/tooltip` again in `main.js`.

import Tooltip from 'primevue/tooltip'

/**
 * Whether PrimeVue's tooltip binds anything for `value`: a non-empty string,
 * or an object whose `value` is a string with more than white space. These
 * are the cases its `updated` hook binds events for; for anything else it
 * returns with the events unbound.
 *
 * @param {unknown} value - the directive's bound value
 * @returns {boolean}
 */
export const givesTooltip = (value) => {
  if (typeof value === 'string') return value !== ''
  if (value && typeof value === 'object') {
    return typeof value.value === 'string' && value.value.trim() !== ''
  }
  return false
}

export const SafeTooltip = {
  ...Tooltip,
  updated(el, binding, vnode, prevVnode) {
    Tooltip.updated(el, binding, vnode, prevVnode)
    if (givesTooltip(binding.value)) return
    // The directive keeps one instance per element, named after it.
    const instance = el.$tooltip
    instance?.hide(instance.getTarget(el))
  }
}

export default SafeTooltip
