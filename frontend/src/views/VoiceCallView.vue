<script setup lang="ts">
import { computed, onMounted, shallowRef } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowLeft } from 'lucide-vue-next'

import LiveInterviewRoom from '@/components/training/LiveInterviewRoom.vue'
import { useInterviewExit } from '@/composables/useInterviewExit'
import { api, errorMessage } from '@/lib/api'
import type { ApiEnvelope, Scene } from '@/lib/types'

const route = useRoute()
const router = useRouter()
const scene = shallowRef<Scene | null>(null)
// 场景 id 来自路由 query，非字符串（含数组/缺失）一律视为空
const sceneId = computed(() => (typeof route.query.sceneId === 'string' ? route.query.sceneId : ''))

// started 就是"设置页 / 通话中"的状态开关，切到 true 后模板整体换成 LiveInterviewRoom
const started = shallowRef(false)
// 时长从 query 读，非法值兜底 10 分钟
const duration = shallowRef(Number(route.query.duration) || 10)
// 上层页可能预先建好会话并从 query 带 sessionId 进来；没有就由 LiveInterviewRoom 现场创建
// preparedSessionId 是常量，activeSessionId 会随 @prepared 事件更新为真实会话 id
const preparedSessionId = typeof route.query.sessionId === 'string' ? route.query.sessionId : ''
const activeSessionId = shallowRef(preparedSessionId)
// 已向服务端发起结束（总结会保留），用于切换返回链接的文案，避免退出时误丢记录
const finishRequested = shallowRef(false)
const initialDepth = (useRoute().query.depth as 'STANDARD' | 'THREE_LAYER' | 'PRESSURE') || 'STANDARD'
const depth = shallowRef<'STANDARD' | 'THREE_LAYER' | 'PRESSURE'>(initialDepth)
const engine = shallowRef<'doubao' | 'pipeline'>('doubao')
const serviceError = shallowRef('')
const depthError = shallowRef('')
const depthSaving = shallowRef(false)
// 离开页面/关闭标签页时的收尾钩子：传入取会话 id 与"是否已结束"的 getter，避免把已结束的会话再结一次
useInterviewExit(() => activeSessionId.value, () => finishRequested.value, message => { serviceError.value = message })

type Depth = 'STANDARD' | 'THREE_LAYER' | 'PRESSURE'

// 设置页改强度要落到已创建的会话上，否则开始后仍用旧强度
// 切换动作先乐观赋值点亮按钮，再补一次 PATCH；失败则回滚成 previous 并报错
async function chooseDepth(next: Depth): Promise<void> {
  // 同值重复点击忽略；depthSaving 期间也挡住并发 PATCH，防止两次请求乱序覆盖
  if (next === depth.value || depthSaving.value) return
  // 记下旧值用于失败回滚
  const previous = depth.value
  depth.value = next
  depthError.value = ''
  // 会话还没创建时只改本地状态，创建时会带上当前 depth，无需调接口
  if (!preparedSessionId) return
  depthSaving.value = true
  try {
    // PATCH /training-sessions/:id/depth，body 只有 { depth }；失败必须回滚，否则界面显示与实际会话不一致
    await api.patch(`/training-sessions/${preparedSessionId}/depth`, { depth: next })
  } catch (reason) {
    depth.value = previous
    depthError.value = errorMessage(reason)
  } finally {
    depthSaving.value = false
  }
}

// 首屏：并行准备场景详情与语音服务可用性，两者失败互不影响
onMounted(async () => {
  if (sceneId.value) {
    try {
      // GET /scenes?size=100 拿全量再按 id 匹配（无单场景详情接口）；找不到就退化为通用标题
      const response = await api.get<ApiEnvelope<Scene[]>>('/scenes', { params: { size: 100 } })
      scene.value = response.data.data.find((item) => item.id === sceneId.value) ?? null
    } catch {
      // 场景只是展示增强，拉取失败不阻断开始面试
      scene.value = null
    }
  }
  try {
    // GET /voice/status：enabled 判断语音链路是否配置好，engine 决定用豆包实时还是 pipeline 降级链路
    const status = await api.get<ApiEnvelope<{ enabled: boolean; engine: 'doubao' | 'pipeline' }>>('/voice/status')
    engine.value = status.data.data.engine
    // 任一不满足都写入 serviceError，模板用它禁用"开始面试"按钮
    if (!status.data.data.enabled) serviceError.value = '语音服务未配置，暂时无法开始面试'
  } catch {
    serviceError.value = '无法读取语音服务状态'
  }
})

// 会话结束后跳报告页；sessionId 由子组件在结束时回传，不能依赖可能过期的 activeSessionId
async function onEnded(sessionId: string): Promise<void> {
  await router.push(`/report/${sessionId}`)
}
</script>

<template>
  <div class="page voice-page">
    <!-- 返回链接兼做状态提示：已发起结束时说明记录会保留 -->
    <RouterLink class="back" to="/scenes"><ArrowLeft :size="13" :stroke-width="1.8" aria-hidden="true" /> {{ finishRequested ? '返回场景（保留本次总结）' : '直接退出（不保留记录）' }}</RouterLink>
    <p v-if="started && serviceError" class="error-banner">{{ serviceError }}</p>

    <template v-if="!started">
      <header class="page-heading">
        <div>
          <p class="eyebrow">语音面试{{ scene ? ` · ${scene.category}` : '' }}</p>
          <h1 class="page-title">{{ scene ? scene.title : '像打电话一样面试' }}</h1>
          <p class="page-lead">
            {{ scene ? scene.roleName : '面试官' }}会先开口提问，你直接说话回答，像真实电话面试一样自然往返。
          </p>
        </div>
      </header>

      <p v-if="serviceError" class="error-banner">{{ serviceError }}</p>

      <section class="setup panel">
        <div class="setup-block">
          <p class="label">面试时长</p>
          <div class="chip-group" role="group" aria-label="面试时长">
            <button v-for="minutes in [5, 10, 15, 30, 60]" :key="minutes" type="button" class="chip" :class="{ active: duration === minutes }" @click="duration = minutes">
              {{ minutes }} 分钟
            </button>
          </div>
          <p class="hint">到时间会自动结束并生成报告；也可以随时提前结束。</p>
        </div>

        <div v-if="scene" class="setup-block scene-brief">
          <p class="label">本场信息</p>
          <p class="brief-line"><strong>{{ scene.roleName }}</strong> · {{ scene.category }} · {{ scene.difficulty }}</p>
          <p class="brief-text">{{ scene.background }}</p>
        </div>


        <!-- 追问强度三档，切换走 chooseDepth（可能触发 PATCH 与回滚） -->
        <div class="setup-block">
          <span class="block-label">追问强度</span>
          <div class="chip-group" role="group" aria-label="追问强度">
            <button type="button" class="chip" :class="{ active: depth === 'STANDARD' }" @click="chooseDepth('STANDARD')">标准</button>
            <button type="button" class="chip" :class="{ active: depth === 'THREE_LAYER' }" @click="chooseDepth('THREE_LAYER')">三层深挖</button>
            <button type="button" class="chip" :class="{ active: depth === 'PRESSURE' }" @click="chooseDepth('PRESSURE')">压力面</button>
          </div>
          <p v-if="depthError" class="hint depth-error">{{ depthError }}</p>
        </div>

        <footer class="setup-actions">
          <button class="button start" type="button" :disabled="Boolean(serviceError)" @click="started = true">
            <span class="dot" aria-hidden="true" />
            开始面试
          </button>
          <span class="hint">开始后浏览器会请求麦克风权限</span>
        </footer>
      </section>
    </template>

    <!-- 通话主体：capture-mode=voice 走语音采集；prepared-session-id 为空时由子组件自建会话
         @prepared 回填真实会话 id，@finishing 置位 finishRequested，@ended 携带会话 id 跳报告 -->
    <LiveInterviewRoom
      v-else
      capture-mode="voice"
      :scene="scene"
      :engine="engine"
      :duration-minutes="duration"
        :depth="depth"
        :prepared-session-id="preparedSessionId"
      :exit-error="serviceError"
      @ended="onEnded"
      @prepared="activeSessionId = $event"
      @finishing="finishRequested = true"
    />
  </div>
</template>

<style scoped>
.block-label { display: block; margin-bottom: 8px; color: var(--text-3); font-size: 12px; }
.voice-page { max-width: 880px; }
.back { display: inline-flex; align-items: center; gap: 6px; margin-bottom: 18px; color: var(--text-3); font-size: 12px; }
.setup { margin-top: 10px; padding: 26px; display: grid; gap: 22px; }
.setup-block { display: grid; gap: 10px; }
.label { margin: 0; color: var(--text-3); font-size: 11px; letter-spacing: .12em; }
.chip-group { display: flex; gap: 10px; flex-wrap: wrap; }
.chip { padding: 9px 20px; border: 1px solid var(--border); border-radius: 999px; background: var(--card); color: var(--text-2); font-size: 13px; cursor: pointer; }
.chip.active { border-color: var(--accent); background: var(--accent-soft); color: var(--accent-strong); }
.hint { margin: 0; color: var(--text-3); font-size: 12px; }
.depth-error { color: var(--danger, #c2410c); }
.scene-brief { padding: 16px; border: 1px solid var(--border); border-radius: 12px; background: var(--bg-2); }
.brief-line { margin: 0; font-size: 13px; }
.brief-text { margin: 6px 0 0; color: var(--text-2); font-size: 12.5px; line-height: 1.8; }
.advanced-toggle { width: fit-content; border: 0; background: transparent; color: var(--text-3); font-size: 12px; cursor: pointer; padding: 0; }
.setup-actions { display: flex; align-items: center; gap: 14px; padding-top: 6px; border-top: 1px solid var(--divider); }
.button.start { display: inline-flex; align-items: center; gap: 8px; padding: 0 24px; min-height: 44px; font-size: 14px; }
.dot { width: 8px; height: 8px; border-radius: 50%; background: #fff; }
</style>
