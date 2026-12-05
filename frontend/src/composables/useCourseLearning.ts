import { computed, readonly, shallowRef } from 'vue'

import { api, errorMessage, MODEL_REQUEST_TIMEOUT_MS } from '@/lib/api'
import type { ApiEnvelope, TrainingPlan } from '@/lib/types'

export function useCourseLearning() {
  const plan = shallowRef<TrainingPlan | null>(null)
  const loading = shallowRef(true)
  const submitting = shallowRef(false)
  const error = shallowRef('')
  // 课程任务从计划里按 actionType 捞出，页面只关心这一条。
  const courseTask = computed(() => plan.value?.tasks.find((task) => task.actionType === 'COURSE') ?? null)

  // 加载计划：给了 id 就取那一份，否则自动挑一份带课程的活跃计划。
  async function load(preferredPlanId = ''): Promise<void> {
    loading.value = true
    error.value = ''
    try {
      if (preferredPlanId) {
        plan.value = (await api.get<ApiEnvelope<TrainingPlan>>(`/training-plans/${preferredPlanId}`)).data.data
      } else {
        // 优先活跃计划，其次任意含课时的计划，都没有就保持空。
        const plans = (await api.get<ApiEnvelope<TrainingPlan[]>>('/training-plans')).data.data
        plan.value = plans.find((item) => item.status === 'ACTIVE' && item.tasks.some((task) => task.lesson))
          ?? plans.find((item) => item.tasks.some((task) => task.lesson))
          ?? null
      }
    } catch (reason) {
      error.value = errorMessage(reason)
    } finally {
      loading.value = false
    }
  }

  // 完成某个课时步骤，成功后用服务端返回的计划整体覆盖本地状态。
  async function completeStep(index: number): Promise<void> {
    // 没有计划或课程任务、或正在提交时直接忽略，防重复点击。
    if (!plan.value || !courseTask.value || submitting.value) return
    submitting.value = true
    error.value = ''
    try {
      const path = `/training-plans/${plan.value.id}/tasks/${courseTask.value.key}/steps/${index}/complete`
      // 接口回传最新计划，直接替换即可刷新进度。
      plan.value = (await api.post<ApiEnvelope<TrainingPlan>>(path)).data.data
    } catch (reason) {
      error.value = errorMessage(reason)
    } finally {
      submitting.value = false
    }
  }

  // 整门课程完成，流程与步骤完成一致。
  async function completeCourse(): Promise<void> {
    if (!plan.value || !courseTask.value || submitting.value) return
    submitting.value = true
    error.value = ''
    try {
      const path = `/training-plans/${plan.value.id}/tasks/${courseTask.value.key}/course/complete`
      plan.value = (await api.post<ApiEnvelope<TrainingPlan>>(path)).data.data
    } catch (reason) {
      error.value = errorMessage(reason)
    } finally {
      submitting.value = false
    }
  }

  // 提交练习题答案：要等模型评分，所以单独给更长的超时。
  async function submitPractice(answer: string): Promise<void> {
    // 与其它提交共用同一个提交态，避免并发写回计划。
    if (!plan.value || !courseTask.value || submitting.value) return
    submitting.value = true
    error.value = ''
    try {
      const path = `/training-plans/${plan.value.id}/tasks/${courseTask.value.key}/practice`
      // 评分结果随计划一起返回，直接覆盖。
      plan.value = (await api.post<ApiEnvelope<TrainingPlan>>(path, { answer }, { timeout: MODEL_REQUEST_TIMEOUT_MS })).data.data
    } catch (reason) {
      error.value = errorMessage(reason)
    } finally {
      submitting.value = false
    }
  }

  return {
    plan: readonly(plan), courseTask, loading: readonly(loading), submitting: readonly(submitting),
    error: readonly(error), load, completeStep, completeCourse, submitPractice,
  }
}
