import { onBeforeUnmount, onMounted, shallowRef, watch } from 'vue'

import { api, errorMessage } from '@/lib/api'
import type { DashboardData, DashboardFilters } from '@/lib/dashboard'
import type { ApiEnvelope } from '@/lib/types'

export function useDashboard() {
  const data = shallowRef<DashboardData | null>(null)
  const loading = shallowRef(false)
  const error = shallowRef('')
  // 筛选条件既是查询入参也是加载触发点，改一次就重新拉一次。
  const filters = shallowRef<DashboardFilters>({ channel: '', sceneId: '', depth: '', anchorSessionId: '' })
  // 持有在途请求的取消句柄，新一轮加载时先掐掉上一轮。
  let controller: AbortController | null = null

  // 拉取看板数据：每次请求都带取消能力，保证慢响应不会覆盖新结果。
  async function load() {
    controller?.abort()
    const request = new AbortController()
    controller = request
    loading.value = true
    error.value = ''
    try {
      const value = filters.value
      // 空字符串转成 undefined，让后端忽略该项筛选。
      const response = await api.get<ApiEnvelope<DashboardData>>('/dashboard', { signal: request.signal, params: { channel: value.channel || undefined, scene_id: value.sceneId || undefined, depth: value.depth || undefined, anchor_session_id: value.anchorSessionId || undefined } })
      // 请求已被取消就不再写回，避免旧数据回流。
      if (!request.signal.aborted) data.value = response.data.data
    } catch (reason) {
      // 被取消的请求同样不报错。
      if (!request.signal.aborted) error.value = errorMessage(reason)
    } finally {
      // 只有自己仍是最新一次请求时才收掉加载态。
      if (controller === request) loading.value = false
    }
  }

  // 改维度筛选会让锚定的会话失效，顺手清掉分页锚点。
  function updateFilters(patch: Partial<DashboardFilters>) {
    filters.value = { ...filters.value, ...(('channel' in patch || 'sceneId' in patch || 'depth' in patch) ? { anchorSessionId: '' } : {}), ...patch }
  }
  // 一键恢复默认筛选，等于回到无筛选的看板。
  function resetFilters() { filters.value = { channel: '', sceneId: '', depth: '', anchorSessionId: '' } }
  // 筛选一变就重新拉取。
  watch(filters, load)
  onMounted(load)
  // 卸载时取消在途请求，避免回写到已销毁的组件。
  onBeforeUnmount(() => controller?.abort())
  return { data, loading, error, filters, load, updateFilters, resetFilters }
}
