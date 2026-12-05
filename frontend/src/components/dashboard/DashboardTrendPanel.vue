<script setup lang="ts">
import ScoreTrend from '@/components/report/ScoreTrend.vue'
import { trainingDate } from '@/lib/dashboard'
import type { DashboardData } from '@/lib/dashboard'
defineProps<{ data: DashboardData }>()
</script>
<template>
  <!-- 同条件成绩趋势：points 直接复用报告模块的 ScoreTrend，compact 为看板内的紧凑样式 -->
  <section class="trend panel" aria-labelledby="growth-trend-title">
    <!-- 正式评分总数与本次展示条数分开写，避免用户把“展示最近 N 次”误读成“总共只有 N 次” -->
    <header><h3 id="growth-trend-title">同条件成绩趋势</h3><span>共 {{ data.formalEvaluationCount }} 次正式评分 · 展示最近 {{ data.sampleCount }} 次</span></header>
    <!-- 少于 2 个点构不成趋势，故门槛判断放在这里，样本口径由后端 trends 决定 -->
    <ScoreTrend v-if="data.trends.length >= 2" compact label="同条件正式评分趋势" :points="data.trends" />
    <!-- 样本不足的说明：明确“暂不判断成长”，避免 1 个点被当成趋势 -->
    <p v-else class="insufficient" role="status">已有 {{ data.sampleCount }} 次同条件正式评分，达到 {{ data.minimumTrendSamples }} 次才会展示趋势。记录不足，暂不判断成长。</p>
    <!-- trendReady=false 表示已过 2 点门槛但未达后端 minimumTrendSamples：只画走势不给成长结论 -->
    <p v-if="data.trends.length >= 2 && !data.trendReady" class="insufficient" role="status">图上只有 {{ data.sampleCount }} 次正式评分，样本不足 {{ data.minimumTrendSamples }} 次，仅展示走势，暂不判断成长。</p>
    <!-- 明细列表按最新在前：先展开成新数组再 reverse，避免直接改动 props.trends -->
    <details v-if="data.trends.length"><summary>查看这组训练记录</summary><ul><li v-for="point in [...data.trends].reverse()" :key="point.sessionId"><RouterLink :to="`/report/${point.sessionId}`">{{ trainingDate(point.date) }}<strong>{{ point.score }} 分</strong><span>查看报告 →</span></RouterLink></li></ul></details>
  </section>
</template>
<style scoped>
.trend { padding:22px;margin-top:24px; }header { display:flex;justify-content:space-between;gap:14px;flex-wrap:wrap;align-items:center; }h3 { margin:0;font-size:16px; }header span { font-size:12px;color:var(--text-3);line-height:1.8; }.insufficient { margin:24px 0;padding:16px;background:var(--bg-2);font-size:13px;line-height:1.8; }summary { font-size:12px;cursor:pointer;color:var(--accent-strong); }ul { list-style:none;padding:0;margin:12px 0 0;max-height:260px;overflow:auto; }li a { display:flex;flex-wrap:wrap;gap:16px;justify-content:space-between;padding:10px 0;border-bottom:1px solid var(--divider);font-size:12px;color:var(--text-2); }li span { color:var(--accent-strong); }
</style>
