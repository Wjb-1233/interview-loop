<script setup lang="ts">
import type { ScoreComparison, Scores } from '@/lib/types'
// 纯展示组件，不请求接口：comparison 由后端随训练计划一起下发（TrainingPlan.comparison），
// 是「同维度训练前 vs 复测后」的四维差值快照，scoreDeltas 已经是算好的差异，前端不再自行相减。
// showReportLinks 只在计划详情里开，报告页内嵌时会重复链接到同一批报告。
defineProps<{ comparison: ScoreComparison; showReportLinks?: boolean }>()
// 维度 key 必须与 types.ts 的 Scores 一致（后端返回的就是这四个键），这里只补中文名。
const labels: Record<keyof Scores, string> = { logic: '内容与逻辑', relevance: '贴合问题', correctness: '信息完整', concision: '表达干净' }
</script>
<template>
  <!-- 复测前后对比表：总分一行 + 四维表一次看完；scoreDeltas > 0 时补 + 号，负数自带负号 -->
  <section class="panel comparison"><h2>复测前后对比</h2><p>{{ comparison.baselineOverall }} → {{ comparison.retestOverall }} 分</p>
    <table><thead><tr><th>维度</th><th>训练前</th><th>复测后</th><th>变化</th></tr></thead><tbody><tr v-for="(label, key) in labels" :key="key"><th>{{ label }}</th><td>{{ comparison.baselineScores[key] }}</td><td>{{ comparison.retestScores[key] }}</td><td>{{ comparison.scoreDeltas[key] > 0 ? '+' : '' }}{{ comparison.scoreDeltas[key] }}</td></tr></tbody></table>
    <p>{{ comparison.recommendation }}</p>
    <!-- 两条报告链接分别跳到「训练前」与「复测」的原始报告，方便用户核对打分依据 -->
    <div v-if="showReportLinks" class="report-links"><RouterLink :to="`/report/${comparison.baselineSessionId}`">查看原训练报告 →</RouterLink><RouterLink :to="`/report/${comparison.retestSessionId}`">查看复测报告 →</RouterLink></div>
  </section>
</template>
<style scoped>.comparison { margin-top: 24px; padding: 22px; }.comparison table { width: 100%; text-align: left; }.comparison th, .comparison td { padding: 8px; }.report-links { display:flex;flex-wrap:wrap;gap:18px;font-size:12px;color:var(--accent-strong); }</style>
