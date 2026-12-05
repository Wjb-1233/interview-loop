<script setup lang="ts">
import { computed } from 'vue'
import type { Evaluation } from '@/lib/types'

// 入口：evaluation 为评分结果；pending 表示转写刚被改过；rescoring 表示重新评分请求进行中
const props = defineProps<{ evaluation: Evaluation; pending: boolean; rescoring: boolean }>()
// 向父级抛出 rescore 事件，真正发起重新评分的是父组件，本组件不发请求
defineEmits<{ rescore: [] }>()
// 内部维度 key → 中文名映射，供“缺少证据”提示与历史版本原话复用
const labels = { logic: '内容与逻辑', relevance: '贴合问题', correctness: '信息完整', concision: '表达干净' }
// 本地 pending 与后端 PENDING_RESCORE 任一为真，都视为“当前分数对应旧回答”
const pending = computed(() => props.pending || props.evaluation.qualityStatus === 'PENDING_RESCORE')
// 证据不足：缺少可核验的原话，分数不计入成长统计
const insufficient = computed(() => props.evaluation.qualityStatus === 'INSUFFICIENT_EVIDENCE')
// 样本不足：作答轮次太少，只做保守总结
const limited = computed(() => props.evaluation.qualityStatus === 'LIMITED_SAMPLE')
// 需人工复核：专业核查与最高档评价之间存在差异
const review = computed(() => props.evaluation.qualityStatus === 'REVIEW_REQUIRED')
// 把缺失维度 key 翻译成中文并用顿号连接，模板直接拼接进提示文案
const missing = computed(() => (props.evaluation.missingEvidenceDimensions ?? []).map(key => labels[key]).join('、'))
</script>

<template>
  <!-- 只在存在质量问题时渲染提示条；role=status 让读屏软件主动播报 -->
  <section v-if="pending || insufficient || limited || review" class="quality-notice panel" role="status">
    <!-- 标题：按四种状态给出具体原因 -->
    <strong>{{ pending ? '转写已修改，等待重新评分' : review ? '评分与专业核查需要复核' : limited ? '本次作答较少，按已有回答总结' : '评分依据不完整' }}</strong>
    <!-- 正文：说明该分数当前的可信度，以及能否计入成长统计 -->
    <p>{{ pending ? '当前分数对应修改前的回答，仅供参考；重新评分成功后会重新校验，符合条件才计入成长统计。' : review ? '专业核查与最高档评价存在待确认差异，当前分数仅供参考，暂不计入成长统计。可重新核对评分与原话依据。' : limited ? `本次已作答 ${evaluation.answeredRounds ?? 1} 轮，总结仅针对这些回答。样本有限，分数仅供参考，暂不计入成长比较。` : `缺少可核验的原话证据：${missing}。当前分数仅供参考，暂不计入成长统计及前后成绩比较。` }}</p>
    <!-- 唯一操作入口：点击 emit rescore；LIMITED_SAMPLE 不给按钮，因为样本不足靠重算也修不好 -->
    <button v-if="pending || insufficient || review" type="button" class="button secondary" :disabled="rescoring" @click="$emit('rescore')">{{ rescoring ? '重新评分中…' : pending ? '按修正后的回答重新评分' : review ? '重新核对评分' : '补充评分依据' }}</button>
  </section>
  <!-- 折叠的历史评分版本，默认收起，避免报告被细节撑长 -->
  <details v-if="evaluation.revisionHistory?.length" class="revisions panel">
    <summary>历史评分版本（{{ evaluation.revisionHistory.length }}） · 当前第 {{ evaluation.revision }} 版</summary>
    <!-- 每个版本展示分数、时间、摘要与对应的原话证据 -->
    <article v-for="revision in evaluation.revisionHistory" :key="revision.revision">
      <strong>第 {{ revision.revision }} 版 · {{ revision.overallScore }} 分</strong>
      <time>{{ new Date(revision.createdAt).toLocaleString('zh-CN') }}</time>
      <p>{{ revision.summary }}</p>
      <!-- 证据按维度 + 轮次列出原始引文，用来回溯分数来源 -->
      <p v-for="item in revision.evidence" :key="item.dimension">{{ labels[item.dimension] }} · 第 {{ item.roundNo }} 轮原话：{{ item.quote }}</p>
    </article>
  </details>
</template>

<style scoped>
.quality-notice,.revisions { padding:20px 24px;margin-bottom:24px; }
.quality-notice { border-left:3px solid var(--accent); }.quality-notice p,.revisions p { color:var(--text-2);line-height:1.8;font-size:14px; }
.revisions summary { cursor:pointer; }.revisions article { border-top:1px solid var(--border);margin-top:16px;padding-top:16px; }.revisions time { margin-left:16px;font-size:12px;color:var(--text-3); }
</style>
