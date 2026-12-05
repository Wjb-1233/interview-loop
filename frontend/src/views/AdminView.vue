<script setup lang="ts">
import { computed, onMounted, shallowRef } from 'vue'

import AdminCoursesPanel from '@/components/admin/AdminCoursesPanel.vue'
import AdminMetricsPanel from '@/components/admin/AdminMetricsPanel.vue'
import AdminTasksPanel from '@/components/admin/AdminTasksPanel.vue'
import AdminScenesPanel from '@/components/admin/AdminScenesPanel.vue'
import AdminSessionsPanel from '@/components/admin/AdminSessionsPanel.vue'
import AdminUsersPanel from '@/components/admin/AdminUsersPanel.vue'
import MiniBarChart from '@/components/admin/MiniBarChart.vue'
import MiniDonut from '@/components/admin/MiniDonut.vue'
import LearnerReportPanel from '@/components/admin/LearnerReportPanel.vue'
import { api, errorMessage } from '@/lib/api'
import type { AdminCourseRecord, AdminLearnerRow, AdminSceneRecord, AdminUserRecord, ApiEnvelope } from '@/lib/types'

// GET /admin/overview：账号、场景、微课、会话的计数与平均分
interface Overview { users: number; activeUsers: number; scenes: number; activeScenes: number; courses: number; activeCourses: number; sessions: number; averageScore: number }
// GET /admin/learners/:id/report 的返回结构，原样透传给 LearnerReportPanel
interface LearnerReport { learner: { id: string; name: string; email: string; active: boolean; bio?: string; avatar?: string | null; createdAt?: string | null }; trainingCount: number; evaluationCount: number; averageScore: number; dimensions: Record<string, number>; weakestDimension: string | null; styleTags: string[]; trends: Array<{ date: string; score: number; dimensions: Record<string, number> }> }
// 管理台分页签枚举；tab 决定下方渲染哪个面板，数据在 load 时已一次拉齐
type Tab = 'users' | 'scenes' | 'courses' | 'sessions' | 'coverage' | 'tasks' | 'metrics'
// 题目覆盖明细：单场景的题库量、训练次数与已覆盖题量
interface CoverageItem { sceneId: string; title: string; category: string; questions: number; sessions: number; coveredSessions: number }
// 覆盖汇总：场景总数 + 从未训练数 + 明细
interface Coverage { totalScenes: number; scenesWithBank: number; scenesWithoutBank: number; totalQuestions: number; neverTrained: number; items: CoverageItem[] }
// 录制占用（来自 /admin/recordings）：文件数、总字节、保留天数
interface RecordingUsage { count: number; totalBytes: number; totalMb: number; retentionDays: number }
// 后台分析任务行；status 是 PENDING→RUNNING→DONE/FAILED 的状态机
interface TaskRow {
  id: string
  kind: string
  status: 'PENDING' | 'RUNNING' | 'DONE' | 'FAILED'
  progress: number
  stage: string | null
  error: string | null
  email: string
  createdAt: string
  updatedAt: string
}

const overview = shallowRef<Overview | null>(null)
// 各面板数据由 load() 里的 Promise.all 一次拉回，分别向下透传
const users = shallowRef<AdminUserRecord[]>([])
const scenes = shallowRef<AdminSceneRecord[]>([])
const courses = shallowRef<AdminCourseRecord[]>([])
const learners = shallowRef<AdminLearnerRow[]>([])
const coverage = shallowRef<Coverage | null>(null)
// 图表取训练次数最多的前 12 个场景，避免 70+ 场景把图表拉成列表
const coverageCharts = computed(() => {
  // 先复制再排序，避免就地改动原数组（原数组还要给下方明细列表用）
  const items = [...(coverage.value?.items ?? [])].sort((left, right) => right.sessions - left.sessions).slice(0, 12)
  return {
    // 有训练记录的场景数 = 场景总数 - 从未被训练数
    trained: coverage.value ? coverage.value.totalScenes - coverage.value.neverTrained : 0,
    sessions: items.map((item) => ({ label: item.title, value: item.sessions, hint: `${item.questions} 题` })),
    // 覆盖率 = 已覆盖题量 ÷ 训练次数，分母保底 1 防止除零
    covered: items.map((item) => ({ label: item.title, value: Math.round((item.coveredSessions / Math.max(item.sessions, 1)) * 100), hint: `${item.coveredSessions}/${item.sessions}` })),
  }
})
// 录制占用；null 表示后端没有该接口（旧版后端）
const recordings = shallowRef<RecordingUsage | null>(null)
// 手动清理请求中锁，避免重复触发清理任务
const purging = shallowRef(false)
// 后台任务与运行指标；接口缺失时留空，不影响其余面板
const tasks = shallowRef<TaskRow[]>([])
const metrics = shallowRef<Record<string, never> | null>(null)
// 当前选中的分页签，默认进学员管理
const tab = shallowRef<Tab>('users')
// 点「查看报告」后拿到的数据，非空即弹出报告浮层
const report = shallowRef<LearnerReport | null>(null)
// 正在提交的行 id：非空时该行按钮禁用，防止同一行并发重复提交
const busyId = shallowRef('')
// 重置成功后要展示的临时密码；离开弹层时置 null
const resetResult = shallowRef<{ name: string; password: string } | null>(null)
// 学员自助提交的密码重置申请列表（/admin/password-requests）
const passwordRequests = shallowRef<Array<{ id: string; userId: string; name: string; email: string; createdAt: string | null }>>([])
// 首屏加载标记与全局错误横幅
const loading = shallowRef(true)
const error = shallowRef('')

// 学员名单按页拉全，避免只看到前 100 个账号
async function loadAllUsers(): Promise<AdminUserRecord[]> {
  const all: AdminUserRecord[] = []
  // 每次 100 条翻页；硬上限 20 页（2000 人）防止后端分页异常时死循环
  for (let page = 0; page < 20; page += 1) {
    // GET /admin/users?size=100&page=N，逐页累加
    const response = await api.get<ApiEnvelope<AdminUserRecord[]>>('/admin/users', { params: { size: 100, page } })
    const batch = response.data.data
    all.push(...batch)
    // 不满一页说明已到末页，提前结束翻页
    if (batch.length < 100) break
  }
  return all
}

// 首屏与刷新的总入口：十个请求并发，分别喂给对应面板
async function load() {
  loading.value = true
  error.value = ''
  try {
    // 概览、账号、场景、微课、学员、重置申请、题目覆盖、录制占用、任务、指标
    const [summary, userList, sceneList, courseList, learnerList, requestList, coverageResult, recordingsResult, tasksResult, metricsResult] = await Promise.all([
      api.get<ApiEnvelope<Overview>>('/admin/overview'),
      loadAllUsers(),
      api.get<ApiEnvelope<AdminSceneRecord[]>>('/admin/scenes'),
      api.get<ApiEnvelope<AdminCourseRecord[]>>('/admin/courses'),
      api.get<ApiEnvelope<AdminLearnerRow[]>>('/admin/learners'),
      // 旧版后端没有这个接口时不应拖垮整个管理页
      api.get<ApiEnvelope<typeof passwordRequests.value>>('/admin/password-requests').catch(() => null),
      api.get<ApiEnvelope<Coverage>>('/admin/question-coverage'),
      api.get<ApiEnvelope<RecordingUsage>>('/admin/recordings').catch(() => null),
      api.get<ApiEnvelope<TaskRow[]>>('/admin/tasks?limit=20').catch(() => null),
      api.get<ApiEnvelope<never>>('/admin/metrics').catch(() => null),
    ])
    // 可空接口（申请/录制/任务/指标）返回 null 时按空值处理，旧版后端不会拖垮整页
    overview.value = summary.data.data
    users.value = userList
    scenes.value = sceneList.data.data
    courses.value = courseList.data.data
    learners.value = learnerList.data.data
    passwordRequests.value = requestList ? requestList.data.data : []
    coverage.value = coverageResult.data.data
    recordings.value = recordingsResult ? recordingsResult.data.data : null
    tasks.value = tasksResult ? tasksResult.data.data : []
    metrics.value = metricsResult ? (metricsResult.data.data as never) : null
  // 必需接口任一失败就整页报错；可空接口已在请求处 catch 成 null
  } catch (reason) { error.value = errorMessage(reason) }
  // 无论成败解除加载态
  finally { loading.value = false }
}

// 启用/停用账号：PATCH /admin/users/:id，成功后重拉保证列表与服务端一致
async function updateUser(user: AdminUserRecord, patch: { active?: boolean }) {
  // 先锁住这一行
  busyId.value = user.id
  try { await api.patch(`/admin/users/${user.id}`, patch); await load() }
  catch (reason) { error.value = errorMessage(reason) }
  finally { busyId.value = '' }
}


// 手动清理过期录制：返回删除数、孤儿文件数与释放字节数
async function purgeRecordings() {
  // 置忙锁并禁用按钮，避免重复触发后台清理
  purging.value = true
  try {
    // POST /admin/recordings/purge
    const result = await api.post<ApiEnvelope<{ removed: number; orphans: number; freedBytes: number }>>('/admin/recordings/purge')
    // 字节换算成 MB 并保留一位小数，供 alert 展示
    const freed = Math.round((result.data.data.freedBytes / 1024 / 1024) * 10) / 10
    // 成功后清掉历史错误横幅
    error.value = ''
    alert(`已清理 ${result.data.data.removed + result.data.data.orphans} 个文件，释放 ${freed} MB`)
    // 重拉数据，让占用卡片立即反映清理结果
    await load()
  } catch (reason) { error.value = errorMessage(reason) }
  // 无论成败解锁
  finally { purging.value = false }
}

// 复制临时密码；剪贴板 API 在非安全上下文会失败，这里直接忽略
async function copyPassword() {
  if (!resetResult.value) return
  try { await navigator.clipboard.writeText(resetResult.value.password) } catch { /* 忽略 */ }
}

// 处理重置申请：后端生成临时密码，前端弹出展示框后重拉列表
async function resolveRequest(item: { id: string; name: string }) {
  busyId.value = item.id
  try {
    // POST /admin/password-requests/:id/resolve，返回 temporaryPassword
    const response = await api.post<ApiEnvelope<{ temporaryPassword: string; name: string }>>(`/admin/password-requests/${item.id}/resolve`)
    resetResult.value = { name: response.data.data.name, password: response.data.data.temporaryPassword }
    await load()
  } catch (reason) { error.value = errorMessage(reason) }
  finally { busyId.value = '' }
}

// 驳回申请：POST dismiss 后重拉，申请会从列表中消失
async function dismissRequest(item: { id: string }) {
  busyId.value = item.id
  try { await api.post(`/admin/password-requests/${item.id}/dismiss`); await load() }
  catch (reason) { error.value = errorMessage(reason) }
  finally { busyId.value = '' }
}

// 管理员直接重置密码：属于不可撤销操作，先做二次确认
async function resetPassword(user: AdminUserRecord) {
  // 确认框写明后果（目标用户登录态失效）；取消则直接中止
  if (!window.confirm(`确定重置 ${user.displayName} 的密码吗？他的登录状态会失效。`)) return
  busyId.value = user.id
  try {
    // POST /admin/users/:id/reset-password，返回一次性临时密码
    const response = await api.post<ApiEnvelope<{ temporaryPassword: string }>>(`/admin/users/${user.id}/reset-password`)
    resetResult.value = { name: user.displayName, password: response.data.data.temporaryPassword }
  } catch (reason) { error.value = errorMessage(reason) }
  finally { busyId.value = '' }
}

// 保存场景：有 id 走 PATCH 更新，无 id 走 POST 新建，最后统一重拉
async function saveScene(value: Omit<AdminSceneRecord, 'id'>, id: string | null) {
  try { if (id) await api.patch(`/admin/scenes/${id}`, value); else await api.post('/admin/scenes', value); await load() }
  catch (reason) { error.value = errorMessage(reason) }
}

// 停用场景（软删除语义）：历史训练记录保留，只是不再对学员开放
async function deactivateScene(id: string) {
  if (!window.confirm('停用后学员将无法开启该场景，历史训练记录会保留。继续吗？')) return
  try { await api.delete(`/admin/scenes/${id}`); await load() } catch (reason) { error.value = errorMessage(reason) }
}

// 保存微课：有 id 更新、无 id 新建，成功后重拉
async function saveCourse(value: Omit<AdminCourseRecord, 'id' | 'progress' | 'completed'>, id: string | null) {
  try { if (id) await api.patch(`/admin/courses/${id}`, value); else await api.post('/admin/courses', value); await load() }
  catch (reason) { error.value = errorMessage(reason) }
}

// 上下架微课：只在“开放→停用”方向做二次确认，历史进度不受影响
async function toggleCourse(item: AdminCourseRecord) {
  if (item.active && !window.confirm('停用后该微课不再推荐，学员历史进度会保留。继续吗？')) return
  busyId.value = item.id
  try {
    // PATCH 提交全部可编辑字段 + 取反后的 active（后端按整体更新处理）
    await api.patch(`/admin/courses/${item.id}`, {
      title: item.title,
      dimension: item.dimension,
      minutes: item.minutes,
      description: item.description,
      content: item.content,
      active: !item.active,
    })
    await load()
  } catch (reason) { error.value = errorMessage(reason) } finally { busyId.value = '' }
}

// 通用下载：Blob → 临时 a 标签 → 立即释放地址，path 由调用方给
async function download(path: string, filename: string) {
  try {
    // responseType=blob 才能拿到文件流而不是被 JSON 解析
    const response = await api.get<Blob>(path, { responseType: 'blob' })
    const url = URL.createObjectURL(response.data)
    const link = document.createElement('a')
    link.href = url
    link.download = filename
    link.click()
    URL.revokeObjectURL(url)
  } catch (reason) { error.value = errorMessage(reason) }
}

// 打开学员报告浮层：GET /admin/learners/:id/report，结果写进 report
async function showLearnerReport(userId: string) {
  try { const response = await api.get<ApiEnvelope<LearnerReport>>(`/admin/learners/${userId}/report`); report.value = response.data.data }
  catch (reason) { error.value = errorMessage(reason) }
}

// 进入管理台即拉全量数据
onMounted(load)
</script>

<template>
  <div class="page admin-page">
    <header class="page-heading"><div><p class="eyebrow">管理工作台</p><h1 class="page-title">场景设计与学员管理</h1><p class="page-lead">管理员设计并开放面试场景，管理学员账号，查看训练报告；学员在独立的学习空间完成模拟与能力练习。</p></div><button class="button secondary" :disabled="loading" @click="load">刷新数据</button></header>
    <!-- 静态流程指引，纯展示不参与逻辑 -->
    <section class="panel workflow"><span>01 设计场景</span><i aria-hidden="true">→</i><span>02 对学员开放</span><i aria-hidden="true">→</i><span>03 学员训练</span><i aria-hidden="true">→</i><span>04 查看报告并调整场景</span></section>
    <!-- 全局错误横幅：任意面板的操作失败都写到这里 -->
    <div v-if="error" class="error-banner">{{ error }}</div>
    <!-- 顶部指标卡：概览计数 + 录制占用（含手动清理入口） -->
    <div v-if="overview" class="admin-metrics">
      <div class="panel"><strong>{{ overview.users }}</strong><span>学员账号（{{ overview.activeUsers }} 启用）</span></div>
      <div class="panel"><strong>{{ overview.scenes }}</strong><span>面试场景（{{ overview.activeScenes }} 开放）</span></div>
      <div class="panel"><strong>{{ overview.courses }}</strong><span>微课内容（{{ overview.activeCourses }} 开放）</span></div>
      <div class="panel"><strong>{{ overview.sessions }}</strong><span>训练会话</span></div>
      <div class="panel"><strong>{{ overview.averageScore }}</strong><span>平均综合评分</span></div>
      <div class="panel recording-metric">
        <strong>{{ recordings ? recordings.totalMb : '—' }}<small>MB</small></strong>
        <span>录制占用（{{ recordings ? recordings.count : 0 }} 个文件 · 保留 {{ recordings ? recordings.retentionDays : 30 }} 天）</span>
        <!-- 手动清理：清理中禁用，成功后 alert 结果并重拉 -->
        <button type="button" class="link" :disabled="purging" @click="purgeRecordings">{{ purging ? '清理中…' : '立即清理过期录制' }}</button>
      </div>
    </div>
    <!-- 分页签：点击只切前端 tab，数据已在 load 里一次拉好 -->
    <nav class="admin-tabs" aria-label="管理功能">
      <button v-for="item in [{ id: 'users', label: '学员与权限' }, { id: 'scenes', label: '场景设计' }, { id: 'courses', label: '微课内容管理' }, { id: 'sessions', label: '训练与报告' }, { id: 'coverage', label: '题目覆盖' }, { id: 'tasks', label: '历史分析记录' }, { id: 'metrics', label: '运行指标' }]" :key="item.id" :class="{ active: tab === item.id }" @click="tab = item.id as Tab">{{ item.label }}</button>
    </nav>
    <!-- 首屏加载骨架，覆盖所有面板 -->
    <div v-if="loading" class="panel loading" aria-label="正在加载管理数据"><div class="skeleton loading-line" /><div class="skeleton loading-line short" /><div class="skeleton loading-card" /></div>
    <!-- 各面板互斥渲染；busyId 作为行级锁向下透传，控制同一行的按钮禁用 -->
    <AdminUsersPanel v-else-if="tab === 'users'" :users="users" :busy-id="busyId" :requests="passwordRequests" @update="updateUser" @reset="resetPassword" @resolve-request="resolveRequest" @dismiss-request="dismissRequest" />
    <!-- 场景设计：save 有 id 即更新、无 id 即新建；deactivate 是软停用 -->
    <AdminScenesPanel v-else-if="tab === 'scenes'" :scenes="scenes" :busy="loading" @save="saveScene" @deactivate="deactivateScene" />
    <!-- 微课内容：新增/编辑/上下架 -->
    <AdminCoursesPanel v-else-if="tab === 'courses'" :courses="courses" :busy="loading" @save="saveCourse" @toggle="toggleCourse" />
    <!-- 运行指标：可能为 null（后端未开该接口），故用 as never 直传 -->
    <AdminMetricsPanel v-else-if="tab === 'metrics'" :metrics="metrics as never" />
    <!-- 后台任务：刷新直接复用全量 load -->
    <AdminTasksPanel v-else-if="tab === 'tasks'" :tasks="tasks" :loading="loading" @refresh="load" />
    <!-- 训练与报告：export 走通用下载，report 打开报告浮层 -->
    <AdminSessionsPanel v-else-if="tab === 'sessions'" :learners="learners" :loading="loading" @export="download('/admin/reports/export', '学员训练能力报告.csv')" @report="showLearnerReport" />
    <!-- 题目覆盖页在本文件内直接渲染，没有单独拆组件 -->
    <section v-else-if="tab === 'coverage'" class="panel coverage panel-pad">
      <template v-if="coverage">
        <!-- 顶部汇总：场景总数、从未被训练数 + 覆盖率环形图 -->
        <div class="coverage-top">
          <dl class="coverage-stats">
            <div><dt>场景总数</dt><dd class="num">{{ coverage.totalScenes }}<small>个</small></dd></div>
            <div><dt>从未被训练</dt><dd class="num">{{ coverage.neverTrained }}<small>个</small></dd></div>
          </dl>
          <MiniDonut v-if="coverage.totalScenes > 0" :value="coverageCharts.trained" :total="coverage.totalScenes" caption="已有训练记录" :size="104" />
        </div>
        <template v-if="coverage.items.length">
          <!-- 两张图都只取训练次数前 12 的场景，保证可读 -->
          <div class="coverage-charts">
            <section class="coverage-chart">
              <header class="coverage-chart-head"><h3>各场景训练次数</h3><span>训练次数前 12 个场景</span></header>
              <MiniBarChart :items="coverageCharts.sessions" orientation="horizontal" unit="次" />
            </section>
            <section class="coverage-chart">
              <header class="coverage-chart-head"><h3>题目覆盖情况</h3><span>已问到的题量 ÷ 训练次数</span></header>
              <MiniBarChart :items="coverageCharts.covered" orientation="horizontal" unit="%" :max="100" />
            </section>
          </div>
          <!-- 明细默认折叠，避免几十个场景把页面拉长 -->
          <details class="coverage-details">
            <summary>查看全部场景明细（{{ coverage.items.length }} 个场景）</summary>
            <div class="coverage-list">
              <div v-for="item in coverage.items" :key="item.sceneId" class="coverage-row">
                <span class="coverage-title">{{ item.title }}</span>
                <span class="coverage-cat">{{ item.category }}</span>
                <span class="coverage-num num">{{ item.questions }} 题</span>
                <span class="coverage-num num">{{ item.sessions }} 次训练</span>
                <!-- 覆盖率条宽；没有题目时按 0% 处理 -->
                <span class="coverage-bar"><b :style="{ width: `${item.questions ? Math.min(100, Math.round((item.coveredSessions / Math.max(item.sessions, 1)) * 100)) : 0}%` }" /></span>
              </div>
            </div>
          </details>
        </template>
        <p v-else class="coverage-empty">还没有场景数据</p>
      </template>
    </section>
    <!-- 临时密码弹层：点遮罩空白处关闭，弹层内点击不冒泡 -->
    <div v-if="resetResult" class="reset-backdrop" role="presentation" @click.self="resetResult = null">
      <section class="reset-dialog" role="dialog" aria-modal="true" aria-label="临时密码">
        <h3>已重置 {{ resetResult.name }} 的密码</h3>
        <p>已重置为默认密码 <strong>123456789</strong>，请转告学员，登录后到个人资料页自行修改。</p>
        <!-- 临时密码展示与复制，方便管理员转告学员 -->
        <div class="reset-password"><code>{{ resetResult.password }}</code><button class="button secondary compact" type="button" @click="copyPassword">复制</button></div>
        <div class="reset-actions"><button class="button" type="button" @click="resetResult = null">知道了</button></div>
      </section>
    </div>
    <!-- 学员报告浮层：导出复用通用 download，文件名带学员名 -->
    <LearnerReportPanel v-if="report" :report="report" @close="report = null" @export="download(`/admin/learners/${report.learner.id}/report/export`, `${report.learner.name}-能力报告.csv`)" />
  </div>
</template>

<style scoped>
.admin-page { max-width: 1100px; } .workflow { display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px;margin-bottom:20px;padding:16px 20px;color:var(--text-2);font-size:13px; } .workflow span { flex:1 1 0; min-width:120px; text-align:center; color:var(--primary-hover);font-weight:700; } .workflow i {flex:0 0 auto;font-style:normal;color:var(--text-3)}.admin-metrics { margin-bottom:20px; display:grid; grid-template-columns:repeat(3, 1fr); gap:10px; } .admin-metrics div { min-height:96px; padding:16px; display:flex; flex-direction:column; justify-content:space-between; } .admin-metrics strong { font-size:30px;line-height:1;font-weight:750; } .admin-metrics span { color:var(--text-2); font-size:11px; } .admin-tabs { margin:0 0 16px; display:flex; gap:8px; overflow:auto; } .admin-tabs button { padding:10px 16px; border:1px solid var(--border); border-radius:var(--radius-sm); background:var(--card); color:var(--text-2); white-space:nowrap; cursor:pointer;transition:all .2s ease; } .admin-tabs button:hover{color:var(--text-2)}.coverage.panel-pad { padding: 22px; display: grid; gap: 16px; }
.recording-metric strong small { margin-left: 4px; font-size: 12px; color: var(--text-3); }
.recording-metric .link { align-self: flex-start; padding: 0; border: 0; background: none; color: var(--primary-hover); font-size: 12px; cursor: pointer; }
.recording-metric .link:disabled { opacity: .6; cursor: default; }
.coverage-top { display: flex; align-items: center; justify-content: space-between; gap: 16px; }
.coverage-stats { display: flex; gap: 40px; margin: 0; }
.coverage-stats dt { color: var(--text-3); font-size: 11px; letter-spacing: .14em; }
.coverage-stats dd { margin: 8px 0 0; color: var(--text); font-family: var(--font-num); font-size: 26px; font-weight: 300; }
.coverage-stats dd small { margin-left: 4px; color: var(--text-3); font-size: 11px; font-weight: 400; }
.coverage-charts { display: grid; grid-template-columns: minmax(0, 1fr); gap: 16px; }
.coverage-chart { display: grid; gap: 14px; align-content: start; padding: 22px; border: 1px solid var(--line); border-radius: 14px; background: var(--overlay-1); }
.coverage-chart-head { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; }
.coverage-chart-head h3 { margin: 0; color: var(--text); font-size: 13.5px; font-weight: 650; }
.coverage-chart-head span { color: var(--text-3); font-size: 11.5px; }
.coverage-details { border-top: 1px solid var(--divider); }
.coverage-details summary { padding: 14px 0 2px; color: var(--text-2); font-size: 12.5px; cursor: pointer; list-style: none; }
.coverage-details summary::-webkit-details-marker { display: none; }
.coverage-details summary::before { content: '▸'; display: inline-block; width: 12px; margin-right: 6px; color: var(--text-3); }
.coverage-details[open] summary::before { content: '▾'; }
.coverage-details summary:hover { color: var(--text); }
.coverage-empty { margin: 0; padding: 22px 0; text-align: center; color: var(--text-3); font-size: 12.5px; }
.coverage-list { display: grid; gap: 0; }
.coverage-row { display: grid; grid-template-columns: minmax(0,1fr) 92px 64px 82px 90px; align-items: center; gap: 12px; padding: 10px 0; border-top: 1px solid var(--divider); font-size: 12.5px; color: var(--text-2); }
.coverage-cat { color: var(--text-3); font-size: 11px; }
.coverage-num { color: var(--text-3); font-size: 11.5px; text-align: right; }
.coverage-bar { height: 2px; background: var(--track); }
.coverage-bar b { display: block; height: 100%; background: var(--accent); }
@media (min-width: 1000px) {
.coverage-charts { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.coverage-chart { padding: 24px; }
}
.admin-tabs button.active { border-color:var(--border);background:var(--accent);color:#1a1207;box-shadow:none; } .loading { padding:28px; display:grid;gap:14px; } .loading-line{height:20px;width:60%}.loading-line.short{width:36%}.loading-card{height:150px;width:100%}

.admin-tabs button:hover { border-color:var(--border-bright);color:var(--text); }

.workflow span { color:var(--text); }
.admin-metrics .panel:nth-child(2) { animation-delay:.06s; }
.admin-metrics .panel:nth-child(3) { animation-delay:.12s; }
.admin-metrics .panel:nth-child(4) { animation-delay:.18s; }
.admin-metrics .panel:nth-child(5) { animation-delay:.24s; }

.reset-backdrop { position: fixed; inset: 0; z-index: 60; display: grid; place-items: center; padding: 20px; background: rgba(6, 4, 14, .55); backdrop-filter: blur(6px); }
.reset-dialog { width: min(460px, 100%); padding: 24px 26px; border: 1px solid var(--border); border-radius: 16px; background: var(--card); box-shadow: 0 30px 60px -30px rgba(0, 0, 0, .8); }
.reset-dialog h3 { margin: 0; font-size: 16px; }
.reset-dialog p { margin: 10px 0 0; color: var(--text-2); font-size: 12.5px; line-height: 1.8; }
.reset-password { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-top: 16px; padding: 12px 14px; border: 1px solid var(--border); border-radius: 10px; background: var(--bg-2); }
.reset-password code { color: var(--text); font-family: ui-monospace, monospace; font-size: 15px; letter-spacing: .04em; }
.reset-actions { display: flex; justify-content: flex-end; margin-top: 18px; }
</style>
<style scoped>
.admin-page { max-width: 1180px; }
.page-title { font-size: clamp(28px, 3vw, 34px); letter-spacing: -.02em; }
.page-lead { margin-top: 8px; font-size: 13.5px; }
.workflow { padding: 12px 16px; font-size: 12.5px; margin-bottom: 18px; }
.workflow span { min-width: 96px; font-weight: 600; }
.admin-metrics { gap: 12px; margin-bottom: 22px; }
.admin-metrics div { min-height: 100px; padding: 18px; border-radius: 12px; }
.admin-metrics strong { font-size: 32px; font-weight: 650; }
.admin-metrics span { font-size: 12.5px; color: var(--text-3); }
.admin-tabs { gap: 6px; margin-bottom: 20px; }
.admin-tabs button { padding: 9px 15px; border-radius: 999px; font-size: 13px; }
.admin-tabs button.active { background: var(--accent); color: #fff; border-color: var(--accent); }
.admin-page :deep(table) { width: 100%; font-size: 13px; border-collapse: collapse; }
.admin-page :deep(th) { padding: 10px 8px; font-size: 12px; font-weight: 500; color: var(--text-3); text-align: left; border-bottom: 1px solid var(--divider); }
.admin-page :deep(td) { padding: 12px 8px; border-bottom: 1px solid var(--divider); color: var(--text-2); }
.admin-page :deep(tbody tr:hover) { background: var(--overlay-1); }
</style>
