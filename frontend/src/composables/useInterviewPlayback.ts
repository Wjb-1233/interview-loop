import { shallowRef } from 'vue'

import { authorizedFetch } from '@/lib/api'

interface AvatarAudioTarget {
  observeAudio(analyser: AnalyserNode | null): void
  finishAudio(): void
  /** 数字人自己出声（回流带音轨）时为真：本地 TTS 只送不播，否则两路声音差约一秒。 */
  ownsAudio?: () => boolean
  /** 重听只能退回浏览器朗读时，向用户说明这一遍不驱动数字人口型。 */
  noticeReplayFallback?: (message: string) => void
}

/** 重听走浏览器 TTS 时口型拿不到音源，必须明说，不能假装在动。 */
const REPLAY_UNSYNCED_NOTICE = '本次重听不驱动数字人口型'

/** 数字人出声时，回流的末字比本地缓冲晚到约一秒：收尾要等这么久才算真说完。 */
const REMOTE_TAIL_MS = 1000

// 音频播放层：只负责「把后端下发的 PCM/音频播出来」和「重听」，不碰 WebRTC 连接与上传（那是房间组件的职责）。
// 链路固定为 音源 -> AnalyserNode -> (destination | 数字人)，AnalyserNode 是数字人口型的唯一音源，
// 所以正式播报与重听必须走同一个出口，否则口型会拿到另一路数据。
/** Owns playback resources only. Connection and upload lifecycle belongs to the room. */
export function useInterviewPlayback(avatar: () => AvatarAudioTarget | null, onSpeaking: () => void, onFinished: () => void) {
  // 两个对外可见的状态位：speakerActive=AI 正在出声（页面据此锁住「按住说话」），
  // replayActive=当前这遍是重听（用于把正在播放的那句高亮成「重听中」）。
  const speakerActive = shallowRef(false)
  const replayActive = shallowRef(false)
  let context: AudioContext | null = null
  let analyser: AnalyserNode | null = null
  const nodes = new Set<AudioBufferSourceNode>()
  let replay: SpeechSynthesisUtterance | null = null
  // 播放调度游标：每个新 buffer 都排在 playbackAt 之后，保证多段 PCM 首尾相接不叠音、不留缝。
  let playbackAt = 0
  /** 本地是否直连扬声器。数字人接管出声后断开这条连接，音源仍照常流向数字人做口型。 */
  let localAudible = true
  let finishTimer = 0
  // 每次 stopPlayback 自增：在途的重听请求回来后发现自己过期就直接丢弃
  let replayToken = 0

  // 惰性建 AudioContext：浏览器要求必须由用户手势之后才能发声，
  // 24kHz 与后端 TTS 采样率一致，省掉一次重采样（会引入杂音与轻微变调）。
  // analyser 先直连 destination，数字人接管出声时再断开（见 routeToAvatar）。
  function playback(): AudioContext {
    if (!context) {
      context = new AudioContext({ sampleRate: 24000 })
      analyser = context.createAnalyser()
      analyser.fftSize = 256
      analyser.connect(context.destination)
    }
    if (context.state === 'suspended') void context.resume()
    return context
  }

  /** 数字人出声时掐掉本地扬声器这条路（AnalyserNode 的另一路仍喂口型），否则同一句话说两遍。 */
  function routeToAvatar(remote: boolean): void {
    const ctx = context
    if (!ctx || !analyser) return
    if (localAudible === !remote) return
    localAudible = !remote
    try {
      if (localAudible) analyser.connect(ctx.destination)
      else analyser.disconnect(ctx.destination)
    } catch { /* 本来就没连/已断开 */ }
  }

  function clearFinish(): void {
    if (finishTimer) { window.clearTimeout(finishTimer); finishTimer = 0 }
  }

  /** 数字人出声时最后一句还在路上，收尾要延后一个回流延迟，避免提前静音掐掉尾音。 */
  function settle(): void {
    clearFinish()
    const tail = localAudible ? 0 : REMOTE_TAIL_MS
    if (!tail) {
      speakerActive.value = false
      replayActive.value = false
      onFinished()
      return
    }
    // 用一个 timer 收尾而不是每段音频各自判定：回流音轨的末尾数据比本地队列晚到，
    // 立即置 speakerActive=false 会把最后半句掐掉，也让「说完再开麦」的判定提前触发。
    finishTimer = window.setTimeout(() => {
      finishTimer = 0
      speakerActive.value = false
      replayActive.value = false
      onFinished()
    }, tail)
  }

  /**
   * 所有出声的音频都从这里进：接到同一个 AnalyserNode，
   * 数字人（Simli）与 3D 口型拿到的就是这一路，重听和正式播报没有分叉。
   */
  function queueBuffer(buffer: AudioBuffer, isReplay = false): void {
    const ctx = playback()
    routeToAvatar(avatar()?.ownsAudio?.() ?? false)
    avatar()?.observeAudio(analyser)
    const node = ctx.createBufferSource()
    node.buffer = buffer
    node.connect(analyser ?? ctx.destination)
    nodes.add(node)
    speakerActive.value = true
    if (isReplay) replayActive.value = true
    node.onended = () => {
      nodes.delete(node)
      if (!nodes.size) settle()
      node.disconnect()
    }
    // 游标落后于当前时间（比如长时间空闲、标签页被节流）时从 now+50ms 起播，
    // 否则 start 一个过去的时间点会让浏览器立刻播放并吞掉开头。
    playbackAt = Math.max(playbackAt, ctx.currentTime + 0.05)
    node.start(playbackAt)
    playbackAt += buffer.duration
    onSpeaking()
  }

  /**
   * 开口之前先把音源备好：数字人的口型靠这条 AnalyserNode 转发，
   * 等第一帧音频才建 tap 的话，先到的那句（开场提问）没有音源可转，只剩无声画面。
   */
  function preparePlayback(): void {
    const ctx = playback()
    routeToAvatar(avatar()?.ownsAudio?.() ?? false)
    if (analyser) avatar()?.observeAudio(analyser)
    if (ctx.state === 'suspended') void ctx.resume()
  }

  // 后端流式下发的是裸 PCM（单声道 24kHz Int16 小端），这里包成 AudioBuffer 再进统一出口；
  // 空数组直接返回，避免为静音片段建节点。
  function queuePcm(samples: Float32Array): void {
    if (!samples.length) return
    const ctx = playback()
    const buffer = ctx.createBuffer(1, samples.length, 24000)
    buffer.copyToChannel(samples, 0)
    queueBuffer(buffer)
  }

  // Int16 -> Float32 归一化（/32768）：Web Audio 只吃 [-1,1] 的浮点样本，直接塞整数会变成爆音。
  // 必须按小端读，后端是 little-endian；View 带 byteOffset，因为 data 可能是某个大 buffer 的切片。
  function toSamples(data: Uint8Array): Float32Array {
    const view = new DataView(data.buffer, data.byteOffset, data.byteLength)
    const samples = new Float32Array(Math.floor(data.byteLength / 2))
    for (let i = 0; i < samples.length; i++) samples[i] = view.getInt16(i * 2, true) / 32768
    return samples
  }

  // 两个入口对应两种传输：base64（JSON 信令里的音频块）与 ArrayBuffer（二进制帧/WebRTC data channel）。
  function playPcm(base64: string): void {
    const binary = atob(base64)
    const bytes = new Uint8Array(binary.length)
    for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i)
    queuePcm(toSamples(bytes))
  }
  function playPcmBinary(data: ArrayBuffer): void { queuePcm(toSamples(new Uint8Array(data))) }

  /** 重听取后端 TTS 预览的音频（与正式播报同一个合成器），解出 AudioBuffer 后走同一条播放链路。 */
  // 重听 = 重新合成：POST /scripts/preview {text} 返回 { data: { url } }，再 fetch 那个 url 取二进制，
  // 不走 api 实例而是 authorizedFetch（要带 cookie 且可能拿到跨域静态地址）。
  // 任何一步失败都返回 null，由调用方退回浏览器朗读——重听宁可音色不一致，也不能点了没反应。
  async function loadReplayBuffer(text: string, token: number): Promise<AudioBuffer | null> {
    try {
      const response = await authorizedFetch('/scripts/preview', {
        method: 'POST',
        body: JSON.stringify({ text }),
      })
      if (!response.ok) return null
      const payload = await response.json() as { data?: { url?: string } }
      const url = payload?.data?.url
      if (!url) return null
      const audio = await fetch(url, { credentials: 'include' })
      if (!audio.ok) return null
      const bytes = await audio.arrayBuffer()
      // 期间房间已关闭/被打断：别再为这遍重听新建 AudioContext
      if (token !== replayToken) return null
      const buffer = await playback().decodeAudioData(bytes)
      return buffer && buffer.duration > 0 ? buffer : null
    } catch { return null }
  }

  // 打断/离开时统一收口。顺序很关键：
  //  1) replayToken += 1 让在途的重听请求回来时发现过期（否则会突然响起一段被打断的话）；
  //  2) 先摘掉 onended 再 stop，避免停止过程触发 settle()->onFinished()，误报「AI 说完了」；
  //  3) playbackAt 归零，否则下次播报会从一个很远的未来时间点开始。
  function stopPlayback(): void {
    replayToken += 1
    clearFinish()
    avatar()?.finishAudio()
    replay = null
    replayActive.value = false
    if ('speechSynthesis' in window) window.speechSynthesis.cancel()
    for (const node of nodes) {
      node.onended = null
      try { node.stop() } catch { /* Already ended. */ }
      node.disconnect()
    }
    nodes.clear()
    speakerActive.value = false
    playbackAt = 0
  }

  /** 只有 TTS 预览不可用才退回浏览器朗读，并明说这一遍不驱动口型。 */
  function speakWithBrowser(text: string): void {
    avatar()?.noticeReplayFallback?.(REPLAY_UNSYNCED_NOTICE)
    if (!('speechSynthesis' in window)) return
    const utterance = new SpeechSynthesisUtterance(text)
    replay = utterance
    utterance.lang = 'zh-CN'
    utterance.rate = 0.92
    utterance.onstart = () => { if (replay === utterance) replayActive.value = true }
    const done = () => { if (replay === utterance) { replayActive.value = false; replay = null } }
    utterance.onend = done
    utterance.onerror = done
    window.speechSynthesis.speak(utterance)
  }

  // 「重听」入口：先打断当前播放再合成这一遍。
  // 拿到 token 前后各判一次相等，是因为合成要走两次网络往返（预览 -> 音频），
  // 期间用户完全可能又点一次重听或直接关页面，回来时 token 已变，必须丢弃这次结果以免两遍声音叠在一起。
  async function replaySpeech(text: string): Promise<void> {
    if (!text) return
    stopPlayback()
    const token = replayToken
    const buffer = await loadReplayBuffer(text, token)
    // 期间被打断/又点了重听：这遍直接作废，不叠音
    if (token !== replayToken) return
    if (buffer) { queueBuffer(buffer, true); return }
    speakWithBrowser(text)
  }

  // 组件卸载时彻底释放硬件资源：close() 之后 AudioContext 不可复用，
  // 所以 context/analyser 一并置空，下次进页面由 playback() 重建。
  function disposePlayback(): void {
    stopPlayback()
    void context?.close()
    context = null
    analyser = null
  }
  function resumePlayback(): void { if (context?.state === 'suspended') void context.resume() }
  // playbackExpired：判断队列是否已经播空（playbackAt 落后于 currentTime），
  // 房间用它确认「确实没声音在排队」再判定轮到用户回答，避免 AI 尾音还没完就开麦把用户打断。
  return { speakerActive, replayActive, playPcm, playPcmBinary, replaySpeech, stopPlayback, disposePlayback, resumePlayback, preparePlayback,
    playbackExpired: () => playbackAt <= (context?.currentTime ?? 0) }
}
