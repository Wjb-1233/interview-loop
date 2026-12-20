import { computed, onMounted, shallowRef } from 'vue'
import { api, errorMessage } from '@/lib/api'
import type { ApiEnvelope, TrainingSession } from '@/lib/types'

type Depth = 'STANDARD' | 'THREE_LAYER' | 'PRESSURE'

function validDepth(value: unknown): value is Depth {
  return value === 'STANDARD' || value === 'THREE_LAYER' || value === 'PRESSURE'
}

export function useInterviewDepth(sessionId: string, queryDepth: unknown) {
  const depth = shallowRef<Depth>(validDepth(queryDepth) ? queryDepth : 'STANDARD')
  const pending = shallowRef(Boolean(sessionId))
  const loaded = shallowRef(!sessionId)
  const locked = shallowRef(false)
  const depthError = shallowRef('')
  const depthBusy = computed(() => pending.value || !loaded.value)
  const depthDisabled = computed(() => depthBusy.value || locked.value)
  const path = '/training-sessions/' + encodeURIComponent(sessionId)

  // 已准备的会话以服务端为准，地址中的参数可能过期。
  async function loadDepth() {
    pending.value = true
    try {
      const { data: { data: session } } = await api.get<ApiEnvelope<TrainingSession>>(path)
      if (!validDepth(session.depth)) throw new Error('追问强度无效')
      depth.value = session.depth
      locked.value = session.conditionsEditable === false
      depthError.value = locked.value ? session.conditionsLockedReason || '本场追问强度已固定' : ''
      loaded.value = true
    } catch (reason) {
      depthError.value = '无法恢复面试设置，' + errorMessage(reason)
    } finally {
      pending.value = false
    }
  }
  onMounted(() => { if (sessionId) void loadDepth() })

  async function chooseDepth(next: Depth) {
    if (depthDisabled.value || next === depth.value) return
    pending.value = true
    depthError.value = ''
    try {
      if (sessionId) await api.patch(path + '/depth', { depth: next })
      depth.value = next
    } catch (reason) {
      depthError.value = errorMessage(reason)
    } finally {
      pending.value = false
    }
  }
  return { depth, depthBusy, depthDisabled, depthError, chooseDepth, loadDepth, loaded, pending }
}
