<script setup lang="ts">
import { computed, onMounted, ref, shallowRef } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { api, errorMessage } from '@/lib/api'

const route = useRoute()
const router = useRouter()
// 重置令牌来自邮件链接的 query；非字符串一律当空串，后续交给 ready 判定
const token = computed(() => (typeof route.query.token === 'string' ? route.query.token : ''))
const password = ref('')
const confirm = ref('')
const busy = shallowRef(false)
const error = shallowRef('')
const done = shallowRef(false)

// 令牌长度下限 10：先区分“链接残缺”和“口令不合格”，避免用户填完才被拒
const ready = computed(() => token.value.length >= 10)
// 提交闸门三条件同时成立才放行：令牌有效、长度 ≥8、两次输入一致
const canSubmit = computed(() => ready.value && password.value.length >= 8 && password.value === confirm.value)

// 重置页固定夜间视觉，和登录页一致
onMounted(() => {
  document.documentElement.dataset.theme = 'dark'
})

// 提交入口：闸门在此再判一次，挡住回车连发和重复点击
async function submit(): Promise<void> {
  if (!canSubmit.value || busy.value) return
  // 置忙锁并与按钮 disabled 配合，防止并发重复提交
  busy.value = true
  error.value = ''
  try {
    // 用一次性令牌设置新密码；成功后后端同时作废该令牌与既有登录态
    await api.post('/auth/password-reset/confirm', { token: token.value, password: password.value })
    // 先切成功态让用户看到结果，再延时跳登录，避免瞬间闪页让人以为没生效
    done.value = true
    setTimeout(() => void router.replace({ name: 'login' }), 1800)
  // 令牌过期、已被使用或口令强度不足都在这里转成可读文案
  } catch (reason) {
    error.value = errorMessage(reason)
  } finally {
    // 失败也要解锁，否则按钮会永久停在禁用态
    busy.value = false
  }
}
</script>

<template>
  <main class="reset-page">
    <section class="reset-card">
      <p class="eyebrow">重置密码</p>
      <h1>设置一个新密码</h1>

      <!-- 链接残缺分支：不渲染表单，只引导回登录页重新申请 -->
      <template v-if="!ready">
        <p class="hint">链接缺少有效令牌，请回到登录页重新申请。</p>
        <RouterLink class="button" to="/login">回登录页</RouterLink>
      </template>

      <!-- 成功态：等待上面的定时跳转，同时给一个立即登录的出口 -->
      <template v-else-if="done">
        <p class="hint success">密码已更新，正在跳转到登录页…</p>
        <RouterLink class="button" to="/login">立即登录</RouterLink>
      </template>

      <!-- 表单分支：提交统一走 submit，prevent 掉原生提交以免整页刷新 -->
      <form v-else @submit.prevent="submit">
        <label>
          <span>新密码</span>
          <!-- 长度上下限与后端校验规则对齐，减少无谓的失败往返 -->
          <input v-model="password" class="field" type="password" autocomplete="new-password" minlength="8" maxlength="72" required />
          <small>至少 8 位，同时包含字母和数字</small>
        </label>
        <label>
          <span>确认新密码</span>
          <!-- 确认输入只参与本地一致性校验，不会发给后端 -->
          <input v-model="confirm" class="field" type="password" autocomplete="new-password" minlength="8" maxlength="72" required />
        </label>
        <!-- 后端失败原因（令牌失效、强度不足）展示在提交按钮上方 -->
        <p v-if="error" class="error">{{ error }}</p>
        <!-- busy 期间禁用，与 submit 内的锁形成双保险 -->
        <button class="button" type="submit" :disabled="!canSubmit || busy">
          {{ busy ? '提交中…' : '更新密码' }}
        </button>
      </form>
    </section>
  </main>
</template>

<style scoped>
.reset-page { min-height: 100vh; display: grid; place-items: center; padding: 40px 20px; background: var(--bg); }
.reset-card { width: min(420px, 100%); padding: 30px; border: 1px solid var(--border); border-radius: 14px; background: var(--card); display: grid; gap: 14px; }
.eyebrow { margin: 0; color: var(--accent-strong); font-size: 11px; letter-spacing: .14em; }
h1 { margin: 0; font-size: 24px; }
label { display: grid; gap: 6px; color: var(--text-2); font-size: 12px; }
small { color: var(--text-3); font-size: 11px; }
.hint { margin: 0; color: var(--text-2); font-size: 13px; line-height: 1.8; }
.hint.success { color: var(--success); }
.error { margin: 0; color: var(--danger); font-size: 12px; }
.button { width: fit-content; }
</style>
