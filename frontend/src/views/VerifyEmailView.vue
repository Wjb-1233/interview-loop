<script setup lang="ts">
import { computed, onMounted, shallowRef } from 'vue'
import { useRoute } from 'vue-router'

import { useAuth } from '@/composables/useAuth'
import { api, errorMessage } from '@/lib/api'

const route = useRoute()
// 令牌来自邮件链接的 query 参数；非字符串（缺失或重复传参）一律归一成空串
const token = computed(() => (typeof route.query.token === 'string' ? route.query.token : ''))
// 页面状态机：checking 请求中 → ok / error，模板据它决定标题、文案与出口按钮
const state = shallowRef<'checking' | 'ok' | 'error'>('checking')
// 失败原因，只在 error 状态下展示
const message = shallowRef('')

// 挂载即核销令牌；先本地判空，避免发一个必然失败的请求
onMounted(async () => {
  if (!token.value) {
    state.value = 'error'
    message.value = '链接缺少验证令牌，请回到看板重新发送验证邮件。'
    return
  }
  try {
    // 后端一次性核销令牌；成功后刷新当前用户，让看板上的“未验证”提示消失
    await api.post('/auth/verify-email/confirm', { token: token.value })
    await useAuth().refreshUser()
    state.value = 'ok'
  // 令牌过期或已被使用都落到这里，错误文案统一由 errorMessage 归一化
  } catch (reason) {
    state.value = 'error'
    message.value = errorMessage(reason)
  }
})
</script>

<template>
  <main class="verify-page">
    <section class="verify-card">
      <p class="eyebrow">邮箱验证</p>
      <!-- 标题按状态机取值，避免三处分散维护 -->
      <h1>{{ state === 'ok' ? '邮箱已验证' : state === 'error' ? '验证没成功' : '正在验证…' }}</h1>
      <!-- 副文案：成功给下一步指引，失败则展示后端返回的错误 -->
      <p class="hint">
        {{ state === 'ok' ? '现在可以开始训练了。' : state === 'error' ? message : '稍等一下，正在确认链接。' }}
      </p>
      <!-- 请求进行中不显示出口，避免用户在核销途中离开或重复提交 -->
      <RouterLink v-if="state !== 'checking'" class="button" to="/">{{ state === 'ok' ? '去看板' : '回看板重发' }}</RouterLink>
    </section>
  </main>
</template>

<style scoped>
.verify-page { min-height: 100vh; display: grid; place-items: center; padding: 40px 20px; background: var(--bg); }
.verify-card { width: min(420px, 100%); padding: 30px; border: 1px solid var(--border); border-radius: 14px; background: var(--card); display: grid; gap: 12px; }
.eyebrow { margin: 0; color: var(--accent-strong); font-size: 11px; letter-spacing: .14em; }
h1 { margin: 0; font-size: 24px; }
.hint { margin: 0; color: var(--text-2); font-size: 13px; line-height: 1.8; }
.button { width: fit-content; }
</style>
