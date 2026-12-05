<script setup lang="ts">
import { computed, reactive, shallowRef, watch } from 'vue'

export type AuthMode = 'login' | 'register'

export interface AuthSubmitPayload {
  mode: AuthMode
  email: string
  password: string
  displayName?: string
}

interface Props {
  loading: boolean
  error: string
  /** 登录页的演示账号快捷填入；token 变化才重新写入，避免覆盖用户输入 */
  prefill?: { email: string; password: string; token: number } | null
}

interface Emits {
  submit: [payload: AuthSubmitPayload]
  clearError: []
}

const props = defineProps<Props>()
const emit = defineEmits<Emits>()

// 组件状态：登录/注册模式、表单级校验错误、邮箱字段错误
const mode = shallowRef<AuthMode>('login')
const validationError = shallowRef('')
const emailError = shallowRef('')

// 邮箱正则：只挡明显错误，最终判定仍以后端为准
const EMAIL_PATTERN = /^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/

// 邮箱校验：showEmpty 决定空值要不要报错（失焦时才提示“请输入邮箱”）
function validateEmail(showEmpty = false): boolean {
  const value = form.email.trim()
  if (!value) {
    emailError.value = showEmpty ? '请输入邮箱' : ''
    return false
  }
  if (!EMAIL_PATTERN.test(value)) {
    emailError.value = value.includes('@')
      ? '邮箱格式不对，例如 name@example.com'
      : '邮箱缺少 @ 和域名，例如 name@example.com'
    return false
  }
  emailError.value = ''
  return true
}
// 表单字段：注册专用字段（称呼/确认密码/同意条款）只在注册模式参与渲染与校验
const form = reactive({
  email: '',
  password: '',
  displayName: '',
  confirmPassword: '',
  consent: false,
})

// 演示账号快捷填入：父级换 token 才重新写入，不会覆盖用户正在输入的内容
watch(() => props.prefill, (value) => {
  if (!value) return
  mode.value = 'login'
  form.email = value.email
  form.password = value.password
  validationError.value = ''
  emailError.value = ''
})

// 两种模式的全部文案集中在这里，模板只引用，避免文案散落在模板里
const copy = computed(() => mode.value === 'login'
  ? {
      eyebrow: '再次登录',
      title: '继续你的训练',
      hint: '使用你的邮箱和密码进入训练空间。',
      submit: '进入训练空间',
      pending: '正在进入…',
    }
  : {
      eyebrow: '开始训练',
      title: '创建训练档案',
      hint: '注册后即可保存训练记录、评分报告和个性化计划。',
      submit: '注册并开始训练',
      pending: '正在创建…',
    })

// 本地校验错误优先于接口错误
const visibleError = computed(() => validationError.value || props.error)

// 切换登录/注册：清空密码类字段与旧错误，保留已填邮箱
function selectMode(nextMode: AuthMode) {
  mode.value = nextMode
  validationError.value = ''
  form.password = ''
  form.confirmPassword = ''
  emit('clearError')
}

// 用户一输入就清掉错误，避免旧错误一直挂在表单上
function clearError() {
  validationError.value = ''
  emailError.value = ''
  emit('clearError')
}

// 提交：先做前端校验（邮箱、两次密码一致、称呼、隐私同意），通过后才把 payload 交给父级
function submit() {
  validationError.value = ''
  const displayName = form.displayName.trim()
  if (!validateEmail(true)) return
  const email = form.email.trim()

  if (mode.value === 'register' && form.password !== form.confirmPassword) {
    validationError.value = '两次输入的密码不一致。'
    return
  }
  if (mode.value === 'register' && !displayName) {
    validationError.value = '请输入你的称呼。'
    return
  }
  if (mode.value === 'register' && !form.consent) {
    validationError.value = '请先阅读并同意《隐私政策》，再继续注册。'
    return
  }

  emit('submit', {
    mode: mode.value,
    email,
    password: form.password,
    ...(mode.value === 'register' ? { displayName } : {}),
  })
}
</script>

<template>
  <!-- 原生 form + submit.prevent：回车也能提交，校验统一在 submit 里做 -->
  <form class="auth-form" @submit.prevent="submit">
    <!-- 模式切换用 button + aria-pressed，避免表单里出现第二个 submit 按钮 -->
    <div class="mode-switch" aria-label="选择认证方式">
      <button
        class="mode-button"
        :class="{ active: mode === 'login' }"
        type="button"
        :aria-pressed="mode === 'login'"
        @click="selectMode('login')"
      >
        登录
      </button>
      <button
        class="mode-button"
        :class="{ active: mode === 'register' }"
        type="button"
        :aria-pressed="mode === 'register'"
        @click="selectMode('register')"
      >
        注册
      </button>
    </div>

    <!-- 标题文案随模式切换，全部来自 copy 计算属性 -->
    <header class="form-heading">
      <p class="eyebrow">{{ copy.eyebrow }}</p>
      <h2 class="form-title">{{ copy.title }}</h2>
      <p class="hint">{{ copy.hint }}</p>
    </header>

    <!-- 错误条统一用 role=alert，屏幕阅读器会立即播报 -->
    <div v-if="visibleError" class="error-banner" role="alert">{{ visibleError }}</div>

    <!-- 称呼：仅注册需要，1–60 字符 -->
    <label v-if="mode === 'register'" class="field-label">
      称呼
      <input
        v-model="form.displayName"
        class="field"
        name="displayName"
        type="text"
        autocomplete="name"
        minlength="1"
        maxlength="60"
        required
        :disabled="loading"
        @input="clearError"
      />
    </label>

    <!-- 邮箱：输入时清错误，失焦才做格式校验，避免边输边报红 -->
    <label class="field-label">
      邮箱
      <input
        v-model="form.email"
        class="field"
        name="email"
        type="email"
        autocomplete="email"
        maxlength="254"
        required
        :disabled="loading"
        :aria-invalid="Boolean(emailError)"
        :class="{ 'field-invalid': emailError }"
        @input="clearError"
        @blur="validateEmail(form.email.trim().length > 0)"
      />
      <small v-if="emailError" class="field-error">{{ emailError }}</small>
    </label>

    <!-- 密码：8–72 字符；autocomplete 按模式区分新密码/当前密码，兼容密码管理器 -->
    <label class="field-label">
      密码
      <input
        v-model="form.password"
        class="field"
        name="password"
        type="password"
        :autocomplete="mode === 'login' ? 'current-password' : 'new-password'"
        minlength="8"
        maxlength="72"
        required
        :disabled="loading"
        @input="clearError"
      />
      <small v-if="mode === 'register'" class="field-help">至少 8 个字符，建议同时包含字母、数字和符号。</small>
    </label>

    <!-- 确认密码：只在注册模式出现，与密码不一致时在提交阶段拦下 -->
    <label v-if="mode === 'register'" class="field-label">
      确认密码
      <input
        v-model="form.confirmPassword"
        class="field"
        name="confirmPassword"
        type="password"
        autocomplete="new-password"
        minlength="8"
        maxlength="72"
        required
        :disabled="loading"
        @input="clearError"
      />
    </label>

    <!-- 隐私同意：未勾选不能注册；政策链接新窗口打开 -->
    <div v-if="mode === 'register'" class="consent-row">
      <input
        id="consent"
        v-model="form.consent"
        class="consent-box"
        type="checkbox"
        name="consent"
        :disabled="loading"
        @change="clearError"
      />
      <label class="consent-label" for="consent">我已阅读并同意</label>
      <a class="privacy-link" href="/privacy" target="_blank" rel="noopener">《隐私政策》</a>
    </div>

    <!-- 提交按钮：忙碌时禁用并换文案，防止重复登录/注册 -->
    <button class="button submit-button" type="submit" :disabled="loading">
      {{ loading ? copy.pending : copy.submit }}
    </button>

    <!-- 页脚说明：隐私政策入口，以及“凭据不写入浏览器本地存储”的承诺 -->
    <p class="privacy-entry"><a class="privacy-link" href="/privacy" target="_blank" rel="noopener">《隐私政策》</a>：数据怎么用、保留多久、怎么导出与注销</p>

    <p class="privacy-note">密码只用于身份验证，页面不会把登录凭据保存在浏览器本地存储中。</p>
  </form>
</template>

<style scoped>
.auth-form { width: min(400px, 100%); display: grid; gap: 18px; }

.mode-switch {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 2px;
  padding: 3px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--overlay-1);
}
.mode-button {
  min-height: 34px;
  border: 0;
  border-radius: 3px;
  background: transparent;
  color: var(--text-3);
  cursor: pointer;
  font-size: 13px;
  font-weight: 500;
  letter-spacing: .06em;
  transition: background var(--ease), color var(--ease);
}
.mode-button:hover { color: var(--text-2); }
.mode-button.active { background: var(--overlay-3); color: var(--text); }

.form-heading { margin: 10px 0 4px; }
.form-title { font-family: var(--font-display); letter-spacing: .01em; margin: 0; color: var(--text); font-size: 26px; font-weight: 600; letter-spacing: -.01em; line-height: 1.35; }
.hint { margin: 10px 0 0; color: var(--text-3); font-size: 13px; line-height: 1.8; }
.field-help { color: var(--text-3); font-size: 11px; font-weight: 400; line-height: 1.6; }
.field-error { color: #e0a49b; font-size: 11px; font-weight: 400; line-height: 1.6; }
.field-invalid { border-color: rgba(224, 138, 128, .65) !important; }
.field-invalid:focus { box-shadow: 0 0 0 3px rgba(224, 138, 128, .16) !important; }
.submit-button { width: 100%; margin-top: 4px; }
.privacy-note { margin: 0; color: var(--text-3); font-size: 11px; line-height: 1.7; text-align: center; }
.privacy-entry { margin: 0; color: var(--text-3); font-size: 11.5px; line-height: 1.7; text-align: center; }

.consent-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  color: var(--text-2);
  font-size: 12.5px;
  line-height: 1.7;
}
.consent-box {
  width: 15px;
  height: 15px;
  margin: 0;
  accent-color: var(--accent);
  cursor: pointer;
}
.consent-label { cursor: pointer; }
.privacy-link { color: var(--accent-strong); text-decoration: none; border-bottom: 1px solid var(--accent-soft); }
</style>
