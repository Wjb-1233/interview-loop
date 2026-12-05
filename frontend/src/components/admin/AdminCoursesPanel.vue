<script setup lang="ts">
import { computed, reactive, shallowRef } from 'vue'

import SelectField from '@/components/ui/SelectField.vue'
import type { AdminCourseRecord } from '@/lib/types'

const DIMENSIONS = ['内容与逻辑', '信息完整', '表达干净', '贴合问题']

const props = defineProps<{ courses: AdminCourseRecord[]; busy: boolean }>()
const emit = defineEmits<{
  save: [value: Omit<AdminCourseRecord, 'id' | 'progress' | 'completed'>, id: string | null]
  toggle: [course: AdminCourseRecord]
}>()

const dimensions = ['全部', '内容与逻辑', '信息完整', '表达干净', '贴合问题']
const filter = shallowRef('全部')
const formOpen = shallowRef(false)
const selectedId = shallowRef<string | null>(null)
const selectedTitle = shallowRef('')

// 表单初始值：新增课程和关闭表单时都复用它，避免残留上一次编辑的内容
const empty = () => ({ title: '', dimension: '内容与逻辑', minutes: 15, description: '', content: '', active: true })
const form = reactive(empty())

// 当前维度下要展示的课程：选中「全部」原样透传，否则按 dimension 字段过滤（纯前端过滤，不重新请求）
const visibleCourses = computed(() => filter.value === '全部'
  ? props.courses
  : props.courses.filter((item) => item.dimension === filter.value))

// 筛选条右侧的总条数，取原始列表长度，不随维度筛选变化
const counts = computed(() => props.courses.length)

// 功能入口「新增微课」：清掉编辑态标识并把表单复位成空值
function openCreate(): void {
  selectedId.value = null
  selectedTitle.value = ''
  Object.assign(form, empty())
  formOpen.value = true
}

// 功能入口「卡片编辑」：把该课程字段回填到表单，并记住 id，提交时据此走更新
function edit(item: AdminCourseRecord): void {
  selectedId.value = item.id
  selectedTitle.value = item.title
  Object.assign(form, {
    title: item.title,
    dimension: item.dimension,
    minutes: item.minutes,
    description: item.description,
    content: item.content,
    active: item.active,
  })
  formOpen.value = true
}

// 关闭表单：提交成功和点「取消」都走这里，同时清空编辑态与表单内容
function closeForm(): void {
  formOpen.value = false
  selectedId.value = null
  selectedTitle.value = ''
  Object.assign(form, empty())
}

// 提交表单：向上抛出 save（数据, 课程 id），id 为 null 表示新建、有值表示更新
function submit(): void {
  // 简介与时长在学员端已不展示：简介取正文首段兜底，时长保持不变
  const description = form.description.trim().length >= 5 ? form.description.trim() : form.content.trim().slice(0, 80)
  emit('save', {
    title: form.title.trim(),
    dimension: form.dimension,
    minutes: form.minutes || 15,
    description,
    content: form.content.trim(),
    active: form.active,
  }, selectedId.value)
  closeForm()
}
</script>

<template>
  <!-- 微课内容管理面板：课程列表 + 新增/编辑表单；数据来自父级 AdminView 请求的 GET /admin/courses，组件本身不直接调接口 -->
  <section class="courses">
    <header class="section-head">
      <div>
        <p class="eyebrow">教学内容</p>
        <h2>微课内容管理</h2>
        <p class="course-hint">按四个评分维度维护课程方法、示例和练习参考。系统结合课程底稿与学员的评分、回答生成个性化微课；模型不可用时，使用底稿中的方法生成基础课程。</p>
      </div>
      <!-- 能力入口：打开空白表单新增一门微课（busy 由父级请求态驱动，请求中禁用防重复提交） -->
      <button class="button" type="button" :disabled="busy" @click="openCreate">新增微课</button>
    </header>

    <!-- 新增/编辑共用同一张表单，靠 formOpen 控制展开；submit 事件被拦截后交给 submit()，避免浏览器默认提交刷新 -->
    <form v-if="formOpen" class="editor" @submit.prevent="submit">
      <header class="editor-head">
        <h3>{{ selectedId ? '编辑微课' : '新增微课' }}</h3>
        <span v-if="selectedTitle" class="editor-subject">{{ selectedTitle }}</span>
      </header>

      <label class="field-label">
        课程名称
        <input v-model.trim="form.title" class="field" required maxlength="120" placeholder="例如：金字塔表达：先结论，再证据" />
      </label>

      <label class="field-label">
        评分维度
        <SelectField :model-value="form.dimension" :options="DIMENSIONS.map((item) => ({ value: item, label: item }))" aria-label="课程维度" @update:model-value="form.dimension = $event" />
      </label>

      <!-- 课程正文即后端生成微课用的底稿；模型不可用时后端只靠这段文字产出基础课程，所以要求至少 20 字 -->
      <label class="field-label">
        课程正文（生成底稿）
        <textarea
          v-model.trim="form.content"
          class="field"
          rows="8"
          required
          minlength="20"
          placeholder="写清这一维度的方法要点，用分号或换行分隔；模型会据此生成三步课程。"
        />
        <small class="field-help">{{ form.content.length }} / 10000 字 · 至少 20 字，建议 150–400 字</small>
      </label>

      <!-- 开放开关：直接映射后端的 active 字段；停用的课程不再推荐给学员，历史学习进度保留 -->
      <label class="check"><input v-model="form.active" type="checkbox" /> 对学员开放</label>

      <div class="editor-actions">
        <!-- 表单主按钮：selectedId 有值表示编辑态（提交走 PATCH），否则为新建（提交走 POST） -->
        <button class="button" :disabled="busy">{{ selectedId ? '保存修改' : '创建微课' }}</button>
        <button class="button secondary" type="button" @click="closeForm">取消</button>
      </div>
    </form>

    <!-- 维度筛选条：点击标签只切换本地 filter，由 visibleCourses 完成过滤，不发请求 -->
    <div class="filters" role="tablist" aria-label="按评分维度筛选微课">
      <!-- 维度标签顺序即 dimensions 数组顺序，「全部」在最前且不做维度过滤 -->
      <button
        v-for="item in dimensions"
        :key="item"
        type="button"
        role="tab"
        class="chip"
        :class="{ active: filter === item }"
        :aria-selected="filter === item"
        @click="filter = item"
      >{{ item }}</button>
      <!-- 右侧总数：全部课程的条数，供管理员核对过滤结果是否漏项 -->
      <span class="count">{{ counts }} 条</span>
    </div>

    <!-- 课程卡片网格：只在过滤结果非空时渲染，否则落到下面的空态提示 -->
    <ul v-if="visibleCourses.length" class="card-grid">
      <!-- 单张课程卡；off 类对应 active 为 false 的停用课程，整卡置灰但仍可编辑或重新启用 -->
      <li v-for="item in visibleCourses" :key="item.id" class="course-card" :class="{ off: !item.active }">
        <div class="card-top">
          <span class="pill">{{ item.dimension }}</span>
          <!-- 状态指示灯：绿点=开放中，灰点=已停用，取值来自后端 active 字段 -->
          <span class="state" :class="{ off: !item.active }"><i />{{ item.active ? '开放中' : '已停用' }}</span>
        </div>
        <h3 :title="item.title">{{ item.title }}</h3>
        <p class="excerpt">{{ item.content }}</p>
        <div class="card-actions">
          <button type="button" class="ghost" :disabled="busy" @click="edit(item)">编辑</button>
          <!-- 上下架入口：把整条课程抛给父级，由父级 PATCH /admin/courses/:id 提交取反后的 active -->
          <button type="button" class="ghost" :class="{ danger: item.active }" :disabled="busy" @click="emit('toggle', item)">
            {{ item.active ? '停用' : '启用' }}
          </button>
        </div>
      </li>
    </ul>
    <!-- 空态：当前维度一条课程都没有时提示，引导管理员新增或切换维度 -->
    <p v-else class="empty">这个维度下还没有微课。</p>
  </section>
</template>

<style scoped>
.courses { display: block; }

.section-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 24px;
  padding-bottom: 16px;
  border-bottom: 1px solid var(--divider);
}
.section-head h2 { margin: 6px 0 0; color: var(--text); font-size: 22px; font-weight: 600; letter-spacing: -.01em; }
.hint { max-width: 52ch; margin: 10px 0 0; color: var(--text-3); font-size: 12px; line-height: 1.8; }

.editor {
  margin-top: 18px;
  padding: 24px 26px;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--card);
  display: grid;
  gap: 14px;
}
.editor-head { display: flex; align-items: baseline; gap: 12px; margin-bottom: 2px; }
.editor-head h3 { margin: 0; color: var(--text); font-size: 15px; font-weight: 500; }
.editor-subject { color: var(--text-3); font-size: 12px; }
.field-help { color: var(--text-3); font-size: 11px; line-height: 1.6; }
.check { display: flex; align-items: center; gap: 8px; color: var(--text-2); font-size: 12px; }
.editor-actions { display: flex; gap: 10px; margin-top: 4px; }
textarea { resize: vertical; }

.filters { display: flex; align-items: center; gap: 6px; margin-top: 22px; flex-wrap: wrap; }
.chip {
  padding: 6px 12px;
  border: 1px solid transparent;
  border-radius: 3px;
  background: transparent;
  color: var(--text-3);
  font-size: 12px;
  letter-spacing: .04em;
  cursor: pointer;
  transition: color var(--ease), border-color var(--ease), background var(--ease);
}
.chip:hover { color: var(--text-2); border-color: var(--border); }
.chip.active { border-color: var(--border-bright); background: var(--overlay-2); color: var(--text); }
.count { margin-left: auto; color: var(--text-3); font-size: 11px; letter-spacing: .06em; }

.card-grid { margin: 14px 0 0; padding: 0; list-style: none; display: grid; grid-template-columns: repeat(auto-fill, minmax(268px, 1fr)); gap: 12px; }
.course-card { display: grid; gap: 10px; padding: 16px 16px 12px; border: 1px solid var(--border); border-radius: 14px; background: var(--panel-bg); transition: border-color .16s var(--ease), box-shadow .16s var(--ease), transform .16s var(--ease); }
.course-card:hover { border-color: var(--border-bright); box-shadow: 0 6px 18px rgba(15,23,42,.07); transform: translateY(-1px); }
.course-card.off { background: var(--bg-2); }
.card-top { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.pill { padding: 2px 8px; border-radius: 999px; background: var(--overlay-1); color: var(--text-2); font-size: 11px; }
.state { display: inline-flex; align-items: center; gap: 5px; color: var(--text-3); font-size: 11px; }
.state i { width: 6px; height: 6px; border-radius: 50%; background: #0f9d58; }
.state.off i { background: var(--border-bright); }
.course-card h3 { margin: 0; color: var(--text); font-size: 15px; font-weight: 600; line-height: 1.45; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.excerpt { margin: 0; color: var(--text-3); font-size: 12px; line-height: 1.75; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.card-actions { display: flex; gap: 6px; justify-content: flex-end; padding-top: 8px; border-top: 1px solid var(--divider); }
.ghost { padding: 5px 12px; border: 1px solid transparent; border-radius: 999px; background: transparent; color: var(--text-2); font-size: 12px; cursor: pointer; }
.ghost:hover { background: var(--overlay-1); color: var(--text); }
.ghost.danger:hover { background: rgba(248,113,113,.1); color: #c2554a; }
.row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
  padding: 16px 2px;
  border-bottom: 1px solid var(--divider);
  transition: background var(--ease);
}
.row:hover { background: var(--overlay-1); }
.row-main { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.row-main strong { color: var(--text); font-size: 14px; font-weight: 500; line-height: 1.5; }
.meta { color: var(--text-3); font-size: 11px; letter-spacing: .06em; }
.row.inactive .row-main strong { color: var(--text-3); }

.row-actions { display: flex; gap: 18px; flex: none; }
.text-btn {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--text-3);
  font-size: 12px;
  letter-spacing: .04em;
  cursor: pointer;
  transition: color var(--ease);
}
.text-btn:hover { color: var(--text); }
.text-btn.danger:hover { color: var(--danger); }
.text-btn:disabled { opacity: .5; cursor: not-allowed; }

.empty { margin: 24px 0 0; color: var(--text-3); font-size: 13px; }
.course-hint { margin: 8px 0 0; max-width: 62ch; color: var(--text-3); font-size: 12px; line-height: 1.8; }
</style>
