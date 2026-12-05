<script setup lang="ts">
import { computed } from 'vue'
interface Point { label: string; value: number }
const props = withDefaults(defineProps<{ points: Point[]; height?: number }>(), { height: 120 })
// viewBox 固定 480 宽、配合 preserveAspectRatio="none"：曲线按容器宽度拉伸，不留空白
const width = 480
// 四边留白：避免首尾点和描边贴边被裁
const pad = 10
// 归一化峰值，兜底 1 让空数据和全 0 数据都画成贴底直线而不是除零
const peak = computed(() => Math.max(1, ...props.points.map((p) => p.value)))
// 数据点换算成 SVG 坐标：x 在可用宽度上等距均分，y 先按峰值归一化再翻转（SVG 的 y 轴向下）
const coords = computed(() => props.points.map((p, index) => {
  const x = pad + (index * (width - pad * 2)) / Math.max(1, props.points.length - 1)
  const y = props.height - pad - (p.value / peak.value) * (props.height - pad * 2)
  return { x: Number(x.toFixed(1)), y: Number(y.toFixed(1)), label: p.label }
}))
// 折线路径：首点 M，其余点 L，拼成一条 SVG path
const path = computed(() => coords.value.map((c, i) => (i === 0 ? 'M' : 'L') + c.x + ' ' + c.y).join(' '))
// 填充区域：在折线基础上补两段直线回到底边首尾，闭合后用于渐隐填充；无数据时返回空串由 SVG 忽略
const area = computed(() => {
  if (!coords.value.length) return ''
  const first = coords.value[0]
  const last = coords.value[coords.value.length - 1]
  return path.value + ' L' + last.x + ' ' + (props.height - pad) + ' L' + first.x + ' ' + (props.height - pad) + ' Z'
})
</script>

<template>
  <!-- 折线图外层：上方 SVG 曲线，下方一行等分轴标签 -->
  <div class="mini-line">
    <svg :viewBox="'0 0 ' + width + ' ' + height" :height="height" preserveAspectRatio="none" role="img" aria-label="趋势">
      <path :d="area" class="area" />
      <path :d="path" class="stroke" />
      <circle v-for="c in coords" :key="c.label + c.x" :cx="c.x" :cy="c.y" r="2.6" class="dot" />
    </svg>
    <!-- 轴标签与数据点同源同序，flex 等分保证每段与点对齐 -->
    <div class="mini-line-axis"><span v-for="c in coords" :key="'l' + c.x">{{ c.label }}</span></div>
  </div>
</template>

<style scoped>
.mini-line { display: grid; gap: 8px; }
.mini-line svg { width: 100%; display: block; }
.area { fill: var(--accent-soft, #ecd6cb); opacity: .55; }
.stroke { fill: none; stroke: var(--accent); stroke-width: 2; stroke-linejoin: round; }
.dot { fill: var(--accent); }
.mini-line-axis { display: flex; justify-content: space-between; color: var(--text-3); font-size: 11px; }
.mini-line-axis span { flex: 1 1 0; text-align: center; overflow: hidden; white-space: nowrap; }
</style>
