import { onBeforeUnmount, onMounted, readonly, shallowRef } from 'vue'

interface RecognitionResult {
  isFinal: boolean
  0: { transcript: string }
}

interface RecognitionEvent {
  results: ArrayLike<RecognitionResult>
}

interface BrowserRecognition {
  lang: string
  continuous: boolean
  interimResults: boolean
  onstart: (() => void) | null
  onresult: ((event: RecognitionEvent) => void) | null
  onerror: ((event: { error: string }) => void) | null
  onend: (() => void) | null
  start(): void
  stop(): void
  abort(): void
}

type RecognitionConstructor = new () => BrowserRecognition
type SpeechWindow = Window & {
  SpeechRecognition?: RecognitionConstructor
  webkitSpeechRecognition?: RecognitionConstructor
}

export function useBrowserSpeech() {
  const available = shallowRef(false)
  const secureContext = shallowRef(true)
  const listening = shallowRef(false)
  const speaking = shallowRef(false)
  const transcript = shallowRef('')
  const interim = shallowRef('')
  const error = shallowRef('')
  const autoRead = shallowRef(true)
  // 当前这一轮识别实例，同一时间只允许存在一个。
  let recognition: BrowserRecognition | null = null

  // 挂载后探测浏览器是否提供语音识别能力，并确认当前是否安全上下文。
  onMounted(() => {
    const browser = window as SpeechWindow
    available.value = Boolean(browser.SpeechRecognition || browser.webkitSpeechRecognition)
    secureContext.value = window.isSecureContext
  })

  // 开始一轮识别：先停掉播报和上一轮识别，再重置文本。
  function start(): void {
    const browser = window as SpeechWindow
    const Constructor = browser.SpeechRecognition || browser.webkitSpeechRecognition
    if (!Constructor) {
      // 没有原生识别能力时，引导用户换浏览器或走文字模式。
      error.value = '当前浏览器不支持网页语音识别，请使用最新版 Chrome / Edge，或切换文字模式。'
      return
    }
    // 先停播报，避免自己正在播的声音被麦克风收进去。
    stopSpeaking()
    // 掐断上一轮识别，防止两路结果混在一起。
    recognition?.abort()
    transcript.value = ''
    interim.value = ''
    error.value = ''
    const instance = new Constructor()
    // 单次识别、中文、开启临时结果，界面上才能边说边显示。
    instance.lang = 'zh-CN'
    instance.continuous = false
    instance.interimResults = true
    // 真正开始采集时才标记为「正在听」。
    instance.onstart = () => { listening.value = true }
    instance.onresult = (event) => {
      let finalText = ''
      let interimText = ''
      // 按 isFinal 把结果分成已定稿和临时两部分。
      for (let index = 0; index < event.results.length; index += 1) {
        const result = event.results[index]
        if (!result) continue
        if (result.isFinal) finalText += result[0].transcript
        else interimText += result[0].transcript
      }
      // 分别写回，界面据此区分最终文本和还在变的文本。
      transcript.value = finalText.trim()
      interim.value = interimText.trim()
    }
    // 常见错误码翻译成可操作的中文提示。
    instance.onerror = (event) => {
      const messages: Record<string, string> = {
        'not-allowed': '麦克风权限被拒绝。请在 Chrome 网站设置中允许麦克风；若使用局域网 HTTP 地址，请换用 HTTPS 测试地址。',
        'service-not-allowed': '语音识别服务不可用。请检查网络，或切换文字模式。',
        'audio-capture': '没有检测到可用麦克风，请检查设备与浏览器权限。',
        network: '语音识别服务连接失败，请检查网络后重试。',
        'no-speech': '没有听到语音，请靠近麦克风再试一次。',
      }
      // 未覆盖的错误码给一句通用兜底文案。
      error.value = messages[event.error] ?? '语音识别没有完成，请重试或切换文字模式。'
    }
    // 识别结束时收尾：退出聆听态，并把只剩临时结果的内容兜底成最终文本。
    instance.onend = () => {
      listening.value = false
      if (!transcript.value && interim.value) transcript.value = interim.value
      interim.value = ''
      // 只有自己仍是当前实例时才释放引用，避免误清掉新一轮。
      if (recognition === instance) recognition = null
    }
    recognition = instance
    // 启动可能因权限等原因同步抛错，这里兜住并给出提示。
    try { instance.start() }
    catch { recognition = null; error.value = '无法启动麦克风，请检查浏览器权限后重试。' }
  }

  // 温和停止：让浏览器把已经识别到的内容正常交出来。
  function stop(): void {
    recognition?.stop()
  }

  // 停止所有正在进行的播报。
  function stopSpeaking(): void {
    if ('speechSynthesis' in window) window.speechSynthesis.cancel()
    speaking.value = false
  }

  // 播报一段文字：识别与播报互斥，先停识别再开口。
  function speak(text: string): void {
    if (!text.trim()) return
    if (!('speechSynthesis' in window) || !('SpeechSynthesisUtterance' in window)) {
      // 不支持语音合成时，引导用户直接看文字。
      error.value = '当前浏览器不支持语音播报，请直接阅读面试官的文字回复。'
      return
    }
    // 正在听就先停掉，避免自说自听。
    if (listening.value) stop()
    stopSpeaking()
    error.value = ''
    const utterance = new SpeechSynthesisUtterance(text)
    // 中文播报，语速用默认的 1 倍。
    utterance.lang = 'zh-CN'
    utterance.rate = 1
    // 有中文音色就显式指定，否则交给系统默认音色。
    const chineseVoice = window.speechSynthesis.getVoices().find((voice) => voice.lang.toLowerCase().startsWith('zh'))
    if (chineseVoice) utterance.voice = chineseVoice
    // 播报状态与失败提示都通过回调回写到响应式状态。
    utterance.onstart = () => { speaking.value = true }
    utterance.onend = () => { speaking.value = false }
    utterance.onerror = () => { speaking.value = false; error.value = '播报失败，可以点击“重播提问”再试。' }
    window.speechSynthesis.speak(utterance)
  }

  // 卸载时中断识别并停播，避免后台继续占用麦克风。
  onBeforeUnmount(() => {
    recognition?.abort()
    stopSpeaking()
  })

  return {
    available: readonly(available), secureContext: readonly(secureContext),
    listening: readonly(listening), speaking: readonly(speaking),
    transcript, interim: readonly(interim), error: readonly(error), autoRead,
    start, stop, speak, stopSpeaking,
  }
}
