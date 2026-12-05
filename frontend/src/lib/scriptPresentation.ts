import type { Scene } from './types'

// 话术的展示基调，用于前端配色
export type ScriptTone = 'professional' | 'concise' | 'warm' | 'review'

// 把话术风格映射为标签、基调与用途说明
export function scriptPresentation(style: string): { label: string; tone: ScriptTone; purpose: string } {
  // 正式/专业风格归并为「专业」
  if (style === '正式' || style === '专业') {
    return { label: '专业', tone: 'professional', purpose: '结构完整、措辞稳妥，适合正式面试回答。' }
  }
  // 简洁风格强调结论先行
  if (style === '简洁') {
    return { label: '简洁', tone: 'concise', purpose: '先交代结论，保留最重要的事实和下一步。' }
  }
  // 亲和风格先回应对方关切
  if (style === '亲和') {
    return { label: '亲和', tone: 'warm', purpose: '先回应对方关切，再表达自己的考虑。' }
  }
  // 其余情况按复盘优化展示，标签回退为原风格名
  return { label: style || '复盘优化', tone: 'review', purpose: '来自训练报告的针对性改写。' }
}

// 根据角色名推断与面试者的关系
export function sceneRelation(scene: Scene): string {
  // 角色名可能为空，末尾统一兜底
  const role = scene.roleName
  // 招聘方相关角色
  if (/HR|招聘经理|人力/.test(role)) return '招聘方'
  // 管理或直属汇报关系
  if (/主管|负责人|总监|直属/.test(role)) return '团队管理者'
  // 其余带「面试官」字样的角色
  if (role.includes('面试官')) return '面试官'
  return role || '其他沟通对象'
}
