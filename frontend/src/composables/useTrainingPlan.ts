import { readonly, shallowRef } from 'vue'

import { api, errorMessage } from '@/lib/api'
import type { ApiEnvelope, TrainingPlan } from '@/lib/types'

export function useTrainingPlan(planId: string) {
  const plan = shallowRef<TrainingPlan | null>(null)
  const loading = shallowRef(false)
  const submitting = shallowRef(false)
  const error = shallowRef('')

  // 拉取计划详情，用返回结果整体替换本地状态。
  async function load(): Promise<void> {
    loading.value = true
    error.value = ''
    try {
      const response = await api.get<ApiEnvelope<TrainingPlan>>(`/training-plans/${planId}`)
      plan.value = response.data.data
    } catch (reason) {
      error.value = errorMessage(reason)
    } finally {
      loading.value = false
    }
  }

  // 提交任务完成：evidence 为空时按无凭证处理。
  async function complete(taskKey: string, evidence?: string): Promise<void> {
    submitting.value = true
    error.value = ''
    try {
      const response = await api.post<ApiEnvelope<TrainingPlan>>(
        `/training-plans/${planId}/tasks/${taskKey}/complete`,
        { evidence: evidence || null },
      )
      // 接口回传更新后的计划，直接覆盖。
      plan.value = response.data.data
    } catch (reason) {
      error.value = errorMessage(reason)
      // 继续抛出，交由调用方决定提示还是回退。
      throw reason
    } finally {
      submitting.value = false
    }
  }

  return {
    plan: readonly(plan),
    loading: readonly(loading),
    submitting: readonly(submitting),
    error: readonly(error),
    load,
    complete,
  }
}
