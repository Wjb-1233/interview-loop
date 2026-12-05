<script setup lang="ts">
import { onMounted } from 'vue'
import { useRoute } from 'vue-router'
import PersonalizedLesson from '@/components/courses/PersonalizedLesson.vue'
import { useCourseLearning } from '@/composables/useCourseLearning'

const route = useRoute()
// 课程学习状态（计划、当前课程任务、提交标记）由组合式函数统一持有，页面只做装配
const learning = useCourseLearning()
// 挂载时按 URL 的 planId 载入历史计划；缺失时传空串，由组合式函数按“无计划”处理
onMounted(() => learning.load(String(route.query.planId ?? '')))
</script>

<template>
  <div class="page">
    <!-- 返回入口：带 planId 时回到该计划详情，否则回计划列表 -->
    <RouterLink :to="route.query.planId ? `/plans/${route.query.planId}` : '/plans'">← 返回训练计划</RouterLink>
    <!-- 加载或提交失败时的错误横幅，文案由组合式函数写入 -->
    <div v-if="learning.error.value" class="error-banner">{{ learning.error.value }}</div>
    <!-- 主视图：计划与课程任务都就绪才渲染个性化课程，三个事件原样交给组合式函数处理 -->
    <PersonalizedLesson v-if="learning.plan.value && learning.courseTask.value?.lesson" :plan="learning.plan.value" :task="learning.courseTask.value" :submitting="learning.submitting.value" @complete-course="learning.completeCourse" @complete-step="learning.completeStep" @submit-practice="learning.submitPractice" />
    <!-- 降级分支：不在加载中却拿不到课程，说明这份历史计划没有可继续学习的内容 -->
    <div v-else-if="!learning.loading.value" class="panel legacy-empty">这份历史计划没有可继续学习的课程。</div>
  </div>
</template>

<style scoped>.legacy-empty { margin-top: 20px; padding: 28px; }</style>
