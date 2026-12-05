import type { TrainingMessage, TrainingSession } from './types'

/** Prefer the server's canonical projection; fallback supports older servers/mocks. */
export function reportAnswerTurns(session: TrainingSession | null, messages: TrainingMessage[]) {
  // 服务端返回的规范化轮次，按回答消息 id 建索引
  const canonical = new Map(session?.answerTurns?.map(turn => [turn.answerMessageId, turn]) ?? [])
  // 按轮次收集提问消息
  const questions = new Map<number, TrainingMessage>()
  // 按轮次收集回答消息
  const answers = new Map<number, TrainingMessage>()
  // 遍历消息，按角色分派到问题表或回答表
  for (const message of messages) {
    // 根据说话人选择目标表，系统消息忽略
    const target = message.speaker === 'AI' ? questions : message.speaker === 'USER' ? answers : null
    // 同一轮次只保留最早的一条消息
    if (target && !target.has(message.roundNo)) target.set(message.roundNo, message)
  }
  // 文字面试的回答轮次从 1 开始，语音/视频从 0 开始
  const offset = session?.channel === 'TEXT' || !session?.channel ? 1 : 0
  // 按轮次升序输出，有规范结果时直接复用，否则按 offset 补配对
  return [...answers.values()].filter(answer => answer.roundNo >= 1).sort((a,b) => a.roundNo-b.roundNo).map(answer => canonical.get(answer.id) ?? ({
    roundNo: answer.roundNo,
    questionMessageId: questions.get(answer.roundNo-offset)?.id ?? '', answerMessageId: answer.id,
    question: questions.get(answer.roundNo-offset)?.content ?? '', answer: answer.content, flags: answer.flags,
  }))
}
