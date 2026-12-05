<script setup lang="ts">
import { computed } from 'vue'
import type { DashboardData } from '@/lib/dashboard'
const props = defineProps<{ delivery: NonNullable<DashboardData['delivery']> }>()
// 把后端 delivery 里的语音/镜头原始指标整理成展示行：缺字段直接跳过，避免出现“undefined 次”这类占位
const metrics = computed(() => {
  const speech = props.delivery.speech
  const camera = props.delivery.camera
  const values: Array<{ label: string; value: string }> = []
  // 语音三项：语速（字/分）、停顿次数、最长停顿时长，全部用 undefined 判断是否存在而不是真值判断，0 也要展示
  if (speech.speechRate !== undefined) values.push({ label: '语速', value: `${Math.round(speech.speechRate)} 字/分` })
  if (speech.pauseCount !== undefined) values.push({ label: '停顿', value: `${speech.pauseCount} 次` })
  if (speech.longestPause !== undefined) values.push({ label: '最长停顿', value: `${speech.longestPause} 秒` })
  // 镜头两项：比例先夹到 [0,1] 再换算百分数，防止后端越界数据渲染出 120% 这类不可信数值
  if (camera.faceRatio !== undefined) values.push({ label: '出镜率', value: `${Math.round(Math.min(1, camera.faceRatio) * 100)}%` })
  if (camera.eyeContactRatio !== undefined) values.push({ label: '看镜头比例', value: `${Math.round(Math.min(1, camera.eyeContactRatio) * 100)}%` })
  return values
})
</script>
<template>
  <!-- 最近一次训练的语音与镜头表现：数据取自 dashboard 返回的 delivery，只有音视频训练才有 -->
  <section class="delivery panel" aria-labelledby="delivery-title">
    <h3 id="delivery-title">最近一次的语音与镜头表现</h3>
    <!-- 指标非空才渲染列表，空的走下面那句空提示 -->
    <dl v-if="metrics.length"><div v-for="item in metrics" :key="item.label"><dt>{{ item.label }}</dt><dd>{{ item.value }}</dd></div></dl>
    <!-- 纯文字训练或设备未就绪时没有观测数据，明确写出原因，避免被当成加载失败 -->
    <p v-else>这次训练没有可用的语音或镜头观测数据。</p>
    <!-- 跳到这一场训练的报告页，复看录制与评分证据 -->
    <RouterLink :to="`/report/${delivery.sessionId}`">查看本次报告与录制 →</RouterLink>
  </section>
</template>
<style scoped>
.delivery { margin-top:24px;padding:22px; }h3 { margin:0;font-size:16px; }p { color:var(--text-3);font-size:12px;line-height:1.8; }dl { display:flex;flex-wrap:wrap;gap:22px;margin:18px 0; }dt { color:var(--text-3);font-size:12px; }dd { margin:7px 0 0;font-size:20px; }a { color:var(--accent-strong);font-size:12px; }
</style>
