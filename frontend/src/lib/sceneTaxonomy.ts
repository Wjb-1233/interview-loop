// 场景分类的规范枚举，第一项表示全部场景
export const SCENE_CATEGORIES = [
  '全部', 'HR 初面', '技术一面', '技术二面 / 复面',
  '交叉面 / 总监面', 'HRBP/HR 终面', '大老板 / 高管终面',
] as const
// 难度分级：名称、提示语与配色基调
export const DIFFICULTY_LEVELS = [
  { name: '入门', cue: '低压力 · 基础问题', tone: 'easy' },
  { name: '中级', cue: '适度追问 · 具体依据', tone: 'medium' },
  { name: '进阶', cue: '高压力 · 深入边界', tone: 'hard' },
] as const

// 历史分类到新分类的映射，用于兼容旧数据
const legacyCategories: Record<string, string> = {
  行为面试: 'HR 初面',
  压力面试: '交叉面 / 总监面',
  技术面试: '技术一面',
  传统面试: 'HR 初面',
  通用沟通: 'HR 初面',
  薪资沟通: 'HRBP/HR 终面',
  // 基础能力提升是现行分类而非历史别名，规范枚举里没有对应页签，故归到「全部」
  基础能力提升: '全部',
}

// 把历史或未知分类归一到规范分类，未知时回退到「全部」
export function normalizeSceneCategory(category: string): string {
  // 先查历史映射
  const normalized = legacyCategories[category] ?? category
  return SCENE_CATEGORIES.some((item) => item === normalized) ? normalized : '全部'
}

// 难度对应的配色基调，未知难度按中级处理
export function difficultyTone(difficulty: string): string {
  return DIFFICULTY_LEVELS.find((item) => item.name === difficulty)?.tone ?? 'medium'
}

// 难度对应的提示语，未知难度给默认提示
export function difficultyCue(difficulty: string): string {
  return DIFFICULTY_LEVELS.find((item) => item.name === difficulty)?.cue ?? '适度追问'
}

// 判断是否为内置的基础场景
export function isFoundationScene(sceneId: string): boolean {
  return sceneId.startsWith('scene-foundation-')
}
