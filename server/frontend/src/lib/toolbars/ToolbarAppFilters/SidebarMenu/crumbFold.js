import { onMounted, ref, watch } from 'vue'

import { useResizeObserver } from '@vueuse/core'

import { foldCrumbs } from '@/lib/location/crumbs'

// The floor of a cut name in its own font size: about eight characters and
// the ellipsis.
const FLOOR_EM = 5.5

const px = (value) => parseFloat(value) || 0
const widthOf = (element) => element.getBoundingClientRect().width

/**
 * The widths foldCrumbs() decides on, read off the drawn breadcrumb. A folded
 * level stays in the DOM, hidden and out of the layout, and so does the name of
 * a workspace drawn as its icon: every level has its own width to read whatever
 * is folded now, and the answer does not depend on it.
 *
 * @param {HTMLElement} menu the breadcrumb: `.level` elements in a `.chain`,
 *   and what stands beside the chain
 * @returns {Object|null} null while it is not laid out
 */
export function measureCrumbs(menu) {
  const room = menu.clientWidth
  const levels = [...menu.querySelectorAll('.level')]
  if (!room || !levels.length) return null

  const gap = px(getComputedStyle(menu).columnGap)
  const taken = (elements) =>
    elements.reduce((sum, element) => {
      const width = widthOf(element)
      return width ? sum + width + gap : sum
    }, 0)

  const deepest = levels.at(-1).querySelector('.crumb')
  const label = deepest.querySelector('.p-button-label')
  const separator = menu.querySelector('.separator')
  return {
    // The last thing in the room has no gap after it.
    room: room + gap,
    fixed: taken([...menu.children].filter((child) => !child.classList.contains('chain'))),
    floor: FLOOR_EM * px(getComputedStyle(label).fontSize),
    // The deepest crumb always shows its name, so the rest of it is what any
    // crumb is without one.
    button: widthOf(deepest) - widthOf(label) + gap,
    separator: separator ? taken([separator]) : 0,
    levels: levels.map((element) => {
      const crumb = element.querySelector('.crumb')
      const name = crumb.querySelector('.p-button-label')
      const cap = px(getComputedStyle(name).maxWidth) || Infinity
      return {
        level: crumb.dataset.level,
        // scrollWidth is the whole of a cut name, rounded: never cut by it.
        name: Math.min(name.scrollWidth + 1, cap),
        beside: taken([...element.children].filter((child) => child !== crumb))
      }
    })
  }
}

/**
 * Fold the breadcrumb to the room its own element has: the sidebar open,
 * resized or a rail, the filter chips beside it and the window all change it.
 *
 * @param {import('vue').Ref<HTMLElement>} menu the breadcrumb
 * @param {import('vue').Ref<HTMLElement>} beside what follows the chain in it
 * @param {import('vue').Ref<Object[]>} crumbs the chain: measured again as it changes, which it
 *   does with the destination in front of it too
 * @param {Function} whole whether the deepest level keeps its name whole
 * @returns {{fold: import('vue').Ref<Object>, minWidth: Function}} fold, as
 *   foldCrumbs() gives it, and the least width of a level's crumb
 */
export function useCrumbFold(menu, beside, crumbs, whole) {
  const fold = ref({ icon: false, folded: [], names: {}, button: 0 })

  function update() {
    const sizes = menu.value && measureCrumbs(menu.value)
    if (!sizes) return
    const gap = px(getComputedStyle(menu.value).columnGap)
    fold.value = { ...foldCrumbs({ ...sizes, whole: whole() }), button: sizes.button - gap }
  }

  useResizeObserver([menu, beside], update)
  watch(crumbs, update, { flush: 'post' })
  onMounted(() => {
    update()
    // A name measured in the fallback font is another width.
    document.fonts?.ready.then(update)
  })

  const minWidth = (level) => {
    const name = fold.value.names[level]
    return name === undefined ? undefined : `${fold.value.button + name}px`
  }
  return { fold, minWidth }
}
