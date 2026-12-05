<script setup lang="ts">
import { computed, onMounted, ref, shallowRef } from 'vue'

import { api, errorMessage } from '@/lib/api'
import type { ApiEnvelope, Scene } from '@/lib/types'

// 入口：列表里选练习方式时把场景与模式交回父级，由父级跳到训练页
const emit = defineEmits<{ start: [scene: Scene, mode: 'text' | 'voice' | 'video'] }>()
// 页面状态：列表数据、加载/保存标记；editingId 非空即“编辑”，为空即“新建”
const scenes = shallowRef<Scene[]>([])
const loading = shallowRef(true)
const error = shallowRef('')
const saving = shallowRef(false)
const editingId = ref<string | null>(null)
const showForm = ref(false)

// 编辑器表单结构：与后端 MyScenePayload 字段一一对应，questions 是必问题数组
interface QuestionDraft { text: string; dimension: string }
interface FormState {
  title: string
  industry: string
  position: string
  roleName: string
  category: string
  difficulty: string
  background: string
  goal: string
  openingLine: string
  competency: string
  questions: QuestionDraft[]
}

// 下拉选项常量：面试阶段与考察维度，提交时按中文字符串存
const CATEGORIES = ['HR 初面', '技术一面', '技术二面/复面', '交叉面/总监面', 'HRBP/HR 终面', '大老板/高管终面', '基础能力提升', '自定义']
const DIMENSIONS = ['内容与逻辑', '贴合问题', '信息完整', '表达干净']

// 新建时的空白表单：默认给两条空问题，对应“至少两题”的后端校验
function blank(): FormState {
  return {
    title: '',
    industry: '互联网',
    position: '',
    roleName: '面试官',
    category: '技术一面',
    difficulty: '中级',
    background: '',
    goal: '',
    openingLine: '',
    competency: '',
    questions: [
      { text: '', dimension: '内容与逻辑' },
      { text: '', dimension: '信息完整' },
    ],
  }
}

const form = ref<FormState>(blank())

// P1：粘贴 JD 起草
const jdText = ref('')
const jdPosition = ref('')
const drafting = ref(false)
const draftNote = ref('')

// 调 POST /my-scenes/draft-from-jd（参数 jd、position）让模型按 JD 起草，只填表单不落库
async function draftFromJd(): Promise<void> {
  if (drafting.value) return
  if (jdText.value.trim().length < 80) {
    error.value = 'JD 太短了，至少粘贴 80 字，否则生成的问题会很空'
    return
  }
  drafting.value = true
  error.value = ''
  try {
    const response = await api.post<ApiEnvelope<{
      title: string
      industry: string
      position: string
      roleName: string
      category: string
      difficulty: string
      background: string
      goal: string
      openingLine: string
      competency: string | null
      questions: Array<{ text: string; dimension: string }>
      degraded: boolean
    }>>('/my-scenes/draft-from-jd', {
      jd: jdText.value.trim(),
      position: jdPosition.value.trim() || '目标岗位',
    })
    // 响应包在 data 信封里；degraded=true 表示模型不可用走了规则兜底，要提示用户逐条改
    const data = response.data.data
    form.value = {
      title: data.title,
      industry: data.industry,
      position: data.position,
      roleName: data.roleName,
      category: data.category,
      difficulty: data.difficulty,
      background: data.background,
      goal: data.goal,
      openingLine: data.openingLine,
      competency: data.competency ?? '',
      questions: data.questions.map((item) => ({ text: item.text, dimension: item.dimension || '内容与逻辑' })),
    }
    draftNote.value = data.degraded
      ? '模型暂不可用，已按 JD 条目生成草稿，请逐条改成你想要的问题。'
      : 'AI 已按 JD 起草，请逐条确认后再保存；不符合的要求直接改掉。'
    showForm.value = true
  } catch (reason) {
    error.value = errorMessage(reason)
  } finally {
    drafting.value = false
  }
}
// 已用条数：模板显示为“count / 50”的配额提示（真实上限以后端返回的 limit 为准）
const count = computed(() => scenes.value.length)

// GET /my-scenes：返回 items/count/limit，items 里 mine=true 表示属于当前用户
async function load(): Promise<void> {
  loading.value = true
  try {
    const response = await api.get<ApiEnvelope<{ items: Scene[]; count: number; limit: number }>>('/my-scenes')
    scenes.value = response.data.data.items
  } catch (reason) {
    error.value = errorMessage(reason)
  } finally {
    loading.value = false
  }
}

// 新建：清掉编辑态与错误，展开空白表单
function openCreate(): void {
  editingId.value = null
  form.value = blank()
  showForm.value = true
  error.value = ''
}

// 编辑：把场景回填成表单；questionBank 兼容两种历史形态（纯字符串 / 带 dimension 的对象）
function openEdit(scene: Scene): void {
  editingId.value = scene.id
  const bank = scene.questionBank ?? []
  form.value = {
    title: scene.title,
    industry: scene.industry,
    position: scene.position,
    roleName: scene.roleName,
    category: scene.category,
    difficulty: scene.difficulty,
    background: scene.background,
    goal: scene.goal,
    openingLine: scene.openingLine ?? '',
    competency: scene.competency ?? '',
    questions: bank.map((item) => typeof item === 'string'
      ? { text: item, dimension: '内容与逻辑' }
      : { text: item.text ?? '', dimension: item.dimension ?? '内容与逻辑' }),
  }
  if (!form.value.questions.length) form.value.questions = blank().questions
  showForm.value = true
  error.value = ''
}

// 必问题上限 8 条，与后端限制一致（下限 2 条见 removeQuestion）
function addQuestion(): void {
  if (form.value.questions.length >= 8) return
  form.value.questions.push({ text: '', dimension: '内容与逻辑' })
}

// 至少保留 2 条：少于此数后端会拒绝保存
function removeQuestion(index: number): void {
  if (form.value.questions.length <= 2) return
  form.value.questions.splice(index, 1)
}

// 保存：先本地清洗（去空白、丢空题、至少两题），再按 editingId 走 PATCH 更新或 POST 新建
async function save(): Promise<void> {
  if (saving.value) return
  const questions = form.value.questions
    .map((item) => ({ text: item.text.trim(), dimension: item.dimension || null }))
    .filter((item) => item.text.length >= 2)
  if (questions.length < 2) {
    error.value = '至少写两个不同的问题'
    return
  }
  saving.value = true
  error.value = ''
  const payload = {
    ...form.value,
    questions,
    competency: form.value.competency.trim() || null,
  }
  try {
    if (editingId.value) {
      await api.patch(`/my-scenes/${editingId.value}`, payload)
    } else {
      await api.post('/my-scenes', payload)
    }
    showForm.value = false
    editingId.value = null
    await load()
  } catch (reason) {
    error.value = errorMessage(reason)
  } finally {
    saving.value = false
  }
}

// 删除：confirm 二次确认；后端只删场景，已有训练记录保留
async function remove(scene: Scene): Promise<void> {
  if (!confirm(`删除「${scene.title}」？已有训练记录会保留。`)) return
  try {
    await api.delete(`/my-scenes/${scene.id}`)
    await load()
  } catch (reason) {
    error.value = errorMessage(reason)
  }
}


// 从内置场景复制
const publicScenes = shallowRef<Scene[]>([])
const copyFrom = ref('')
const copying = ref(false)

// 拉内置场景（GET /scenes?size=100）供“复制内置场景”下拉用；只留非自建项，失败静默置空
async function loadPublicScenes(): Promise<void> {
  try {
    const response = await api.get<ApiEnvelope<Scene[]>>('/scenes', { params: { size: 100 } })
    publicScenes.value = response.data.data.filter((item) => !item.mine)
  } catch {
    publicScenes.value = []
  }
}

// 复制：POST /my-scenes/from-scene/{id} 生成属于我的副本，随后直接打开编辑器让用户改
async function copyFromScene(): Promise<void> {
  if (!copyFrom.value || copying.value) return
  copying.value = true
  try {
    const response = await api.post<ApiEnvelope<Scene>>(`/my-scenes/from-scene/${copyFrom.value}`)
    copyFrom.value = ''
    await load()
    openEdit(response.data.data)
  } catch (reason) {
    error.value = errorMessage(reason)
  } finally {
    copying.value = false
  }
}

// 试练方式：文字 / 语音 / 视频
// 试练方式（文字/语音/视频）统一从这里转成父级事件，列表三个按钮都走它
function practiceByMode(scene: Scene, mode: 'text' | 'voice' | 'video'): void { emit('start', scene, mode) }

// 进页先拉自己的场景，再拉内置场景（复制下拉要用）
onMounted(async () => {
  await load()
  await loadPublicScenes()
})
</script>

<template>
  <!-- 页面四块：标题区、从 JD 起草、编辑器（按需展开）、我的场景列表 -->
  <div class="page my-scenes">
    <header class="page-heading">
      <div>
        <p class="eyebrow">我的场景</p>
        <h1 class="page-title">按你自己的岗位，<br /><span>练一场真的。</span></h1>
        <p class="page-lead">自建场景只属于你，可以随时改、随时练，也会进入个性化计划。</p>
      </div>
      <div class="hero-actions">
        <span class="count">{{ count }} / 50</span>
        <!-- 从内置场景复制：选中后点复制，会调 copyFromScene 生成副本并进入编辑 -->
        <select v-model="copyFrom" class="field copy-select" aria-label="选择要复制的内置场景">
          <option value="">从内置场景复制…</option>
          <option v-for="item in publicScenes" :key="item.id" :value="item.id">{{ item.title }}</option>
        </select>
        <button class="button secondary" type="button" :disabled="!copyFrom || copying" @click="copyFromScene">
          {{ copying ? '复制中…' : '复制' }}
        </button>
        <!-- 新建场景：打开空白表单 -->
        <button class="button" type="button" @click="openCreate">新建场景</button>
      </div>
    </header>

    <!-- 错误与加载提示：错误来自任意接口，统一渲染在这一处 -->
    <p v-if="error" class="error-banner">{{ error }}</p>
    <p v-if="loading" class="hint">正在加载…</p>

    <!-- 空态：还没有自建场景时给引导，表单展开时不显示 -->
    <section v-if="!loading && !scenes.length && !showForm" class="empty panel">
      <h2>还没有自建场景</h2>
      <p>把要面的岗位、JD 要求、想问的问题填进去，就能按自己的情况练。</p>
    </section>

    <!-- JD 起草面板：贴 JD → 一键出草稿 → 进编辑器确认后才保存 -->
    <section class="jd-draft panel" aria-label="从 JD 起草">
      <header>
        <div>
          <h2>粘贴 JD，自动起草</h2>
          <p>只根据 JD 里的要求出题，不编造公司信息；生成后仍可逐条修改。</p>
        </div>
        <button class="button" type="button" :disabled="drafting" @click="draftFromJd">
          {{ drafting ? '正在起草…' : '生成草稿' }}
        </button>
      </header>
      <div class="jd-row">
        <input v-model="jdPosition" class="field" maxlength="40" placeholder="目标岗位（可选）" />
        <textarea v-model="jdText" class="field" rows="5" maxlength="4000" placeholder="把岗位 JD 粘贴到这里（至少 80 字）" />
      </div>
      <p v-if="draftNote" class="draft-note">{{ draftNote }}</p>
    </section>

    <!-- 编辑器：新建与编辑共用一套表单，靠 editingId 决定标题与提交方式 -->
    <section v-if="showForm" class="editor panel">
      <header>
        <h2>{{ editingId ? '编辑场景' : '新建场景' }}</h2>
        <button type="button" class="mini" @click="showForm = false">收起</button>
      </header>

      <!-- 基础信息：标题/行业/岗位/面试官角色/面试阶段/难度 -->
      <div class="grid">
        <label>标题<input v-model="form.title" class="field" maxlength="60" placeholder="例：字节跳动-后端开发-二面" /></label>
        <label>行业<input v-model="form.industry" class="field" maxlength="30" /></label>
        <label>岗位<input v-model="form.position" class="field" maxlength="40" placeholder="例：后端开发工程师" /></label>
        <label>面试官角色<input v-model="form.roleName" class="field" maxlength="30" /></label>
        <label>面试阶段
          <select v-model="form.category" class="field">
            <option v-for="item in CATEGORIES" :key="item" :value="item">{{ item }}</option>
          </select>
        </label>
        <label>难度
          <select v-model="form.difficulty" class="field">
            <option v-for="item in ['入门', '中级', '进阶']" :key="item" :value="item">{{ item }}</option>
          </select>
        </label>
      </div>

      <!-- 内容三件套：背景、考察目标、开场白，留空由后端按岗位或角色补默认 -->
      <label>背景<textarea v-model="form.background" class="field" rows="2" maxlength="500" placeholder="公司/团队/业务背景；留空会按岗位自动补一句" /></label>
      <label>考察目标<textarea v-model="form.goal" class="field" rows="2" maxlength="300" placeholder="这场想练什么" /></label>
      <label>开场白<input v-model="form.openingLine" class="field" maxlength="200" placeholder="留空由面试官开场" /></label>

      <!-- 必问题：2–8 条，每条带一个考察维度，提交时维度可为空 -->
      <div class="questions">
        <div class="questions-head">
          <span>必问题（2–8 条）</span>
          <button type="button" class="mini" :disabled="form.questions.length >= 8" @click="addQuestion">加一条</button>
        </div>
        <div v-for="(item, index) in form.questions" :key="index" class="question-row">
          <span class="q-no num">{{ index + 1 }}</span>
          <input v-model="item.text" class="field" maxlength="120" placeholder="这道题问什么" />
          <select v-model="item.dimension" class="field dim">
            <option v-for="dim in DIMENSIONS" :key="dim" :value="dim">{{ dim }}</option>
          </select>
          <button type="button" class="mini" :disabled="form.questions.length <= 2" @click="removeQuestion(index)">删</button>
        </div>
      </div>

      <div class="editor-actions">
        <button class="button" type="button" :disabled="saving" @click="save">{{ saving ? '保存中…' : '保存场景' }}</button>
        <button class="button secondary" type="button" @click="showForm = false">取消</button>
      </div>
    </section>

    <!-- 我的场景列表：每条可三种方式开练，也能编辑或删除 -->
    <section v-if="scenes.length" class="scene-list">
      <article v-for="scene in scenes" :key="scene.id" class="scene-item panel">
        <div class="scene-main">
          <h3>{{ scene.title }}</h3>
          <p class="meta">{{ scene.difficulty }} · {{ scene.category }} · {{ scene.roleName }}</p>
          <p class="goal">{{ scene.goal }}</p>
        </div>
        <div class="scene-actions">
          <button class="button" type="button" @click="practiceByMode(scene, 'text')">文字</button>
          <button class="button secondary" type="button" @click="practiceByMode(scene, 'voice')">语音</button>
          <button class="button secondary" type="button" @click="practiceByMode(scene, 'video')">视频</button>
          <button class="mini" type="button" @click="openEdit(scene)">编辑</button>
          <button class="mini danger" type="button" @click="remove(scene)">删除</button>
        </div>
      </article>
    </section>
  </div>
</template>

<style scoped>
.my-scenes .hero-actions { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.copy-select { width: 210px; min-height: 38px; }
.count { color: var(--text-3); font-size: 12px; }
.empty { display: grid; gap: 10px; justify-items: start; margin-top: 28px; }
.empty h2 { margin: 0; font-size: 16px; }
.empty p { margin: 0; color: var(--text-2); font-size: 13px; line-height: 1.8; }
.editor { margin-top: 22px; display: grid; gap: 12px; border: 1px solid var(--border); border-radius: 12px; }
.editor header { display: flex; align-items: baseline; justify-content: space-between; }
.editor h2 { margin: 0; font-size: 16px; }
.grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; }
label { display: grid; gap: 6px; color: var(--text-3); font-size: 11.5px; }
.questions { display: grid; gap: 8px; padding-top: 8px; border-top: 1px solid var(--divider); }
.questions-head { display: flex; align-items: baseline; justify-content: space-between; color: var(--text-2); font-size: 12px; }
.question-row { display: grid; grid-template-columns: 22px minmax(0, 1fr) 130px 40px; gap: 8px; align-items: center; }
.q-no { color: var(--text-3); font-size: 11px; }
.dim { min-width: 0; }
.editor-actions { display: flex; gap: 10px; }
.scene-list { display: grid; gap: 12px; margin-top: 22px; }
.scene-item { display: flex; align-items: center; justify-content: space-between; gap: 18px; border: 1px solid var(--border); border-radius: 12px; }
.scene-main h3 { margin: 0 0 4px; font-size: 15px; }
.meta { margin: 0; color: var(--text-3); font-size: 11.5px; }
.goal { margin: 6px 0 0; color: var(--text-2); font-size: 12.5px; line-height: 1.7; }
.scene-actions { display: flex; align-items: center; gap: 8px; flex-shrink: 0; }
.mini.danger { color: var(--error, #b4553f); }
.hint { color: var(--text-3); font-size: 12.5px; }

.jd-draft { margin: 22px 0 0; display: grid; gap: 10px; border: 1px solid var(--border); border-radius: 12px; }
.jd-draft header { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; }
.jd-draft h2 { margin: 0; font-size: 15px; }
.jd-draft p { margin: 4px 0 0; color: var(--text-3); font-size: 12px; line-height: 1.7; }
.jd-row { display: grid; grid-template-columns: 200px minmax(0, 1fr); gap: 10px; }
.draft-note { color: var(--accent-strong) !important; }
</style>
<style scoped>
.my-scenes { max-width: 860px; }
.page-title { font-size: clamp(28px, 3vw, 36px); line-height: 1.25; }
.page-lead { margin-top: 10px; font-size: 14px; }
.hero-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; justify-content: flex-end; }
.hero-actions .count { color: var(--text-3); font-size: 12.5px; margin-right: 4px; }
.copy-select { width: 190px; }
.empty { margin-top: 24px; padding: 32px; }
.empty h2 { margin: 0; font-size: 19px; }
.empty p { margin: 8px 0 0; color: var(--text-3); font-size: 14px; line-height: 1.8; }
.jd-draft { margin-top: 24px; padding: 20px; }
.jd-draft header h2 { margin: 0; font-size: 18px; }
.jd-draft header p { margin: 6px 0 0; color: var(--text-3); font-size: 13px; line-height: 1.7; }
.jd-row { display: grid; grid-template-columns: 1fr; gap: 10px; margin-top: 14px; }
.jd-row input { width: 100%; }
.editor { margin-top: 24px; }
.editor header h2 { font-size: 18px; }
.editor label { font-size: 12.5px; color: var(--text-3); }
</style>
