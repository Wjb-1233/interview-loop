<script setup lang="ts">
import { computed, provide } from 'vue'
import { useRoute } from 'vue-router'

import AppShell from '@/components/layout/AppShell.vue'
import NetworkStatusBanner from '@/components/layout/NetworkStatusBanner.vue'
import { useNetworkStatus } from '@/composables/useNetworkStatus'
import { activeTrainingAttemptKey, createActiveTrainingAttempt } from '@/lib/activeTrainingAttempt'

// 把「当前训练尝试」注入整个应用，各页面共用同一份作答状态。
provide(activeTrainingAttemptKey, createActiveTrainingAttempt())

const route = useRoute()
// 路由 meta.public 标记登录、重置密码这类公开页，它们不套应用外壳。
const usesShell = computed(() => route.meta.public !== true)
// 路径与关键 query 拼成 key，变化时强制重建视图，避免沿用上一场训练的组件状态。
const viewKey = computed(() => JSON.stringify([route.path, route.query.planId ?? '', route.query.sessionId ?? '']))
// 联网状态交给顶部横幅，离线时给出提示。
const { isOnline } = useNetworkStatus()
</script>

<template>
  <!-- 离线时顶部的网络状态提示条 -->
  <NetworkStatusBanner :is-online="isOnline" />
  <!-- 非公开页面套上应用外壳（侧边导航等） -->
  <AppShell v-if="usesShell">
    <!-- 路由视图：key 变化时整体重建 -->
    <RouterView :key="viewKey" />
  </AppShell>
  <RouterView v-else :key="viewKey" />
</template>

