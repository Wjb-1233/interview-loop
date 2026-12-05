/** 前端错误上报：白屏、未捕获异常、Promise 拒绝都留下信号。 */

// 上报内容：错误信息、堆栈、路由与 UA
interface ReportPayload {
  message: string
  stack?: string
  route?: string
  userAgent?: string
}

// 本次加载已上报过的键，避免同类错误刷屏
const seen = new Set<string>()
// 单次加载最多上报条数
const MAX_REPORTS_PER_LOAD = 10

// 去重并限流后把一条错误发给服务端
function send(payload: ReportPayload): void {
  // 用错误信息加路由做去重键，过长时截断
  const key = `${payload.message}|${payload.route ?? ''}`.slice(0, 200)
  // 重复或超出上限直接丢弃
  if (seen.has(key) || seen.size >= MAX_REPORTS_PER_LOAD) return
  seen.add(key)

  // 用 keepalive 上报，页面关闭时也能发出
  try {
    void fetch('/api/v1/client-errors', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Referer: location.origin + '/' },
      body: JSON.stringify(payload),
      keepalive: true,
    }).catch(() => undefined)
  } catch {
    // 上报失败不能影响页面
  }
}

// 对外入口：把任意异常整理成上报内容
export function reportClientError(error: unknown, context = ''): void {
  // 记录当前路由，便于定位问题页面
  const route = typeof location !== 'undefined' ? location.pathname : undefined
  // Error 保留堆栈，其余值转成字符串
  if (error instanceof Error) {
    send({ message: `${context}${error.message}`.slice(0, 300), stack: error.stack?.slice(0, 2000), route, userAgent: navigator.userAgent.slice(0, 300) })
  } else {
    send({ message: `${context}${String(error)}`.slice(0, 300), route, userAgent: navigator.userAgent.slice(0, 300) })
  }
}

// 挂载全局监听，捕获资源加载失败、未捕获异常与未处理的 Promise 拒绝
export function installErrorReporting(): void {
  // 非浏览器环境（SSR）直接跳过
  if (typeof window === 'undefined') return

  // error 事件同时覆盖脚本异常与资源加载失败
  window.addEventListener('error', (event) => {
    // 资源加载失败没有 error 对象，也要记录
    const target = event.target as HTMLElement | null
    // 来自具体元素且带 tagName 时判定为资源加载失败
    if (target && target !== (window as unknown as HTMLElement) && target.tagName) {
      reportClientError(`资源加载失败: ${target.tagName}`, '')
      return
    }
    // 其余情况按脚本异常上报，优先使用 error 对象
    reportClientError(event.error ?? event.message, 'window.error: ')
  })

  // 未处理的 Promise 拒绝同样上报
  window.addEventListener('unhandledrejection', (event) => {
    reportClientError(event.reason, 'unhandledrejection: ')
  })
}
