<script setup lang="ts">
import { computed } from 'vue'

// 后端 GET /admin/tasks?limit=20 返回的任务行结构；status 的取值由后端枚举决定，前端只做展示映射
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

const props = defineProps<{ tasks: TaskRow[]; loading: boolean }>()
// 事件契约：refresh 让父级重新拉取任务列表，本组件不发任何请求
const emit = defineEmits<{ refresh: [] }>()

// 任务类型枚举转中文；未收录的类型在模板里用 ?? 兜底直接显示原始 kind
const KIND_LABEL: Record<string, string> = { VIDEO_INTERVIEW: '视频面试分析' }
// 任务状态机（排队中→进行中→已完成/失败）的中文映射；同一状态的小写形式还用作胶囊配色的 class
const STATUS_LABEL: Record<TaskRow['status'], string> = {
  PENDING: '排队中',
  RUNNING: '进行中',
  DONE: '已完成',
  FAILED: '失败',
}

// 按 createdAt 倒序：先拷贝再排序，避免 sort 原地改动父级传入的数组；最新任务排最前
const rows = computed(() =>
  [...props.tasks].sort((a, b) => (a.createdAt < b.createdAt ? 1 : -1)),
)

// 时间展示统一转中文本地化并强制 24 小时制，方便和历史日志逐行对照
function timeOf(value: string): string {
  return new Date(value).toLocaleString('zh-CN', { hour12: false })
}

</script>

<template>
  <!-- 历史分析记录面板：只读展示父级 GET /admin/tasks?limit=20 的结果，用于核对旧录像分析留下的数据 -->
  <section class="panel tasks-panel">
    <header class="tasks-head">
      <div>
        <h2>历史分析记录</h2>
        <p>旧录像上传分析已停用；历史结果保留供核对，当前面试请从场景训练开始。</p>
      </div>
      <!-- 入口「刷新」：只 emit，由父级重新请求任务列表并更新 loading -->
      <button type="button" class="button secondary" @click="emit('refresh')">刷新</button>
    </header>


    <!-- 三态渲染：加载中显示骨架 → 无数据空态 → 否则渲染表格 -->
    <div v-if="loading" class="skeleton loading-line" />
    <p v-else-if="!rows.length" class="empty">还没有任务记录</p>

    <table v-else class="tasks-table">
      <thead>
        <tr><th>类型</th><th>学员</th><th>状态</th><th>进度</th><th>更新时间</th></tr>
      </thead>
      <tbody>
        <!-- 单条任务行；progress 是 0–100 的整数，直接当作进度条宽度百分比使用 -->
        <tr v-for="task in rows" :key="task.id">
          <td>{{ KIND_LABEL[task.kind] ?? task.kind }}</td>
          <td class="email">{{ task.email }}</td>
          <td>
            <!-- 状态胶囊：class 取状态名小写（pending/running/done/failed），具体配色在样式中定义 -->
            <span class="chip" :class="task.status.toLowerCase()">{{ STATUS_LABEL[task.status] }}</span>
            <!-- 失败原因可能很长：正文截断 18 个字，完整信息放进 title 供悬停查看 -->
            <span v-if="task.error" class="err" :title="task.error">{{ task.error.slice(0, 18) }}</span>
          </td>
          <td class="progress">
            <!-- 进度条用内联 style 绑宽度，避免为每个百分比值预先生成样式类 -->
            <i><b :style="{ width: `${task.progress}%` }" /></i>
            <span class="num">{{ task.progress }}%</span>
            <small v-if="task.stage">{{ task.stage }}</small>
          </td>
          <td class="num time">{{ timeOf(task.updatedAt) }}</td>
        </tr>
      </tbody>
    </table>
  </section>
</template>

<style scoped>
.tasks-panel { padding: 22px; }
.tasks-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; margin-bottom: 16px; }
.tasks-head h2 { margin: 0 0 6px; font-family: var(--font-display); font-size: 20px; }
.tasks-head p { margin: 0; color: var(--text-2); font-size: 12.5px; }
.empty { margin: 0; padding: 24px 0; color: var(--text-3); font-size: 13px; text-align: center; }
.tasks-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.tasks-table th { padding: 10px 12px; border-bottom: 1px solid var(--line); color: var(--text-3); font-weight: 500; text-align: left; }
.tasks-table td { padding: 12px; border-bottom: 1px solid var(--line); color: var(--text-2); vertical-align: middle; }
.tasks-table tr:last-child td { border-bottom: 0; }
.email { max-width: 190px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.chip { display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: 11px; border: 1px solid var(--line); }
.chip.pending { color: #8a6d3b; border-color: #d8c39a; }
.chip.running { color: var(--accent-strong); border-color: var(--accent); }
.chip.done { color: #2f6b4f; border-color: #a8cdb8; }
.chip.failed { color: #a4342a; border-color: #d9a7a1; }
.err { margin-left: 6px; color: #a4342a; font-size: 11px; }
.progress { display: grid; grid-template-columns: 70px auto; align-items: center; gap: 8px; }
.progress i { position: relative; display: block; height: 3px; background: var(--track); border-radius: 999px; overflow: hidden; }
.progress i b { position: absolute; inset: 0 auto 0 0; background: var(--accent); border-radius: 999px; }
.progress small { grid-column: 1 / -1; color: var(--text-3); font-size: 11px; }
.time { color: var(--text-3); white-space: nowrap; }
.link { padding: 0; border: 0; background: none; color: var(--primary-hover); font-size: 12px; cursor: pointer; }
.link:disabled { opacity: .6; cursor: default; }
</style>
