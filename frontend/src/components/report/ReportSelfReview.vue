<script setup lang="ts">
import { computed, shallowRef, watch } from 'vue'
import { api, errorMessage } from '@/lib/api'
import type { TrainingSession } from '@/lib/types'
// 入口：session 提供渠道与已保存的自评，rounds 提供题号与题干，均由报告页传入
const props = defineProps<{ session: TrainingSession | null; rounds: Array<{ roundNo: number; question: string }> }>()
// 保存失败只上报错误，由父级统一提示，组件内不弹窗
const emit = defineEmits<{ error: [message: string] }>()
// 包成 computed，便于 watch 直接追踪 session 引用变化
const session = computed(() => props.session)
// 题干列表包成 computed，initSelfReview 在无逐题标记时回退使用
const rounds = computed(() => props.rounds)
// V-06：视频逐题自评（镜头位置 / 信息组织 / 开场收尾）
// 单题自评结构：三个勾选项 + 一句 200 字以内的备注
interface SelfReviewEntry { roundNo: number; camera: boolean; structure: boolean; opening: boolean; note: string }
// 自评表格存在 shallowRef：整表替换才需触发渲染，v-model 改的是同一数组里的对象字段
const selfReview = shallowRef<SelfReviewEntry[]>([])
// 本次会话是否至少保存成功过一次，用于切换按钮文案
const reviewSaved = shallowRef(false)
// 保存请求进行中：既控制按钮禁用，也作为防重复提交的并发锁
const reviewSaving = shallowRef(false)

// 初始化逐题自评：把服务端已存结果与本次题目按轮次合并
function initSelfReview(): void {
  // 题源优先用逐题标记（交付记录里的 marks），没有标记时才回退到题目文本
  const marks = session.value?.delivery?.marks ?? []
  // 用 Map 按轮次索引已存自评，合并时 O(1) 命中，避免双重循环
  const saved = new Map((session.value?.delivery?.selfReview ?? []).map((item) => [item.roundNo, item]))
  // 两种题源的轮次编号都从 1 开始，保证能按 roundNo 对齐
  const source = marks.length ? marks.map((mark, index) => ({ roundNo: index + 1, text: mark.text })) : rounds.value.map((round) => ({ roundNo: round.roundNo, text: round.question }))
  // 逐题生成表单行：命中已存记录就回填，否则用默认值补齐，防止 undefined 进入 v-model
  selfReview.value = source.map((item) => {
    const existing = saved.get(item.roundNo)
    return {
      roundNo: item.roundNo,
      camera: existing?.camera ?? false,
      structure: existing?.structure ?? false,
      opening: existing?.opening ?? false,
      note: existing?.note ?? '',
    }
  })
}

// 保存入口：整份自评一次性提交
async function saveSelfReview(): Promise<void> {
  // 并发锁：没有 session 或已有请求在飞时直接返回，防止重复点击造成覆盖写
  if (!session.value || reviewSaving.value) return
  // 先置 saving，让按钮立刻禁用并显示“保存中…”，挡住二次提交
  reviewSaving.value = true
  try {
    // PUT /training-sessions/:id/self-review，body 为 { items }，整表覆盖写入
    await api.put(`/training-sessions/${session.value.id}/self-review`, { items: selfReview.value })
    // 成功才置 saved，按钮文案随之变为“已保存 ✓ 再保存一次”
    reviewSaved.value = true
  // 失败只把错误消息抛给父级，本地已填内容保留不丢
  } catch (reason) {
    emit('error', errorMessage(reason))
  // 无论成败都释放 saving 锁，否则按钮会永久禁用
  } finally {
    reviewSaving.value = false
  }
}

// session 变化（首次加载或切换报告）时重建表单
watch(session, () => initSelfReview(), { immediate: true })


</script>
<template>
      <!-- 仅视频面试且存在题目时展示，非视频渠道没有镜头自评的意义 -->
      <section v-if="session?.channel === 'VIDEO' && selfReview.length" class="self-review panel">
        <header><h2>逐题自评</h2><span>回看录像后勾选，指标会随报告保存</span></header>
        <!-- 每题一行：三个勾选项 + 可选备注 -->
        <ul>
          <li v-for="item in selfReview" :key="item.roundNo">
            <span class="num">第 {{ item.roundNo }} 题</span>
            <!-- 三个布尔项直接 v-model 到本地数组，勾选只改内存，点保存才落库 -->
            <label><input v-model="item.camera" type="checkbox" /> 镜头位置合适</label>
            <label><input v-model="item.structure" type="checkbox" /> 信息有结构</label>
            <label><input v-model="item.opening" type="checkbox" /> 开场与收尾清楚</label>
            <!-- 备注限 200 字，与后端字段长度约束保持一致 -->
            <input v-model="item.note" class="field note" maxlength="200" placeholder="补充一句（可选）" />
          </li>
        </ul>
        <!-- 保存入口：saving 时禁用，防止并发重复提交 -->
        <button class="button secondary" type="button" :disabled="reviewSaving" @click="saveSelfReview">
          <!-- 按钮文案三态：保存中 / 已保存 / 首次保存 -->
          {{ reviewSaving ? '保存中…' : reviewSaved ? '已保存 ✓ 再保存一次' : '保存自评' }}
        </button>
      </section>
</template>
<style scoped>
.self-review header { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; }
.self-review h2 { margin: 0; }
.self-review header span { color: var(--text-3); font-size: 11.5px; }
.self-review ul { list-style: none; margin: 14px 0; padding: 0; display: grid; gap: 10px; }
.self-review li { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; padding: 10px 12px; border: 1px solid var(--border); border-radius: 8px; }
.self-review li .num { color: var(--text-3); font-size: 11.5px; }
.self-review label { display: inline-flex; align-items: center; gap: 5px; color: var(--text-2); font-size: 12px; }
.self-review .note { margin-left: auto; min-width: 180px; max-width: 260px; }
.self-review h2 { font-size:18px;font-weight:600; }.self-review header span { display:none; }
</style>
