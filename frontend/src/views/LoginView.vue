<script setup lang="ts">
import { onMounted, shallowRef } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import AuthForm, { type AuthSubmitPayload } from '@/components/auth/AuthForm.vue'
import { useAuth } from '@/composables/useAuth'
import { api, errorMessage } from '@/lib/api'
import type { ApiEnvelope } from '@/lib/types'

const router = useRouter()
const route = useRoute()
const auth = useAuth()
// 登录/注册失败文案，透传给 AuthForm 展示
const error = shallowRef('')

// 演示账号由后端下发（生产环境返回空），凭证不写进前端产物
type DemoAccount = { role: string; email: string; password: string }
// 演示账号列表；空数组表示后端不提供，生产环境即为此情况
const demoAccounts = shallowRef<DemoAccount[]>([])
// 一次性预填载荷：token 用时间戳，只有值变化才能触发 AuthForm 重新灌入表单
const prefill = shallowRef<{ email: string; password: string; token: number } | null>(null)

// 进入页面拉取演示账号；失败静默降级，保证登录表单始终可用
onMounted(async () => {
  try {
    // GET /auth/demo-accounts 返回 { accounts }，凭证由后端下发（生产环境返回空），不进前端产物
    const response = await api.get<ApiEnvelope<{ accounts: DemoAccount[] }>>('/auth/demo-accounts')
    // 后端可能不回该字段，兜底成空数组
    demoAccounts.value = response.data.data.accounts ?? []
  } catch {
    // 后端没起来时不显示，登录表单照常可用
    demoAccounts.value = []
  }
})

// 点「填入」时写入 prefill，靠 token 变化让子组件把账号密码灌进表单
function useDemoAccount(account: DemoAccount): void {
  prefill.value = { email: account.email, password: account.password, token: Date.now() }
}

// 忘记密码面板状态：是否展开、邮箱、请求中锁、结果提示
const forgotOpen = shallowRef(false)
const forgotEmail = shallowRef('')
const forgotBusy = shallowRef(false)
const forgotNotice = shallowRef('')


// 登录/注册统一入口：按模式调 useAuth，成功后跳到 redirect（默认回看板）
async function submit(payload: AuthSubmitPayload) {
  error.value = ''
  try {
    // 注册要多带称呼，登录只认邮箱与密码
    if (payload.mode === 'register') {
      await auth.register(payload.email, payload.password, payload.displayName ?? '')
    } else {
      await auth.login(payload.email, payload.password)
    }
    // 只接受字符串型 redirect，防止 query 里被塞数组或对象导致跳转异常
    const redirect = typeof route.query.redirect === 'string' ? route.query.redirect : '/'
    await router.replace(redirect)
  // 密码错误、邮箱已注册、账号停用等都归一化成可读文案，不做前端猜测
  } catch (reason) {
    error.value = errorMessage(reason)
  }
}

// 忘记密码申请：先本地校验邮箱格式，省掉一次必然失败的请求
async function submitPasswordRequest() {
  const email = forgotEmail.value.trim()
  if (!/^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/.test(email)) {
    forgotNotice.value = '请输入正确的邮箱地址'
    return
  }
  // 置忙锁禁用按钮，避免连点发出多封重置邮件
  forgotBusy.value = true
  forgotNotice.value = ''
  try {
    // POST /auth/password-reset/request：无论邮箱是否注册都返回成功，避免账号枚举
    await api.post('/auth/password-reset/request', { email })
    // 提示保持中性措辞，不暴露邮箱是否存在
    forgotNotice.value = '如果这个邮箱已注册，重置链接会发送到邮箱；未开通邮件服务时会转交管理员处理。'
  // 邮件服务未开通等异常也如实提示，用户才知道要走管理员渠道
  } catch (reason) {
    forgotNotice.value = errorMessage(reason)
  } finally {
    // 无论成败都解锁按钮
    forgotBusy.value = false
  }
}
</script>

<template>
  <main class="login-page">
    <section class="login-card">
      <header class="brand">
        <strong>言阶</strong>
        <span>InterviewLoop</span>
      </header>

      <h1>面试，是练出来的。</h1>
      <p class="lead">一场十分钟的模拟面试，换一份能落地的复盘。</p>

      <!-- 表单主体（登录/注册切换）在子组件里，这里只注入 loading/error/prefill 并收 submit -->
      <AuthForm
        :loading="auth.loading.value"
        :error="error"
        :prefill="prefill"
        @submit="submit"
        @clear-error="error = ''"
      />

      <!-- 演示账号区仅在应后端下发时出现，生产环境返回空数组即整块隐藏 -->
      <div v-if="demoAccounts.length" class="demo-accounts">
        <p class="demo-title">演示账号</p>
        <ul>
          <li v-for="account in demoAccounts" :key="account.email">
            <span class="demo-role">{{ account.role }}</span>
            <span class="demo-cred"><b>{{ account.email }}</b> · {{ account.password }}</span>
            <!-- 点「填入」把该账号写进 prefill，由 AuthForm 监听变化回填表单 -->
            <button type="button" class="demo-fill" @click="useDemoAccount(account)">填入</button>
          </li>
        </ul>
      </div>

      <!-- 忘记密码面板：默认收起，展开后才允许发请求 -->
      <div class="forgot">
        <button class="forgot-link" type="button" @click="forgotOpen = !forgotOpen">{{ forgotOpen ? '收起' : '忘记密码？' }}</button>
        <div v-if="forgotOpen" class="forgot-form">
          <p>输入注册邮箱提交申请，管理员重置后会给你一个临时密码。</p>
          <!-- v-model.trim 去掉首尾空格，避免粘贴带入空格导致校验失败 -->
          <input v-model.trim="forgotEmail" class="field" type="email" maxlength="254" placeholder="你的注册邮箱">
          <!-- 提交中禁用，与 submitPasswordRequest 里的忙锁形成双保险 -->
          <button class="button" type="button" :disabled="forgotBusy" @click="submitPasswordRequest">{{ forgotBusy ? '提交中…' : '提交申请' }}</button>
          <!-- 中性结果提示，不透露该邮箱是否已注册 -->
          <p v-if="forgotNotice" class="forgot-note">{{ forgotNotice }}</p>
        </div>
      </div>

    </section>
  </main>
</template>

<style scoped>
.login-page { min-height: 100vh; display: grid; place-items: center; padding: 40px 20px; background: var(--bg); }
.login-page {
  background:
    radial-gradient(1100px 520px at 12% -8%, rgba(153, 15, 250, .16), transparent 62%),
    radial-gradient(900px 460px at 92% 8%, rgba(230, 0, 118, .13), transparent 60%),
    var(--bg);
}
.login-card {
  width: min(440px, 100%);
  display: grid;
  gap: 18px;
  padding: 40px 36px;
  border: 1px solid var(--border);
  border-radius: 20px;
  background: var(--grad-sheen), var(--card);
  box-shadow: 0 1px 2px rgba(24, 20, 43, .04), 0 30px 60px -40px rgba(139, 31, 212, .55);
  position: relative;
  overflow: hidden;
}
.login-card::before {
  content: '';
  position: absolute;
  inset: 0 0 auto;
  height: 3px;
  background: var(--grad-hairline);
}
.brand { display: flex; align-items: baseline; gap: 10px; }
.brand strong {
  font-family: var(--font-ui);
  font-size: 20px;
  font-weight: 700;
  letter-spacing: .14em;
  background: var(--grad-text);
  -webkit-background-clip: text;
  background-clip: text;
  -webkit-text-fill-color: transparent;
}
.brand span { color: var(--text-3); font-size: 12px; }
.login-card h1 { margin: 6px 0 0; font-size: 30px; font-weight: 650; letter-spacing: -.02em; line-height: 1.25; }
.login-card .lead { margin: -6px 0 4px; color: var(--text-3); font-size: 14px; line-height: 1.7; }
.login-card :deep(.form-heading) { display: none; }
.login-card :deep(.privacy-note) { display: none; }
.login-card :deep(.mode-switch) { background: var(--bg-2); }
.login-card :deep(.submit-button) { min-height: 46px; font-size: 14px; }
.forgot { display: grid; gap: 10px; justify-items: center; }
.forgot-link { border: 0; background: transparent; color: var(--text-3); font-size: 13px; cursor: pointer; }
.forgot-link:hover { color: var(--text); }
/* 演示账号：轻量分组，不抢主表单的注意力 */
.demo-accounts { border-top: 1px dashed var(--divider); padding-top: 16px; display: grid; gap: 10px; }
.demo-title { margin: 0; color: var(--text-3); font-size: 11px; letter-spacing: .18em; }
.demo-accounts ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 8px; }
.demo-accounts li { display: grid; grid-template-columns: 46px minmax(0, 1fr) auto; align-items: center; gap: 10px; }
.demo-role { color: var(--text-3); font-size: 12px; }
.demo-cred { color: var(--text-2); font-size: 12px; font-family: var(--font-num); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.demo-cred b { color: var(--text); font-weight: 500; }
.demo-fill { padding: 3px 10px; border: 1px solid var(--border); border-radius: 999px; background: transparent; color: var(--text-2); font-size: 11.5px; cursor: pointer; transition: border-color .16s var(--ease), color .16s var(--ease), background .16s var(--ease); }
.demo-fill:hover { border-color: var(--accent); background: var(--accent-soft); color: var(--accent-strong); }
.forgot-form { width: 100%; display: grid; gap: 10px; padding: 14px; border: 1px solid var(--border); border-radius: 12px; background: var(--bg-2); }
.forgot-form p { margin: 0; color: var(--text-2); font-size: 13px; line-height: 1.7; }
.forgot-note { color: var(--text-3) !important; }
</style>
