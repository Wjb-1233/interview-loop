import type { TrainingPlanTask } from './types'

// 计划任务主按钮的文案
export function taskActionLabel(task: TrainingPlanTask): string {
  // 微课任务：已开始则提示继续学习
  if (task.actionType === 'COURSE') {
    return task.learningProgress > 0 ? '继续学习微课' : '学习微课（3 个步骤）'
  }
  // 其余动作类型直接给出对应文案
  if (task.actionType === 'VOICE') return '用语音重答这一题'
  if (task.actionType === 'REPORT') return '回看本场复盘'
  if (task.actionType === 'TRAINING') return '进入专项场景对练'
  if (task.actionType === 'REWRITE') return '提交逐轮改写'
  return '按原条件复测'
}

// 把计划任务映射成路由跳转目标
export function taskRoute(planId: string, task: TrainingPlanTask) {
  // 公共查询参数：计划与任务标识；复测任务额外带上渠道与深度
  const query = { planId, taskKey: task.key, ...(task.actionType === 'RETEST' ? { channel: task.channel ?? 'TEXT', depth: task.depth ?? 'STANDARD' } : {}) }
  // 微课任务跳到计划内的微课页
  if (task.actionType === 'COURSE') {
    return { name: 'plan-lesson', query: { ...query, courseId: task.courseId ?? undefined } }
  }
  // 场景类任务进入场景页并带上场景 id
  if (task.actionType === 'SCENE') {
    return { name: 'scenes', query: { ...query, sceneId: task.sceneId ?? undefined } }
  }
  // 视频重答进入视频作答页
  if (task.actionType === 'VIDEO') {
    return { name: 'video', query: { ...query, sceneId: task.sceneId ?? undefined } }
  }
  if (task.actionType === 'VOICE') {
    return { name: 'voice', query: { ...query, sceneId: task.sceneId ?? undefined } }
  }
  // 复盘任务回到来源场次的报告页
  if (task.actionType === 'REPORT' && task.sourceSessionId) {
    return { name: 'report', params: { id: task.sourceSessionId } }
  }
  // 改写任务回到计划页并定位到改写区块
  if (task.actionType === 'REWRITE') return { name: 'training-plan', params: { id: planId }, hash: '#rewrite-task' }
  // 复习任务进入话术库
  if (task.actionType === 'REVIEW') {
    return { name: 'scripts' }
  }
  // 对练与复测都按场景进入场景页
  if (task.actionType === 'TRAINING' || task.actionType === 'RETEST') {
    return { name: 'scenes', query: { ...query, sceneId: task.sceneId ?? undefined } }
  }
  return null
}

// 计划任务在步骤列表中的标题
export function stepTitle(task: TrainingPlanTask): string {
  // 按动作类型给出步骤标题
  if (task.actionType === 'COURSE') return '专项练习 · 学习微课'
  if (task.actionType === 'SCENE') return '能力匹配 · 场景复练'
  if (task.actionType === 'VIDEO') return '本场之后 · 视频重答'
  if (task.actionType === 'VOICE') return '本场之后 · 语音重答'
  if (task.actionType === 'REPORT') return '本场之后 · 回看复盘'
  if (task.actionType === 'REWRITE') return '本场之后 · 话术改写'
  if (task.actionType === 'REVIEW') return '间隔复习 · 到期错题'
  if (task.actionType === 'TRAINING') return '专项练习 · 场景对练'
  return '同场景复测 · 前后对比'
}
