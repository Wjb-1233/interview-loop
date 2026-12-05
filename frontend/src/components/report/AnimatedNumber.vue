<script setup lang="ts">
import { onUnmounted, shallowRef, watch } from 'vue'

// 对外入口：value 是目标数字，duration 是补间时长（毫秒），父组件改这两个 prop 即触发动画
const props = withDefaults(defineProps<{ value: number; duration?: number }>(), { duration: 900 })
// 用 shallowRef 存当前显示值：只是一个数字，不需要深层响应式
const display = shallowRef(0)
// 保存进行中的 requestAnimationFrame 句柄，用于新值到来时取消上一段补间，避免两段动画同时写 display
let frame = 0

// 监听目标值：先撤销未完成的帧，再从当前显示值补间到新目标
watch(() => props.value, (value) => {
  cancelAnimationFrame(frame)
  // 数值兜底：NaN/Infinity 按 0 处理，负数夹到 0，保证模板里永远是合法整数
  const target = Math.max(0, Number.isFinite(value) ? value : 0)
  // 尊重系统“减少动态效果”设置：直接跳到终值，不播放补间
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    display.value = Math.round(target)
    return
  }
  // 记录动画起点时间，用于每帧计算进度
  const started = performance.now()
  // 起点取当前显示值：目标值中途被改时从画面现值继续，不会跳回 0
  const from = display.value
  // 每帧按已过时间占比算进度，并夹在 0~1 之间
  const tick = (now: number) => {
    const progress = Math.min(1, (now - started) / props.duration)
    // easeOutCubic 缓动：起步快、收尾稳，数字滚动更自然
    const eased = 1 - Math.pow(1 - progress, 3)
    display.value = Math.round(from + (target - from) * eased)
    // 还没到终点就请求下一帧，形成补间循环
    if (progress < 1) frame = requestAnimationFrame(tick)
  }
  frame = requestAnimationFrame(tick)
}, { immediate: true })

// 组件卸载时取消帧，防止销毁后回调继续写状态
onUnmounted(() => cancelAnimationFrame(frame))
</script>

<!-- 模板的唯一渲染出口：直接输出补间后的整数，无交互 -->
<template>{{ display }}</template>
