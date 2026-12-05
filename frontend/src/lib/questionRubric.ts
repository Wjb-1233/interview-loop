import type { QuestionRubric } from './contracts/interviewAssessment'

// 校验并规范化外部传入的考察标准，非法数据直接抛错
export function importedRubric(value: unknown): QuestionRubric | null {
  // 缺省值视为没有考察标准
  if (value === undefined || value === null) return null
  // 必须是对象且带 competency 名称
  if (typeof value !== 'object' || !('competency' in value) || typeof value.competency !== 'string') throw new Error('考察标准需要 competency 名称。')
  // 以字典形式读取其余字段
  const row = value as Record<string, unknown>
  // 读取文字数组字段，类型不符时抛错
  const list = (key: string): string[] => {
    // 缺省为空数组
    const items = row[key] ?? []
    // 非数组或含非字符串元素都视为非法
    if (!Array.isArray(items) || items.some(item => typeof item !== 'string')) throw new Error(`${key} 需要文字数组。`)
    return items as string[]
  }
  // 组装标准化结果，版本缺省为 v1，其余可选字段给默认值
  return { competency: value.competency, version: typeof row.version === 'string' ? row.version : 'v1',
    requiredPoints: list('requiredPoints'), acceptableVariants: list('acceptableVariants'), commonMistakes: list('commonMistakes'),
    transferQuestions: list('transferQuestions'), referenceUrl: typeof row.referenceUrl === 'string' ? row.referenceUrl : null,
    reviewed: row.reviewed === true }
}
