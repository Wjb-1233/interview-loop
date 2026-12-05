// 录音/录像的唯一出口：只负责把 MediaStream 采成 Blob，不判断会话状态、也不上传。
// 调用方（LiveInterviewRoom）把 recordingBlob() 的产物塞进 POST /voice/sessions 的 audio / video 字段；
// 文本训练不走这里，所以本文件对 TEXT 场次没有影响。
/** Captures the user's stream and owns the final MediaRecorder data boundary. */
export function useInterviewRecording() {
  let recorder: MediaRecorder | null = null
  let chunks: Blob[] = []
  let mimeType = 'audio/webm'
  function startRecording(stream: MediaStream, video: boolean): void {
    if (typeof MediaRecorder === 'undefined') return
    // 每次开录都换一个新数组，并把引用存成 currentChunks：
    // MediaRecorder 停止后仍可能补发最后一个分片，用闭包里的旧引用写进旧数组，才不会污染下一次录音。
    chunks = []
    const currentChunks = chunks
    mimeType = video ? 'video/webm' : 'audio/webm'
    // 显式声明 vp8+opus：Safari/Firefox 对裸 video/webm 的默认编码不一致，后端转写会拿到无法解码的文件；
    // 不支持时退回浏览器默认（mime 传 undefined），宁可编码不确定也要保证能录。
    const mime = video && MediaRecorder.isTypeSupported('video/webm;codecs=vp8,opus') ? 'video/webm;codecs=vp8,opus' : undefined
    recorder = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined)
    recorder.ondataavailable = event => { if (event.data.size) currentChunks.push(event.data) }
    // 1000ms 一个分片：分片越小，中途崩溃/关页时丢失的尾部越少；ondataavailable 里过滤 size=0 的空片。
    recorder.start(1000)
  }
  // 正常结束用这个：最后一个数据块要等 stop 事件触发前后才 ondataavailable，
  // 所以必须 await 'stop' 再读 chunks，否则拼出来的 Blob 会缺结尾几秒。
  async function finishRecording(): Promise<void> {
    if (!recorder || recorder.state === 'inactive') return
    const current = recorder
    await new Promise<void>(resolve => {
      current.addEventListener('stop', () => resolve(), { once: true })
      current.stop()
    })
  }
  // 异常兜底用的硬关：不等待、不收集尾部数据，只保证麦克风/摄像头指示灯灭掉
  // （组件卸载、放弃提交时调用）。try/catch 是因为已经 inactive 再 stop 会抛 InvalidStateError。
  function stopRecording(): void {
    try { if (recorder && recorder.state !== 'inactive') recorder.stop() } catch { /* Already stopped. */ }
    recorder = null
  }
  // recordingBlob 用函数而不是 computed：只有点击提交那一刻才拼 Blob，
  // 没有分片时返回 null，调用方据此决定是否给 /voice/sessions 带上 audio/video 字段。
  return { startRecording, finishRecording, stopRecording,
    recordingBlob: () => chunks.length ? new Blob(chunks, { type: mimeType }) : null }
}
