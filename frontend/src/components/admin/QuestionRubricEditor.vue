<script setup lang="ts">
import type { QuestionRubric } from '@/lib/contracts/interviewAssessment'
// 受控子组件：null 表示这一题还没建考察标准（此时只显示「添加」按钮），index 只用于显示题号
const props = defineProps<{ modelValue?: QuestionRubric | null; index: number }>()
const emit = defineEmits<{ 'update:modelValue': [value: QuestionRubric | null] }>()
// 点击添加：抛出一份空白 rubric 给父级 v-model，字段与后端 QuestionRubric 契约一一对应，默认 v1 且未人工核对
function add(): void {
  emit('update:modelValue', { competency: '', version: 'v1', requiredPoints: [], acceptableVariants: [], commonMistakes: [], referenceUrl: null, reviewed: false, transferQuestions: [] })
}
// 从输入事件里取值并收口类型断言，模板里就不用反复写 as HTMLInputElement
function text(event: Event): string { return (event.target as HTMLInputElement).value }
// 不可变更新：展开旧对象、只覆盖一个字段后整份回抛，父级比较引用即可感知变化；没有 modelValue 时忽略
function patch(key: keyof QuestionRubric, value: unknown): void {
  if (props.modelValue) emit('update:modelValue', { ...props.modelValue, [key]: value })
}
// 多行文本转数组：按行切分、去首尾空格、丢掉空行，正好对应后端这几个 string[] 字段
function lines(value: string): string[] { return value.split('\n').map(item => item.trim()).filter(Boolean) }
</script>
<template>
  <div class="rubric-editor">
    <!-- 未建标准时只给一个添加入口，避免渲染一堆空表单 -->
    <button v-if="!modelValue" type="button" class="rubric-add" @click="add">+ 添加考察要点与迁移题</button>
    <!-- 已建标准时用 details 折叠展示，默认展开，方便逐题检查 -->
    <details v-else open>
      <summary>第 {{ index + 1 }} 题考察标准</summary>
      <div class="rubric-fields">
        <!-- 必填两项：能力名称与版本号；maxlength 与后端字段长度校验保持一致 -->
        <label>岗位能力名称<input class="field" :value="modelValue.competency" maxlength="60" required @input="patch('competency', text($event))" /></label>
        <label>标准版本<input class="field" :value="modelValue.version" maxlength="40" required @input="patch('version', text($event))" /></label>
        <!-- 数组型字段用 textarea 承载，一行一条；用 @change 而不是 @input，避免每敲一个字就把整份 rubric 回抛一次 -->
        <label>必需要点（每行一条，最多 8 条）<textarea class="field" rows="3" :value="modelValue.requiredPoints.join('\n')" @change="patch('requiredPoints', lines(text($event)))" /></label>
        <label>可接受的不同方案<textarea class="field" rows="2" :value="modelValue.acceptableVariants.join('\n')" @change="patch('acceptableVariants', lines(text($event)))" /></label>
        <label>典型误区<textarea class="field" rows="2" :value="modelValue.commonMistakes.join('\n')" @change="patch('commonMistakes', lines(text($event)))" /></label>
        <!-- 迁移题：换业务约束考同一能力，条数上限由后端再校验，这里只做输入约定 -->
        <label>新题迁移（更换业务约束，每行一题，最多 4 题）<textarea class="field" rows="3" :value="modelValue.transferQuestions.join('\n')" @change="patch('transferQuestions', lines(text($event)))" /></label>
        <!-- 网址字段：清空时回抛 null 而不是空串，避免后端做 URL 格式校验时报错 -->
        <label>参考资料网址<input class="field" type="url" :value="modelValue.referenceUrl ?? ''" maxlength="500" @change="patch('referenceUrl', text($event).trim() || null)" /></label>
        <!-- 人工核对标记：后端据此判断该题标准能否直接用于自动评分 -->
        <label class="rubric-check"><input type="checkbox" :checked="modelValue.reviewed" @change="patch('reviewed', ($event.target as HTMLInputElement).checked)" /> 已人工核对本题考察要点</label>
        <!-- 移除：回抛 null 回到「未建标准」态，父级负责在提交时把该项去掉 -->
        <button type="button" class="rubric-remove" @click="emit('update:modelValue', null)">移除本题标准</button>
      </div>
    </details>
  </div>
</template>
<style scoped>
.rubric-editor { grid-column:2/-1; }.rubric-add,.rubric-remove { border:0;background:transparent;color:var(--accent-strong);padding:6px 0;font-size:12px;cursor:pointer; }.rubric-editor summary { cursor:pointer;font-size:12px;font-weight:600;padding:10px 0; }.rubric-fields { display:grid;gap:12px;padding:14px;border:1px solid var(--border);border-radius:10px; }.rubric-fields label { font-size:12px;color:var(--text-2);display:grid;gap:6px; }.rubric-fields .rubric-check { display:flex;align-items:center; }.rubric-fields .rubric-check input { width:auto; }
</style>
