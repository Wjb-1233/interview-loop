// 一段差异片段：相同、新增或删除
export interface DiffSegment {
  type: 'same' | 'add' | 'del'
  text: string
}

// 参与逐字对比的最大字符数，超过后退化为整段标记
const MAX_CHARS = 900

/**
 * 字符级 LCS 差异。用于话术版本与用户原话的逐字对比。
 * 超过 MAX_CHARS 时退化为整段标记，避免 O(n²) 卡顿。
 */
export function diffChars(base: string, next: string): DiffSegment[] {
  // 按码点切分，避免 emoji 等字符被拆坏
  const a = Array.from(base)
  // 新文本同样按码点切分
  const b = Array.from(next)
  // 原文为空：整体算新增
  if (!a.length) return b.length ? [{ type: 'add', text: next }] : []
  // 新文为空：整体算删除
  if (!b.length) return [{ type: 'del', text: base }]
  // 规模过大时放弃逐字对比，整段标记以避免 O(n²) 卡顿
  if (a.length * b.length > MAX_CHARS * MAX_CHARS / 4) {
    return [{ type: 'del', text: base }, { type: 'add', text: next }]
  }

  // 以原文为行、新文为列建立 LCS 表
  const m = a.length
  const n = b.length
  // dp[i][j] 表示 a[i..] 与 b[j..] 的最长公共子序列长度
  const dp: number[][] = Array.from({ length: m + 1 }, () => new Array<number>(n + 1).fill(0))
  // 从后往前填表，回溯时可直接比较下一步
  for (let i = m - 1; i >= 0; i -= 1) {
    for (let j = n - 1; j >= 0; j -= 1) {
      dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1])
    }
  }

  // 结果片段，相邻同类型会自动合并
  const out: DiffSegment[] = []
  // 追加片段，与上一段同类型则拼接而不是新建
  const push = (type: DiffSegment['type'], text: string) => {
    // 空片段不记录
    if (!text) return
    const last = out[out.length - 1]
    if (last && last.type === type) last.text += text
    else out.push({ type, text })
  }

  // 双指针回溯 LCS 表，生成差异片段
  let i = 0
  let j = 0
  // 两段都还有字符时逐位比较
  while (i < m && j < n) {
    // 字符相同：记为 same 并同时前进
    if (a[i] === b[j]) {
      push('same', a[i])
      i += 1
      j += 1
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      // 跳过原文更优：当前原文字符记为删除
      push('del', a[i])
      i += 1
    } else {
      // 否则跳过新文：当前新文字符记为新增
      push('add', b[j])
      j += 1
    }
  }
  // 原文剩余部分全部记为删除
  while (i < m) {
    push('del', a[i])
    i += 1
  }
  // 新文剩余部分全部记为新增
  while (j < n) {
    push('add', b[j])
    j += 1
  }
  return out
}

// 统计差异片段中新增与删除的字符数
export function diffStats(segments: DiffSegment[]): { added: number; removed: number } {
  // 新增与删除的字符计数
  let added = 0
  let removed = 0
  // 按码点长度累加，与 diffChars 的切分方式保持一致
  for (const segment of segments) {
    const length = Array.from(segment.text).length
    if (segment.type === 'add') added += length
    if (segment.type === 'del') removed += length
  }
  return { added, removed }
}
