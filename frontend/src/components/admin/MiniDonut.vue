<script setup lang="ts">
import { computed } from 'vue'
const props = withDefaults(
  defineProps<{ value: number; total: number; label?: string; caption?: string; size?: number; tone?: 'accent' | 'warn' }>(),
  { label: '', caption: '', size: 96, tone: 'accent' },
)
// 占用比例，先钳到 0~1：后端偶发 total 为 0 或 value 溢出时也不会画出超过一圈的弧
const ratio = computed(() => (props.total > 0 ? Math.max(0, Math.min(1, props.value / props.total)) : 0))
// 半径留 8px 给描边宽度，避免粗线被 viewBox 边缘裁掉
const radius = computed(() => props.size / 2 - 8)
// 圆周长：dasharray 的第二个值，也是弧长的换算基数
const circumference = computed(() => 2 * Math.PI * radius.value)
// stroke-dasharray = "已画弧长 剩余周长"：只有第一段用颜色画出来，剩下的留空
const dash = computed(() => (ratio.value * circumference.value).toFixed(1) + ' ' + circumference.value.toFixed(1))
// 圆心坐标，正方形 viewBox 下 cx=cy=边界/2
const center = computed(() => props.size / 2)
// 环心文字：显式传 label 时用它，否则显示百分比
const text = computed(() => props.label || Math.round(ratio.value * 100) + '%')
</script>

<template>
  <!-- 容器：tone 决定主色（accent 正常 / warn 告警），宽度跟 size 走 -->
  <div class="mini-donut" :class="tone" :style="{ width: size + 'px' }">
    <!-- 纯 SVG 绘制，role=img + aria-label 让环心文字同时充当无障碍名称 -->
    <svg :width="size" :height="size" :viewBox="'0 0 ' + size + ' ' + size" role="img" :aria-label="text">
      <!-- 底圈：画满一整圈当作轨道 -->
      <circle :cx="center" :cy="center" :r="radius" fill="none" stroke="var(--overlay-1, rgba(0,0,0,.06))" stroke-width="8" />
      <!-- 进度弧：ratio 为 0 时直接不渲染（dasharray 全 0 仍会留一个小圆点）；rotate(-90) 让弧从 12 点方向起始 -->
      <circle v-if="ratio > 0" :cx="center" :cy="center" :r="radius" fill="none" stroke="currentColor" stroke-width="8" stroke-linecap="round"
        :stroke-dasharray="dash" :transform="'rotate(-90 ' + center + ' ' + center + ')'" />
      <text :x="center" :y="center + 5" text-anchor="middle" class="donut-text">{{ text }}</text>
    </svg>
    <!-- 环下方的说明文字 -->
    <p v-if="caption" class="donut-caption">{{ caption }}</p>
  </div>
</template>

<style scoped>
.mini-donut { display: grid; justify-items: center; gap: 6px; color: var(--accent); }
.mini-donut.warn { color: var(--danger, #b23b2e); }
.donut-text { fill: var(--text); font-size: 15px; font-weight: 650; }
.donut-caption { margin: 0; color: var(--text-3); font-size: 11.5px; text-align: center; }
</style>
