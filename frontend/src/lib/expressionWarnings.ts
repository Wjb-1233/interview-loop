// 命中的表达风险：类别、原短语与字符区间
export interface ExpressionWarning {
  label: string
  phrase: string
  start: number
  end: number
}

// 风险类别到触发短语的映射
const patterns: Record<string, string[]> = {
  命令式表达: ['你必须', '少废话', '照我说的做'],
  推卸责任: ['不关我的事', '都是他们的问题', '我没办法'],
  绝对化表达: ['绝对不可能', '你总是', '你从来不'],
}

// 扫描文本，返回全部命中短语及其位置
export function findExpressionWarnings(text: string): ExpressionWarning[] {
  // 收集命中结果
  const matches: ExpressionWarning[] = []
  // 逐类遍历关键词
  for (const [label, phrases] of Object.entries(patterns)) {
    for (const phrase of phrases) {
      // 从头查找该短语首次出现的位置
      let index = text.indexOf(phrase)
      // 同一短语可能在文中多次出现，循环处理
      while (index !== -1) {
        // 记录命中片段与字符区间
        matches.push({ label, phrase, start: index, end: index + phrase.length })
        // 从当前位置之后继续查找，避免重叠重复计数
        index = text.indexOf(phrase, index + phrase.length)
      }
    }
  }
  // 按位置升序排列，同起点时长片段优先
  return matches.sort((left, right) => left.start - right.start || right.end - left.end)
}
