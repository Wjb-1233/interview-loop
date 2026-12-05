<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowLeft, Camera, Mic, Volume2 } from 'lucide-vue-next'

import PermissionDialog from '@/components/media/PermissionDialog.vue'
import LiveInterviewRoom from '@/components/training/LiveInterviewRoom.vue'
import { useInterviewExit } from '@/composables/useInterviewExit'
import { api, errorMessage } from '@/lib/api'
import type { ApiEnvelope, Scene } from '@/lib/types'

const route = useRoute()
const router = useRouter()
// 场景/计划/任务三个 query 参数都从路由取，非字符串（数组或缺失）一律按空处理
const sceneId = computed(() => (typeof route.query.sceneId === 'string' ? route.query.sceneId : ''))
const planId = computed(() => (typeof route.query.planId === 'string' ? route.query.planId : ''))
const taskKey = computed(() => (typeof route.query.taskKey === 'string' ? route.query.taskKey : ''))

const scene = shallowRef<Scene | null>(null)
// started 是"设置页 / 面试中"的状态开关，为 true 后整块换成 LiveInterviewRoom
const started = shallowRef(false)
// 时长来自 query，非法值兜底 10 分钟
const duration = shallowRef(Number(route.query.duration) || 10)
// 上层可能预先建好会话并用 query 带 sessionId 进来；preparedSessionId 是常量，activeSessionId 会被 @prepared 更新
const preparedSessionId = typeof route.query.sessionId === 'string' ? route.query.sessionId : ''
const activeSessionId = shallowRef(preparedSessionId)
// 已发起结束：用于返回链接文案与离开钩子的幂等判断
const finishRequested = shallowRef(false)
// 正在切换到语音页：切页不是"丢弃本次训练"，要在离开钩子里排除掉
const transferring = shallowRef(false)
const initialDepth = (useRoute().query.depth as 'STANDARD' | 'THREE_LAYER' | 'PRESSURE') || 'STANDARD'
const engine = shallowRef<'doubao' | 'pipeline'>('doubao')
const depth = shallowRef<'STANDARD' | 'THREE_LAYER' | 'PRESSURE'>(initialDepth)
const error = shallowRef('')
const depthError = shallowRef('')
const depthSaving = shallowRef(false)
// 离开页面收尾：已结束或正在切语音都算"有效离开"，不再触发丢弃会话
useInterviewExit(() => activeSessionId.value, () => finishRequested.value || transferring.value, message => { error.value = message })

// 设置页改强度要落到已创建的会话上，否则开始后仍用旧强度
async function chooseDepth(next: 'STANDARD' | 'THREE_LAYER' | 'PRESSURE'): Promise<void> {
  if (next === depth.value || depthSaving.value) return
  const previous = depth.value
  depth.value = next
  depthError.value = ''
  if (!preparedSessionId) return
  depthSaving.value = true
  try {
    await api.patch(`/training-sessions/${preparedSessionId}/depth`, { depth: next })
  } catch (reason) {
    depth.value = previous
    depthError.value = errorMessage(reason)
  } finally {
    depthSaving.value = false
  }
}
// 权限/设备问题要能指出具体原因，才谈得上“可执行的处理”
const deviceIssue = shallowRef<'' | 'permission' | 'device' | 'busy' | 'insecure' | 'unsupported'>('')
const preview = ref<HTMLVideoElement | null>(null)

const cameraOn = ref(false)
const cameraLabel = shallowRef('未授权')
const micLevel = ref(0)
const micHeard = ref(false)
const speakerOk = ref(false)
const networkLabel = shallowRef('检测中')
const checking = ref(false)

// 权限状态要能自己显示出来，用户才知道该点按钮还是该去改站点设置
type PermState = 'unknown' | 'prompt' | 'granted' | 'denied' | 'unsupported'
const cameraPerm = shallowRef<PermState>('unknown')
const microphonePerm = shallowRef<PermState>('unknown')
const waitingForAllow = ref(false)
const showGuide = ref(false)
const mediaDevices = ['camera', 'microphone'] as Array<'camera' | 'microphone'>

const ready = computed(() => cameraOn.value && micHeard.value)

function permLabel(state: PermState): string {
  if (state === 'granted') return '已允许'
  if (state === 'denied') return '已被拒绝'
  if (state === 'prompt') return '未申请'
  if (state === 'unsupported') return '无法探测'
  return '未检测'
}

// 权限状态汇总成一行文案，让用户知道该点按钮还是去改站点设置
const permissionText = computed(
  () => `摄像头权限：${permLabel(cameraPerm.value)} · 麦克风权限：${permLabel(microphonePerm.value)}`,
)

// 引导弹窗只针对被拒绝的设备；一个都没拒绝就两台都列出来
const guideDevices = computed<Array<'camera' | 'microphone'>>(() => {
  const denied: Array<'camera' | 'microphone'> = []
  if (cameraPerm.value === 'denied') denied.push('camera')
  if (microphonePerm.value === 'denied') denied.push('microphone')
  return denied.length ? denied : mediaDevices
})

// 按失败原因给出可执行步骤：不同错误对应不同修法，避免只有一句"失败"
const deviceSteps = computed<string[]>(() => {
  if (deviceIssue.value === 'permission') {
    return [
      '点浏览器地址栏左侧的图标（锁形或调节滑块）',
      '打开「站点设置」，把「摄像头」和「麦克风」都改成「允许」',
      '回到本页点「重新申请权限」；如果仍然读不到设备，刷新页面后重来',
    ]
  }
  if (deviceIssue.value === 'busy') return ['关掉正在占用摄像头的程序（会议、录屏、直播软件）', '点「重新申请权限」重新检测']
  if (deviceIssue.value === 'device') return ['确认摄像头和麦克风已连接，并在系统设置里可见', '点「重新申请权限」重新检测']
  if (deviceIssue.value === 'insecure') return ['用 http://localhost 或 https 地址打开本页，浏览器才允许使用摄像头']
  return []
})

// 把 getUserMedia 抛出的 DOMException.name 归类成页面能用的话术；先判 isSecureContext，因为非安全上下文里各浏览器报错名并不统一
function deviceReason(reason: unknown): '' | 'permission' | 'device' | 'busy' | 'insecure' | 'unsupported' {
  const name = (reason as DOMException)?.name ?? ''
  if (!window.isSecureContext) return 'insecure'
  if (name === 'NotAllowedError' || name === 'SecurityError') return 'permission'
  if (name === 'NotFoundError' || name === 'DevicesNotFoundError' || name === 'OverconstrainedError') return 'device'
  if (name === 'NotReadableError' || name === 'TrackStartError') return 'busy'
  return 'unsupported'
}

// 错误类型 → 用户可读的一句话结论
function deviceMessage(kind: '' | 'permission' | 'device' | 'busy' | 'insecure' | 'unsupported'): string {
  if (kind === 'permission') return '摄像头或麦克风权限被拒绝，视频面试无法开始'
  if (kind === 'device') return '没有找到摄像头或麦克风'
  if (kind === 'busy') return '摄像头被其他程序占用，视频面试无法开始'
  if (kind === 'insecure') return '当前地址不能使用摄像头：需要 localhost 或 https'
  return '这个浏览器不支持摄像头，请用 Chrome / Edge 最新版'
}

// 媒体资源放在模块级而不是 ref：这些是浏览器句柄，不需要响应式，改动会引发模板重渲染反而浪费
// closeCamera 统一回收它们，避免重复申请时上一路流还在占用摄像头
let stream: MediaStream | null = null
let audioContext: AudioContext | null = null
let analyser: AnalyserNode | null = null
let levelFrame = 0

// 查询已有授权状态（不触发弹窗）；浏览器不支持 permissions API 时返回 unsupported
async function permissionState(name: 'camera' | 'microphone'): Promise<PermState> {
  if (!navigator.permissions?.query) return 'unsupported'
  try {
    // Chrome 支持 camera / microphone 两个名字，但 TS 的 PermissionName 联合类型里还没收录
    const status = await navigator.permissions.query({ name } as unknown as PermissionDescriptor)
    return status.state as PermState
  } catch {
    return 'unsupported'
  }
}

// 一次性刷新摄像头与麦克风的权限状态
async function probePermissions(): Promise<void> {
  cameraPerm.value = await permissionState('camera')
  microphonePerm.value = await permissionState('microphone')
}

let waitTimer = 0
// 超时之后旧请求可能才回来，用序号让它作废，避免状态被迟到的结果覆盖
let attemptNo = 0
// 组件已卸载：迟到的 getUserMedia 结果不能再写状态或占用设备
let disposed = false

// 结束"等待授权"状态并清掉超时定时器，成功/失败/卸载都要调
function endWaiting(): void {
  if (waitTimer) {
    window.clearTimeout(waitTimer)
    waitTimer = 0
  }
  waitingForAllow.value = false
}

// 申请摄像头+麦克风：整个流程要处理权限探测、20 秒超时、旧请求迟到、成功后刷状态五件事
async function openCamera(): Promise<void> {
  if (disposed) return
  // 连 getUserMedia 都没有：先分清是浏览器太旧还是当前不是安全上下文（http 非 localhost）
  if (!navigator.mediaDevices?.getUserMedia) {
    deviceIssue.value = window.isSecureContext ? 'unsupported' : 'insecure'
    error.value = deviceMessage(deviceIssue.value)
    return
  }
  checking.value = true
  error.value = ''
  showGuide.value = false
  // (1) 先探测并展示权限状态，用户不用自己去浏览器菜单里猜
  await probePermissions()
  if (disposed) return
  // (2) 发起请求的同时把「已经发出去了」明说在页面上，否则用户会以为按钮没反应
  waitingForAllow.value = true
  // 每次申请领一个序号；回来时序号对不上说明已被超时或下一次申请作废
  const seq = ++attemptNo
  // 20 秒没等到结果就主动作废本次尝试（attemptNo+1），否则浏览器把弹窗藏起来时用户会一直干等
  waitTimer = window.setTimeout(() => {
    waitTimer = 0
    attemptNo += 1
    waitingForAllow.value = false
    checking.value = false
    if (cameraOn.value) return
    error.value = '20 秒内没有等到浏览器的授权结果。如果没看到授权弹窗，点「重新申请权限」再试，或按下面的步骤改站点设置'
  }, 20000)
  try {
    // 申请前先释放旧流，否则同一设备被自己占着会报 NotReadableError
    closeCamera()
    // 音视频一起要：视频 720p，音频给默认设备；一次授权同时覆盖摄像头和麦克风
    const next = await navigator.mediaDevices.getUserMedia({ video: { width: 1280, height: 720 }, audio: true })
    // 迟到的流必须立刻停掉，否则摄像头指示灯会一直亮着
    if (seq !== attemptNo) {
      next.getTracks().forEach((track) => track.stop())
      return
    }
    stream = next
    endWaiting()
    error.value = ''
    // 预览静音播放（模板上 muted）；自动播放被拦时忽略，不影响后续面试
    if (preview.value) {
      preview.value.srcObject = stream
      await preview.value.play().catch(() => undefined)
    }
    cameraOn.value = true
    deviceIssue.value = ''
    // 分辨率以设备实际协商结果为准，拿不到就显示请求值
    const track = stream.getVideoTracks()[0]
    cameraLabel.value = `已就绪 ${track?.getSettings().width ?? 1280}×${track?.getSettings().height ?? 720}`
    // 开始监听麦克风电平，"已收到声音"才能把开始按钮解锁
    watchMicrophone()
    // (5) 授权成功后刷新状态文字；查询结果可能滞后，真实拿到的流才是准的
    // 拿到真实流就直接判定为已授权：permissions API 的查询结果可能滞后
    await probePermissions()
    cameraPerm.value = 'granted'
    microphonePerm.value = 'granted'
  } catch (reason) {
    // 失败也可能来自已作废的旧请求，同样先校验序号
    if (seq !== attemptNo) return
    endWaiting()
    deviceIssue.value = deviceReason(reason)
    error.value = deviceMessage(deviceIssue.value)
    if (deviceIssue.value === 'permission') {
      // (4) 浏览器不会再弹窗：交给三步引导弹窗，而不是只留一行报错
      cameraPerm.value = 'denied'
      microphonePerm.value = 'denied'
      showGuide.value = true
    }
  } finally {
    checking.value = false
  }
}

// 用 AnalyserNode 读时域峰值算麦克风电平：requestAnimationFrame 逐帧刷新，超过阈值即认为用户已发声
function watchMicrophone(): void {
  if (!stream) return
  const track = stream.getAudioTracks()[0]
  if (!track) {
    deviceIssue.value = 'device'
    error.value = '没有检测到麦克风：视频面试需要麦克风，插好后点「重新申请权限」'
    return
  }
  try {
    audioContext = new AudioContext()
    analyser = audioContext.createAnalyser()
    analyser.fftSize = 1024
    audioContext.createMediaStreamSource(stream).connect(analyser)
    const data = new Uint8Array(analyser.fftSize)
    // analyser 被 closeCamera 置空即结束循环，避免卸载后继续跑 rAF
    const loop = () => {
      if (!analyser) return
      analyser.getByteTimeDomainData(data)
      let peak = 0
      for (const value of data) peak = Math.max(peak, Math.abs(value - 128))
      // 归一化到 0~1；阈值 0.18 是"确认说过话"的判据，一旦命中就保持 true（不会因为安静下来又变回未检测）
      micLevel.value = Math.min(1, peak / 64)
      if (micLevel.value > 0.18) micHeard.value = true
      levelFrame = requestAnimationFrame(loop)
    }
    loop()
    // 设备被拔掉/被系统回收时轨道会 ended，这里回落到"未开启"并提示重试
    track.addEventListener('ended', () => {
      cameraOn.value = false
      error.value = '设备已断开，请重新插好设备后再试'
    })
  } catch {
    // 电平检测失败不影响开始
  }
}

// 扬声器自检：播 0.4 秒 660Hz 低音量提示音，播完即关闭 AudioContext 释放资源
function testSpeaker(): void {
  try {
    const context = new AudioContext()
    const oscillator = context.createOscillator()
    const gain = context.createGain()
    oscillator.frequency.value = 660
    gain.gain.value = 0.08
    oscillator.connect(gain).connect(context.destination)
    oscillator.start()
    oscillator.stop(context.currentTime + 0.4)
    oscillator.onended = () => {
      void context.close()
      speakerOk.value = true
    }
  } catch {
    speakerOk.value = false
  }
}

// 释放整条媒体链路：先停动画帧，再关音频上下文，最后停所有轨道
function closeCamera(): void {
  if (levelFrame) cancelAnimationFrame(levelFrame)
  levelFrame = 0
  analyser = null
  if (audioContext) { void audioContext.close().catch(() => undefined); audioContext = null }
  stream?.getTracks().forEach((track) => track.stop())
  stream = null
  cameraOn.value = false
}

// 开始面试前再确认一次设备就绪（摄像头已开 + 麦克风收到过声音），随后主动释放设备交给面试房间
function start(): void {
  if (!ready.value) {
    error.value = '还没检测到麦克风声音：先对着麦克风说一句话，确认电平有反应'
    return
  }
  closeCamera()
  started.value = true
}

// 一键改用语音面试：除了把参数带到语音路由，还要拦住复测任务（必须保留原训练方式）
function switchToVoice(): void {
  if (planId.value && taskKey.value === 'retest') { error.value = '本项复测需要保留原训练方式，请恢复摄像头后继续。'; return }
  // 一键切语音：场景、追问强度、语言、训练计划任务原样带过去，用户不用重选
  // 先释放设备再切页，否则语音页申请麦克风时会撞上自己占用的轨道
  closeCamera()
  // transferring 让离开钩子把这次跳转当成正常切换
  transferring.value = true
  void router.push({
    name: 'voice',
    query: {
      sceneId: sceneId.value,
      depth: depth.value,
      // 带上已建好的会话 id，语音页会复用同一场而不是新建
      sessionId: activeSessionId.value,
      duration: String(duration.value),
      ...(planId.value ? { planId: planId.value, taskKey: taskKey.value } : {}),
    },
  })
}

// 面试结束后跳报告页，用子组件回传的 sessionId（activeSessionId 可能已过期）
async function onEnded(sessionId: string): Promise<void> {
  await router.push(`/report/${sessionId}`)
}

onMounted(async () => {
  // 进页面就先摆出权限状态：「未申请 / 已允许 / 已被拒绝」，别让用户自己去浏览器菜单里找
  // GET /voice/status 只取 engine（豆包实时 or pipeline 降级）；失败静默，连接问题由面试房间自行上报
  try { engine.value = (await api.get<ApiEnvelope<{ engine: 'doubao' | 'pipeline' }>>('/voice/status')).data.data.engine } catch { /* room reports connection errors */ }
  await probePermissions()
  // Network Information API 不是标准必备项，取不到就只显示在线/离线
  const connection = (navigator as unknown as { connection?: { effectiveType?: string; downlink?: number } }).connection
  networkLabel.value = navigator.onLine
    ? `${connection?.effectiveType ?? 'online'}${connection?.downlink ? ` · ${Math.round(connection.downlink)} Mbps` : ''}`
    : '离线'
  if (sceneId.value) {
    // GET /scenes?size=100 取全量后按 id 匹配（没有单场景详情接口）；失败只是标题退化，不阻断面试
    try {
      const response = await api.get<ApiEnvelope<Scene[]>>('/scenes', { params: { size: 100 } })
      scene.value = response.data.data.find((item) => item.id === sceneId.value) ?? null
    } catch {
      scene.value = null
    }
  }
})

// 卸载时收尾：作废在途的授权请求（attemptNo++ 让迟到结果失效）、停掉等待超时、释放所有轨道
onBeforeUnmount(() => { disposed = true; attemptNo++; endWaiting(); closeCamera() })

// 防止未使用变量告警
void errorMessage
</script>

<template>
  <div class="page video-page">
    <RouterLink class="back" to="/scenes"><ArrowLeft :size="13" :stroke-width="1.8" aria-hidden="true" /> {{ finishRequested ? '返回场景（保留本次总结）' : '直接退出（不保留记录）' }}</RouterLink>

    <template v-if="!started">
      <header class="page-heading">
        <div>
          <p class="eyebrow">视频面试{{ scene ? ` · ${scene.category}` : '' }}</p>
          <h1 class="page-title">{{ scene ? scene.title : '坐在对面，像真面试一样' }}</h1>
          <p class="page-lead">与卡通面试官面对面交流，直接开口回答，全程不显示问答字幕；结束后查看评分与回放。</p>
        </div>
      </header>

      <!-- 设备错误块：一句结论 + 分步处理说明 + 重试/改用语音两条出路 -->
      <div v-if="error" class="device-error" role="alert">
        <p class="error-banner">{{ error }}</p>
        <ol v-if="deviceSteps.length && !showGuide" class="device-steps">
          <li v-for="(step, index) in deviceSteps" :key="index">{{ step }}</li>
        </ol>
        <div class="device-actions">
          <button class="button secondary" type="button" :disabled="checking" @click="openCamera">
            {{ checking ? '正在检测…' : '重新申请权限' }}
          </button>
          <button class="button secondary" type="button" @click="switchToVoice">改用语音面试</button>
        </div>
      </div>

      <section class="setup panel">
        <!-- 本地预览（CSS 镜像、静音），摄像头未开时显示申请入口 -->
        <div class="preview-wrap">
          <video ref="preview" class="preview" muted />
          <div v-if="!cameraOn" class="preview-empty">
            <Camera :size="22" :stroke-width="1.6" aria-hidden="true" />
            <span>摄像头未开启</span>
            <button class="button" type="button" :disabled="checking" @click="openCamera">
              {{ checking ? '正在申请…' : '开启摄像头和麦克风' }}
            </button>
            <small class="perm-tip">点击后浏览器会弹出授权窗口，在里面点「允许」即可。</small>
          </div>
        </div>
        <p class="perm-status">{{ permissionText }}</p>

        <div class="checks">
          <div class="check">
            <span class="check-icon"><Camera :size="14" :stroke-width="1.8" aria-hidden="true" /></span>
            <div><strong>摄像头</strong><small>{{ cameraOn ? cameraLabel : '未检测' }}</small></div>
          </div>
          <!-- 三项自检：摄像头、麦克风电平条、扬声器提示音，加一项网络 -->
          <div class="check">
            <span class="check-icon"><Mic :size="14" :stroke-width="1.8" aria-hidden="true" /></span>
            <div>
              <strong>麦克风</strong>
              <small>{{ micHeard ? '已收到声音' : '请说一句话' }}</small>
              <span class="meter" aria-hidden="true"><i :style="{ width: `${Math.round(micLevel * 100)}%` }" /></span>
            </div>
          </div>
          <div class="check">
            <span class="check-icon"><Volume2 :size="14" :stroke-width="1.8" aria-hidden="true" /></span>
            <div><strong>扬声器</strong><small>{{ speakerOk ? '已确认' : '点一下测试音' }}</small></div>
            <button class="mini" type="button" @click="testSpeaker">播放测试音</button>
          </div>
          <div class="check">
            <span class="check-icon">网</span>
            <div><strong>网络</strong><small>{{ networkLabel }}</small></div>
          </div>
        </div>

        <div class="setup-block">
          <p class="label">面试时长</p>
          <div class="chip-group" role="group" aria-label="面试时长">
            <button v-for="minutes in [5, 10, 15, 30, 60]" :key="minutes" type="button" class="chip" :class="{ active: duration === minutes }" @click="duration = minutes">
              {{ minutes }} 分钟
            </button>
          </div>
          <p class="hint">到时间会自动结束并生成报告；也可以随时提前结束。</p>
        </div>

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
          <button class="button start" type="button" :disabled="!ready" @click="start">
            <span class="dot" aria-hidden="true" />
            开始面试
          </button>
          <button class="link" type="button" @click="switchToVoice">改用语音面试 →</button>
          <span class="hint">{{ ready ? '准备好就坐下开始' : deviceIssue ? '设备未就绪：按上面的步骤处理后再开始' : '先检测设备并说一句话' }}</span>
        </footer>
      </section>

      <!-- 授权等待（20 秒内）与已被拒绝两种弹窗，后者带三步引导 -->
      <PermissionDialog v-if="waitingForAllow" variant="waiting" :devices="mediaDevices" />
      <PermissionDialog v-if="showGuide" variant="denied" :devices="guideDevices" @retry="openCamera" @close="showGuide = false" />
    </template>

    <!-- 面试主体：capture-mode=video 走摄像头链路；@prepared 回填真实会话 id，@finishing 置位结束标记，@switch-voice 交给同一套切语音逻辑 -->
    <LiveInterviewRoom
      v-else
      capture-mode="video"
      :scene="scene"
      :engine="engine"
      :duration-minutes="duration"
      :depth="depth"
      :prepared-session-id="preparedSessionId"
      :exit-error="error"
      @ended="onEnded"
      @prepared="activeSessionId = $event"
      @finishing="finishRequested = true"
      @switch-voice="switchToVoice"
    />
  </div>
</template>

<style scoped>
.block-label { display: block; margin-bottom: 8px; color: var(--text-3); font-size: 12px; }
.video-page { max-width: 980px; }
.back { display: inline-flex; align-items: center; gap: 6px; margin-bottom: 18px; color: var(--text-3); font-size: 12px; }
.setup { margin-top: 10px; padding: 24px; display: grid; gap: 20px; }
.preview-wrap { position: relative; border-radius: 14px; overflow: hidden; background: #0b0b0e; aspect-ratio: 16 / 9; }
.preview { width: 100%; height: 100%; object-fit: cover; transform: scaleX(-1); }
.preview-empty { position: absolute; inset: 0; display: grid; place-items: center; align-content: center; gap: 10px; padding: 20px; color: rgba(255, 255, 255, .78); font-size: 13px; text-align: center; }
.perm-status { margin: -6px 0 0; color: var(--text-3); font-size: 12px; line-height: 1.6; }
.perm-tip { max-width: 320px; color: rgba(255, 255, 255, .72); font-size: 12px; line-height: 1.7; }
.checks { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.check { display: flex; align-items: center; gap: 10px; padding: 12px 14px; border: 1px solid var(--border); border-radius: 10px; }
.check-icon { display: grid; place-items: center; width: 26px; height: 26px; border-radius: 8px; background: var(--overlay-2); color: var(--text-2); font-size: 11px; }
.check strong { display: block; font-size: 12.5px; }
.check small { color: var(--text-3); font-size: 11px; }
.meter { display: block; margin-top: 5px; width: 120px; height: 4px; border-radius: 99px; background: var(--track); overflow: hidden; }
.meter i { display: block; height: 100%; background: var(--accent); transition: width .12s linear; }
.mini { margin-left: auto; padding: 4px 10px; border: 1px solid var(--border); border-radius: 999px; background: transparent; color: var(--text-2); font-size: 11px; cursor: pointer; }
.setup-block { display: grid; gap: 10px; }
.label { margin: 0; color: var(--text-3); font-size: 11px; letter-spacing: .12em; }
.chip-group { display: flex; gap: 10px; flex-wrap: wrap; }
.chip { padding: 9px 20px; border: 1px solid var(--border); border-radius: 999px; background: var(--card); color: var(--text-2); font-size: 13px; cursor: pointer; }
.chip.active { border-color: var(--accent); background: var(--accent-soft); color: var(--accent-strong); }
.hint { margin: 0; color: var(--text-3); font-size: 12px; }
.depth-error { color: var(--danger, #c2410c); }
.setup-actions { display: flex; align-items: center; gap: 16px; padding-top: 6px; border-top: 1px solid var(--divider); }
.button.start { display: inline-flex; align-items: center; gap: 8px; padding: 0 24px; min-height: 44px; font-size: 14px; }
.dot { width: 8px; height: 8px; border-radius: 50%; background: #fff; }
.advanced-toggle { width: fit-content; border: 0; background: transparent; color: var(--text-3); font-size: 12px; cursor: pointer; padding: 0; }
.link { border: 0; background: transparent; color: var(--text-3); font-size: 12px; cursor: pointer; }
.device-error { display: grid; gap: 10px; padding: 14px 16px; border: 1px solid var(--danger); border-radius: 12px; background: var(--bg-2); }
.device-error .error-banner { margin: 0; }
.device-steps { margin: 0; padding-left: 18px; color: var(--text-2); font-size: 12.5px; line-height: 1.9; }
.device-actions { display: flex; gap: 10px; flex-wrap: wrap; }
</style>
