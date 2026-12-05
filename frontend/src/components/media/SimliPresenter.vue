<script setup lang="ts">
import { onBeforeUnmount, onMounted, shallowRef, useTemplateRef } from 'vue'
import type { SimliClient } from 'simli-client'
import { authorizedFetch } from '@/lib/api'

/**
 * 在线数字人面试官（Simli）。视频与声音是同一条 WebRTC 回流，画面比送进去的音频晚约 1 秒，
 * 所以回流带音轨时由这里的 <audio> 单独出声（ownsAudio），房间的本地 TTS 只送不播，
 * 嘴和声来自同一条流才不会错位；数字人没接管出声时 ownsAudio 为假，本地 TTS 照常出声。
 * 令牌由后端 /avatar/simli-session 现取现用（5 分钟有效，密钥不下发浏览器）。
 */
withDefaults(defineProps<{
  active?: boolean
  speaking?: boolean
  listening?: boolean
  label?: string
}>(), { active: false, speaking: false, listening: false, label: '虚拟面试官' })

const emit = defineEmits<{
  ready: [value: boolean]
  configured: [value: boolean]
  /** 失败原因（含错误码 / HTTP 状态）：交给 AvatarPresenter 直接显示给用户，不再回退本地形象。 */
  unavailable: [reason: string]
}>()

/** 8 秒还没出画就先告诉用户连得慢；20 秒仍未出画判失败，把原因上抛由页面显示。 */
const SLOW_AFTER_S = 8
const TIMEOUT_MS = 20000

const videoEl = useTemplateRef<HTMLVideoElement>('video')
const audioEl = useTemplateRef<HTMLAudioElement>('audio')
const state = shallowRef<'loading' | 'ready' | 'error'>('loading')
/** 失败原因原样给用户看：带上后端错误码与 HTTP 状态，省得同一个错误还得翻控制台。 */
const lastErrorText = shallowRef('')

// SDK 实例与音频旁路：tapped 是房间播放音轨的分析节点，tap 是只送口型不出声的出口
let client: SimliClient | null = null
let tapped: AnalyserNode | null = null
let tap: MediaStreamAudioDestinationNode | null = null
let opening: Promise<boolean> | null = null
let disposed = false
/** 建连过程中第一次真实失败原因：我们中止建连后 SDK 只会回一句“先断开了”，不能让它盖掉真原因。 */
let firstFailure = ''
/** 首帧约 7 秒：加载态按秒报数，超时就换文案并给出口，别让用户以为卡死。 */
const waited = shallowRef(0)
let clock = 0

// 建连计时：模板每秒报一次已等待秒数，重复调用先清掉旧计时器
function startClock(): void {
  window.clearInterval(clock)
  waited.value = 0
  clock = window.setInterval(() => { waited.value += 1 }, 1000)
}

function stopClock(): void {
  window.clearInterval(clock)
  clock = 0
}
/** 回流带音轨：由本组件出声。LiveKit 的 attach 会把 <audio> 的 muted 置回 false，
 *  所以没接管前必须一直静音，否则本地 TTS 与约 1 秒后的回流音会叠成两个声音。 */
let audioOwned = false
let adoptTimer = 0

// 从 audio 元素的 srcObject 里取 WebRTC 回流音轨：SDK 把音轨挂在这个元素上
function returnedTrack(): MediaStreamTrack | null {
  const stream = audioEl.value?.srcObject as MediaStream | null
  const tracks = stream?.getAudioTracks?.() ?? []
  return tracks[0] ?? null
}

// 静音回流：还没接管出声时必须保持静音，否则会和本地 TTS 叠成两个声音
function silenceReturnedAudio(): void {
  const el = audioEl.value
  if (!el) return
  audioOwned = false
  el.muted = true
}

/** 接管出声：确认回流真的有音轨，再解除静音。拿不到音轨就留给本地 TTS，避免整段无声。 */
function adoptReturnedAudio(): boolean {
  const el = audioEl.value
  if (!el || audioOwned) return audioOwned
  if (!returnedTrack()) return false
  audioOwned = true
  el.muted = false
  el.volume = 1
  void el.play().then(
    () => undefined,
    () => { audioOwned = false; el.muted = true },
  )
  window.clearInterval(adoptTimer)
  adoptTimer = 0
  return true
}

/** 音轨晚于建连到达：ready 后轮询几次，赶在第一句话之前接管。 */
function watchReturnedAudio(): void {
  window.clearInterval(adoptTimer)
  adoptTimer = window.setInterval(() => {
    if (disposed || state.value !== 'ready') { window.clearInterval(adoptTimer); adoptTimer = 0; return }
    if (adoptReturnedAudio()) { window.clearInterval(adoptTimer); adoptTimer = 0 }
  }, 250)
}

// 给建连加超时：SDK 的 start() 不保证一定 reject，超时后由我们自己判失败
function withTimeout<T>(task: Promise<T>, ms: number): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = window.setTimeout(() => reject(new Error('timeout')), ms)
    task.then(
      (value) => { window.clearTimeout(timer); resolve(value) },
      (reason) => { window.clearTimeout(timer); reject(reason) },
    )
  })
}

type ProblemDetail = { title?: string; detail?: string; status?: number }

// 把后端 ProblemDetail（RFC 7807）折成一句“原因（错误码 / HTTP 状态）”，便于直接显示
async function describeFailure(response: Response): Promise<string> {
  const problem = await response.json().catch(() => null) as ProblemDetail | null
  const code = problem?.title || (response.status === 503 ? 'SIMLI_NOT_CONFIGURED' : 'SIMLI_UNAVAILABLE')
  const message = problem?.detail || '在线数字人暂时不可用'
  return `${message}（${code} / HTTP ${response.status}）`
}

// 现取令牌：GET /avatar/simli-session，密钥不下发浏览器，令牌 5 分钟内有效
async function fetchToken(): Promise<string> {
  const response = await withTimeout(authorizedFetch('/avatar/simli-session', { method: 'GET' }), TIMEOUT_MS)
  if (!response.ok) throw new Error(await describeFailure(response))
  const body = await response.json() as { data?: { sessionToken?: string } }
  const token = body?.data?.sessionToken
  if (!token) throw new Error('数字人令牌响应里没有 sessionToken（后端 /avatar/simli-session 返回异常）')
  return token
}

/** 同一路音源再连一个 MediaStreamDestination：不出声，只供 SDK 转 PCM16 送口型。 */
function buildTap(): void {
  if (!client || !tapped || tap) return
  let destination: MediaStreamAudioDestinationNode
  try {
    // AnalyserNode.context 声明为 BaseAudioContext，这里拿到的是房间播放用的 AudioContext
    destination = (tapped.context as AudioContext).createMediaStreamDestination()
  } catch { return }
  const track = destination.stream.getAudioTracks()[0]
  if (!track) return
  try {
    client.listenToMediastreamTrack(track)
    tap = destination
  } catch { /* 推流通道开不起来：只保留无声视频 */ }
}

// 把分析节点接到旁路出口：接上之后 SDK 才拿得到音频做口型
function attachTap(): void {
  if (!tapped || !tap) return
  try { tapped.connect(tap) } catch { /* 已连上 */ }
}

// 断开旁路（打断、页面隐藏、卸载时调用），已断开就忽略异常
function detachTap(): void {
  if (!tapped || !tap) return
  try { tapped.disconnect(tap) } catch { /* 未连 */ }
}

// 释放全部资源：停计时、掐回流音、断旁路、停 SDK 与两个媒体元素
function release(): void {
  window.clearInterval(adoptTimer)
  adoptTimer = 0
  stopClock()
  silenceReturnedAudio()
  detachTap()
  tap = null
  tapped = null
  const current = client
  client = null
  if (current) {
    try { void current.stop().catch(() => undefined) } catch { /* 会话已结束 */ }
  }
  videoEl.value?.pause()
  audioEl.value?.pause()
}

/** 把 SDK 抛出来的各种形态收敛成一句能直接显示的具体原因。 */
function readReason(reason: unknown): string {
  if (reason instanceof Error) {
    if (!reason.message) return '数字人连接失败，原因未知'
    return reason.message === 'timeout' ? `数字人连接超时（${TIMEOUT_MS / 1000} 秒内没有画面）` : reason.message
  }
  if (typeof reason === 'string') {
    if (reason === 'timeout') return `数字人连接超时（${TIMEOUT_MS / 1000} 秒内没有画面）`
    if (reason === 'closed') return '数字人会话被服务端关闭'
    if (reason === 'unavailable') return '数字人连接失败，原因未知'
    return `数字人连接中断：${reason}`
  }
  return '数字人连接失败，原因未知'
}

// 统一失败出口：先释放资源、再置错误态，并把具体原因上抛给 AvatarPresenter
function fail(reason: unknown): boolean {
  if (disposed) return false
  release()
  state.value = 'error'
  lastErrorText.value = readReason(reason)
  emit('ready', false)
  emit('configured', false)
  emit('unavailable', lastErrorText.value)
  return false
}

// 建连主流程：取令牌 → 动态加载 SDK → 注册事件 → 等 start() → 切 ready 并接管回流音
async function start(): Promise<boolean> {
  const video = videoEl.value
  const audio = audioEl.value
  if (!video || !audio) return fail('unavailable')
  state.value = 'loading'
  firstFailure = ''
  startClock()
  try {
    const token = await fetchToken()
    if (disposed) return false
    const { SimliClient, LogLevel } = await import('simli-client')
    if (disposed) return false
    const instance = new SimliClient(token, video, audio, null, LogLevel.ERROR)
    client = instance
    // SDK 事件：建连中的偶发错误不立刻判失败（交给 SDK 自己重试），只有 ready 之后掉线才算失败
    instance.on('error', (detail: string) => {
      if (client !== instance) return
      if (!firstFailure) firstFailure = detail
      // 建连阶段偶发错误交给 SDK 自己重试（它最多重试 10 次）；只有建好后掉线才立刻判失败
      if (state.value === 'ready') fail(detail)
    })
    instance.on('stop', () => { if (client === instance && !disposed) fail('closed') })
    await withTimeout(instance.start(), TIMEOUT_MS)
    if (disposed || client !== instance) return false
    stopClock()
    state.value = 'ready'
    emit('ready', true)
    emit('configured', true)
    // 建连成功的收尾：开旁路送口型、接管回流音、开始播放视频
    buildTap()
    attachTap()
    // attach 解静音的回流音必须自己管：接管前一直静音，接管后才有声
    audioEl.value.muted = true
    adoptReturnedAudio()
    watchReturnedAudio()
    void video.play().catch(() => undefined)
    return true
  } catch (reason) {
    // 我们主动 stop() 会让 SDK 以“Called Disconnect Before A Connection succeeded”收尾，
    // 这句话没有诊断价值：优先报建连期间记录到的真实原因。
    const message = reason instanceof Error ? reason.message : typeof reason === 'string' ? reason : ''
    const aborted = /Called Disconnect Before/i.test(message)
    return fail(aborted && firstFailure ? firstFailure : reason)
  }
}

// 连接入口：同一时刻只允许一个建连 Promise（opening 去重），已 ready 直接返回
function connect(): Promise<boolean> {
  if (disposed) return Promise.resolve(false)
  if (state.value === 'ready') return Promise.resolve(true)
  if (opening) return opening
  const task = start()
  opening = task
  return task.finally(() => { if (opening === task) opening = null })
}

// 父级主动断开：只释放资源，不改状态机（状态由 connect 与失败路径维护）
function disconnect(): void {
  release()
}

/** 与 PhotoPresenter/HumanPresenter 同名同语义：拿到房间 TTS 播放音轨的分析节点。 */
function observeAudio(source: AnalyserNode | null): void {
  if (source !== tapped) {
    detachTap()
    tapped = source
    tap = null
  }
  if (!source) return
  buildTap()
  attachTap()
}

/** 打断/重听：清空服务端缓冲，并立刻掐掉回流音，别让上一句的尾巴还在响。 */
function finishAudio(): void {
  detachTap()
  silenceReturnedAudio()
  try { client?.ClearBuffer() } catch { /* 会话已断开 */ }
}

/** 页面隐藏时停掉视频渲染与口型推流，回来再续上，避免后台白耗带宽与 CPU。 */
function onVisibility(): void {
  if (document.hidden) {
    detachTap()
    videoEl.value?.pause()
    audioEl.value?.pause()
    return
  }
  if (state.value !== 'ready') return
  void videoEl.value?.play().catch(() => undefined)
  if (adoptReturnedAudio()) void audioEl.value?.play().catch(() => undefined)
  attachTap()
}

// 挂载即连，并监听页面可见性做省流
onMounted(() => {
  document.addEventListener('visibilitychange', onVisibility)
  void connect()
})

// 卸载：先置 disposed 挡住迟到回调，再摘监听并释放资源
onBeforeUnmount(() => {
  disposed = true
  document.removeEventListener('visibilitychange', onVisibility)
  release()
  emit('ready', false)
})

// 对外接口与 AvatarPresenter 期望的 AvatarHandle 对齐
defineExpose({
  connect, disconnect, observeAudio, finishAudio,
  isConnected: () => state.value === 'ready',
  /** 具体失败原因（含错误码 / HTTP 状态），由 AvatarPresenter 原样显示。 */
  lastError: () => lastErrorText.value,
  /** 回流音就是房间唯一声源时返回 true：本地 TTS 只送不播，避免两路声音差一秒。 */
  ownsAudio: () => adoptReturnedAudio(),
})
</script>

<template>
  <!-- 根容器：承担 aria 语义（role=group + label），与 AvatarPresenter 共用同一个可读名字 -->
  <div class="simli-presenter interviewer-art" :class="{ active, speaking, listening, connected: state === 'ready' }" :aria-label="label" role="group">
    <!-- 视频回流：静音自动播放，画面与口型都来自这一条 WebRTC 流 -->
    <video ref="video" class="simli-video" autoplay playsinline muted :aria-label="`${label} · 数字人视频`" />
    <!-- 声音回流：默认静音，确认有音轨后由 adoptReturnedAudio 解除静音 -->
    <audio ref="audio" class="simli-audio" autoplay muted playsinline />
    <!-- 加载遮罩：按秒报等待时长，超过 8 秒换成“连接较慢”的文案 -->
    <Transition name="simli-fade">
      <div v-if="state === 'loading'" class="simli-loading" role="status" aria-live="polite">
        <svg class="simli-figure" viewBox="0 0 96 124" aria-hidden="true">
          <circle cx="48" cy="34" r="17" />
          <path d="M12 124c0-24 16-39 36-39s36 15 36 39z" />
        </svg>
        <p class="simli-loading-text">
          {{ waited >= SLOW_AFTER_S ? `数字人连接较慢，仍在等待（已 ${waited} 秒）` : `正在接入数字人… 已等待 ${waited} 秒` }}
        </p>
      </div>
    </Transition>
    <!-- 状态胶囊：讲解/倾听/就绪，与 AvatarPresenter 保持同一套三态文案 -->
    <span v-if="state === 'ready'" class="simli-status">{{ speaking ? '正在讲解' : listening ? '认真倾听' : '准备就绪' }}</span>
  </div>
</template>

<style scoped>
.simli-presenter {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  height: 100%;
  overflow: hidden;
  background: radial-gradient(ellipse at center, #2a3742 0, #17212b 62%, #111a22 100%);
}
.simli-video {
  display: block;
  flex: none;
  width: auto;
  height: min(84%, 660px);
  max-width: calc(100% - 48px);
  object-fit: contain;
  border-radius: 12px;
  box-shadow: 0 12px 36px #0006;
  opacity: 0;
  transition: opacity 200ms ease-out;
}
.connected .simli-video { opacity: 1; }
.simli-audio { position: absolute; width: 1px; height: 1px; opacity: 0; pointer-events: none; }
.simli-loading { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 20px; padding: 24px; text-align: center; }
.simli-figure { width: 78px; height: 100px; fill: #7e9a93; animation: simli-breathe 2.6s ease-in-out infinite; }
.simli-loading-text { margin: 0; color: #b9c7c2; font-size: 13px; line-height: 1.7; }
.simli-error { position: absolute; inset: 0; display: grid; place-items: center; }
.simli-fade-enter-active,
.simli-fade-leave-active { transition: opacity 200ms ease-out; }
.simli-fade-enter-from { opacity: 0; }
.simli-fade-leave-to { opacity: 0; }
@keyframes simli-breathe { 0%, 100% { opacity: .22; } 50% { opacity: .38; } }
@media (prefers-reduced-motion: reduce) { .simli-figure { animation: none; opacity: .3; } }
.simli-status { position: absolute; top: 14px; left: 14px; padding: 5px 10px; border: 1px solid #ffffff70; border-radius: 20px; background: #f8fbf1cf; color: #40534d; font-size: 11px; white-space: nowrap; }
</style>
