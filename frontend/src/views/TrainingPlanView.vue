<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, shallowRef, watch } from 'vue'
import { useRoute } from 'vue-router'

import PlanRewrite from '@/components/training/PlanRewrite.vue'
import PlanComparison from '@/components/training/PlanComparison.vue'
import TransferAssessmentPanel from '@/components/training/TransferAssessmentPanel.vue'
import { useTrainingPlan } from '@/composables/useTrainingPlan'
import { api } from '@/lib/api'
import { taskRoute } from '@/lib/planActions'
import type { ApiEnvelope, Evaluation, LessonVideoState, Scores, TrainingPlanTask, TrainingSession } from '@/lib/types'

const route = useRoute()
const trainingPlan = useTrainingPlan(String(route.params.id))

// 计划详情（含 tasks/progress/comparison/transfer）与所有写操作都来自 useTrainingPlan
const plan = computed(() => trainingPlan.plan.value)
const completedCount = computed(() => plan.value ? plan.value.tasks.filter((task) => task.completed).length : 0)

// 停工天数：只有"进行中且未完成"的计划才提示搁置太久，避免给已完成计划刷提示
const staleDays = computed(() => {
  const current = plan.value
  if (!current || current.status !== 'ACTIVE' || current.progress >= 100) return 0
  // 时间解析失败返回 0，模板用 staleDays >= 7 判断，0 等于不提示
  const created = new Date(current.createdAt).getTime()
  if (!created) return 0
  return Math.floor((Date.now() - created) / 86400000)
})
const totalCount = computed(() => plan.value?.tasks.length ?? 0)

// 维度中文名表：既用于展示，也用来把后端下发的 focusDimension 文案反查回评分字段
const labels: Record<keyof Scores, string> = { logic: '内容与逻辑', relevance: '贴合问题', correctness: '信息完整', concision: '表达干净' }
const baseline = shallowRef<Evaluation | null>(null)
const busyTask = shallowRef('')
const rewriteTask = computed(() => plan.value?.tasks.find((task) => task.actionType === 'REWRITE'))
// 提交"改写这句"任务的作答；错误由 composable 统一写进 plan 级提示，这里不再重复展示
async function submitRewrite(answer: string) {
  if (!rewriteTask.value) return
  try { await trainingPlan.complete(rewriteTask.value.key, answer) } catch { /* composable exposes the error */ }
}

// 手动确认复盘完成：busyTask 做全局互斥，同一时刻只允许一项在提交
async function completeReview(taskKey: string): Promise<void> {
  if (!plan.value || busyTask.value) return
  busyTask.value = taskKey
  try {
    await trainingPlan.complete(taskKey)
  } catch {
    // 错误已由 composable 写入 plan 级错误提示
  } finally {
    busyTask.value = ''
  }
}

// 复盘要做"原场次还原"：拿第一份带 sourceSessionId 的任务反查原始训练会话
const reviewSession = shallowRef<TrainingSession | null>(null)
const reviewSessionId = computed(() => plan.value?.tasks.find((task) => task.sourceSessionId)?.sourceSessionId ?? '')
// 由中文维度名反查 scores 字段名，才能取到该项的分数
const focusKey = computed(() => (Object.entries(labels) as Array<[keyof Scores, string]>)
  .find(([, label]) => label === plan.value?.focusDimension)?.[0])
const focusScore = computed(() => (focusKey.value && baseline.value ? baseline.value.scores[focusKey.value] : 0))

interface Round {
  roundNo: number
  question: string
  answer: string
  flags: readonly string[]
  problem: string
  advice: string
  reference: string
}
// 把会话消息流重组成"轮次"视图：AI 消息记作下一轮的提问，USER 消息成一轮回答
// 每轮的问题/建议再从评估结果的 suggestions、evidence 按 roundNo 里找，找不到就留空
const rounds = computed<Round[]>(() => {
  const session = reviewSession.value
  if (!session) return []
  const result: Round[] = []
  let question = ''
  for (const message of session.messages) {
    // AI 消息只更新"当前提问"，不产生轮次
    if (message.speaker === 'AI') { question = message.content; continue }
    if (message.speaker !== 'USER') continue
    // 同一轮的写法建议与证据可能只有其一，所以两处都取，后面按优先级兜底
    const suggestion = baseline.value?.suggestions.find((item) => item.roundNo === message.roundNo)
    const evidence = baseline.value?.evidence.find((item) => item.roundNo === message.roundNo)
    result.push({
      roundNo: message.roundNo,
      question,
      answer: message.content,
      flags: message.flags,
      problem: suggestion?.problem ?? evidence?.reason ?? '',
      advice: suggestion?.rewrite ?? evidence?.nextAction ?? '',
      reference: suggestion?.reference ?? '',
    })
  }
  return result
})

const annotatedCount = computed(() => rounds.value.filter((round) => round.problem || round.advice).length)
// 渠道决定下面显示哪套指标：语音看语速停顿，视频额外有镜头分析
const reviewChannel = computed(() => reviewSession.value?.channel ?? 'TEXT')
const channelLabel = computed(() => ({ TEXT: '文字面试', VOICE: '语音面试', VIDEO: '视频面试' })[reviewChannel.value] ?? '文字面试')
// delivery 是后端多态字段（不同渠道结构不同），先收敛成宽松 Record 再按需强转
const delivery = computed(() => (reviewSession.value?.delivery ?? {}) as Record<string, unknown>)
const vision = computed(() => (delivery.value.vision ?? null) as null | {
  available: boolean
  faceRatio?: number
  eyeContactRatio?: number
  headStability?: number
  brightness?: number
  tips?: string[]
  reason?: string
})
// 语音表达指标：非语音场次或后端没给 speechRate 时返回 null，模板据此整块隐藏
const deliveryStats = computed(() => {
  const stats = delivery.value as Record<string, unknown>
  if (reviewChannel.value !== 'VOICE' || stats.speechRate === undefined) return null
  return {
    speechRate: Math.round(Number(stats.speechRate ?? 0)),
    pauseCount: Number(stats.pauseCount ?? 0),
    longestPause: Number(stats.longestPause ?? 0),
    fillerTotal: Number(stats.fillerTotal ?? 0),
  }
})
const sceneTasks = computed(() =>
  (plan.value?.tasks ?? []).filter((task) => ['SCENE', 'VIDEO', 'VOICE', 'REWRITE', 'REPORT', 'REVIEW', 'TRAINING', 'RETEST'].includes(task.actionType)),
)

const courseTask = computed(() => plan.value?.tasks.find((task) => task.actionType === 'COURSE') ?? null)
const courseRoute = computed(() => (plan.value && courseTask.value ? taskRoute(plan.value.id, courseTask.value) : null))

// 微课视频在后端异步渲染：列表里跟着进度走，避免用户以为卡住了
const courseVideo = shallowRef<LessonVideoState | null>(null)
// 微课视频在后端异步渲染：PENDING/RUNNING 视为生成中，需要继续轮询
const courseVideoGenerating = computed(() => courseVideo.value?.status === 'PENDING' || courseVideo.value?.status === 'RUNNING')
const courseVideoPercent = computed(() => Math.max(0, Math.min(100, Math.round(courseVideo.value?.progress ?? 0))))
const courseVideoLabel = computed(() => (courseVideoGenerating.value
  ? '生成中 ' + courseVideoPercent.value + '%'
  : stateOf(courseTask.value).label + ' · ' + (courseTask.value?.learningProgress ?? 0) + '%'))

// 轮询句柄：整页只允许存在一个定时器，scheduleCoursePoll 每次都先清理再排下一次
let coursePollTimer: ReturnType<typeof setTimeout> | null = null
// 页面是否在前台：后台标签页降低轮询频率，省请求也省电
let pageVisible = true

function clearCoursePoll(): void {
  if (coursePollTimer) {
    clearTimeout(coursePollTimer)
    coursePollTimer = null
  }
}

// 排下一次轮询：生成结束就不再排；前台 3 秒一次，切到后台放宽到 10 秒
function scheduleCoursePoll(): void {
  clearCoursePoll()
  if (!courseVideoGenerating.value) return
  coursePollTimer = setTimeout(() => { void refreshCourseVideo() }, pageVisible ? 3000 : 10000)
}

// 拉一次微课视频生成状态（短超时，避免轮询请求堆积），无论成功失败都会重新排期
async function refreshCourseVideo(): Promise<void> {
  const current = plan.value
  const task = courseTask.value
  if (!current || !task) return
  try {
    // GET /training-plans/:id/lesson/video/state?task_key=... 返回渲染进度；8 秒超时，失败走下面的降级
    const response = await api.get<ApiEnvelope<LessonVideoState>>('/training-plans/' + current.id + '/lesson/video/state', {
      params: { task_key: task.key },
      timeout: 8000,
    })
    courseVideo.value = response.data.data
  } catch {
    // 进度是附加信息，取不到就回到普通文案
    courseVideo.value = null
  }
  scheduleCoursePoll()
}

// 标签页前后台切换时立刻重排轮询节奏（回到前台就恢复 3 秒）
function onPageVisibilityChange(): void {
  pageVisible = document.visibilityState === 'visible'
  if (courseVideoGenerating.value) scheduleCoursePoll()
}

// 首屏：记录初始可见性、挂上可见性监听、加载计划详情（微课轮询由 watch 在拿到任务后启动）
onMounted(() => {
  pageVisible = document.visibilityState === 'visible'
  document.addEventListener('visibilitychange', onPageVisibilityChange)
  void trainingPlan.load()
})
// 卸载必须清掉定时器与监听，否则组件已销毁仍在轮询
onBeforeUnmount(() => {
  clearCoursePoll()
  document.removeEventListener('visibilitychange', onPageVisibilityChange)
})

// 计划换了（或微课任务换了）就丢弃旧的视频进度并重新开始拉取
watch(() => courseTask.value?.key, () => {
  courseVideo.value = null
  clearCoursePoll()
  if (courseTask.value) void refreshCourseVideo()
})

// 复盘数据依赖原场次 id：先清空再拉，防止切换计划时短暂显示上一份评估
// immediate 让首次拿到 id 就立刻加载；两个请求串行，评估失败就不再拉会话
watch(reviewSessionId, async (sessionId) => {
  baseline.value = null
  reviewSession.value = null
  if (!sessionId) return
  try {
    // GET /evaluations/:sessionId 拿四维评分与逐轮建议；GET /training-sessions/:sessionId 拿原始对话
    baseline.value = (await api.get<ApiEnvelope<Evaluation>>(`/evaluations/${sessionId}`)).data.data
    reviewSession.value = (await api.get<ApiEnvelope<TrainingSession>>(`/training-sessions/${sessionId}`)).data.data
  } catch {
    // 复盘是补充信息，取不到不影响后续学习
  }
}, { immediate: true })

interface TaskState { label: string; tone: 'done' | 'doing' | 'todo' }

// 顺序锁：任务必须按顺序完成，只有前面全部 completed 的这一项才能开始
// 另外没有原场次时整条计划都没法继续（改写与复测都依赖原会话）
function canStart(task: TrainingPlanTask): boolean {
  if (!reviewSessionId.value) return false
  const tasks = plan.value?.tasks ?? []
  return tasks.slice(0, tasks.findIndex((item) => item.key === task.key)).every((item) => item.completed)
}

// 任务状态机：已完成 > 有学习进度即进行中 > 待完成
function stateOf(task: TrainingPlanTask | null): TaskState {
  if (!task) return { label: '', tone: 'todo' }
  if (task.completed) return { label: '已完成', tone: 'done' }
  if (task.learningProgress > 0) return { label: `进行中 ${task.learningProgress}%`, tone: 'doing' }
  return { label: '待完成', tone: 'todo' }
}
</script>

<template>
  <div class="page plan-page">
    <RouterLink class="back" to="/plans">← 返回能力提升</RouterLink>

    <div v-if="trainingPlan.error.value" class="error-banner">{{ trainingPlan.error.value }}</div>
    <div v-if="trainingPlan.loading.value" class="skeleton plan-loading" />

    <template v-else-if="plan">
      <header class="head">
        <p class="eyebrow">{{ plan.focusDimension }}</p>
        <h1>{{ plan.title }}</h1>
        <p class="meta">{{ completedCount }} / {{ totalCount }} 已完成 · {{ plan.progress }}%</p>
        <div class="bar"><i :style="{ width: `${plan.progress}%` }" /></div>
      </header>

      <!-- 搁置提醒与"原场次丢失"提示，后者说明为什么后面几项都点不动 -->
      <p v-if="staleDays >= 7" class="stale-note">这份计划放了 {{ staleDays }} 天还没走完，先做一项也好。</p>
      <p v-if="!reviewSessionId" class="stale-note" role="status">原训练记录已删除或未关联，无法继续改写和同条件复测。<RouterLink to="/scenes">完成一次新训练</RouterLink>后，可使用新生成的计划。</p>

      <!-- 任务清单：REPORT/REVIEW 是"确认已复盘"按钮，其余走 taskRoute 跳转 -->
      <section v-if="sceneTasks.length" class="block">
        <h2>接下来</h2>
        <ul class="todo">
          <li v-for="task in sceneTasks" :key="task.key">
            <span class="task-name">{{ task.task }}</span>
            <button
              v-if="['REPORT', 'REVIEW'].includes(task.actionType) && !task.completed"
              type="button"
              class="text-action"
              :disabled="busyTask === task.key || !canStart(task)"
              @click="completeReview(task.key)"
            >{{ busyTask === task.key ? '处理中…' : '确认已复盘' }}</button>
            <span v-else-if="!task.completed && !canStart(task)" class="muted">{{ reviewSessionId ? '先完成前一项' : '原训练记录不可用' }}</span>
            <RouterLink v-else-if="!task.completed" class="text-action" :to="taskRoute(plan.id, task) ?? { name: 'scenes' }">去做 →</RouterLink>
            <span v-else class="done">已完成</span>
          </li>
        </ul>
      </section>

      <!-- 改写练习：只喂本场评估的 suggestions，提交走 submitRewrite -->
      <PlanRewrite v-if="reviewSessionId && rewriteTask && !rewriteTask.completed" :task="rewriteTask" :suggestions="baseline?.suggestions ?? []" :busy="trainingPlan.submitting.value" @submit="submitRewrite" />
      <PlanComparison v-if="plan.comparison" :comparison="plan.comparison" />
      <TransferAssessmentPanel v-if="plan.transfer" :plan-id="plan.id" :transfer="plan.transfer" />
      <!-- 本场复盘：三块统计 → 语音/镜头指标 → 逐轮对照 -->
      <section v-if="baseline" class="block">
        <h2>本场复盘 <span class="sub">{{ channelLabel }}</span></h2>

        <div class="stats">
          <div><span>综合分</span><strong>{{ baseline.overallScore }}</strong></div>
          <div><span>最低项</span><strong>{{ plan.focusDimension }} · {{ focusScore }}/5</strong></div>
          <div><span>待优化</span><strong>{{ annotatedCount }} 轮</strong></div>
        </div>

        <div v-if="deliveryStats" class="inline-stats">
          <span>语速 {{ deliveryStats.speechRate }} 字/分</span>
          <span>停顿 {{ deliveryStats.pauseCount }} 次</span>
          <span>最长 {{ deliveryStats.longestPause }} 秒</span>
          <span>口头禅 {{ deliveryStats.fillerTotal }} 次</span>
        </div>

        <div v-if="reviewChannel === 'VIDEO' && vision" class="vision">
          <template v-if="vision.available">
            <div class="inline-stats">
              <span>出镜率 {{ Math.round((vision.faceRatio ?? 0) * 100) }}%</span>
              <span>看镜头 {{ Math.round((vision.eyeContactRatio ?? 0) * 100) }}%</span>
              <span>头部稳定 {{ Math.round((vision.headStability ?? 0) * 100) }}%</span>
            </div>
            <ul v-if="vision.tips?.length" class="tips"><li v-for="tip in vision.tips" :key="tip">{{ tip }}</li></ul>
          </template>
          <p v-else class="muted">{{ vision.reason || '这一场没有可用的镜头分析。' }}</p>
        </div>

        <p class="summary-text">{{ baseline.summary }}</p>
        <RouterLink class="report-link" :to="`/report/${reviewSessionId}`">查看完整评分报告 →</RouterLink>

        <div v-if="rounds.length" class="rounds">
          <article v-for="round in rounds" :key="round.roundNo" class="round">
            <p class="q">第 {{ round.roundNo }} 轮 · {{ round.question || '场景开场' }}</p>
            <p class="a">{{ round.answer }}</p>
            <div v-if="round.problem || round.advice" class="note">
              <p v-if="round.problem">{{ round.problem }}</p>
              <p v-if="round.advice" class="fix">改法：{{ round.advice }}</p>
              <p v-if="round.reference" class="ref">{{ round.reference }}</p>
            </div>
            <p v-if="round.flags.length" class="muted">表达提醒：{{ round.flags.join('、') }}</p>
          </article>
        </div>
      </section>

      <!-- 微课入口：文案随生成状态与学习进度变化 -->
      <section v-if="courseTask" class="block">
        <h2>微课</h2>
        <div class="course-row">
          <div class="course-copy">
            <strong>{{ courseTask.lesson?.title ?? '针对性视频课' }}</strong>
            <span>{{ courseVideoLabel }}</span>
          </div>
          <RouterLink v-if="courseRoute" class="text-action" :to="courseRoute ?? '/plans'">
            {{ courseTask.completed ? '回看 →' : courseTask.learningProgress > 0 ? '继续学习 →' : '开始学习 →' }}
          </RouterLink>
          <span v-else class="done">已完成</span>
        </div>
      </section>
    </template>
  </div>
</template>

<style scoped>
.plan-page { max-width: 760px; }
.back { display: inline-block; margin-bottom: 28px; color: var(--text-3); font-size: 13px; }
.back:hover { color: var(--text); }
.plan-loading { min-height: 320px; }

.head { padding-bottom: 22px; }
.head .eyebrow { margin: 0 0 10px; }
.head h1 { margin: 0; font-size: clamp(28px, 3.2vw, 36px); font-weight: 650; letter-spacing: -.02em; line-height: 1.25; color: var(--text); }
.head .meta { margin: 12px 0 0; color: var(--text-3); font-size: 13.5px; }
.head .bar { height: 3px; margin-top: 16px; border-radius: 999px; background: var(--track); overflow: hidden; }
.head .bar i { display: block; height: 100%; background: var(--accent); }

.stale-note { margin: 0 0 8px; color: var(--text-3); font-size: 13px; }

.block { margin-top: 40px; }
.block h2 { display: flex; align-items: baseline; gap: 10px; margin: 0 0 14px; font-size: 18px; font-weight: 600; color: var(--text); }
.block h2 .sub { font-size: 13px; font-weight: 400; color: var(--text-3); }

.todo { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--divider); }
.todo li { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 15px 0; border-bottom: 1px solid var(--divider); }
.task-name { font-size: 14.5px; color: var(--text-2); line-height: 1.6; }
.text-action { flex: none; border: 0; background: transparent; color: var(--text); font-size: 13.5px; cursor: pointer; padding: 0; text-decoration: none; }
.text-action:hover { color: var(--accent-strong); }
.done { flex: none; color: var(--text-3); font-size: 13px; }

.stats { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
.stats div { display: grid; gap: 6px; }
.stats span { color: var(--text-3); font-size: 12.5px; }
.stats strong { font-size: 24px; font-weight: 600; color: var(--text); font-variant-numeric: tabular-nums; }

.inline-stats { display: flex; flex-wrap: wrap; gap: 8px 18px; margin-top: 16px; color: var(--text-2); font-size: 13px; }
.vision { margin-top: 14px; }
.tips { margin: 10px 0 0; padding-left: 18px; color: var(--text-2); font-size: 13px; line-height: 1.8; display: grid; gap: 2px; }
.summary-text { margin: 20px 0 0; color: var(--text-2); font-size: 14px; line-height: 1.9; }
.report-link { display: inline-block; margin-top: 10px; color: var(--text-3); font-size: 13px; }
.report-link:hover { color: var(--accent-strong); }

.rounds { margin-top: 26px; display: grid; gap: 22px; }
.round { padding-top: 20px; border-top: 1px solid var(--divider); }
.round .q { margin: 0; color: var(--text-3); font-size: 12.5px; }
.round .a { margin: 6px 0 0; color: var(--text); font-size: 14.5px; line-height: 1.75; }
.round .note { margin-top: 10px; padding: 12px 14px; border-radius: 10px; background: var(--bg-2); display: grid; gap: 4px; }
.round .note p { margin: 0; color: var(--text-2); font-size: 13px; line-height: 1.7; }
.round .note .fix { color: var(--accent-strong); }
.round .note .ref { color: var(--text-3); }
.muted { color: var(--text-3); font-size: 12.5px; margin: 8px 0 0; }

.course-row { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 16px 0; border-top: 1px solid var(--divider); border-bottom: 1px solid var(--divider); }
.course-copy { display: grid; gap: 4px; min-width: 0; }
.course-copy strong { font-size: 15px; color: var(--text); }
.course-copy span { font-size: 12.5px; color: var(--text-3); }
</style>
