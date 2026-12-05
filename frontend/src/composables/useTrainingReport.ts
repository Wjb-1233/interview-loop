import { shallowRef } from 'vue'
import { api, errorMessage } from '@/lib/api'
import type { ApiEnvelope, Evaluation, TrainingMessage, TrainingSession } from '@/lib/types'

// 报告页的数据入口：一次加载同时取「评分」(GET /evaluations/{sessionId}) 与「原始会话」(GET /training-sessions/{sessionId})。
// 两件事拆成两个请求是因为评分可能还没生成/需要重算，而会话消息必须能独立拿到用于对话回放。
// sessionId 传函数而不是字符串，方便页面拿到路由参数后再复用同一个实例。
export function useTrainingReport(sessionId: () => string) {
  const evaluation = shallowRef<Evaluation | null>(null)
  const messages = shallowRef<TrainingMessage[]>([])
  const session = shallowRef<TrainingSession | null>(null)
  const error = shallowRef('')
  const rescoring = shallowRef(false)

  // 先取评分（失败就抛，报告页没评分没有意义），会话详情的失败用 .catch(() => null) 吞掉：
  // 老场次或数据被清理时仍能显示评分，只是少了对话回放与录音时长。
  async function loadReport(): Promise<void> {
    const response = await api.get<ApiEnvelope<Evaluation>>(`/evaluations/${sessionId()}`)
    const sessionResponse = await api.get<ApiEnvelope<TrainingSession>>(`/training-sessions/${sessionId()}`).catch(() => null)
    if (sessionResponse) {
      session.value = sessionResponse.data.data
      messages.value = sessionResponse.data.data.messages
    }
    evaluation.value = response.data.data
  }

  // 「重新评分」：POST /evaluations/{sessionId}?force=true 丢弃缓存并重跑，然后整份重新加载。
  // rescoring 既是并发闸门（连点只跑一次）也是按钮 loading 状态；失败写进 error 由页面展示，不再抛出。
  async function rescore(): Promise<void> {
    if (rescoring.value) return
    rescoring.value = true
    error.value = ''
    try {
      await api.post(`/evaluations/${sessionId()}?force=true`)
      await loadReport()
    } catch (reason) { error.value = errorMessage(reason) }
    finally { rescoring.value = false }
  }
  return { evaluation, messages, session, error, rescoring, loadReport, rescore }
}
