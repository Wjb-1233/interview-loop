<script setup lang="ts">
import QuestionRubricEditor from './QuestionRubricEditor.vue'
import { importedRubric } from '@/lib/questionRubric'
import { computed, reactive, shallowRef, watch } from 'vue'
import SelectField from '@/components/ui/SelectField.vue'
import type { AdminSceneRecord, QuestionItem } from '@/lib/types'
import { DIFFICULTY_LEVELS, normalizeSceneCategory, SCENE_CATEGORIES } from '@/lib/sceneTaxonomy'

const props = defineProps<{ scenes: AdminSceneRecord[]; busy: boolean }>()
// 事件契约：save 提交表单（id 为 null 表示新建，父级据此走 POST 或 PATCH），deactivate 请求停用（父级 DELETE /admin/scenes/:id）
const emit = defineEmits<{ save: [value: Omit<AdminSceneRecord, 'id'>, id: string | null]; deactivate: [id: string] }>()
// 新建场景的默认字段：分类默认 HR 初面、难度中级、默认对学员开放，可选题库为空
const empty = (): Omit<AdminSceneRecord, 'id'> => ({ category: 'HR 初面', title: '', industry: '', position: '', roleName: '', difficulty: '中级', background: '', goal: '', coreIdea: '', tags: [], openingLine: '', questionBank: [], active: true })
const selectedId = shallowRef<string | null>(null)
const form = reactive(empty())
const tagText = shallowRef('')
const keyword = shallowRef('')
const statusFilter = shallowRef<'all' | 'open' | 'closed'>('all')
const sortBy = shallowRef<'recent' | 'trained' | 'title'>('recent')
const bankError = shallowRef('')
const MAX_QUESTIONS = 20
const dimensions = ['', '内容与逻辑', '贴合问题', '信息完整', '表达干净']
// 编辑态判据：只看 selectedId 是否有值，只影响标题和按钮文案，不改变提交逻辑
const editing = computed(() => selectedId.value !== null)
// 场景库只列面试场景；'基础能力提升' 分类属于学员端的能力提升页，不在这里管理
const interviewScenes = computed(() => props.scenes.filter((item) => item.category !== '基础能力提升'))
// 列表的搜索、状态筛选、排序全部在前端内存里完成，不改动也不重新请求后端数据
const filteredScenes = computed(() => {
  const word = keyword.value.trim()
  const rows = interviewScenes.value.filter((item) => {
    // 关键字在标题、岗位、行业、分类、角色名拼接后做包含匹配，合并成一次 includes 调用避免多次遍历
    if (word && !`${item.title}${item.position}${item.industry}${item.category}${item.roleName}`.includes(word)) return false
    // 状态分段：开放只看 active，停用只看 !active，'全部' 两个分支都不命中即原样保留
    if (statusFilter.value === 'open') return item.active
    if (statusFilter.value === 'closed') return !item.active
    return true
  })
  // 三种排序都在副本上做（[...rows]），避免 sort 原地改动 computed 依赖的数组
  if (sortBy.value === 'trained') {
    return [...rows].sort((a, b) => (b.sessionCount ?? 0) - (a.sessionCount ?? 0))
  }
  if (sortBy.value === 'title') {
    return [...rows].sort((a, b) => a.title.localeCompare(b.title, 'zh-CN'))
  }
  // 默认把开放中的排前面，停用的沉底，避免测试场景占满首屏
  return [...rows].sort((a, b) => Number(b.active) - Number(a.active))
})

// 头部计数口径：开放数 / 面试场景总数，与当前筛选条件无关
const openCount = computed(() => interviewScenes.value.filter((item) => item.active).length)

// 一页 6 张卡（两列三行），让右侧列表与左侧表单高度接近
const PAGE_SIZE = 6
const page = shallowRef(1)
// 总页数向下取整到至少 1 页，空列表时也不会出现 0 页
const pageCount = computed(() => Math.max(1, Math.ceil(filteredScenes.value.length / PAGE_SIZE)))
// 前端分页：按当前页切片，后端一次返回全部场景，不传分页参数
const pagedScenes = computed(() => {
  const start = (page.value - 1) * PAGE_SIZE
  return filteredScenes.value.slice(start, start + PAGE_SIZE)
})

// 任一筛选条件变化都回到第 1 页，否则结果变少后会停在越界页码上看到空列表
watch([keyword, statusFilter, sortBy], () => { page.value = 1 })
// 兜底收敛：页数变少（例如删掉一页数据）时把当前页拉到最后一页
watch(pageCount, (total) => { if (page.value > total) page.value = total })

// 翻页入口：页码夹在 [1, pageCount] 之间，防止首末页按钮失效时仍能越界
function goPage(next: number): void {
  page.value = Math.min(pageCount.value, Math.max(1, next))
}

// 编辑/取消编辑共用：传 item 回填左侧表单，不传参数则复位成空白表单（即「取消编辑」）
function edit(item?: AdminSceneRecord) {
  selectedId.value = item?.id ?? null
  Object.assign(form, item
    // 回填时归一化旧分类（历史数据可能不在当前枚举里），归一化结果仍是 '全部' 时兜底成 HR 初面；题库逐题拷贝，避免直接改到 props
    ? { ...item, category: normalizeSceneCategory(item.category) === '全部' ? 'HR 初面' : normalizeSceneCategory(item.category), questionBank: (item.questionBank ?? []).map((q) => ({ ...q })) }
    : empty())
  // 标签在表单里用全角逗号拼成一段文本，提交时再拆回 string[] 交给后端
  tagText.value = item?.tags.join('，') ?? ''
  bankError.value = ''
}

// 提交前的题库清洗：丢空题、各字段 trim，rubric 为空时不占字段；越界直接抛错，由调用方转成提示文案
function cleanBank(questions: QuestionItem[]): QuestionItem[] {
  const bank = questions.filter((item) => item.text.trim()).map((item) => ({
    text: item.text.trim(), dimension: item.dimension?.trim() || null, difficulty: item.difficulty?.trim() || null,
    ...(item.rubric ? { rubric: item.rubric } : {}),
  }))
  // 三条硬约束（题数上限、正文 2–300 字、维度/难度 ≤20 字）与后端校验保持一致，前端先拦以省一次往返
  if (bank.length > MAX_QUESTIONS) throw new Error(`每个场景最多 ${MAX_QUESTIONS} 道题，请减少后再保存。`)
  if (bank.some((item) => item.text.length < 2 || item.text.length > 300)) throw new Error('每道题的正文需要 2–300 字。')
  if (bank.some((item) => (item.dimension?.length ?? 0) > 20 || (item.difficulty?.length ?? 0) > 20)) throw new Error('考察维度和题目难度不能超过 20 字。')
  return bank
}

// 导出当前表单里的题库为 JSON 文件：Blob + 临时 a 标签下载，纯前端生成，不调用后端接口
function exportBank(): void {
  const payload = JSON.stringify(form.questionBank, null, 2)
  const blob = new Blob([payload], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `${form.title || '场景'}-题库.json`
  link.click()
  URL.revokeObjectURL(url)
}

// 导入题库文件：接受纯数组，也接受 { questionBank: [...] } 包装；逐项规范化后仍走 cleanBank 复校验
async function importBank(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  // 先清空 input 的值，否则连续选择同一个文件不会再触发 change 事件
  input.value = ''
  if (!file) return
  try {
    const raw = JSON.parse(await file.text())
    const list = Array.isArray(raw) ? raw : Array.isArray(raw?.questionBank) ? raw.questionBank : null
    if (!list) throw new Error('需要 JSON 数组，或包含 questionBank 数组的对象。')
    // 兼容两种写法：字符串数组按题目正文处理，对象则取 text，可选的 dimension/difficulty/rubric
    const bank = list.map((item: unknown): QuestionItem => {
      if (typeof item === 'string') return { text: item, dimension: null, difficulty: null }
      if (!item || typeof item !== 'object' || !('text' in item) || typeof item.text !== 'string') throw new Error('每道题需要 text 正文，可选 dimension 维度和 difficulty 难度。')
      return {
        text: item.text,
        dimension: 'dimension' in item && typeof item.dimension === 'string' ? item.dimension : null,
        difficulty: 'difficulty' in item && typeof item.difficulty === 'string' ? item.difficulty : null,
        // 评分细则交给 importedRubric 做结构校验与归一化，只有存在 rubric 字段时才写入，避免污染题目对象
        ...('rubric' in item ? { rubric: importedRubric(item.rubric) } : {}),
      }
    })
    form.questionBank = cleanBank(bank)
    bankError.value = ''
  // 解析失败与校验失败共用同一处提示；SyntaxError 单独措辞，其余用抛出的中文错误信息
  } catch (reason) {
    bankError.value = `导入失败：${reason instanceof SyntaxError ? '文件不是有效的 JSON。' : reason instanceof Error ? reason.message : '请检查题目格式。'}`
  }
}

// 入口「添加一题」：往 form.questionBank 追加空题；达到上限直接忽略（按钮此时同步禁用）
function addQuestion() {
  if (form.questionBank.length >= MAX_QUESTIONS) return
  form.questionBank.push({ text: '', dimension: '', difficulty: '' })
}

// 删除指定下标的题目，只改本地表单；后端数据要等 submit 成功后才变
function removeQuestion(index: number) {
  form.questionBank.splice(index, 1)
}

// 提交入口：先校验题库，失败就地显示错误不向上抛；通过后 emit save，由父级决定新建还是更新
function submit() {
  let bank: QuestionItem[]
  try { bank = cleanBank(form.questionBank); bankError.value = '' }
  catch (reason) { bankError.value = (reason as Error).message; return }
  emit('save', {
    ...form,
    tags: tagText.value.split(/[，,]/).map((tag) => tag.trim()).filter(Boolean),
    questionBank: bank,
  }, selectedId.value)
  // 新建成功后把表单复位成空白，方便连续录入；编辑态保留，等父级重拉列表再刷新
  if (!selectedId.value) edit()
}
</script>

<template>
  <!-- 场景管理面板：左列设计/编辑表单，右列场景库列表；数据由父级 AdminView 请求 GET /admin/scenes 后传入 -->
  <section class="catalog-grid">
    <!-- 表单提交被拦截后交给 submit()，父级按 id 是否为空选择 POST /admin/scenes 或 PATCH /admin/scenes/:id -->
    <form class="panel editor" @submit.prevent="submit">
      <p class="eyebrow">场景设计</p><h2>{{ editing ? '编辑训练场景' : '设计新场景' }}</h2><p class="editor-help">按招聘阶段设计面试问题，再指定行业、岗位和难度。基础能力练习在学员的能力提升页展示。</p>
      <label>场景名称<input v-model.trim="form.title" class="field" required minlength="2" maxlength="100"></label>
      <div class="two"><label>场景分类<SelectField :model-value="form.category" :options="SCENE_CATEGORIES.slice(1).map((item) => ({ value: item, label: item }))" aria-label="场景分类" @update:model-value="form.category = $event" /></label><label>难度<SelectField :model-value="form.difficulty" :options="DIFFICULTY_LEVELS.map((level) => ({ value: level.name, label: level.name, hint: level.cue }))" aria-label="难度" @update:model-value="form.difficulty = $event" /></label></div>
      <div class="two"><label>行业<input v-model.trim="form.industry" class="field" required></label><label>岗位<input v-model.trim="form.position" class="field" required></label></div>
      <label>面试官角色<input v-model.trim="form.roleName" class="field" required></label>
      <label>场景背景<textarea v-model.trim="form.background" class="field" rows="3" required minlength="10" /></label>
      <label>训练目标<textarea v-model.trim="form.goal" class="field" rows="2" required /></label>
      <!-- 核心思想是后续追问的锚点，留空则模型只能从场景背景与简历推断提问方向 -->
      <label>场景核心思想（大模型每轮追问都围绕它）<textarea v-model.trim="form.coreIdea" class="field" rows="2" maxlength="500" placeholder="例如：考察候选人能否用可核对的事实说明自己的贡献，而不是空泛表态。" /></label>
      <!-- 开场问题留空时由后端按场景背景与学员简历现场生成，填了则按原句开场 -->
      <label>开场问题（选填）<input v-model.trim="form.openingLine" class="field" placeholder="留空则由大模型根据场景背景与学员简历生成"></label>

      <!-- 预设题库区：题目按训练轮数依次选用，题库为空时全部题目由模型现场生成 -->
      <div class="bank">
        <div class="bank-head">
          <div>
            <strong>场景题目 · {{ form.questionBank.length }} / {{ MAX_QUESTIONS }}</strong>
            <span>按训练轮数依次选用，结合核心思想、JD 与简历继续追问。每个场景最多 {{ MAX_QUESTIONS }} 道题。</span>
          </div>
          <div class="bank-tools">
            <!-- 入口「添加一题」：达到题数上限后按钮禁用，与 addQuestion 内部的上限判断形成双保险 -->
            <button class="button secondary compact" type="button" :disabled="form.questionBank.length >= MAX_QUESTIONS" @click="addQuestion">+ 添加一题</button>
            <!-- 入口「导出」：把当前表单中的题库导出成 JSON，题库为空时禁用 -->
            <button
              class="button secondary compact"
              type="button"
              :disabled="!form.questionBank.length"
              :title="form.questionBank.length ? '导出当前题目为 JSON' : '还没有题目'"
              @click="exportBank"
            >导出</button>
            <!-- 入口「导入」：外层 label 包着隐藏的 file input，点击即选文件，change 后交给 importBank 解析 -->
            <label class="button secondary compact import-label">
              导入
              <input type="file" accept="application/json,.json" aria-label="导入场景题目" hidden @change="importBank">
            </label>
          </div>
        </div>
        <!-- 导入/校验失败的提示行；role=alert 让读屏在出现时立即播报 -->
        <p v-if="bankError" class="error-banner" role="alert">{{ bankError }}</p>
        <!-- 题库为空是正常状态而非错误，文案说明此时由模型自行出题 -->
        <p v-if="!form.questionBank.length" class="bank-empty">还没有预设题目。不设置时，面试官按场景核心思想与简历出题。</p>
        <!-- 单题编辑行：题号 + 正文 + 删除 + 维度/难度 + 评分细则；题目可重复且没有 id，因此用下标作为 key -->
        <div v-for="(item, index) in form.questionBank" :key="index" class="bank-row">
          <span class="bank-index num">{{ String(index + 1).padStart(2, '0') }}</span>
          <textarea v-model="item.text" class="field" rows="2" minlength="2" maxlength="300" :aria-label="`第 ${index + 1} 题正文`" placeholder="例如：先做一个简短的自我介绍" />
          <button class="bank-remove" type="button" aria-label="删除这一题" @click="removeQuestion(index)">✕</button>
          <div class="bank-meta">
            <!-- 维度用 '__none' 作占位选项表达 null（下拉组件不支持空字符串），回写时再转回 null -->
            <label>考察维度<SelectField :model-value="item.dimension || '__none'" :options="dimensions.map((dimension) => ({ value: dimension || '__none', label: dimension || '不指定' }))" :aria-label="`第 ${index + 1} 题考察维度`" compact @update:model-value="item.dimension = $event === '__none' ? null : $event" /></label>
            <!-- 难度同理：'__none' 表示「难度不限」，提交时传 null -->
            <label>题目难度<SelectField :model-value="item.difficulty || '__none'" :options="[{ value: '__none', label: '难度不限' }, ...DIFFICULTY_LEVELS.map((level) => ({ value: level.name, label: level.name }))]" :aria-label="`第 ${index + 1} 题难度`" compact @update:model-value="item.difficulty = $event === '__none' ? null : $event" /></label>
          </div>
          <!-- 评分细则子组件，v-model 直接绑在题目对象上，编辑即改动 form.questionBank -->
          <QuestionRubricEditor v-model="item.rubric" :index="index" />
        </div>
      </div>

      <!-- 标签以逗号分隔录入，提交时按全角/半角逗号拆分成数组并去空 -->
      <label>标签（逗号分隔）<input v-model="tagText" class="field"></label>
      <!-- 开放开关映射后端 active 字段；停用后学员端看不到该场景，历史训练记录保留 -->
      <label class="check"><input v-model="form.active" type="checkbox"> 对学员开放</label>
      <!-- 主按钮文案由 editing 决定；「取消编辑」只在编辑态出现，点击走 edit() 把表单复位 -->
      <div class="actions"><button class="button" :disabled="busy">{{ editing ? '保存修改' : '创建场景' }}</button><button v-if="editing" class="button secondary" type="button" @click="edit()">取消编辑</button></div>
    </form>
    <!-- 场景库：搜索/筛选/排序/翻页都在前端完成，卡片上的统计数字直接取后端返回字段 -->
    <section class="panel listing">
      <header class="listing-head">
        <div>
          <p class="eyebrow">场景</p>
          <h2>场景库</h2>
        </div>
        <!-- 计数取未筛选的 interviewScenes，因此切筛选条件时头部数字不变 -->
        <p class="listing-count"><strong>{{ openCount }}</strong> 个开放<em>/</em>{{ interviewScenes.length }} 个场景</p>
      </header>

      <!-- 工具栏三个控件都会把页码重置为 1（见上方 watch），组合使用时不发额外请求 -->
      <div class="toolbar">
        <input v-model="keyword" class="field search" type="search" placeholder="搜索场景或岗位" aria-label="搜索场景" />
        <div class="seg" role="group" aria-label="按状态筛选">
          <button type="button" :class="{ active: statusFilter === 'all' }" @click="statusFilter = 'all'">全部</button>
          <button type="button" :class="{ active: statusFilter === 'open' }" @click="statusFilter = 'open'">开放</button>
          <button type="button" :class="{ active: statusFilter === 'closed' }" @click="statusFilter = 'closed'">停用</button>
        </div>
        <select v-model="sortBy" class="field sort" aria-label="排序方式">
          <option value="recent">最近新增</option>
          <option value="trained">按训练次数</option>
          <option value="title">按名称</option>
        </select>
      </div>

      <!-- 「没有匹配的场景」是筛选后的空态，与「场景库本来就空」共用这一句提示 -->
      <p v-if="!filteredScenes.length" class="empty-line">没有匹配的场景。</p>

      <!-- 卡片网格只渲染当前页的 pagedScenes（每页 6 张），非全量列表 -->
      <div class="scene-grid">
        <!-- 单张场景卡：off 类对应停用场景；题目数/被训练/有覆盖缺失时按 0 显示 -->
        <article v-for="item in pagedScenes" :key="item.id" class="scene-card" :class="{ off: !item.active }">
          <div class="card-top">
            <span class="pill">{{ item.category }}</span>
            <span class="state" :class="{ off: !item.active }"><i />{{ item.active ? '开放' : '停用' }}</span>
          </div>
          <h3 :title="item.title">{{ item.title }}</h3>
          <p class="meta">{{ item.industry }} · {{ item.position }} · {{ item.difficulty }}</p>
          <dl class="stats">
            <div><dt>题目</dt><dd>{{ item.questionBank?.length ?? 0 }}</dd></div>
            <div><dt>被训练</dt><dd>{{ item.sessionCount ?? 0 }}</dd></div>
            <!-- 「有覆盖」= 该场景的训练场次中至少覆盖过一道预设题的场次数（后端按 covered_count>0 统计） -->
            <div><dt>有覆盖</dt><dd>{{ item.coveredSessionCount ?? 0 }}</dd></div>
          </dl>
          <div class="card-actions">
            <!-- 入口「编辑」：把这张卡回填到左侧表单；列表按钮不置忙，因为不发请求 -->
            <button type="button" class="ghost" @click="edit(item)">编辑</button>
            <!-- 入口「停用」：只在开放状态下出现，交给父级 DELETE /admin/scenes/:id 做软删除 -->
            <button v-if="item.active" type="button" class="ghost danger" :disabled="busy" @click="emit('deactivate', item.id)">停用</button>
          </div>
        </article>
      </div>

      <!-- 底部翻页条：前端分页，只有存在筛选结果时渲染，首末页按钮分别禁用 -->
      <nav v-if="filteredScenes.length" class="pager" aria-label="场景翻页">
        <span class="pager-info">共 {{ filteredScenes.length }} 个 · 第 {{ page }} / {{ pageCount }} 页</span>
        <div class="pager-actions">
          <button type="button" class="pager-btn" :disabled="page === 1" @click="goPage(page - 1)">上一页</button>
          <span class="pager-pos num">{{ page }} / {{ pageCount }}</span>
          <button type="button" class="pager-btn" :disabled="page === pageCount" @click="goPage(page + 1)">下一页</button>
        </div>
      </nav>
    </section>
  </section>
</template>

<style scoped>
.catalog-grid { display:grid; grid-template-columns:minmax(320px,.9fr) minmax(360px,1.1fr); gap:16px; align-items:start; } .editor,.listing { padding:22px; } h2 { margin:0 0 14px;font-size:22px;line-height:1.3; }.editor-help{margin:0 0 18px;color:var(--text-2);font-size:13px;line-height:1.7} label { display:grid; gap:6px; margin:11px 0; color:var(--text-2); font-size:12px; } textarea { resize:vertical; } .two { display:grid; grid-template-columns:1fr 1fr; gap:10px; } .check { display:flex; align-items:center; } .actions { display:flex; gap:8px; flex-wrap:wrap; } .row { padding:13px 0; border-top:1px solid var(--border); display:grid; grid-template-columns:minmax(0,1fr) auto; gap:8px 12px; align-items:center; } .row strong,.row small { display:block; } .row small { margin-top:4px; color:var(--text-2); } .row .actions { grid-column:1/-1; } .compact { min-height:32px; padding:5px 9px; font-size:12px; } header { display:flex; justify-content:space-between; align-items:center; } header > span { color:var(--text-2); font-size:12px; } .inactive { background:#f2eeee; color:#899; }
.inactive { border-color:rgba(248,113,113,.25);background:rgba(248,113,113,.09);color:#cf9a92; }
.row:hover { background:var(--overlay-1); }
.bank { margin:16px 0 6px; padding:14px; border:1px solid var(--border); border-radius:var(--radius); background:var(--bg-2); }
.bank-head { display:flex; align-items:center; justify-content:space-between; gap:12px; }
.bank-head strong { display:block; color:var(--text); font-size:12.5px; font-weight:500; }
.bank-head span { display:block; margin-top:4px; color:var(--text-3); font-size:11px; }
.bank-empty { margin:12px 0 0; color:var(--text-3); font-size:11.5px; }
.bank-row { display:grid; grid-template-columns:26px minmax(0,1fr) 24px; align-items:center; gap:10px; margin-top:10px; }
.bank-meta { grid-column:2/-1; display:grid; grid-template-columns:1fr 1fr; gap:10px; }
.bank-meta label { margin:0; }
.bank-index { color:var(--text-3); font-size:11px; }
.bank-remove { padding:0; border:0; background:transparent; color:var(--text-3); font-size:12px; cursor:pointer; }
.bank-remove:hover { color:var(--danger); }
.bank-stat { color:var(--text-3) !important; }

/* 场景库：工具栏 + 卡片网格 */
.listing { display: grid; gap: 16px; align-content: start; position: sticky; top: 16px; }
.listing-head { display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; }
.listing-head h2 { margin: 6px 0 0; }
.listing-count { margin: 0; color: var(--text-3); font-size: 12px; white-space: nowrap; }
.listing-count strong { color: var(--text); font-size: 15px; font-family: var(--font-num); }
.listing-count em { margin: 0 6px; font-style: normal; color: var(--border-bright); }
.toolbar { display: grid; grid-template-columns: minmax(0, 1fr) auto auto; gap: 10px; align-items: center; }
.toolbar .search { min-width: 0; }
.toolbar .sort { width: auto; min-width: 108px; color: var(--text-2); }
.seg { display: inline-flex; padding: 3px; border: 1px solid var(--border); border-radius: 999px; background: var(--bg-2); }
.seg button { padding: 5px 12px; border: 0; border-radius: 999px; background: transparent; color: var(--text-3); font-size: 12px; cursor: pointer; }
.seg button:hover { color: var(--text); }
.seg button.active { background: var(--panel-bg); color: var(--text); box-shadow: 0 1px 2px rgba(15,23,42,.08); }
.scene-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(206px, 1fr)); gap: 12px; }
.scene-card { display: grid; gap: 10px; padding: 16px 16px 12px; border: 1px solid var(--border); border-radius: 14px; background: var(--panel-bg); transition: border-color .16s var(--ease), box-shadow .16s var(--ease), transform .16s var(--ease); }
.scene-card:hover { border-color: var(--border-bright); box-shadow: 0 6px 18px rgba(15,23,42,.07); transform: translateY(-1px); }
.scene-card.off { background: var(--bg-2); }
.card-top { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.pill { padding: 2px 8px; border-radius: 999px; background: var(--overlay-1); color: var(--text-2); font-size: 11px; }
.state { display: inline-flex; align-items: center; gap: 5px; color: var(--text-3); font-size: 11px; }
.state i { width: 6px; height: 6px; border-radius: 50%; background: #0f9d58; }
.state.off i { background: var(--border-bright); }
.scene-card h3 { margin: 0; color: var(--text); font-size: 15px; font-weight: 600; line-height: 1.45; letter-spacing: -.01em;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; word-break: break-word; }
.scene-card .meta { margin: 0; color: var(--text-3); font-size: 12px; line-height: 1.7; }
.stats { display: grid; grid-template-columns: repeat(3, 1fr); margin: 2px 0 0; padding-top: 10px; border-top: 1px solid var(--divider); }
.stats div { display: grid; gap: 2px; }
.stats dt { color: var(--text-3); font-size: 11px; }
.stats dd { margin: 0; color: var(--text); font-family: var(--font-num); font-size: 16px; }
.card-actions { display: flex; gap: 6px; justify-content: flex-end; }
.ghost { padding: 5px 12px; border: 1px solid transparent; border-radius: 999px; background: transparent; color: var(--text-2); font-size: 12px; cursor: pointer; }
.ghost:hover { background: var(--overlay-1); color: var(--text); }
.ghost.danger:hover { background: rgba(248,113,113,.1); color: #c2554a; }
.empty-line { margin: 8px 0; color: var(--text-3); font-size: 12px; }

/* 翻页 */
.pager { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding-top: 12px; border-top: 1px solid var(--divider); }
.pager-info { color: var(--text-3); font-size: 12px; white-space: nowrap; }
.pager-actions { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; justify-content: flex-end; }
.pager-btn { min-width: 30px; padding: 5px 10px; border: 1px solid transparent; border-radius: 999px; background: transparent; color: var(--text-2); font-size: 12px; cursor: pointer; }
.pager-btn:hover:not(:disabled) { background: var(--overlay-1); color: var(--text); }
.pager-btn.num { font-family: var(--font-num); }
.pager-pos { min-width: 52px; text-align: center; color: var(--text-2); font-size: 12px; }
.pager-btn:disabled { color: var(--border-bright); cursor: not-allowed; }
@media (max-width: 1180px) { .toolbar { grid-template-columns: minmax(0, 1fr) auto; } .toolbar .sort { grid-column: 1 / -1; width: 100%; } }
</style>
