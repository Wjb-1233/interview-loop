<script setup lang="ts">
import { shallowRef } from 'vue'
import type { TrainingPlanTask } from '@/lib/types'
// 计划里的「重答一题」表单：suggestions 是后端给出的逐轮改写建议（只用于提示），
// 用户自己重写一段 -> emit('submit') 由父页面调后端检查并回写 task.rewriteFeedback / rewritePassed。
// answer 用 shallowRef 因为 textarea 只需要整体替换；busy 由父页面传入，避免提交中被重复点击。
defineProps<{ task: TrainingPlanTask; suggestions: ReadonlyArray<{ roundNo: number; original: string; rewrite: string; problem: string }>; busy: boolean }>()
const emit = defineEmits<{ submit: [answer: string] }>()
const answer = shallowRef('')
</script>
<template>
  <!-- anchor id="rewrite-task"：计划页可从任务卡片直接滚到这里 -->
  <section id="rewrite-task" class="panel rewrite">
    <h2>重答一题</h2>
    <p>选取一条原话，解决对应问题，保留真实事实。</p>
    <!-- 建议默认折叠：用户应当先自己想，再展开对照 -->
    <details v-for="item in suggestions" :key="item.roundNo"><summary>第 {{ item.roundNo }} 轮：{{ item.problem }}</summary><p>原话：{{ item.original }}</p><p>建议：{{ item.rewrite }}</p></details>
    <!-- 原生 required/minlength 只做提示，真正的 10 字下限由按钮禁用状态拦下（防绕过浏览器校验） -->
    <form @submit.prevent="emit('submit', answer)"><label>你的新回答<textarea v-model="answer" class="field" rows="5" minlength="10" maxlength="2000" required /></label><button class="button" :disabled="busy || answer.trim().length < 10">{{ busy ? '检查中…' : '提交改写并检查' }}</button></form>
    <p v-if="task.rewriteFeedback" role="status">{{ task.rewriteFeedback }}</p>
  </section>
</template>
<style scoped>.rewrite { padding: 22px; margin-top: 24px; }.rewrite form { display: grid; gap: 12px; }.rewrite details { margin: 12px 0; }</style>
