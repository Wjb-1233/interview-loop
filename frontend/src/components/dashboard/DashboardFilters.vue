<script setup lang="ts">
import { channelLabels, depthLabels, trainingDate } from '@/lib/dashboard'
import type { DashboardData, DashboardFilters } from '@/lib/dashboard'
// 父级传入四个筛选值、可选场景/参考训练列表与加载态；本组件不持有状态，只渲染并向上派发变更
defineProps<{ filters: DashboardFilters; options: DashboardData['filterOptions']; loading: boolean }>()
// 变更只交给父级处理：update 传增量 patch，reset 表示回到自动匹配；真正的请求由父级 useDashboard 触发
defineEmits<{ update: [patch: Partial<DashboardFilters>]; reset: [] }>()
</script>
<template>
  <!-- 折叠面板：默认收起，避免筛选器占用看板首屏；展开后才暴露比较条件 -->
  <details class="comparison-filters">
    <summary>调整比较范围</summary>
    <!-- 四个下拉分别对应 GET /dashboard 的 channel / scene_id / depth / anchor_session_id 查询参数 -->
    <div class="filter-grid">
      <!-- 训练方式：change 时仅派发 update({ channel })；空值表示交给后端自动挑选可比较的方式 -->
      <label>训练方式<select aria-label="比较训练方式" :value="filters.channel" class="field" @change="$emit('update', { channel: ($event.target as HTMLSelectElement).value })"><option value="">自动选择方式</option><option v-for="(label, key) in channelLabels" :key="key" :value="key">{{ label }}</option></select></label>
      <!-- 面试场景：选项来自后端 filterOptions.scenes，即当前账号可选场景，前端不再请求 -->
      <label>面试场景<select aria-label="比较面试场景" :value="filters.sceneId" class="field" @change="$emit('update', { sceneId: ($event.target as HTMLSelectElement).value })"><option value="">自动选择场景</option><option v-for="scene in options.scenes" :key="scene.id" :value="scene.id">{{ scene.title }}</option></select></label>
      <!-- 追问强度：STANDARD/THREE_LAYER/PRESSURE，与方式、场景一并决定同条件分组口径 -->
      <label>追问强度<select aria-label="比较追问强度" :value="filters.depth" class="field" @change="$emit('update', { depth: ($event.target as HTMLSelectElement).value })"><option value="">自动选择强度</option><option v-for="(label, key) in depthLabels" :key="key" :value="key">{{ label }}</option></select></label>
      <!-- 参考训练（锚点会话）：决定整组比较的基准；loading 时禁用，防止请求进行中改条件导致返回结果与界面条件错配 -->
      <label class="reference">参考训练<select aria-label="参考训练" :value="filters.anchorSessionId" class="field" :disabled="loading" @change="$emit('update', { anchorSessionId: ($event.target as HTMLSelectElement).value })"><option value="">使用范围内最近一次</option><option v-for="item in options.anchors" :key="item.anchorSessionId" :value="item.anchorSessionId">{{ trainingDate(item.trainedAt) }} · {{ item.sceneTitle }} · {{ channelLabels[item.channel] }} · {{ depthLabels[item.depth] }}</option></select></label>
    </div>
    <!-- 恢复自动匹配：父级清空四个条件后会重新拉取看板数据 -->
    <button class="button secondary" type="button" @click="$emit('reset')">恢复自动匹配</button>
  </details>
</template>
<style scoped>
.comparison-filters { margin:16px 0 22px; }.comparison-filters summary { cursor:pointer;font-size:13px;color:var(--accent-strong); }.filter-grid { display:grid;grid-template-columns:1fr 1.4fr;gap:12px;margin:12px 0 14px; }label { display:grid;gap:7px;font-size:12px;color:var(--text-2); }.reference { grid-column:1/-1; }select { min-width:0;width:100%; }
</style>
