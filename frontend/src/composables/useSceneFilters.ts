import { computed, shallowRef, watch, type ShallowRef } from 'vue'
import { useRoute } from 'vue-router'

import type { Scene } from '@/lib/types'
import { DIFFICULTY_LEVELS, normalizeSceneCategory, SCENE_CATEGORIES, isFoundationScene } from '@/lib/sceneTaxonomy'

// 场景列表的多级筛选：行业 → 岗位 → 面试阶段 → 难度逐级串联。
// 每一级的可选项都由上一级已筛出的数据反推，保证下拉里不会出现「选了必然空列表」的值。
export function useSceneFilters(scenes: ShallowRef<Scene[]>) {
  const route = useRoute()
// 阶段初值取自路由 query.category，这样从其他页面带分类跳进来时能直接落到对应页签。
  const activeCategory = shallowRef(normalizeSceneCategory(String(route.query.category ?? '全部')))
  // 下面几级的默认值都是「全部」，表示不参与筛选。
  const activeIndustry = shallowRef('全部行业')
  const activePosition = shallowRef('全部岗位')
  const activeDifficulty = shallowRef('全部难度')
  // 关键词搜索框的内容，最终列表里做模糊匹配。
  const query = shallowRef('')

// 计划上下文同样来自 query：从训练计划进入时，选场景与开会话都要带上 planId/taskKey，
// 后端才能把这次训练挂回计划任务。recommendedSceneId 有值表示「只练这一场」，列表随之收敛。
  const planId = computed(() => String(route.query.planId ?? ''))
  const taskKey = computed(() => String(route.query.taskKey ?? ''))
  const recommendedSceneId = computed(() => String(route.query.sceneId ?? ''))
  const foundationFocus = computed(() => isFoundationScene(recommendedSceneId.value))
// 别人自建的场景不进公共目录；基础练习场景平时隐藏，只有被计划指定时才露出来。
  const catalogScenes = computed(() => scenes.value.filter((scene) =>
    (!scene.mine || scene.id === recommendedSceneId.value) && (!isFoundationScene(scene.id) || (foundationFocus.value && scene.id === recommendedSceneId.value))))
// 行业选项从数据反推并去重，基础练习场景不参与——它没有真实行业归属。
  const industries = computed(() => ['全部行业', ...new Set(catalogScenes.value
    .filter((scene) => !isFoundationScene(scene.id)).map((scene) => scene.industry))])
// 「综合行业」是通用题，任何行业筛选下都应当出现，所以这里用或条件兜住。
  const industryScenes = computed(() => catalogScenes.value.filter((scene) =>
    activeIndustry.value === '全部行业' || scene.industry === activeIndustry.value || scene.industry === '综合行业'))
  // 岗位选项按当前行业收敛并去重，避免出现必然空列表的组合。
  const positions = computed(() => ['全部岗位', ...new Set(catalogScenes.value
    .filter((scene) => activeIndustry.value === '全部行业' || scene.industry === activeIndustry.value)
    .map((scene) => scene.position))])
// 同理，「应届毕业生」岗位对任何岗位筛选都可见。
  const positionScenes = computed(() => industryScenes.value.filter((scene) =>
    activePosition.value === '全部岗位' || scene.position === activePosition.value || scene.position === '应届毕业生'))
// 阶段页签只保留当前筛选结果里真实存在的分类，顺序由 SCENE_CATEGORIES 固定。
  const categories = computed(() => {
    const available = new Set(positionScenes.value.map((scene) => scene.category))
    return SCENE_CATEGORIES.filter((category) => category === '全部' || available.has(category))
  })
  // 按选中的阶段页签过滤出场景。
  const categoryScenes = computed(() => positionScenes.value.filter((scene) =>
    activeCategory.value === '全部' || scene.category === activeCategory.value))
// 难度选项同理，避免出现没有场景的难度档。
  const difficulties = computed(() => {
    const available = new Set(categoryScenes.value.map((scene) => scene.difficulty))
    return ['全部难度', ...DIFFICULTY_LEVELS.map((level) => level.name).filter((name) => available.has(name))]
  })
// 最终列表：被指定场景时只留这一场；难度精确匹配；关键词在标题/背景/标签/行业/岗位/角色名里模糊搜索。
// 排序先按面试阶段（初面→终面的推进顺序），同阶段再按难度，保证列表符合练习节奏。
  const visibleScenes = computed(() => categoryScenes.value
    .filter((scene) => {
      if (recommendedSceneId.value && scene.id !== recommendedSceneId.value) return false
      if (activeDifficulty.value !== '全部难度' && scene.difficulty !== activeDifficulty.value) return false
      const text = `${scene.title}${scene.background}${scene.tags.join('')}${scene.industry}${scene.position}${scene.roleName}`.toLowerCase()
      return text.includes(query.value.trim().toLowerCase())
    })
    .sort((a, b) => SCENE_CATEGORIES.indexOf(a.category as (typeof SCENE_CATEGORIES)[number])
      - SCENE_CATEGORIES.indexOf(b.category as (typeof SCENE_CATEGORIES)[number])
      || DIFFICULTY_LEVELS.findIndex((level) => level.name === a.difficulty)
      - DIFFICULTY_LEVELS.findIndex((level) => level.name === b.difficulty)))

// 站内点页签只改本地状态不动路由，只有从链接跳进来才会改 query，这里负责把 query 的变化追平。
  watch(() => route.query.category, (category) => {
    activeCategory.value = normalizeSceneCategory(String(category ?? '全部'))
  })
// 换了指定场景就把所有筛选清空：此时列表只显示这一场，留着旧筛选只会让人以为筛选失效了。
  watch(() => route.query.sceneId, () => {
    activeCategory.value = '全部'
    activeIndustry.value = '全部行业'
    activePosition.value = '全部岗位'
    activeDifficulty.value = '全部难度'
    query.value = ''
  })
// 数据刷新后当前阶段可能已经不存在（换了行业），回落到「全部」而不是留着空页签。
  watch(categories, () => {
    if (!categories.value.includes(activeCategory.value as (typeof SCENE_CATEGORIES)[number])) activeCategory.value = '全部'
  })
// 上级筛选变化时清空下级选择，避免出现「行业 A + 岗位只存在于行业 B」的组合；
// 下面两个 watch 是同样的收敛规则，只是作用在更下一层。
  watch(activeIndustry, () => {
    activePosition.value = '全部岗位'
    activeDifficulty.value = '全部难度'
  })
  watch(activePosition, () => { activeDifficulty.value = '全部难度' })
  watch(activeCategory, () => { activeDifficulty.value = '全部难度' })

  return {
    activeCategory, activeIndustry, activePosition, activeDifficulty, query,
    categories, industries, positions, difficulties, visibleScenes, catalogScenes, foundationFocus,
    planId, taskKey, recommendedSceneId,
  }
}
