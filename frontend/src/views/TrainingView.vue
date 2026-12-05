<script setup lang="ts">
import { computed, onMounted, shallowRef } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import DialoguePanel from '@/components/training/DialoguePanel.vue'
import { useTrainingSession } from '@/composables/useTrainingSession'
import { useInterviewExit } from '@/composables/useInterviewExit'
import { api, errorMessage } from '@/lib/api'

const route = useRoute()
const router = useRouter()
// 会话 id 直接来自路由参数，本页所有接口都挂在 /training-sessions/{id} 下
const sessionId = String(route.params.id)
// 会话状态机（加载/逐轮发送/结束/重开）交给 composable，本页只管编排 UI
const training = useTrainingSession(sessionId)
const jdInput = shallowRef('')
// JD 请求的并发锁，同时驱动按钮的"生成中…/处理中…"文案
const jdBusy = shallowRef(false)

// 提交目标岗位 JD：生成本场考察点。校验/锁全在前置判断里，任一条不满足直接不发请求
async function applyJd(): Promise<void> {
  const text = jdInput.value.trim()
  // 四个门：长度不足会浪费一次模型调用；conditionsEditable 是后端给的条件锁；sending 期间也不许改题目
  if (text.length < 20 || jdBusy.value || !conditionsEditable.value || training.sending.value) return
  jdBusy.value = true
  pageError.value = ''
  try {
    // POST /training-sessions/:id/jd，body { jd_text }；成功后清空输入并重载会话，拿到新的 questionPlan / questionTotal
    await api.post(`/training-sessions/${sessionId}/jd`, { jd_text: text })
    jdInput.value = ''
    await training.load()
  } catch (reason) {
    pageError.value = errorMessage(reason)
  } finally {
    jdBusy.value = false
  }
}

// 移除 JD：只允许在条件未锁死时执行，避免中途改变已出好的题
async function clearJd(): Promise<void> {
  if (!conditionsEditable.value || jdBusy.value || training.sending.value) return
  jdBusy.value = true
  try {
    // DELETE /training-sessions/:id/jd 无 body；成功后重新加载，让考察点与匹配度卡片回退
    await api.delete(`/training-sessions/${sessionId}/jd`)
    await training.load()
  } catch (reason) {
    pageError.value = errorMessage(reason)
  } finally {
    jdBusy.value = false
  }
}
const loading = shallowRef(true)
// 结束请求进行中：出报告是慢接口，期间要锁住发送与重复结束
const finishing = shallowRef(false)
const clearingResume = shallowRef(false)
const pageError = shallowRef('')
// 已发起结束：用于离开页面钩子的幂等判断和返回链接文案
const finishRequested = shallowRef(false)
// 输入方式由 query 决定，非 voice 一律按文字处理
const inputMode = shallowRef<'text' | 'voice'>(route.query.mode === 'voice' ? 'voice' : 'text')
// 计划上下文：优先用会话上的，缺失时回退到 query（直接带链接进入的场景）
const planId = computed(() => training.session.value?.planId ?? String(route.query.planId ?? ''))
const taskKey = computed(() => training.session.value?.taskKey ?? String(route.query.taskKey ?? ''))
// 迁移测评（用新题检验旧能力）与普通训练在出题、辅助、计划勾选上规则不同，先立一个开关
const isTransfer = computed(() => training.session.value?.assessmentContext?.purpose === 'TRANSFER')
// 条件锁：以后端下发的 conditionsEditable 为准；老接口没有该字段时按"进行中 + 尚未开始第一轮 + 非迁移"本地推断
const conditionsEditable = computed(() => training.session.value?.conditionsEditable
  ?? (training.session.value?.status === 'ACTIVE' && training.session.value.currentRound === 0 && !isTransfer.value))
// 锁定时给用户的解释文案，同样优先后端原因，其次本地兜底
const conditionsLockedReason = computed(() => training.session.value?.conditionsLockedReason
  || '本场岗位和题目已固定；如需调整，请开始新的训练。')
// 属于某条计划任务的场次：结束后由计划侧勾任务，所以本轮不额外生成新计划
const isPlanTask = computed(() => !isTransfer.value && Boolean(planId.value && taskKey.value))
// 提前结束可生成总结；计划任务达标仍要求至少 6 轮。
// 计划任务达标轮数下限：未达标也能提前结束看总结，但任务保持未完成
const planMinRounds = 6
// 还差几轮达标（已达标则恒为 0）
const roundsLeft = computed(() => Math.max(0, planMinRounds - (training.session.value?.currentRound ?? 0)))
// 后端阶段码翻成中文标签，未知阶段统一显示"训练进行中"
const stageLabel = computed(() => ({ OPENING: '情景开场', DISCOVERY: '深入追问', CHALLENGE: '情景应对', CLOSING: '沟通收尾' }[training.session.value?.stage ?? 'OPENING'] ?? '训练进行中'))

// 离开页面的收尾：会话已结束（本地标记或后端状态）就不再触发丢弃逻辑，避免重复调用
const { leaving } = useInterviewExit(() => sessionId, () => finishRequested.value || training.session.value?.status === 'FINISHED', message => { pageError.value = message })

// 首屏只加载会话详情；失败落到页面错误条，同时结束 skeleton
onMounted(async () => {
  try { await training.load() } catch (reason) { pageError.value = errorMessage(reason) }
  finally { loading.value = false }
})

// 结束并出报告：finishing 防重复点击，finishRequested 先置位以免离开钩子把本场当成"中途丢弃"
async function finish() {
  if (finishing.value) return
  finishing.value = true
  finishRequested.value = true
  pageError.value = ''
  try {
    // create_plan 参数取反：计划任务的场次不再新建计划，避免同一目标堆出重复计划
    await training.finish(!isPlanTask.value)
    // 报告页按会话 id 路由，成功后再跳，失败则留在当前页显示错误
    await router.push(`/report/${sessionId}`)
  } catch (reason) { pageError.value = errorMessage(reason) }
  finally { finishing.value = false }
}

// 发送一轮回答：composable 内部是乐观插入 + 并发闸门，这里只额外处理"最后一轮"的收尾
async function send(content: string) {
  await training.send(content)
  // 状态机衔接：后端在最后一轮把会话置为 FINISHED，但报告仍需显式调用 finish 才会生成
  if (training.session.value?.status === 'FINISHED') {
    await finish()
  }
}

// 同场景重开：拿到新会话 id 后用 replace 跳转，避免"返回"回到旧场次
async function restart() {
  try {
    const id = await training.restart()
    await router.push({ name: 'training', params: { id } })
  } catch (reason) { pageError.value = errorMessage(reason) }
}

// 清除本场简历文字：不可恢复，先二次确认；只解绑简历，不删已有对话
async function clearResume(): Promise<void> {
  if (!training.session.value?.resumeFilename || clearingResume.value) return
  if (!window.confirm('清除本次面试的简历文字？之后的提问将不再参考简历。已生成的对话仍保留，如需一并删除请到训练记录中彻底删除会话。')) return
  clearingResume.value = true
  pageError.value = ''
  try {
    // DELETE /training-sessions/:id/resume：成功重载会话，让简历条与后续提问提示同步消失
    await api.delete(`/training-sessions/${sessionId}/resume`)
    await training.load()
  } catch (reason) { pageError.value = errorMessage(reason) }
  finally { clearingResume.value = false }
}
</script>

<template>
  <div class="page training-page" :class="{ 'voice-page': inputMode === 'voice' }">
    <header class="training-heading">
      <div><p class="eyebrow">角色演练 · {{ stageLabel }}<span v-if="training.session.value?.mode === 'DRILL'" class="drill-tag">深挖模式</span></p><h1>{{ training.session.value?.sceneTitle || '情景训练' }}</h1></div>
      <div class="heading-actions">
        <button v-if="training.session.value?.status === 'FINISHED'" class="button secondary" type="button" @click="restart">{{ isTransfer ? '再做一组新题' : '同场景重新开始' }}</button>
        <RouterLink class="back" to="/scenes">{{ finishRequested ? '返回场景（保留本次总结）' : leaving ? '正在丢弃本次训练…' : '直接退出（不保留记录）' }}</RouterLink>
      </div>
    </header>
    <div v-if="isTransfer" class="plan-hint">新题迁移 · 本次两道新题，请独立作答。完成后查看应用情况，结果与原题分开记录。</div>
    <div v-if="isPlanTask" class="plan-hint">
      <template v-if="roundsLeft > 0">计划任务还差 {{ roundsLeft }} 轮达标。可以提前结束查看本次总结，未达标时任务保持未完成。</template>
      <template v-else>已满足计划的 {{ planMinRounds }} 轮要求，可以结束并自动勾掉这项任务。</template>
    </div>
    <!-- 场景设置折叠区：JD、考察点、简历都放在 details 内，展开才看到细节 -->
    <details class="setup">
      <summary>场景设置 <span>{{ inputMode === 'voice' ? '语音面试' : '文字面试' }}<template v-if="training.session.value?.questionTotal"> · 必问题 {{ training.session.value.questionCovered }}/{{ training.session.value.questionTotal }}</template></span></summary>
    <div class="mode-bar">
      <div><strong>训练方式</strong><span>{{ inputMode === 'voice' ? '说出回答，听面试官回应' : '键入回答，按自己的节奏思考' }}</span></div>
    </div>
    <div v-if="training.session.value" class="jd-bar">
      <template v-if="training.session.value.jdText">
        <div><strong>已按目标岗位出题</strong><span>{{ training.session.value.questionTotal }} 个考察点 · 来自岗位描述</span></div>
        <button v-if="conditionsEditable" type="button" :disabled="jdBusy || training.sending.value" @click="clearJd">{{ jdBusy ? '处理中…' : '移除 JD' }}</button>
      </template>
      <details v-else-if="conditionsEditable">
        <summary>粘贴目标岗位 JD（选填）· 面试官会按岗位考察点出题</summary>
        <textarea v-model="jdInput" class="field" rows="4" maxlength="4000" placeholder="把招聘网站上的岗位职责与要求粘贴进来，至少 20 字" />
        <div class="jd-actions">
          <span>{{ jdInput.trim().length }} / 4000</span>
          <button class="button" type="button" :disabled="jdBusy || training.sending.value || jdInput.trim().length < 20" @click="applyJd">{{ jdBusy ? '生成中…' : '生成考察计划' }}</button>
        </div>
      </details>
    </div>
    <p v-if="training.session.value && !conditionsEditable" class="model-notice">{{ conditionsLockedReason }}</p>
    <!-- JD/简历匹配度卡片；degraded 表示模型不可用，分数来自本地规则估算 -->
    <div v-if="training.session.value?.jobMatch" class="match-card">
      <header>
        <div class="score"><strong>{{ training.session.value.jobMatch.score }}</strong><span>/100 匹配度</span></div>
        <p v-if="training.session.value.jobMatch.degraded" class="degraded">规则估算（模型暂不可用）</p>
        <p v-else class="degraded">按 JD 与简历对比得出</p>
      </header>
      <div v-if="training.session.value.jobMatch.strengths.length" class="match-block">
        <strong>优势</strong>
        <ul><li v-for="item in training.session.value.jobMatch.strengths" :key="item">{{ item }}</li></ul>
      </div>
      <div v-if="training.session.value.jobMatch.gaps.length" class="match-block">
        <strong>缺口</strong>
        <ul class="gaps">
          <li v-for="gap in training.session.value.jobMatch.gaps" :key="gap.requirement">
            <b>{{ gap.requirement }}</b>
            <span>{{ gap.why }}</span>
            <em>{{ gap.drill }}</em>
          </li>
        </ul>
      </div>
      <div v-if="training.session.value.jobMatch.followUps.length" class="match-block">
        <strong>可能被追问</strong>
        <ul><li v-for="item in training.session.value.jobMatch.followUps" :key="item">{{ item }}</li></ul>
      </div>
    </div>

    <!-- 必问题清单：用 coveredQuestionIndexes 精确标已问过的题，缺失时退化为按数量截断 -->
    <div v-if="training.session.value && training.session.value.questionPlan?.length" class="plan-card">
      <details>
        <summary>本场必问题 · {{ training.session.value.questionPlan.length }} 个</summary>
        <ol class="plan-list">
          <li v-for="(item, index) in training.session.value.questionPlan" :key="index" :class="{ done: training.session.value.coveredQuestionIndexes?.includes(index) ?? index < training.session.value.questionCovered }">
            <span class="num">{{ String(index + 1).padStart(2, '0') }}</span>
            <span class="plan-text">{{ item.text }}</span>
            <span v-if="item.dimension" class="plan-tag">{{ item.dimension }}</span>
          </li>
        </ol>
      </details>
    </div>
    <div v-if="training.session.value && training.session.value.questionTotal" class="coverage-bar">
      <div>
        <strong>必问进度</strong>
        <span>{{ training.session.value.questionCovered }} / {{ training.session.value.questionTotal }} 个必问题已问到</span>
      </div>
      <i class="coverage-track"><b :style="{ width: `${Math.round((training.session.value.questionCovered / training.session.value.questionTotal) * 100)}%` }" /></i>
    </div>
    <div v-if="training.session.value?.resumeFilename" class="resume-bar">
      <div><strong>简历定制面试已开启</strong><span>{{ training.session.value.resumeFilename }} · 面试官会参考其中的真实项目和技术经历</span></div>
      <button type="button" :disabled="clearingResume" @click="clearResume">{{ clearingResume ? '清除中…' : '清除简历内容' }}</button>
    </div>
    <!-- 首题降级提示：模型不可用时用本地模板垫一题，后续轮次仍会重试大模型 -->
    <div v-if="training.session.value?.resumeOpeningDegraded" class="model-notice">首题由本地模板生成；请检查大模型配置。后续对话会继续尝试使用大模型结合简历追问。</div>
    </details>

    <!-- 页面级错误与 composable 内部错误合并展示，页面自己的优先 -->
    <div v-if="pageError || training.error.value" class="error-banner">{{ pageError || training.error.value }}</div>
    <div v-if="training.degraded.value" class="model-notice">本轮由本地教练模板接续。请确认模型服务状态；这轮内容仍可继续训练。</div>
    <div v-if="finishing" class="model-notice">正在生成四维评分，请稍候；报告通常比单轮对话需要更长时间。</div>
    <div v-if="loading" class="panel skeleton dialogue-loading" />
    <!-- 对话主体：sending 时把"结束中"也算进去，统一锁输入；finished 后只允许查看报告 -->
    <DialoguePanel
      v-else-if="training.session.value"
      :session-id="training.session.value.id"
      :messages="training.session.value.messages"
      :current-round="training.session.value.currentRound"
      :max-rounds="training.session.value.maxRounds"
      :stage="stageLabel"
      :sending="training.sending.value || finishing"
      :finished="training.session.value.status === 'FINISHED'"
      :flags="training.liveFlags.value"
      :started-at="training.session.value.startedAt"
      :input-mode="inputMode"
      :assistance-allowed="!isTransfer"
      @send="send"
      @report="finish"
    />
  </div>
</template>

<style scoped>
.training-page { max-width: 1080px; }
.model-notice { margin-bottom: 14px; padding: 11px 14px; border: 1px solid var(--border); border-radius: var(--radius-sm); background: var(--sky); color: var(--mint-dark); font-size: 13px; }
.drill-tag { margin-left: 8px; padding: 2px 9px; border-radius: 999px; background: rgba(107,79,160,.12); color: #6b4fa0; font-size: 11px; }
.training-heading { margin-bottom: 20px; padding: 27px 30px; display: flex; align-items: flex-end; justify-content: space-between; gap: 18px; border: 1px solid var(--line); border-radius:var(--radius); background:var(--card); }
.training-heading h1 { margin: 0; font: 700 clamp(26px, 3vw, 34px)/1.2 var(--font-ui); }
.training-subtitle { max-width: 550px; margin: 10px 0 0; color: var(--ink-soft); font-size: 13px; line-height: 1.7; }
.mode-bar { margin-bottom: 17px; padding: 12px 14px 12px 19px; display: flex; align-items: center; justify-content: space-between; gap: 14px; border: 1px solid var(--line); border-radius:var(--radius); background:var(--card); }
.plan-card { padding: 12px 20px; margin-bottom: 14px; border: 1px solid var(--border); border-radius: var(--radius); background: var(--card); }
.plan-card summary { color: var(--text-2); font-size: 12.5px; cursor: pointer; }
.plan-card summary:hover { color: var(--text); }
.plan-list { margin: 12px 0 0; padding: 0; list-style: none; display: grid; gap: 8px; }
.plan-list li { display: grid; grid-template-columns: 26px minmax(0,1fr) auto; align-items: baseline; gap: 12px; color: var(--text-2); font-size: 12.5px; line-height: 1.7; }
.plan-list li.done .plan-text { color: var(--text-3); text-decoration: line-through; text-decoration-thickness: 1px; }
.plan-list .num { color: var(--text-3); font-size: 11px; }
.plan-tag { padding: 2px 7px; border: 1px solid var(--border); border-radius: 4px; color: var(--text-3); font-size: 10.5px; }
.jd-bar { padding: 14px 20px; margin-bottom: 14px; border: 1px solid var(--border); border-radius: var(--radius); background: var(--card); }
.jd-bar strong { color: var(--text); font-size: 13px; font-weight: 500; }
.jd-bar span { margin-left: 10px; color: var(--text-3); font-size: 11.5px; }
.jd-bar > div:first-child { display: flex; align-items: baseline; justify-content: space-between; gap: 16px; }
.jd-bar summary { color: var(--text-2); font-size: 12.5px; cursor: pointer; }
.jd-bar summary:hover { color: var(--text); }
.jd-bar textarea { margin-top: 12px; resize: vertical; }
.jd-actions { display: flex; align-items: center; justify-content: space-between; margin-top: 10px; }
.jd-actions span { color: var(--text-3); font-size: 11px; }
.coverage-bar { display: flex; align-items: center; gap: 20px; padding: 14px 20px; margin-bottom: 14px; border: 1px solid var(--border); border-radius: var(--radius); background: var(--card); }
.coverage-bar strong { display: block; color: var(--text); font-size: 13px; font-weight: 500; }
.coverage-bar span { display: block; margin-top: 4px; color: var(--text-3); font-size: 11.5px; }
.coverage-bar > div { flex: none; }
.coverage-track { flex: 1; height: 2px; background: var(--track); }
.coverage-track b { display: block; height: 100%; background: var(--accent); transition: width .3s var(--ease); }
.resume-bar { margin-bottom: 17px; padding: 12px 16px; display: flex; justify-content: space-between; align-items: center; gap: 14px; border: 1px solid var(--border); border-radius:var(--radius); background: var(--sky); }
.resume-bar div { display: grid; gap: 3px; min-width: 0; }
.resume-bar strong { color: var(--mint-dark); font-size: 13px; }
.resume-bar span { overflow-wrap: anywhere; font-size: 12px; }
.resume-bar button { flex: none; border: 0; background: transparent; color: #9c3f33; cursor: pointer; font-size: 12px; font-weight: 800; }
.mode-bar > div:first-child { display: grid; gap: 3px; }
.mode-bar strong { color: var(--ink); font-size: 13px; }
.mode-bar span { color: var(--ink-soft); font-size: 12px; }
.mode-switch { display: flex; padding: 3px; border-radius:var(--radius); background: #edf4f0; }
.mode-switch button { min-height: 35px; padding: 0 15px; border: 0; border-radius:var(--radius-sm); background: transparent; color: var(--ink-soft); cursor: pointer; font-size: 12px; font-weight: 700; white-space: nowrap; }
.mode-switch button.active { background: var(--ink); color: white; box-shadow: 0 3px 10px rgba(16,37,43,.13); }
.back { color: var(--ink-soft); font-size: 13px; }
.back:hover { color: var(--mint-dark); }
.heading-actions { display: flex; align-items: center; gap: 14px; }
.dialogue-loading { min-height: 680px; }
.training-heading,.mode-bar { border-color:var(--border);background:var(--card);box-shadow:var(--shadow);backdrop-filter:none; }
.model-notice,.resume-bar { border-color:var(--border);background:var(--card);color:var(--text-2); }
.resume-bar strong { color:var(--text); }
.resume-bar button { color:#cf9a92; }
.mode-switch { border:1px solid var(--border);background:var(--bg-2); }
.mode-switch button.active { background:var(--overlay-3);color:var(--text);box-shadow:none; }

.match-card { margin: 14px 0; padding: 16px 18px; border: 1px solid var(--border); border-radius: 12px; background: var(--card); display: grid; gap: 12px; }
.match-card header { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; }
.match-card .score strong { font-size: 30px; font-weight: 750; }
.match-card .score span { margin-left: 6px; color: var(--text-3); font-size: 12px; }
.match-card .degraded { margin: 0; color: var(--text-3); font-size: 11.5px; }
.match-block strong { display: block; margin-bottom: 6px; color: var(--text-3); font-size: 11.5px; letter-spacing: .06em; }
.match-block ul { margin: 0; padding-left: 18px; color: var(--text-2); font-size: 12.5px; line-height: 1.8; }
.match-block .gaps li { margin-bottom: 6px; }
.match-block .gaps b { color: var(--text); font-weight: 600; }
.match-block .gaps span { margin-left: 6px; color: var(--text-2); }
.match-block .gaps em { display: block; color: var(--accent-strong); font-style: normal; font-size: 12px; }

.plan-hint {
  margin: 0 0 14px;
  padding: 10px 14px;
  border: 1px solid var(--border);
  border-left: 2px solid var(--accent);
  border-radius: 0 8px 8px 0;
  background: var(--bg-2);
  color: var(--text-2);
  font-size: 12.5px;
  line-height: 1.7;
}
</style>
<style scoped>
.training-heading { margin-bottom: 20px; }
.training-heading h1 { font-size: clamp(24px, 2.6vw, 30px); }
.setup { margin-bottom: 18px; border-top: 1px solid var(--divider); border-bottom: 1px solid var(--divider); }
.setup summary { display: flex; align-items: baseline; justify-content: space-between; gap: 16px; padding: 14px 0; color: var(--text-2); font-size: 13.5px; cursor: pointer; list-style: none; }
.setup summary::-webkit-details-marker { display: none; }
.setup summary span { color: var(--text-3); font-size: 12.5px; }
.setup[open] { padding-bottom: 8px; }
.setup :deep(.mode-bar), .setup :deep(.jd-bar) { margin: 0 0 10px; }
</style>
