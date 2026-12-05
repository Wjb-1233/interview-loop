<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, shallowRef, useTemplateRef } from 'vue'

import type { Scores } from '@/lib/types'

// 入口：points 为按时间升序的历史点（日期 / 综合分 / 四维），compact 控制高度，label 用作无障碍标题
const props = withDefaults(defineProps<{
  points: Array<{ date: string; score: number; dimensions: Scores }>
  compact?: boolean
  label?: string
}>(), { compact: false, label: '历史训练综合评分趋势' })

// 容器 ref：用来测量实际像素宽度，让 SVG 跟随布局，而不是写死宽度
const host = useTemplateRef<HTMLDivElement>('host')
// 当前绘图宽度；初始 420 是首帧（尚未测量）的兜底值
const width = shallowRef(420)

// 高度按 compact 二选一，宽度自适应
const height = computed(() => (props.compact ? 152 : 216))
// 绘图区内边距常量：左侧留刻度，底部留日期标签
const PAD_LEFT = 26
const PAD_RIGHT = 10
const PAD_TOP = 14
const PAD_BOTTOM = 26

// 渐变 id 带随机后缀：同一个页面可能有多张趋势图，避免 <defs> 里的渐变互相串色
const gradientId = `trend-fill-${Math.random().toString(36).slice(2, 8)}`

// 把每个数据点换算成画布坐标
const coords = computed(() => {
  const list = props.points
  if (!list.length) return []
  // 绘图区尺寸；容器极窄时给最小宽高，避免除零和图形塌陷
  const innerW = Math.max(40, width.value - PAD_LEFT - PAD_RIGHT)
  const innerH = Math.max(30, height.value - PAD_TOP - PAD_BOTTOM)
  // 横向步长；只有一个点时 step 为 0，此时改用居中绘制
  const step = list.length > 1 ? innerW / (list.length - 1) : 0
  return list.map((point, index) => {
    // 分数夹在 0~100，非数字按 0，防止脏数据把点画到画布外
    const value = Math.max(0, Math.min(100, Number(point.score) || 0))
    return {
      // y 轴向下，所以用绘图区高度减去比例高度
      x: PAD_LEFT + (list.length > 1 ? step * index : innerW / 2),
      y: PAD_TOP + innerH - (value / 100) * innerH,
      value,
      date: point.date,
    }
  })
})

// 折线路径：首点用 M，其余用 L 连成一条折线
const linePath = computed(() => coords.value.map((point, index) => `${index === 0 ? 'M' : 'L'}${point.x.toFixed(1)} ${point.y.toFixed(1)}`).join(' '))

// 面积路径：折线末尾回折到底边、再连回首点并闭合
const areaPath = computed(() => {
  const list = coords.value
  if (!list.length) return ''
  // 面积底边所在的 y 坐标
  const baseline = height.value - PAD_BOTTOM
  return `${linePath.value} L${list[list.length - 1].x.toFixed(1)} ${baseline} L${list[0].x.toFixed(1)} ${baseline} Z`
})

// 0 / 50 / 100 三条水平参考线，同时给出左侧刻度文字位置
const gridLines = computed(() => [0, 50, 100].map((value) => ({
  value,
  y: PAD_TOP + (height.value - PAD_TOP - PAD_BOTTOM) * (1 - value / 100),
})))

// 横轴日期标签：点太密时抽稀，避免文字叠在一起
const dateLabels = computed(() => {
  const list = coords.value
  if (!list.length) return []
  // 最多显示约 5 个标签，按步长抽稀
  const stride = Math.max(1, Math.ceil(list.length / 5))
  return list
    .map((point, index) => ({ point, index }))
    // 保留步长命中的点，并强制保留最后一个点，让末端时间始终可见
    .filter((item) => item.index % stride === 0 || item.index === list.length - 1)
    .map((item) => ({
      // x 夹在绘图区内，防止收尾标签溢出画布
      x: Math.min(width.value - PAD_RIGHT - 12, Math.max(PAD_LEFT + 4, item.point.x)),
      y: height.value - 9,
      text: new Date(item.point.date).toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' }),
    }))
})

// 容器尺寸观察者；组件卸载必须断开，否则会持有已销毁的 DOM
let observer: ResizeObserver | null = null

// 挂载后先量一次宽度，再交给 ResizeObserver 跟随后续变化
onMounted(() => {
  if (!host.value) return
  // clientWidth 为 0（隐藏或尚未布局）时回退 420，避免算出 0 宽
  width.value = Math.max(220, host.value.clientWidth || 420)
  // 容器宽度变化时同步 viewBox 宽度，折线随之重排
  observer = new ResizeObserver((entries) => {
    const next = entries[0]?.contentRect.width
    // 变化小于 1px 不写回，过滤亚像素抖动导致的重复渲染
    if (next && Math.abs(next - width.value) > 1) width.value = next
  })
  // 开始观察容器
  observer.observe(host.value)
})

// 卸载时断开观察，防止内存泄漏
onBeforeUnmount(() => observer?.disconnect())
</script>

<template>
  <div ref="host" class="trend-host" :class="{ compact }">
    <!-- viewBox 与 width/height 同步尺寸；preserveAspectRatio=none 让图形填满容器 -->
    <svg
      :viewBox="`0 0 ${width} ${height}`"
      :width="width"
      :height="height"
      preserveAspectRatio="none"
      role="img"
      :aria-label="label"
    >
      <!-- 面积渐变：用本实例专属 id 引用，避免多图共用 -->
      <defs>
        <linearGradient :id="gradientId" x1="0" y1="0" x2="0" y2="1">
          <stop class="stop-top" offset="0%" />
          <stop class="stop-bottom" offset="100%" />
        </linearGradient>
      </defs>

      <!-- 水平网格线与左侧 0/50/100 刻度 -->
      <g class="grid">
        <line v-for="line in gridLines" :key="line.value" :x1="PAD_LEFT" :x2="width - PAD_RIGHT" :y1="line.y" :y2="line.y" />
        <text v-for="line in gridLines" :key="`t-${line.value}`" class="axis" :x="PAD_LEFT - 8" :y="line.y + 3.5" text-anchor="end">{{ line.value }}</text>
      </g>

      <!-- 面积填充层，位于折线之下，用来强调趋势体量 -->
      <path class="area" :d="areaPath" :fill="`url(#${gradientId})`" />
      <!-- 折线主体：pathLength=1 配合 CSS 的 stroke-dashoffset 做描边生长动画 -->
      <path class="line" :d="linePath" pathLength="1" />
      <!-- 数据点圆点：延迟递增，等线条描完再逐个出现；原生 title 作为悬浮提示，显示完整时间与分数 -->
      <circle
        v-for="(point, index) in coords"
        :key="`p-${index}`"
        class="dot"
        :cx="point.x"
        :cy="point.y"
        r="2.4"
        :style="{ animationDelay: `${900 + index * 85}ms` }"
      ><title>{{ new Date(point.date).toLocaleString('zh-CN') }} · {{ point.value }} 分</title></circle>

      <!-- 横轴日期标签 -->
      <g class="dates">
        <text v-for="label in dateLabels" :key="`${label.text}-${label.x}`" class="axis" :x="label.x" :y="label.y" text-anchor="middle">{{ label.text }}</text>
      </g>
    </svg>
  </div>
</template>

<style scoped>
.trend-host { width: 100%; overflow: hidden; padding-top: 14px; }
.trend-host svg { display: block; }
.grid line { stroke: var(--radar-grid); stroke-width: 1; }
.stop-top { stop-color: var(--radar-fill); }
.stop-bottom { stop-color: transparent; }
.axis { fill: var(--text-3); font-family: var(--font-num); font-size: 10px; letter-spacing: .02em; }
.line { fill: none; stroke: var(--chart-line); stroke-width: 1.3; stroke-linejoin: round; stroke-linecap: round; }
.dot { fill: var(--chart-dot); stroke: var(--bg); stroke-width: 1; opacity: 0; animation: dot-in .42s cubic-bezier(.22, .8, .28, 1) both; }

.line {
  stroke-dasharray: 1;
  stroke-dashoffset: 1;
  animation: line-draw 1.7s cubic-bezier(.33, .9, .3, 1) .2s forwards;
}
.area { opacity: 0; animation: area-in .9s ease 1.05s forwards; }

@keyframes line-draw {
  to { stroke-dashoffset: 0; }
}
@keyframes area-in {
  from { opacity: 0; }
  to { opacity: 1; }
}
@keyframes dot-in {
  from { opacity: 0; transform: scale(.3); transform-box: fill-box; transform-origin: center; }
  to { opacity: 1; transform: scale(1); transform-box: fill-box; transform-origin: center; }
}

@media (prefers-reduced-motion: reduce) {
  .line { animation: none; stroke-dashoffset: 0; }
  .area, .dot { animation: none; opacity: 1; }
}
</style>
