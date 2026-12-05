<script setup lang="ts">
import { computed } from 'vue'
import DashboardAbilityPanel from './DashboardAbilityPanel.vue'
import DashboardScoreFeature from './DashboardScoreFeature.vue'
import DashboardFilters from './DashboardFilters.vue'
import DashboardTrendPanel from './DashboardTrendPanel.vue'
import DashboardDeliveryPanel from './DashboardDeliveryPanel.vue'
import { channelLabels, depthLabels } from '@/lib/dashboard'
import type { DashboardData, DashboardFilters as Filters } from '@/lib/dashboard'
const props = defineProps<{ data: DashboardData; filters: Filters; loading: boolean; error: string }>()
defineEmits<{ update: [patch: Partial<Filters>]; reset: []; retry: [] }>()
// 当前提升重点：后端 weaknesses 已按失分程度排序，取第一项；没有弱点时按有无样本退化为“综合巩固”或“等待训练”
const focus = computed(() => props.data.weaknesses[0]?.dimension ?? (props.data.recentSampleCount ? '综合巩固' : '等待训练'))
</script>
<template>
  <!-- 同条件成长分析容器：aria-busy 绑定 loading，让读屏知道内容正在刷新 -->
  <section class="growth" aria-labelledby="growth-title" :aria-busy="loading">
    <header><h2 id="growth-title">同条件成长分析</h2></header>
    <!-- 筛选器只派发 update/reset，父级 useDashboard 才发请求；本面板负责在错误、加载、无数据之间切换 -->
    <DashboardFilters :filters="filters" :options="data.filterOptions" :loading="loading" @update="$emit('update', $event)" @reset="$emit('reset')" />
    <!-- 请求失败：横幅覆盖旧数据，retry 回到父级 load() 重新拉取 -->
    <div v-if="error" class="error-banner" role="alert">{{ error }} <button type="button" class="button secondary" @click="$emit('retry')">重新加载</button></div>
    <!-- 加载中先占位，避免条件切换时旧结果与新请求混排造成误读 -->
    <p v-else-if="loading" class="scope panel" role="status">正在匹配可比较的训练记录…</p>
    <!-- 必须同时有比较条件与最近成绩才算“可比较”：任一缺失就落到下方空态，而不是画出半张图 -->
    <template v-else-if="data.condition && data.latestScore !== null">
      <!-- 条件说明：把后端 DashboardReference 摊平成可核对标签，让用户明确这组分数只在同场景/同方式/同强度下可比 -->
      <div class="scope panel" role="status"><strong>{{ data.condition.sceneTitle }}</strong><p>{{ channelLabels[data.condition.channel] }} · {{ depthLabels[data.condition.depth] }} · {{ data.condition.mode === 'DRILL' ? '专项深挖模式' : '标准模式' }} · {{ data.condition.hasResume ? '沿用相同简历内容' : '未上传简历' }} · {{ data.condition.hasJd ? '沿用相同岗位 JD' : '未填写岗位 JD' }}</p><small>本组只包含条件一致的正式评分；参考训练决定分组，成绩取组内最近记录。</small></div>
      <!-- 主成绩块：最近一次分数、近 N 次均分、提升重点与报告入口 -->
      <DashboardScoreFeature :latest-score="data.latestScore" :latest-session-id="data.latestSessionId" :recent-average="data.recentAverage" :recent-sample-count="data.recentSampleCount" :focus="focus" :last-trained-at="data.latestTrainingAt" />
      <!-- 四维能力：仅当后端算出同条件均分维度时才渲染；weaknesses 透传用于“练习关注点” -->
      <DashboardAbilityPanel v-if="data.averageDimensions" :scores="data.averageDimensions" :focus="focus" :sample-count="data.recentSampleCount" :weaknesses="data.weaknesses" />
      <!-- 趋势：样本不足的判断在子组件内完成，这里直接透传整份数据避免重复计算口径 -->
      <DashboardTrendPanel :data="data" />
      <!-- 语音/镜头表现：纯文字训练没有观测数据，delivery 为 null 时整块不渲染 -->
      <DashboardDeliveryPanel v-if="data.delivery" :delivery="data.delivery" />
    </template>
    <!-- 空态：说明待重评、证据不足与规则评分不进成长统计，避免用户以为记录丢失 -->
    <div v-else class="scope panel" role="status"><strong>这个范围内暂无正式评分</strong><p>可以恢复自动匹配，或完成一次新的训练。待重评、证据不足及规则评分保留在训练记录中，暂不参与成长统计。</p></div>
  </section>
</template>
<style scoped>
.growth { margin-top:34px; }header h2 { margin:0;font-size:18px;font-weight:600; }.scope { padding:18px 22px;margin-bottom:18px; }.scope strong { font-size:14px;font-weight:600; }.scope p { font-size:12px;line-height:1.8;margin:8px 0;color:var(--text-2); }.scope small { color:var(--text-3);font-size:11px; }.growth :deep(.ability) { margin-top:24px; }
</style>
