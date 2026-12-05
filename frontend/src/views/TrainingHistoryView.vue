<script setup lang="ts">
import { computed, onMounted, ref, shallowRef } from 'vue'
import { useRouter } from 'vue-router'

import SelectField from '@/components/ui/SelectField.vue'
import DeleteTrainingDialog from '@/components/training/DeleteTrainingDialog.vue'
import { api, errorMessage, MODEL_REQUEST_TIMEOUT_MS } from '@/lib/api'
import type { ApiEnvelope, TrainingSession } from '@/lib/types'

const router = useRouter()

// GET /training-sessions 列表项结构：场景、状态、渠道、录音地址与评分状态
interface HistoryItem {
  id: string
  sceneId: string
  sceneTitle: string
  status: 'ACTIVE' | 'FINISHED'
  channel?: 'TEXT' | 'VOICE' | 'VIDEO'
  recordingUrl?: string | null
  delivery?: { engine?: string } | null
  durationSeconds?: number | null
  currentRound: number
  maxRounds: number
  startedAt: string
  finishedAt: string | null
  overallScore: number | null
  evaluationDegraded: boolean
  archivedAt: string | null
}

// 回放弹层状态：null 表示关闭；channel 决定用 video 还是 audio 渲染
const replay = shallowRef<{ url: string; channel: string; title: string; sessionId: string } | null>(null)
// 录音关键点标记（取自会话详情 delivery.marks），点击可跳到对应时间点
const replayMarks = shallowRef<Array<{ text: string; start: number; end: number }>>([])
// 指向弹层里真实的 video/audio 元素：seek 需要 DOM 能力，故用 ref 而非 shallowRef
const replayMedia = ref<HTMLVideoElement | HTMLAudioElement | null>(null)
const replayError = shallowRef('')


// 打开回放：先用列表里的地址立刻渲染播放器，再异步补取关键点标记
async function openReplay(item: HistoryItem): Promise<void> {
  // 没有录像地址的记录不提供回放
  if (!item.recordingUrl) return
  replayError.value = ''
  replayMarks.value = []
  replay.value = { url: item.recordingUrl, channel: item.channel ?? 'VOICE', title: item.sceneTitle, sessionId: item.id }
  try {
    // GET /training-sessions/:id 只为取 delivery.marks，播放本身不依赖这个请求
    const detail = await api.get<ApiEnvelope<{ delivery?: { marks?: Array<{ text: string; start: number; end: number }> } }>>(
      `/training-sessions/${item.id}`,
    )
    replayMarks.value = detail.data.data.delivery?.marks ?? []
  // 详情失败不影响回放，只是没有关键点按钮
  } catch {
    replayMarks.value = []
  }
}

// 点标记跳到该秒数并尝试播放；自动播放被浏览器策略拦截时静默忽略
function seekTo(seconds: number): void {
  if (replayMedia.value) {
    // play() 的 Promise 在自动播放受限时会 reject，捕获掉以免抛出未处理异常
    replayMedia.value.currentTime = seconds
    void replayMedia.value.play().catch(() => undefined)
  }
}

// 当前模式下（正常或归档）的完整列表，内容由后端决定
const items = shallowRef<HistoryItem[]>([])
// 前端分页游标：每次「显示更多」加 10 条，不重复请求后端
const visibleCount = shallowRef(10)
// 实际渲染的前 N 条
const shownItems = computed(() => visibleItems.value.slice(0, visibleCount.value))
// 剩余条数，为 0 时隐藏「显示更多」
const remaining = computed(() => Math.max(0, visibleItems.value.length - visibleCount.value))
// 列表加载中标记，与错误横幅文案
const loading = shallowRef(true)
const error = shallowRef('')
// 搜索关键词与状态下拉选中值（中文即枚举值）
const query = shallowRef('')
const status = shallowRef('全部记录')
// 是否查看归档记录；由后端过滤，切换和刷新都直接重新请求
const archivedMode = shallowRef(false)
// 删除确认弹层状态：目标记录、请求中锁、失败原因
const deletingItem = shallowRef<HistoryItem | null>(null)
const deleting = shallowRef(false)
const deleteError = shallowRef('')
// 正在补生成评分的记录 id；空串表示空闲，非空时全局禁用评分按钮（互斥锁）
const scoringId = shallowRef('')
// 前端过滤：关键字命中标题/状态 + 状态等于当前筛选；是否归档已由后端决定
const visibleItems = computed(() => items.value.filter((item) => {
  const matchesQuery = `${item.sceneTitle} ${item.status}`.toLowerCase().includes(query.value.trim().toLowerCase())
  // 「全部记录」不参与状态过滤，其余两项按 ACTIVE/FINISHED 精确匹配
  const matchesStatus = status.value === '全部记录' || (status.value === '进行中' ? item.status === 'ACTIVE' : item.status === 'FINISHED')
  return matchesQuery && matchesStatus
}))

// 首次进入先拉默认（未归档）列表
onMounted(load)

// 拉取列表：archived 参数决定取正常集合还是归档集合
async function load(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const response = await api.get<ApiEnvelope<HistoryItem[]>>('/training-sessions', { params: { archived: archivedMode.value } })
    // 后端已按 archived 过滤，这里整表替换
    items.value = response.data.data
  // 失败只提示并保留旧数据，避免列表突然变空
  } catch (reason) {
    error.value = errorMessage(reason)
  } finally {
    // 无论成败都解除加载态
    loading.value = false
  }
}

// 归档/恢复：按当前 archivedAt 二选一打同一个接口，成功后重拉保证与服务端一致
async function toggleArchive(item: HistoryItem): Promise<void> {
  try {
    // POST /training-sessions/:id/archive 或 /restore，无需请求体
    await api.post(`/training-sessions/${item.id}/${item.archivedAt ? 'restore' : 'archive'}`)
    await load()
  } catch (reason) { error.value = errorMessage(reason) }
}

// 打开删除确认弹层：先清掉上一次的错误，再记录目标记录
function askDelete(item: HistoryItem): void {
  deleteError.value = ''
  deletingItem.value = item
}

// 确认彻底删除：后端删成功后从本地列表移除，避免整表重拉
async function confirmDelete(): Promise<void> {
  const item = deletingItem.value
  // 无目标或上一次删除还没回来时，忽略重复点击
  if (!item || deleting.value) return
  deleting.value = true
  deleteError.value = ''
  try {
    // DELETE /training-sessions/:id：后端级联删除消息、评分与录像文件
    await api.delete(`/training-sessions/${item.id}`)
    // 后端已成功，本地同步移除该条
    items.value = items.value.filter((candidate) => candidate.id !== item.id)
    // 关掉弹层
    deletingItem.value = null
  // 失败留在弹层内展示，方便用户重试或取消
  } catch (reason) {
    deleteError.value = errorMessage(reason)
  } finally {
    // 释放删除锁
    deleting.value = false
  }
}

// 继续训练：先查会话详情，按渠道决定进文字页还是语音/视频页
async function continueTraining(item: HistoryItem): Promise<void> {
  try {
    // 续练路由需要 channel/depth/delivery 等字段，列表项里不一定全，所以先查详情
    const current = (await api.get<ApiEnvelope<TrainingSession>>(`/training-sessions/${item.id}`)).data.data
    // 文字对练（或早期没有渠道字段的记录）按 id 直接进训练页
    if (current.channel === 'TEXT' || !current.channel) {
      await router.push(`/training/${item.id}`)
    } else {
      // 语音/视频页从 query 接管会话与场景参数；只有关联了计划任务时才带 planId/taskKey
      await router.push({ name: current.channel === 'VIDEO' ? 'video' : 'voice', query: { sessionId: item.id, sceneId: item.sceneId, depth: current.depth ?? 'STANDARD', duration: String(current.delivery?.plannedDurationMinutes ?? 10), ...(current.planId && current.taskKey ? { planId: current.planId, taskKey: current.taskKey } : {}) } })
    }
  // 详情拉取失败只提示，不跳转，避免带着残缺参数进训练页
  } catch (reason) { error.value = errorMessage(reason) }
}

// 补生成评分：结束后端会话并触发模型打分，成功后跳报告页
async function generateScore(item: HistoryItem): Promise<void> {
  // 全局互斥：一次只允许一个评分请求，防止并发打满模型通道
  if (scoringId.value) return
  // 记下当前记录 id，模板据此显示「正在评分…」并禁用所有评分按钮
  scoringId.value = item.id
  error.value = ''
  try {
    // POST /training-sessions/:id/finish?create_plan=true 会触发模型评分
    // 超时用模型专用上限，不能套默认请求超时，否则模型还在算就被掐断
    await api.post(
      `/training-sessions/${item.id}/finish`,
      null,
      { params: { create_plan: true }, timeout: MODEL_REQUEST_TIMEOUT_MS },
    )
    // 评分成功后才跳报告页，保证进去就能看到结果
    await router.push(`/report/${item.id}`)
  // 模型超时或失败都提示出来，不让按钮停在「正在评分」
  } catch (reason) {
    error.value = errorMessage(reason)
  } finally {
    // 无论成败释放互斥锁
    scoringId.value = ''
  }
}

// 导出全部报告为 CSV：Blob → 临时 a 标签 → 释放地址
async function exportReports(): Promise<void> {
  try {
    // GET /training-sessions/export，responseType=blob 才能拿到文件流
    const response = await api.get<Blob>('/training-sessions/export', { responseType: 'blob' })
    const url = URL.createObjectURL(response.data)
    const link = document.createElement('a')
    link.href = url
    // 固定文件名，由浏览器落到下载目录
    link.download = '面试训练报告.csv'
    link.click()
    // 释放临时地址，避免 Blob 常驻内存
    URL.revokeObjectURL(url)
  } catch (reason) {
    error.value = errorMessage(reason)
  }
}
</script>

<template>
  <div class="page history-page">
    <header class="page-heading">
      <div><p class="eyebrow">训练档案</p><h1 class="page-title">训练记录</h1><p class="page-lead">回看历史对话和评分报告。</p></div>
      <!-- 导出入口：列表为空时禁用 -->
      <button class="button secondary" type="button" :disabled="!items.length" @click="exportReports">导出报告</button>
    </header>
    <!-- 列表、归档、删除、评分等操作失败统一在这里提示 -->
    <div v-if="error" class="error-banner">{{ error }}</div>
    <!-- 工具条：搜索与筛选纯前端生效，刷新与归档切换会重新请求后端 -->
    <section class="history-tools">
      <!-- 关键字过滤：只在前端比对场景标题与状态文本 -->
      <input v-model="query" class="field" type="search" placeholder="搜索面试场景" aria-label="搜索面试场景">
      <!-- 状态下拉：把中文选项映射成 {value,label}，选中值写回 status -->
      <SelectField
        :model-value="status"
        :options="['全部记录', '进行中', '已完成'].map((item) => ({ value: item, label: item }))"
        aria-label="筛选训练状态"
        @update:model-value="status = $event"
      />
      <button class="text-refresh" type="button" @click="load">刷新</button>
      <!-- 归档视图开关：@change 直接重拉，由后端返回归档集合 -->
      <label class="archive-toggle"><input v-model="archivedMode" type="checkbox" @change="load"> 查看归档记录</label>
    </section>
    <!-- 加载占位，保持列表区域高度稳定 -->
    <div v-if="loading" class="panel skeleton history-loading" />
    <!-- 过滤后仍有记录：只渲染前 visibleCount 条 -->
    <div v-else-if="visibleItems.length" class="history-list">
      <article v-for="item in shownItems" :key="item.id" class="history-item panel">
        <div class="history-copy">
          <div class="history-meta">
            <!-- 渠道标签：视频面试 / 语音对练（本地 pipeline 引擎额外标注）/ 文字对练 -->
            <span class="tag" :class="{ voice: item.channel === 'VOICE', video: item.channel === 'VIDEO' }">{{ item.channel === 'VIDEO' ? '视频面试' : item.channel === 'VOICE' ? (item.delivery?.engine === 'pipeline' ? '语音对练 · 本地' : '语音对练') : '文字对练' }}</span>
            <span class="tag">{{ item.status === 'FINISHED' ? '已完成' : '进行中' }}</span>
            <span>{{ new Date(item.startedAt).toLocaleString('zh-CN') }}</span>
          </div>
          <h2>{{ item.sceneTitle }}</h2>
          <p>完成 {{ item.currentRound }} / {{ item.maxRounds }} 轮{{ item.durationSeconds ? ' · 通话 ' + Math.max(1, Math.round(item.durationSeconds / 60)) + ' 分钟' : '' }}{{ item.evaluationDegraded ? ' · 暂定评分' : '' }}{{ item.status === 'FINISHED' && item.overallScore === null ? ' · 未生成评分' : '' }}</p>
        </div>
        <!-- 有总分才显示，满分 100 -->
        <strong v-if="item.overallScore !== null" class="score">{{ item.overallScore }}<small> / 100</small></strong>
        <div class="history-actions">
          <!-- 有录像地址才给回放入口 -->
          <button v-if="item.recordingUrl" class="replay-link" type="button" @click="openReplay(item)">回放录音</button>
          <!-- 已有评分直接进报告页，优先于补生成按钮 -->
          <RouterLink v-if="item.overallScore !== null" class="button" :to="`/report/${item.id}`">查看评分报告 →</RouterLink>
          <!-- 已结束、或非文字渠道且已聊满 2 轮，才允许补生成评分；有请求在跑时统一禁用 -->
          <button
            v-else-if="item.status === 'FINISHED' || (item.channel && item.channel !== 'TEXT' && item.currentRound >= 2)"
            class="button"
            type="button"
            :disabled="Boolean(scoringId)"
            :title="scoringId === item.id ? '正在生成四维评分' : '为这场已结束的训练补生成评分报告'"
            @click="generateScore(item)"
          >{{ scoringId === item.id ? '正在评分…' : '生成评分 →' }}</button>
          <!-- 其余情况（进行中且还不足评分条件）走继续训练 -->
          <button v-else class="button" @click="continueTraining(item)">继续训练 →</button>
          <!-- 只有已完成的记录可归档或恢复 -->
          <button v-if="item.status === 'FINISHED'" class="archive-button" type="button" @click="toggleArchive(item)">{{ item.archivedAt ? '恢复记录' : '归档' }}</button>
          <!-- 彻底删除：先弹确认框，确认后才发 DELETE -->
          <button class="delete-button" type="button" :aria-label="`彻底删除${item.sceneTitle}训练记录`" @click="askDelete(item)">彻底删除</button>
        </div>
      </article>
      <!-- 前端分页：每次多显示 10 条 -->
      <button v-if="remaining" class="button secondary load-more" type="button" @click="visibleCount += 10">显示更多（还有 {{ remaining }} 条）</button>
    </div>
    <div v-else class="empty panel">没有符合条件的训练记录。完成一次面试模拟后，记录会显示在这里。</div>
    <!-- 删除确认弹层由子组件渲染，busy/error 由本页透传以保持单一状态源 -->
    <DeleteTrainingDialog
      v-if="deletingItem"
      :scene-title="deletingItem.sceneTitle"
      :current-round="deletingItem.currentRound"
      :max-rounds="deletingItem.maxRounds"
      :busy="deleting"
      :error="deleteError"
      @confirm="confirmDelete"
      @cancel="deletingItem = null"
    />
  </div>
  <!-- 回放弹层：点遮罩空白处关闭（@click.self 避免点播放器也关闭） -->
  <div v-if="replay" class="replay-mask" @click.self="replay = null">
    <div class="replay-box">
      <header>
        <strong>{{ replay.title }}</strong>
        <button type="button" class="close" @click="replay = null">×</button>
      </header>
      <!-- 视频面试用 video 渲染；文件被清理时播放报错，给出统一提示 -->
      <video
        v-if="replay.channel === 'VIDEO'"
        ref="replayMedia"
        :src="replay.url"
        controls
        autoplay
        @error="replayError = '这段录像已被清理，无法回放'"
      />
      <!-- 其余渠道用 audio 渲染，两者共用同一个 ref 供 seek 使用 -->
      <audio v-else ref="replayMedia" :src="replay.url" controls autoplay @error="replayError = '这段录音已被清理，无法回放'" />
      <!-- 关键点标记：序号补零 + 文案，点击跳到对应秒数 -->
      <div v-if="replayMarks.length" class="marks">
        <button v-for="(mark, index) in replayMarks" :key="index" type="button" @click="seekTo(mark.start)">
          {{ String(index + 1).padStart(2, '0') }} {{ mark.text }}
        </button>
      </div>
      <!-- 播放失败提示（录像过期已被清理） -->
      <p v-if="replayError" class="replay-error">{{ replayError }}</p>
      <p class="replay-hint">回放的是本次{{ replay.channel === 'VIDEO' ? '视频面试' : '语音对练' }}的原始录音，不对外分享。</p>
    </div>
  </div>
</template>

<style scoped>
.history-page { max-width: 1040px; }
.load-more { margin: 18px auto 0; display: flex; }
.history-tools { margin-bottom: 18px; display: grid; grid-template-columns: 1fr 190px auto; gap: 10px; }
.history-list { display: grid; gap: 12px; }
.history-item { padding: 22px 24px; display: grid; grid-template-columns: minmax(0, 1fr) auto auto; align-items: center; gap: 24px; }
.history-actions { display: flex; align-items: center; justify-content: flex-end; flex-wrap: wrap; gap: 12px; }
.history-meta { display: flex; align-items: center; gap: 12px; color: var(--ink-soft); font-size: 12px; }
.history-copy h2 { margin: 12px 0 5px; font: 700 22px/1.3 var(--font-ui); }
.history-copy p { margin: 0; color: var(--ink-soft); font-size: 13px; }
.score { color: var(--signal); font: 700 30px/1 var(--font-ui); white-space: nowrap; }
.score small { color: var(--ink-soft); font: 400 12px/1 sans-serif; }
.history-loading { min-height: 200px; }
.archive-toggle { display:flex; align-items:center; gap:8px; color:var(--ink-soft); font-size:12px; white-space:nowrap; }
.replay-link,.archive-button { border:0; background:transparent; color:var(--mint-dark); cursor:pointer; font-size:12px; font-weight:700; }
.delete-button { border: 0; background: transparent; color: var(--danger); cursor: pointer; font-size: 12px; font-weight: 700; }
.delete-button:hover { text-decoration: underline; }
.history-item { background:var(--glass); }
.score { background:none;color:var(--text);font-weight:500; }
.replay-link,.archive-button { color:var(--text-2); }
.delete-button { color:#cf9a92; }
.tag.voice { border-color: var(--accent); color: var(--accent-strong); }
.button.ghost { background: transparent; border: 1px solid var(--line); color: var(--text-2); }
.tag.video { border-color: #8a6bbf; color: #6b4fa0; }
.replay-mask { position: fixed; inset: 0; z-index: 60; display: grid; place-items: center; padding: 24px; background: rgba(20,16,13,.62); }
.replay-box { width: min(860px, 100%); max-height: 90vh; display: flex; flex-direction: column; padding: 18px; border-radius: 16px; background: var(--card); box-shadow: 0 30px 70px rgba(0,0,0,.35); }
.replay-box header { display: flex; align-items: center; justify-content: space-between; margin-bottom: 12px; }
.replay-box video { width: 100%; max-height: 64vh; border-radius: 10px; background: #12100e; object-fit: contain; }
.replay-box audio { width: 100%; border-radius: 10px; }
.replay-box .close { width: 30px; height: 30px; border: 0; border-radius: 50%; background: var(--bg-2); color: var(--text-2); font-size: 18px; cursor: pointer; }
.marks { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
.marks button { padding: 6px 12px; border: 1px solid var(--line); border-radius: 999px; background: var(--bg-2); color: var(--text-2); font-size: 12px; cursor: pointer; }
.marks button:hover { border-color: var(--accent); color: var(--accent-strong); }
.replay-hint { margin: 10px 0 0; color: var(--text-3); font-size: 12px; }
.replay-error { margin: 10px 0 0; color: #a4342a; font-size: 12px; }
</style>
<style scoped>
.history-page { max-width: 860px; }
.page-title { font-size: clamp(28px, 3vw, 36px); letter-spacing: -.02em; }
.page-lead { margin-top: 10px; font-size: 14px; }
.history-tools { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin: 20px 0 22px; }
.history-tools input { flex: 1 1 240px; }
.history-tools :deep(.select-trigger) { width: auto; min-width: 130px; }
.text-refresh { border: 0; background: transparent; color: var(--text-3); font-size: 13px; cursor: pointer; }
.history-item { padding: 18px 22px; border-radius: 14px; }
.history-meta { font-size: 12.5px; color: var(--text-3); gap: 10px; }
.history-item h2 { margin: 8px 0 4px; font-size: 18px; }
.history-item .history-copy p { margin: 0; color: var(--text-3); font-size: 13px; }
.history-item .score { font-size: 30px; font-weight: 500; }
.history-item .score small { font-size: 12px; color: var(--text-3); }
.history-actions { gap: 12px; }
.history-actions .button { padding: 8px 14px; font-size: 13px; }
.replay-link, .archive-button, .delete-button { font-size: 12.5px; color: var(--text-3); }
</style>
