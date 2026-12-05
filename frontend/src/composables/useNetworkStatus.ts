import { onMounted, onUnmounted, readonly, shallowRef } from 'vue'

export function useNetworkStatus() {
  // 初值直接读浏览器的当前联网状态，避免首屏误报离线。
  const isOnline = shallowRef(navigator.onLine)

  // 浏览器派发 online 事件时翻回在线。
  function markOnline() {
    isOnline.value = true
  }

  // 浏览器派发 offline 事件时置为离线。
  function markOffline() {
    isOnline.value = false
  }

  // 组件挂载后订阅联网事件。
  onMounted(() => {
    window.addEventListener('online', markOnline)
    window.addEventListener('offline', markOffline)
  })

  // 卸载时解除监听，避免组件销毁后监听仍持有引用。
  onUnmounted(() => {
    window.removeEventListener('online', markOnline)
    window.removeEventListener('offline', markOffline)
  })

  return { isOnline: readonly(isOnline) }
}
