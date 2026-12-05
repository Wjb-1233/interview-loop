<script setup lang="ts">
// 在线状态由父组件统一探测（navigator.onLine + 请求失败兜底）后传入，本组件只负责呈现，不发任何请求
defineProps<{
  isOnline: boolean
}>()
</script>

<template>
  <!-- 用 Transition 包住条件渲染：离线时淡入下滑，恢复后淡出，动画类名在下方 scoped 样式里 -->
  <Transition name="network-banner">
    <!-- 只在离线时出现；role=status + aria-live=polite 让断网提示被辅助技术读出来而不打断当前朗读 -->
    <div v-if="!isOnline" class="network-status" role="status" aria-live="polite">
      <!-- 警示色圆点，纯装饰 -->
      <span class="network-dot" aria-hidden="true" />
      网络连接已断开，请恢复网络后重试训练提交或报告加载。
    </div>
  </Transition>
</template>

<style scoped>
.network-status {
  position: fixed;
  z-index: 60;
  inset: 12px 50% auto auto;
  width: max-content;
  max-width: calc(100vw - 32px);
  padding: 10px 14px;
  transform: translateX(50%);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--card);
  box-shadow: var(--shadow);
  backdrop-filter: none;
  color: var(--text-2);
  font-size: 13px;
  font-weight: 700;
  text-align: center;
}

.network-dot {
  display: inline-block;
  width: 7px;
  height: 7px;
  margin-right: 7px;
  border-radius: 50%;
  background: var(--warning);
}

.network-banner-enter-active, .network-banner-leave-active { transition: opacity .2s, transform .2s; }
.network-banner-enter-from, .network-banner-leave-to { opacity: 0; transform: translate(50%, -10px); }
</style>
