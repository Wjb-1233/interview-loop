<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useTemplateRef } from 'vue'

const props = withDefaults(defineProps<{
  active?: boolean
  speaking?: boolean
  listening?: boolean
  label?: string
}>(), { active: false, speaking: false, listening: false, label: '微课老师' })
const emit = defineEmits<{ ready: [value: boolean]; configured: [value: boolean] }>()

// 主体素材：375×396 毛绒小熊（public/avatars/cartoon/bear.png）。
// 加载失败时回退到下方 SVG 兔子（保留原实现）。
const BEAR_SRC = '/avatars/cartoon/bear.png'
// 主体图片加载失败标记：模板据此切到下面的 SVG 兔子兜底（fallback class 同源）
const failed = ref(false)

const TAU = Math.PI * 2
const VIEW_W = 200
const FRAME_MS = 1000 / 30          // 30fps 上限
const BLINK_MS = 140                // 一次眨眼（闭合+睁开）总时长
const BLINK_MIN_MS = 3000           // 3-7s 随机一次
const BLINK_SPAN_MS = 4000
const FLOAT_MS = 2600               // 待机浮动周期
const FLOAT_PX = 4                  // ±4px
const SWAY_MS = 5400                // 左右摇摆周期
const SWAY_DEG = 1                  // ±1°
const NOD_DEG = 2                   // 说话点头 ±2°
const LEAN_DEG = 2                  // 倾听前倾 2°
const TILT_DEG = 1.5                // 倾听歪头 1.5°
const EYE_GAIN = 1.03               // 倾听眼睛放大
const MOUTH_GAIN = 0.08             // 说话嘴部纵向缩放 1.0→1.08
const JUMP_PX = 2.2                 // 说话轻微上跳

// 状态文案：由 speaking / listening 两个 prop 决定，模板底部胶囊直接显示
const statusText = computed(() => (props.speaking ? '正在讲解' : props.listening ? '认真倾听' : '准备就绪'))

// ---- 标定：相对 375×396 原图宽高的比例（放大截图量取，见下方 CSS mask 同步）----
// 左眼盒 x127..164 / y118..155 → 中心 (145.5,136.5)
// 右眼盒 x211..252 / y131..163 → 中心 (231.5,147)
// 嘴盒   x170..204 / y164..184 → 中心 (187,174)

// 小熊分支的元素引用：整体盒、头部、眼/嘴遮罩与左右眼睑
const host = useTemplateRef<HTMLDivElement>('host')
const bearBox = useTemplateRef<HTMLDivElement>('bearBox')
const bearHead = useTemplateRef<HTMLDivElement>('bearHead')
const lensEyeLeft = useTemplateRef<HTMLDivElement>('lensEyeLeft')
const lensEyeRight = useTemplateRef<HTMLDivElement>('lensEyeRight')
const mouthImg = useTemplateRef<HTMLImageElement>('mouthImg')
const lips = useTemplateRef<HTMLDivElement>('lips')
const lidLeft = useTemplateRef<HTMLElement>('lidLeft')
const lidRight = useTemplateRef<HTMLElement>('lidRight')

// SVG 兔子分支的元素引用：同一套动作改成写 transform 属性
const pose = useTemplateRef<SVGGElement>('pose')
const head = useTemplateRef<SVGGElement>('head')
const tail = useTemplateRef<SVGGElement>('tail')
const earLeft = useTemplateRef<SVGGElement>('earLeft')
const earRight = useTemplateRef<SVGGElement>('earRight')
const browGroup = useTemplateRef<SVGGElement>('browGroup')
const eyeLeft = useTemplateRef<SVGGElement>('eyeLeft')
const eyeRight = useTemplateRef<SVGGElement>('eyeRight')
const mouth = useTemplateRef<SVGEllipseElement>('mouth')
const mouthLine = useTemplateRef<SVGPathElement>('mouthLine')
const tongue = useTemplateRef<SVGEllipseElement>('tongue')

let raf = 0
let lastStamp = 0
let clock = 0
let scale = 0.65
let focused = true
let reduced = false
let lean = 0
let eyeScale = 1
let earPerk = 0
let loud = 0
let mouthPx = 0
let blinkStart = -1
let nextBlinkAt = 3200
let analyser: AnalyserNode | null = null
let freqs: Uint8Array | null = null
let synthPhase = 0
let synthFreq = 7.2
let synthTimer = 0
let gate = 1
let gateUntil = 0
let quietMs = 0
let motionQuery: MediaQueryList | null = null
let observer: ResizeObserver | null = null

// 每帧拼数值与写属性都走这三个小工具：统一精度，并自动跳过未挂载的元素
const num = (value: number): string => value.toFixed(2)
const setTransform = (element: Element | null, value: string): void => { element?.setAttribute('transform', value) }
const setStyle = (element: HTMLElement | null, value: string): void => { if (element) element.style.transform = value }

// 容器宽度 → SVG 视口（200 宽）的缩放比：兔子分支的像素位移要按它换算成视口单位
function measure(): void {
  const width = host.value?.clientWidth ?? 0
  scale = width > 8 ? width / VIEW_W : 0.65
}

// 说话包络：有真实音频时读频谱能量，没有时用 6-9Hz 随机包络模拟
function gateTick(): void {
  if (clock < gateUntil) return
  gate = Math.random() < 0.22 ? 0.15 : 1
  gateUntil = clock + 180 + Math.random() * 300
}

// 没有真实音频时的模拟包络：6–9Hz 随机频率的正弦，模仿说话的起伏节奏
function synthStep(dt: number): number {
  synthTimer -= dt
  if (synthTimer <= 0) { synthTimer = 240 + Math.random() * 220; synthFreq = 6 + Math.random() * 3 }
  synthPhase = (synthPhase + (dt / 1000) * synthFreq) % 1
  return Math.pow(0.5 + 0.5 * Math.sin(synthPhase * TAU), 1.6)
}

// 静音超过 600ms（视频没旁白/被静音）就退化成模拟包络，避免嘴不动
function sampleEnvelope(dt: number): number {
  gateTick()
  const node = analyser
  if (node) {
    if (!freqs || freqs.length !== node.frequencyBinCount) freqs = new Uint8Array(node.frequencyBinCount)
    node.getByteFrequencyData(freqs)
    const bins = Math.min(freqs.length, 48)
    let sum = 0
    for (let index = 2; index < bins; index += 1) sum += freqs[index]
    const level = Math.min(1, (sum / Math.max(1, bins - 2) / 255) * 2.4)
    quietMs = level < 0.02 ? quietMs + dt : 0
    if (quietMs < 600) return level * gate
  }
  return synthStep(dt) * gate
}

// 每帧入口：先算眨眼、倾听缓动等公共状态，再分别驱动小熊与兔子两套动画
function frame(stamp: number): void {
  // 先排下一帧再算本帧：单帧里抛错也不会让动画永久停摆
  raf = requestAnimationFrame(frame)
  if (!lastStamp) { lastStamp = stamp; return }
  const dt = stamp - lastStamp
  // 30fps 节流：不足一帧间隔直接返回，省掉多余的合成开销
  if (dt < FRAME_MS - 1.5) return
  lastStamp = stamp
  // 用累加时钟而不是绝对时间戳：切后台回来不会一次跳很远（单帧最多计 80ms）
  clock += Math.min(dt, 80)
  const time = clock / 1000

  // 眨眼：3-7s 随机一次，整次 140ms（reduced-motion 下也保留）
  if (blinkStart < 0 && clock >= nextBlinkAt) blinkStart = clock
  let lid = 1                                     // 1 全开，0 全闭
  if (blinkStart >= 0) {
    const progress = (clock - blinkStart) / BLINK_MS
    if (progress >= 1) { blinkStart = -1; nextBlinkAt = clock + BLINK_MIN_MS + Math.random() * BLINK_SPAN_MS }
    else if (progress < 0.32) lid = 1 - progress / 0.32
    else if (progress < 0.53) lid = 0
    else lid = (progress - 0.53) / 0.47
  }

  // 减弱动效时彻底关掉说话/倾听动画，但眨眼保留（眨眼是状态反馈，不属于装饰动效）
  const speaking = props.speaking && !reduced
  const listening = props.listening && !reduced
  // 减弱动效：所有缓动目标归零，直接落回静态姿态
  if (reduced) {
    lean = 0; eyeScale = 1; earPerk = 0
  } else {
    const leanTarget = listening ? LEAN_DEG : 0
    const eyeTarget = listening ? EYE_GAIN : 1
    const perkTarget = listening ? 1 : 0
    lean += (leanTarget - lean) * 0.1
    eyeScale += (eyeTarget - eyeScale) * 0.12
    earPerk += (perkTarget - earPerk) * 0.1
  }

  // 说话强度做非对称平滑：张嘴快（0.55）、收嘴慢（0.3），否则嘴部会明显抖动
  const target = speaking ? sampleEnvelope(dt) : 0
  loud += (target - loud) * (target > loud ? 0.55 : 0.3)
  const openPx = speaking ? 3 + 3 * loud : 0        // SVG 兔子开口 3-6px
  mouthPx += (openPx - mouthPx) * 0.5

  // ===== 小熊（主体）=====
  if (!failed.value) {
    // 浮动 + 摇摆 + 前倾叠成一次 transform 写入，避免逐属性改样式触发重排
    const floatPx = reduced ? 0 : Math.sin((clock / FLOAT_MS) * TAU) * FLOAT_PX
    const sway = reduced ? 0 : Math.sin((clock / SWAY_MS) * TAU) * SWAY_DEG
    const jump = speaking ? -JUMP_PX * loud : 0
    setStyle(bearBox.value, `translateY(${num(floatPx + jump)}px) rotate(${num(sway + lean)}deg)`)

    // 说话时按 3.1Hz 点头，倾听时换成歪头，两者不叠加
    const nod = speaking && !reduced ? Math.sin(time * TAU * 3.1) * NOD_DEG : 0
    setStyle(bearHead.value, `rotate(${num(nod + (listening ? TILT_DEG : 0))}deg)`)

    const eyeNow = `scale(${num(eyeScale)})`
    setStyle(lensEyeLeft.value, eyeNow)
    setStyle(lensEyeRight.value, eyeNow)

    // 嘴部纵向缩放 1.0→1.08 与唇缝暗部透明度同步取 loud：声音越大嘴越张
    setStyle(mouthImg.value, `scaleY(${num(reduced ? 1 : 1 + MOUTH_GAIN * loud)})`)
    const lipsOpen = reduced ? 0 : loud
    setStyle(lips.value, `scaleY(${num(1 + 0.3 * lipsOpen)})`)
    if (lips.value) lips.value.style.opacity = num(Math.min(1, lipsOpen * 0.9))

    // 眨眼用遮罩位移模拟：闭合程度 0→1 换算成 translateY 百分比
    const close = 1 - lid
    const lidY = `translateY(${num(-125 + 125 * close)}%)`
    setStyle(lidLeft.value, lidY)
    setStyle(lidRight.value, lidY)
    lidLeft.value?.style.setProperty('--lid', num(close))
    lidRight.value?.style.setProperty('--lid', num(close))
  }

  // ===== SVG 兔子（图片加载失败时的兜底）=====
  if (failed.value) {
    // 兔子分支的浮动幅度要除以缩放比，否则大屏上幅度会明显偏大
    const breath = reduced ? 0 : (Math.sin((clock / FLOAT_MS) * TAU) * FLOAT_PX) / Math.max(0.2, scale)
    setTransform(pose.value, `translate(0 ${num(breath)}) rotate(${num(lean)} 100 252)`)
    const nod = speaking ? Math.sin(time * TAU * 3.1) * NOD_DEG : 0
    setTransform(head.value, `rotate(${num(nod + lean * 0.35)} 100 158)`)
    const sway = reduced ? 0 : Math.sin((clock / SWAY_MS) * TAU) * 3.2
    const swaySlow = reduced ? 0 : Math.sin((time * TAU) / 9.4 + 1.1) * 2.4
    const perk = earPerk * 7
    setTransform(earLeft.value, `rotate(${num(2 + perk + sway + swaySlow)} 72 52)`)
    setTransform(earRight.value, `rotate(${num(-2 - perk + sway - swaySlow)} 128 52)`)
    setTransform(tail.value, `rotate(${num(reduced ? 0 : Math.sin((time * TAU) / 8.6) * 7)} 58 200)`)
    // 眼睛缩放与眨眼纵向压缩合成一个 scale，再用 translate 以各自眼心为原点
    const eyeX = `scale(${num(eyeScale)} ${num(eyeScale * lid)})`
    setTransform(eyeLeft.value, `translate(84 100) ${eyeX} translate(-84 -100)`)
    setTransform(eyeRight.value, `translate(116 100) ${eyeX} translate(-116 -100)`)
    setTransform(browGroup.value, `translate(0 ${num(reduced ? 0 : -2.6 * loud - 1.2 * earPerk)})`)
    // 嘴部椭圆按开口像素反算半径：ry/rx 越大嘴越张，舌头与唇线随之淡入淡出
    const ry = Math.max(0.35, mouthPx / 2 / scale)
    const rx = 7 + (mouthPx * 0.1) / scale
    mouth.value?.setAttribute('ry', num(ry))
    mouth.value?.setAttribute('rx', num(rx))
    mouth.value?.setAttribute('cy', num(126 - ry * 0.5))
    tongue.value?.setAttribute('cy', num(126 - ry * 0.5 + ry * 0.42))
    tongue.value?.setAttribute('rx', num(rx * 0.58))
    tongue.value?.setAttribute('ry', num(Math.max(0, ry * 0.34)))
    tongue.value?.setAttribute('opacity', num(Math.max(0, Math.min(1, (mouthPx - 1.6) / 2))))
    mouthLine.value?.setAttribute('opacity', num(Math.max(0, Math.min(1, 1 - mouthPx / 2.2))))
  }
}

// 动画循环的启动闸门：只有页面可见且窗口有焦点时才跑 rAF
function start(): void {
  if (raf || document.visibilityState !== 'visible' || !focused) return
  lastStamp = 0
  raf = requestAnimationFrame(frame)
}

function stop(): void {
  if (raf) cancelAnimationFrame(raf)
  raf = 0
}

// 可见性与焦点变化都收敛到 sync 一处判断，避免多个监听各写一份状态
function sync(): void { if (document.visibilityState === 'visible' && focused) start(); else stop() }
function onBlur(): void { focused = false; sync() }
function onFocus(): void { focused = true; sync() }
function onMotionChange(): void { reduced = motionQuery?.matches ?? false }

// 对外的连接契约：本组件不需要网络连接，直接开始动画并回报成功
function connect(): Promise<boolean> {
  start()
  return Promise.resolve(true)
}

// 接入房间 TTS 的分析节点：有真实音频就优先用它驱动口型
function observeAudio(source: AnalyserNode | null): void {
  analyser = source
  freqs = null
}

// 打断/重听：清掉分析源与嘴部状态，让嘴立刻闭合
function finishAudio(): void {
  analyser = null
  freqs = null
  quietMs = 0
  loud = 0
  mouthPx = 0
}

// 其余接口与数字人组件同名同语义，房间可以无差别调用
function disconnect(): void { finishAudio() }
function isConnected(): boolean { return true }

// 挂载：测量尺寸、监听容器变化与“减弱动效”开关，然后启动动画
onMounted(() => {
  measure()
  observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure)
  if (observer && host.value) observer.observe(host.value)
  // 跟随系统“减弱动效”设置，运行中切换也立刻生效
  motionQuery = window.matchMedia('(prefers-reduced-motion: reduce)')
  reduced = motionQuery.matches
  motionQuery.addEventListener('change', onMotionChange)
  document.addEventListener('visibilitychange', sync)
  window.addEventListener('blur', onBlur)
  window.addEventListener('focus', onFocus)
  start()
  // 与 AvatarPresenter 保持一致：连接完成后异步回报，避免在挂载渲染过程中向上抛事件
  void nextTick(() => { emit('ready', true); emit('configured', true) })
})

// 卸载：停动画并摘掉全部监听，避免组件销毁后仍被回调
onBeforeUnmount(() => {
  stop()
  observer?.disconnect()
  observer = null
  motionQuery?.removeEventListener('change', onMotionChange)
  document.removeEventListener('visibilitychange', sync)
  window.removeEventListener('blur', onBlur)
  window.removeEventListener('focus', onFocus)
  emit('ready', false)
})

// 对外接口：微课页通过 ref 调用 observeAudio / finishAudio 来驱动口型
defineExpose({ connect, disconnect, observeAudio, finishAudio, isConnected })
</script>

<template>
  <!-- 容器：承担 aria 语义与状态 class，所有动画节点都在里面 -->
  <div ref="host" class="avatar-presenter cartoon-presenter" :class="{ active, speaking, listening, fallback: failed }" :aria-label="label" role="group">
    <!-- 主体小熊：同一张图被裁成多个遮罩层叠，靠逐帧 transform 做出“会动的头” -->
    <template v-if="!failed">
      <div ref="bearBox" class="bear-box" aria-hidden="true">
        <!-- 底层原图；加载失败（error）就切到下面的 SVG 兔子兜底 -->
        <img class="bear-img bear-base" :src="BEAR_SRC" alt="" draggable="false" @error="failed = true" />

        <!-- 头部：软边遮罩内单独旋转，实现点头 / 歪头 -->
        <div ref="bearHead" class="bear-head">
          <img class="bear-img" :src="BEAR_SRC" alt="" draggable="false" />

          <!-- 左右眼：遮罩内局部放大 1.03（倾听） -->
          <div ref="lensEyeLeft" class="lens lens-eye-left">
            <img class="bear-img" :src="BEAR_SRC" alt="" draggable="false" />
          </div>
          <div ref="lensEyeRight" class="lens lens-eye-right">
            <img class="bear-img" :src="BEAR_SRC" alt="" draggable="false" />
          </div>

          <!-- 嘴部：同一张图在遮罩内纵向缩放 1.0→1.08 + 唇缝暗部 -->
          <div class="lens lens-mouth">
            <img ref="mouthImg" class="bear-img" :src="BEAR_SRC" alt="" draggable="false" />
            <div ref="lips" class="lips"></div>
          </div>

          <!-- 眨眼：与毛色接近的软边遮罩，自上而下闭合 -->
          <span ref="lidLeft" class="lid lid-left"></span>
          <span ref="lidRight" class="lid lid-right"></span>
        </div>
      </div>
    </template>

    <!-- 兜底形象：纯 SVG 兔子，各分组带 ref 供脚本直接改 transform -->
    <svg v-else class="cartoon-stage" viewBox="0 0 200 267" role="img" :aria-label="`${label}：会动的卡通动物`">
      <defs>
        <radialGradient id="cartoon-fur" cx="45%" cy="28%" r="78%">
          <stop offset="0" stop-color="#F9E6CE" />
          <stop offset="1" stop-color="#E3BE97" />
        </radialGradient>
        <radialGradient id="cartoon-face" cx="42%" cy="26%" r="80%">
          <stop offset="0" stop-color="#FFF4E4" />
          <stop offset="1" stop-color="#EBC9A7" />
        </radialGradient>
        <radialGradient id="cartoon-ground" cx="50%" cy="50%" r="50%">
          <stop offset="0" stop-color="rgba(96,66,42,.26)" />
          <stop offset="1" stop-color="rgba(96,66,42,0)" />
        </radialGradient>
      </defs>

      <ellipse cx="100" cy="250" rx="56" ry="12" fill="url(#cartoon-ground)" />

      <!-- 姿态分组：ref 与脚本里的 pose/head/ear/eye/mouth 一一对应 -->
      <g ref="pose" data-part="pose">
        <g ref="tail" data-part="tail">
          <circle cx="57" cy="228" r="11" fill="#F7E4CE" stroke="rgba(120,80,50,.2)" stroke-width="2" />
        </g>

        <ellipse cx="100" cy="208" rx="46" ry="55" fill="url(#cartoon-fur)" stroke="rgba(120,80,50,.2)" stroke-width="2" />
        <ellipse cx="100" cy="216" rx="29" ry="36" fill="#FFF8EE" opacity=".8" />
        <ellipse cx="60" cy="202" rx="13" ry="18" fill="url(#cartoon-fur)" stroke="rgba(120,80,50,.16)" stroke-width="1.6" transform="rotate(12 60 202)" />
        <ellipse cx="140" cy="202" rx="13" ry="18" fill="url(#cartoon-fur)" stroke="rgba(120,80,50,.16)" stroke-width="1.6" transform="rotate(-12 140 202)" />

        <rect x="66" y="146" width="68" height="14" rx="7" fill="var(--accent)" opacity=".92" />
        <circle cx="122" cy="153" r="7.5" fill="var(--accent)" />
        <path d="M124 157 q4 12 -1 18 q-5 -6 -4 -18 z" fill="var(--accent)" opacity=".86" />

        <g ref="head" data-part="head">
          <g ref="earLeft" data-part="ear-left">
            <ellipse cx="72" cy="34" rx="15" ry="27" fill="url(#cartoon-fur)" stroke="rgba(120,80,50,.2)" stroke-width="2" />
            <ellipse cx="72" cy="37" rx="7.5" ry="16" fill="#EFB3AB" opacity=".85" />
          </g>
          <g ref="earRight" data-part="ear-right">
            <ellipse cx="128" cy="34" rx="15" ry="27" fill="url(#cartoon-fur)" stroke="rgba(120,80,50,.2)" stroke-width="2" />
            <ellipse cx="128" cy="37" rx="7.5" ry="16" fill="#EFB3AB" opacity=".85" />
          </g>

          <circle cx="100" cy="96" r="56" fill="url(#cartoon-face)" stroke="rgba(120,80,50,.2)" stroke-width="2" />

          <ellipse cx="68" cy="114" rx="10" ry="6.5" fill="#EE9A92" opacity=".4" />
          <ellipse cx="132" cy="114" rx="10" ry="6.5" fill="#EE9A92" opacity=".4" />

          <ellipse cx="100" cy="118" rx="27" ry="19" fill="#FFFAF3" opacity=".92" />
          <ellipse cx="100" cy="112" rx="7" ry="5.2" fill="#6B4A33" />
          <ellipse cx="97.4" cy="110.4" rx="2" ry="1.5" fill="#fff" opacity=".55" />

          <ellipse ref="mouth" data-part="mouth" cx="100" cy="126" rx="7" ry="0.4" fill="#6B4A33" />
          <ellipse ref="tongue" cx="100" cy="127" rx="4" ry="1" fill="#E08C86" opacity="0" />
          <path ref="mouthLine" d="M92 124 q8 6 16 0" fill="none" stroke="#6B4A33" stroke-width="2.4" stroke-linecap="round" opacity="1" />

          <g ref="browGroup" data-part="brows">
            <path d="M73 87 Q80 82 87 86" fill="none" stroke="#6B4A33" stroke-width="3" stroke-linecap="round" opacity=".72" />
            <path d="M113 86 Q120 82 127 87" fill="none" stroke="#6B4A33" stroke-width="3" stroke-linecap="round" opacity=".72" />
          </g>

          <g ref="eyeLeft" data-part="eye-left">
            <ellipse cx="84" cy="100" rx="7.4" ry="8.2" fill="#3F312A" />
            <circle cx="81.6" cy="97.4" r="2.2" fill="#fff" opacity=".9" />
          </g>
          <g ref="eyeRight" data-part="eye-right">
            <ellipse cx="116" cy="100" rx="7.4" ry="8.2" fill="#3F312A" />
            <circle cx="113.6" cy="97.4" r="2.2" fill="#fff" opacity=".9" />
          </g>
        </g>
      </g>
    </svg>
    <span class="avatar-status">{{ statusText }}</span>
  </div>
</template>

<style scoped>
.cartoon-presenter { position: relative; width: 100%; height: 100%; overflow: hidden; background: #EEDEC9; }
.cartoon-presenter.fallback { background: radial-gradient(ellipse at 50% 24%, #FFFAF2 0, #F1E9DC 58%, #DED7CB 100%); }
.cartoon-stage { display: block; width: 100%; height: 100%; }

/* 图片盒与 375×396 原图等比，mask 百分比即原图比例 */
.bear-box { position: absolute; left: 0; right: 0; bottom: 0; width: 100%; aspect-ratio: 375 / 396; transform-origin: 50% 100%; will-change: transform; }
.bear-img { position: absolute; inset: 0; display: block; width: 100%; height: 100%; }
.bear-base {
  -webkit-mask-image: linear-gradient(180deg, rgba(0, 0, 0, 0) 0, #000 6%);
  mask-image: linear-gradient(180deg, rgba(0, 0, 0, 0) 0, #000 6%);
}
.bear-head {
  position: absolute; inset: 0; transform-origin: 50.7% 54.3%; will-change: transform;
  -webkit-mask-image: radial-gradient(ellipse 35% 25% at 50.7% 30.3%, #000 70%, rgba(0, 0, 0, 0) 100%);
  mask-image: radial-gradient(ellipse 35% 25% at 50.7% 30.3%, #000 70%, rgba(0, 0, 0, 0) 100%);
}

/* 左眼中心 (0.388, 0.3447)、右眼中心 (0.6173, 0.3712)：倾听时各放大 1.03 */
.lens { position: absolute; inset: 0; }
.lens-eye-left {
  transform-origin: 38.8% 34.47%;
  -webkit-mask-image: radial-gradient(ellipse 7.4% 7.2% at 38.8% 34.47%, #000 60%, rgba(0, 0, 0, 0) 100%);
  mask-image: radial-gradient(ellipse 7.4% 7.2% at 38.8% 34.47%, #000 60%, rgba(0, 0, 0, 0) 100%);
}
.lens-eye-right {
  transform-origin: 61.73% 37.12%;
  -webkit-mask-image: radial-gradient(ellipse 7.8% 6.8% at 61.73% 37.12%, #000 60%, rgba(0, 0, 0, 0) 100%);
  mask-image: radial-gradient(ellipse 7.8% 6.8% at 61.73% 37.12%, #000 60%, rgba(0, 0, 0, 0) 100%);
}

/* 嘴部中心 (0.4987, 0.4394)：遮罩内同一张图纵向缩放 1.0→1.08 + 唇缝暗部 */
.lens-mouth {
  -webkit-mask-image: radial-gradient(ellipse 5.2% 2.9% at 49.87% 43.94%, #000 76%, rgba(0, 0, 0, 0) 100%);
  mask-image: radial-gradient(ellipse 5.2% 2.9% at 49.87% 43.94%, #000 76%, rgba(0, 0, 0, 0) 100%);
}
.lens-mouth img { transform-origin: 49.87% 43.94%; }
.lips {
  position: absolute; left: 45.3%; top: 42.3%; width: 9.4%; height: 4%; border-radius: 50%;
  transform-origin: 50% 50%; opacity: 0; will-change: transform, opacity;
  background: radial-gradient(ellipse at 50% 46%, rgba(58, 16, 14, .92) 0, rgba(58, 16, 14, .7) 52%, rgba(58, 16, 14, 0) 84%);
}

/* 眼睑：与毛色接近的软边遮罩，闭合时自上而下盖住眼睛 */
.lid {
  position: absolute; border-radius: 50%; transform: translateY(-125%); will-change: transform;
  background: radial-gradient(ellipse 58% 54% at 50% 44%, #F1C98F 58%, rgba(241, 201, 143, 0) 100%);
}
.lid::after {
  content: ''; position: absolute; left: 14%; right: 14%; top: 44%; height: 26%; border-radius: 50%;
  background: radial-gradient(ellipse at 50% 50%, rgba(120, 78, 50, .5), rgba(120, 78, 50, 0) 76%);
  opacity: calc(var(--lid, 0) * .85);
}
.lid-left { left: 33.2%; top: 28.9%; width: 11.3%; height: 11.1%; }
.lid-right {
  left: 55.6%; top: 31.8%; width: 12.3%; height: 10.6%;
  background: radial-gradient(ellipse 58% 54% at 50% 44%, #E7B87F 58%, rgba(231, 184, 127, 0) 100%);
}

.avatar-status { position: absolute; top: 14px; left: 14px; padding: 5px 10px; border: 1px solid #ffffff70; border-radius: 20px; background: #f8fbf1cf; color: #40534d; font-size: 11px; white-space: nowrap; }
</style>
