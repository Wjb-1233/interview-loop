import { readonly, shallowRef } from 'vue'

type Theme = 'dark' | 'light'
type Scope = 'STUDENT' | 'ADMIN' | null

const BASE_KEY = 'yanjie-theme'
// 主题是模块级单例：初值取 html 上的 data-theme，保证首屏不闪。
const theme = shallowRef<Theme>((document.documentElement.dataset.theme as Theme) || 'dark')
// 当前作用域（学员 / 管理员）决定偏好写到哪个存储键。
let scope: Scope = null

// 不同角色各存一份偏好，互不覆盖。
function storageKey(target: Scope): string {
  return target ? `${BASE_KEY}:${target}` : BASE_KEY
}

// 读取已保存的偏好，值非法或隐私模式下返回 null。
function readSaved(target: Scope): Theme | null {
  try {
    const value = localStorage.getItem(storageKey(target))
    return value === 'dark' || value === 'light' ? value : null
  } catch {
    return null
  }
}

// 跟随系统配色，拿不到媒体查询能力时回落到深色。
function systemTheme(): Theme {
  try {
    return window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark'
  } catch {
    return 'dark'
  }
}

// 套用主题：更新响应式状态、html 上的 data-theme 以及浏览器主题色。
function apply(next: Theme, persist = true): void {
  theme.value = next
  document.documentElement.dataset.theme = next
  // 顺带同步移动端地址栏 / 状态栏的颜色。
  const meta = document.querySelector('meta[name="theme-color"]')
  if (meta) meta.setAttribute('content', next === 'light' ? '#f5f3ee' : '#0b0e13')
  // 临时预览不落存储。
  if (!persist) return
  try {
    localStorage.setItem(storageKey(scope), next)
  } catch {
    // 隐私模式下忽略
  }
}

export function useTheme() {
  return {
    theme: readonly(theme),
    // 只切作用域，不改当前主题。
    setScope: (next: Scope) => {
      scope = next
    },
    currentScope: () => scope,
    savedFor: readSaved,
    systemTheme,
    // 在明暗之间切换，并写入当前作用域的偏好。
    toggle: () => apply(theme.value === 'dark' ? 'light' : 'dark'),
    setTheme: apply,
    // 临时套用（例如预览），不持久化。
    applyTemporary: (next: Theme) => apply(next, false),
    /** 切换登录角色时套用该角色自己的偏好 */
    applyScope: (next: Scope) => {
      scope = next
      // 该角色有历史偏好就直接套用，同样不写存储。
      const saved = readSaved(next)
      if (saved) apply(saved, false)
    },
  }
}
