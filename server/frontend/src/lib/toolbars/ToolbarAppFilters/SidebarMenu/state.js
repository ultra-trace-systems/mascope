import { ref } from 'vue'
import { defineStore } from 'pinia'

// The drawer the navigation sidebar's foot opens: Notifications, Settings and
// About, one tab each.
export const useSidebarMenu = defineStore('menu.sidebar', () => {
  const open = ref(false)
  const tab = ref('notifications')

  return {
    open,
    tab
  }
})
