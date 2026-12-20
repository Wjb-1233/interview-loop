<script setup lang="ts">
import { computed, shallowRef } from 'vue'
import type { Scores } from '@/lib/types'
import ScoreTrend from '@/components/report/ScoreTrend.vue'
import { trainingDate } from '@/lib/dashboard'
import type { DashboardData } from '@/lib/dashboard'
const props = defineProps<{ data: DashboardData }>()
const options = { overall: '综合', logic: '内容与逻辑', relevance: '贴合问题', correctness: '信息完整', concision: '表达干净' }
const selected = shallowRef<'overall' | keyof Scores>('overall')
const points = computed(() => {
  const key = selected.value
  if (key === 'overall') return props.data.trends
  return props.data.trends.map(point => ({ ...point, score: point.dimensions[key] }))
})
const total = computed(() => selected.value === 'overall' ? 100 : 5)
</script>
<template>
  <section class="trend panel" aria-labelledby="growth-trend-title">
    <header><h3 id="growth-trend-title">同条件成绩趋势</h3><span>共 {{ data.formalEvaluationCount }} 次正式评分 · 展示最近 {{ data.sampleCount }} 次</span></header>
    <template v-if="data.trends.length >= 2">
      <div class="trend-tabs" role="group" aria-label="选择趋势维度">
        <button v-for="(title, key) in options" :key="key" type="button"
          :aria-pressed="selected === key" @click="selected = key">{{ title }}</button>
        <span aria-live="polite">{{ options[selected] }} · 满分 {{ total }} 分</span>
      </div>
      <ScoreTrend compact :label="selected === 'overall' ? '同条件正式评分趋势' : options[selected] + '评分趋势'"
        :points="points" :maximum="total" />
    </template>
    <p v-else class="insufficient" role="status">已有 {{ data.sampleCount }} 次同条件正式评分，达到 {{ data.minimumTrendSamples }} 次才会展示趋势。记录不足，暂不判断成长。</p>
    <p v-if="data.trends.length >= 2 && !data.trendReady" class="insufficient" role="status">图上只有 {{ data.sampleCount }} 次正式评分，样本不足 {{ data.minimumTrendSamples }} 次，仅展示走势，暂不判断成长。</p>
    <details v-if="data.trends.length"><summary>查看这组训练记录</summary><ul><li v-for="point in [...points].reverse()" :key="point.sessionId"><RouterLink :to="`/report/${point.sessionId}`">{{ trainingDate(point.date) }}<strong>{{ point.score }} 分</strong><span>查看报告 →</span></RouterLink></li></ul></details>
  </section>
</template>
<style scoped>
.trend { padding:22px;margin-top:24px; }header { display:flex;justify-content:space-between;gap:14px;flex-wrap:wrap;align-items:center; }h3 { margin:0;font-size:16px; }header span { font-size:12px;color:var(--text-3);line-height:1.8; }.insufficient { margin:24px 0;padding:16px;background:var(--bg-2);font-size:13px;line-height:1.8; }summary { font-size:12px;cursor:pointer;color:var(--accent-strong); }ul { list-style:none;padding:0;margin:12px 0 0;max-height:260px;overflow:auto; }li a { display:flex;flex-wrap:wrap;gap:16px;justify-content:space-between;padding:10px 0;border-bottom:1px solid var(--divider);font-size:12px;color:var(--text-2); }li span { color:var(--accent-strong); }
.trend-tabs { margin:18px 0 4px; display:flex; flex-wrap:wrap; gap:6px; align-items:center }
.trend-tabs button { padding:8px 13px; border-radius:var(--radius-sm); border:1px solid var(--border); color:var(--text-2); background:var(--card); cursor:pointer; font-size:13px }
.trend-tabs button[aria-pressed=true] { background:var(--accent-soft); color:var(--accent-strong); border-color:var(--accent); font-weight:600 }
.trend-tabs span { margin-left:auto; color:var(--text-3); font-size:12px }
.trend { --chart-line:var(--accent); --chart-dot:var(--accent-strong) }
</style>
