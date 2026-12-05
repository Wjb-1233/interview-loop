import { readonly, shallowRef } from 'vue'

import { api, setAccessToken } from '@/lib/api'
import type { ApiEnvelope, User } from '@/lib/types'

type AuthResult = { accessToken: string; user: User }

// 模块级单例状态（不在 useAuth 内部创建）：App、路由守卫、各个页面调用 useAuth() 必须看到同一份登录态，
// 否则一处登出、另一处仍认为已登录。user 是 shallowRef，只在整对象替换时触发更新。
const user = shallowRef<User | null>(null)
const initialized = shallowRef(false)
const loading = shallowRef(false)

// 认证入口：登录/注册/会话恢复/资料更新，以及把 accessToken 写回 lib/api.ts 的内存变量。
// initialized 是「会话恢复只做一次」的开关，App 启动时调 restore() 即可，重复调用不会重复请求。
export function useAuth() {
  function applyAuthResult(result: AuthResult): void {
    setAccessToken(result.accessToken)
    user.value = result.user
    initialized.value = true
  }

  // POST /auth/login {email,password} -> { accessToken, user }：令牌放内存（setAccessToken），
  // refresh 用的 HttpOnly cookie 由后端 Set-Cookie 下发，前端读不到也不需要读。
  // 失败（含密码错、后端 401）原样抛出，由登录页用 errorMessage 翻成中文提示。
  async function login(email: string, password: string): Promise<void> {
    loading.value = true
    try {
      const response = await api.post<ApiEnvelope<AuthResult>>('/auth/login', { email, password })
      applyAuthResult(response.data.data)
    } finally {
      loading.value = false
    }
  }


  // POST /auth/register：与登录同构，成功后直接拿到令牌，不需要再让用户登录一次。
  async function register(email: string, password: string, displayName: string): Promise<void> {
    loading.value = true
    try {
      const response = await api.post<ApiEnvelope<AuthResult>>('/auth/register', {
        email,
        password,
        displayName,
        // AuthForm 未勾选《隐私政策》时不会提交，请求到达这里即表示已同意
        consent: true,
      })
      applyAuthResult(response.data.data)
    } finally {
      loading.value = false
    }
  }

  // 刷新页面后恢复登录态：内存里的 accessToken 已经没了，只能靠 cookie 走 POST /auth/refresh 换新的。
  // 失败是正常路径（未登录用户首次访问），所以吞掉异常只把 user 置空，initialized 一定置 true，
  // 否则路由守卫会一直等在这个「未完成」状态上。
  async function restore(): Promise<void> {
    if (initialized.value) return
    try {
      const refreshed = await api.post<ApiEnvelope<{ accessToken: string; user: User }>>('/auth/refresh')
      setAccessToken(refreshed.data.data.accessToken)
      user.value = refreshed.data.data.user
    } catch {
      user.value = null
      setAccessToken('')
    } finally {
      initialized.value = true
    }
  }

  // GET /auth/me：拉最新用户资料（后台改过角色/昵称时用），未登录直接跳过，避免必然的 401。
  async function refreshUser(): Promise<void> {
    if (!user.value) return
    user.value = (await api.get<ApiEnvelope<User>>('/auth/me')).data.data
  }

  // POST /auth/logout：让后端清掉 refresh cookie。即使请求失败也要在 finally 里清本地态——
  // 否则网络一抖用户就卡在「登不出去」的状态里。
  async function logout(): Promise<void> {
    try {
      await api.post('/auth/logout')
    } finally {
      setAccessToken('')
      user.value = null
    }
  }

  // 头像上传接口只返回地址，这里做局部更新（其余字段保持），省一次 /auth/me 往返。
  function applyAvatar(avatar: string | null): void {
    if (user.value) user.value = { ...user.value, avatar }
  }

  // PATCH /auth/me {displayName,bio} -> 最新的完整 User：后端返回什么就整体替换什么，
  // 前端不自己拼字段，避免和校验/裁剪规则漂移。
  async function updateProfile(displayName: string, bio: string | null): Promise<void> {
    const response = await api.patch<ApiEnvelope<User>>('/auth/me', { displayName, bio })
    user.value = response.data.data
  }

  return {
    user: readonly(user),
    initialized: readonly(initialized),
    loading: readonly(loading),
    login,
    register,
    restore,
    logout,
    refreshUser,
    updateProfile,
    applyAvatar,
  }
}

