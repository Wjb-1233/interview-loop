import { inject, onBeforeUnmount, onMounted, readonly, shallowRef } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { api, authorizedFetch, errorMessage } from '@/lib/api'
import { activeTrainingAttemptKey } from '@/lib/activeTrainingAttempt'

// 训练会话的「离开即作废」闸门：只要用户不是明确结束训练，离开页面就要把后端场次 discard 掉，
// 避免留下一堆未完成的会话（列表里显示「进行中」，且占着录音与评分资源）。
// 三条退出路径都要覆盖：路由离开（含浏览器返回）、页面卸载（关标签/刷新）、退出登录。
/** A training attempt is temporary until the learner explicitly ends it. */
export function useInterviewExit(sessionId: () => string, retained: () => boolean, onError: (message: string) => void) {
  const controller = inject(activeTrainingAttemptKey)
  if (!controller) throw new Error('Training attempt controller must be provided by App')
  const leaving = shallowRef(false)
  let discarded = false
  let request: Promise<void> | null = null

  // 草稿是按会话 id 存在 localStorage 的（key 前缀 yanjie:draft:{sessionId}:），
  // 会话作废后这些草稿再也没机会被读回，倒序删除可以避免边删边改变索引导致漏删。
  function clearDrafts(id: string): void {
    try {
      const prefix = `yanjie:draft:${id}:`
      for (let index = localStorage.length - 1; index >= 0; index--) {
        const key = localStorage.key(index)
        if (key?.startsWith(prefix)) localStorage.removeItem(key)
      }
    } catch { /* Storage can be unavailable in private browsing. */ }
  }

  // 作废后端场次（POST /training-sessions/{id}/discard）。
  // 三重短路：没有 id（会话还没建好）、retained()（用户是去报告页等正常去向，要保留数据）、
  // discarded（已经作废过，幂等）。
  // request ??= 是单飞去重：路由离开与 pagehide 可能同时触发，只发一次请求，两边 await 同一个 Promise。
  async function discard(): Promise<void> {
    const id = sessionId()
    if (!id || retained() || discarded) return
    request ??= api.post(`/training-sessions/${id}/discard`).then(() => { discarded = true; clearDrafts(id) }).finally(() => { request = null })
    await request
  }

  // 关标签/刷新这条路径不能 await：pagehide 之后页面随时被销毁，普通 XHR 会被取消。
  // 所以用 authorizedFetch + keepalive 让浏览器把请求交出去，失败也无处可报，只能静默吞掉。
  function discardOnUnload(): void {
    const id = sessionId()
    if (!id || retained() || discarded) return
    clearDrafts(id)
    void authorizedFetch(`/training-sessions/${id}/discard`, { method: 'POST', keepalive: true }).catch(() => {})
  }

  // 交给 App 级 controller（activeTrainingAttemptKey）在「退出登录」时调用：
  // 清理失败就抛错并提示，让用户重试退出，而不是悄悄带着未完成的场次登出。
  async function cleanupBeforeLogout(): Promise<void> {
    try { await discard() }
    catch (reason) { onError(`退出清理未完成：${errorMessage(reason)}，请重试退出。`); throw reason }
  }

  // 路由守卫里同步等 discard 完成再放行：失败则返回 false 留在原页，
  // 否则用户以为走了，后端场次却还挂着。leaving 用于在等待期间禁用页面交互。
  onBeforeRouteLeave(async () => {
    leaving.value = true
    try {
      await discard()
      return true
    } catch (reason) {
      onError(`退出清理未完成：${errorMessage(reason)}，请重试退出。`)
      return false
    } finally {
      leaving.value = false
    }
  })
  // 两处兜底：onMounted 注册 pagehide（刷新/关标签），onBeforeUnmount 时再调一次 discardOnUnload，
  // 覆盖组件被 v-if 换掉但没有触发路由离开的情况；unregister 防止 controller 持有已卸载组件。
  const unregister = controller.register({ sessionId, retained, discard: cleanupBeforeLogout })
  onMounted(() => {
    window.addEventListener('pagehide', discardOnUnload)
  })
  onBeforeUnmount(() => {
    unregister()
    window.removeEventListener('pagehide', discardOnUnload)
    discardOnUnload()
  })
  return { leaving: readonly(leaving) }
}
