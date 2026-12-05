import { shallowRef } from 'vue'
import { api, MODEL_REQUEST_TIMEOUT_MS } from '@/lib/api'
import type { ApiEnvelope } from '@/lib/types'

// 一次提交的全部输入：turns 是前端本地对话快照，startMs/endMs 是每轮在录音里的时间片，
// 后端据此把音频切到轮次上（文本场次不带时间片）。
export interface InterviewSubmission {
  sceneId: string
  preparedSessionId: string
  turns: Array<{ question: string; answer: string; startMs?: number; endMs?: number }>
  engine: string
  channelHint: 'VOICE' | 'VIDEO'
  durationSeconds: number
  recording: Blob | null
}

// 语音/视频场的提交流程（两步，缺一不可）：
//  1) POST /voice/sessions（FormData：sceneId/preparedSessionId/turns/engine/channelHint/durationSeconds + audio|video）
//     -> 拿 id；
//  2) POST /training-sessions/{id}/finish -> 触发转写 + 评分，返回可直接跳报告页的 sessionId。
// 第一步成功后 uploadedSessionId 会保留，所以第二步失败重试时不会重复上传一份录音。
/** An uploaded answer set is reused when report generation must be retried. */
export function useInterviewSubmission() {
  // 三段状态机：notUploaded（可重试上传）-> uploaded（音频已落地，只差评分）-> reportReady（可跳报告）。
  // 页面靠它决定「重试」按钮是重传还是只重跑评分，也避免用户在评分中重复点击。
  const uploadedSessionId = shallowRef('')
  const submissionStage = shallowRef<'notUploaded' | 'uploaded' | 'reportReady'>('notUploaded')
  async function submitReport(input: InterviewSubmission): Promise<string> {
    if (!uploadedSessionId.value) {
      // 用 FormData 而不是 JSON：录音是二进制，后端 /voice/sessions 按 multipart 收；
      // turns 只能序列化成 JSON 字符串塞进一个表单字段，后端自己解析。
      const form = new FormData()
      form.append('sceneId', input.sceneId)
      form.append('preparedSessionId', input.preparedSessionId)
      form.append('turns', JSON.stringify(input.turns))
      form.append('engine', input.engine)
      form.append('channelHint', input.channelHint)
      form.append('durationSeconds', String(input.durationSeconds))
      // 字段名按通道二选一（video / audio），后端靠它决定走视频还是纯音频转写；文件名固定只为方便后端识别容器。
      if (input.recording) form.append(input.channelHint === 'VIDEO' ? 'video' : 'audio', input.recording, 'interview.webm')
      // 上传+转写是整条链路里最慢的一步（要传音频再排队转写），所以单独给 3 分钟，不走默认 30 秒；
      // 返回的 id 就是后续 /training-sessions/{id}/finish 要用的会话 id。
      const saved = await api.post<ApiEnvelope<{ id: string }>>('/voice/sessions', form, { timeout: 180000 })
      uploadedSessionId.value = saved.data.data.id
      submissionStage.value = 'uploaded'
    }
    // 第二步是同步触发大模型评分：耗时不可控，用 MODEL_REQUEST_TIMEOUT_MS（75s）而不是默认超时。
    // 走到这里说明上传已成功，所以即便超时也只需重试本接口，不会产生第二份录音。
    await api.post(`/training-sessions/${uploadedSessionId.value}/finish`, null, { timeout: MODEL_REQUEST_TIMEOUT_MS })
    submissionStage.value = 'reportReady'
    return uploadedSessionId.value
  }
  return { uploadedSessionId, submissionStage, submitReport }
}
