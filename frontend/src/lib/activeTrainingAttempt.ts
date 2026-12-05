import type { InjectionKey } from 'vue'
import type { RouteLocationNormalizedLoaded } from 'vue-router'
import { api } from '@/lib/api'

// 从当前路由解析训练尝试 id：训练页取路径参数，语音/视频页取查询参数 sessionId。
export function trainingAttemptId(route: Pick<RouteLocationNormalizedLoaded, 'name' | 'params' | 'query'>): string {
  // 训练页用路径中的 id 作为尝试标识
  if (route.name === 'training') return String(route.params.id ?? '')
  // 语音/视频页用 query.sessionId；其他路由没有进行中的尝试
  return ['voice', 'video'].includes(String(route.name)) ? String(route.query.sessionId ?? '') : ''
}

/** One controller per application. Authentication has no training dependencies. */
// 创建一个全局只持有单个训练尝试的控制器，供登出前统一丢弃
export function createActiveTrainingAttempt() {
  // 当前登记的尝试：读取 sessionId、是否保留、丢弃动作
  let current: { sessionId: () => string; retained: () => boolean; discard: () => Promise<void> } | null = null
  return {
    // 登记新的训练尝试，返回注销函数
    register(attempt: NonNullable<typeof current>) {
      current = attempt
      // 仅当仍是同一条尝试时才清空，避免误清新登记的尝试
      return () => { if (current === attempt) current = null }
    },
    // 登出前丢弃进行中的尝试；没有登记时回退到接口丢弃
    async discardBeforeLogout(fallbackId: string) {
      // 有登记尝试就交给它自己的丢弃逻辑
      if (current) await current.discard()
      // 否则按兜底 sessionId 调用丢弃接口
      else if (fallbackId) await api.post(`/training-sessions/${fallbackId}/discard`)
    },
  }
}

// provide/inject 的键，保证整棵组件树共享同一个控制器
export const activeTrainingAttemptKey: InjectionKey<ReturnType<typeof createActiveTrainingAttempt>> = Symbol('active-training-attempt')
