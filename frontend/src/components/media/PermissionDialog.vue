<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, useTemplateRef } from 'vue'

/**
 * 摄像头/麦克风授权的两级提示：
 * - waiting：getUserMedia 已发起，等用户在浏览器原生弹窗点「允许」，不可关闭（父组件在成功/失败/超时后移除）
 * - denied：浏览器不会再弹窗（之前拒绝过），给出三步站点设置指引 + 一键重新检测
 */
const props = defineProps<{
  variant: 'waiting' | 'denied'
  devices: Array<'camera' | 'microphone'>
  notice?: string
}>()
// 两个出口：retry=用户说已改好要重新检测，close=先关掉提示；授权请求都由父组件发起
const emit = defineEmits<{ retry: []; close: [] }>()
// 原生 dialog 引用：必须用 showModal 打开才能拿到焦点陷阱与 ESC 事件
const dialog = useTemplateRef<HTMLDialogElement>('dialog')

// 把 devices 数组翻成中文，用于正文与标题里的设备名
const deviceLabel = computed(() => {
  const camera = props.devices.includes('camera')
  const mic = props.devices.includes('microphone')
  if (camera && mic) return '摄像头和麦克风'
  return camera ? '摄像头' : '麦克风'
})

// 同上，但用在“把某设备从拒绝改成允许”的步骤文案里，所以带书名号
const settingsTargets = computed(() => {
  const camera = props.devices.includes('camera')
  const mic = props.devices.includes('microphone')
  if (camera && mic) return '「摄像头」和「麦克风」'
  return camera ? '「摄像头」' : '「麦克风」'
})

// 挂载即用模态方式打开；waiting 态不可关闭，由父组件在授权出结果后移除本组件
onMounted(() => dialog.value?.showModal())
// 卸载兜底关闭，避免模态遮罩留在页面上挡住后续操作
onBeforeUnmount(() => {
  if (dialog.value?.open) dialog.value.close()
})
</script>

<template>
  <!-- 根节点：cancel 事件被 prevent，等待态禁止 ESC 误关 -->
  <dialog ref="dialog" class="perm-dialog" :class="variant" :aria-labelledby="`perm-title-${variant}`" @cancel.prevent>
    <!-- 第一级：已发起 getUserMedia，等用户在浏览器原生授权窗口点“允许” -->
    <div v-if="variant === 'waiting'" class="perm-body">
      <span class="perm-spinner" aria-hidden="true" />
      <h2 id="perm-title-waiting">等待你在浏览器里点「允许」</h2>
      <p class="perm-lead">已发起请求：浏览器弹出了{{ deviceLabel }}的授权窗口，请点「允许」。允许后这里会自动打开预览。</p>
      <p class="perm-hint">授权窗口一般在地址栏下方，或在地址栏右侧的图标里；如果浏览器把它折叠了，注意右上角有没有一个小的提示条。</p>
      <p v-if="notice" class="perm-notice" role="status">{{ notice }}</p>
      <!-- 无确定进度的进度条：只表示“还在等”，不代表完成百分比 -->
      <span class="perm-progress" aria-hidden="true"><i /></span>
    </div>

    <!-- 第二级：浏览器已记住“拒绝”，再点按钮也不会弹窗，只能去改站点设置 -->
    <div v-else class="perm-body">
      <p class="perm-eyebrow">需要改一下站点设置</p>
      <h2 id="perm-title-denied">浏览器不会再自动弹窗了</h2>
      <p class="perm-lead">
        这个站点之前拒绝过{{ deviceLabel }}授权，浏览器会记住这个选择，再点按钮也不会弹出授权窗口。
        按下面三步把站点设置改成「允许」，就能继续。
      </p>
      <!-- 三步站点设置指引，文案里的设备名由 settingsTargets 填入 -->
      <ol class="perm-steps">
        <li>
          <span class="perm-num" aria-hidden="true">1</span>
          <div>
            <strong>点地址栏左侧的图标</strong>
            <small>锁形、调节滑块，或带斜线的摄像头图标</small>
          </div>
        </li>
        <li>
          <span class="perm-num" aria-hidden="true">2</span>
          <div>
            <strong>打开「站点设置」</strong>
            <small>把{{ settingsTargets }}从「拒绝」改成「允许」</small>
          </div>
        </li>
        <li>
          <span class="perm-num" aria-hidden="true">3</span>
          <div>
            <strong>回到本页点「我已改好，重新检测」</strong>
            <small>会重新发起一次授权请求，并刷新下方显示的权限状态</small>
          </div>
        </li>
      </ol>
      <p v-if="notice" class="perm-notice" role="status">{{ notice }}</p>
      <!-- 两个出口：先关闭 / 改好后重新检测（父组件会重新发起一次授权请求） -->
      <div class="perm-actions">
        <button class="button secondary" type="button" @click="emit('close')">先关闭</button>
        <button class="button" type="button" @click="emit('retry')">我已改好，重新检测</button>
      </div>
    </div>
  </dialog>
</template>

<style scoped>
.perm-dialog {
  width: min(480px, calc(100vw - 32px));
  max-height: calc(100vh - 32px);
  padding: 0;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--card);
  color: var(--text);
  box-shadow: var(--shadow);
  animation: perm-in .18s var(--ease) both;
}
.perm-dialog::backdrop { background: rgba(3, 7, 18, .72); }
.perm-body { display: grid; justify-items: start; gap: 12px; padding: 28px; }
.perm-body h2 { margin: 0; font-size: 20px; line-height: 1.4; font-weight: 700; }
.perm-lead { margin: 0; color: var(--text-2); font-size: 14px; line-height: 1.75; }
.perm-hint { margin: 0; color: var(--text-3); font-size: 14px; line-height: 1.7; }
.perm-eyebrow { margin: 0; color: var(--text-3); font-size: 11px; letter-spacing: .16em; text-transform: uppercase; }
.perm-notice { margin: 0; width: 100%; padding: 10px 12px; border: 1px solid var(--border); border-radius: var(--radius-sm); background: var(--bg-2); color: var(--text-2); font-size: 14px; line-height: 1.7; }
.perm-spinner {
  width: 22px; height: 22px; border-radius: 50%;
  border: 2px solid var(--overlay-3); border-top-color: var(--accent);
  animation: perm-spin .8s linear infinite;
}
.perm-progress { display: block; width: 100%; height: 3px; margin-top: 4px; border-radius: 99px; background: var(--track); overflow: hidden; }
.perm-progress i { display: block; width: 34%; height: 100%; border-radius: 99px; background: var(--accent); animation: perm-slide 1.4s ease-in-out infinite; }
.perm-steps { display: grid; gap: 14px; width: 100%; margin: 4px 0 0; padding: 0; list-style: none; }
.perm-steps li { display: grid; grid-template-columns: 26px minmax(0, 1fr); gap: 12px; align-items: start; }
.perm-num { display: grid; place-items: center; width: 26px; height: 26px; border-radius: 50%; background: var(--overlay-2); color: var(--text-2); font-size: 12px; font-variant-numeric: tabular-nums; }
.perm-steps strong { display: block; font-size: 15px; line-height: 1.6; }
.perm-steps small { display: block; margin-top: 2px; color: var(--text-3); font-size: 14px; line-height: 1.7; }
.perm-actions { display: flex; justify-content: flex-end; gap: 10px; width: 100%; margin-top: 8px; }
@keyframes perm-spin { to { transform: rotate(360deg); } }
@keyframes perm-slide { 0% { transform: translateX(-100%); } 100% { transform: translateX(320%); } }
@keyframes perm-in { from { opacity: 0; transform: translateY(10px) scale(.98); } to { opacity: 1; transform: none; } }
@media (prefers-reduced-motion: reduce) {
  .perm-dialog { animation: none; }
  .perm-spinner { animation: none; border-top-color: var(--accent); }
  .perm-progress i { animation: none; width: 100%; }
}
</style>
