<script setup lang="ts">
import { computed } from 'vue'

import type { Scores } from '@/lib/types'

// 入口：scores 为本次四维分，previous 为上次四维分（可为空），quiet 为紧凑模式（半径缩小一档）
const props = withDefaults(defineProps<{ scores: Scores; quiet?: boolean; previous?: Scores | null }>(), { quiet: false, previous: null })

// 四个顶点及其中文名；数组顺序决定图形朝向（从正上方开始顺时针）
const AXES: Array<{ key: keyof Scores; label: string }> = [
  { key: 'logic', label: '内容与逻辑' },
  { key: 'correctness', label: '信息完整' },
  { key: 'concision', label: '表达干净' },
  { key: 'relevance', label: '贴合问题' },
]

// 画布几何常量：中心点、外圈半径、标签半径；两个半径都随 quiet 缩小，避免紧凑模式标签出界
const CX = 140
const CY = 116
const RADIUS = props.quiet ? 72 : 80
const LABEL_RADIUS = props.quiet ? 92 : 100

// 极坐标转直角坐标：-π/2 让第一个顶点落在正上方，2π/4 均分角度
function point(index: number, radius: number): { x: number; y: number } {
  const angle = -Math.PI / 2 + (index * 2 * Math.PI) / AXES.length
  return { x: CX + Math.cos(angle) * radius, y: CY + Math.sin(angle) * radius }
}

// 把某个半径下的四顶点拼成 SVG polygon 需要的 points 串（先 toFixed 再拼接，避免坐标过长）
function polygon(radius: number): string {
  return AXES.map((_, index) => {
    const { x, y } = point(index, radius)
    return `${x.toFixed(1)},${y.toFixed(1)}`
  }).join(' ')
}

// 4 层同心网格环，半径按 1/4 等分递进，充当 1~4 分的刻度参考
const rings = computed(() => [1, 2, 3, 4].map((step) => ({ radius: (RADIUS * step) / 4, points: polygon((RADIUS * step) / 4) })))
// 从中心指向四个顶点的轴线
const spokes = computed(() => AXES.map((_, index) => point(index, RADIUS)))

// 本次得分多边形：每个维度按 value/5 的比例取半径
const shape = computed(() => {
  return AXES.map((axis, index) => {
    // 分数夹在 0~5，非数字按 0，避免脏数据把顶点画到画布外
    const value = Math.max(0, Math.min(5, Number(props.scores[axis.key]) || 0))
    const { x, y } = point(index, (RADIUS * value) / 5)
    return { x: Number(x.toFixed(1)), y: Number(y.toFixed(1)) }
  })
})
// 顶点坐标拼成多边形 points
const shapePoints = computed(() => shape.value.map((p) => `${p.x},${p.y}`).join(' '))

// 上一次的四维形状，与本次叠在同一张雷达图上
// 上次得分多边形；没有上次数据时返回空串，模板用 v-if 跳过渲染
const previousPoints = computed(() => {
  const before = props.previous
  if (!before) return ''
  return AXES.map((axis, index) => {
    // 同样做 0~5 夹取与数值兜底，保证两次图形共用同一比例尺、可直接比较
    const value = Math.max(0, Math.min(5, Number(before[axis.key]) || 0))
    const { x, y } = point(index, (RADIUS * value) / 5)
    return `${x.toFixed(1)},${y.toFixed(1)}`
  }).join(' ')
})

// 轴标签位置：半径比网格更大，避免文字压在网格线上
const labels = computed(() => AXES.map((axis, index) => {
  const { x, y } = point(index, LABEL_RADIUS)
  // 顶部标签居中，右侧标签左对齐，左侧标签右对齐，防止文字互相重叠
  const anchor = index === 0 ? 'middle' : index < 3 ? 'start' : 'end'
  // 按对齐方向做几像素水平偏移，让锚点落点与视觉重心一致
  const dx = anchor === 'start' ? 6 : anchor === 'end' ? -6 : 0
  // 顶部标签上移一点，其余下移，使文字与轴线垂直居中
  const dy = index === 0 ? -2 : 4
  return { label: axis.label, x: Number((x + dx).toFixed(1)), y: Number((y + dy).toFixed(1)), anchor }
}))
</script>

<template>
  <svg
    class="radar"
    :class="{ quiet }"
    viewBox="0 0 280 244"
    role="img"
    aria-label="四维沟通能力雷达图"
  >
    <!-- 网格层：同心多边形 + 轴线，最外环单独加粗作为满分边界 -->
    <g class="grid">
      <polygon
        v-for="(ring, index) in rings"
        :key="`ring-${index}`"
        :points="ring.points"
        :class="[`ring-${index + 1}`, { outer: index === rings.length - 1 }]"
      />
      <!-- 每个顶点到中心的轴线，与网格环一起构成雷达图骨架 -->
      <line
        v-for="(spoke, index) in spokes"
        :key="`spoke-${index}`"
        :x1="CX"
        :y1="CY"
        :x2="spoke.x.toFixed(1)"
        :y2="spoke.y.toFixed(1)"
      />
    </g>

    <!-- 上次形状用虚线叠加：与本次同比例尺，可直接看出进退 -->
    <polygon v-if="previousPoints" class="shape previous" :points="previousPoints" />
    <!-- 本次形状：实线填充，进入页面时由 CSS 放大动画展开 -->
    <polygon class="shape" :points="shapePoints" />
    <!-- 顶点圆点：animationDelay 依次递增，形成逐个弹出的节奏 -->
    <circle
      v-for="(vertex, index) in shape"
      :key="`vertex-${index}`"
      class="vertex"
      :cx="vertex.x"
      :cy="vertex.y"
      r="2.6"
      :style="{ animationDelay: `${240 + index * 70}ms` }"
    />
    <!-- 中心点，兼作网格的视觉锚点 -->
    <circle class="core" :cx="CX" :cy="CY" r="1.6" />

    <!-- 四个维度名 -->
    <g class="labels">
      <text
        v-for="item in labels"
        :key="item.label"
        :x="item.x"
        :y="item.y"
        :text-anchor="item.anchor"
      >{{ item.label }}</text>
    </g>
  </svg>
</template>

<style scoped>
.radar { display: block; width: 100%; height: auto; max-width: 340px; margin: 0 auto; overflow: visible; }
.grid polygon { fill: none; stroke: var(--radar-grid); stroke-width: 1; }
.grid polygon.outer { stroke: var(--radar-grid-outer); }
.grid line { stroke: var(--radar-grid); stroke-width: 1; }
.shape {
  fill: var(--radar-fill);
  stroke: var(--radar-stroke);
  stroke-width: 1.2;
  stroke-linejoin: round;
  transition: all .5s var(--ease);
}
.vertex { fill: var(--chart-dot); }
.core { fill: var(--text-3); }
.labels text {
  fill: var(--text-3);
  font-family: var(--font-ui);
  font-size: 11px;
  letter-spacing: .12em;
}
.quiet .labels text { fill: var(--text-3); }
.shape.previous {
  fill: none;
  stroke: var(--text-3);
  stroke-dasharray: 5 4;
  stroke-width: 1.2;
  opacity: .65;
  animation: none;
}
.shape {
  transform-origin: 140px 116px;
  animation: radar-grow .68s cubic-bezier(.22, .8, .28, 1) both;
}
.vertex {
  opacity: 0;
  animation: vertex-pop .38s cubic-bezier(.22, .8, .28, 1) both;
}
.grid { animation: radar-fade .5s ease both; }
.labels text { animation: radar-fade .5s ease both; }

@keyframes radar-grow {
  from { transform: scale(.12); opacity: 0; }
  60% { opacity: 1; }
  to { transform: scale(1); opacity: 1; }
}
@keyframes vertex-pop {
  from { opacity: 0; transform: scale(.4); transform-box: fill-box; transform-origin: center; }
  to { opacity: 1; transform: scale(1); transform-box: fill-box; transform-origin: center; }
}
@keyframes radar-fade {
  from { opacity: 0; }
  to { opacity: 1; }
}

@media (prefers-reduced-motion: reduce) {
  .shape { transition: none; animation: none; }
  .vertex, .grid, .labels text { animation: none; opacity: 1; }
}
</style>
