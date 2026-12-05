import { readonly, shallowRef } from 'vue'

import { api, errorMessage, MODEL_REQUEST_TIMEOUT_MS } from '@/lib/api'
import type { ApiEnvelope, Evaluation, TrainingMessage, TrainingSession } from '@/lib/types'

// 文本训练页的状态机：加载会话、逐轮发消息、结束出报告、重开一场。
// session 用 shallowRef + 整体替换（不逐字段 mutate），这样每轮都是新对象，模板必然重渲染，也便于对比前后快照。
export function useTrainingSession(sessionId: string) {
  const session = shallowRef<TrainingSession | null>(null)
  const sending = shallowRef(false)
  const error = shallowRef('')
  const liveFlags = shallowRef<string[]>([])
  const degraded = shallowRef(false)

  async function load(): Promise<void> {
    const response = await api.get<ApiEnvelope<TrainingSession>>(`/training-sessions/${sessionId}`)
    session.value = response.data.data
  }

  async function send(content: string, finishAfterReply = false): Promise<void> {
    // sending 是并发闸门：一轮没回来之前不允许再发，否则两次请求会在后端拿到同一个 currentRound。
    if (!session.value || sending.value) return
    error.value = ''
    liveFlags.value = []
    degraded.value = false
    sending.value = true
    const roundNo = session.value.currentRound + 1
    // 乐观更新：先本地插入「用户消息 + 占位 AI 消息」两条，让气泡立刻出现，
    // 再用临时 id（local-user-/local-ai-）在响应回来后原地替换成后端真消息。
    // 不先等接口是因为出题要几秒，空白等待会让用户以为没点成功。
    const userMessage: TrainingMessage = {
      id: `local-user-${Date.now()}`,
      roundNo,
      speaker: 'USER',
      content,
      flagged: false,
      flags: [],
      createdAt: new Date().toISOString(),
    }
    const aiMessage: TrainingMessage = {
      id: `local-ai-${Date.now()}`,
      roundNo,
      speaker: 'AI',
      content: '',
      flagged: false,
      flags: [],
      createdAt: new Date().toISOString(),
    }
    session.value = { ...session.value, messages: [...session.value.messages, userMessage, aiMessage] }
    try {
      const response = await api.post<ApiEnvelope<{
        roundNo: number; stage: string; flags: string[]; messageId: string
        content: string; finished: boolean; degraded: boolean
        questionTotal?: number; questionCovered?: number; coveredQuestionIndexes?: number[]
      // POST /training-sessions/{id}/messages/complete
      // 入参：content=本轮回答，finishAfterReply=这轮答完是否直接结束（最后一轮的「提交并出报告」）。
      // 返回：本轮轮次/阶段/表达提醒 flags/AI 追问内容/是否已结束/degraded(规则兜底)/题库覆盖进度。
      // 超时必须用 75s：这是纯大模型生成接口。
      }>>(`/training-sessions/${sessionId}/messages/complete`, { content, finishAfterReply }, { timeout: MODEL_REQUEST_TIMEOUT_MS })
      const turn = response.data.data
      liveFlags.value = turn.flags
      degraded.value = turn.degraded
      // 用后端返回的轮次、阶段、题库进度覆盖本地；conditionsEditable 一旦开答就置 false，
      // 因为岗位与题目已固化在后端（同一场次不能再改），并给出可以直接展示的锁定原因。
      if (session.value) session.value = {
        ...session.value,
        currentRound: turn.roundNo,
        stage: turn.stage,
        status: turn.finished ? 'FINISHED' : session.value.status,
        questionTotal: turn.questionTotal ?? session.value.questionTotal,
        questionCovered: turn.questionCovered ?? session.value.questionCovered,
        coveredQuestionIndexes: turn.coveredQuestionIndexes ?? session.value.coveredQuestionIndexes,
        conditionsEditable: turn.roundNo > 0 || turn.finished ? false : session.value.conditionsEditable,
        conditionsLockedReason: turn.finished ? '本场面试已结束，岗位和题目已固定；如需调整，请开始新的训练。'
          : turn.roundNo > 0 ? '已开始作答，岗位和题目已固定；如需调整，请开始新的训练。' : session.value.conditionsLockedReason,
        // 回填占位消息：给用户消息补上服务端轮次与表达提醒（flagged 只影响气泡样式，不进分数），
        // 把 AI 占位消息的临时 id 换成后端 messageId（报告页的跳转靠这个 id 定位）。
        messages: session.value.messages.map((message) => {
          if (message.id === userMessage.id) return { ...message, roundNo: turn.roundNo, flagged: turn.flags.length > 0, flags: turn.flags }
          if (message.id === aiMessage.id) return { ...message, id: turn.messageId, roundNo: turn.roundNo, content: turn.content }
          return message
        }),
      }
    } catch (reason) {
      error.value = errorMessage(reason)
      // 失败即回滚：乐观插入的两条气泡是伪造的，不能留在界面上冒充已提交。
      // 重新 load() 用服务端真状态覆盖；如果连 load 也失败，就保留现场让用户能复制自己的回答。
      try { await load() } catch { /* Preserve the visible draft if reconnection also fails. */ }
    } finally {
      sending.value = false
    }
  }

  // 结束本场并出评分：POST /training-sessions/{id}/finish?create_plan=true
  // create_plan=true 时后端顺带生成后续训练计划，所以同样是慢接口，用 MODEL_REQUEST_TIMEOUT_MS。
  async function finish(createPlan = true): Promise<Evaluation> {
    const response = await api.post<ApiEnvelope<Evaluation>>(
      `/training-sessions/${sessionId}/finish`,
      null,
      { params: { create_plan: createPlan }, timeout: MODEL_REQUEST_TIMEOUT_MS },
    )
    if (session.value) session.value = { ...session.value, status: 'FINISHED' }
    return response.data.data
  }

  // 同场景重开一场：POST /training-sessions/{id}/restart，返回新会话 id，
  // 页面拿它 router.replace 到新的训练路由（旧场次由后端按状态机处理，前端不复用旧数据）。
  async function restart(): Promise<string> {
    const response = await api.post<ApiEnvelope<TrainingSession>>(`/training-sessions/${sessionId}/restart`, null)
    return response.data.data.id
  }

  return { session: readonly(session), sending: readonly(sending), error: readonly(error), liveFlags: readonly(liveFlags), degraded: readonly(degraded), load, send, finish, restart }
}

