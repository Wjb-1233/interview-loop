// 全站统一的 HTTP 出口：baseURL、鉴权头注入、401 自动续期、错误文案都在这里集中处理，
// 页面和 composable 不直接碰 axios/fetch，改鉴权或超时策略只需要改这一个文件。
import axios, { type AxiosError, type InternalAxiosRequestConfig } from 'axios'

import type { ApiEnvelope, User } from './types'

// 默认走同源 /api/v1（开发期由 Vite 代理转发）；部署到独立后端域名时用 VITE_API_BASE_URL 覆盖。
const baseURL = import.meta.env.VITE_API_BASE_URL || '/api/v1'
// 访问令牌只放内存，不落 localStorage：刷新页面后靠 HttpOnly 的 refresh cookie 重新换取，
// 这样即便有 XSS 也拿不到长效凭证。
let accessToken = ''
// 单飞（single-flight）句柄：并发请求同时 401 时只发一次 /auth/refresh，其余请求共享同一个 Promise，
// 否则多个刷新会让后到的那个把先到的令牌顶掉，形成随机掉登录。
let refreshPromise: Promise<string> | null = null

// withCredentials 让登录/刷新用到的 cookie 能带上；30 秒是普通接口的上限，
// 触达大模型的接口必须在调用处显式传 MODEL_REQUEST_TIMEOUT_MS。
export const api = axios.create({ baseURL, withCredentials: true, timeout: 30_000 })
// 出题、生成回复、评分、改写这类接口要排队再生成，用默认 30 秒会把正常请求误判成超时（用户看到「操作可能已完成」）。
export const MODEL_REQUEST_TIMEOUT_MS = 75_000

export function setAccessToken(token: string): void {
  accessToken = token
}

// 绕开 axios 的裸 fetch 通道：给需要 keepalive 的请求（页面关闭前发出 discard）和需要自己读响应流的场景用，
// 鉴权头与 baseURL 的规则和 axios 实例保持一致，避免两套鉴权各自漂移。
export function authorizedFetch(path: string, init: RequestInit): Promise<Response> {
  return fetch(`${baseURL}${path}`, {
    ...init,
    credentials: 'include',
    headers: {
      'Content-Type': 'application/json',
      ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}),
      ...init.headers,
    },
  })
}

// 每个请求出站前补上令牌；令牌为空（未登录/已过期）时不带 Authorization，交给 401 分支处理。
api.interceptors.request.use((config) => {
  config.withCredentials = true
  if (accessToken) config.headers.Authorization = `Bearer ${accessToken}`
  return config
})

// 401 自动续期只做一次：config._retried 标记重试过的请求，防止刷新后仍然 401 时无限递归。
// 认证相关路径本身失败必须原样抛出——否则登录密码错了也会去刷新令牌，用户看到的是「登录状态已过期」。
api.interceptors.response.use(
  (response) => response,
  async (error: AxiosError) => {
    const config = error.config as (InternalAxiosRequestConfig & { _retried?: boolean }) | undefined
    const isAuthPath = /\/auth\/(login|register|demo-login|refresh|logout|password)/.test(config?.url ?? '')
    if (error.response?.status !== 401 || !config || config._retried || isAuthPath) {
      throw error
    }
    config._retried = true
// 用 ??= 保证同一时刻只有一个刷新在途；无论成功失败都要在结束时清空，否则下一次 401 永远拿到已结束的旧 Promise。
    refreshPromise ??= refreshToken().finally(() => { refreshPromise = null })
    try {
      config.headers.Authorization = `Bearer ${await refreshPromise}`
    } catch {
      // 刷新令牌缺失或已过期：清理本地登录态，交给路由跳回登录页
      setAccessToken('')
      if (typeof window !== 'undefined') window.dispatchEvent(new Event('auth:expired'))
      throw new Error('登录状态已过期，请重新登录')
    }
    return api(config)
  },
)

// 直接用 axios 而不是 api 实例：这个请求不该再进 401 拦截器，否则刷新失败会自己套自己。
async function refreshToken(): Promise<string> {
  const response = await axios.post<ApiEnvelope<{ accessToken: string; user: User }>>(
    `${baseURL}/auth/refresh`,
    {},
    { withCredentials: true },
  )
  setAccessToken(response.data.data.accessToken)
  return response.data.data.accessToken
}

// 后端返回的是字段级错误（errors[].field），这里把字段名映射成用户能照做的提示，
// 比透出「Validation failed」有用；未覆盖的字段仍然回落到后端 detail。
const FIELD_HINTS: Record<string, string> = {
  email: '邮箱格式不正确，例如 name@example.com',
  password: '密码至少 8 位',
  display_name: '请输入称呼',
  displayName: '请输入称呼',
  current_password: '请输入当前密码',
  new_password: '新密码至少 8 位，且包含字母和数字',
  jd_text: '岗位描述至少 20 字',
}

// 全站唯一的错误文案出口：把 axios 错误、后端 detail、字段错误、网络/超时/404 统一翻成一句中文，
// 页面只管把返回值塞进 error 状态，不各自猜测错误含义。
export function errorMessage(error: unknown): string {
  if (axios.isAxiosError(error)) {
    const data = error.response?.data as { detail?: string; errors?: Array<{ field?: string; message?: string }> } | undefined
    const firstField = data?.errors?.find((item) => item.field)?.field
    if (firstField && FIELD_HINTS[firstField]) return FIELD_HINTS[firstField]
    const detail = data?.detail
    if (detail && detail !== 'Not Found' && detail !== 'Method Not Allowed') return detail
    if (error.response?.status === 404) return '服务暂不可用，可能是后端版本较旧，请重启后端后重试'
    if (error.response?.status === 405) return '服务暂不可用，请重启后端后重试'
    if (error.code === 'ECONNABORTED') return '请求处理超时，操作可能已完成。请稍后刷新页面查看结果。'
    if (!error.response) return '无法连接服务，请确认后端已经启动。'
  }
  if (error instanceof Error && error.message) return error.message
  return '操作没有完成，请稍后重试。'
}

