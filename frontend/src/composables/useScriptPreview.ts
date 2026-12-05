import { onBeforeUnmount, shallowRef } from 'vue'

import { api, errorMessage } from '@/lib/api'
import type { ApiEnvelope, ScriptVersion } from '@/lib/types'

export function useScriptPreview(setError: (message: string) => void) {
  const previewingId = shallowRef('')
  const playingId = shallowRef('')
  // 当前音频元素与在途请求的取消句柄，卸载时要一并清理。
  let audio: HTMLAudioElement | null = null
  let controller: AbortController | null = null

  // 停止试听并复位播放态。
  function stopAudio() {
    if (audio) {
      // 先解绑回调再暂停，避免暂停动作反过来触发 ended / error。
      audio.onended = null
      audio.onerror = null
      audio.pause()
      audio = null
    }
    playingId.value = ''
  }

  // 试听某个脚本版本：再点一次正在播放的版本即停止，同一时间只允许一个请求在准备。
  async function playPreview(version: ScriptVersion): Promise<void> {
    if (playingId.value === version.id) { stopAudio(); return }
    // 已有版本在准备音频时忽略新点击，避免并发请求。
    if (previewingId.value) return
    stopAudio()
    setError('')
    previewingId.value = version.id
    const request = new AbortController()
    controller = request
    try {
      // 让后端把文本合成成音频，返回可直接播放的地址。
      const response = await api.post<ApiEnvelope<{ url: string }>>('/scripts/preview', { text: version.content }, { signal: request.signal })
      // 请求已被取消就不再继续。
      if (request.signal.aborted) return
      audio = new Audio(response.data.data.url)
      audio.onended = stopAudio
      audio.onerror = () => { stopAudio(); setError('试听音频加载失败，请稍后重试。') }
      try {
        // 浏览器可能拒绝自动播放，播放成功才算真正在播。
        await audio.play()
        playingId.value = version.id
      } catch {
        // 被拒绝时复位并提示检查声音权限。
        stopAudio()
        setError('试听播放失败，请检查浏览器声音权限后重试。')
      }
    } catch (reason) {
      // 合成失败只在请求仍然有效时上报。
      if (!request.signal.aborted) setError(errorMessage(reason))
    } finally {
      // 无论成败都清掉准备态。
      previewingId.value = ''
      controller = null
    }
  }

  // 卸载时中断请求并停掉声音。
  onBeforeUnmount(() => { controller?.abort(); stopAudio() })
  return { previewingId, playingId, playPreview }
}
